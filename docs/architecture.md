# ORCA Architecture

## Shape

A **modular monolith**, deliberately. No Kubernetes, no service mesh, no event
bus — a hackathon team must be able to explain and run the whole thing.

```
┌──────────────────────────────────────────────┐
│ Next.js 14 frontend (App Router, TypeScript) │
│  Home · Ask ORCA · Fishing Zones ·           │
│  Sea Conditions · Alerts · Sources           │
└───────────────┬──────────────────────────────┘
                │ REST + Server-Sent Events
                │ (no upstream key ever crosses this line)
┌───────────────▼──────────────────────────────┐
│ FastAPI backend                              │
│  api/      typed endpoints, CORS, rate limit │
│  agents/   the 8 agents + orchestrator       │
│  services/ LLM, HTTP, cache, query parser    │
│  data_sources/ Open-Meteo, ERDDAP, Copernicus│
│  geospatial/  EEZ, coastline, restrictions   │
│  risk/     risk engine, confidence, PFZ      │
│  schemas/  Pydantic canonical models         │
└───────────────┬──────────────────────────────┘
                │
   Open-Meteo · NOAA CoastWatch ERDDAP · Copernicus (optional)
   Natural Earth · Marine Regions (versioned local GeoJSON)
   PostGIS (optional) · in-process Shapely fallback
```

## Request lifecycle

1. **Understand** — script detection (exact Unicode ranges for Tamil/Devanagari),
   intent, location from ORCA's curated gazetteer, time window in IST → UTC.
2. **Plan** — the Planner builds a task graph for *this* question.
3. **Discover** — the registry selects sources by category and verification status.
4. **Collect** — weather, ocean and geospatial agents run **concurrently**.
5. **Assess** — deterministic risk + measured confidence.
6. **Visualise** — strictly-typed map layers, charts, evidence cards.
7. **Synthesise** — answer in the user's language, safety-checked.

Agents within a stage run via `asyncio.gather`; a stage waits only for what it
genuinely depends on. One agent failing never aborts the request.

## Layer boundaries that must not blur

**The LLM may:** read intent, name a place, phrase an explanation, translate.

**The LLM may not:** produce a measurement, a coordinate, a risk score, a
threshold, or any claim about whether a government advisory exists. Those come
only from deterministic code and retrieved data.

Enforcement is structural, not advisory:

- `LLMQueryReading` exposes only `language`, `intent`, `place_name`,
  `time_expression`, `radius_km`. There is no coordinate field to fill.
- A place *name* from the LLM is re-resolved through ORCA's gazetteer; a time
  *phrase* is re-parsed by ORCA's own parser.
- Narratives pass a banned-phrase check **and** a numeric guard that rejects any
  number absent from the evidence-derived template.
- On any doubt, ORCA falls back to the deterministic template.

## Graceful degradation

| Missing | Consequence |
|---|---|
| `OPENROUTER_API_KEY` | Rule-based understanding + template narratives. All three languages still work |
| Copernicus credentials | NOAA CoastWatch used instead; Copernicus reported unavailable |
| `DATABASE_URL` | Identical spatial results computed in-process from the same GeoJSON |
| A GIS layer | Reported unavailable; never replaced with invented polygons |
| An upstream API | Stale cache (clearly aged) or an explicit unavailable status; confidence drops |

Nothing in this table results in fabricated values.

## Optional PostGIS

With `DATABASE_URL`, spatial queries run in PostGIS; without it the same
questions are answered in-process from the same versioned files. **Results do
not differ — only the execution engine does.** That keeps the laptop demo
single-command while leaving the production path open.

## Observability

Every agent execution logs request id, conversation id, agent, status,
duration, sources consulted and error. Secrets are never logged; the health
endpoint exposes capability **booleans** only, asserted by
`test_api.py::test_health_never_leaks_secrets`.
