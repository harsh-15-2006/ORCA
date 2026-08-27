"""Deterministic marine risk engine.

Properties this module guarantees:

  * No LLM influences any number here. Given the same inputs it returns the
    same output, every time.
  * Every sub-score is produced by interpolating documented anchor points from
    data/metadata/thresholds.toml, and each RiskFactor records which band
    produced it, so the UI can explain the result rather than assert it.
  * A missing factor is EXCLUDED and the remaining weights are renormalised -
    it is never silently scored 0, which would make a data gap look safe.
    The absence instead shows up as reduced data confidence.
  * Hard overrides can only ever RAISE the risk level, never lower it.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.config import get_thresholds
from app.schemas.core import (
    ConfidenceBreakdown,
    Coordinate,
    GeospatialCheck,
    Measurement,
    RiskAssessment,
    RiskFactor,
    RiskLevel,
    TimeSeries,
    VesselClass,
)
from app.utils.units import (
    beaufort_force,
    douglas_sea_state,
    interpolate,
    weather_code_text,
)

_LEVEL_ORDER = {
    RiskLevel.LOW: 0,
    RiskLevel.MODERATE: 1,
    RiskLevel.HIGH: 2,
    RiskLevel.CRITICAL: 3,
}


def sample_series(series: TimeSeries | None, target: datetime) -> tuple[float | None, datetime | None, float | None]:
    """Nearest non-null sample to `target`.

    Returns (value, sample_time, gap_hours). Returns (None, None, None) when the
    series has no usable value - the caller must treat that as missing data.
    """
    if series is None or not series.points:
        return None, None, None
    if target.tzinfo is None:
        target = target.replace(tzinfo=timezone.utc)

    best: tuple[float, datetime, float] | None = None
    for p in series.points:
        if p.value is None:
            continue
        pt = p.time if p.time.tzinfo else p.time.replace(tzinfo=timezone.utc)
        gap = abs((pt - target).total_seconds()) / 3600.0
        if best is None or gap < best[2]:
            best = (p.value, pt, gap)
    if best is None:
        return None, None, None
    return best[0], best[1], best[2]


def window_extreme(
    series: TimeSeries | None, start: datetime, end: datetime, mode: str = "max"
) -> tuple[float | None, datetime | None]:
    """Most adverse value within a time window.

    Risk over a trip window is driven by the worst moment in it, not the mean -
    averaging would hide a dangerous hour inside a calm morning.
    """
    if series is None or not series.points:
        return None, None
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)

    picked: tuple[float, datetime] | None = None
    for p in series.points:
        if p.value is None:
            continue
        pt = p.time if p.time.tzinfo else p.time.replace(tzinfo=timezone.utc)
        if not (start <= pt <= end):
            continue
        if picked is None:
            picked = (p.value, pt)
        elif mode == "max" and p.value > picked[0]:
            picked = (p.value, pt)
        elif mode == "min" and p.value < picked[0]:
            picked = (p.value, pt)
    if picked is None:
        return None, None
    return picked


def _profile(vessel_class: VesselClass) -> str:
    return (
        "mechanized"
        if vessel_class == VesselClass.MECHANIZED
        else "small_traditional"
    )



def _factor_band(score: float) -> RiskLevel:
    """A factor's own severity, so the UI can badge each row individually."""
    return _band(score)


def _wave_factor(value: float | None, vessel_class: VesselClass) -> RiskFactor | None:
    if value is None:
        return None
    cfg = get_thresholds()
    band = cfg["risk"]["wave"][_profile(vessel_class)]
    score = interpolate(value, band["anchors_m"], band["anchors_score"])
    state = douglas_sea_state(value)
    basis = (
        f"Significant wave height {value:.2f} m -> WMO Douglas sea state "
        f"{state[0]} ({state[1]}); scored on the {_profile(vessel_class)} wave anchors."
    )
    return RiskFactor(
        key="wave",
        label="Wave height",
        score=score,
        weight=float(cfg["risk"]["weights"]["wave"]),
        weighted_contribution=0.0,
        observed_value=value,
        unit="m",
        basis=basis,
        threshold_value=float(band["hard_high_m"]),
        threshold_label=f"{band['hard_high_m']} m (high)",
        band=_factor_band(score),
    )


def _wind_factor(value: float | None, vessel_class: VesselClass) -> RiskFactor | None:
    if value is None:
        return None
    cfg = get_thresholds()
    band = cfg["risk"]["wind"][_profile(vessel_class)]
    score = interpolate(value, band["anchors_kmh"], band["anchors_score"])
    force = beaufort_force(value)
    basis = (
        f"Wind {value:.1f} km/h -> Beaufort force {force[0]} ({force[1]}); "
        f"scored on the {_profile(vessel_class)} wind anchors."
    )
    return RiskFactor(
        key="wind",
        label="Wind speed",
        score=score,
        weight=float(cfg["risk"]["weights"]["wind"]),
        weighted_contribution=0.0,
        observed_value=value,
        unit="km/h",
        basis=basis,
        threshold_value=float(band["hard_high_kmh"]),
        threshold_label=f"{band['hard_high_kmh']} km/h (high)",
        band=_factor_band(score),
    )


def _gust_factor(value: float | None, vessel_class: VesselClass) -> RiskFactor | None:
    if value is None:
        return None
    cfg = get_thresholds()
    band = cfg["risk"]["wind"][_profile(vessel_class)]
    shift = float(cfg["risk"]["gust"]["shift_kmh"])
    # Gusts are scored one Beaufort band higher than sustained wind.
    score = interpolate(max(0.0, value - shift), band["anchors_kmh"], band["anchors_score"])
    force = beaufort_force(value)
    basis = (
        f"Gusts {value:.1f} km/h -> Beaufort force {force[0]} ({force[1]}); scored on the "
        f"{_profile(vessel_class)} wind anchors shifted by {shift:.0f} km/h for gust duration."
    )
    return RiskFactor(
        key="gust",
        label="Wind gusts",
        score=score,
        weight=float(cfg["risk"]["weights"]["gust"]),
        weighted_contribution=0.0,
        observed_value=value,
        unit="km/h",
        basis=basis,
        threshold_value=float(band["hard_high_kmh"]) + shift,
        threshold_label=f"{float(band['hard_high_kmh']) + shift:.0f} km/h (high)",
        band=_factor_band(score),
    )


def _weather_factor(code: float | None, precip: float | None) -> RiskFactor | None:
    if code is None and precip is None:
        return None
    cfg = get_thresholds()
    wcfg = cfg["risk"]["weather"]
    score = float(wcfg["clear_or_cloud_score"])
    basis_parts: list[str] = []

    if code is not None:
        icode = int(code)
        if icode in wcfg["thunderstorm_codes"]:
            score = float(wcfg["thunderstorm_score"])
        elif icode in wcfg["heavy_precip_codes"]:
            score = float(wcfg["heavy_precip_score"])
        elif icode in wcfg["moderate_precip_codes"]:
            score = float(wcfg["moderate_precip_score"])
        elif icode in wcfg["light_precip_codes"]:
            score = float(wcfg["light_precip_score"])
        elif icode in wcfg["fog_codes"]:
            score = float(wcfg["fog_score"])
        basis_parts.append(f"WMO code {icode} ({weather_code_text(icode)})")

    if precip is not None and precip >= float(wcfg["heavy_precip_mm_per_h"]):
        score = max(score, float(wcfg["heavy_precip_score"]))
        basis_parts.append(f"precipitation {precip:.1f} mm/h at or above the heavy threshold")

    return RiskFactor(
        key="weather",
        label="Weather conditions",
        score=score,
        weight=float(cfg["risk"]["weights"]["weather"]),
        weighted_contribution=0.0,
        observed_value=float(code) if code is not None else precip,
        unit="wmo_code" if code is not None else "mm",
        basis="; ".join(basis_parts) if basis_parts else "No adverse weather code reported",
        threshold_label="Thunderstorm / heavy precipitation",
        band=_factor_band(score),
    )


def _current_factor(value: float | None) -> RiskFactor | None:
    if value is None:
        return None
    cfg = get_thresholds()
    band = cfg["risk"]["current"]
    score = interpolate(value, band["anchors_kmh"], band["anchors_score"])
    return RiskFactor(
        key="current",
        label="Surface current",
        score=score,
        weight=float(cfg["risk"]["weights"]["current"]),
        weighted_contribution=0.0,
        observed_value=value,
        unit="km/h",
        basis=f"Surface current {value:.1f} km/h scored on the documented current anchors.",
        threshold_value=float(band["anchors_kmh"][2]),
        threshold_label=f"{band['anchors_kmh'][2]} km/h",
        band=_factor_band(score),
    )


def _spatial_factor(geo: GeospatialCheck | None) -> tuple[RiskFactor | None, list[str]]:
    """Restricted-zone / boundary risk. Returns (factor, warnings)."""
    if geo is None:
        return None, []
    cfg = get_thresholds()
    scfg = cfg["risk"]["spatial"]
    warnings: list[str] = list(geo.warnings)

    score = 0.0
    basis = "No mapped restriction or boundary conflict detected."

    inside = [z for z in geo.zone_hits if z.relationship == "inside"]
    near = [z for z in geo.zone_hits if z.relationship == "near"]

    if inside:
        score = float(scfg["inside_restricted_score"])
        basis = f"Inside mapped zone(s): {', '.join(z.zone_name for z in inside)}."
    elif near:
        score = float(scfg["restricted_proximity_score"])
        basis = f"Within the proximity threshold of: {', '.join(z.zone_name for z in near)}."

    if geo.inside_eez is False:
        score = max(score, float(scfg["outside_eez_score"]))
        basis = "Position lies outside the mapped Indian EEZ reference layer."

    if not geo.layers_consulted:
        return None, warnings

    return (
        RiskFactor(
            key="restricted_zone",
            label="Restricted areas and boundaries",
            score=score,
            weight=float(cfg["risk"]["weights"]["restricted_zone"]),
            weighted_contribution=0.0,
            observed_value=None,
            unit=None,
            basis=basis,
            threshold_label="No overlap with mapped restricted areas",
            band=_factor_band(score),
        ),
        warnings,
    )


def _band(score: float) -> RiskLevel:
    cfg = get_thresholds()["risk"]
    if score < float(cfg["band_low_max"]):
        return RiskLevel.LOW
    if score < float(cfg["band_moderate_max"]):
        return RiskLevel.MODERATE
    if score < float(cfg["band_high_max"]):
        return RiskLevel.HIGH
    return RiskLevel.CRITICAL


def _apply_overrides(
    level: RiskLevel,
    wave: float | None,
    wind: float | None,
    weather_code: float | None,
    geo: GeospatialCheck | None,
    vessel_class: VesselClass,
) -> tuple[RiskLevel, list[str], list[str]]:
    """Hard safety overrides. These may only RAISE the level."""
    cfg = get_thresholds()
    profile = _profile(vessel_class)
    applied: list[str] = []
    warnings: list[str] = []

    def raise_to(target: RiskLevel, reason: str) -> None:
        nonlocal level
        if _LEVEL_ORDER[target] > _LEVEL_ORDER[level]:
            level = target
            applied.append(reason)
        elif reason not in applied:
            applied.append(reason)

    wave_cfg = cfg["risk"]["wave"][profile]
    if wave is not None:
        if wave >= float(wave_cfg["hard_critical_m"]):
            raise_to(
                RiskLevel.CRITICAL,
                f"Wave height {wave:.2f} m at or above the configured critical limit "
                f"({wave_cfg['hard_critical_m']} m) for a {profile.replace('_', ' ')} vessel.",
            )
            warnings.append(
                f"Wave height {wave:.2f} m exceeds ORCA's critical threshold for this vessel class. "
                "Avoid putting to sea in these conditions."
            )
        elif wave >= float(wave_cfg["hard_high_m"]):
            raise_to(
                RiskLevel.HIGH,
                f"Wave height {wave:.2f} m at or above the configured high limit "
                f"({wave_cfg['hard_high_m']} m).",
            )
            warnings.append(f"Wave height {wave:.2f} m is high for this vessel class. Exercise caution.")

    wind_cfg = cfg["risk"]["wind"][profile]
    if wind is not None:
        if wind >= float(wind_cfg["hard_critical_kmh"]):
            raise_to(
                RiskLevel.CRITICAL,
                f"Wind {wind:.0f} km/h at or above the configured critical limit "
                f"({wind_cfg['hard_critical_kmh']} km/h).",
            )
            warnings.append(
                f"Wind {wind:.0f} km/h exceeds ORCA's critical threshold. Avoid putting to sea."
            )
        elif wind >= float(wind_cfg["hard_high_kmh"]):
            raise_to(
                RiskLevel.HIGH,
                f"Wind {wind:.0f} km/h at or above the configured high limit "
                f"({wind_cfg['hard_high_kmh']} km/h).",
            )
            warnings.append(f"Wind {wind:.0f} km/h is strong for this vessel class. Exercise caution.")

    if weather_code is not None and int(weather_code) in cfg["risk"]["weather"]["thunderstorm_codes"]:
        raise_to(RiskLevel.HIGH, "Thunderstorm forecast in the requested window.")
        warnings.append(
            "Thunderstorm forecast for this time window. Sudden squalls and lightning are a "
            "serious hazard to small craft."
        )

    if geo is not None and any(z.relationship == "inside" for z in geo.zone_hits):
        names = ", ".join(z.zone_name for z in geo.zone_hits if z.relationship == "inside")
        raise_to(RiskLevel.HIGH, f"Position inside mapped restricted/protected area: {names}.")

    return level, applied, warnings


def assess_risk(
    *,
    coordinate: Coordinate,
    valid_time: datetime,
    vessel_class: VesselClass,
    wave_height_m: float | None = None,
    wind_speed_kmh: float | None = None,
    wind_gusts_kmh: float | None = None,
    weather_code: float | None = None,
    precipitation_mm: float | None = None,
    current_kmh: float | None = None,
    geospatial: GeospatialCheck | None = None,
    confidence: ConfidenceBreakdown,
    measurements: list[Measurement] | None = None,
) -> RiskAssessment:
    """Compute a deterministic, explainable risk assessment."""
    factors: list[RiskFactor] = []
    warnings: list[str] = []
    limitations: list[str] = []

    for f in (
        _wave_factor(wave_height_m, vessel_class),
        _wind_factor(wind_speed_kmh, vessel_class),
        _gust_factor(wind_gusts_kmh, vessel_class),
        _weather_factor(weather_code, precipitation_mm),
        _current_factor(current_kmh),
    ):
        if f is not None:
            factors.append(f)

    spatial_factor, spatial_warnings = _spatial_factor(geospatial)
    if spatial_factor is not None:
        factors.append(spatial_factor)
    warnings.extend(spatial_warnings)

    # Track what could not be evaluated so the UI can state it plainly.
    if wave_height_m is None:
        limitations.append("Wave height was not available; wave risk could not be evaluated.")
    if wind_speed_kmh is None:
        limitations.append("Wind speed was not available; wind risk could not be evaluated.")
    if geospatial is None or not geospatial.layers_consulted:
        limitations.append("Geospatial restriction layers were not available for this position.")
    if geospatial is not None and geospatial.layers_unavailable:
        limitations.append(
            "Restriction layers not loaded: " + ", ".join(geospatial.layers_unavailable) + "."
        )

    if not factors:
        # Nothing measurable came back. Refuse to imply safety.
        return RiskAssessment(
            risk_level=RiskLevel.CRITICAL,
            score=100.0,
            confidence=confidence,
            factors=[],
            warnings=[
                "No usable marine or weather data could be retrieved for this position and time. "
                "ORCA cannot assess conditions here. Do not treat this as a safe result."
            ],
            limitations=limitations,
            data_freshness=[],
            vessel_class=vessel_class,
            coordinate=coordinate,
            valid_time=valid_time,
            overrides_applied=["No data available - defaulted to the most cautious outcome."],
        )

    # Renormalise weights across the factors that ACTUALLY have data, so a data
    # gap cannot masquerade as a zero-risk contribution.
    total_weight = sum(f.weight for f in factors)
    score = 0.0
    normalised: list[RiskFactor] = []
    for f in factors:
        w = f.weight / total_weight if total_weight > 0 else 0.0
        contribution = f.score * w
        score += contribution
        normalised.append(f.model_copy(update={"weight": w, "weighted_contribution": contribution}))

    level = _band(score)
    level, overrides, override_warnings = _apply_overrides(
        level, wave_height_m, wind_speed_kmh, weather_code, geospatial, vessel_class
    )
    warnings.extend(override_warnings)

    if total_weight < 0.999:
        limitations.append(
            f"Risk computed from {len(factors)} of 6 factors; weights renormalised over the "
            "available evidence."
        )

    return RiskAssessment(
        risk_level=level,
        score=round(score, 2),
        confidence=confidence,
        factors=sorted(normalised, key=lambda f: f.weighted_contribution, reverse=True),
        warnings=warnings,
        limitations=limitations,
        data_freshness=[],
        vessel_class=vessel_class,
        coordinate=coordinate,
        valid_time=valid_time,
        overrides_applied=overrides,
    )


def risk_headline(level: RiskLevel) -> str:
    """Safety-first wording. ORCA never claims anything is safe."""
    return {
        RiskLevel.LOW: "Conditions appear favourable based on available data.",
        RiskLevel.MODERATE: "Moderate risk detected - exercise caution.",
        RiskLevel.HIGH: "High risk - going to sea is not advised in these conditions.",
        RiskLevel.CRITICAL: "Critical risk - avoid this area and time.",
    }[level]
