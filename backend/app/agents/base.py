"""Agent base contract and shared execution context.

Every ORCA agent:
  * times itself and reports real duration,
  * reports which sources it consulted and whether each was available,
  * treats failure as a normal, representable outcome rather than an exception
    that takes down the request,
  * emits only safe execution summaries - never prompts, never private
    reasoning, never credentials.
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from app.risk.confidence import ConfidenceInputs
from app.schemas.core import (
    AgentEvent,
    AgentName,
    AgentResult,
    AgentStatus,
    QueryUnderstanding,
    SourceStatus,
)

logger = logging.getLogger("orca.agent")

EventEmitter = Callable[[AgentEvent], Awaitable[None]]


@dataclass
class AgentContext:
    """Shared state passed between agents during one request."""

    request_id: str
    conversation_id: str
    analysis_id: str
    understanding: QueryUnderstanding
    confidence_inputs: ConfidenceInputs = field(default_factory=ConfidenceInputs)
    results: dict[AgentName, AgentResult] = field(default_factory=dict)
    scratch: dict[str, Any] = field(default_factory=dict)
    emit: EventEmitter | None = None

    def data(self, agent: AgentName, key: str, default: Any = None) -> Any:
        result = self.results.get(agent)
        if result is None:
            return default
        return result.data.get(key, default)

    def succeeded(self, agent: AgentName) -> bool:
        result = self.results.get(agent)
        return result is not None and result.ok


class Agent(ABC):
    """Base class for all eight ORCA agents."""

    name: AgentName
    label: str

    @abstractmethod
    async def run(self, ctx: AgentContext) -> AgentResult:
        """Do the work. Must not raise for expected failures."""

    async def execute(self, ctx: AgentContext) -> AgentResult:
        """Run with timing, event emission and last-resort error containment."""
        started = datetime.now(timezone.utc)
        t0 = time.perf_counter()
        await self._emit(ctx, AgentStatus.RUNNING, None)

        try:
            result = await self.run(ctx)
        except Exception as exc:  # noqa: BLE001 - containment is the point
            logger.exception("agent %s failed", self.name.value)
            result = AgentResult(
                agent=self.name,
                status=AgentStatus.FAILED,
                started_at=started,
                summary=f"{self.label} could not complete.",
                error=_safe_error(exc),
            )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        result.started_at = started
        result.finished_at = datetime.now(timezone.utc)
        result.duration_ms = round(elapsed_ms, 1)

        ctx.results[self.name] = result
        await self._emit(ctx, result.status, result)
        logger.info(
            "agent complete",
            extra={
                "request_id": ctx.request_id,
                "conversation_id": ctx.conversation_id,
                "agent": self.name.value,
                "status": result.status.value,
                "duration_ms": result.duration_ms,
                "sources": [s.source_id for s in result.sources],
                "error": result.error,
            },
        )
        return result

    async def _emit(
        self, ctx: AgentContext, status: AgentStatus, result: AgentResult | None
    ) -> None:
        if ctx.emit is None:
            return
        event = AgentEvent(
            agent=self.name,
            status=status,
            summary=result.summary if result else None,
            source=", ".join(s.source_name for s in result.sources) if result and result.sources else None,
            duration_ms=result.duration_ms if result else None,
            detail_lines=result.detail_lines if result else [],
        )
        await ctx.emit(event)

    # -- helpers ------------------------------------------------------
    def ok(
        self,
        summary: str,
        *,
        detail_lines: list[str] | None = None,
        sources: list[SourceStatus] | None = None,
        data: dict[str, Any] | None = None,
    ) -> AgentResult:
        return AgentResult(
            agent=self.name,
            status=AgentStatus.COMPLETED,
            started_at=datetime.now(timezone.utc),
            summary=summary,
            detail_lines=detail_lines or [],
            sources=sources or [],
            data=data or {},
        )

    def unavailable(
        self,
        summary: str,
        *,
        detail_lines: list[str] | None = None,
        sources: list[SourceStatus] | None = None,
        error: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> AgentResult:
        """A source could not be reached. The request continues without it."""
        return AgentResult(
            agent=self.name,
            status=AgentStatus.UNAVAILABLE,
            started_at=datetime.now(timezone.utc),
            summary=summary,
            detail_lines=detail_lines or [],
            sources=sources or [],
            error=error,
            data=data or {},
        )

    def skipped(self, summary: str) -> AgentResult:
        return AgentResult(
            agent=self.name,
            status=AgentStatus.SKIPPED,
            started_at=datetime.now(timezone.utc),
            summary=summary,
        )


def _safe_error(exc: Exception) -> str:
    """Error text safe to show a user: type and short message, no internals."""
    message = str(exc)
    if len(message) > 200:
        message = message[:200] + "..."
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__
