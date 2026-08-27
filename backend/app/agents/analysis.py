"""Agents 7-8: Risk Assessment and Visualization/Reporting."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from app.agents.base import Agent, AgentContext
from app.core.config import get_thresholds
from app.data_sources import erddap
from app.geospatial import service as geo_service
from app.risk.confidence import compute_confidence, confidence_label
from app.risk.engine import assess_risk, risk_headline, sample_series, window_extreme
from app.risk.pfz import evaluate_cells
from app.schemas.core import (
    AgentName,
    AgentResult,
    ChartSeries,
    Coordinate,
    EvidenceCard,
    EvidenceKind,
    Intent,
    MapLayer,
    RiskLevel,
    TimeSeriesPoint,
)
from app.utils.geo import grid_points
from app.utils.units import format_ist

logger = logging.getLogger("orca.agents.analysis")

_RISK_COLOURS = {
    RiskLevel.LOW: "#1f9d76",
    RiskLevel.MODERATE: "#d9a400",
    RiskLevel.HIGH: "#e2622f",
    RiskLevel.CRITICAL: "#d13438",
}


class RiskAssessmentAgent(Agent):
    """Agent 7 - deterministic risk. No LLM anywhere in this path."""

    name = AgentName.RISK_ASSESSMENT
    label = "Risk Assessment"

    async def run(self, ctx: AgentContext) -> AgentResult:
        loc = ctx.understanding.location
        if loc is None:
            return self.skipped("No location resolved; risk not assessed.")

        weather = ctx.scratch.get("weather_series") or {}
        marine = ctx.scratch.get("marine_series") or {}
        geo = ctx.scratch.get("geospatial")
        point = ctx.scratch.get("sea_point") or loc.coordinate
        tr = ctx.understanding.time_range

        if tr is not None:
            target = tr.start + (tr.end - tr.start) / 2
            wave, wave_t = window_extreme(marine.get("wave_height"), tr.start, tr.end, "max")
            wind, _ = window_extreme(weather.get("wind_speed"), tr.start, tr.end, "max")
            gust, _ = window_extreme(weather.get("wind_gusts"), tr.start, tr.end, "max")
            precip, _ = window_extreme(weather.get("precipitation"), tr.start, tr.end, "max")
            code, _ = window_extreme(weather.get("weather_code"), tr.start, tr.end, "max")
            current, _ = window_extreme(marine.get("current_velocity"), tr.start, tr.end, "max")
            basis = f"worst value in the requested window ({tr.label or 'selected period'})"
        else:
            target = datetime.now(timezone.utc)
            wave, _, _ = sample_series(marine.get("wave_height"), target)
            wind, _, _ = sample_series(weather.get("wind_speed"), target)
            gust, _, _ = sample_series(weather.get("wind_gusts"), target)
            precip, _, _ = sample_series(weather.get("precipitation"), target)
            code, _, _ = sample_series(weather.get("weather_code"), target)
            current, _, _ = sample_series(marine.get("current_velocity"), target)
            basis = "nearest forecast hour to now"

        confidence = compute_confidence(ctx.confidence_inputs)

        risk = assess_risk(
            coordinate=point,
            valid_time=target,
            vessel_class=ctx.understanding.vessel_class,
            wave_height_m=wave,
            wind_speed_kmh=wind,
            wind_gusts_kmh=gust,
            weather_code=code,
            precipitation_mm=precip,
            current_kmh=current,
            geospatial=geo,
            confidence=confidence,
        )
        risk.data_freshness = ctx.confidence_inputs.freshness
        ctx.scratch["risk"] = risk
        ctx.scratch["risk_basis"] = basis

        detail = [
            f"Risk level {risk.risk_level.value} (score {risk.score:.1f}/100), computed from the {basis}.",
            f"Data confidence {confidence.overall:.0%} ({confidence_label(confidence.overall)}).",
        ]
        detail.extend(f"{f.label}: {f.basis}" for f in risk.factors[:4])
        for cap in confidence.caps_applied:
            detail.append(cap)

        # --- Fishing potential (only when the planner asked for it) ---
        if ctx.understanding.intent == Intent.FISHING_POTENTIAL:
            await self._fishing_potential(ctx, point, confidence)

        return self.ok(
            f"{risk.risk_level.value} risk - {risk_headline(risk.risk_level)}",
            detail_lines=detail,
            data={
                "risk_level": risk.risk_level.value,
                "score": risk.score,
                "confidence": round(confidence.overall, 3),
            },
        )

    async def _fishing_potential(
        self, ctx: AgentContext, centre: Coordinate, confidence
    ) -> None:
        cfg = get_thresholds()["geospatial"]
        radius = ctx.understanding.radius_km or float(cfg["default_search_radius_km"])
        spacing = float(cfg["candidate_grid_spacing_km"])
        max_cells = int(cfg["max_candidate_cells"])

        candidates = grid_points(centre.latitude, centre.longitude, radius, spacing, max_cells)

        # Exclude land and restricted cells using the real GIS layers.
        excluded: dict[tuple[float, float], str] = {}
        def classify(latlon: tuple[float, float]) -> tuple[tuple[float, float], str | None]:
            lat, lon = latlon
            key = (round(lat, 4), round(lon, 4))
            sea = geo_service.is_sea(lat, lon)
            if sea is False:
                return key, "On land or outside the mapped marine area."
            return key, None

        classified = await asyncio.to_thread(lambda: [classify(c) for c in candidates])
        for key, reason in classified:
            if reason:
                excluded[key] = reason

        sst_field = ctx.scratch.get("sst_field")
        chl_field = ctx.scratch.get("chl_field")

        result = evaluate_cells(
            centre=centre,
            candidates=candidates,
            sst_field=sst_field,
            chl_field=chl_field,
            excluded_by_cell=excluded,
            confidence=confidence,
        )
        ctx.scratch["fishing_potential"] = result


class VisualizationAgent(Agent):
    """Agent 8 - converts structured results into strictly-typed UI objects.

    Never emits HTML and never accepts LLM-authored markup. Every layer carries
    its source, evidence kind and timestamp.
    """

    name = AgentName.VISUALIZATION
    label = "Report Generation"

    async def run(self, ctx: AgentContext) -> AgentResult:
        layers: list[MapLayer] = []
        charts: list[ChartSeries] = []
        evidence: list[EvidenceCard] = []

        loc = ctx.understanding.location
        point = ctx.scratch.get("sea_point") or (loc.coordinate if loc else None)
        risk = ctx.scratch.get("risk")

        # --- Selected location marker ---
        if loc is not None:
            layers.append(
                MapLayer(
                    layer_id="selected_location",
                    label=f"Selected location: {loc.name}",
                    geometry_type="FeatureCollection",
                    geojson={
                        "type": "FeatureCollection",
                        "features": [
                            {
                                "type": "Feature",
                                "geometry": {
                                    "type": "Point",
                                    "coordinates": [loc.coordinate.longitude, loc.coordinate.latitude],
                                },
                                "properties": {"name": loc.name, "kind": "requested"},
                            }
                        ],
                    },
                    style={"color": "#5ac8fa", "radius": 7},
                    source=loc.source,
                    evidence_kind=EvidenceKind.USER_PROVIDED,
                    visible_by_default=True,
                )
            )

        # --- Assessment point (may be nudged offshore) ---
        if point is not None and risk is not None:
            nudge = ctx.scratch.get("sea_point_nudge_km") or 0.0
            layers.append(
                MapLayer(
                    layer_id="assessment_point",
                    label="Assessed position",
                    geometry_type="FeatureCollection",
                    geojson={
                        "type": "FeatureCollection",
                        "features": [
                            {
                                "type": "Feature",
                                "geometry": {
                                    "type": "Point",
                                    "coordinates": [point.longitude, point.latitude],
                                },
                                "properties": {
                                    "risk_level": risk.risk_level.value,
                                    "score": risk.score,
                                    "nudged_km": round(nudge, 1),
                                },
                            }
                        ],
                    },
                    style={"color": _RISK_COLOURS[risk.risk_level], "radius": 9},
                    legend=[
                        {"label": lvl.value, "color": _RISK_COLOURS[lvl]}
                        for lvl in (RiskLevel.LOW, RiskLevel.MODERATE, RiskLevel.HIGH, RiskLevel.CRITICAL)
                    ],
                    source="ORCA deterministic risk engine",
                    evidence_kind=EvidenceKind.ORCA_DERIVED,
                    timestamp=risk.valid_time,
                    visible_by_default=True,
                )
            )

        # --- Search radius ---
        if point is not None and ctx.understanding.intent == Intent.FISHING_POTENTIAL:
            cfg = get_thresholds()["geospatial"]
            radius = ctx.understanding.radius_km or float(cfg["default_search_radius_km"])
            layers.append(
                MapLayer(
                    layer_id="search_radius",
                    label=f"Search area ({radius:.0f} km)",
                    geometry_type="Polygon",
                    geojson=_circle_geojson(point, radius),
                    style={"color": "#5ac8fa", "fill_opacity": 0.06, "dash": True},
                    source="ORCA search parameters",
                    evidence_kind=EvidenceKind.ORCA_DERIVED,
                    visible_by_default=True,
                )
            )

        # --- Fishing potential cells ---
        fp = ctx.scratch.get("fishing_potential")
        if fp is not None and fp.sufficient_data:
            features = []
            for cell in fp.cells:
                if cell.score is None:
                    continue
                features.append(
                    {
                        "type": "Feature",
                        "geometry": {
                            "type": "Point",
                            "coordinates": [cell.coordinate.longitude, cell.coordinate.latitude],
                        },
                        "properties": {
                            "score": cell.score,
                            "band": cell.band,
                            "distance_km": round(cell.distance_km or 0.0, 1),
                            "factors": [
                                {
                                    "key": f.key,
                                    "label": f.label,
                                    "score": round(f.score, 1),
                                    "value": f.observed_value,
                                    "unit": f.unit,
                                }
                                for f in cell.factors
                            ],
                        },
                    }
                )
            layers.append(
                MapLayer(
                    layer_id="fishing_potential",
                    label="ORCA-derived fishing potential indicator",
                    geometry_type="FeatureCollection",
                    geojson={"type": "FeatureCollection", "features": features},
                    style={"kind": "graduated", "property": "score"},
                    legend=[
                        {"label": "Lower (0-35)", "color": "#2b5d8a"},
                        {"label": "Moderate (35-65)", "color": "#4fb3a5"},
                        {"label": "Higher (65-100)", "color": "#7ddf64"},
                    ],
                    source="ORCA-derived indicator from NOAA CoastWatch SST and chlorophyll-a",
                    evidence_kind=EvidenceKind.ORCA_DERIVED,
                    visible_by_default=True,
                    attribution=(
                        "Analytical estimate. NOT an official government fishing advisory."
                    ),
                )
            )

        # --- GIS reference layers ---
        for layer_id, filename, label, colour in (
            ("india_eez", "india_eez.geojson", "Indian EEZ (indicative)", "#8a6ad9"),
            ("india_coastline", "india_coastline.geojson", "Coastline", "#7d8590"),
        ):
            prov = geo_service.available_layers().get(layer_id)
            if prov is None:
                continue
            layers.append(
                MapLayer(
                    layer_id=layer_id,
                    label=label,
                    geometry_type="FeatureCollection",
                    geojson={"type": "FeatureCollection", "features": []},  # fetched on demand
                    style={"color": colour, "fill_opacity": 0.04},
                    source=prov.name,
                    evidence_kind=EvidenceKind.STATIC_REFERENCE_DATASET,
                    attribution=prov.attribution,
                    visible_by_default=False,
                )
            )

        # --- Charts ---
        marine = ctx.scratch.get("marine_series") or {}
        weather = ctx.scratch.get("weather_series") or {}
        tr = ctx.understanding.time_range
        cfg = get_thresholds()

        def add_chart(series_map, key, chart_id, label, thresholds):
            ts = series_map.get(key)
            if ts is None:
                return
            pts = [p for p in ts.points if p.value is not None][:72]
            if not pts:
                return
            charts.append(
                ChartSeries(
                    chart_id=chart_id,
                    label=label,
                    unit=ts.unit,
                    series=[TimeSeriesPoint(time=p.time, value=p.value) for p in pts],
                    source=ts.provenance.source_name,
                    evidence_kind=ts.provenance.evidence_kind,
                    threshold_lines=thresholds,
                )
            )

        profile = "mechanized" if ctx.understanding.vessel_class.value == "mechanized" else "small_traditional"
        add_chart(
            marine, "wave_height", "wave_height", "Wave height",
            [
                {"label": "High", "value": float(cfg["risk"]["wave"][profile]["hard_high_m"])},
                {"label": "Critical", "value": float(cfg["risk"]["wave"][profile]["hard_critical_m"])},
            ],
        )
        add_chart(
            weather, "wind_speed", "wind_speed", "Wind speed",
            [
                {"label": "High", "value": float(cfg["risk"]["wind"][profile]["hard_high_kmh"])},
                {"label": "Critical", "value": float(cfg["risk"]["wind"][profile]["hard_critical_kmh"])},
            ],
        )

        # --- Evidence cards ---
        for series_map in (marine, weather):
            for key, ts in series_map.items():
                sample = next((p for p in ts.points if p.value is not None), None)
                if sample is None:
                    continue
                evidence.append(
                    EvidenceCard(
                        title=key.replace("_", " ").title(),
                        source_name=ts.provenance.source_name,
                        evidence_kind=ts.provenance.evidence_kind,
                        retrieved_at=ts.provenance.retrieved_at,
                        valid_time=sample.time,
                        variable=ts.provenance.variable,
                        value_text=f"{sample.value:g} {ts.unit}",
                        coordinate=ts.provenance.coordinate,
                        attribution=ts.provenance.attribution,
                    )
                )

        for field_key, field in (
            ("sst_field", ctx.scratch.get("sst_field")),
            ("chl_field", ctx.scratch.get("chl_field")),
        ):
            if field is None:
                continue
            near = field.nearest(point.latitude, point.longitude) if point else None
            limitations = []
            if field.provenance.evidence_kind == EvidenceKind.SATELLITE_COMPOSITE:
                limitations.append(
                    "Monthly composite - not a current observation."
                )
            limitations.append(f"{field.coverage_fraction:.0%} valid coverage over the requested area.")
            evidence.append(
                EvidenceCard(
                    title="Sea surface temperature" if field_key == "sst_field" else "Chlorophyll-a",
                    source_name=field.provenance.source_name,
                    evidence_kind=field.provenance.evidence_kind,
                    retrieved_at=field.provenance.retrieved_at,
                    valid_time=field.valid_time,
                    variable=field.provenance.variable,
                    value_text=f"{near[0]:.3f} {field.unit}" if near else "no valid cell nearby",
                    dataset_id=field.provenance.dataset_id,
                    attribution=field.provenance.attribution,
                    limitations=limitations,
                )
            )

        ctx.scratch["map_layers"] = layers
        ctx.scratch["charts"] = charts
        ctx.scratch["evidence"] = evidence

        return self.ok(
            f"Prepared {len(layers)} map layer(s), {len(charts)} chart(s), {len(evidence)} evidence card(s).",
            detail_lines=[f"Layer: {layer.label}" for layer in layers],
        )


def _circle_geojson(centre: Coordinate, radius_km: float, segments: int = 72) -> dict:
    from app.utils.geo import destination_point

    ring = []
    for i in range(segments + 1):
        bearing = (360.0 / segments) * i
        lat, lon = destination_point(centre.latitude, centre.longitude, bearing, radius_km)
        ring.append([lon, lat])
    return {"type": "Polygon", "coordinates": [ring]}
