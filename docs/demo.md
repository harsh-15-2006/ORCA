# ORCA Demo Script

Everything below runs on one laptop with **no API keys**.

> **About the numbers in this document.** Every figure shown is a real value
> captured from an actual run on 2026-08-26/27 — none are illustrative. Because
> they come from live forecasts and satellite products, **your run will show
> different values**, and the risk level may differ too. That is the system
> working correctly, not a broken demo. What should stay constant is the
> *behaviour*: agents run concurrently, missing data lowers confidence, absent
> data is declared rather than invented, and no result claims anything is safe.

## Setup

```bash
cd backend && pip install -r requirements.txt && cd ..
python scripts/prepare_gis.py                       # real GIS, ~5 MB
uvicorn app.main:app --app-dir backend --port 8000  # terminal 1
cd frontend && npm install && npm run dev           # terminal 2
```

Open <http://localhost:3000>.

Confirm honest startup state:

```bash
curl -s http://127.0.0.1:8000/api/health
```

Expect `llm_configured: false`, `copernicus_configured: false`,
`marine_protected_areas` listed as unavailable. **ORCA states what it lacks.**

---

## Demo 1 — Safety (the acceptance query)

> **"Is it safe to fish near Chennai tomorrow morning?"**

Watch the **Agent Activity** panel: eight agents with real durations, and
Weather / Ocean / Geospatial visibly running **concurrently**.

Measured run: **~2.1 s**

```
LOW risk · score 14.7/100 · data confidence 85%
  Wave height   0.82 m   (Douglas 3, Slight)
  Wind          12 km/h  (Beaufort 3, Gentle breeze)
  Gusts         33 km/h
  Weather       Overcast
  Distance to coast 2.5 km
```

Points to make:

1. **Language, not comfort.** The headline reads *"Conditions appear favourable
   based on available data"* — never "safe". A banned-phrase guard enforces this
   on every narrative, including LLM output.
2. **"What ORCA does not know"** is displayed, not buried: MPA layers are not
   installed, so restricted areas show *"Layers not installed — not verified"*,
   never *"no restrictions"*.
3. **View evidence** — every value carries source, evidence kind, valid time,
   coordinate and attribution.

---

## Demo 2 — Fishing potential

> **"Find potential fishing areas within 30 km of Chennai"**

The Planner adds the ocean-science tier for this intent only. Measured: **~6.6 s**
(two extra satellite retrievals).

```
24 of 45 candidate cells scored — the rest correctly excluded as land
                                   or lacking ocean data
Top: 13.2719, 80.4024  →  82.8/100
     chlorophyll  98.5  (1.204 mg m⁻³)
     sst_band    100.0  (29.11 °C)
     sst_front    52.6  (0.0132 °C/km)
Range across cells: 49.1 – 82.8
```

Points to make:

1. The **front strength is computed**, not looked up — a least-squares plane fit
   over neighbouring SST cells.
2. The card says **"ORCA-derived indicator — not an official government
   advisory"**. There is no INCOIS claim anywhere.
3. Limitations state the chlorophyll composite is from **1 July** at 36–48%
   coverage. It is never shown as "current".

---

## Demo 3 — Areas to avoid

> **"Show me areas near Rameswaram that should be avoided"**

Measured: **~2.8 s** → **MODERATE** risk (30.9/100).

Note this differs from Chennai's LOW on the same day — a real difference from
real data, not a scripted contrast.

---

## Demo 4 — Multilingual (acceptance criterion)

Switch the selector to **தமிழ்**, then **हिन्दी**, and re-ask Demo 1.

```
en: risk=LOW score=14.67 wave=0.82 wind=12.1 conf=0.845
ta: risk=LOW score=14.67 wave=0.82 wind=12.1 conf=0.845
hi: risk=LOW score=14.67 wave=0.82 wind=12.1 conf=0.845
```

**The presentation changes; the data does not.** Units, coordinates, dataset
identifiers and source names are never translated. Asserted by
`test_orchestration.py::test_numbers_identical_across_languages`.

---

## Demo 5 — Failure honesty (the differentiator)

Disconnect the network, then ask any question.

- Agents report **Unavailable** with a reason instead of crashing.
- Confidence **drops** and the cap is shown.
- With no usable data, risk is **CRITICAL** — never LOW.
- No value is invented to fill the gap.

Prove the refusal path directly:

```bash
curl "http://127.0.0.1:8000/api/marine/fishing-zones?lat=20&lon=88&radius_km=20"
```

Far from valid ocean-colour coverage, ORCA returns
`sufficient_data: false` with a measured reason — **not a map of invented
fishing spots**.

---

## Demo 6 — Provenance

Open **Data Sources**. Every entry shows verification status, licence,
attribution and measured coverage — including the two ORCA deliberately does
**not** integrate (INCOIS, WDPA) and why.

---

## Tests

```bash
cd backend && python -m pytest -q
# 139 passed
```

Worth showing:

- `test_no_data_is_critical_not_low`
- `test_shore_edge_is_not_reported_as_maritime_boundary`
- `test_refuses_without_any_ocean_data`
- `test_health_never_leaks_secrets`
