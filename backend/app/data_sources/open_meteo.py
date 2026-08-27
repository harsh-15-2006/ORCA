"""Open-Meteo weather, marine and geocoding clients.

Verified live on 2026-08-26 (see data/metadata/sources.json for the exact
observations). Free tier, no API key, non-commercial use, attribution required.

Two behaviours matter for truthfulness:
  * We check which variables the response ACTUALLY contains rather than
    assuming every requested variable came back.
  * Every value is range-checked before it can enter the reasoning layer.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.core.config import get_thresholds
from app.schemas.core import (
    Coordinate,
    EvidenceKind,
    Provenance,
    TimeSeries,
    TimeSeriesPoint,
)
from app.services.cache import TTLCache, response_cache
from app.services.http_client import FetchResult, SourceUnavailable, fetch_json
from app.utils.geo import haversine_km
from app.utils.units import is_plausible

logger = logging.getLogger("orca.open_meteo")

WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"

WEATHER_SOURCE_ID = "open_meteo_weather"
MARINE_SOURCE_ID = "open_meteo_marine"
GEOCODING_SOURCE_ID = "open_meteo_geocoding"

WEATHER_ATTRIBUTION = "Weather data by Open-Meteo.com"
MARINE_ATTRIBUTION = "Marine data by Open-Meteo.com"
LICENCE = "CC-BY-4.0 (free tier: non-commercial use)"

# canonical_name -> (api_name, unit)
WEATHER_VARIABLES: dict[str, tuple[str, str]] = {
    "wind_speed": ("wind_speed_10m", "km/h"),
    "wind_direction": ("wind_direction_10m", "deg"),
    "wind_gusts": ("wind_gusts_10m", "km/h"),
    "precipitation": ("precipitation", "mm"),
    "weather_code": ("weather_code", "wmo_code"),
    "air_temperature": ("temperature_2m", "degC"),
    "surface_pressure": ("surface_pressure", "hPa"),
}

MARINE_VARIABLES: dict[str, tuple[str, str]] = {
    "wave_height": ("wave_height", "m"),
    "wave_direction": ("wave_direction", "deg"),
    "wave_period": ("wave_period", "s"),
    "swell_height": ("swell_wave_height", "m"),
    "swell_period": ("swell_wave_period", "s"),
    "current_velocity": ("ocean_current_velocity", "km/h"),
    "current_direction": ("ocean_current_direction", "deg"),
    "sst": ("sea_surface_temperature", "degC"),
}


def _parse_iso(value: str) -> datetime:
    """Open-Meteo returns naive ISO strings; with timezone=UTC they are UTC."""
    dt = datetime.fromisoformat(value)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _build_series(
    payload: dict[str, Any],
    requested: Coordinate,
    variable_map: dict[str, tuple[str, str]],
    source_id: str,
    source_name: str,
    attribution: str,
    retrieved_at: datetime,
) -> tuple[dict[str, TimeSeries], list[str], list[str]]:
    """Convert an Open-Meteo payload into canonical TimeSeries.

    Returns (series_by_canonical_name, variables_returned, variables_missing).
    """
    hourly = payload.get("hourly") or {}
    units = payload.get("hourly_units") or {}
    times_raw = hourly.get("time") or []
    if not times_raw:
        raise SourceUnavailable(source_id, "response contained no hourly time axis")

    times = [_parse_iso(t) for t in times_raw]

    grid = Coordinate(
        latitude=float(payload.get("latitude", requested.latitude)),
        longitude=float(payload.get("longitude", requested.longitude)),
    )
    offset_km = haversine_km(requested.latitude, requested.longitude, grid.latitude, grid.longitude)

    series: dict[str, TimeSeries] = {}
    returned: list[str] = []
    missing: list[str] = []

    for canonical, (api_name, default_unit) in variable_map.items():
        # Do not assume the variable came back just because we asked for it.
        if api_name not in hourly:
            missing.append(canonical)
            continue
        raw_values = hourly[api_name]
        if not isinstance(raw_values, list) or len(raw_values) != len(times):
            missing.append(canonical)
            continue

        unit = units.get(api_name, default_unit)
        points: list[TimeSeriesPoint] = []
        for t, v in zip(times, raw_values):
            value: float | None
            if v is None:
                value = None
            else:
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    value = None
                else:
                    # Range-sanity check. weather_code is categorical, skip it.
                    value = fv if (canonical == "weather_code" or is_plausible(canonical, fv)) else None
            points.append(TimeSeriesPoint(time=t, value=value))

        prov = Provenance(
            source_id=source_id,
            source_name=source_name,
            evidence_kind=EvidenceKind.FORECAST,
            retrieved_at=retrieved_at,
            coordinate=grid,
            requested_coordinate=requested,
            spatial_offset_km=offset_km,
            variable=api_name,
            unit=unit,
            licence=LICENCE,
            attribution=attribution,
        )
        ts = TimeSeries(variable=canonical, unit=unit, points=points, provenance=prov)
        # A variable present in the payload but entirely null is not usable data.
        if ts.valid_count == 0:
            missing.append(canonical)
        else:
            returned.append(canonical)
        series[canonical] = ts

    return series, returned, missing


async def _fetch_cached(
    source_id: str,
    url: str,
    params: dict[str, Any],
    ttl_seconds: float,
    namespace: str,
) -> tuple[FetchResult, bool, float | None]:
    """Fetch with cache; on upstream failure fall back to a stale cache entry.

    The stale age is returned so the caller can label it honestly.
    """
    key = TTLCache.make_key(namespace, url=url, **params)
    cached = response_cache.get(key)
    if cached is not None:
        value, age = cached
        return (
            FetchResult(data=value, status_code=200, latency_ms=0.0, url=url, from_cache=True, cache_age_seconds=age),
            True,
            age,
        )
    try:
        result = await fetch_json(source_id, url, params=params)
    except SourceUnavailable:
        stale = response_cache.get(key, allow_stale=True)
        if stale is not None:
            value, age = stale
            logger.warning("using stale cache for %s (age %.0fs)", source_id, age)
            return (
                FetchResult(
                    data=value, status_code=200, latency_ms=0.0, url=url, from_cache=True, cache_age_seconds=age
                ),
                True,
                age,
            )
        raise
    response_cache.set(key, result.data, ttl_seconds)
    return result, False, None


async def fetch_weather(
    coordinate: Coordinate,
    forecast_days: int = 3,
) -> dict[str, Any]:
    """Hourly weather forecast for a point.

    Returns a dict with `series`, `variables_returned`, `variables_missing`,
    `grid_coordinate`, `spatial_offset_km`, `from_cache`, `cache_age_seconds`.
    """
    cfg = get_thresholds()
    ttl = float(cfg["cache"]["weather_ttl_seconds"])
    params = {
        "latitude": round(coordinate.latitude, 4),
        "longitude": round(coordinate.longitude, 4),
        "hourly": ",".join(api for api, _ in WEATHER_VARIABLES.values()),
        "timezone": "UTC",
        "forecast_days": max(1, min(16, forecast_days)),
    }
    result, from_cache, cache_age = await _fetch_cached(
        WEATHER_SOURCE_ID, WEATHER_URL, params, ttl, "om_weather"
    )
    retrieved_at = datetime.now(timezone.utc)
    series, returned, missing = _build_series(
        result.data,
        coordinate,
        WEATHER_VARIABLES,
        WEATHER_SOURCE_ID,
        "Open-Meteo Weather Forecast API",
        WEATHER_ATTRIBUTION,
        retrieved_at,
    )
    grid = series[returned[0]].provenance.coordinate if returned else coordinate
    offset = series[returned[0]].provenance.spatial_offset_km if returned else None
    return {
        "series": series,
        "variables_returned": returned,
        "variables_missing": missing,
        "grid_coordinate": grid,
        "spatial_offset_km": offset,
        "from_cache": from_cache,
        "cache_age_seconds": cache_age,
        "latency_ms": result.latency_ms,
    }


async def fetch_marine(
    coordinate: Coordinate,
    forecast_days: int = 3,
) -> dict[str, Any]:
    """Hourly marine forecast for an OFFSHORE point.

    Open-Meteo Marine returns no usable data for land cells, so callers must
    supply a sea point (see geospatial.nudge_offshore). If every variable comes
    back empty we raise SourceUnavailable rather than pretend we have waves.
    """
    cfg = get_thresholds()
    ttl = float(cfg["cache"]["marine_ttl_seconds"])
    params = {
        "latitude": round(coordinate.latitude, 4),
        "longitude": round(coordinate.longitude, 4),
        "hourly": ",".join(api for api, _ in MARINE_VARIABLES.values()),
        "timezone": "UTC",
        "forecast_days": max(1, min(8, forecast_days)),
    }
    result, from_cache, cache_age = await _fetch_cached(
        MARINE_SOURCE_ID, MARINE_URL, params, ttl, "om_marine"
    )
    retrieved_at = datetime.now(timezone.utc)
    series, returned, missing = _build_series(
        result.data,
        coordinate,
        MARINE_VARIABLES,
        MARINE_SOURCE_ID,
        "Open-Meteo Marine Forecast API",
        MARINE_ATTRIBUTION,
        retrieved_at,
    )
    if not returned:
        raise SourceUnavailable(
            MARINE_SOURCE_ID,
            "no marine variable returned usable values - the requested point is "
            "probably on land or outside the marine model domain",
        )
    grid = series[returned[0]].provenance.coordinate
    offset = series[returned[0]].provenance.spatial_offset_km
    return {
        "series": series,
        "variables_returned": returned,
        "variables_missing": missing,
        "grid_coordinate": grid,
        "spatial_offset_km": offset,
        "from_cache": from_cache,
        "cache_age_seconds": cache_age,
        "latency_ms": result.latency_ms,
    }


async def geocode(name: str, count: int = 5) -> list[dict[str, Any]]:
    """Resolve a place name. Used only as a fallback behind ORCA's own gazetteer."""
    cfg = get_thresholds()
    ttl = float(cfg["cache"]["geocoding_ttl_seconds"])
    params = {"name": name, "count": max(1, min(20, count)), "language": "en", "format": "json"}
    try:
        result, _, _ = await _fetch_cached(
            GEOCODING_SOURCE_ID, GEOCODING_URL, params, ttl, "om_geocode"
        )
    except SourceUnavailable:
        return []
    results = result.data.get("results") or []
    out: list[dict[str, Any]] = []
    for r in results:
        try:
            lat = float(r["latitude"])
            lon = float(r["longitude"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue
        out.append(
            {
                "name": r.get("name", name),
                "latitude": lat,
                "longitude": lon,
                "admin_area": r.get("admin1"),
                "country": r.get("country"),
                "country_code": r.get("country_code"),
            }
        )
    return out
