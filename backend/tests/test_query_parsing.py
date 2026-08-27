"""Query understanding: English, Tamil, Hindi, and the awkward cases."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.schemas.core import Intent, Language, VesselClass
from app.services.query_parser import (
    detect_language,
    extract_locations,
    extract_radius_km,
    extract_time_range,
    parse_query,
)
from app.utils.units import IST

NOW = datetime(2026, 8, 26, 17, 0, tzinfo=timezone.utc)  # 22:30 IST


class TestLanguageDetection:
    def test_english(self):
        assert detect_language("Is it safe to fish near Chennai?") is Language.ENGLISH

    def test_tamil(self):
        assert detect_language("சென்னை கடல் நிலை என்ன?") is Language.TAMIL

    def test_hindi(self):
        assert detect_language("चेन्नई के पास मौसम कैसा है?") is Language.HINDI

    def test_mixed_script_prefers_indic(self):
        # A Tamil question containing a Latin place name is still Tamil.
        assert detect_language("Chennai கடல் நிலை") is Language.TAMIL


class TestIntent:
    @pytest.mark.parametrize(
        "text,expected",
        [
            ("Is it safe to fish near Chennai tomorrow morning?", Intent.SAFE_FISHING),
            ("Find potential fishing areas within 30 km of Chennai", Intent.FISHING_POTENTIAL),
            ("Show me areas near Rameswaram that should be avoided", Intent.AVOID_AREAS),
            ("Are there any restricted marine zones near Thoothukudi?", Intent.RESTRICTED_ZONES),
            ("What are the sea conditions between Chennai and Nagapattinam tomorrow?", Intent.ROUTE_CONDITIONS),
            ("Why is this area considered risky?", Intent.EXPLAIN_RISK),
        ],
    )
    def test_english_intents(self, text, expected):
        assert parse_query(text, now_utc=NOW).intent is expected

    def test_tamil_safety_question(self):
        q = "இன்று சென்னைக்கு அருகில் மீன்பிடிக்க பாதுகாப்பான பகுதி எது?"
        assert parse_query(q, now_utc=NOW).intent is Intent.SAFE_FISHING

    def test_hindi_safety_question(self):
        # Regression: 'मछली' (fish) must not outrank 'सुरक्षित' (safe).
        q = "क्या कल सुबह चेन्नई के पास मछली पकड़ना सुरक्षित है?"
        assert parse_query(q, now_utc=NOW).intent is Intent.SAFE_FISHING

    def test_safety_outranks_opportunity(self):
        """Safety must dominate convenience in intent selection too."""
        u = parse_query("Is it safe to go fishing near Chennai?", now_utc=NOW)
        assert u.intent is Intent.SAFE_FISHING


class TestLocation:
    def test_english_name(self):
        u = parse_query("conditions near Nagapattinam", now_utc=NOW)
        assert u.location is not None
        assert u.location.name == "Nagapattinam"
        assert u.location.coordinate.latitude == pytest.approx(10.76377, abs=1e-4)

    def test_tamil_name_resolves(self):
        u = parse_query("சென்னை கடல் நிலை", now_utc=NOW)
        assert u.location is not None
        assert u.location.coordinate.latitude == pytest.approx(13.0827, abs=1e-3)

    def test_hindi_name_resolves(self):
        u = parse_query("रामेश्वरम के पास लहरें", now_utc=NOW)
        assert u.location is not None
        assert u.location.coordinate.latitude == pytest.approx(9.2885, abs=1e-3)

    def test_alias_resolves(self):
        assert extract_locations("weather in Tuticorin")[0]["id"] == "thoothukudi"

    def test_missing_location_requests_clarification(self):
        u = parse_query("Is it safe to go fishing tomorrow?", now_utc=NOW)
        assert u.location is None
        assert u.needs_clarification is True
        assert u.clarification_question

    def test_clarification_is_localised(self):
        u = parse_query("நாளை பாதுகாப்பானதா?", now_utc=NOW)
        assert u.needs_clarification is True
        # Must not fall back to English for a Tamil user.
        assert any("஀" <= ch <= "௿" for ch in u.clarification_question)

    def test_ambiguous_multiple_locations_returns_ordered(self):
        locs = extract_locations("between Chennai and Nagapattinam")
        assert [l["id"] for l in locs] == ["chennai", "nagapattinam"]

    def test_llm_cannot_inject_coordinates(self):
        """Coordinates always come from the gazetteer, never free text."""
        u = parse_query("conditions at Chennai", now_utc=NOW)
        assert u.location.source == "ORCA curated Indian coastal gazetteer"


class TestTime:
    def test_tomorrow_morning_english(self):
        tr = extract_time_range("tomorrow morning", Language.ENGLISH, NOW)
        assert tr is not None
        start_ist = tr.start.astimezone(IST)
        assert start_ist.hour == 4
        assert start_ist.day == 27

    def test_tomorrow_morning_hindi(self):
        tr = extract_time_range("कल सुबह", Language.HINDI, NOW)
        assert tr is not None
        assert tr.start.astimezone(IST).hour == 4

    def test_today_tamil(self):
        tr = extract_time_range("இன்று", Language.TAMIL, NOW)
        assert tr is not None
        assert tr.start.astimezone(IST).day == 26

    def test_missing_time_returns_none(self):
        assert extract_time_range("near Chennai", Language.ENGLISH, NOW) is None

    def test_times_are_stored_in_utc(self):
        tr = extract_time_range("tomorrow morning", Language.ENGLISH, NOW)
        assert tr.start.tzinfo is not None
        assert tr.start.utcoffset().total_seconds() == 0

    def test_daypart_already_past_rolls_to_tomorrow(self):
        # At 22:30 IST the morning window has passed, so 'morning' means tomorrow.
        tr = extract_time_range("morning", Language.ENGLISH, NOW)
        assert tr.start.astimezone(IST).day == 27


class TestRadiusAndVessel:
    def test_km_radius(self):
        assert extract_radius_km("within 30 km of Chennai") == 30.0

    def test_nautical_miles_converted(self):
        assert extract_radius_km("within 10 nm") == pytest.approx(18.52, abs=0.01)

    def test_no_radius(self):
        assert extract_radius_km("near Chennai") is None

    def test_vessel_default_and_override(self):
        assert parse_query("near Chennai", now_utc=NOW).vessel_class is VesselClass.SMALL_TRADITIONAL
        assert (
            parse_query("trawler near Chennai", now_utc=NOW).vessel_class is VesselClass.MECHANIZED
        )


def test_parse_never_raises_on_junk():
    """Understanding must degrade, not explode."""
    for junk in ["", "   ", "!!!???", "12345", "a" * 500, "🐟🐟🐟"]:
        u = parse_query(junk, now_utc=NOW)
        assert u.language in Language
        assert u.intent in Intent
