"""Agents 4-6: Weather Intelligence, Ocean Analytics, Geospatial Reasoning."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from app.agents.base import Agent, AgentContext
from app.core.config import get_settings, get_thresholds
from app.data_sources import erddap, open_meteo
from app.geospatial import service as geo_service
from app.schemas.core import (
    AgentName,
    AgentResult,
    Coordinate,
    EvidenceKind,
    SourceStatus,
)
from app.services.http_client import SourceUnavailable
from app.utils.geo import bbox_around
from app.utils.units import beaufort_force, douglas_sea_state, format_ist

logger = logging.getLogger("orca.agents.collection")


def _target_time(ctx: AgentContext) -> datetime:
    tr = ctx.understanding.time_range
    if tr is None:
        return datetime.now(timezone.utc)
    # Assess the middle of the requested window; the risk agent separately
    # takes the worst value across the whole window.
    return tr.start + (tr.end - tr.start) / 2


def _forecast_days(ctx: AgentContext) -> int:
    tr = ctx.understanding.time_range
    if tr is None:
        return 2
    delta = (tr.end - datetime.now(timezone.utc)).days + 2
    return max(2, min(8, delta))


class WeatherIntelligenceAgent(Agent):
    """Agent 4 - real HTTP call to Open-Meteo. No hard-coded weather values."""

    name = AgentName.WEATHER_INTELLIGENCE
    label = "Weather Intelligence"

    async def run(self, ctx: AgentContext) -> AgentResult:
        loc = ctx.understanding.location
        if loc is None:
            return self.skipped("No location resolved; weather not requested.")

        coord = loc.coordinate
        source = SourceStatus(
            source_id=open_meteo.WEATHER_SOURCE_ID,
            source_name="Open-Meteo Weather Forecast API",
            available=False,
        )
        try:
            payload = await open_meteo.fetch_weather(coord, forecast_days=_forecast_days(ctx))
        except SourceUnavailable as exc:
            return self.unavailable(
                "Weather forecast unavailable.",
                detail_lines=[
                    "Could not retrieve the weather forecast.",
                    "Wave and geospatial analysis may still be available. Confidence is reduced.",
                ],
                sources=[source],
                error=exc.detail,
            )

        source.available = True
        source.latency_ms = payload.get("latency_ms")
        ctx.confidence_inputs.source_returned(open_meteo.WEATHER_SOURCE_ID)
        ctx.confidence_inputs.require_variables(["wind_speed", "wind_gusts", "weather_code"])
        ctx.confidence_inputs.present_variables(payload["variables_returned"])
        ctx.confidence_inputs.add_spatial_offset(payload.get("spatial_offset_km"))

        series = payload["series"]
        target = _target_time(ctx)
        from app.risk.engine import sample_series

        wind, wind_t, gap = sample_series(series.get("wind_speed"), target)
        ctx.confidence_inputs.add_temporal_gap(gap)
        if wind_t is not None:
            ctx.confidence_inputs.add_freshness(
                open_meteo.WEATHER_SOURCE_ID, wind_t, EvidenceKind.FORECAST
            )

        ctx.scratch["weather_series"] = series
        ctx.scratch["weather_grid"] = payload["grid_coordinate"]

        detail: list[str] = []
        if wind is not None:
            force = beaufort_force(wind)
            detail.append(f"Wind {wind:.1f} km/h (Beaufort {force[0]}, {force[1]}) at {format_ist(wind_t)}")
        gust, _, _ = sample_series(series.get("wind_gusts"), target)
        if gust is not None:
            detail.append(f"Gusts {gust:.1f} km/h")
        code, _, _ = sample_series(series.get("weather_code"), target)
        if code is not None:
            from app.utils.units import weather_code_text

            detail.append(f"Conditions: {weather_code_text(code)}")
        if payload.get("from_cache"):
            age_min = (payload.get("cache_age_seconds") or 0) / 60.0
            detail.append(f"Served from cache, {age_min:.0f} min old.")
        if payload["variables_missing"]:
            detail.append("Variables not returned: " + ", ".join(payload["variables_missing"]))

        return self.ok(
            "Weather forecast retrieved.",
            detail_lines=detail,
            sources=[source],
            data={
                "variables_returned": payload["variables_returned"],
                "variables_missing": payload["variables_missing"],
            },
        )


class OceanAnalyticsAgent(Agent):
    """Agent 5 - marine forecast plus, when needed, scientific ocean fields.

    Two tiers:
      * Open-Meteo Marine for waves/currents/SST forecast (always).
      * NOAA CoastWatch ERDDAP SST + chlorophyll for the fishing-potential
        indicator (only when the planner asked for it).
      * Copernicus Marine when credentials are configured; otherwise reported
        as unavailable, never substituted.
    """

    name = AgentName.OCEAN_ANALYTICS
    label = "Ocean Analytics"

    async def run(self, ctx: AgentContext) -> AgentResult:
        loc = ctx.understanding.location
        if loc is None:
            return self.skipped("No location resolved; ocean analytics not requested.")

        cfg = get_thresholds()
        settings = get_settings()
        detail: list[str] = []
        sources: list[SourceStatus] = []

        # Marine forecast requires a sea point.
        sea_point, nudge_km, was_nudged = geo_service.nudge_offshore(loc.coordinate)
        if was_nudged:
            detail.append(
                f"Query point moved {nudge_km:.1f} km offshore to {sea_point.latitude:.4f}, "
                f"{sea_point.longitude:.4f} - the marine model has no data over land."
            )
        ctx.scratch["sea_point"] = sea_point
        ctx.scratch["sea_point_nudge_km"] = nudge_km

        marine_src = SourceStatus(
            source_id=open_meteo.MARINE_SOURCE_ID,
            source_name="Open-Meteo Marine Forecast API",
            available=False,
        )
        marine_ok = False
        try:
            payload = await open_meteo.fetch_marine(sea_point, forecast_days=_forecast_days(ctx))
            marine_ok = True
        except SourceUnavailable as exc:
            marine_src.detail = exc.detail
            sources.append(marine_src)
            detail.append("Marine forecast could not be retrieved for this position.")
            payload = None

        if marine_ok and payload is not None:
            marine_src.available = True
            marine_src.latency_ms = payload.get("latency_ms")
            sources.append(marine_src)
            ctx.confidence_inputs.source_returned(open_meteo.MARINE_SOURCE_ID)
            ctx.confidence_inputs.require_variables(["wave_height", "wave_period", "sst"])
            ctx.confidence_inputs.present_variables(payload["variables_returned"])
            ctx.confidence_inputs.add_spatial_offset(payload.get("spatial_offset_km"))

            series = payload["series"]
            ctx.scratch["marine_series"] = series
            ctx.scratch["marine_grid"] = payload["grid_coordinate"]

            from app.risk.engine import sample_series

            target = _target_time(ctx)
            wave, wave_t, gap = sample_series(series.get("wave_height"), target)
            ctx.confidence_inputs.add_temporal_gap(gap)
            if wave_t is not None:
                ctx.confidence_inputs.add_freshness(
                    open_meteo.MARINE_SOURCE_ID, wave_t, EvidenceKind.FORECAST
                )
            if wave is not None:
                state = douglas_sea_state(wave)
                detail.append(
                    f"Wave height {wave:.2f} m (Douglas {state[0]}, {state[1]}) at {format_ist(wave_t)}"
                )
            period, _, _ = sample_series(series.get("wave_period"), target)
            if period is not None:
                detail.append(f"Wave period {period:.1f} s")
            sst_fc, _, _ = sample_series(series.get("sst"), target)
            if sst_fc is not None:
                detail.append(f"Sea surface temperature {sst_fc:.1f} degC (forecast)")
                ctx.confidence_inputs.add_sst(open_meteo.MARINE_SOURCE_ID, sst_fc)
            if payload["variables_missing"]:
                detail.append("Variables not returned: " + ", ".join(payload["variables_missing"]))

        # --- Scientific ocean tier (fishing potential only) ---
        if ctx.scratch.get("needs_ocean_science"):
            radius = ctx.understanding.radius_km or float(cfg["geospatial"]["default_search_radius_km"])
            lat_min, lat_max, lon_min, lon_max = bbox_around(
                sea_point.latitude, sea_point.longitude, radius + 15.0
            )

            sst_task = erddap.fetch_sst_field(lat_min, lat_max, lon_min, lon_max, sea_point)
            chl_task = erddap.fetch_chlorophyll_field(lat_min, lat_max, lon_min, lon_max, sea_point)
            sst_res, chl_res = await asyncio.gather(sst_task, chl_task, return_exceptions=True)

            if isinstance(sst_res, erddap.GridField):
                ctx.scratch["sst_field"] = sst_res
                ctx.confidence_inputs.source_returned(erddap.SST_SOURCE_ID)
                ctx.confidence_inputs.add_freshness(
                    erddap.SST_SOURCE_ID, sst_res.valid_time, EvidenceKind.MODEL_DERIVED_OBSERVATION
                )
                near = sst_res.nearest(sea_point.latitude, sea_point.longitude)
                if near:
                    ctx.confidence_inputs.add_sst(erddap.SST_SOURCE_ID, near[0])
                sources.append(
                    SourceStatus(
                        source_id=erddap.SST_SOURCE_ID,
                        source_name="NOAA Geo-polar Blended SST (CoastWatch ERDDAP)",
                        available=True,
                    )
                )
                detail.append(
                    f"SST analysis retrieved: {sst_res.coverage_fraction:.0%} valid coverage, "
                    f"valid {format_ist(sst_res.valid_time)}"
                )
            else:
                sources.append(
                    SourceStatus(
                        source_id=erddap.SST_SOURCE_ID,
                        source_name="NOAA Geo-polar Blended SST (CoastWatch ERDDAP)",
                        available=False,
                        detail=str(sst_res)[:160],
                    )
                )
                detail.append("SST analysis unavailable.")

            if isinstance(chl_res, erddap.GridField):
                ctx.scratch["chl_field"] = chl_res
                ctx.confidence_inputs.source_returned(erddap.CHL_SOURCE_ID)
                ctx.confidence_inputs.add_freshness(
                    erddap.CHL_SOURCE_ID, chl_res.valid_time, EvidenceKind.SATELLITE_COMPOSITE
                )
                sources.append(
                    SourceStatus(
                        source_id=erddap.CHL_SOURCE_ID,
                        source_name="NOAA VIIRS Chlorophyll-a Monthly (CoastWatch ERDDAP)",
                        available=True,
                    )
                )
                detail.append(
                    f"Chlorophyll-a composite retrieved: {chl_res.coverage_fraction:.0%} valid "
                    f"coverage, composite valid {format_ist(chl_res.valid_time)} - a monthly "
                    "composite, not a current observation."
                )
            else:
                sources.append(
                    SourceStatus(
                        source_id=erddap.CHL_SOURCE_ID,
                        source_name="NOAA VIIRS Chlorophyll-a Monthly (CoastWatch ERDDAP)",
                        available=False,
                        detail=str(chl_res)[:160],
                    )
                )
                detail.append("Chlorophyll-a unavailable.")

            if not settings.has_copernicus:
                sources.append(
                    SourceStatus(
                        source_id="copernicus_marine",
                        source_name="Copernicus Marine Service",
                        available=False,
                        detail="Credentials not configured.",
                    )
                )
                detail.append(
                    "Copernicus Marine not configured - ORCA used NOAA CoastWatch instead and "
                    "did not substitute any value."
                )

        if not marine_ok and "sst_field" not in ctx.scratch:
            return self.unavailable(
                "Ocean data unavailable.",
                detail_lines=detail
                + ["Weather and geospatial analysis may still be available. Confidence reduced."],
                sources=sources,
            )

        return self.ok("Ocean conditions retrieved.", detail_lines=detail, sources=sources)


class GeospatialReasoningAgent(Agent):
    """Agent 6 - real GIS queries over versioned local layers."""

    name = AgentName.GEOSPATIAL_REASONING
    label = "Geospatial Reasoning"

    async def run(self, ctx: AgentContext) -> AgentResult:
        loc = ctx.understanding.location
        if loc is None:
            return self.skipped("No location resolved; geospatial check not requested.")

        point = ctx.scratch.get("sea_point") or loc.coordinate
        check = await asyncio.to_thread(geo_service.check_point, point)
        ctx.scratch["geospatial"] = check

        available = geo_service.available_layers()
        sources = [
            SourceStatus(
                source_id=layer_id,
                source_name=prov.name,
                available=True,
                detail=f"{prov.licence}; downloaded {prov.downloaded_at[:10]}",
            )
            for layer_id, prov in available.items()
        ]
        sources.extend(
            SourceStatus(
                source_id=layer_id,
                source_name=layer_id,
                available=False,
                detail="Layer not installed.",
            )
            for layer_id in check.layers_unavailable
        )

        if available:
            ctx.confidence_inputs.source_returned("geospatial")
        else:
            ctx.confidence_inputs.plan_source("geospatial")

        detail: list[str] = []
        if check.distance_to_coast_km is not None:
            detail.append(f"Distance to coast: {check.distance_to_coast_km:.1f} km")
        if check.inside_eez is not None:
            detail.append(
                "Inside the Indian EEZ reference layer"
                if check.inside_eez
                else "Outside the mapped Indian EEZ reference layer"
            )
        for hit in check.zone_hits:
            detail.append(f"{hit.relationship.title()} '{hit.zone_name}' ({hit.zone_type})")
        if check.layers_unavailable:
            detail.append(
                "Layers not installed: "
                + ", ".join(check.layers_unavailable)
                + " - reported as unavailable rather than assumed clear."
            )

        return self.ok(
            "Spatial checks complete.",
            detail_lines=detail,
            sources=sources,
            data={
                "inside_eez": check.inside_eez,
                "distance_to_coast_km": check.distance_to_coast_km,
                "zone_hits": len(check.zone_hits),
                "layers_unavailable": check.layers_unavailable,
            },
        )
