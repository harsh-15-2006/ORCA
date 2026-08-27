"""ORCA-derived potential fishing zone indicator.

THIS IS NOT AN INCOIS ADVISORY. ORCA has no verified INCOIS integration and
never labels its own analytics as a government product.

Method (documented, deterministic, configurable in thresholds.toml):

    suitability = w_chl * chlorophyll_suitability
                + w_sst * sst_band_suitability
                + w_front * sst_front_suitability

    score = suitability - safety_penalty - restriction_penalty

The approach is inspired by the publicly described PFZ concept of combining sea
surface temperature, chlorophyll-a and thermal-front information. The weights
and bands are ORCA's own transparent choices; they are NOT calibrated against
catch data and carry no official standing.

Refusal behaviour: when the measured valid-data fraction over the requested
area falls below the configured minimum, this module returns
`sufficient_data=False` with a reason, and NO zone is produced. Interpolating
across a cloud gap to make the map look complete is explicitly not done.
"""

from __future__ import annotations

import logging
from datetime import datetime

from app.core.config import get_thresholds
from app.data_sources.erddap import GridField
from app.schemas.core import (
    ConfidenceBreakdown,
    Coordinate,
    EvidenceKind,
    FishingPotentialCell,
    FishingPotentialFactor,
    FishingPotentialResult,
    Measurement,
    Provenance,
    RiskLevel,
)
from app.utils.geo import haversine_km
from app.utils.units import interpolate

logger = logging.getLogger("orca.pfz")


def _band_for(score: float) -> str:
    cfg = get_thresholds()["pfz"]["bands"]
    if score < float(cfg["low_max"]):
        return "low"
    if score < float(cfg["moderate_max"]):
        return "moderate"
    return "higher"


def _measurement(
    variable: str, value: float | None, unit: str, provenance: Provenance
) -> Measurement:
    return Measurement(
        variable=variable,
        value=value,
        unit=unit,
        provenance=provenance,
        quality_flag="ok" if value is not None else "missing",
    )


def evaluate_cells(
    *,
    centre: Coordinate,
    candidates: list[tuple[float, float]],
    sst_field: GridField | None,
    chl_field: GridField | None,
    risk_by_cell: dict[tuple[float, float], RiskLevel] | None = None,
    excluded_by_cell: dict[tuple[float, float], str] | None = None,
    confidence: ConfidenceBreakdown | None = None,
    max_sample_km: float = 40.0,
) -> FishingPotentialResult:
    """Score candidate cells, or refuse when the ocean data is too sparse."""
    cfg = get_thresholds()["pfz"]
    weights = cfg["weights"]
    penalties = cfg["penalties"]
    limitations: list[str] = []

    if sst_field is None and chl_field is None:
        return FishingPotentialResult(
            sufficient_data=False,
            insufficient_reason=(
                "Insufficient data to calculate a reliable potential zone: no ocean data source "
                "returned usable values for this area."
            ),
            confidence=confidence,
            limitations=["Neither SST nor chlorophyll-a was available."],
        )

    # Record what the composites actually are, so nothing looks 'current'.
    if chl_field is not None:
        limitations.append(
            f"Chlorophyll-a is a monthly composite valid {chl_field.valid_time:%d %b %Y} with "
            f"{chl_field.coverage_fraction:.0%} valid coverage over the requested area - it is "
            "not a current observation."
        )
    else:
        limitations.append(
            "Chlorophyll-a was unavailable; the indicator is based on SST and thermal fronts only."
        )
    if sst_field is not None:
        limitations.append(
            f"SST analysis valid {sst_field.valid_time:%d %b %Y} with "
            f"{sst_field.coverage_fraction:.0%} valid coverage over the requested area."
        )
    else:
        limitations.append("SST was unavailable; thermal-front analysis could not be performed.")

    cells: list[FishingPotentialCell] = []
    scored_count = 0

    for lat, lon in candidates:
        coord = Coordinate(latitude=lat, longitude=lon)
        dist = haversine_km(centre.latitude, centre.longitude, lat, lon)
        key = (round(lat, 4), round(lon, 4))

        excluded = (excluded_by_cell or {}).get(key)
        if excluded:
            cells.append(
                FishingPotentialCell(
                    coordinate=coord,
                    score=None,
                    band="insufficient_data",
                    distance_km=dist,
                    excluded_reason=excluded,
                )
            )
            continue

        factors: list[FishingPotentialFactor] = []
        measurements: list[Measurement] = []
        available_weight = 0.0
        weighted = 0.0

        # --- chlorophyll ---
        chl_val: float | None = None
        if chl_field is not None:
            hit = chl_field.nearest(lat, lon, max_km=max_sample_km)
            if hit is not None:
                chl_val = hit[0]
                s = interpolate(
                    chl_val, cfg["chlorophyll"]["anchors_mg_m3"], cfg["chlorophyll"]["anchors_score"]
                )
                w = float(weights["chlorophyll"])
                factors.append(
                    FishingPotentialFactor(
                        key="chlorophyll",
                        label="Chlorophyll-a suitability",
                        score=s,
                        weight=w,
                        observed_value=chl_val,
                        unit=chl_field.unit,
                        basis=(
                            f"Chlorophyll-a {chl_val:.3f} {chl_field.unit} "
                            f"({hit[1]:.1f} km away) scored on the documented suitability curve."
                        ),
                    )
                )
                measurements.append(
                    _measurement("chlorophyll_a", chl_val, chl_field.unit, chl_field.provenance)
                )
                weighted += s * w
                available_weight += w

        # --- SST band + front ---
        sst_val: float | None = None
        if sst_field is not None:
            hit = sst_field.nearest(lat, lon, max_km=max_sample_km)
            if hit is not None:
                sst_val = hit[0]
                s = interpolate(
                    sst_val, cfg["sst_band"]["anchors_degc"], cfg["sst_band"]["anchors_score"]
                )
                w = float(weights["sst_band"])
                factors.append(
                    FishingPotentialFactor(
                        key="sst_band",
                        label="Sea surface temperature suitability",
                        score=s,
                        weight=w,
                        observed_value=sst_val,
                        unit=sst_field.unit,
                        basis=f"SST {sst_val:.2f} {sst_field.unit} scored on the documented band.",
                    )
                )
                measurements.append(_measurement("sst", sst_val, sst_field.unit, sst_field.provenance))
                weighted += s * w
                available_weight += w

            grad = sst_field.gradient_magnitude_per_km(lat, lon, radius_km=25.0)
            if grad is not None:
                s = interpolate(
                    grad, cfg["sst_front"]["anchors_degc_per_km"], cfg["sst_front"]["anchors_score"]
                )
                w = float(weights["sst_front"])
                factors.append(
                    FishingPotentialFactor(
                        key="sst_front",
                        label="Thermal front strength",
                        score=s,
                        weight=w,
                        observed_value=grad,
                        unit="degC/km",
                        basis=(
                            f"Local SST gradient {grad:.4f} degC/km from a least-squares plane fit "
                            "over nearby valid cells."
                        ),
                    )
                )
                weighted += s * w
                available_weight += w

        if available_weight <= 0.0:
            cells.append(
                FishingPotentialCell(
                    coordinate=coord,
                    score=None,
                    band="insufficient_data",
                    distance_km=dist,
                    excluded_reason="No valid ocean observation within sampling range.",
                    measurements=measurements,
                )
            )
            continue

        suitability = weighted / available_weight
        applied: list[str] = []

        risk_level = (risk_by_cell or {}).get(key)
        if risk_level == RiskLevel.MODERATE:
            suitability -= float(penalties["risk_moderate_penalty"])
            applied.append("Moderate sea-condition risk penalty applied.")
        elif risk_level == RiskLevel.HIGH:
            suitability -= float(penalties["risk_high_penalty"])
            applied.append("High sea-condition risk penalty applied.")
        elif risk_level == RiskLevel.CRITICAL:
            suitability -= float(penalties["risk_critical_penalty"])
            applied.append("Critical sea-condition risk penalty applied - area excluded.")

        final = max(0.0, min(100.0, suitability))
        scored_count += 1
        cells.append(
            FishingPotentialCell(
                coordinate=coord,
                score=round(final, 1),
                band=_band_for(final),
                factors=factors,
                penalties=applied,
                risk_level=risk_level,
                distance_km=dist,
                measurements=measurements,
            )
        )

    total = len(candidates)
    valid_fraction = (scored_count / total) if total else 0.0
    min_fraction = float(cfg["min_valid_data_fraction"])
    min_cells = int(cfg["min_valid_cells"])

    if scored_count < min_cells or valid_fraction < min_fraction:
        logger.info(
            "PFZ refused: %d/%d cells scored (%.1f%%), minimum %d cells and %.0f%%",
            scored_count,
            total,
            100 * valid_fraction,
            min_cells,
            100 * min_fraction,
        )
        return FishingPotentialResult(
            sufficient_data=False,
            insufficient_reason=(
                "Insufficient data to calculate a reliable potential zone. Only "
                f"{scored_count} of {total} candidate areas ({valid_fraction:.0%}) had usable "
                f"ocean observations, below ORCA's configured minimum of {min_fraction:.0%}. "
                "This is usually caused by cloud cover blocking satellite ocean-colour retrieval."
            ),
            cells=cells,
            valid_data_fraction=valid_fraction,
            confidence=confidence,
            limitations=limitations,
        )

    ranked = sorted(
        [c for c in cells if c.score is not None],
        key=lambda c: (c.score or 0.0),
        reverse=True,
    )

    return FishingPotentialResult(
        sufficient_data=True,
        cells=cells,
        ranked=ranked,
        valid_data_fraction=valid_fraction,
        confidence=confidence,
        limitations=limitations,
    )


def pfz_provenance(valid_time: datetime | None) -> Provenance:
    """Provenance stamp for the derived indicator itself."""
    from datetime import timezone

    return Provenance(
        source_id="orca_pfz_indicator",
        source_name="ORCA-derived potential fishing zone indicator",
        evidence_kind=EvidenceKind.ORCA_DERIVED,
        retrieved_at=datetime.now(timezone.utc),
        valid_time=valid_time,
        notes=(
            "Analytical estimate computed by ORCA from SST, chlorophyll-a and thermal-front "
            "data. Not an official government fishing advisory."
        ),
    )
