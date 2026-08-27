# Data Sources

Machine-readable registry: [`data/metadata/sources.json`](../data/metadata/sources.json).
Live view in the app: **Data Sources** page.

## Verification rule

No source is integrated until a **real request** has been executed against it.
The registry records `verified_status`, and where relevant the measured
`observed_coverage_pct` and `observed_latest` — what the endpoint actually
returned, not what its documentation promises.

Re-verify at any time:

```bash
curl http://127.0.0.1:8000/api/sources
```

---

## Integrated and verified (2026-08-26)

### Open-Meteo Weather — `https://api.open-meteo.com/v1/forecast`
No key. `wind_speed_10m`, `wind_direction_10m`, `wind_gusts_10m`,
`precipitation`, `weather_code`, `temperature_2m`, `surface_pressure`.
All 7 returned with units. CC-BY 4.0; **free tier is non-commercial**.
*Attribution: "Weather data by Open-Meteo.com".*

### Open-Meteo Marine — `https://marine-api.open-meteo.com/v1/marine`
No key. `wave_height`, `wave_direction`, `wave_period`, `swell_wave_height`,
`swell_wave_period`, `ocean_current_velocity`, `ocean_current_direction`,
`sea_surface_temperature`. All 8 returned non-null at 13.2 °N/80.5 °E
(wave 1.46 m, SST 29.4 °C).

**Operational note:** returns nothing for land cells. ORCA nudges coastal points
seaward using the EEZ layer first, and discloses the adjustment.

### NOAA CoastWatch ERDDAP — Blended SST — `nesdisBLENDEDsstDNDaily`
No key. `analysed_sst` in °C. Measured over 12.5–13.9 °N / 80.2–81.2 °E:
**532/588 cells valid (90.5%)**, latest granule 2026-08-24 — 2 days old.
Range 28.90–29.64 °C.

**Hard-won detail:** ERDDAP requires dimension ranges in the dimension's own
storage order. Latitude here is **ascending**, so a range must be written
`(12.5):(13.9)`. A descending range returns a redirect, not data. This cost a
debugging cycle and is encoded in `erddap.py`.

### NOAA CoastWatch ERDDAP — VIIRS chlorophyll-a — `nesdisVHNSQchlaMonthly`
No key. `chlor_a` in mg m⁻³. **Verified with limitations** — measured coverage
over the same box:

| Product | Latest | Valid cells | Coverage |
|---|---|---|---|
| daily NRT | 2026-07-28 | 0 / 1064 | **0%** |
| weekly | 2026-07-03 | 94 / 1064 | 8.8% |
| **monthly (used)** | 2026-07-01 | 514 / 1064 | **48.3%** |

Monsoon cloud blocks ocean-colour retrieval. ORCA uses the monthly composite,
carries its true date, labels it a composite — never "current" — and lets the
staleness reduce confidence.

### Natural Earth 10m coastline
Public domain. 3,069,451 bytes, valid shapefile with `.prj` and `VERSION.txt`;
SHA-256 recorded. Clipped to the Indian region → 154 features.
Cartographic reference only — **not** a survey shoreline, **not** for navigation.

### Marine Regions EEZ (India) — WFS `MarineRegions:eez`
CC-BY 4.0, attribution required. `CQL_FILTER=territory1='India'` →
1,851,734 bytes, one feature: *Indian Exclusive Economic Zone*, MRGID 8480,
`pol_type` 200NM, MultiPolygon.

**Empirically verified property** ORCA depends on: the polygon **excludes land**
(Chennai city, Bengaluru and Rameswaram town test outside; 10 km offshore and
mid-Bay test inside). That gives a principled sea/land test instead of a guess.

Boundaries are **indicative**, carry no legal status, and are not for navigation.

---

## Cross-source agreement

Where two independent sources overlap, ORCA measures the agreement instead of
assuming it. Near Chennai on 2026-08-26:

| Source | SST |
|---|---|
| NOAA Geo-polar Blended (mean) | 29.41 °C |
| Open-Meteo Marine (forecast) | 29.4–29.5 °C |

~0.1 °C apart. This feeds the confidence engine's `agreement` component.

---

## Configured but NOT verified here

### Copernicus Marine Service
Requires a free account. **No credentials were available at build time, so no
authenticated catalogue or subset request was executed.** ORCA ships:

1. a startup health check (credentials → catalogue → describe),
2. **runtime dataset discovery** — no dataset id or variable name is hard-coded,
3. full graceful degradation to NOAA CoastWatch.

Do not treat this integration as proven until it runs with real credentials.

---

## Explicitly NOT integrated

### INCOIS PFZ advisories
No public, documented, machine-readable endpoint was verified. ORCA therefore
claims **no** INCOIS integration and never labels its own analytics as an INCOIS
advisory. Its output is branded *ORCA-derived potential fishing zone indicator*.

### WDPA / Protected Planet marine protected areas
Bulk download is terms-gated and could not be completed programmatically. A
loader is ready: drop an extract at `data/gis/marine_protected_areas.geojson`
with a matching `.provenance.json`. Until then the layer is reported
**unavailable** — ORCA never substitutes invented polygons, and the UI states
that restricted areas were *not verified* rather than *clear*.

---

## Caching

| Data | TTL | Rationale |
|---|---|---|
| Weather / marine forecast | 30 min | sub-hourly publication |
| ERDDAP SST | 6 h | daily product |
| ERDDAP chlorophyll | 24 h | monthly product |
| Geocoding | 7 d | static gazetteer |

A cached value always carries the timestamp it was retrieved at, so stale data
can never be presented as current. When an upstream source fails, ORCA may
serve a **stale** cache entry — but it is labelled with its real age.
