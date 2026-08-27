"""Agent 2 - Planner, and Agent 3 - Marine Data Discovery."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.agents.base import Agent, AgentContext
from app.core.config import get_source_registry, get_settings
from app.schemas.core import AgentName, AgentResult, Intent, SourceStatus


@dataclass
class TaskNode:
    """One node in the execution graph."""

    agent: AgentName
    reason: str
    depends_on: list[AgentName] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "agent": self.agent.value,
            "reason": self.reason,
            "depends_on": [d.value for d in self.depends_on],
        }


@dataclass
class TaskGraph:
    nodes: list[TaskNode]

    @property
    def agents(self) -> list[AgentName]:
        return [n.agent for n in self.nodes]

    def stages(self) -> list[list[AgentName]]:
        """Topologically ordered stages; agents within a stage run in parallel."""
        remaining = {n.agent: set(n.depends_on) for n in self.nodes}
        present = set(remaining)
        # Dependencies outside the graph are already satisfied.
        for agent, deps in remaining.items():
            remaining[agent] = deps & present

        stages: list[list[AgentName]] = []
        done: set[AgentName] = set()
        while remaining:
            ready = [a for a, deps in remaining.items() if deps <= done]
            if not ready:
                # Cycle guard: emit the rest sequentially rather than hanging.
                ready = list(remaining)
            stages.append(ready)
            done |= set(ready)
            for a in ready:
                remaining.pop(a, None)
        return stages

    def to_dict(self) -> dict:
        return {
            "nodes": [n.to_dict() for n in self.nodes],
            "stages": [[a.value for a in stage] for stage in self.stages()],
        }


class PlannerAgent(Agent):
    """Decides which agents are actually required for THIS question.

    Deliberately does not invoke everything every time. A pure sea-conditions
    question does not need the chlorophyll pipeline; a fishing-potential
    question does.
    """

    name = AgentName.PLANNER
    label = "Planner"

    async def run(self, ctx: AgentContext) -> AgentResult:
        u = ctx.understanding
        intent = u.intent
        nodes: list[TaskNode] = [
            TaskNode(AgentName.DATA_DISCOVERY, "Select appropriate sources from the registry.")
        ]

        needs_weather = True
        needs_ocean_forecast = True
        needs_ocean_science = intent == Intent.FISHING_POTENTIAL
        needs_geospatial = intent in {
            Intent.SAFE_FISHING,
            Intent.FISHING_POTENTIAL,
            Intent.AVOID_AREAS,
            Intent.RESTRICTED_ZONES,
            Intent.ROUTE_CONDITIONS,
        }
        # Risk scoring is pure computation over data the other agents already
        # fetched, so it is included wherever a risk level is meaningful to
        # show. SEA_CONDITIONS is included because the conditions dashboard
        # presents a risk level alongside wind and waves; without it the card
        # would have nothing to render.
        needs_risk = intent in {
            Intent.SAFE_FISHING,
            Intent.FISHING_POTENTIAL,
            Intent.AVOID_AREAS,
            Intent.ROUTE_CONDITIONS,
            Intent.EXPLAIN_RISK,
            Intent.ALERTS,
            Intent.SEA_CONDITIONS,
        }

        if intent == Intent.RESTRICTED_ZONES:
            # A pure boundary question needs no ocean physics at all.
            needs_weather = False
            needs_ocean_forecast = False

        if needs_weather:
            nodes.append(
                TaskNode(
                    AgentName.WEATHER_INTELLIGENCE,
                    "Wind, gusts and weather drive small-craft safety.",
                    [AgentName.DATA_DISCOVERY],
                )
            )
        if needs_ocean_forecast:
            nodes.append(
                TaskNode(
                    AgentName.OCEAN_ANALYTICS,
                    (
                        "Waves, currents and SST"
                        + (", plus chlorophyll and thermal fronts for the fishing-potential indicator."
                           if needs_ocean_science else ".")
                    ),
                    [AgentName.DATA_DISCOVERY],
                )
            )
        if needs_geospatial:
            nodes.append(
                TaskNode(
                    AgentName.GEOSPATIAL_REASONING,
                    "Check EEZ, coastline distance and any mapped restricted areas.",
                    [AgentName.DATA_DISCOVERY],
                )
            )

        if needs_risk:
            deps = [a for a in (
                AgentName.WEATHER_INTELLIGENCE if needs_weather else None,
                AgentName.OCEAN_ANALYTICS if needs_ocean_forecast else None,
                AgentName.GEOSPATIAL_REASONING if needs_geospatial else None,
            ) if a is not None]
            nodes.append(
                TaskNode(AgentName.RISK_ASSESSMENT, "Deterministic risk scoring.", deps)
            )

        viz_deps = [n.agent for n in nodes if n.agent != AgentName.DATA_DISCOVERY]
        nodes.append(
            TaskNode(AgentName.VISUALIZATION, "Build map layers, charts and evidence cards.", viz_deps)
        )

        graph = TaskGraph(nodes)
        ctx.scratch["task_graph"] = graph
        ctx.scratch["needs_ocean_science"] = needs_ocean_science

        stage_text = " -> ".join(
            "[" + ", ".join(a.value for a in stage) + "]" for stage in graph.stages()
        )
        return self.ok(
            f"Planned {len(nodes)} tasks for intent '{intent.value}'.",
            detail_lines=[
                f"{n.agent.value}: {n.reason}" for n in nodes
            ]
            + [f"Execution stages: {stage_text}"],
            data={"task_graph": graph.to_dict()},
        )


class DataDiscoveryAgent(Agent):
    """Agent 3 - queries ORCA's machine-readable source registry.

    The LLM is never asked which sources exist. Selection is driven entirely by
    the registry's declared categories and verification status.
    """

    name = AgentName.DATA_DISCOVERY
    label = "Marine Data Discovery"

    _CATEGORIES_BY_INTENT: dict[Intent, list[str]] = {
        Intent.SAFE_FISHING: ["weather", "wind", "marine_forecast", "wave_height", "boundaries"],
        Intent.FISHING_POTENTIAL: [
            "marine_forecast", "sea_surface_temperature", "chlorophyll", "boundaries", "weather",
        ],
        Intent.AVOID_AREAS: ["weather", "wind", "marine_forecast", "wave_height", "boundaries", "MPA"],
        Intent.SEA_CONDITIONS: ["weather", "marine_forecast", "wave_height", "wind"],
        Intent.RESTRICTED_ZONES: ["boundaries", "MPA", "coastline"],
        Intent.ROUTE_CONDITIONS: ["weather", "marine_forecast", "wave_height", "boundaries"],
        Intent.EXPLAIN_RISK: ["weather", "marine_forecast", "wave_height"],
        Intent.ALERTS: ["weather", "marine_forecast", "wave_height", "wind"],
        Intent.UNKNOWN: ["weather", "marine_forecast"],
    }

    async def run(self, ctx: AgentContext) -> AgentResult:
        registry = get_source_registry()
        settings = get_settings()
        wanted = set(self._CATEGORIES_BY_INTENT.get(ctx.understanding.intent, ["weather"]))

        selected: list[dict] = []
        excluded: list[str] = []
        for src in registry["sources"]:
            categories = set(src.get("categories", []))
            if not (categories & wanted):
                continue
            if src.get("auth_required") and src["id"] == "copernicus_marine" and not settings.has_copernicus:
                excluded.append(
                    f"{src['name']}: credentials not configured - skipped, not substituted."
                )
                continue
            selected.append(src)

        not_integrated = [
            f"{item['name']}: {item['reason'][:120]}" for item in registry.get("not_integrated", [])
        ]

        ctx.scratch["selected_sources"] = {s["id"] for s in selected}
        for s in selected:
            ctx.confidence_inputs.plan_source(s["id"])

        detail = [f"Selected {s['name']} ({s['verified_status']})" for s in selected]
        detail.extend(excluded)

        return self.ok(
            f"Selected {len(selected)} source(s) for intent '{ctx.understanding.intent.value}'.",
            detail_lines=detail,
            sources=[
                SourceStatus(source_id=s["id"], source_name=s["name"], available=True)
                for s in selected
            ],
            data={
                "selected": [s["id"] for s in selected],
                "excluded": excluded,
                "not_integrated": not_integrated,
                "categories_requested": sorted(wanted),
            },
        )
