"""Geospatial reasoning over ORCA's versioned local GIS layers.

Design notes
------------
* Geometry is NEVER hard-coded. Every layer is loaded from data/gis/*.geojson,
  which scripts/prepare_gis.py downloads from an authoritative source and
  stamps with a .provenance.json sidecar. A layer with no provenance record is
  refused, so nothing unattributed can reach the UI.
* A layer that is absent is reported as unavailable. ORCA never substitutes
  invented polygons.
* Verified empirically on 2026-08-26: the Marine Regions EEZ polygon for India
  EXCLUDES land (Chennai city, Bengaluru and Rameswaram town all test outside;
  10 km offshore and mid-Bay test inside). ORCA therefore uses "inside the EEZ"
  as its principled sea test rather than guessing at a coastline side.
* PostGIS is optional. When DATABASE_URL is configured the same layers are
  queried in PostGIS; otherwise identical results are computed in-process from
  the same files. Results do not differ - only the execution engine does.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.config import GIS_DIR, get_thresholds
from app.schemas.core import Coordinate, GeospatialCheck, ZoneHit
from app.utils.geo import (
    bbox_around,
    destination_point,
    distance_to_geometry_km,
    haversine_km,
    point_in_geometry,
)

logger = logging.getLogger("orca.geospatial")


@dataclass
class LayerProvenance:
    layer_id: str
    name: str
    source_url: str
    downloaded_at: str
    licence: str
    attribution: str
    geometry_type: str
    feature_count: int
    dataset_version: str | None
    notes: str
    is_live: bool = False


class GeoLayer:
    """A GeoJSON layer plus its provenance and a bounding-box index."""

    def __init__(self, path: Path, provenance: LayerProvenance) -> None:
        self.path = path
        self.provenance = provenance
        with path.open("r", encoding="utf-8") as fh:
            self._data = json.load(fh)
        self.features: list[dict[str, Any]] = self._data.get("features", [])
        self._bboxes: list[tuple[float, float, float, float]] = [
            _feature_bbox(f) for f in self.features
        ]

    def features_near(self, lat: float, lon: float, pad_deg: float) -> list[int]:
        """Indices of features whose bbox is within `pad_deg` of the point."""
        out: list[int] = []
        for i, (min_lon, min_lat, max_lon, max_lat) in enumerate(self._bboxes):
            if (
                min_lon - pad_deg <= lon <= max_lon + pad_deg
                and min_lat - pad_deg <= lat <= max_lat + pad_deg
            ):
                out.append(i)
        return out

    def contains(self, lat: float, lon: float) -> dict[str, Any] | None:
        for i in self.features_near(lat, lon, 0.0):
            geom = self.features[i].get("geometry")
            if geom and point_in_geometry(lat, lon, geom):
                return self.features[i]
        return None

    def min_distance_km(self, lat: float, lon: float, search_pad_deg: float = 2.0) -> float | None:
        best: float | None = None
        idxs = self.features_near(lat, lon, search_pad_deg)
        if not idxs:
            idxs = range(len(self.features))  # type: ignore[assignment]
        for i in idxs:
            geom = self.features[i].get("geometry")
            if not geom:
                continue
            d = distance_to_geometry_km(lat, lon, geom)
            if d is not None and (best is None or d < best):
                best = d
        return best


def _feature_bbox(feature: dict[str, Any]) -> tuple[float, float, float, float]:
    geom = feature.get("geometry") or {}
    coords = geom.get("coordinates")
    min_lon = min_lat = float("inf")
    max_lon = max_lat = float("-inf")

    def walk(node: Any) -> None:
        nonlocal min_lon, min_lat, max_lon, max_lat
        if isinstance(node, (list, tuple)):
            if len(node) >= 2 and all(isinstance(v, (int, float)) for v in node[:2]):
                lon, lat = float(node[0]), float(node[1])
                min_lon = min(min_lon, lon)
                max_lon = max(max_lon, lon)
                min_lat = min(min_lat, lat)
                max_lat = max(max_lat, lat)
            else:
                for child in node:
                    walk(child)

    walk(coords)
    if min_lon == float("inf"):
        return (0.0, 0.0, 0.0, 0.0)
    return (min_lon, min_lat, max_lon, max_lat)


def _load_layer(layer_id: str, filename: str) -> GeoLayer | None:
    """Load a layer only if BOTH the geometry and its provenance record exist."""
    path = GIS_DIR / filename
    sidecar = path.with_suffix(".provenance.json")
    if not path.exists():
        logger.warning("GIS layer %s absent at %s - reporting unavailable", layer_id, path)
        return None
    if not sidecar.exists():
        logger.warning(
            "GIS layer %s has no provenance sidecar - refusing to load unattributed geometry",
            layer_id,
        )
        return None
    try:
        raw = json.loads(sidecar.read_text(encoding="utf-8"))
        prov = LayerProvenance(
            layer_id=raw.get("layer_id", layer_id),
            name=raw.get("name", layer_id),
            source_url=raw.get("source_url", ""),
            downloaded_at=raw.get("downloaded_at", ""),
            licence=raw.get("licence", "unknown"),
            attribution=raw.get("attribution", ""),
            geometry_type=raw.get("geometry_type", "unknown"),
            feature_count=int(raw.get("feature_count", 0)),
            dataset_version=raw.get("dataset_version"),
            notes=raw.get("notes", ""),
            is_live=bool(raw.get("is_live", False)),
        )
        return GeoLayer(path, prov)
    except Exception as exc:  # noqa: BLE001
        logger.error("failed to load GIS layer %s: %s", layer_id, exc)
        return None


@lru_cache(maxsize=1)
def _layers() -> dict[str, GeoLayer | None]:
    return {
        "india_eez": _load_layer("india_eez", "india_eez.geojson"),
        "india_coastline": _load_layer("india_coastline", "india_coastline.geojson"),
        "marine_protected_areas": _load_layer(
            "marine_protected_areas", "marine_protected_areas.geojson"
        ),
        "restricted_zones": _load_layer("restricted_zones", "restricted_zones.geojson"),
    }


def available_layers() -> dict[str, LayerProvenance]:
    return {k: v.provenance for k, v in _layers().items() if v is not None}


def unavailable_layers() -> list[str]:
    return [k for k, v in _layers().items() if v is None]


# ---------------------------------------------------------------------------
# Primitive queries
# ---------------------------------------------------------------------------


def inside_eez(lat: float, lon: float) -> bool | None:
    """True/False, or None when the EEZ layer is unavailable."""
    layer = _layers().get("india_eez")
    if layer is None:
        return None
    return layer.contains(lat, lon) is not None


def distance_to_coast_km(lat: float, lon: float) -> float | None:
    layer = _layers().get("india_coastline")
    if layer is None:
        return None
    return layer.min_distance_km(lat, lon, search_pad_deg=3.0)


def distance_to_eez_boundary_km(lat: float, lon: float) -> float | None:
    """Distance to the nearest mapped EEZ polygon EDGE, in km.

    NOTE ON MEANING: an EEZ polygon is bounded on the landward side by the
    coastline and on the seaward side by the 200 NM limit or a neighbouring
    state's median line. This function returns the nearest edge of ANY kind.
    Use `classify_eez_edge` to find out which kind it is before warning a user
    about a maritime boundary.
    """
    layer = _layers().get("india_eez")
    if layer is None:
        return None
    best: float | None = None
    for feature in layer.features:
        geom = feature.get("geometry")
        if not geom:
            continue
        # Distance to the polygon EDGE, so treat rings as lines. Using the
        # polygon directly would return 0 for any interior point.
        rings = _rings_of(geom)
        for ring in rings:
            d = distance_to_geometry_km(lat, lon, {"type": "LineString", "coordinates": ring})
            if d is not None and (best is None or d < best):
                best = d
    return best


# If the nearest EEZ edge and the nearest coastline are within this distance of
# each other, the edge is taken to be the shoreline side of the EEZ rather than
# a maritime boundary. Tuned against the measured case: a point 18.1 km off
# Chennai sits 18.4 km from the nearest EEZ edge - clearly the same shore.
_SHORE_COINCIDENCE_TOLERANCE_KM = 5.0


def classify_eez_edge(
    lat: float, lon: float, coast_km: float | None = None
) -> tuple[float | None, str]:
    """Return (distance_to_nearest_eez_edge_km, edge_kind).

    edge_kind is one of:
      "shore"            - the nearest edge coincides with the coastline
      "maritime_boundary"- a seaward limit or neighbouring-state median line
      "unknown"          - not enough layer information to decide

    KNOWN LIMITATION: this reports only the NEAREST edge. Where a maritime
    boundary lies farther away than the shore - for example the India-Sri Lanka
    line in the Palk Strait when the vessel is close inshore - the shore wins
    and no boundary warning is raised. ORCA therefore under-warns rather than
    raising a boundary alarm it cannot substantiate.
    """
    edge_km = distance_to_eez_boundary_km(lat, lon)
    if edge_km is None:
        return None, "unknown"
    if coast_km is None:
        coast_km = distance_to_coast_km(lat, lon)
    if coast_km is None:
        return edge_km, "unknown"
    if abs(edge_km - coast_km) <= _SHORE_COINCIDENCE_TOLERANCE_KM:
        return edge_km, "shore"
    return edge_km, "maritime_boundary"


def _rings_of(geom: dict[str, Any]) -> list[list[list[float]]]:
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    if gtype == "Polygon":
        return list(coords)
    if gtype == "MultiPolygon":
        return [ring for poly in coords for ring in poly]
    return []


def is_sea(lat: float, lon: float) -> bool | None:
    """Sea test. Uses EEZ containment, which was verified to exclude land.

    Returns None when the layer is unavailable, so callers can degrade rather
    than assume.
    """
    return inside_eez(lat, lon)


def nudge_offshore(
    coordinate: Coordinate,
    min_offshore_km: float | None = None,
    max_nudge_km: float | None = None,
) -> tuple[Coordinate, float, bool]:
    """Move a coastal/land point to the nearest usable sea point.

    Required because the marine forecast API returns nothing for land cells.
    Searches outward along 24 bearings and returns the closest candidate that
    is inside the EEZ and far enough from the coastline.

    Returns (coordinate, nudge_distance_km, was_nudged).
    """
    cfg = get_thresholds()["geospatial"]
    min_off = min_offshore_km if min_offshore_km is not None else float(cfg["min_offshore_km"])
    max_nudge = max_nudge_km if max_nudge_km is not None else float(cfg["max_offshore_nudge_km"])

    sea = is_sea(coordinate.latitude, coordinate.longitude)
    if sea is None:
        # No EEZ layer: cannot reason about land/sea. Return unchanged and let
        # the marine client's own failure path handle it honestly.
        return coordinate, 0.0, False

    if sea:
        coast_d = distance_to_coast_km(coordinate.latitude, coordinate.longitude)
        if coast_d is None or coast_d >= min_off:
            return coordinate, 0.0, False

    best: tuple[float, float, float] | None = None  # (distance, lat, lon)
    for step_km in [d * 2.5 for d in range(1, int(max_nudge / 2.5) + 1)]:
        for bearing in range(0, 360, 15):
            plat, plon = destination_point(
                coordinate.latitude, coordinate.longitude, float(bearing), step_km
            )
            if not is_sea(plat, plon):
                continue
            coast_d = distance_to_coast_km(plat, plon)
            if coast_d is not None and coast_d < min_off:
                continue
            if best is None or step_km < best[0]:
                best = (step_km, plat, plon)
        if best is not None:
            break

    if best is None:
        return coordinate, 0.0, False

    dist, blat, blon = best
    return Coordinate(latitude=blat, longitude=blon), dist, True


# ---------------------------------------------------------------------------
# Composite check
# ---------------------------------------------------------------------------


def check_point(coordinate: Coordinate) -> GeospatialCheck:
    """Full spatial check for a point: EEZ, coastline and restriction layers."""
    cfg = get_thresholds()
    lat, lon = coordinate.latitude, coordinate.longitude
    layers = _layers()

    consulted: list[str] = []
    unavailable: list[str] = []
    zone_hits: list[ZoneHit] = []
    warnings: list[str] = []

    # --- EEZ ---
    # --- Coastline first: the EEZ edge classification depends on it ---
    coast_km: float | None = None
    coast_layer = layers.get("india_coastline")
    if coast_layer is not None:
        consulted.append(coast_layer.provenance.name)
        coast_km = distance_to_coast_km(lat, lon)
    else:
        unavailable.append("india_coastline")

    eez_layer = layers.get("india_eez")
    in_eez: bool | None = None
    eez_name: str | None = None
    eez_boundary_km: float | None = None
    if eez_layer is not None:
        consulted.append(eez_layer.provenance.name)
        feat = eez_layer.contains(lat, lon)
        in_eez = feat is not None
        if feat is not None:
            eez_name = feat.get("properties", {}).get("geoname")

        eez_boundary_km, edge_kind = classify_eez_edge(lat, lon, coast_km)
        warn_km = float(cfg["risk"]["spatial"]["eez_proximity_warn_km"])

        if in_eez is False:
            # Being on land is not a maritime-boundary event; say what is true.
            if coast_km is not None and coast_km <= 5.0:
                warnings.append(
                    "This position is on or very near land, outside the mapped marine area. "
                    "Select a point at sea for a marine assessment."
                )
            else:
                warnings.append(
                    "This position is outside the Indian Exclusive Economic Zone as mapped by "
                    "the Marine Regions reference layer. Verify your position and applicable "
                    "permissions before proceeding."
                )
        elif (
            eez_boundary_km is not None
            and eez_boundary_km <= warn_km
            and edge_kind == "maritime_boundary"
        ):
            # Only warn when the nearby edge is genuinely a maritime boundary,
            # never when it is simply the shoreline side of the polygon.
            warnings.append(
                f"Approximately {eez_boundary_km:.1f} km from a mapped maritime boundary. "
                "Boundary geometry is indicative only and carries no legal status - "
                "navigate using official charts."
            )
    else:
        unavailable.append("india_eez")

    # --- Restriction layers (MPA / restricted zones) ---
    prox_km = float(cfg["risk"]["spatial"]["restricted_proximity_warn_km"])
    for layer_id, zone_type in (
        ("marine_protected_areas", "marine_protected_area"),
        ("restricted_zones", "restricted_zone"),
    ):
        layer = layers.get(layer_id)
        if layer is None:
            unavailable.append(layer_id)
            continue
        consulted.append(layer.provenance.name)
        for idx in layer.features_near(lat, lon, 1.0):
            feature = layer.features[idx]
            geom = feature.get("geometry")
            if not geom:
                continue
            props = feature.get("properties", {})
            name = props.get("NAME") or props.get("name") or f"{zone_type} #{idx}"
            if point_in_geometry(lat, lon, geom):
                rel, dist = "inside", 0.0
            else:
                d = distance_to_geometry_km(lat, lon, geom)
                if d is None or d > prox_km:
                    continue
                rel, dist = "near", d
            zone_hits.append(
                ZoneHit(
                    zone_id=str(props.get("WDPAID") or props.get("id") or f"{layer_id}:{idx}"),
                    zone_name=str(name),
                    zone_type=zone_type,
                    relationship=rel,  # type: ignore[arg-type]
                    distance_km=dist,
                    layer_source=layer.provenance.name,
                    layer_licence=layer.provenance.licence,
                    layer_downloaded_at=layer.provenance.downloaded_at,
                )
            )
            if rel == "inside":
                warnings.append(
                    f"Position falls inside '{name}' as mapped by {layer.provenance.name}. "
                    "Check the applicable rules for this area before fishing."
                )
            else:
                warnings.append(
                    f"Approximately {dist:.1f} km from '{name}' ({layer.provenance.name})."
                )

    return GeospatialCheck(
        coordinate=coordinate,
        distance_to_coast_km=coast_km,
        inside_eez=in_eez,
        eez_name=eez_name,
        distance_to_eez_boundary_km=eez_boundary_km,
        zone_hits=zone_hits,
        layers_consulted=consulted,
        layers_unavailable=unavailable,
        warnings=warnings,
    )
