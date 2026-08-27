"""Central configuration for ORCA.

Secrets come only from environment variables. Deterministic engine thresholds
come only from data/metadata/thresholds.toml. Nothing here hard-codes a
credential, and nothing here invents a scientific threshold.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent
DATA_DIR = Path(os.getenv("ORCA_DATA_DIR", PROJECT_ROOT / "data"))
METADATA_DIR = DATA_DIR / "metadata"
GIS_DIR = DATA_DIR / "gis"
CACHE_DIR = DATA_DIR / "cache"

THRESHOLDS_PATH = METADATA_DIR / "thresholds.toml"
SOURCES_PATH = METADATA_DIR / "sources.json"


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


class DataMode:
    """ORCA never mixes live and demo data. See docs/data-sources.md."""

    LIVE = "live"
    DEMO = "demo"


@dataclass(frozen=True)
class Settings:
    """Runtime settings.

    `has_*` helpers let agents degrade gracefully instead of crashing when an
    optional credential is absent.
    """

    # --- General ---------------------------------------------------------
    app_name: str = "ORCA"
    environment: str = field(default_factory=lambda: os.getenv("ORCA_ENV", "development"))
    data_mode: str = field(default_factory=lambda: os.getenv("DATA_MODE", DataMode.LIVE).strip().lower())
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO").upper())

    # --- HTTP ------------------------------------------------------------
    http_timeout_seconds: float = field(default_factory=lambda: _env_float("HTTP_TIMEOUT_SECONDS", 25.0))
    http_max_retries: int = field(default_factory=lambda: _env_int("HTTP_MAX_RETRIES", 2))
    user_agent: str = field(
        default_factory=lambda: os.getenv(
            "ORCA_USER_AGENT",
            "ORCA-MarineIntelligence/1.0 (non-commercial prototype; contact: repo owner)",
        )
    )

    # --- CORS ------------------------------------------------------------
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            o.strip()
            for o in os.getenv("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",")
            if o.strip()
        )
    )

    # --- Rate limiting ---------------------------------------------------
    rate_limit_requests: int = field(default_factory=lambda: _env_int("RATE_LIMIT_REQUESTS", 60))
    rate_limit_window_seconds: int = field(default_factory=lambda: _env_int("RATE_LIMIT_WINDOW_SECONDS", 60))

    # --- LLM (OpenRouter) ------------------------------------------------
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "openrouter"))
    openrouter_api_key: str | None = field(default_factory=lambda: os.getenv("OPENROUTER_API_KEY") or None)
    openrouter_base_url: str = field(
        default_factory=lambda: os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
    )
    # Deliberately NOT a hard-coded temporary free model id. The free catalogue
    # changes; ORCA discovers candidates at runtime when this is left unset.
    openrouter_model: str | None = field(default_factory=lambda: os.getenv("OPENROUTER_MODEL") or None)
    openrouter_fallback_models: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            m.strip() for m in os.getenv("OPENROUTER_FALLBACK_MODELS", "").split(",") if m.strip()
        )
    )
    openrouter_prefer_free: bool = field(default_factory=lambda: _env_bool("OPENROUTER_PREFER_FREE", True))
    llm_timeout_seconds: float = field(default_factory=lambda: _env_float("LLM_TIMEOUT_SECONDS", 45.0))
    llm_max_retries: int = field(default_factory=lambda: _env_int("LLM_MAX_RETRIES", 2))

    # --- Copernicus Marine ----------------------------------------------
    copernicus_username: str | None = field(
        default_factory=lambda: os.getenv("COPERNICUSMARINE_SERVICE_USERNAME")
        or os.getenv("COPERNICUSMARINE_USERNAME")
        or None
    )
    copernicus_password: str | None = field(
        default_factory=lambda: os.getenv("COPERNICUSMARINE_SERVICE_PASSWORD")
        or os.getenv("COPERNICUSMARINE_PASSWORD")
        or None
    )
    copernicus_enabled: bool = field(default_factory=lambda: _env_bool("COPERNICUS_ENABLED", True))

    # --- Database --------------------------------------------------------
    # Optional. ORCA runs without PostGIS by falling back to in-process
    # Shapely queries over the same versioned local GIS files.
    database_url: str | None = field(default_factory=lambda: os.getenv("DATABASE_URL") or None)

    # --- Vessel default --------------------------------------------------
    default_vessel_class: str = field(
        default_factory=lambda: os.getenv("DEFAULT_VESSEL_CLASS", "small_traditional")
    )

    # ------------------------------------------------------------------
    # Derived helpers
    # ------------------------------------------------------------------
    @property
    def is_demo(self) -> bool:
        return self.data_mode == DataMode.DEMO

    @property
    def has_llm(self) -> bool:
        return bool(self.openrouter_api_key)

    @property
    def has_copernicus(self) -> bool:
        return bool(self.copernicus_enabled and self.copernicus_username and self.copernicus_password)

    @property
    def has_database(self) -> bool:
        return bool(self.database_url)

    def redacted(self) -> dict[str, Any]:
        """Safe-to-log view. Never returns secret values."""
        return {
            "app_name": self.app_name,
            "environment": self.environment,
            "data_mode": self.data_mode,
            "llm_provider": self.llm_provider,
            "llm_configured": self.has_llm,
            "openrouter_model": self.openrouter_model or "(runtime-discovered)",
            "copernicus_configured": self.has_copernicus,
            "database_configured": self.has_database,
            "default_vessel_class": self.default_vessel_class,
            "cors_origins": list(self.cors_origins),
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


# ---------------------------------------------------------------------------
# Threshold configuration
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def get_thresholds() -> dict[str, Any]:
    """Load the documented deterministic-engine thresholds.

    Raises loudly if the file is missing: ORCA must never silently fall back to
    invented threshold values.
    """
    if not THRESHOLDS_PATH.exists():
        raise FileNotFoundError(
            f"ORCA threshold configuration not found at {THRESHOLDS_PATH}. "
            "Refusing to run with invented thresholds."
        )
    with THRESHOLDS_PATH.open("rb") as fh:
        cfg = tomllib.load(fh)
    _validate_thresholds(cfg)
    return cfg


def _validate_thresholds(cfg: dict[str, Any]) -> None:
    """Fail fast on a malformed config rather than producing silent nonsense."""
    for path, weights in (
        ("risk.weights", cfg.get("risk", {}).get("weights", {})),
        ("confidence.weights", cfg.get("confidence", {}).get("weights", {})),
        ("pfz.weights", cfg.get("pfz", {}).get("weights", {})),
    ):
        if not weights:
            raise ValueError(f"Threshold config missing required section [{path}]")
        total = sum(float(v) for v in weights.values())
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"[{path}] weights must sum to 1.0, got {total:.6f}")

    for profile in ("small_traditional", "mechanized"):
        wave = cfg["risk"]["wave"][profile]
        if len(wave["anchors_m"]) != len(wave["anchors_score"]):
            raise ValueError(f"risk.wave.{profile}: anchor arrays must be equal length")
        wind = cfg["risk"]["wind"][profile]
        if len(wind["anchors_kmh"]) != len(wind["anchors_score"]):
            raise ValueError(f"risk.wind.{profile}: anchor arrays must be equal length")

    for name, block, xkey in (
        ("pfz.chlorophyll", cfg["pfz"]["chlorophyll"], "anchors_mg_m3"),
        ("pfz.sst_band", cfg["pfz"]["sst_band"], "anchors_degc"),
        ("pfz.sst_front", cfg["pfz"]["sst_front"], "anchors_degc_per_km"),
    ):
        if len(block[xkey]) != len(block["anchors_score"]):
            raise ValueError(f"{name}: anchor arrays must be equal length")


@lru_cache(maxsize=1)
def get_source_registry() -> dict[str, Any]:
    """Load the machine-readable data-source registry."""
    import json

    if not SOURCES_PATH.exists():
        raise FileNotFoundError(f"ORCA source registry not found at {SOURCES_PATH}")
    with SOURCES_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)
