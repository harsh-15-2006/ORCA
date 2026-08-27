"""Data-confidence engine.

This produces a DATA confidence, not a model or AI confidence. Every component
is a measurable property of the evidence that was actually retrieved:

    availability        did the planned sources return anything?
    completeness        did the required variables come back non-null?
    freshness           how old is the data vs the product's own cadence?
    temporal_relevance  how far is the requested time from the nearest data time?
    spatial_relevance   how far is the requested point from the data grid cell?
    agreement           do independent sources agree where they overlap?

An LLM is never allowed to influence any number here.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.config import get_thresholds
from app.schemas.core import ConfidenceBreakdown, DataFreshness, EvidenceKind
from app.utils.units import clamp, decay


class ConfidenceInputs:
    """Collected measurements that determine confidence."""

    def __init__(self) -> None:
        self.sources_planned: set[str] = set()
        self.sources_returned: set[str] = set()
        self.variables_required: set[str] = set()
        self.variables_present: set[str] = set()
        self.freshness: list[DataFreshness] = []
        self.spatial_offsets_km: list[float] = []
        self.temporal_gaps_h: list[float] = []
        self.sst_values: dict[str, float] = {}
        self.notes: list[str] = []

    def plan_source(self, source_id: str) -> None:
        self.sources_planned.add(source_id)

    def source_returned(self, source_id: str) -> None:
        self.sources_returned.add(source_id)

    def require_variables(self, names: list[str]) -> None:
        self.variables_required.update(names)

    def present_variables(self, names: list[str]) -> None:
        self.variables_present.update(names)

    def add_freshness(
        self, source_id: str, valid_time: datetime | None, evidence_kind: EvidenceKind
    ) -> None:
        age = None
        if valid_time is not None:
            vt = valid_time if valid_time.tzinfo else valid_time.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - vt).total_seconds() / 3600.0
        self.freshness.append(
            DataFreshness(
                source_id=source_id,
                valid_time=valid_time,
                age_hours=age,
                evidence_kind=evidence_kind,
            )
        )

    def add_spatial_offset(self, km: float | None) -> None:
        if km is not None:
            self.spatial_offsets_km.append(km)

    def add_temporal_gap(self, hours: float | None) -> None:
        if hours is not None:
            self.temporal_gaps_h.append(abs(hours))

    def add_sst(self, source_id: str, value: float | None) -> None:
        if value is not None:
            self.sst_values[source_id] = value

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)


def _freshness_component(items: list[DataFreshness]) -> tuple[float, list[str]]:
    """Freshness decays against each product's OWN publication cadence.

    A monthly composite that is three weeks old is still 'fresh for what it is';
    an hourly forecast three weeks old is worthless. Using one global clock
    would misrepresent both.
    """
    cfg = get_thresholds()["confidence"]["freshness"]
    notes: list[str] = []
    scores: list[float] = []

    mapping = {
        EvidenceKind.FORECAST: ("forecast_full_h", "forecast_zero_h"),
        EvidenceKind.MODEL_DERIVED_OBSERVATION: (
            "model_derived_observation_full_h",
            "model_derived_observation_zero_h",
        ),
        EvidenceKind.DIRECT_OBSERVATION: (
            "model_derived_observation_full_h",
            "model_derived_observation_zero_h",
        ),
        EvidenceKind.SATELLITE_COMPOSITE: (
            "satellite_composite_full_h",
            "satellite_composite_zero_h",
        ),
        EvidenceKind.MODEL_DERIVED_INDICATOR: (
            "model_derived_observation_full_h",
            "model_derived_observation_zero_h",
        ),
        EvidenceKind.STATIC_REFERENCE_DATASET: (
            "static_reference_dataset_full_h",
            "static_reference_dataset_zero_h",
        ),
    }

    for item in items:
        if item.age_hours is None:
            continue
        keys = mapping.get(item.evidence_kind)
        if keys is None:
            continue
        full = float(cfg[keys[0]])
        zero = float(cfg[keys[1]])
        score = decay(item.age_hours, full, zero)
        scores.append(score)
        if score < 0.6:
            days = item.age_hours / 24.0
            notes.append(
                f"{item.source_id} data is {days:.0f} day(s) old relative to its "
                f"{item.evidence_kind.value.replace('_', ' ')} update cycle."
            )

    if not scores:
        return 0.5, notes
    return sum(scores) / len(scores), notes


def _agreement_component(sst_values: dict[str, float]) -> tuple[float, list[str]]:
    """Cross-source agreement. Currently SST, where two sources genuinely overlap.

    With only one source there is nothing to corroborate, so this returns a
    neutral 0.5 rather than a flattering 1.0.
    """
    cfg = get_thresholds()["confidence"]["agreement"]
    if len(sst_values) < 2:
        return 0.5, []
    values = list(sst_values.values())
    spread = max(values) - min(values)
    full = float(cfg["sst_full_agreement_degc"])
    zero = float(cfg["sst_zero_agreement_degc"])
    score = decay(spread, full, zero)
    note = (
        f"Independent SST sources agree to {spread:.2f} degC "
        f"({', '.join(f'{k}={v:.2f}' for k, v in sst_values.items())})."
    )
    if score < 0.5:
        note = (
            f"Independent SST sources disagree by {spread:.2f} degC "
            f"({', '.join(f'{k}={v:.2f}' for k, v in sst_values.items())}) - treat with caution."
        )
    return score, [note]


def compute_confidence(inputs: ConfidenceInputs) -> ConfidenceBreakdown:
    cfg = get_thresholds()["confidence"]
    weights = cfg["weights"]
    notes: list[str] = list(inputs.notes)
    caps: list[str] = []

    # availability
    if inputs.sources_planned:
        availability = len(inputs.sources_returned & inputs.sources_planned) / len(
            inputs.sources_planned
        )
    else:
        availability = 0.0
    missing_sources = inputs.sources_planned - inputs.sources_returned
    for src in sorted(missing_sources):
        notes.append(f"Source unavailable: {src}. Confidence reduced accordingly.")

    # completeness
    if inputs.variables_required:
        completeness = len(inputs.variables_present & inputs.variables_required) / len(
            inputs.variables_required
        )
    else:
        completeness = 1.0
    missing_vars = inputs.variables_required - inputs.variables_present
    if missing_vars:
        notes.append("Variables not available: " + ", ".join(sorted(missing_vars)) + ".")

    # freshness
    freshness, fresh_notes = _freshness_component(inputs.freshness)
    notes.extend(fresh_notes)

    # spatial relevance - use the WORST offset, not the average, so one badly
    # located source cannot hide behind several well-located ones.
    sp_cfg = cfg["spatial"]
    if inputs.spatial_offsets_km:
        worst = max(inputs.spatial_offsets_km)
        spatial = decay(worst, float(sp_cfg["full_km"]), float(sp_cfg["zero_km"]))
        if worst > float(sp_cfg["full_km"]):
            notes.append(f"Nearest data point is {worst:.1f} km from the requested position.")
    else:
        spatial = 0.5

    # temporal relevance
    tp_cfg = cfg["temporal"]
    if inputs.temporal_gaps_h:
        worst_gap = max(inputs.temporal_gaps_h)
        temporal = decay(worst_gap, float(tp_cfg["full_h"]), float(tp_cfg["zero_h"]))
        if worst_gap > float(tp_cfg["full_h"]):
            notes.append(f"Nearest available time is {worst_gap:.1f} h from the requested time.")
    else:
        temporal = 0.5

    # agreement
    agreement, agree_notes = _agreement_component(inputs.sst_values)
    notes.extend(agree_notes)

    overall = (
        availability * float(weights["availability"])
        + completeness * float(weights["completeness"])
        + freshness * float(weights["freshness"])
        + temporal * float(weights["temporal_relevance"])
        + spatial * float(weights["spatial_relevance"])
        + agreement * float(weights["agreement"])
    )

    # Caps: a result built on thin evidence must never look well-corroborated.
    cap_cfg = cfg["caps"]
    if len(inputs.sources_returned) <= 1:
        cap = float(cap_cfg["single_source_max"])
        if overall > cap:
            overall = cap
            caps.append(f"Capped at {cap:.0%}: only one data source returned.")
    ocean_ids = {"open_meteo_marine", "noaa_erddap_sst", "noaa_erddap_chlorophyll", "copernicus_marine"}
    if not (inputs.sources_returned & ocean_ids):
        cap = float(cap_cfg["no_ocean_data_max"])
        if overall > cap:
            overall = cap
            caps.append(f"Capped at {cap:.0%}: no ocean data available.")
    if "geospatial" in missing_sources:
        cap = float(cap_cfg["missing_geospatial_max"])
        if overall > cap:
            overall = cap
            caps.append(f"Capped at {cap:.0%}: geospatial layers unavailable.")

    return ConfidenceBreakdown(
        availability=clamp(availability),
        completeness=clamp(completeness),
        freshness=clamp(freshness),
        temporal_relevance=clamp(temporal),
        spatial_relevance=clamp(spatial),
        agreement=clamp(agreement),
        overall=clamp(overall),
        caps_applied=caps,
        notes=notes,
    )


def confidence_label(overall: float) -> str:
    """Coarse label for the UI. Deliberately conservative wording."""
    if overall >= 0.75:
        return "High"
    if overall >= 0.55:
        return "Medium"
    if overall >= 0.35:
        return "Low"
    return "Very low"
