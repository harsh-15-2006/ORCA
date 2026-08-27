"""Geodesy helpers used across the geospatial, risk and PFZ layers.

Deliberately dependency-light (pure math) so these work identically whether or
not PostGIS/GeoPandas are installed.
"""

from __future__ import annotations

import math

EARTH_RADIUS_KM = 6371.0088  # IUGG mean radius


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlam / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def initial_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial great-circle bearing from point 1 to point 2, degrees from north."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlam = math.radians(lon2 - lon1)
    y = math.sin(dlam) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dlam)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def destination_point(lat: float, lon: float, bearing_deg: float, distance_km: float) -> tuple[float, float]:
    """Point reached by travelling `distance_km` along `bearing_deg`."""
    ang = distance_km / EARTH_RADIUS_KM
    br = math.radians(bearing_deg)
    p1 = math.radians(lat)
    l1 = math.radians(lon)
    p2 = math.asin(math.sin(p1) * math.cos(ang) + math.cos(p1) * math.sin(ang) * math.cos(br))
    l2 = l1 + math.atan2(
        math.sin(br) * math.sin(ang) * math.cos(p1),
        math.cos(ang) - math.sin(p1) * math.sin(p2),
    )
    lat2 = math.degrees(p2)
    lon2 = (math.degrees(l2) + 540.0) % 360.0 - 180.0
    return lat2, lon2


def bbox_around(lat: float, lon: float, radius_km: float) -> tuple[float, float, float, float]:
    """Axis-aligned bounding box (lat_min, lat_max, lon_min, lon_max).

    Longitude degrees are widened by 1/cos(lat) so the box genuinely contains
    the circle. Clamped to valid WGS84 ranges and guarded near the poles.
    """
    dlat = radius_km / 111.32
    coslat = math.cos(math.radians(lat))
    dlon = radius_km / (111.32 * max(coslat, 1e-6))
    dlon = min(dlon, 180.0)
    return (
        max(-90.0, lat - dlat),
        min(90.0, lat + dlat),
        max(-180.0, lon - dlon),
        min(180.0, lon + dlon),
    )


def grid_points(
    lat: float,
    lon: float,
    radius_km: float,
    spacing_km: float,
    max_points: int = 240,
) -> list[tuple[float, float]]:
    """Candidate points on a regular grid inside a circle.

    Used to scan an area for fishing potential. Returns points ordered by
    distance from the centre so truncation keeps the nearest candidates.
    """
    if spacing_km <= 0:
        raise ValueError("spacing_km must be positive")
    steps = max(1, int(radius_km // spacing_km))
    out: list[tuple[float, float, float]] = []
    for i in range(-steps, steps + 1):
        for j in range(-steps, steps + 1):
            north_km = i * spacing_km
            east_km = j * spacing_km
            d = math.hypot(north_km, east_km)
            if d > radius_km:
                continue
            plat = lat + north_km / 111.32
            coslat = math.cos(math.radians(lat))
            plon = lon + east_km / (111.32 * max(coslat, 1e-6))
            if not (-90.0 <= plat <= 90.0 and -180.0 <= plon <= 180.0):
                continue
            out.append((d, plat, plon))
    out.sort(key=lambda t: t[0])
    return [(p[1], p[2]) for p in out[:max_points]]


def point_in_ring(lat: float, lon: float, ring: list[list[float]]) -> bool:
    """Ray-casting point-in-polygon for a single GeoJSON linear ring.

    Ring coordinates are GeoJSON order: [lon, lat].
    """
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > lat) != (yj > lat):
            denom = (yj - yi) or 1e-15
            x_cross = (xj - xi) * (lat - yi) / denom + xi
            if lon < x_cross:
                inside = not inside
        j = i
    return inside


def point_in_polygon(lat: float, lon: float, polygon: list[list[list[float]]]) -> bool:
    """GeoJSON Polygon: first ring is outer, remaining rings are holes."""
    if not polygon:
        return False
    if not point_in_ring(lat, lon, polygon[0]):
        return False
    for hole in polygon[1:]:
        if point_in_ring(lat, lon, hole):
            return False
    return True


def point_in_multipolygon(lat: float, lon: float, multipolygon: list) -> bool:
    return any(point_in_polygon(lat, lon, poly) for poly in multipolygon)


def point_in_geometry(lat: float, lon: float, geometry: dict) -> bool:
    """Dispatch point-in-polygon over a GeoJSON geometry dict."""
    gtype = geometry.get("type")
    coords = geometry.get("coordinates")
    if gtype == "Polygon":
        return point_in_polygon(lat, lon, coords)
    if gtype == "MultiPolygon":
        return point_in_multipolygon(lat, lon, coords)
    return False


def _segment_distance_km(lat: float, lon: float, a: list[float], b: list[float]) -> float:
    """Distance from a point to a segment, using a local equirectangular
    projection. Accurate enough at the few-hundred-km scales ORCA works at."""
    coslat = math.cos(math.radians(lat))
    px, py = lon * coslat, lat
    ax, ay = a[0] * coslat, a[1]
    bx, by = b[0] * coslat, b[1]
    dx, dy = bx - ax, by - ay
    seg2 = dx * dx + dy * dy
    if seg2 <= 0:
        t = 0.0
    else:
        t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg2))
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(px - cx, py - cy) * 111.32


def distance_to_geometry_km(lat: float, lon: float, geometry: dict) -> float | None:
    """Shortest distance from a point to any edge of a GeoJSON geometry.

    Returns 0.0 when the point lies inside a polygon.
    """
    gtype = geometry.get("type")
    coords = geometry.get("coordinates")
    if coords is None:
        return None

    if gtype in ("Polygon", "MultiPolygon") and point_in_geometry(lat, lon, geometry):
        return 0.0

    def rings_of(geom_type: str, c) -> list:
        if geom_type == "LineString":
            return [c]
        if geom_type == "MultiLineString":
            return list(c)
        if geom_type == "Polygon":
            return list(c)
        if geom_type == "MultiPolygon":
            return [ring for poly in c for ring in poly]
        return []

    rings = rings_of(gtype, coords)
    best: float | None = None
    for ring in rings:
        for i in range(len(ring) - 1):
            d = _segment_distance_km(lat, lon, ring[i], ring[i + 1])
            if best is None or d < best:
                best = d
    return best
