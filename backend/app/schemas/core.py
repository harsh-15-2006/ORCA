"""Canonical, language-independent internal representation for ORCA.

Design rules encoded here:
  * Every numeric measurement carries its unit and its provenance.
  * Evidence is explicitly typed so a forecast can never be presented as an
    official advisory, and an ORCA-derived analytic can never be presented as
    a government product.
  * Risk and confidence are plain numbers produced by deterministic code; the
    schemas carry the factors that produced them so the UI can explain them.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class Language(str, Enum):
    ENGLISH = "en"
    TAMIL = "ta"
    HINDI = "hi"


class Intent(str, Enum):
    SAFE_FISHING = "safe_fishing"
    FISHING_POTENTIAL = "fishing_potential"
    AVOID_AREAS = "avoid_areas"
    SEA_CONDITIONS = "sea_conditions"
    RESTRICTED_ZONES = "restricted_zones"
    ROUTE_CONDITIONS = "route_conditions"
    EXPLAIN_RISK = "explain_risk"
    ALERTS = "alerts"
    UNKNOWN = "unknown"


class VesselClass(str, Enum):
    SMALL_TRADITIONAL = "small_traditional"
    MECHANIZED = "mechanized"


class UserRole(str, Enum):
    FISHERMAN = "fisherman"
    RESEARCHER = "researcher"
    COAST_GUARD = "coast_guard"
    ADMINISTRATOR = "administrator"


class RiskLevel(str, Enum):
    LOW = "LOW"
    MODERATE = "MODERATE"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class EvidenceKind(str, Enum):
    """How a value came to exist. Never blur these."""

    OFFICIAL_ADVISORY = "official_advisory"
    DIRECT_OBSERVATION = "direct_observation"
    FORECAST = "forecast"
    SATELLITE_COMPOSITE = "satellite_composite"
    MODEL_DERIVED_OBSERVATION = "model_derived_observation"
    MODEL_DERIVED_INDICATOR = "model_derived_indicator"
    ORCA_DERIVED = "orca_derived"
    STATIC_REFERENCE_DATASET = "static_reference_dataset"
    USER_PROVIDED = "user_provided"
    DEMO_DATA = "demo_data"


class AgentName(str, Enum):
    USER_INTERACTION = "user_interaction"
    PLANNER = "planner"
    DATA_DISCOVERY = "data_discovery"
    WEATHER_INTELLIGENCE = "weather_intelligence"
    OCEAN_ANALYTICS = "ocean_analytics"
    GEOSPATIAL_REASONING = "geospatial_reasoning"
    RISK_ASSESSMENT = "risk_assessment"
    VISUALIZATION = "visualization"


class AgentStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    UNAVAILABLE = "unavailable"


# ---------------------------------------------------------------------------
# Geography and time
# ---------------------------------------------------------------------------


class Coordinate(BaseModel):
    """WGS84 latitude/longitude. Validated, never trusted from raw JSON."""

    model_config = ConfigDict(frozen=True)

    latitude: float = Field(..., ge=-90.0, le=90.0, description="degrees north, WGS84")
    longitude: float = Field(..., ge=-180.0, le=180.0, description="degrees east, WGS84")

    def as_tuple(self) -> tuple[float, float]:
        return (self.latitude, self.longitude)


class NamedLocation(BaseModel):
    name: str
    coordinate: Coordinate
    admin_area: str | None = None
    country: str | None = None
    source: str = Field(..., description="Which gazetteer or agent resolved this")
    is_offshore_point: bool = Field(
        default=False,
        description="True when this coordinate was nudged seaward for a marine query",
    )
    nudged_from: Coordinate | None = None
    nudge_distance_km: float | None = None


class TimeRange(BaseModel):
    """Always stored in UTC. Rendered to IST only at the UX layer."""

    start: datetime
    end: datetime
    label: str | None = Field(default=None, description="e.g. 'tomorrow morning'")

    @field_validator("start", "end")
    @classmethod
    def _ensure_utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            return v.replace(tzinfo=timezone.utc)
        return v.astimezone(timezone.utc)

    @model_validator(mode="after")
    def _check_order(self) -> "TimeRange":
        if self.end < self.start:
            raise ValueError("TimeRange.end must not precede TimeRange.start")
        return self

    @property
    def duration_hours(self) -> float:
        return (self.end - self.start).total_seconds() / 3600.0


# ---------------------------------------------------------------------------
# Query understanding
# ---------------------------------------------------------------------------


class QueryUnderstanding(BaseModel):
    """Structured form of the user's natural-language question.

    Produced by the User Interaction agent. When an LLM proposes this, it is
    validated here; anything invalid is repaired deterministically or rejected.
    """

    language: Language
    intent: Intent
    location: NamedLocation | None = None
    location_text: str | None = Field(default=None, description="Raw place text as the user wrote it")
    time_range: TimeRange | None = None
    radius_km: float | None = Field(default=None, ge=0.0, le=500.0)
    vessel_class: VesselClass = VesselClass.SMALL_TRADITIONAL
    required_outputs: list[str] = Field(default_factory=list)
    safety_sensitive: bool = True
    needs_clarification: bool = False
    clarification_question: str | None = None
    raw_query: str = ""
    understood_by: Literal["llm", "rules", "llm+rules"] = "rules"


# ---------------------------------------------------------------------------
# Provenance and measurements
# ---------------------------------------------------------------------------


class Provenance(BaseModel):
    """Where a number came from. Attached to every measurement ORCA displays."""

    source_id: str
    source_name: str
    evidence_kind: EvidenceKind
    retrieved_at: datetime
    valid_time: datetime | None = Field(default=None, description="Time the value describes")
    coordinate: Coordinate | None = None
    requested_coordinate: Coordinate | None = None
    spatial_offset_km: float | None = None
    dataset_id: str | None = None
    variable: str | None = None
    unit: str | None = None
    licence: str | None = None
    attribution: str | None = None
    notes: str | None = None

    @property
    def age_hours(self) -> float | None:
        ref = self.valid_time or self.retrieved_at
        if ref is None:
            return None
        if ref.tzinfo is None:
            ref = ref.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - ref).total_seconds() / 3600.0


class Measurement(BaseModel):
    """A single value with unit and provenance. Value may be None (missing)."""

    variable: str
    value: float | None
    unit: str
    provenance: Provenance
    quality_flag: Literal["ok", "missing", "out_of_range", "stale"] = "ok"

    @property
    def is_available(self) -> bool:
        return self.value is not None and self.quality_flag in {"ok", "stale"}


class TimeSeriesPoint(BaseModel):
    time: datetime
    value: float | None


class TimeSeries(BaseModel):
    variable: str
    unit: str
    points: list[TimeSeriesPoint]
    provenance: Provenance

    @property
    def valid_count(self) -> int:
        return sum(1 for p in self.points if p.value is not None)


# ---------------------------------------------------------------------------
# Agent results
# ---------------------------------------------------------------------------


class SourceStatus(BaseModel):
    source_id: str
    source_name: str
    available: bool
    detail: str | None = None
    latency_ms: float | None = None


class AgentResult(BaseModel):
    """What an agent returns. Failure is a normal, representable outcome."""

    agent: AgentName
    status: AgentStatus
    started_at: datetime
    finished_at: datetime | None = None
    duration_ms: float | None = None
    summary: str = ""
    detail_lines: list[str] = Field(default_factory=list)
    sources: list[SourceStatus] = Field(default_factory=list)
    error: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == AgentStatus.COMPLETED


class AgentEvent(BaseModel):
    """Streamed to the UI. Carries only safe execution summaries.

    Never contains prompts, private reasoning, or credentials.
    """

    agent: AgentName
    status: AgentStatus
    summary: str | None = None
    source: str | None = None
    duration_ms: float | None = None
    detail_lines: list[str] = Field(default_factory=list)
    at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


# ---------------------------------------------------------------------------
# Risk
# ---------------------------------------------------------------------------


class RiskFactor(BaseModel):
    """One contributing factor, fully explainable."""

    key: str
    label: str
    score: float = Field(..., ge=0.0, le=100.0)
    weight: float = Field(..., ge=0.0, le=1.0)
    weighted_contribution: float
    observed_value: float | None = None
    unit: str | None = None
    basis: str = Field(..., description="Which documented threshold band produced this score")
    provenance: Provenance | None = None
    # Explicit threshold so the UI can render "Observed X · Threshold Y" without
    # parsing prose out of `basis`. Taken from thresholds.toml for the active
    # vessel profile, so what the user sees is the number the engine used.
    threshold_value: float | None = None
    threshold_label: str | None = None
    band: RiskLevel | None = Field(
        default=None, description="This factor's own severity, independent of the overall level"
    )


class DataFreshness(BaseModel):
    source_id: str
    valid_time: datetime | None
    age_hours: float | None
    evidence_kind: EvidenceKind


class ConfidenceBreakdown(BaseModel):
    """Data confidence, never model confidence. Every component is measured."""

    availability: float = Field(..., ge=0.0, le=1.0)
    completeness: float = Field(..., ge=0.0, le=1.0)
    freshness: float = Field(..., ge=0.0, le=1.0)
    temporal_relevance: float = Field(..., ge=0.0, le=1.0)
    spatial_relevance: float = Field(..., ge=0.0, le=1.0)
    agreement: float = Field(..., ge=0.0, le=1.0)
    overall: float = Field(..., ge=0.0, le=1.0)
    caps_applied: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class RiskAssessment(BaseModel):
    risk_level: RiskLevel
    score: float = Field(..., ge=0.0, le=100.0)
    confidence: ConfidenceBreakdown
    factors: list[RiskFactor] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    data_freshness: list[DataFreshness] = Field(default_factory=list)
    vessel_class: VesselClass
    coordinate: Coordinate
    valid_time: datetime | None = None
    overrides_applied: list[str] = Field(default_factory=list)
    computed_by: Literal["deterministic_rule_engine"] = "deterministic_rule_engine"


# ---------------------------------------------------------------------------
# Fishing potential (ORCA-derived, never an official advisory)
# ---------------------------------------------------------------------------


class FishingPotentialFactor(BaseModel):
    key: str
    label: str
    score: float
    weight: float
    observed_value: float | None = None
    unit: str | None = None
    basis: str


class FishingPotentialCell(BaseModel):
    coordinate: Coordinate
    score: float | None = Field(default=None, ge=0.0, le=100.0)
    band: Literal["low", "moderate", "higher", "insufficient_data"] = "insufficient_data"
    factors: list[FishingPotentialFactor] = Field(default_factory=list)
    penalties: list[str] = Field(default_factory=list)
    risk_level: RiskLevel | None = None
    distance_km: float | None = None
    measurements: list[Measurement] = Field(default_factory=list)
    excluded_reason: str | None = None


class FishingPotentialResult(BaseModel):
    """Explicitly ORCA-derived. The label field is not optional by accident."""

    label: Literal["ORCA-derived potential fishing zone indicator"] = (
        "ORCA-derived potential fishing zone indicator"
    )
    is_official_advisory: Literal[False] = False
    sufficient_data: bool
    insufficient_reason: str | None = None
    cells: list[FishingPotentialCell] = Field(default_factory=list)
    ranked: list[FishingPotentialCell] = Field(default_factory=list)
    valid_data_fraction: float | None = None
    confidence: ConfidenceBreakdown | None = None
    methodology_note: str = (
        "Weighted combination of chlorophyll-a suitability, SST band suitability and "
        "SST front strength, minus safety and restricted-zone penalties. Thresholds "
        "are ORCA operational policy documented in data/metadata/thresholds.toml. "
        "This is an analytical estimate, not an official government fishing advisory."
    )
    limitations: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Geospatial
# ---------------------------------------------------------------------------


class ZoneHit(BaseModel):
    zone_id: str
    zone_name: str
    zone_type: str
    relationship: Literal["inside", "near", "outside"]
    distance_km: float | None = None
    layer_source: str
    layer_licence: str | None = None
    layer_downloaded_at: str | None = None
    caveat: str = (
        "Indicative reference geometry only. Not a legal determination and not for navigation."
    )


class GeospatialCheck(BaseModel):
    coordinate: Coordinate
    distance_to_coast_km: float | None = None
    inside_eez: bool | None = None
    eez_name: str | None = None
    distance_to_eez_boundary_km: float | None = None
    zone_hits: list[ZoneHit] = Field(default_factory=list)
    layers_consulted: list[str] = Field(default_factory=list)
    layers_unavailable: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Visualization payloads (strict schemas; never LLM-authored HTML)
# ---------------------------------------------------------------------------


class MapLayer(BaseModel):
    type: Literal["map_layer"] = "map_layer"
    layer_id: str
    label: str
    geometry_type: Literal["Point", "LineString", "Polygon", "MultiPolygon", "FeatureCollection"]
    geojson: dict[str, Any]
    style: dict[str, Any] = Field(default_factory=dict)
    legend: list[dict[str, Any]] = Field(default_factory=list)
    source: str
    evidence_kind: EvidenceKind
    timestamp: datetime | None = None
    attribution: str | None = None
    visible_by_default: bool = False


class ChartSeries(BaseModel):
    type: Literal["chart"] = "chart"
    chart_id: str
    label: str
    unit: str
    series: list[TimeSeriesPoint]
    source: str
    evidence_kind: EvidenceKind
    threshold_lines: list[dict[str, Any]] = Field(default_factory=list)


class EvidenceCard(BaseModel):
    title: str
    source_name: str
    evidence_kind: EvidenceKind
    retrieved_at: datetime
    valid_time: datetime | None = None
    variable: str | None = None
    value_text: str | None = None
    coordinate: Coordinate | None = None
    dataset_id: str | None = None
    attribution: str | None = None
    limitations: list[str] = Field(default_factory=list)


class Alert(BaseModel):
    alert_id: str
    title: str
    area: str
    severity: Literal["LOW", "MODERATE", "HIGH", "CRITICAL"]
    reason: str
    valid_from: datetime
    valid_to: datetime
    source: str
    evidence_kind: EvidenceKind
    updated_at: datetime
    observed_value: float | None = None
    unit: str | None = None
    threshold_note: str


# ---------------------------------------------------------------------------
# Final synthesis
# ---------------------------------------------------------------------------


class AssessmentSummary(BaseModel):
    headline: str
    risk_level: RiskLevel | None = None
    why: list[dict[str, Any]] = Field(default_factory=list)
    action: str | None = None
    unknowns: list[str] = Field(default_factory=list)


class OrcaResponse(BaseModel):
    """The complete answer returned to the UI."""

    analysis_id: str
    conversation_id: str
    language: Language
    understanding: QueryUnderstanding
    summary: AssessmentSummary
    narrative: str
    narrative_generated_by: Literal["llm", "template"] = "template"
    risk: RiskAssessment | None = None
    fishing_potential: FishingPotentialResult | None = None
    geospatial: GeospatialCheck | None = None
    map_layers: list[MapLayer] = Field(default_factory=list)
    charts: list[ChartSeries] = Field(default_factory=list)
    evidence: list[EvidenceCard] = Field(default_factory=list)
    agent_results: list[AgentResult] = Field(default_factory=list)
    sources_used: list[SourceStatus] = Field(default_factory=list)
    data_mode: str = "live"
    disclaimer: str = (
        "ORCA is a decision-support prototype. It does not issue official advisories. "
        "Always follow instructions from the Indian Coast Guard, IMD and your State "
        "Fisheries Department. Conditions at sea can change faster than any forecast."
    )
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
