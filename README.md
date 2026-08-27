# ORCA — Agentic Marine Intelligence Platform for India

Evidence-backed marine decision support for Indian coastal users: fishermen,
boat owners, Coast Guard and fisheries staff, disaster-management authorities,
and marine researchers.

Ask a question in **English, Tamil or Hindi** and ORCA runs a real multi-agent
pipeline: understand → plan → retrieve live data → geospatial reasoning →
deterministic risk scoring → evidence-backed answer on a map.

> **ORCA does not issue official advisories.** It is a decision-support
> prototype. Always follow the Indian Coast Guard, IMD and your State Fisheries
> Department.

---

## What makes this different

Most of the value is in what ORCA **refuses** to do.

| Principle | How it is enforced in code |
|---|---|
| Never fabricate data | A land point returns `SourceUnavailable`, not invented waves. Verified: `test_api.py::test_upstream_failure_returns_503_not_500` |
| Missing data is never "safe" | No usable data ⇒ **CRITICAL**, never LOW. `test_risk_engine.py::test_no_data_is_critical_not_low` |
| Risk is deterministic | Rule engine only; the LLM has no path to a risk number. `computed_by="deterministic_rule_engine"` |
| Confidence is measured | Derived from availability, freshness, completeness, spatial/temporal relevance and cross-source agreement — never model-generated |
| No absolute safety claims | Banned-phrase guard runs on every narrative, including LLM output |
| No fake government advisories | ORCA has **no** INCOIS integration and declares that on the Sources page |
| PFZ refuses rather than invents | Below the configured data-coverage floor it returns "Insufficient data", not a zone |
| Every number has provenance | Source, evidence kind, valid time, coordinate, licence and attribution attached |

---

## Verified data sources

Every source was tested with a **real request** before integration. Figures
below are what the live endpoints actually returned during verification
(2026-08-26), recorded in [`data/metadata/sources.json`](data/metadata/sources.json).

| Source | Auth | Status | Notes |
|---|---|---|---|
| Open-Meteo Weather | none | ✅ working | wind, gusts, precipitation, WMO code, temp, pressure |
| Open-Meteo Marine | none | ✅ working | wave height/dir/period, swell, currents, SST |
| Open-Meteo Geocoding | none | ✅ working | fallback behind ORCA's own gazetteer |
| NOAA CoastWatch ERDDAP — Blended SST | none | ✅ working | 90.5% coverage, 2 days old |
| NOAA CoastWatch ERDDAP — VIIRS chlorophyll-a | none | ⚠️ limitations | monthly composite only; **daily product measured 0% valid coverage** under monsoon cloud |
| Natural Earth coastline | none | ✅ working | public domain, SHA-256 recorded |
| Marine Regions EEZ (India, MRGID 8480) | none | ✅ working | CC-BY, indicative boundary only |
| Copernicus Marine | **required** | ⛔ not verified here | no credentials at build time; health check + graceful degradation shipped |
| INCOIS PFZ | — | ❌ not integrated | no verified public API; ORCA never claims otherwise |
| WDPA marine protected areas | — | ❌ loader ready, data absent | terms-gated download; layer reported unavailable, never faked |

**A real finding worth knowing:** independent SST sources agree closely —
NOAA Blended SST measured 29.41 °C mean against Open-Meteo Marine's 29.4–29.5 °C
near Chennai. ORCA uses that agreement as a *measured* confidence input.

---

## Architecture

```
Browser (Next.js)
   │  REST + SSE            ← no upstream API key ever reaches the browser
   ▼
FastAPI backend
   │
   ├── Agent 1  User Interaction ....... language, intent, session, final answer
   ├── Agent 2  Planner ................ builds a task graph per question
   ├── Agent 3  Marine Data Discovery .. queries the source registry
   ├── Agent 4  Weather Intelligence ... Open-Meteo Weather
   ├── Agent 5  Ocean Analytics ........ Open-Meteo Marine + NOAA ERDDAP
   ├── Agent 6  Geospatial Reasoning ... EEZ / coastline / restriction layers
   ├── Agent 7  Risk Assessment ........ deterministic engine + confidence
   └── Agent 8  Visualization .......... typed map layers, charts, evidence
```

The Planner does **not** run every agent every time. A boundary question skips
the ocean pipeline entirely; a fishing-potential question adds chlorophyll and
thermal-front analysis. Independent agents execute concurrently.

**Division of labour** — the core design rule:

```
LLM (optional)        Deterministic code (always)
  intent hints          API retrieval + validation
  explanation           GIS + point-in-polygon
  translation           risk scoring, thresholds, units
                        confidence, provenance
```

---

## Quick start

### Option A — local (fastest)

```bash
# 1. Backend
cd backend
pip install -r requirements.txt
cd ..
python scripts/prepare_gis.py          # downloads real GIS layers, ~5 MB
uvicorn app.main:app --app-dir backend --port 8000

# 2. Frontend (new terminal)
cd frontend
npm install
npm run dev
```

Open <http://localhost:3000>. No API keys are required for any of this.

### Option B — Docker

```bash
cp .env.example .env
docker compose up --build
docker compose run --rm gis-prep      # one-off GIS download
```

### Tests

```bash
cd backend && python -m pytest -q      # 139 tests
```

---

## Environment variables

All optional. ORCA degrades gracefully and reports what is missing.

| Variable | Purpose |
|---|---|
| `DATA_MODE` | `live` (default) or `demo`. Never mixed; demo shows a visible badge |
| `OPENROUTER_API_KEY` | Enables LLM phrasing. Without it, deterministic templates are used — **all three languages still work** |
| `OPENROUTER_MODEL` | Leave blank to let ORCA discover a free model at runtime |
| `COPERNICUSMARINE_SERVICE_USERNAME` / `_PASSWORD` | Enables Copernicus. Without them ORCA uses NOAA CoastWatch |
| `DATABASE_URL` | Enables PostGIS. Without it, identical results are computed in-process |
| `CORS_ORIGINS`, `RATE_LIMIT_*` | Security controls |

See [`.env.example`](.env.example). Never commit a filled `.env`.

---

## External accounts required

**None** for the core demo. Optional: an
[OpenRouter](https://openrouter.ai) key for LLM phrasing, and a free
[Copernicus Marine](https://data.marine.copernicus.eu/register) account.

---

## Demo

Three queries, all through the same real pipeline — see [docs/demo.md](docs/demo.md).

1. *"Is it safe to fish near Chennai tomorrow morning?"* → LOW risk, 85% confidence, ~2 s
2. *"Find potential fishing areas within 30 km of Chennai"* → 24 of 45 cells scored, top 84/100
3. *"Show me areas near Rameswaram that should be avoided"* → MODERATE risk

Switch the language selector to **தமிழ்** or **हिन्दी**: the wording changes,
the numbers do not (asserted in `test_orchestration.py::test_numbers_identical_across_languages`).

---

## Known limitations

Stated plainly, because transparency is the product:

1. **Chlorophyll-a is weeks old.** The monthly composite is the only product
   with usable coverage in monsoon cloud. ORCA labels its true date and lets
   staleness reduce confidence.
2. **Copernicus Marine is unverified here.** No credentials at build time. The
   code path, health check and dataset *discovery* exist but were not executed
   end-to-end.
3. **No MPA layer bundled.** WDPA is terms-gated. ORCA reports the layer as
   unavailable — it never substitutes invented polygons.
4. **No INCOIS integration.** No verified public API was found.
5. **Maritime-boundary proximity under-warns.** Only the *nearest* EEZ edge is
   classified, so a boundary farther away than the shore is not flagged. It
   under-warns rather than raising an alarm it cannot substantiate.
6. **Sessions are in-memory.** SQLAlchemy/PostGIS models are wired but the
   prototype keeps conversation state in process.
7. **Free-tier licensing.** Open-Meteo's free tier is non-commercial.
8. **The coastline is cartographic**, not a survey shoreline. Not for navigation.

---

## Documentation

- [docs/architecture.md](docs/architecture.md)
- [docs/data-sources.md](docs/data-sources.md)
- [docs/agent-design.md](docs/agent-design.md)
- [docs/risk-engine.md](docs/risk-engine.md)
- [docs/pfz-indicator.md](docs/pfz-indicator.md)
- [docs/demo.md](docs/demo.md)

---

## Attribution

- Weather and marine data by **Open-Meteo.com** (CC-BY 4.0, non-commercial free tier)
- **NOAA NESDIS / CoastWatch** — Geo-polar Blended SST, S-NPP VIIRS chlorophyll-a
- Made with **Natural Earth** — free vector map data @ naturalearthdata.com
- **Flanders Marine Institute (VLIZ)**, Maritime Boundaries Geodatabase: EEZ — marineregions.org (CC-BY 4.0)
- Basemap © OpenStreetMap contributors © CARTO

Maritime boundaries shown are indicative, carry no legal status, and are not
for navigation.
