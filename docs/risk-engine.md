# ORCA Risk Engine

Deterministic, explainable, and entirely free of LLM influence.
Configuration: [`data/metadata/thresholds.toml`](../data/metadata/thresholds.toml).
Implementation: [`backend/app/risk/engine.py`](../backend/app/risk/engine.py).

## Where the numbers come from

ORCA never invents a scientific threshold. Every band is either:

**(a) a published international standard, cited inline**

- **Beaufort wind force scale (WMO)** — force bands in km/h:
  F0 <1, F1 1–5, F2 6–11, F3 12–19, F4 20–28, F5 29–38, F6 39–49,
  F7 50–61, F8 62–74, F9 75–88, F10 89–102, F11 103–117, F12 ≥118.
- **WMO Douglas sea state** — significant wave height in metres:
  0 calm-glassy 0; 1 calm-rippled 0–0.1; 2 smooth 0.1–0.5; 3 slight 0.5–1.25;
  4 moderate 1.25–2.5; 5 rough 2.5–4; 6 very rough 4–6; 7 high 6–9;
  8 very high 9–14; 9 phenomenal >14.

**(b) an ORCA *operational policy* choice, explicitly labelled as such**

Category (b) values are **not** official advisories and are **not** attributed
to IMD, INCOIS or the Indian Coast Guard. They are ORCA's own configurable
decision policy, anchored to the standards in (a), and operators are expected
to tune them to local craft and practice.

## Formula

```
score = Σ (factor_score × normalised_weight)      # 0–100
```

Default weights: wave 0.30, wind 0.25, gust 0.15, weather 0.15,
current 0.05, restricted-zone 0.10. They sum to exactly 1.0, and startup
validation fails loudly if they do not.

Each factor score comes from **piecewise-linear interpolation** between
documented anchor points, so every score is traceable to a specific band. Each
`RiskFactor` records the `basis` string that produced it — e.g.
*"Significant wave height 0.82 m → WMO Douglas sea state 3 (Slight)"*.

### Bands

| Score | Level |
|---|---|
| < 25 | LOW |
| 25–50 | MODERATE |
| 50–75 | HIGH |
| ≥ 75 | CRITICAL |

Deliberately conservative: the LOW band is narrow because safety dominates
convenience.

## Two properties that matter most

### 1. Missing data is never "safe"

A factor with no data is **excluded** and the remaining weights are
**renormalised** — it is never scored 0, which would make a data gap look
calm. If *nothing* is available, ORCA returns **CRITICAL** with an explicit
warning, not LOW.

```python
# test_risk_engine.py
def test_no_data_is_critical_not_low():
    r = risk()                      # no inputs at all
    assert r.risk_level is RiskLevel.CRITICAL
```

### 2. Hard overrides can only raise risk

Overrides fire regardless of the weighted score and may only move the level
**up**:

| Trigger (small traditional craft) | Effect |
|---|---|
| Wave ≥ 2.0 m | at least HIGH |
| Wave ≥ 2.5 m | CRITICAL |
| Wind ≥ 38 km/h (Beaufort 5–6) | at least HIGH |
| Wind ≥ 50 km/h (Beaufort 7) | CRITICAL |
| Thunderstorm (WMO 95/96/99) | at least HIGH |
| Inside a mapped restricted area | at least HIGH |

Mechanized vessels use a separate, higher profile — the same 2.2 m sea is HIGH
for a small craft and LOW for a mechanized vessel.

## Window handling

For a time window ORCA takes the **worst** value in it, never the mean.
Averaging would hide a dangerous hour inside an otherwise calm morning.

## Data confidence (not model confidence)

Computed in [`confidence.py`](../backend/app/risk/confidence.py) from measurable
properties only:

| Component | Weight | Measured from |
|---|---|---|
| availability | 0.30 | planned sources that actually returned |
| completeness | 0.20 | required variables present and non-null |
| freshness | 0.20 | age vs each product's **own** cadence |
| temporal relevance | 0.10 | gap to the nearest data time |
| spatial relevance | 0.10 | distance to the grid cell (**worst**, not average) |
| agreement | 0.10 | cross-source SST spread |

Freshness is scored per evidence kind, so a monthly composite three weeks old
is still "fresh for what it is" while an hourly forecast three weeks old scores
zero. With only one source, agreement returns a neutral 0.5 rather than a
flattering 1.0, and a hard cap limits overall confidence to 55%.

An LLM cannot influence any of these numbers.
