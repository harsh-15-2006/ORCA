#!/usr/bin/env python
"""Download and prepare ORCA's GIS layers from authoritative public sources.

Run once before first use:

    python scripts/prepare_gis.py

What this does
--------------
1. Natural Earth 10m coastline (public domain) - clipped to the Indian region.
2. Marine Regions EEZ for India (CC-BY, MRGID 8480) - the indicative 200 NM
   maritime boundary.

Each output is written as GeoJSON alongside a `.provenance.json` sidecar
recording the source URL, download timestamp, byte size, SHA-256, licence and
attribution. ORCA refuses to present a layer that has no provenance record.

This script NEVER fabricates geometry. If a download fails, the layer is simply
absent and the platform reports it as unavailable.
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
GIS_DIR = PROJECT_ROOT / "data" / "gis"
GIS_DIR.mkdir(parents=True, exist_ok=True)

# Region of interest: Indian mainland + island territories, generously bounded.
INDIA_BBOX = (65.0, 5.0, 95.0, 25.5)  # (min_lon, min_lat, max_lon, max_lat)

USER_AGENT = "ORCA-MarineIntelligence/1.0 (non-commercial prototype)"

NE_COASTLINE_URL = "https://naciscdn.org/naturalearth/10m/physical/ne_10m_coastline.zip"
EEZ_WFS_URL = (
    "https://geo.vliz.be/geoserver/MarineRegions/wfs"
    "?service=WFS&version=1.0.0&request=GetFeature"
    "&typeName=MarineRegions:eez&outputFormat=application/json"
    "&CQL_FILTER=territory1%3D%27India%27"
)


def _download(url: str, timeout: int = 300) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed, audited URLs
        return resp.read()


def _write_provenance(
    layer_path: Path,
    *,
    layer_id: str,
    name: str,
    source_url: str,
    raw_bytes: int,
    sha256: str,
    licence: str,
    attribution: str,
    geometry_type: str,
    feature_count: int,
    dataset_version: str | None,
    notes: str,
) -> None:
    record = {
        "layer_id": layer_id,
        "name": name,
        "source_url": source_url,
        "downloaded_at": datetime.now(timezone.utc).isoformat(),
        "raw_bytes": raw_bytes,
        "sha256": sha256,
        "licence": licence,
        "attribution": attribution,
        "geometry_type": geometry_type,
        "feature_count": feature_count,
        "dataset_version": dataset_version,
        "is_live": False,
        "authority": "static reference dataset - indicative only, not a legal boundary, not for navigation",
        "notes": notes,
    }
    sidecar = layer_path.with_suffix(".provenance.json")
    sidecar.write_text(json.dumps(record, indent=2), encoding="utf-8")
    print(f"    provenance -> {sidecar.name}")


def prepare_coastline() -> bool:
    print("[1/2] Natural Earth 10m coastline")
    try:
        raw = _download(NE_COASTLINE_URL)
    except Exception as exc:  # noqa: BLE001
        print(f"    FAILED to download: {exc}")
        return False

    sha = hashlib.sha256(raw).hexdigest()
    print(f"    downloaded {len(raw):,} bytes  sha256={sha[:16]}...")

    version = None
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            for member in zf.namelist():
                if member.endswith("VERSION.txt"):
                    version = zf.read(member).decode("utf-8", "replace").strip()
                    break
    except zipfile.BadZipFile as exc:
        print(f"    FAILED: not a valid zip: {exc}")
        return False

    tmp_zip = GIS_DIR / "_ne_10m_coastline.zip"
    tmp_zip.write_bytes(raw)

    try:
        import geopandas as gpd
    except ImportError:
        print("    geopandas not installed - run: pip install geopandas pyogrio")
        return False

    try:
        gdf = gpd.read_file(f"zip://{tmp_zip}")
    except Exception as exc:  # noqa: BLE001
        print(f"    FAILED to read shapefile: {exc}")
        return False
    finally:
        pass

    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    else:
        gdf = gdf.to_crs("EPSG:4326")

    clipped = gdf.cx[INDIA_BBOX[0] : INDIA_BBOX[2], INDIA_BBOX[1] : INDIA_BBOX[3]]
    if clipped.empty:
        print("    FAILED: no coastline features within the India bounding box")
        return False

    out = GIS_DIR / "india_coastline.geojson"
    clipped.to_file(out, driver="GeoJSON")
    tmp_zip.unlink(missing_ok=True)

    print(f"    wrote {out.name}: {len(clipped)} features ({out.stat().st_size:,} bytes)")
    _write_provenance(
        out,
        layer_id="india_coastline",
        name="Natural Earth 10m Physical Coastline (clipped to the Indian region)",
        source_url=NE_COASTLINE_URL,
        raw_bytes=len(raw),
        sha256=sha,
        licence="Public domain",
        attribution="Made with Natural Earth. Free vector and raster map data @ naturalearthdata.com",
        geometry_type="LineString/MultiLineString",
        feature_count=int(len(clipped)),
        dataset_version=version,
        notes=(
            "Cartographic coastline for distance-to-shore estimates. Generalised at 10m scale; "
            "NOT a survey shoreline and NOT suitable for navigation."
        ),
    )
    return True


def prepare_eez() -> bool:
    print("[2/2] Marine Regions EEZ (India)")
    try:
        raw = _download(EEZ_WFS_URL)
    except Exception as exc:  # noqa: BLE001
        print(f"    FAILED to download: {exc}")
        return False

    sha = hashlib.sha256(raw).hexdigest()
    print(f"    downloaded {len(raw):,} bytes  sha256={sha[:16]}...")

    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"    FAILED: response was not valid GeoJSON: {exc}")
        return False

    features = payload.get("features") or []
    if not features:
        print("    FAILED: WFS returned zero features for territory1='India'")
        return False

    props = features[0].get("properties", {})
    geoname = props.get("geoname")
    mrgid = props.get("mrgid")
    geom_type = features[0].get("geometry", {}).get("type", "unknown")
    print(f"    feature: {geoname!r} MRGID={mrgid} type={geom_type}")

    out = GIS_DIR / "india_eez.geojson"
    out.write_text(json.dumps(payload), encoding="utf-8")
    print(f"    wrote {out.name}: {len(features)} feature(s) ({out.stat().st_size:,} bytes)")

    _write_provenance(
        out,
        layer_id="india_eez",
        name=f"Marine Regions - {geoname or 'Indian Exclusive Economic Zone'}",
        source_url=EEZ_WFS_URL,
        raw_bytes=len(raw),
        sha256=sha,
        licence="CC-BY 4.0 - attribution required",
        attribution=(
            "Flanders Marine Institute. Maritime Boundaries Geodatabase: Exclusive Economic Zones. "
            "Available online at marineregions.org"
        ),
        geometry_type=geom_type,
        feature_count=len(features),
        dataset_version=f"MRGID {mrgid}" if mrgid else None,
        notes=(
            "Indicative 200 NM EEZ limit used for boundary-proximity warnings. Carries no legal "
            "status. ORCA never states a legal conclusion from this layer."
        ),
    )
    return True


def main() -> int:
    print(f"ORCA GIS preparation -> {GIS_DIR}\n")
    ok_coast = prepare_coastline()
    print()
    ok_eez = prepare_eez()

    print("\nSummary")
    print(f"  coastline : {'OK' if ok_coast else 'UNAVAILABLE'}")
    print(f"  india_eez : {'OK' if ok_eez else 'UNAVAILABLE'}")
    print(
        "\nMarine Protected Areas are NOT bundled: the WDPA bulk download is terms-gated and "
        "could not be fetched programmatically. Drop a WDPA extract at "
        "data/gis/marine_protected_areas.geojson with a matching .provenance.json to enable "
        "that layer. Until then ORCA reports the MPA layer as unavailable rather than "
        "substituting invented polygons."
    )
    return 0 if (ok_coast or ok_eez) else 1


if __name__ == "__main__":
    sys.exit(main())
