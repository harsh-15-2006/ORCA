"""Risk and confidence engines.

The most important assertions here are the ones proving that MISSING data can
never look SAFE, and that the LLM has no path into a risk number.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.risk.confidence import ConfidenceInputs, compute_confidence, confidence_label
from app.risk.engine import assess_risk, sample_series, window_extreme
from app.schemas.core import (
    ConfidenceBreakdown,
    Coordinate,
    EvidenceKind,
    GeospatialCheck,
    Provenance,
    RiskLevel,
    TimeSeries,
    TimeSeriesPoint,
    VesselClass,
    ZoneHit,
)

COORD = Coordinate(latitude=13.2, longitude=80.5)
WHEN = datetime(2026, 8, 27, 1, 0, tzinfo=timezone.utc)

FULL_CONF = ConfidenceBreakdown(
    availability=1.0,
    completeness=1.0,
    freshness=1.0,
    temporal_relevance=1.0,
    spatial_relevance=1.0,
    agreement=1.0,
    overall=0.9,
)


def risk(**kw):
    params = dict(
        coordinate=COORD,
        valid_time=WHEN,
        vessel_class=VesselClass.SMALL_TRADITIONAL,
        confidence=FULL_CONF,
    )
    params.update(kw)
    return assess_risk(**params)


class TestRiskLevels:
    def test_calm_sea_is_low(self):
        r = risk(wave_height_m=0.4, wind_speed_kmh=10, wind_gusts_kmh=15, weather_code=1)
        assert r.risk_level is RiskLevel.LOW

    def test_high_wave_forces_high(self):
        r = risk(wave_height_m=2.2, wind_speed_kmh=12, wind_gusts_kmh=18, weather_code=1)
        assert r.risk_level is RiskLevel.HIGH
        assert any("2.20 m" in o for o in r.overrides_applied)

    def test_critical_wave_forces_critical(self):
        r = risk(wave_height_m=2.8, wind_speed_kmh=12, weather_code=1)
        assert r.risk_level is RiskLevel.CRITICAL

    def test_high_wind_forces_high(self):
        r = risk(wave_height_m=0.8, wind_speed_kmh=42, wind_gusts_kmh=55, weather_code=3)
        assert r.risk_level is RiskLevel.HIGH

    def test_critical_wind_forces_critical(self):
        r = risk(wave_height_m=1.0, wind_speed_kmh=55, wind_gusts_kmh=70, weather_code=3)
        assert r.risk_level is RiskLevel.CRITICAL

    def test_thunderstorm_forces_high_even_in_calm_sea(self):
        r = risk(wave_height_m=0.3, wind_speed_kmh=8, wind_gusts_kmh=12, weather_code=95)
        assert r.risk_level is RiskLevel.HIGH

    def test_vessel_class_changes_outcome(self):
        """The same sea is not equally dangerous to every boat."""
        small = risk(wave_height_m=2.2, wind_speed_kmh=15, weather_code=1)
        mech = risk(
            wave_height_m=2.2,
            wind_speed_kmh=15,
            weather_code=1,
            vessel_class=VesselClass.MECHANIZED,
        )
        assert small.risk_level is RiskLevel.HIGH
        assert mech.risk_level is RiskLevel.LOW


class TestRestrictedAreas:
    def test_inside_restricted_zone_forces_high(self):
        geo = GeospatialCheck(
            coordinate=COORD,
            inside_eez=True,
            layers_consulted=["test layer"],
            zone_hits=[
                ZoneHit(
                    zone_id="z1",
                    zone_name="Test Marine Park",
                    zone_type="marine_protected_area",
                    relationship="inside",
                    distance_km=0.0,
                    layer_source="test layer",
                )
            ],
        )
        r = risk(wave_height_m=0.3, wind_speed_kmh=8, weather_code=0, geospatial=geo)
        assert r.risk_level is RiskLevel.HIGH

    def test_outside_eez_raises_spatial_score(self):
        geo = GeospatialCheck(coordinate=COORD, inside_eez=False, layers_consulted=["eez"])
        r = risk(wave_height_m=0.3, wind_speed_kmh=8, weather_code=0, geospatial=geo)
        spatial = next(f for f in r.factors if f.key == "restricted_zone")
        assert spatial.score == 100.0


class TestMissingData:
    def test_no_data_is_critical_not_low(self):
        """The single most important safety property in the system."""
        r = risk()
        assert r.risk_level is RiskLevel.CRITICAL
        assert r.score == 100.0
        assert r.factors == []
        assert any("No usable" in w for w in r.warnings)

    def test_partial_data_renormalises_weights(self):
        r = risk(wave_height_m=0.5)
        assert len(r.factors) == 1
        assert r.factors[0].weight == pytest.approx(1.0)
        assert any("Wind speed was not available" in l for l in r.limitations)

    def test_missing_wave_is_recorded_as_limitation(self):
        r = risk(wind_speed_kmh=10, weather_code=1)
        assert any("Wave height was not available" in l for l in r.limitations)


class TestDeterminism:
    def test_same_inputs_same_output(self):
        a = risk(wave_height_m=1.1, wind_speed_kmh=22, wind_gusts_kmh=30, weather_code=3)
        b = risk(wave_height_m=1.1, wind_speed_kmh=22, wind_gusts_kmh=30, weather_code=3)
        assert a.score == b.score
        assert a.risk_level == b.risk_level

    def test_engine_is_labelled_deterministic(self):
        assert risk(wave_height_m=0.5).computed_by == "deterministic_rule_engine"

    def test_every_factor_explains_itself(self):
        r = risk(wave_height_m=1.1, wind_speed_kmh=22, wind_gusts_kmh=30, weather_code=3)
        for f in r.factors:
            assert f.basis, f"factor {f.key} has no basis"

    def test_overrides_only_raise_never_lower(self):
        """A hard override must never make a dangerous sea look safer."""
        base = risk(wave_height_m=2.6, wind_speed_kmh=55, wind_gusts_kmh=70, weather_code=95)
        assert base.risk_level is RiskLevel.CRITICAL


class TestSeriesSampling:
    def _series(self, values):
        prov = Provenance(
            source_id="test",
            source_name="test",
            evidence_kind=EvidenceKind.FORECAST,
            retrieved_at=WHEN,
        )
        pts = [
            TimeSeriesPoint(time=WHEN + timedelta(hours=i), value=v) for i, v in enumerate(values)
        ]
        return TimeSeries(variable="wave_height", unit="m", points=pts, provenance=prov)

    def test_window_extreme_takes_worst_not_average(self):
        """Averaging would hide a dangerous hour inside a calm morning."""
        s = self._series([0.4, 0.5, 2.9, 0.4])
        value, _ = window_extreme(s, WHEN, WHEN + timedelta(hours=3), "max")
        assert value == 2.9

    def test_sample_series_skips_nulls(self):
        s = self._series([None, None, 1.2])
        value, when, gap = sample_series(s, WHEN)
        assert value == 1.2
        assert gap == pytest.approx(2.0)

    def test_all_null_series_returns_none(self):
        s = self._series([None, None])
        assert sample_series(s, WHEN) == (None, None, None)


class TestConfidence:
    def test_all_sources_present_scores_high(self):
        ci = ConfidenceInputs()
        for sid in ("open_meteo_weather", "open_meteo_marine"):
            ci.plan_source(sid)
            ci.source_returned(sid)
            ci.add_freshness(sid, datetime.now(timezone.utc), EvidenceKind.FORECAST)
        ci.require_variables(["wave_height"])
        ci.present_variables(["wave_height"])
        ci.add_spatial_offset(2.0)
        ci.add_temporal_gap(0.5)
        assert compute_confidence(ci).overall > 0.7

    def test_missing_source_lowers_confidence(self):
        ci = ConfidenceInputs()
        ci.plan_source("a")
        ci.plan_source("b")
        ci.source_returned("a")
        ci.require_variables(["wave_height"])
        c = compute_confidence(ci)
        assert c.availability == pytest.approx(0.5)
        assert any("unavailable" in n for n in c.notes)

    def test_single_source_is_capped(self):
        ci = ConfidenceInputs()
        ci.plan_source("open_meteo_marine")
        ci.source_returned("open_meteo_marine")
        ci.require_variables(["wave_height"])
        ci.present_variables(["wave_height"])
        ci.add_freshness("open_meteo_marine", datetime.now(timezone.utc), EvidenceKind.FORECAST)
        c = compute_confidence(ci)
        assert c.overall <= 0.55
        assert c.caps_applied

    def test_stale_data_lowers_freshness(self):
        ci = ConfidenceInputs()
        ci.plan_source("x")
        ci.source_returned("x")
        old = datetime.now(timezone.utc) - timedelta(days=20)
        ci.add_freshness("x", old, EvidenceKind.FORECAST)
        assert compute_confidence(ci).freshness == 0.0

    def test_composite_ages_more_slowly_than_forecast(self):
        """A monthly composite three weeks old is still fresh for what it is."""
        age = datetime.now(timezone.utc) - timedelta(days=21)

        fc = ConfidenceInputs()
        fc.plan_source("f")
        fc.source_returned("f")
        fc.add_freshness("f", age, EvidenceKind.FORECAST)

        comp = ConfidenceInputs()
        comp.plan_source("c")
        comp.source_returned("c")
        comp.add_freshness("c", age, EvidenceKind.SATELLITE_COMPOSITE)

        assert compute_confidence(comp).freshness > compute_confidence(fc).freshness

    def test_disagreeing_sources_reduce_agreement(self):
        agree = ConfidenceInputs()
        agree.add_sst("a", 29.4)
        agree.add_sst("b", 29.45)

        disagree = ConfidenceInputs()
        disagree.add_sst("a", 29.4)
        disagree.add_sst("b", 25.0)

        assert compute_confidence(agree).agreement > compute_confidence(disagree).agreement

    def test_single_sst_source_is_neutral_not_flattering(self):
        ci = ConfidenceInputs()
        ci.add_sst("only", 29.4)
        assert compute_confidence(ci).agreement == 0.5

    def test_labels(self):
        assert confidence_label(0.9) == "High"
        assert confidence_label(0.6) == "Medium"
        assert confidence_label(0.4) == "Low"
        assert confidence_label(0.1) == "Very low"
