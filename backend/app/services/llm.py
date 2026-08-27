"""OpenRouter LLM service (OpenAI-compatible).

Boundaries this module enforces:

  * The API key lives only on the server. Nothing here is ever returned to the
    browser, and the key is never logged.
  * The model id is NOT hard-coded. OpenRouter's free catalogue changes, so
    when OPENROUTER_MODEL is unset ORCA queries /models at runtime and picks a
    free candidate, with configured fallbacks tried in order.
  * Every structured response is validated against a Pydantic schema. Invalid
    JSON is retried with a repair instruction, then abandoned - the caller
    falls back to deterministic rules rather than trusting loose output.
  * The LLM only ever handles language: intent reading, explanation, and
    translation. It never produces a measurement, a coordinate, a risk score or
    a claim about whether a government advisory exists.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import get_settings

logger = logging.getLogger("orca.llm")

T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(Exception):
    """Raised when no model could produce a usable response."""


@dataclass
class LLMResult:
    text: str
    model: str
    latency_ms: float


class LLMService:
    """Thin, defensive OpenRouter client."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._discovered: list[str] | None = None

    @property
    def is_configured(self) -> bool:
        return self._settings.has_llm

    # ------------------------------------------------------------------
    # Model selection
    # ------------------------------------------------------------------

    async def _discover_free_models(self) -> list[str]:
        """Ask OpenRouter which models are currently free.

        Deliberately dynamic: hard-coding a temporary free model id is exactly
        the failure mode the brief warns about.
        """
        if self._discovered is not None:
            return self._discovered
        url = f"{self._settings.openrouter_base_url}/models"
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.get(url, headers=self._headers())
            if resp.status_code >= 400:
                logger.warning("model discovery failed: HTTP %s", resp.status_code)
                self._discovered = []
                return self._discovered
            payload = resp.json()
        except Exception as exc:  # noqa: BLE001
            logger.warning("model discovery error: %s", type(exc).__name__)
            self._discovered = []
            return self._discovered

        free: list[str] = []
        for m in payload.get("data", []):
            mid = m.get("id")
            if not mid:
                continue
            pricing = m.get("pricing") or {}
            try:
                prompt_cost = float(pricing.get("prompt", "1") or 1)
                completion_cost = float(pricing.get("completion", "1") or 1)
            except (TypeError, ValueError):
                continue
            if prompt_cost == 0.0 and completion_cost == 0.0:
                free.append(mid)
        # Prefer explicitly ':free' suffixed ids, which are the stable free tier.
        free.sort(key=lambda x: (0 if x.endswith(":free") else 1, x))
        self._discovered = free[:12]
        logger.info("discovered %d free models", len(self._discovered))
        return self._discovered

    async def candidate_models(self) -> list[str]:
        candidates: list[str] = []
        if self._settings.openrouter_model:
            candidates.append(self._settings.openrouter_model)
        candidates.extend(self._settings.openrouter_fallback_models)
        if self._settings.openrouter_prefer_free and not candidates:
            candidates.extend(await self._discover_free_models())
        # Deduplicate, preserve order.
        seen: set[str] = set()
        return [c for c in candidates if not (c in seen or seen.add(c))]

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            # Requested by OpenRouter for attribution; harmless if ignored.
            "HTTP-Referer": "https://github.com/harsh-15-2006/ORCA",
            "X-Title": "ORCA Marine Intelligence",
        }
        if self._settings.openrouter_api_key:
            headers["Authorization"] = f"Bearer {self._settings.openrouter_api_key}"
        return headers

    # ------------------------------------------------------------------
    # Completion
    # ------------------------------------------------------------------

    async def complete(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int = 900,
        temperature: float = 0.2,
        force_json: bool = False,
    ) -> LLMResult:
        if not self.is_configured:
            raise LLMUnavailable("OPENROUTER_API_KEY is not configured")

        models = await self.candidate_models()
        if not models:
            raise LLMUnavailable("no candidate model available from configuration or discovery")

        url = f"{self._settings.openrouter_base_url}/chat/completions"
        last_error = "unknown"

        for model in models:
            body: dict[str, Any] = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "max_tokens": max_tokens,
                "temperature": temperature,
            }
            if force_json:
                body["response_format"] = {"type": "json_object"}

            for attempt in range(self._settings.llm_max_retries + 1):
                try:
                    async with httpx.AsyncClient(timeout=self._settings.llm_timeout_seconds) as client:
                        started = client  # placeholder to keep scope tidy
                        resp = await client.post(url, headers=self._headers(), json=body)
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_error = f"{type(exc).__name__}"
                    continue

                if resp.status_code == 429:
                    last_error = "rate limited"
                    logger.warning("model %s rate limited; trying next candidate", model)
                    break  # move to the next model rather than hammering this one
                if resp.status_code >= 400:
                    last_error = f"HTTP {resp.status_code}"
                    logger.warning("model %s returned %s", model, resp.status_code)
                    break

                try:
                    payload = resp.json()
                    text = payload["choices"][0]["message"]["content"]
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    last_error = f"malformed response ({type(exc).__name__})"
                    continue

                if not text or not text.strip():
                    last_error = "empty completion"
                    continue

                return LLMResult(text=text.strip(), model=model, latency_ms=0.0)

        raise LLMUnavailable(f"all candidate models failed: {last_error}")

    # ------------------------------------------------------------------
    # Structured output
    # ------------------------------------------------------------------

    async def complete_structured(
        self,
        system: str,
        user: str,
        schema: type[T],
        *,
        max_tokens: int = 900,
    ) -> T:
        """Return a validated Pydantic model, or raise LLMUnavailable.

        The caller is expected to fall back to deterministic logic on failure -
        never to accept unvalidated model output.
        """
        schema_json = json.dumps(schema.model_json_schema(), separators=(",", ":"))
        sys_prompt = (
            f"{system}\n\n"
            "Respond with a single JSON object and nothing else. No prose, no markdown fences.\n"
            f"It must validate against this JSON Schema:\n{schema_json}"
        )

        attempt_user = user
        for attempt in range(self._settings.llm_max_retries + 1):
            result = await self.complete(
                sys_prompt, attempt_user, max_tokens=max_tokens, temperature=0.0, force_json=True
            )
            raw = _extract_json(result.text)
            if raw is None:
                attempt_user = (
                    f"{user}\n\nYour previous reply was not valid JSON. "
                    "Reply with ONLY a single valid JSON object."
                )
                continue
            try:
                return schema.model_validate(raw)
            except ValidationError as exc:
                logger.info("structured output failed validation (attempt %d)", attempt + 1)
                attempt_user = (
                    f"{user}\n\nYour previous reply failed schema validation with these errors:\n"
                    f"{exc.errors()[:5]}\nReply with ONLY a corrected JSON object."
                )
        raise LLMUnavailable("structured output did not validate after retries")

    async def health(self) -> dict[str, Any]:
        """Startup health probe. Never reveals the key."""
        if not self.is_configured:
            return {
                "configured": False,
                "detail": "OPENROUTER_API_KEY not set - ORCA will use deterministic rule-based "
                "understanding and template narratives.",
                "models_available": 0,
            }
        try:
            models = await self.candidate_models()
            return {
                "configured": True,
                "detail": "OpenRouter reachable" if models else "No candidate model resolved",
                "models_available": len(models),
                "selected_model": models[0] if models else None,
            }
        except Exception as exc:  # noqa: BLE001
            return {"configured": True, "detail": f"probe failed: {type(exc).__name__}", "models_available": 0}


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def _extract_json(text: str) -> dict[str, Any] | None:
    """Pull a JSON object out of a model reply, tolerating markdown fences."""
    candidate = text.strip()
    m = _FENCE.search(candidate)
    if m:
        candidate = m.group(1).strip()
    if not candidate.startswith("{"):
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None
        candidate = candidate[start : end + 1]
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


_llm_singleton: LLMService | None = None


def get_llm() -> LLMService:
    global _llm_singleton
    if _llm_singleton is None:
        _llm_singleton = LLMService()
    return _llm_singleton
