"""Multi-agent orchestrator.

Executes the Planner's task graph:
  * agents within a stage run concurrently (asyncio.gather),
  * a stage waits for the stage it depends on,
  * one agent failing never aborts the request - it is recorded as
    unavailable, confidence drops, and the remaining agents continue.

Every event emitted here corresponds to a real backend action. There is no
simulated progress anywhere in this file.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from app.agents.analysis import RiskAssessmentAgent, VisualizationAgent
from app.agents.base import Agent, AgentContext, EventEmitter
from app.agents.collection import (
    GeospatialReasoningAgent,
    OceanAnalyticsAgent,
    WeatherIntelligenceAgent,
)
from app.agents.interaction import (
    UserInteractionAgent,
    build_summary,
    synthesise_narrative,
    understand,
    violates_safety_language,
)
from app.agents.planning import DataDiscoveryAgent, PlannerAgent, TaskGraph
from app.core.config import get_settings
from app.risk.confidence import compute_confidence
from app.schemas.core import (
    AgentEvent,
    AgentName,
    AgentStatus,
    Language,
    OrcaResponse,
    SourceStatus,
    VesselClass,
)

logger = logging.getLogger("orca.orchestrator")

_REGISTRY: dict[AgentName, type[Agent]] = {
    AgentName.USER_INTERACTION: UserInteractionAgent,
    AgentName.PLANNER: PlannerAgent,
    AgentName.DATA_DISCOVERY: DataDiscoveryAgent,
    AgentName.WEATHER_INTELLIGENCE: WeatherIntelligenceAgent,
    AgentName.OCEAN_ANALYTICS: OceanAnalyticsAgent,
    AgentName.GEOSPATIAL_REASONING: GeospatialReasoningAgent,
    AgentName.RISK_ASSESSMENT: RiskAssessmentAgent,
    AgentName.VISUALIZATION: VisualizationAgent,
}

# In-memory session store. Sufficient for a single-laptop prototype; swap for
# the database models in app/models when persistence is required.
_SESSIONS: dict[str, dict[str, Any]] = {}
_ANALYSES: dict[str, OrcaResponse] = {}


def get_analysis(analysis_id: str) -> OrcaResponse | None:
    return _ANALYSES.get(analysis_id)


async def run_query(
    question: str,
    *,
    conversation_id: str | None = None,
    language: Language | None = None,
    vessel_class: VesselClass | None = None,
    emit: EventEmitter | None = None,
) -> OrcaResponse:
    """Full pipeline. Returns a complete, evidence-backed response."""
    settings = get_settings()
    request_id = uuid.uuid4().hex[:12]
    conversation_id = conversation_id or uuid.uuid4().hex[:12]
    analysis_id = uuid.uuid4().hex[:12]

    session = _SESSIONS.setdefault(conversation_id, {})
    default_vessel = vessel_class or VesselClass(settings.default_vessel_class)

    logger.info(
        "query start",
        extra={"request_id": request_id, "conversation_id": conversation_id, "analysis_id": analysis_id},
    )

    # --- Agent 1: understanding (before the graph, because it defines the graph) ---
    # No RUNNING event is emitted here: UserInteractionAgent.execute() emits its
    # own, and emitting one too would show the user a phantom extra step.
    understanding = await understand(
        question,
        preferred_language=language,
        default_vessel_class=default_vessel,
        session_location=session.get("location"),
    )
    if language is not None:
        # An explicit UI language selection overrides script detection for the
        # REPLY, without changing any underlying data.
        understanding.language = language

    ctx = AgentContext(
        request_id=request_id,
        conversation_id=conversation_id,
        analysis_id=analysis_id,
        understanding=understanding,
        emit=emit,
    )

    await UserInteractionAgent().execute(ctx)

    # Remember the resolved place for follow-up questions.
    if understanding.location is not None:
        session["location"] = {
            "name": understanding.location.name,
            "latitude": understanding.location.coordinate.latitude,
            "longitude": understanding.location.coordinate.longitude,
            "admin_area": understanding.location.admin_area,
            "country": understanding.location.country,
        }

    # --- Clarification short-circuit: ask rather than guess a location ---
    if understanding.needs_clarification:
        summary = build_summary(ctx)
        summary.headline = understanding.clarification_question or summary.headline
        response = _assemble(ctx, summary, understanding.clarification_question or "", "template")
        _ANALYSES[analysis_id] = response
        return response

    # --- Agent 2: plan ---
    await PlannerAgent().execute(ctx)
    graph: TaskGraph | None = ctx.scratch.get("task_graph")
    if graph is None:
        raise RuntimeError("planner did not produce a task graph")

    # --- Execute the graph, stage by stage ---
    for stage in graph.stages():
        agents = [_REGISTRY[name]() for name in stage if name in _REGISTRY]
        if not agents:
            continue
        if len(agents) == 1:
            await agents[0].execute(ctx)
        else:
            await asyncio.gather(*(a.execute(ctx) for a in agents))

    # --- Final synthesis (Agent 1 again, on the way out) ---
    summary = build_summary(ctx)
    narrative, generated_by = await synthesise_narrative(ctx, summary)

    # Last-line safety check on whatever is about to be shown.
    offending = violates_safety_language(narrative)
    if offending:
        logger.error("narrative failed final safety check (%r); using template", offending)
        from app.agents.interaction import build_narrative

        narrative, generated_by = build_narrative(ctx, summary), "template"

    response = _assemble(ctx, summary, narrative, generated_by)
    _ANALYSES[analysis_id] = response
    logger.info(
        "query complete",
        extra={
            "request_id": request_id,
            "analysis_id": analysis_id,
            "risk": response.risk.risk_level.value if response.risk else None,
            "narrative_by": generated_by,
        },
    )
    return response


def _assemble(ctx: AgentContext, summary, narrative: str, generated_by: str) -> OrcaResponse:
    settings = get_settings()
    risk = ctx.scratch.get("risk")

    sources: list[SourceStatus] = []
    seen: set[str] = set()
    for result in ctx.results.values():
        for src in result.sources:
            if src.source_id not in seen:
                seen.add(src.source_id)
                sources.append(src)

    return OrcaResponse(
        analysis_id=ctx.analysis_id,
        conversation_id=ctx.conversation_id,
        language=ctx.understanding.language,
        understanding=ctx.understanding,
        summary=summary,
        narrative=narrative,
        narrative_generated_by=generated_by,  # type: ignore[arg-type]
        risk=risk,
        fishing_potential=ctx.scratch.get("fishing_potential"),
        geospatial=ctx.scratch.get("geospatial"),
        map_layers=ctx.scratch.get("map_layers", []),
        charts=ctx.scratch.get("charts", []),
        evidence=ctx.scratch.get("evidence", []),
        agent_results=list(ctx.results.values()),
        sources_used=sources,
        data_mode=settings.data_mode,
    )


async def stream_query(
    question: str,
    *,
    conversation_id: str | None = None,
    language: Language | None = None,
    vessel_class: VesselClass | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Yield agent events as they happen, then the final response.

    Powers the Agent Activity panel. Each event is emitted by a real agent at
    the moment it actually starts or finishes.
    """
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def emit(event: AgentEvent) -> None:
        await queue.put({"type": "agent_event", "event": event.model_dump(mode="json")})

    async def worker() -> None:
        try:
            response = await run_query(
                question,
                conversation_id=conversation_id,
                language=language,
                vessel_class=vessel_class,
                emit=emit,
            )
            await queue.put({"type": "result", "response": response.model_dump(mode="json")})
        except Exception as exc:  # noqa: BLE001
            logger.exception("stream_query failed")
            await queue.put(
                {
                    "type": "error",
                    "message": "ORCA could not complete this request.",
                    "detail": f"{type(exc).__name__}",
                }
            )
        finally:
            await queue.put(None)

    task = asyncio.create_task(worker())
    try:
        while True:
            item = await queue.get()
            if item is None:
                break
            yield item
    finally:
        if not task.done():
            task.cancel()
