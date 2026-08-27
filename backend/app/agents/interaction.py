"""Agent 1 - User Interaction.

Two jobs, at opposite ends of the pipeline:

  * understand()  - detect language, read intent/location/time, keep session
                    context, ask for clarification when a place is missing.
  * synthesise()  - turn the structured agent results into an answer in the
                    user's language.

The LLM is optional in both. When it is configured it may REPHRASE, but every
number it is allowed to mention is injected from validated evidence, and the
output is checked afterwards for banned absolute-safety phrasing. When it is
not configured, deterministic templates produce the same content in all three
languages.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from pydantic import BaseModel, Field

from app.agents.base import Agent, AgentContext
from app.core.config import get_settings
from app.risk.confidence import confidence_label
from app.risk.engine import risk_headline
from app.schemas.core import (
    AgentName,
    AgentResult,
    AssessmentSummary,
    Intent,
    Language,
    QueryUnderstanding,
    RiskLevel,
    VesselClass,
)
from app.services import query_parser
from app.services.llm import LLMUnavailable, get_llm
from app.utils.units import compass_point, format_ist, kmh_to_knots

logger = logging.getLogger("orca.agents.interaction")


# ---------------------------------------------------------------------------
# Structured schema the LLM is allowed to fill for query understanding
# ---------------------------------------------------------------------------


class LLMQueryReading(BaseModel):
    """Narrow surface the LLM may influence. Note what is NOT here:
    no coordinates, no measurements, no risk score, no advisory claims."""

    language: str = Field(description="One of: en, ta, hi")
    intent: str = Field(
        description=(
            "One of: safe_fishing, fishing_potential, avoid_areas, sea_conditions, "
            "restricted_zones, route_conditions, explain_risk, alerts, unknown"
        )
    )
    place_name: str | None = Field(default=None, description="Place name exactly as written")
    time_expression: str | None = Field(default=None, description="e.g. 'tomorrow morning'")
    radius_km: float | None = None


_UNDERSTAND_SYSTEM = (
    "You classify marine questions from Indian coastal users. "
    "Return ONLY the requested fields. Never invent coordinates, measurements, "
    "dates, or claims about government advisories. If a field is not stated in "
    "the question, return null for it."
)


# ---------------------------------------------------------------------------
# Banned phrasing - safety must dominate convenience
# ---------------------------------------------------------------------------

_BANNED_PATTERNS = [
    re.compile(r"\b100\s*%\s*safe\b", re.I),
    re.compile(r"\bguaranteed\s+safe\b", re.I),
    re.compile(r"\bdefinitely\s+safe\b", re.I),
    re.compile(r"\bcompletely\s+safe\b", re.I),
    re.compile(r"\btotally\s+safe\b", re.I),
    re.compile(r"\bperfectly\s+safe\b", re.I),
    re.compile(r"\bit\s+is\s+safe\s+to\s+(go|travel|sail|fish)\b", re.I),
    re.compile(r"\byou\s+can\s+safely\s+(go|travel|sail|fish)\b", re.I),
    re.compile(r"\bno\s+risk\b", re.I),
    re.compile(r"\bzero\s+risk\b", re.I),
]


def violates_safety_language(text: str) -> str | None:
    """Return the offending phrase, or None. Applied to every narrative."""
    for pattern in _BANNED_PATTERNS:
        m = pattern.search(text)
        if m:
            return m.group(0)
    return None


class UserInteractionAgent(Agent):
    name = AgentName.USER_INTERACTION
    label = "User Interaction"

    async def run(self, ctx: AgentContext) -> AgentResult:
        """Understanding has already happened in `understand()`; this records it."""
        u = ctx.understanding
        detail = [
            f"Language detected: {u.language.value}",
            f"Intent: {u.intent.value}",
        ]
        if u.location:
            detail.append(
                f"Location resolved: {u.location.name} "
                f"({u.location.coordinate.latitude:.4f}, {u.location.coordinate.longitude:.4f}) "
                f"via {u.location.source}"
            )
        else:
            detail.append("No location resolved - clarification required.")
        if u.time_range:
            detail.append(
                f"Time window: {format_ist(u.time_range.start)} to {format_ist(u.time_range.end)}"
            )
        else:
            detail.append("No explicit time given; using the nearest forecast hour.")
        if u.radius_km:
            detail.append(f"Search radius: {u.radius_km:.0f} km")
        detail.append(f"Understood by: {u.understood_by}")

        return self.ok(
            f"Understood a {u.language.value} question about {u.intent.value.replace('_', ' ')}.",
            detail_lines=detail,
            data={"language": u.language.value, "intent": u.intent.value},
        )


# ---------------------------------------------------------------------------
# Understanding
# ---------------------------------------------------------------------------


async def understand(
    text: str,
    *,
    preferred_language: Language | None = None,
    default_vessel_class: VesselClass = VesselClass.SMALL_TRADITIONAL,
    session_location: dict[str, Any] | None = None,
) -> QueryUnderstanding:
    """Rules first, LLM as an optional refinement, rules always the arbiter."""
    base = query_parser.parse_query(
        text, preferred_language=preferred_language, default_vessel_class=default_vessel_class
    )

    llm = get_llm()
    if llm.is_configured:
        try:
            reading = await llm.complete_structured(
                _UNDERSTAND_SYSTEM, f"Question: {text}", LLMQueryReading, max_tokens=300
            )
            base = _merge_llm_reading(base, reading, text, default_vessel_class)
        except LLMUnavailable as exc:
            logger.info("LLM understanding unavailable, using rules only: %s", exc)

    # Session context: reuse the last location when this question has none.
    if base.location is None and session_location:
        from app.schemas.core import Coordinate, NamedLocation

        base.location = NamedLocation(
            name=session_location["name"],
            coordinate=Coordinate(
                latitude=session_location["latitude"], longitude=session_location["longitude"]
            ),
            admin_area=session_location.get("admin_area"),
            country=session_location.get("country", "India"),
            source="previous turn in this conversation",
        )
        base.needs_clarification = False
        base.clarification_question = None

    return base


def _merge_llm_reading(
    base: QueryUnderstanding,
    reading: LLMQueryReading,
    text: str,
    default_vessel_class: VesselClass,
) -> QueryUnderstanding:
    """Accept LLM hints ONLY where they resolve to something ORCA can verify."""
    changed = False

    # Intent: accept only a value in our enum.
    try:
        llm_intent = Intent(reading.intent)
        if base.intent == Intent.UNKNOWN and llm_intent != Intent.UNKNOWN:
            base.intent = llm_intent
            changed = True
    except ValueError:
        pass

    # Location: the LLM may only NAME a place. The coordinate must come from
    # ORCA's gazetteer, never from the model.
    if base.location is None and reading.place_name:
        matches = query_parser.extract_locations(reading.place_name)
        if matches:
            base.location = query_parser.to_named_location(matches[0], base.language)
            base.location_text = reading.place_name
            base.needs_clarification = False
            base.clarification_question = None
            changed = True

    # Time: re-parse the LLM's phrase with our own deterministic parser.
    if base.time_range is None and reading.time_expression:
        tr = query_parser.extract_time_range(reading.time_expression, base.language)
        if tr is not None:
            base.time_range = tr
            changed = True

    if base.radius_km is None and reading.radius_km:
        if 0 < reading.radius_km <= 500:
            base.radius_km = float(reading.radius_km)
            changed = True

    if changed:
        base.understood_by = "llm+rules"
    return base


# ---------------------------------------------------------------------------
# Synthesis
# ---------------------------------------------------------------------------

_L: dict[Language, dict[str, str]] = {
    Language.ENGLISH: {
        "why": "Why",
        "waves": "Wave height",
        "current": "Surface current",
        "wind": "Wind",
        "gusts": "Gusts",
        "weather": "Weather",
        "restricted": "Restricted areas",
        "ocean": "Ocean indicator",
        "coast": "Distance to coast",
        "confidence": "Data confidence",
        "sources": "Sources",
        "no_overlap": "No overlap detected with installed layers",
        "not_checked": "Layers not installed - not verified",
        "unknown_title": "What ORCA does not know",
        "action_low": "Conditions appear favourable based on available data. Keep watching the sky and sea, and carry safety equipment.",
        "action_moderate": "Moderate risk. Consider a shorter trip, stay closer to shore, and monitor conditions.",
        "action_high": "High risk. Going to sea is not advised for this vessel class in these conditions.",
        "action_critical": "Critical risk. Avoid this area and time.",
        "pfz_note": "ORCA's fishing-potential indicator is an analytical estimate and is not an official government fishing advisory.",
        "insufficient": "Insufficient data to calculate a reliable potential zone.",
        "top_areas": "Highest-scoring areas",
    },
    Language.TAMIL: {
        "why": "ஏன்",
        "waves": "அலை உயரம்",
        "current": "மேற்பரப்பு நீரோட்டம்",
        "wind": "காற்று",
        "gusts": "சூறைக்காற்று",
        "weather": "வானிலை",
        "restricted": "தடைசெய்யப்பட்ட பகுதிகள்",
        "ocean": "கடல் குறியீடு",
        "coast": "கரையிலிருந்து தூரம்",
        "confidence": "தரவு நம்பகத்தன்மை",
        "sources": "ஆதாரங்கள்",
        "no_overlap": "நிறுவப்பட்ட அடுக்குகளுடன் மேலெழுதல் இல்லை",
        "not_checked": "அடுக்குகள் நிறுவப்படவில்லை - சரிபார்க்கப்படவில்லை",
        "unknown_title": "ORCA-க்கு தெரியாதவை",
        "action_low": "கிடைக்கும் தரவின்படி நிலைமைகள் சாதகமாகத் தெரிகின்றன. வானத்தையும் கடலையும் கவனியுங்கள், பாதுகாப்பு உபகரணங்களை எடுத்துச் செல்லுங்கள்.",
        "action_moderate": "மிதமான ஆபத்து. குறுகிய பயணத்தைக் கருதுங்கள், கரைக்கு அருகில் இருங்கள், நிலைமைகளைக் கண்காணியுங்கள்.",
        "action_high": "அதிக ஆபத்து. இந்த நிலைமைகளில் இந்த வகை படகுக்கு கடலுக்குச் செல்வது பரிந்துரைக்கப்படவில்லை.",
        "action_critical": "மிக அதிக ஆபத்து. இந்தப் பகுதியையும் நேரத்தையும் தவிர்க்கவும்.",
        "pfz_note": "ORCA-வின் மீன்பிடி சாத்திய குறியீடு ஒரு பகுப்பாய்வு மதிப்பீடு மட்டுமே; இது அரசாங்க மீன்பிடி ஆலோசனை அல்ல.",
        "insufficient": "நம்பகமான சாத்தியப் பகுதியைக் கணக்கிட போதிய தரவு இல்லை.",
        "top_areas": "அதிக மதிப்பெண் பெற்ற பகுதிகள்",
    },
    Language.HINDI: {
        "why": "क्यों",
        "waves": "लहर की ऊँचाई",
        "current": "सतही धारा",
        "wind": "हवा",
        "gusts": "झोंके",
        "weather": "मौसम",
        "restricted": "प्रतिबंधित क्षेत्र",
        "ocean": "समुद्री संकेतक",
        "coast": "तट से दूरी",
        "confidence": "डेटा विश्वसनीयता",
        "sources": "स्रोत",
        "no_overlap": "स्थापित परतों के साथ कोई ओवरलैप नहीं मिला",
        "not_checked": "परतें स्थापित नहीं - सत्यापित नहीं",
        "unknown_title": "ORCA क्या नहीं जानता",
        "action_low": "उपलब्ध डेटा के आधार पर स्थितियाँ अनुकूल दिखती हैं। आकाश और समुद्र पर नज़र रखें और सुरक्षा उपकरण साथ रखें।",
        "action_moderate": "मध्यम जोखिम। छोटी यात्रा पर विचार करें, तट के पास रहें और स्थितियों पर नज़र रखें।",
        "action_high": "उच्च जोखिम। इन परिस्थितियों में इस श्रेणी की नाव के लिए समुद्र में जाना उचित नहीं है।",
        "action_critical": "गंभीर जोखिम। इस क्षेत्र और समय से बचें।",
        "pfz_note": "ORCA का मत्स्य-संभाव्यता संकेतक एक विश्लेषणात्मक अनुमान है, यह सरकारी मत्स्य सलाह नहीं है।",
        "insufficient": "विश्वसनीय संभावित क्षेत्र की गणना के लिए पर्याप्त डेटा नहीं है।",
        "top_areas": "सर्वाधिक अंक वाले क्षेत्र",
    },
}

# Confidence labels. The NUMBER is identical in every language; only the word
# describing it is localised.
_CONFIDENCE_WORD: dict[Language, dict[str, str]] = {
    Language.ENGLISH: {"High": "High", "Medium": "Medium", "Low": "Low", "Very low": "Very low"},
    Language.TAMIL: {"High": "உயர்", "Medium": "நடுத்தர", "Low": "குறைவு", "Very low": "மிகக் குறைவு"},
    Language.HINDI: {"High": "उच्च", "Medium": "मध्यम", "Low": "कम", "Very low": "बहुत कम"},
}

# Common WMO weather descriptions. Unlisted codes fall back to the English
# text rather than being mistranslated.
_WEATHER_WORD: dict[Language, dict[int, str]] = {
    Language.TAMIL: {
        0: "தெளிவான வானம்", 1: "பெரும்பாலும் தெளிவு", 2: "பகுதி மேகமூட்டம்", 3: "மேகமூட்டம்",
        45: "மூடுபனி", 48: "படிவ மூடுபனி", 51: "லேசான தூறல்", 53: "மிதமான தூறல்", 55: "அடர் தூறல்",
        61: "லேசான மழை", 63: "மிதமான மழை", 65: "கனமழை",
        80: "லேசான மழை மேகங்கள்", 81: "மிதமான மழை", 82: "கடும் மழை",
        95: "இடியுடன் கூடிய மழை", 96: "இடியுடன் ஆலங்கட்டி", 99: "கடும் இடியுடன் ஆலங்கட்டி",
    },
    Language.HINDI: {
        0: "साफ़ आसमान", 1: "मुख्यतः साफ़", 2: "आंशिक बादल", 3: "घने बादल",
        45: "कोहरा", 48: "जमा हुआ कोहरा", 51: "हल्की बूंदाबांदी", 53: "मध्यम बूंदाबांदी", 55: "घनी बूंदाबांदी",
        61: "हल्की बारिश", 63: "मध्यम बारिश", 65: "भारी बारिश",
        80: "हल्की बौछारें", 81: "मध्यम बौछारें", 82: "तेज़ बौछारें",
        95: "गरज के साथ तूफ़ान", 96: "ओलों के साथ तूफ़ान", 99: "भारी ओलों के साथ तूफ़ान",
    },
}


def _weather_text(code: float | None, lang: Language) -> str:
    from app.utils.units import weather_code_text

    english = weather_code_text(code) or "-"
    if code is None:
        return english
    return _WEATHER_WORD.get(lang, {}).get(int(code), english)


# Limitation phrases that appear in nearly every response.
_LIMITATION_TEMPLATES: dict[Language, dict[str, str]] = {
    Language.ENGLISH: {
        "layers_not_loaded": "Restriction layers not installed and therefore not checked: {items}.",
        "renormalised": "Risk computed from {n} of 6 factors; weights renormalised over the available evidence.",
        "no_wave": "Wave height was not available; wave risk could not be evaluated.",
        "no_wind": "Wind speed was not available; wind risk could not be evaluated.",
    },
    Language.TAMIL: {
        "layers_not_loaded": "கட்டுப்பாட்டு அடுக்குகள் நிறுவப்படவில்லை, எனவே சரிபார்க்கப்படவில்லை: {items}.",
        "renormalised": "6-ல் {n} காரணிகளிலிருந்து ஆபத்து கணக்கிடப்பட்டது; கிடைத்த சான்றுகளுக்கு எடைகள் மறுசீரமைக்கப்பட்டன.",
        "no_wave": "அலை உயரம் கிடைக்கவில்லை; அலை ஆபத்தை மதிப்பிட முடியவில்லை.",
        "no_wind": "காற்றின் வேகம் கிடைக்கவில்லை; காற்று ஆபத்தை மதிப்பிட முடியவில்லை.",
    },
    Language.HINDI: {
        "layers_not_loaded": "प्रतिबंध परतें स्थापित नहीं हैं, इसलिए जाँची नहीं गईं: {items}.",
        "renormalised": "6 में से {n} कारकों से जोखिम की गणना; उपलब्ध साक्ष्य पर भार पुनर्सामान्यीकृत।",
        "no_wave": "लहर की ऊँचाई उपलब्ध नहीं थी; लहर जोखिम का आकलन नहीं हो सका।",
        "no_wind": "हवा की गति उपलब्ध नहीं थी; हवा जोखिम का आकलन नहीं हो सका।",
    },
}


def _localise_limitation(text: str, lang: Language) -> str:
    """Map a known English limitation to the user's language.

    Anything unrecognised is returned unchanged rather than machine-mangled -
    an untranslated but accurate sentence beats a translated but wrong one.
    """
    tpl = _LIMITATION_TEMPLATES.get(lang, _LIMITATION_TEMPLATES[Language.ENGLISH])
    if text.startswith("Restriction layers not loaded:") or text.startswith(
        "These restriction layers are not installed"
    ):
        items = text.split(":", 1)[1].strip().rstrip(".") if ":" in text else ""
        return tpl["layers_not_loaded"].format(items=items)
    if text.startswith("Risk computed from"):
        parts = text.split()
        n = parts[3] if len(parts) > 3 else "?"
        return tpl["renormalised"].format(n=n)
    if text.startswith("Wave height was not available"):
        return tpl["no_wave"]
    if text.startswith("Wind speed was not available"):
        return tpl["no_wind"]
    return text


_RISK_WORD: dict[Language, dict[RiskLevel, str]] = {
    Language.ENGLISH: {
        RiskLevel.LOW: "Low risk",
        RiskLevel.MODERATE: "Moderate risk",
        RiskLevel.HIGH: "High risk",
        RiskLevel.CRITICAL: "Critical risk",
    },
    Language.TAMIL: {
        RiskLevel.LOW: "குறைந்த ஆபத்து",
        RiskLevel.MODERATE: "மிதமான ஆபத்து",
        RiskLevel.HIGH: "அதிக ஆபத்து",
        RiskLevel.CRITICAL: "மிக அதிக ஆபத்து",
    },
    Language.HINDI: {
        RiskLevel.LOW: "कम जोखिम",
        RiskLevel.MODERATE: "मध्यम जोखिम",
        RiskLevel.HIGH: "उच्च जोखिम",
        RiskLevel.CRITICAL: "गंभीर जोखिम",
    },
}

_HEADLINE: dict[Language, dict[RiskLevel, str]] = {
    Language.ENGLISH: {
        RiskLevel.LOW: "Conditions appear favourable near {place} based on available data.",
        RiskLevel.MODERATE: "Moderate risk near {place} - exercise caution.",
        RiskLevel.HIGH: "High risk near {place} - going to sea is not advised.",
        RiskLevel.CRITICAL: "Critical risk near {place} - avoid this area and time.",
    },
    Language.TAMIL: {
        RiskLevel.LOW: "{place} அருகில் கிடைக்கும் தரவின்படி நிலைமைகள் சாதகமாகத் தெரிகின்றன.",
        RiskLevel.MODERATE: "{place} அருகில் மிதமான ஆபத்து - எச்சரிக்கையாக இருங்கள்.",
        RiskLevel.HIGH: "{place} அருகில் அதிக ஆபத்து - கடலுக்குச் செல்வது பரிந்துரைக்கப்படவில்லை.",
        RiskLevel.CRITICAL: "{place} அருகில் மிக அதிக ஆபத்து - இந்தப் பகுதியைத் தவிர்க்கவும்.",
    },
    Language.HINDI: {
        RiskLevel.LOW: "उपलब्ध डेटा के आधार पर {place} के पास स्थितियाँ अनुकूल दिखती हैं।",
        RiskLevel.MODERATE: "{place} के पास मध्यम जोखिम - सावधानी बरतें।",
        RiskLevel.HIGH: "{place} के पास उच्च जोखिम - समुद्र में जाना उचित नहीं है।",
        RiskLevel.CRITICAL: "{place} के पास गंभीर जोखिम - इस क्षेत्र और समय से बचें।",
    },
}


def build_summary(ctx: AgentContext) -> AssessmentSummary:
    """Deterministic summary. Every entry traces to structured evidence."""
    lang = ctx.understanding.language
    t = _L[lang]
    risk = ctx.scratch.get("risk")
    geo = ctx.scratch.get("geospatial")
    fp = ctx.scratch.get("fishing_potential")
    place = ctx.understanding.location.name if ctx.understanding.location else "the selected area"

    why: list[dict[str, Any]] = []
    if risk is not None:
        for factor in risk.factors:
            if factor.observed_value is None:
                continue
            label = {
                "wave": t["waves"],
                "wind": t["wind"],
                "gust": t["gusts"],
                "weather": t["weather"],
                "current": t["current"],
                "restricted_zone": t["restricted"],
            }.get(factor.key, factor.label)
            if factor.key == "wave":
                value = f"{factor.observed_value:.2f} m"
            elif factor.key in ("wind", "gust"):
                kn = kmh_to_knots(factor.observed_value)
                value = f"{factor.observed_value:.0f} km/h ({kn:.0f} kn)"
            elif factor.key == "weather":
                value = _weather_text(factor.observed_value, lang)
            else:
                # Always carry the unit; a bare number is not evidence.
                unit = f" {factor.unit}" if factor.unit else ""
                value = f"{factor.observed_value:g}{unit}"
            why.append({"label": label, "value": value, "basis": factor.basis})

    if geo is not None:
        if geo.zone_hits:
            names = ", ".join(z.zone_name for z in geo.zone_hits)
            why.append({"label": t["restricted"], "value": names, "basis": "Mapped GIS layer"})
        elif geo.layers_unavailable and not geo.zone_hits:
            why.append(
                {
                    "label": t["restricted"],
                    "value": t["not_checked"],
                    "basis": "Restriction layers not installed",
                }
            )
        else:
            why.append(
                {"label": t["restricted"], "value": t["no_overlap"], "basis": "Point-in-polygon test"}
            )
        if geo.distance_to_coast_km is not None:
            why.append(
                {
                    "label": t["coast"],
                    "value": f"{geo.distance_to_coast_km:.1f} km",
                    "basis": "Natural Earth coastline",
                }
            )

    if fp is not None:
        if fp.sufficient_data and fp.ranked:
            best = fp.ranked[0]
            why.append(
                {
                    "label": t["ocean"],
                    "value": f"{best.score:.0f}/100",
                    "basis": "ORCA-derived indicator (not an official advisory)",
                }
            )
        elif not fp.sufficient_data:
            why.append({"label": t["ocean"], "value": t["insufficient"], "basis": "Data coverage below threshold"})

    unknowns: list[str] = []
    if risk is not None:
        unknowns.extend(risk.limitations)
    if fp is not None:
        unknowns.extend(fp.limitations)
    if geo is not None and geo.layers_unavailable:
        unknowns.append(
            "These restriction layers are not installed and were not checked: "
            + ", ".join(geo.layers_unavailable)
            + "."
        )

    level = risk.risk_level if risk is not None else None
    headline = (
        _HEADLINE[lang][level].format(place=place)
        if level is not None
        else f"Assessment for {place}."
    )
    action = None
    if level is not None:
        action = {
            RiskLevel.LOW: t["action_low"],
            RiskLevel.MODERATE: t["action_moderate"],
            RiskLevel.HIGH: t["action_high"],
            RiskLevel.CRITICAL: t["action_critical"],
        }[level]

    localised_unknowns = []
    for item in unknowns:
        text_item = _localise_limitation(item, lang)
        if text_item not in localised_unknowns:
            localised_unknowns.append(text_item)

    return AssessmentSummary(
        headline=headline,
        risk_level=level,
        why=why,
        action=action,
        unknowns=localised_unknowns[:8],
    )


def build_narrative(ctx: AgentContext, summary: AssessmentSummary) -> str:
    """Deterministic narrative in the user's language."""
    lang = ctx.understanding.language
    t = _L[lang]
    risk = ctx.scratch.get("risk")
    fp = ctx.scratch.get("fishing_potential")

    lines = [summary.headline, ""]
    if summary.why:
        lines.append(f"{t['why']}:")
        for item in summary.why:
            lines.append(f"  - {item['label']}: {item['value']}")
        lines.append("")

    if risk is not None:
        lines.append(f"{_RISK_WORD[lang][risk.risk_level]} ({risk.score:.0f}/100)")
        conf = risk.confidence.overall
        conf_word = _CONFIDENCE_WORD[lang].get(confidence_label(conf), confidence_label(conf))
        lines.append(f"{t['confidence']}: {conf:.0%} ({conf_word})")
        lines.append("")

    if fp is not None:
        if fp.sufficient_data and fp.ranked:
            lines.append(f"{t['top_areas']}:")
            for cell in fp.ranked[:3]:
                lines.append(
                    f"  - {cell.coordinate.latitude:.3f}, {cell.coordinate.longitude:.3f} "
                    f"- {cell.score:.0f}/100 ({cell.distance_km:.0f} km)"
                )
        else:
            lines.append(t["insufficient"])
            if fp.insufficient_reason:
                lines.append(f"  {fp.insufficient_reason}")
        lines.append("")
        lines.append(t["pfz_note"])

    if summary.action:
        lines.append("")
        lines.append(summary.action)

    if summary.unknowns:
        lines.append("")
        lines.append(f"{t['unknown_title']}:")
        for unknown in summary.unknowns[:4]:
            lines.append(f"  - {unknown}")

    return "\n".join(lines).strip()


_SYNTH_SYSTEM = (
    "You are ORCA, a marine decision-support system for Indian coastal users. "
    "Rewrite the supplied assessment as clear, plain prose in the requested language.\n"
    "HARD RULES:\n"
    "1. Use ONLY the facts supplied. Never add a number, place, time or source.\n"
    "2. Never say anything is safe, guaranteed safe, 100% safe, or that the user can "
    "safely travel. Describe conditions and risk instead.\n"
    "3. Keep every numeric value and unit exactly as given.\n"
    "4. Never claim a government or INCOIS advisory exists.\n"
    "5. Be concise: at most 130 words."
)


async def synthesise_narrative(ctx: AgentContext, summary: AssessmentSummary) -> tuple[str, str]:
    """Return (narrative, generated_by). Falls back to the template on any doubt."""
    template = build_narrative(ctx, summary)
    llm = get_llm()
    if not llm.is_configured:
        return template, "template"

    lang_name = {Language.ENGLISH: "English", Language.TAMIL: "Tamil", Language.HINDI: "Hindi"}[
        ctx.understanding.language
    ]
    try:
        result = await llm.complete(
            _SYNTH_SYSTEM,
            f"Language: {lang_name}\n\nAssessment to rewrite:\n{template}",
            max_tokens=420,
            temperature=0.3,
        )
    except LLMUnavailable as exc:
        logger.info("narrative LLM unavailable: %s", exc)
        return template, "template"

    offending = violates_safety_language(result.text)
    if offending:
        logger.warning("LLM narrative rejected for banned phrase: %r", offending)
        return template, "template"

    # Guard against fabricated numbers: every number in the narrative must
    # appear in the evidence-derived template.
    if _introduces_new_numbers(result.text, template):
        logger.warning("LLM narrative rejected: introduced numbers absent from evidence")
        return template, "template"

    return result.text, "llm"


_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def _introduces_new_numbers(candidate: str, source: str) -> bool:
    """True if the candidate contains a numeric value not present in the source.

    Rounding is tolerated (1.46 -> 1.5), invention is not.
    """
    source_nums = set(_NUM_RE.findall(source))
    source_rounded = {str(round(float(n))) for n in source_nums}
    for num in _NUM_RE.findall(candidate):
        if num in source_nums:
            continue
        try:
            if str(round(float(num))) in source_rounded:
                continue
            if any(abs(float(num) - float(s)) < 0.15 for s in source_nums):
                continue
        except ValueError:
            pass
        return True
    return False
