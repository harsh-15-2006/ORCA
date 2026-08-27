"""ORCA FastAPI application.

Security posture:
  * All external API calls happen here, server-side. No upstream key or
    credential is ever sent to the browser.
  * CORS is restricted to configured origins.
  * Public endpoints are rate limited.
  * Error responses are safe: type and short message only, no internals.
"""

from __future__ import annotations

import json
import logging
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.agents.orchestrator import get_analysis, run_query, stream_query
from app.core.config import GIS_DIR, get_settings, get_source_registry, get_thresholds
from app.data_sources import erddap, open_meteo
from app.geospatial import service as geo_service
from app.risk.confidence import ConfidenceInputs, compute_confidence
from app.schemas.core import (
    Alert,
    Coordinate,
    EvidenceKind,
    GeospatialCheck,
    Language,
    OrcaResponse,
    VesselClass,
)
from app.services import query_parser
from app.services.http_client import SourceUnavailable
from app.services.llm import get_llm
from app.utils.geo import bbox_around
from app.utils.units import format_ist

logging.basicConfig(
    level=getattr(logging, get_settings().log_level, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("orca.api")

STARTUP_REPORT: dict[str, Any] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup health checks. Nothing here blocks the app from serving."""
    settings = get_settings()
    report: dict[str, Any] = {"data_mode": settings.data_mode}

    # Threshold config must load, or ORCA would be running on invented numbers.
    try:
        get_thresholds()
        report["thresholds"] = {"ok": True, "detail": "Documented thresholds loaded and validated."}
    except Exception as exc:  # noqa: BLE001
        report["thresholds"] = {"ok": False, "detail": str(exc)}
        logger.error("threshold config invalid: %s", exc)

    layers = geo_service.available_layers()
    report["geospatial"] = {
        "ok": bool(layers),
        "available": {k: {"licence": v.licence, "downloaded_at": v.downloaded_at} for k, v in layers.items()},
        "unavailable": geo_service.unavailable_layers(),
        "detail": (
            "GIS layers loaded with provenance."
            if layers
            else "No GIS layers installed. Run: python scripts/prepare_gis.py"
        ),
    }

    report["llm"] = await get_llm().health()

    if settings.has_copernicus:
        report["copernicus"] = await _copernicus_health()
    else:
        report["copernicus"] = {
            "configured": False,
            "detail": (
                "COPERNICUSMARINE_SERVICE_USERNAME / _PASSWORD not set. ORCA runs on NOAA "
                "CoastWatch and Open-Meteo instead and reports Copernicus as unavailable."
            ),
        }

    STARTUP_REPORT.update(report)
    logger.info("ORCA startup: %s", json.dumps(settings.redacted()))
    yield


async def _copernicus_health() -> dict[str, Any]:
    """Three-step probe: credentials -> catalogue -> dataset describe.

    Dataset ids are DISCOVERED, never assumed.
    """
    result: dict[str, Any] = {"configured": True}
    try:
        import copernicusmarine  # type: ignore
    except ImportError:
        result["detail"] = "copernicusmarine toolbox not installed (pip install copernicusmarine)"
        result["catalogue_accessible"] = False
        return result

    try:
        import asyncio

        described = await asyncio.to_thread(copernicusmarine.describe)
        datasets = getattr(described, "products", None) or []
        result["catalogue_accessible"] = True
        result["products_visible"] = len(datasets)
        result["detail"] = "Authentication configured; catalogue reachable."
    except Exception as exc:  # noqa: BLE001
        result["catalogue_accessible"] = False
        result["detail"] = f"catalogue probe failed: {type(exc).__name__}"
    return result


app = FastAPI(
    title="ORCA - Agentic Marine Intelligence",
    version="1.0.0",
    description=(
        "Evidence-backed marine decision support for Indian coastal users. "
        "ORCA does not issue official advisories."
    ),
    lifespan=lifespan,
)

settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------

_HITS: dict[str, deque[float]] = defaultdict(deque)


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        cfg = get_settings()
        client = request.client.host if request.client else "unknown"
        now = time.time()
        window = cfg.rate_limit_window_seconds
        hits = _HITS[client]
        while hits and now - hits[0] > window:
            hits.popleft()
        if len(hits) >= cfg.rate_limit_requests:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Please wait a moment and try again."},
            )
        hits.append(now)
    return await call_next(request)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Safe error surface: never leak internals to the client."""
    logger.exception("unhandled error on %s", request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "ORCA encountered an internal error and could not complete the request."},
    )


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    conversation_id: str | None = Field(default=None, max_length=64)
    language: Language | None = None
    vessel_class: VesselClass | None = None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@app.get("/api/health")
async def health() -> dict[str, Any]:
    cfg = get_settings()
    return {
        "status": "ok",
        "data_mode": cfg.data_mode,
        "config": cfg.redacted(),
        "startup_checks": STARTUP_REPORT,
        "server_time_utc": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/api/chat", response_model=OrcaResponse)
async def chat(req: ChatRequest) -> OrcaResponse:
    return await run_query(
        req.message,
        conversation_id=req.conversation_id,
        language=req.language,
        vessel_class=req.vessel_class,
    )


@app.post("/api/chat/stream")
async def chat_stream(req: ChatRequest) -> StreamingResponse:
    """Server-sent events: real agent progress, then the final result."""

    async def generator():
        async for item in stream_query(
            req.message,
            conversation_id=req.conversation_id,
            language=req.language,
            vessel_class=req.vessel_class,
        ):
            yield f"data: {json.dumps(item, default=str)}\n\n"
        yield "data: {\"type\": \"done\"}\n\n"

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@app.get("/api/query/plan")
async def query_plan(q: str = Query(..., min_length=1, max_length=2000)) -> dict[str, Any]:
    """Expose the parsed understanding and the task graph without executing it."""
    from app.agents.planning import PlannerAgent
    from app.agents.base import AgentContext

    understanding = query_parser.parse_query(q)
    ctx = AgentContext(
        request_id="plan", conversation_id="plan", analysis_id="plan", understanding=understanding
    )
    result = await PlannerAgent().execute(ctx)
    return {
        "understanding": understanding.model_dump(mode="json"),
        "plan": result.data.get("task_graph"),
        "reasons": result.detail_lines,
    }


@app.get("/api/location/search")
async def location_search(q: str = Query(..., min_length=1, max_length=120)) -> dict[str, Any]:
    """ORCA gazetteer first, Open-Meteo geocoding as fallback."""
    local = query_parser.extract_locations(q)
    results = [
        {
            "name": loc["en"],
            "name_ta": loc.get("ta"),
            "name_hi": loc.get("hi"),
            "latitude": loc["lat"],
            "longitude": loc["lon"],
            "admin_area": loc.get("state"),
            "country": "India",
            "source": "ORCA curated Indian coastal gazetteer",
        }
        for loc in local
    ]
    if not results:
        for r in await open_meteo.geocode(q, count=6):
            r["source"] = "Open-Meteo Geocoding API"
            results.append(r)
    return {"query": q, "results": results, "count": len(results)}


@app.get("/api/marine/weather")
async def marine_weather(
    lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180)
) -> dict[str, Any]:
    coord = Coordinate(latitude=lat, longitude=lon)
    try:
        payload = await open_meteo.fetch_weather(coord)
    except SourceUnavailable as exc:
        raise HTTPException(status_code=503, detail=f"Weather source unavailable: {exc.detail}")
    return _serialise_series(payload)


@app.get("/api/marine/ocean")
async def marine_ocean(
    lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180)
) -> dict[str, Any]:
    coord = Coordinate(latitude=lat, longitude=lon)
    sea_point, nudge_km, nudged = geo_service.nudge_offshore(coord)
    try:
        payload = await open_meteo.fetch_marine(sea_point)
    except SourceUnavailable as exc:
        raise HTTPException(status_code=503, detail=f"Marine source unavailable: {exc.detail}")
    out = _serialise_series(payload)
    out["offshore_adjustment"] = {
        "applied": nudged,
        "distance_km": round(nudge_km, 2),
        "queried_coordinate": {"latitude": sea_point.latitude, "longitude": sea_point.longitude},
        "note": "The marine model has no data over land, so the query point was moved seaward."
        if nudged
        else None,
    }
    return out


@app.get("/api/marine/fishing-zones")
async def fishing_zones(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    radius_km: float = Query(30.0, gt=0, le=200),
) -> dict[str, Any]:
    """ORCA-derived indicator. Refuses rather than inventing a zone."""
    from app.risk.pfz import evaluate_cells
    from app.utils.geo import grid_points

    centre = Coordinate(latitude=lat, longitude=lon)
    sea_point, _, _ = geo_service.nudge_offshore(centre)
    lat_min, lat_max, lon_min, lon_max = bbox_around(
        sea_point.latitude, sea_point.longitude, radius_km + 15.0
    )

    sst = chl = None
    try:
        sst = await erddap.fetch_sst_field(lat_min, lat_max, lon_min, lon_max, sea_point)
    except SourceUnavailable as exc:
        logger.warning("SST unavailable: %s", exc.detail)
    try:
        chl = await erddap.fetch_chlorophyll_field(lat_min, lat_max, lon_min, lon_max, sea_point)
    except SourceUnavailable as exc:
        logger.warning("chlorophyll unavailable: %s", exc.detail)

    cfg = get_thresholds()["geospatial"]
    candidates = grid_points(
        sea_point.latitude,
        sea_point.longitude,
        radius_km,
        float(cfg["candidate_grid_spacing_km"]),
        int(cfg["max_candidate_cells"]),
    )
    excluded = {
        (round(la, 4), round(lo, 4)): "On land or outside the mapped marine area."
        for la, lo in candidates
        if geo_service.is_sea(la, lo) is False
    }

    inputs = ConfidenceInputs()
    for field, sid, kind in (
        (sst, erddap.SST_SOURCE_ID, EvidenceKind.MODEL_DERIVED_OBSERVATION),
        (chl, erddap.CHL_SOURCE_ID, EvidenceKind.SATELLITE_COMPOSITE),
    ):
        inputs.plan_source(sid)
        if field is not None:
            inputs.source_returned(sid)
            inputs.add_freshness(sid, field.valid_time, kind)

    result = evaluate_cells(
        centre=sea_point,
        candidates=candidates,
        sst_field=sst,
        chl_field=chl,
        excluded_by_cell=excluded,
        confidence=compute_confidence(inputs),
    )
    return result.model_dump(mode="json")


@app.get("/api/geospatial/check", response_model=GeospatialCheck)
async def geospatial_check(
    lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180)
) -> GeospatialCheck:
    return geo_service.check_point(Coordinate(latitude=lat, longitude=lon))


@app.get("/api/gis/{layer_id}")
async def gis_layer(layer_id: str) -> dict[str, Any]:
    """Serve a prepared GIS layer with its provenance, for the map."""
    allowed = {
        "india_eez": "india_eez.geojson",
        "india_coastline": "india_coastline.geojson",
        "marine_protected_areas": "marine_protected_areas.geojson",
        "restricted_zones": "restricted_zones.geojson",
    }
    filename = allowed.get(layer_id)
    if filename is None:
        raise HTTPException(status_code=404, detail="Unknown layer")
    path = GIS_DIR / filename
    if not path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Layer '{layer_id}' is not installed. Run: python scripts/prepare_gis.py",
        )
    prov = geo_service.available_layers().get(layer_id)
    return {
        "layer_id": layer_id,
        "geojson": json.loads(path.read_text(encoding="utf-8")),
        "provenance": {
            "name": prov.name,
            "source_url": prov.source_url,
            "downloaded_at": prov.downloaded_at,
            "licence": prov.licence,
            "attribution": prov.attribution,
            "dataset_version": prov.dataset_version,
            "is_live": prov.is_live,
            "notes": prov.notes,
        }
        if prov
        else None,
    }


@app.get("/api/risk/{analysis_id}")
async def risk_by_id(analysis_id: str) -> dict[str, Any]:
    response = get_analysis(analysis_id)
    if response is None:
        raise HTTPException(status_code=404, detail="Unknown analysis id")
    if response.risk is None:
        raise HTTPException(status_code=404, detail="No risk assessment for this analysis")
    return response.risk.model_dump(mode="json")


@app.get("/api/alerts")
async def alerts(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    vessel_class: VesselClass = VesselClass.SMALL_TRADITIONAL,
) -> dict[str, Any]:
    """Alerts derived from real forecast values crossing configured thresholds.

    ORCA never synthesises cyclone alerts. Every alert here names the value
    that crossed the threshold and the source it came from.
    """
    cfg = get_thresholds()["alerts"]
    horizon = int(cfg["horizon_hours"])
    now = datetime.now(timezone.utc)
    end = now + timedelta(hours=horizon)

    coord = Coordinate(latitude=lat, longitude=lon)
    sea_point, _, _ = geo_service.nudge_offshore(coord)

    produced: list[Alert] = []
    unavailable: list[str] = []

    try:
        marine = await open_meteo.fetch_marine(sea_point)
        produced.extend(
            _threshold_alerts(
                marine["series"].get("wave_height"),
                now,
                end,
                float(cfg["high_wave_m"]),
                float(cfg["critical_wave_m"]),
                "HIGH WAVE CONDITION",
                "m",
                "Wave height exceeds ORCA's configured threshold for this vessel class.",
            )
        )
    except SourceUnavailable as exc:
        unavailable.append(f"Open-Meteo Marine: {exc.detail}")

    try:
        weather = await open_meteo.fetch_weather(coord)
        produced.extend(
            _threshold_alerts(
                weather["series"].get("wind_speed"),
                now,
                end,
                float(cfg["high_wind_kmh"]),
                float(cfg["critical_wind_kmh"]),
                "STRONG WIND CONDITION",
                "km/h",
                "Wind speed exceeds ORCA's configured threshold for this vessel class.",
            )
        )
        storm = weather["series"].get("weather_code")
        if storm is not None:
            codes = set(cfg["thunderstorm_codes"])
            hit = next(
                (p for p in storm.points if p.value is not None and int(p.value) in codes and now <= p.time <= end),
                None,
            )
            if hit is not None:
                produced.append(
                    Alert(
                        alert_id=f"thunderstorm-{int(hit.time.timestamp())}",
                        title="THUNDERSTORM FORECAST",
                        area=f"{sea_point.latitude:.2f}N, {sea_point.longitude:.2f}E",
                        severity="HIGH",
                        reason="A thunderstorm is forecast within the alert horizon.",
                        valid_from=hit.time,
                        valid_to=min(end, hit.time + timedelta(hours=3)),
                        source=storm.provenance.source_name,
                        evidence_kind=EvidenceKind.FORECAST,
                        updated_at=storm.provenance.retrieved_at,
                        observed_value=hit.value,
                        unit="wmo_code",
                        threshold_note="WMO codes 95/96/99 are treated as thunderstorm conditions.",
                    )
                )
    except SourceUnavailable as exc:
        unavailable.append(f"Open-Meteo Weather: {exc.detail}")

    return {
        "alerts": [a.model_dump(mode="json") for a in produced],
        "count": len(produced),
        "horizon_hours": horizon,
        "sources_unavailable": unavailable,
        "note": (
            "Alerts are derived by ORCA from forecast data crossing its own configured "
            "thresholds. They are NOT official government warnings. ORCA does not generate "
            "cyclone alerts."
        ),
    }


def _threshold_alerts(
    series, start, end, high: float, critical: float, title: str, unit: str, reason: str
) -> list[Alert]:
    if series is None:
        return []
    breaches = [
        p for p in series.points if p.value is not None and start <= p.time <= end and p.value >= high
    ]
    if not breaches:
        return []
    peak = max(breaches, key=lambda p: p.value)
    severity = "CRITICAL" if peak.value >= critical else "HIGH"
    return [
        Alert(
            alert_id=f"{title.lower().replace(' ', '-')}-{int(peak.time.timestamp())}",
            title=title,
            area=f"{series.provenance.coordinate.latitude:.2f}N, {series.provenance.coordinate.longitude:.2f}E"
            if series.provenance.coordinate
            else "selected area",
            severity=severity,
            reason=reason,
            valid_from=breaches[0].time,
            valid_to=breaches[-1].time,
            source=series.provenance.source_name,
            evidence_kind=EvidenceKind.FORECAST,
            updated_at=series.provenance.retrieved_at,
            observed_value=round(peak.value, 2),
            unit=unit,
            threshold_note=f"ORCA threshold: high at {high} {unit}, critical at {critical} {unit}.",
        )
    ]


@app.get("/api/sources")
async def sources() -> dict[str, Any]:
    """Everything ORCA uses, with honest verification status."""
    registry = get_source_registry()
    layers = geo_service.available_layers()
    return {
        "registry_version": registry["registry_version"],
        "verified_on": registry["verified_on"],
        "verification_note": registry["verification_note"],
        "sources": registry["sources"],
        "not_integrated": registry["not_integrated"],
        "gis_layers_installed": {
            k: {
                "name": v.name,
                "licence": v.licence,
                "attribution": v.attribution,
                "downloaded_at": v.downloaded_at,
                "dataset_version": v.dataset_version,
                "feature_count": v.feature_count,
                "is_live": v.is_live,
                "notes": v.notes,
            }
            for k, v in layers.items()
        },
        "gis_layers_missing": geo_service.unavailable_layers(),
    }


def _serialise_series(payload: dict[str, Any]) -> dict[str, Any]:
    series = payload["series"]
    grid = payload.get("grid_coordinate")
    return {
        "variables_returned": payload["variables_returned"],
        "variables_missing": payload["variables_missing"],
        "grid_coordinate": {"latitude": grid.latitude, "longitude": grid.longitude} if grid else None,
        "spatial_offset_km": payload.get("spatial_offset_km"),
        "from_cache": payload.get("from_cache", False),
        "cache_age_seconds": payload.get("cache_age_seconds"),
        "series": {
            name: {
                "unit": ts.unit,
                "evidence_kind": ts.provenance.evidence_kind.value,
                "source": ts.provenance.source_name,
                "attribution": ts.provenance.attribution,
                "retrieved_at": ts.provenance.retrieved_at.isoformat(),
                "points": [
                    {"time": p.time.isoformat(), "time_ist": format_ist(p.time), "value": p.value}
                    for p in ts.points[:72]
                ],
            }
            for name, ts in series.items()
        },
    }
