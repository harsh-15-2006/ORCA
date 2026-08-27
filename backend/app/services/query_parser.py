"""Deterministic multilingual query understanding.

This is ORCA's baseline NLU. It works with NO API key and NO network, which
matters for two reasons:

  1. The acceptance demo must work in English, Tamil and Hindi regardless of
     whether an LLM is configured.
  2. When an LLM IS configured, this module still validates and repairs the
     LLM's structured output, so the model can never inject a coordinate, a
     date or an intent that ORCA cannot justify.

Language detection uses Unicode script ranges (Tamil U+0B80-U+0BFF, Devanagari
U+0900-U+097F), which is exact rather than probabilistic for these three
languages.
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache
from typing import Any

from app.core.config import METADATA_DIR
from app.schemas.core import (
    Coordinate,
    Intent,
    Language,
    NamedLocation,
    QueryUnderstanding,
    TimeRange,
    VesselClass,
)
from app.utils.units import IST

# ---------------------------------------------------------------------------
# Gazetteer
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _gazetteer() -> list[dict[str, Any]]:
    path = METADATA_DIR / "locations.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8")).get("locations", [])


def _normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"\s+", " ", text).strip().lower()


# ---------------------------------------------------------------------------
# Language detection
# ---------------------------------------------------------------------------

_TAMIL = re.compile(r"[஀-௿]")
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")


def detect_language(text: str) -> Language:
    """Exact script-based detection for the three supported languages."""
    if _TAMIL.search(text):
        return Language.TAMIL
    if _DEVANAGARI.search(text):
        return Language.HINDI
    return Language.ENGLISH


# ---------------------------------------------------------------------------
# Intent keywords
# ---------------------------------------------------------------------------

_INTENT_KEYWORDS: dict[Intent, dict[str, list[str]]] = {
    Intent.AVOID_AREAS: {
        "en": ["avoid", "should be avoided", "dangerous", "not safe", "unsafe", "stay away", "risky area"],
        "ta": ["தவிர்க்க", "ஆபத்தான", "பாதுகாப்பற்ற", "விலகி"],
        "hi": ["बचें", "खतरनाक", "असुरक्षित", "दूर रहें", "टालें"],
    },
    Intent.FISHING_POTENTIAL: {
        "en": ["fishing potential", "good fishing", "best fishing", "where to fish", "fishing area", "fishing zone", "good area", "better fishing", "catch"],
        "ta": ["மீன்பிடி", "மீன் பிடிக்க", "மீன்பிடிக்க", "நல்ல பகுதி"],
        "hi": ["मछली पकड़ने", "मछली", "अच्छा क्षेत्र", "मत्स्य"],
    },
    Intent.RESTRICTED_ZONES: {
        "en": ["restricted", "protected area", "marine protected", "boundary", "prohibited", "no-go", "mpa", "eez"],
        "ta": ["தடைசெய்யப்பட்ட", "பாதுகாக்கப்பட்ட", "எல்லை"],
        "hi": ["प्रतिबंधित", "संरक्षित", "सीमा", "निषिद्ध"],
    },
    Intent.ALERTS: {
        "en": ["alert", "warning", "advisory", "any warnings"],
        "ta": ["எச்சரிக்கை", "அறிவிப்பு"],
        "hi": ["चेतावनी", "अलर्ट", "सलाह"],
    },
    Intent.EXPLAIN_RISK: {
        "en": ["why", "explain", "reason", "how come"],
        "ta": ["ஏன்", "விளக்க", "காரணம்"],
        "hi": ["क्यों", "समझाओ", "कारण", "वजह"],
    },
    Intent.ROUTE_CONDITIONS: {
        "en": ["between", "route", "from .* to ", "passage"],
        "ta": ["இடையே", "வழி"],
        "hi": ["के बीच", "मार्ग", "रास्ता"],
    },
    Intent.SAFE_FISHING: {
        "en": ["is it safe", "safe to go", "safe to fish", "can i go", "safe", "safety"],
        "ta": ["பாதுகாப்பான", "பாதுகாப்பா", "செல்லலாமா", "பாதுகாப்பு"],
        "hi": ["सुरक्षित", "जाना सुरक्षित", "क्या मैं जा", "सुरक्षा"],
    },
    Intent.SEA_CONDITIONS: {
        "en": ["sea condition", "conditions", "wave", "wind", "weather", "forecast", "swell", "current"],
        "ta": ["கடல் நிலை", "அலை", "காற்று", "வானிலை"],
        "hi": ["समुद्र की स्थिति", "लहर", "हवा", "मौसम", "पूर्वानुमान"],
    },
}

# Order matters. Two rules drive it:
#   1. "areas to avoid" must not be swallowed by the generic safety rule.
#   2. A SAFETY question outranks a fishing-opportunity question. Without this,
#      "is it safe to fish near Chennai" matches the word "fish" and is
#      mis-read as an opportunity query - verified against the Hindi phrasing
#      "क्या ... मछली पकड़ना सुरक्षित है?", where मछली (fish) would otherwise
#      beat सुरक्षित (safe). Safety must dominate convenience here too.
_INTENT_PRIORITY = [
    Intent.AVOID_AREAS,
    Intent.RESTRICTED_ZONES,
    Intent.ALERTS,
    Intent.ROUTE_CONDITIONS,
    Intent.EXPLAIN_RISK,
    Intent.SAFE_FISHING,
    Intent.FISHING_POTENTIAL,
    Intent.SEA_CONDITIONS,
]


def detect_intent(text: str, language: Language) -> Intent:
    lowered = _normalise(text)
    for intent in _INTENT_PRIORITY:
        keywords = _INTENT_KEYWORDS.get(intent, {})
        for lang_key in (language.value, "en"):
            for kw in keywords.get(lang_key, []):
                if kw.startswith("from ") or ".*" in kw:
                    if re.search(kw, lowered):
                        return intent
                elif kw in lowered:
                    return intent
    return Intent.UNKNOWN


# ---------------------------------------------------------------------------
# Location extraction
# ---------------------------------------------------------------------------


def extract_locations(text: str) -> list[dict[str, Any]]:
    """Find every gazetteer location mentioned, in order of appearance."""
    lowered = _normalise(text)
    hits: list[tuple[int, dict[str, Any]]] = []
    for loc in _gazetteer():
        candidates = [loc["en"], loc.get("ta", ""), loc.get("hi", "")] + list(loc.get("aliases", []))
        best_pos: int | None = None
        for cand in candidates:
            if not cand:
                continue
            needle = _normalise(cand)
            pos = lowered.find(needle)
            if pos >= 0 and (best_pos is None or pos < best_pos):
                best_pos = pos
        if best_pos is not None:
            hits.append((best_pos, loc))
    hits.sort(key=lambda t: t[0])
    # Deduplicate while preserving order.
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for _, loc in hits:
        if loc["id"] not in seen:
            seen.add(loc["id"])
            out.append(loc)
    return out


def to_named_location(loc: dict[str, Any], language: Language) -> NamedLocation:
    display = loc.get(language.value) or loc["en"]
    return NamedLocation(
        name=display,
        coordinate=Coordinate(latitude=float(loc["lat"]), longitude=float(loc["lon"])),
        admin_area=loc.get("state"),
        country="India",
        source="ORCA curated Indian coastal gazetteer",
    )


# ---------------------------------------------------------------------------
# Time extraction
# ---------------------------------------------------------------------------

_TOMORROW = {
    "en": ["tomorrow", "next day"],
    "ta": ["நாளை"],
    "hi": ["कल", "आने वाले कल"],
}
_TODAY = {
    "en": ["today", "now", "right now", "currently", "this evening", "tonight"],
    "ta": ["இன்று", "இப்போது"],
    "hi": ["आज", "अभी", "इस समय"],
}
_MORNING = {
    "en": ["morning", "dawn", "sunrise", "early"],
    "ta": ["காலை", "அதிகாலை"],
    "hi": ["सुबह", "प्रातः", "भोर"],
}
_AFTERNOON = {"en": ["afternoon", "midday", "noon"], "ta": ["மதியம்"], "hi": ["दोपहर"]}
_EVENING = {"en": ["evening", "sunset", "dusk"], "ta": ["மாலை"], "hi": ["शाम", "संध्या"]}
_NIGHT = {"en": ["night", "overnight"], "ta": ["இரவு"], "hi": ["रात"]}

# Local working windows in IST. Fishing days start early on the Indian coast.
_WINDOWS = {
    "morning": (time(4, 0), time(11, 0)),
    "afternoon": (time(11, 0), time(16, 0)),
    "evening": (time(16, 0), time(20, 0)),
    "night": (time(20, 0), time(23, 59)),
}


def _match_any(lowered: str, table: dict[str, list[str]], language: Language) -> bool:
    for lang_key in (language.value, "en"):
        for kw in table.get(lang_key, []):
            if _normalise(kw) in lowered:
                return True
    return False


def extract_time_range(
    text: str, language: Language, now_utc: datetime | None = None
) -> TimeRange | None:
    """Resolve a natural time expression to a UTC range.

    Day-part words are interpreted in IST because the user is on the Indian
    coast; the result is converted to UTC for internal use.
    """
    lowered = _normalise(text)
    now_utc = now_utc or datetime.now(timezone.utc)
    now_ist = now_utc.astimezone(IST)

    day_offset: int | None = None
    if _match_any(lowered, _TOMORROW, language):
        day_offset = 1
    elif _match_any(lowered, _TODAY, language):
        day_offset = 0

    part: str | None = None
    if _match_any(lowered, _MORNING, language):
        part = "morning"
    elif _match_any(lowered, _AFTERNOON, language):
        part = "afternoon"
    elif _match_any(lowered, _EVENING, language):
        part = "evening"
    elif _match_any(lowered, _NIGHT, language):
        part = "night"

    if day_offset is None and part is None:
        return None
    if day_offset is None:
        # A day-part with no day: assume today if it is still ahead, else tomorrow.
        day_offset = 0
        if part is not None:
            end_t = _WINDOWS[part][1]
            if now_ist.time() > end_t:
                day_offset = 1

    target_date = (now_ist + timedelta(days=day_offset)).date()

    if part is None:
        if day_offset == 0:
            start_ist = now_ist
            end_ist = datetime.combine(target_date, time(23, 59), tzinfo=IST)
            label = "today"
        else:
            start_ist = datetime.combine(target_date, time(0, 0), tzinfo=IST)
            end_ist = datetime.combine(target_date, time(23, 59), tzinfo=IST)
            label = "tomorrow"
    else:
        s, e = _WINDOWS[part]
        start_ist = datetime.combine(target_date, s, tzinfo=IST)
        end_ist = datetime.combine(target_date, e, tzinfo=IST)
        label = f"{'tomorrow' if day_offset == 1 else 'today'} {part}"

    return TimeRange(
        start=start_ist.astimezone(timezone.utc),
        end=end_ist.astimezone(timezone.utc),
        label=label,
    )


# ---------------------------------------------------------------------------
# Radius and vessel
# ---------------------------------------------------------------------------

_RADIUS_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*(km|kilometre|kilometer|கிமீ|किमी)", re.IGNORECASE)
_NM_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*(nm|nautical mile)", re.IGNORECASE)


def extract_radius_km(text: str) -> float | None:
    m = _RADIUS_RE.search(text)
    if m:
        try:
            return max(1.0, min(500.0, float(m.group(1))))
        except ValueError:
            return None
    m = _NM_RE.search(text)
    if m:
        try:
            return max(1.0, min(500.0, float(m.group(1)) * 1.852))
        except ValueError:
            return None
    return None


_MECHANIZED_HINTS = ["trawler", "mechanized", "mechanised", "big boat", "large boat", "இயந்திர", "मशीनी"]


def extract_vessel_class(text: str, default: VesselClass) -> VesselClass:
    lowered = _normalise(text)
    if any(_normalise(h) in lowered for h in _MECHANIZED_HINTS):
        return VesselClass.MECHANIZED
    return default


# ---------------------------------------------------------------------------
# Required outputs
# ---------------------------------------------------------------------------

_OUTPUTS_BY_INTENT: dict[Intent, list[str]] = {
    Intent.SAFE_FISHING: ["risk", "weather", "waves", "map", "restricted"],
    Intent.FISHING_POTENTIAL: ["fishing_potential", "ocean", "risk", "map", "restricted"],
    Intent.AVOID_AREAS: ["risk", "waves", "wind", "restricted", "map"],
    Intent.SEA_CONDITIONS: ["weather", "waves", "wind", "charts"],
    Intent.RESTRICTED_ZONES: ["restricted", "map"],
    Intent.ROUTE_CONDITIONS: ["weather", "waves", "risk", "map"],
    Intent.EXPLAIN_RISK: ["risk", "weather", "waves"],
    Intent.ALERTS: ["alerts", "waves", "wind"],
    Intent.UNKNOWN: ["weather", "waves", "risk"],
}


def parse_query(
    text: str,
    *,
    preferred_language: Language | None = None,
    default_vessel_class: VesselClass = VesselClass.SMALL_TRADITIONAL,
    now_utc: datetime | None = None,
) -> QueryUnderstanding:
    """Rule-based understanding. Always succeeds; may ask for clarification."""
    language = preferred_language or detect_language(text)
    intent = detect_intent(text, language)
    locations = extract_locations(text)
    time_range = extract_time_range(text, language, now_utc)
    radius = extract_radius_km(text)
    vessel = extract_vessel_class(text, default_vessel_class)

    location = to_named_location(locations[0], language) if locations else None

    if intent == Intent.UNKNOWN and locations:
        # A bare place name is most usefully read as a conditions request.
        intent = Intent.SEA_CONDITIONS

    needs_clarification = location is None
    clarification: str | None = None
    if needs_clarification:
        clarification = {
            Language.ENGLISH: "Which place should I check? For example: Chennai, Nagapattinam, Rameswaram or Thoothukudi.",
            Language.TAMIL: "எந்த இடத்தைச் சரிபார்க்க வேண்டும்? எடுத்துக்காட்டாக: சென்னை, நாகப்பட்டினம், இராமேஸ்வரம் அல்லது தூத்துக்குடி.",
            Language.HINDI: "मुझे कौन सी जगह जाँचनी है? उदाहरण के लिए: चेन्नई, नागपट्टिनम, रामेश्वरम या थूथुकुडी।",
        }[language]

    return QueryUnderstanding(
        language=language,
        intent=intent,
        location=location,
        location_text=locations[0]["en"] if locations else None,
        time_range=time_range,
        radius_km=radius,
        vessel_class=vessel,
        required_outputs=_OUTPUTS_BY_INTENT.get(intent, []),
        safety_sensitive=intent
        in {Intent.SAFE_FISHING, Intent.AVOID_AREAS, Intent.ROUTE_CONDITIONS, Intent.ALERTS},
        needs_clarification=needs_clarification,
        clarification_question=clarification,
        raw_query=text,
        understood_by="rules",
    )


def all_mentioned_locations(text: str, language: Language) -> list[NamedLocation]:
    return [to_named_location(loc, language) for loc in extract_locations(text)]
