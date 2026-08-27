# Agent Design

Eight agents, each with a narrow contract. Implementation lives in
[`backend/app/agents/`](../backend/app/agents/).

Every agent times itself, reports which sources it consulted and whether each
was available, and treats failure as a normal representable outcome — an
exception is converted into a `FAILED` result, never an aborted request.

Agent events streamed to the UI carry **only safe execution summaries**: no
prompts, no private reasoning, no credentials.

---

## 1. User Interaction
Detects language by exact Unicode script range, extracts intent/location/time,
maintains session context (a follow-up inherits the previous location), asks
for clarification when no place can be resolved, and produces the final answer
in the user's language.

Works fully **without** an LLM. Verified: 9/9 intents correct across English,
Tamil and Hindi using rules alone.

## 2. Planner
Builds a task graph for the specific question — it does **not** invoke every
agent every time.

| Intent | Weather | Ocean forecast | Ocean science | Geospatial | Risk |
|---|:--:|:--:|:--:|:--:|:--:|
| safe_fishing | ✅ | ✅ | — | ✅ | ✅ |
| fishing_potential | ✅ | ✅ | ✅ | ✅ | ✅ |
| avoid_areas | ✅ | ✅ | — | ✅ | ✅ |
| restricted_zones | — | — | — | ✅ | — |
| sea_conditions | ✅ | ✅ | — | — | ✅ |

Asserted by `test_orchestration.py::test_restricted_zone_query_skips_ocean_physics`.

## 3. Marine Data Discovery
Queries `data/metadata/sources.json` by category. **The LLM is never asked
which sources exist.** A credentialed source without credentials is *excluded
and declared*, never substituted.

## 4. Weather Intelligence
Real HTTP to Open-Meteo. Verifies which variables actually came back rather
than assuming, range-checks every value, and records source, retrieval time,
requested vs grid coordinate, forecast timestamp, variables and units.

## 5. Ocean Analytics
Two tiers:
- **Forecast** — Open-Meteo Marine (waves, swell, currents, SST).
- **Scientific** — NOAA CoastWatch ERDDAP SST + chlorophyll, only when the
  planner asked for it.

Handles a genuine operational detail: the marine model has **no data over
land**, so a coastal point is nudged seaward using the EEZ layer before
querying, and the adjustment is disclosed to the user.

## 6. Geospatial Reasoning
Point-in-polygon, distance-to-coast, EEZ containment and restriction checks
over versioned local layers. A layer without a `.provenance.json` sidecar is
**refused**, so nothing unattributed can reach the UI.

## 7. Risk Assessment
Deterministic engine — see [risk-engine.md](risk-engine.md). Also computes the
PFZ indicator for fishing-potential queries.

## 8. Visualization / Reporting
Converts results into strictly-typed objects (`MapLayer`, `ChartSeries`,
`EvidenceCard`). **Never emits HTML and never accepts LLM-authored markup.**
Every layer carries source, evidence kind and timestamp.

---

## Evidence taxonomy

Kinds are never blurred:

`official_advisory` · `direct_observation` · `forecast` ·
`satellite_composite` · `model_derived_observation` ·
`model_derived_indicator` · `orca_derived` · `static_reference_dataset` ·
`user_provided` · `demo_data`

A forecast can never be displayed as an official advisory; an ORCA analytic can
never be displayed as a government product.
