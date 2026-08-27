"""Async HTTP with timeout, bounded retry and typed failure.

External calls are made only from the backend, never from the browser, so no
upstream key or credential can leak to the client.
"""

from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import get_settings

logger = logging.getLogger("orca.http")


class SourceUnavailable(Exception):
    """Raised when a source cannot be reached or returns unusable data.

    Callers are expected to catch this and degrade gracefully - never to
    substitute invented values.
    """

    def __init__(self, source_id: str, detail: str) -> None:
        self.source_id = source_id
        self.detail = detail
        super().__init__(f"{source_id}: {detail}")


@dataclass
class FetchResult:
    data: Any
    status_code: int
    latency_ms: float
    url: str
    from_cache: bool = False
    cache_age_seconds: float | None = None


_RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}


async def fetch_json(
    source_id: str,
    url: str,
    params: dict[str, Any] | None = None,
    timeout: float | None = None,
    max_retries: int | None = None,
    headers: dict[str, str] | None = None,
) -> FetchResult:
    """GET JSON with bounded exponential backoff.

    Raises SourceUnavailable on definitive failure so the calling agent can
    report the source as unavailable and lower confidence.
    """
    settings = get_settings()
    timeout = timeout if timeout is not None else settings.http_timeout_seconds
    max_retries = max_retries if max_retries is not None else settings.http_max_retries

    req_headers = {"User-Agent": settings.user_agent, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)

    last_detail = "unknown error"
    for attempt in range(max_retries + 1):
        started = asyncio.get_event_loop().time()
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
                resp = await client.get(url, params=params, headers=req_headers)
            latency_ms = (asyncio.get_event_loop().time() - started) * 1000.0

            if resp.status_code in _RETRYABLE_STATUS and attempt < max_retries:
                last_detail = f"HTTP {resp.status_code}"
                await _backoff(attempt, resp)
                continue

            if resp.status_code >= 400:
                raise SourceUnavailable(source_id, f"HTTP {resp.status_code}")

            try:
                data = resp.json()
            except ValueError as exc:
                raise SourceUnavailable(source_id, f"response was not valid JSON: {exc}") from exc

            logger.info(
                "fetch ok", extra={"source_id": source_id, "status": resp.status_code, "ms": round(latency_ms, 1)}
            )
            return FetchResult(data=data, status_code=resp.status_code, latency_ms=latency_ms, url=str(resp.url))

        except SourceUnavailable:
            raise
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_detail = f"{type(exc).__name__}: {exc}"
            if attempt < max_retries:
                await _backoff(attempt, None)
                continue
            raise SourceUnavailable(source_id, last_detail) from exc

    raise SourceUnavailable(source_id, last_detail)


async def _backoff(attempt: int, resp: httpx.Response | None) -> None:
    """Honour Retry-After when present, otherwise exponential backoff+jitter."""
    delay = min(8.0, 0.6 * (2**attempt)) + random.uniform(0.0, 0.3)
    if resp is not None:
        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            try:
                delay = min(15.0, float(retry_after))
            except ValueError:
                pass
    await asyncio.sleep(delay)
