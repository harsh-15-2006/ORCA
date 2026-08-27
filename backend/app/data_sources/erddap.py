"""NOAA CoastWatch ERDDAP client - SST and chlorophyll-a.

Public, no credentials. Verified live on 2026-08-26; see
data/metadata/sources.json for the exact measured coverage figures.

Hard-won details encoded here:
  * ERDDAP griddap requires dimension ranges in the dimension's OWN storage
    order. Latitude on these datasets is ASCENDING, so a range must be written
    (12.5):(13.9). A descending range returns a redirect/error, not data.
  * Ocean-colour chlorophyll over the Bay of Bengal is heavily cloud-gapped in
    the monsoon. Measured: the daily NRT product returned 0% valid cells near
    Chennai. This client therefore reports true coverage and lets callers
    refuse to produce an indicator rather than interpolate over nothing.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timezone
from typing import Any

from app.core.config import get_thresholds
from app.schemas.core import Coordinate, EvidenceKind, Provenance
from app.services.cache import TTLCache, response_cache
from app.services.http_client import SourceUnavailable, fetch_json
from app.utils.geo import haversine_km
from app.utils.units import is_plausible

logger = logging.getLogger("orca.erddap")

ERDDAP_BASE = "https://coastwatch.pfeg.noaa.gov/erddap/griddap"

SST_SOURCE_ID = "noaa_erddap_sst"
SST_DATASET = "nesdisBLENDEDsstDNDaily"
SST_VARIABLE = "analysed_sst"
SST_ATTRIBUTION = (
    "NOAA NESDIS Geo-polar Blended SST Analysis, obtained via NOAA CoastWatch ERDDAP"
)

CHL_SOURCE_ID = "noaa_erddap_chlorophyll"
CHL_DATASET = "nesdisVHNSQchlaMonthly"
CHL_VARIABLE = "chlor_a"
CHL_ATTRIBUTION = (
    "NOAA S-NPP VIIRS Chlorophyll-a Science Quality, obtained via NOAA CoastWatch ERDDAP"
)

LICENCE = "US Government work / NOAA open data"


class GridField:
    """A 2-D scalar field sampled on a lat/lon grid, with honest coverage stats."""

    def __init__(
        self,
        variable: str,
        unit: str,
        cells: list[tuple[float, float, float | None]],
        valid_time: datetime | None,
        provenance: Provenance,
    ) -> None:
        self.variable = variable
        self.unit = unit
        self.cells = cells  # (lat, lon, value|None)
        self.valid_time = valid_time
        self.provenance = provenance

    @property
    def total_cells(self) -> int:
        return len(self.cells)

    @property
    def valid_cells(self) -> list[tuple[float, float, float]]:
        return [(a, b, c) for a, b, c in self.cells if c is not None]

    @property
    def coverage_fraction(self) -> float:
        if not self.cells:
            return 0.0
        return len(self.valid_cells) / len(self.cells)

    def nearest(self, lat: float, lon: float, max_km: float = 60.0) -> tuple[float, float] | None:
        """Nearest valid value to a point. Returns (value, distance_km) or None."""
        best: tuple[float, float] | None = None
        for clat, clon, val in self.valid_cells:
            d = haversine_km(lat, lon, clat, clon)
            if d <= max_km and (best is None or d < best[1]):
                best = (val, d)
        return best

    def gradient_magnitude_per_km(self, lat: float, lon: float, radius_km: float = 25.0) -> float | None:
        """Local gradient magnitude, used as thermal-front strength.

        Fits a plane value = a + b*x + c*y by least squares over nearby valid
        cells (x = eastward km, y = northward km) and returns sqrt(b^2 + c^2).
        Returns None when there are too few points to fit a plane.
        """
        pts: list[tuple[float, float, float]] = []
        coslat = math.cos(math.radians(lat))
        for clat, clon, val in self.valid_cells:
            d = haversine_km(lat, lon, clat, clon)
            if d <= radius_km:
                x = (clon - lon) * 111.32 * coslat
                y = (clat - lat) * 111.32
                pts.append((x, y, val))
        if len(pts) < 6:
            return None

        n = float(len(pts))
        sx = sum(p[0] for p in pts)
        sy = sum(p[1] for p in pts)
        sv = sum(p[2] for p in pts)
        sxx = sum(p[0] * p[0] for p in pts)
        syy = sum(p[1] * p[1] for p in pts)
        sxy = sum(p[0] * p[1] for p in pts)
        sxv = sum(p[0] * p[2] for p in pts)
        syv = sum(p[1] * p[2] for p in pts)

        # Solve the 3x3 normal equations via Cramer's rule.
        m = [[n, sx, sy], [sx, sxx, sxy], [sy, sxy, syy]]
        rhs = [sv, sxv, syv]

        def det3(mat: list[list[float]]) -> float:
            return (
                mat[0][0] * (mat[1][1] * mat[2][2] - mat[1][2] * mat[2][1])
                - mat[0][1] * (mat[1][0] * mat[2][2] - mat[1][2] * mat[2][0])
                + mat[0][2] * (mat[1][0] * mat[2][1] - mat[1][1] * mat[2][0])
            )

        base = det3(m)
        if abs(base) < 1e-9:
            return None

        def replace_col(mat: list[list[float]], col: int, vec: list[float]) -> list[list[float]]:
            return [[vec[r] if c == col else mat[r][c] for c in range(3)] for r in range(3)]

        b = det3(replace_col(m, 1, rhs)) / base
        c = det3(replace_col(m, 2, rhs)) / base
        return math.hypot(b, c)


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


async def _fetch_grid(
    source_id: str,
    dataset_id: str,
    variable: str,
    canonical: str,
    lat_min: float,
    lat_max: float,
    lon_min: float,
    lon_max: float,
    has_altitude: bool,
    ttl_seconds: float,
    attribution: str,
    evidence_kind: EvidenceKind,
    source_name: str,
    requested: Coordinate | None,
) -> GridField:
    """Fetch a small spatial subset of the latest granule.

    Latitude MUST be ascending - this is the documented ERDDAP requirement that
    silently breaks the request otherwise.
    """
    lat_lo, lat_hi = sorted((lat_min, lat_max))
    lon_lo, lon_hi = sorted((lon_min, lon_max))

    alt = "[(0.0)]" if has_altitude else ""
    query = f"{variable}[(last)]{alt}[({lat_lo}):({lat_hi})][({lon_lo}):({lon_hi})]"
    url = f"{ERDDAP_BASE}/{dataset_id}.json?{query}"

    key = TTLCache.make_key("erddap", url=url)
    cached = response_cache.get(key)
    if cached is not None:
        payload = cached[0]
    else:
        try:
            result = await fetch_json(source_id, url)
            payload = result.data
            response_cache.set(key, payload, ttl_seconds)
        except SourceUnavailable:
            stale = response_cache.get(key, allow_stale=True)
            if stale is None:
                raise
            logger.warning("erddap %s using stale cache", dataset_id)
            payload = stale[0]

    table = payload.get("table") or {}
    cols = table.get("columnNames") or []
    units = table.get("columnUnits") or []
    rows = table.get("rows") or []
    if variable not in cols:
        raise SourceUnavailable(source_id, f"variable {variable!r} absent from ERDDAP response")

    vi = cols.index(variable)
    lat_i = cols.index("latitude")
    lon_i = cols.index("longitude")
    time_i = cols.index("time") if "time" in cols else None
    unit = units[vi] if vi < len(units) else ""

    valid_time = _parse_time(rows[0][time_i]) if (rows and time_i is not None) else None

    cells: list[tuple[float, float, float | None]] = []
    for r in rows:
        try:
            clat = float(r[lat_i])
            clon = float(r[lon_i])
        except (TypeError, ValueError):
            continue
        raw = r[vi]
        val: float | None
        if raw is None:
            val = None
        else:
            try:
                fv = float(raw)
            except (TypeError, ValueError):
                val = None
            else:
                val = fv if is_plausible(canonical, fv) else None
        cells.append((clat, clon, val))

    prov = Provenance(
        source_id=source_id,
        source_name=source_name,
        evidence_kind=evidence_kind,
        retrieved_at=datetime.now(timezone.utc),
        valid_time=valid_time,
        requested_coordinate=requested,
        dataset_id=dataset_id,
        variable=variable,
        unit=unit,
        licence=LICENCE,
        attribution=attribution,
        notes=f"Spatial subset {lat_lo:.3f}-{lat_hi:.3f}N, {lon_lo:.3f}-{lon_hi:.3f}E; latest granule.",
    )
    field = GridField(canonical, unit, cells, valid_time, prov)
    logger.info(
        "erddap %s: %d cells, %.1f%% valid, valid_time=%s",
        dataset_id,
        field.total_cells,
        100 * field.coverage_fraction,
        valid_time,
    )
    return field


async def fetch_sst_field(
    lat_min: float, lat_max: float, lon_min: float, lon_max: float, requested: Coordinate | None = None
) -> GridField:
    """NOAA Geo-polar Blended SST. Measured 90.5% coverage near Chennai."""
    cfg = get_thresholds()
    return await _fetch_grid(
        source_id=SST_SOURCE_ID,
        dataset_id=SST_DATASET,
        variable=SST_VARIABLE,
        canonical="sst",
        lat_min=lat_min,
        lat_max=lat_max,
        lon_min=lon_min,
        lon_max=lon_max,
        has_altitude=False,
        ttl_seconds=float(cfg["cache"]["erddap_sst_ttl_seconds"]),
        attribution=SST_ATTRIBUTION,
        evidence_kind=EvidenceKind.MODEL_DERIVED_OBSERVATION,
        source_name="NOAA Geo-polar Blended SST Analysis (CoastWatch ERDDAP)",
        requested=requested,
    )


async def fetch_chlorophyll_field(
    lat_min: float, lat_max: float, lon_min: float, lon_max: float, requested: Coordinate | None = None
) -> GridField:
    """VIIRS chlorophyll-a monthly composite.

    Monthly, not daily, because the daily product measured 0% valid coverage in
    monsoon cloud. Callers MUST surface `valid_time` - this is a composite, not
    a current observation.
    """
    cfg = get_thresholds()
    return await _fetch_grid(
        source_id=CHL_SOURCE_ID,
        dataset_id=CHL_DATASET,
        variable=CHL_VARIABLE,
        canonical="chlorophyll_a",
        lat_min=lat_min,
        lat_max=lat_max,
        lon_min=lon_min,
        lon_max=lon_max,
        has_altitude=True,
        ttl_seconds=float(cfg["cache"]["erddap_chl_ttl_seconds"]),
        attribution=CHL_ATTRIBUTION,
        evidence_kind=EvidenceKind.SATELLITE_COMPOSITE,
        source_name="NOAA S-NPP VIIRS Chlorophyll-a, Science Quality Monthly (CoastWatch ERDDAP)",
        requested=requested,
    )
