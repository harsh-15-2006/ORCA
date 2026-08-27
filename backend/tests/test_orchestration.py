"""Planner task graphs, agent failure recovery, safety language, and PFZ refusal.

These tests use stubbed data sources so they run offline and deterministically.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.agents.base import Agent, AgentContext
from app.agents.interaction import (
    _introduces_new_numbers,
    build_narrative,
    build_summary,
    violates_safety_language,
)
from app.agents.planning import DataDiscoveryAgent, PlannerAgent
from app.risk.pfz import evaluate_cells
from app.schemas.core import (
    AgentName,
    AgentStatus,
    ConfidenceBreakdown,
    Coordinate,
    Intent,
    Language,
    QueryUnderstanding,
    RiskLevel,
    VesselClass,
)
from app.services.query_parser import parse_query

CONF = ConfidenceBreakdown(
    availability=1.0,
    completeness=1.0,
    freshness=1.0,
    temporal_relevance=1.0,
    spatial_relevance=1.0,
    agreement=1.0,
    overall=0.8,
)


def make_ctx(question: str) -> AgentContext:
    return AgentContext(
        request_id="t",
        conversation_id="t",
        analysis_id="t",
        understanding=parse_query(question),
    )


class TestPlanner:
    @pytest.mark.asyncio
    async def test_fishing_query_includes_ocean_science(self):
        ctx = make_ctx("Find potential fishing areas within 30 km of Chennai")
        await PlannerAgent().execute(ctx)
        graph = ctx.scratch["task_graph"]
        assert AgentName.OCEAN_ANALYTICS in graph.agents
        assert ctx.scratch["needs_ocean_science"] is True

    @pytest.mark.asyncio
    async def test_restricted_zone_query_skips_ocean_physics(self):
        """Do not call ocean datasets a boundary question does not need."""
        ctx = make_ctx("Are there any restricted marine zones near Thoothukudi?")
        await PlannerAgent().execute(ctx)
        graph = ctx.scratch["task_graph"]
        assert AgentName.GEOSPATIAL_REASONING in graph.agents
        assert AgentName.OCEAN_ANALYTICS not in graph.agents
        assert AgentName.WEATHER_INTELLIGENCE not in graph.agents

    @pytest.mark.asyncio
    async def test_plain_conditions_query_skips_ocean_science(self):
        ctx = make_ctx("What are the sea conditions near Chennai?")
        await PlannerAgent().execute(ctx)
        assert ctx.scratch["needs_ocean_science"] is False

    @pytest.mark.asyncio
    async def test_graph_is_not_identical_for_every_query(self):
        a = make_ctx("Find potential fishing areas within 30 km of Chennai")
        b = make_ctx("Are there any restricted marine zones near Thoothukudi?")
        await PlannerAgent().execute(a)
        await PlannerAgent().execute(b)
        assert set(a.scratch["task_graph"].agents) != set(b.scratch["task_graph"].agents)

    @pytest.mark.asyncio
    async def test_stages_respect_dependencies(self):
        ctx = make_ctx("Is it safe to fish near Chennai tomorrow morning?")
        await PlannerAgent().execute(ctx)
        stages = ctx.scratch["task_graph"].stages()
        flat = [a for stage in stages for a in stage]
        assert flat.index(AgentName.DATA_DISCOVERY) < flat.index(AgentName.WEATHER_INTELLIGENCE)
        assert flat.index(AgentName.RISK_ASSESSMENT) < flat.index(AgentName.VISUALIZATION)

    @pytest.mark.asyncio
    async def test_independent_agents_share_a_stage(self):
        """Parallelism is real: collectors sit in one stage."""
        ctx = make_ctx("Is it safe to fish near Chennai tomorrow morning?")
        await PlannerAgent().execute(ctx)
        stages = ctx.scratch["task_graph"].stages()
        assert any(len(s) > 1 for s in stages), "no stage runs agents concurrently"


class TestDiscovery:
    @pytest.mark.asyncio
    async def test_selects_from_registry_by_category(self):
        ctx = make_ctx("Find potential fishing areas within 30 km of Chennai")
        result = await DataDiscoveryAgent().execute(ctx)
        assert result.status is AgentStatus.COMPLETED
        assert "noaa_erddap_chlorophyll" in result.data["selected"]

    @pytest.mark.asyncio
    async def test_boundary_query_does_not_select_chlorophyll(self):
        ctx = make_ctx("Are there any restricted marine zones near Thoothukudi?")
        result = await DataDiscoveryAgent().execute(ctx)
        assert "noaa_erddap_chlorophyll" not in result.data["selected"]

    @pytest.mark.asyncio
    async def test_unconfigured_credentialed_source_excluded_not_faked(self):
        ctx = make_ctx("Find potential fishing areas within 30 km of Chennai")
        result = await DataDiscoveryAgent().execute(ctx)
        # Without CMEMS credentials Copernicus must be excluded, never substituted.
        assert "copernicus_marine" not in result.data["selected"]


class TestAgentFailureRecovery:
    @pytest.mark.asyncio
    async def test_exception_becomes_failed_result_not_a_crash(self):
        class Exploding(Agent):
            name = AgentName.WEATHER_INTELLIGENCE
            label = "Exploding"

            async def run(self, ctx):
                raise RuntimeError("upstream on fire")

        ctx = make_ctx("Is it safe to fish near Chennai?")
        result = await Exploding().execute(ctx)
        assert result.status is AgentStatus.FAILED
        assert "RuntimeError" in (result.error or "")
        assert ctx.results[AgentName.WEATHER_INTELLIGENCE].status is AgentStatus.FAILED

    @pytest.mark.asyncio
    async def test_failure_message_is_safe(self):
        class Leaky(Agent):
            name = AgentName.OCEAN_ANALYTICS
            label = "Leaky"

            async def run(self, ctx):
                raise RuntimeError("x" * 5000)

        result = await Leaky().execute(make_ctx("conditions near Chennai"))
        assert len(result.error) < 260

    @pytest.mark.asyncio
    async def test_duration_is_measured_not_invented(self):
        class Quick(Agent):
            name = AgentName.PLANNER
            label = "Quick"

            async def run(self, ctx):
                return self.ok("done")

        result = await Quick().execute(make_ctx("conditions near Chennai"))
        assert result.duration_ms is not None and result.duration_ms >= 0
        assert result.finished_at >= result.started_at


class TestSafetyLanguage:
    @pytest.mark.parametrize(
        "text",
        [
            "It is 100% safe to go out today.",
            "This area is guaranteed safe.",
            "You can safely travel to the fishing ground.",
            "Conditions are perfectly safe.",
            "There is no risk today.",
            "It is safe to fish near Chennai.",
        ],
    )
    def test_banned_phrases_detected(self, text):
        assert violates_safety_language(text) is not None

    @pytest.mark.parametrize(
        "text",
        [
            "Conditions appear favourable based on available data.",
            "Moderate risk detected - exercise caution.",
            "Avoid this area based on the current risk rules.",
            "High risk - going to sea is not advised.",
        ],
    )
    def test_approved_phrases_pass(self, text):
        assert violates_safety_language(text) is None

    def test_template_narrative_never_uses_banned_language(self):
        ctx = make_ctx("Is it safe to fish near Chennai tomorrow morning?")
        from app.risk.engine import assess_risk

        for wave, wind in [(0.3, 8.0), (1.2, 25.0), (2.4, 45.0), (3.5, 60.0)]:
            ctx.scratch["risk"] = assess_risk(
                coordinate=Coordinate(latitude=13.2, longitude=80.5),
                valid_time=datetime.now(timezone.utc),
                vessel_class=VesselClass.SMALL_TRADITIONAL,
                wave_height_m=wave,
                wind_speed_kmh=wind,
                weather_code=2,
                confidence=CONF,
            )
            summary = build_summary(ctx)
            assert violates_safety_language(build_narrative(ctx, summary)) is None


class TestNumberGuard:
    def test_detects_fabricated_number(self):
        assert _introduces_new_numbers("Wave height is 3.5 m", "Wave height is 0.8 m") is True

    def test_allows_rounding(self):
        assert _introduces_new_numbers("about 1 m", "1.02 m") is False

    def test_allows_exact_repetition(self):
        assert _introduces_new_numbers("0.82 m and 12 km/h", "0.82 m, 12 km/h") is False


class TestPFZRefusal:
    def test_refuses_without_any_ocean_data(self):
        result = evaluate_cells(
            centre=Coordinate(latitude=13.2, longitude=80.5),
            candidates=[(13.2, 80.5), (13.3, 80.6)],
            sst_field=None,
            chl_field=None,
        )
        assert result.sufficient_data is False
        assert "Insufficient data" in (result.insufficient_reason or "")
        assert result.ranked == []

    def test_never_claims_to_be_official(self):
        result = evaluate_cells(
            centre=Coordinate(latitude=13.2, longitude=80.5),
            candidates=[(13.2, 80.5)],
            sst_field=None,
            chl_field=None,
        )
        assert result.is_official_advisory is False
        assert result.label == "ORCA-derived potential fishing zone indicator"
        assert "not an official government fishing advisory" in result.methodology_note


class TestSummaryLocalisation:
    def test_numbers_identical_across_languages(self):
        """Translation must never change a measurement."""
        from app.risk.engine import assess_risk

        outputs = {}
        for lang in (Language.ENGLISH, Language.TAMIL, Language.HINDI):
            ctx = make_ctx("Is it safe to fish near Chennai tomorrow morning?")
            ctx.understanding.language = lang
            ctx.scratch["risk"] = assess_risk(
                coordinate=Coordinate(latitude=13.2, longitude=80.5),
                valid_time=datetime.now(timezone.utc),
                vessel_class=VesselClass.SMALL_TRADITIONAL,
                wave_height_m=0.82,
                wind_speed_kmh=12.1,
                weather_code=2,
                confidence=CONF,
            )
            summary = build_summary(ctx)
            outputs[lang] = {w["label"]: w["value"] for w in summary.why}

        wave_values = [
            next(v for k, v in vals.items() if "0.82" in v) for vals in outputs.values()
        ]
        assert len(set(wave_values)) == 1, "wave value changed between languages"

    def test_headline_is_translated(self):
        from app.risk.engine import assess_risk

        headlines = set()
        for lang in (Language.ENGLISH, Language.TAMIL, Language.HINDI):
            ctx = make_ctx("Is it safe to fish near Chennai tomorrow morning?")
            ctx.understanding.language = lang
            ctx.scratch["risk"] = assess_risk(
                coordinate=Coordinate(latitude=13.2, longitude=80.5),
                valid_time=datetime.now(timezone.utc),
                vessel_class=VesselClass.SMALL_TRADITIONAL,
                wave_height_m=0.82,
                wind_speed_kmh=12.1,
                weather_code=2,
                confidence=CONF,
            )
            headlines.add(build_summary(ctx).headline)
        assert len(headlines) == 3, "headline was not localised"
