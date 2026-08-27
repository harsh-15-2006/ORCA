# ORCA-derived Potential Fishing Zone Indicator

> **This is not an INCOIS advisory.** ORCA has no verified INCOIS integration
> and never presents its own analytics as a government product. The output is
> labelled `ORCA-derived potential fishing zone indicator`, and the schema
> pins `is_official_advisory: False` as a literal type.

Implementation: [`backend/app/risk/pfz.py`](../backend/app/risk/pfz.py).

## Method

Inspired by the publicly described PFZ concept of combining sea surface
temperature, chlorophyll-a and thermal-front information. The weights and bands
are ORCA's own transparent, configurable choices. **They are not calibrated
against catch data and carry no official standing.**

```
suitability = 0.40 × chlorophyll_suitability
            + 0.25 × sst_band_suitability
            + 0.35 × sst_front_suitability

score = suitability − safety_penalty − restriction_penalty
```

Thermal fronts carry the highest weight because they are the strongest signal
in the classic method; absolute SST is the weakest predictor and is weighted
accordingly.

### Front detection

Front strength is the local SST gradient magnitude, obtained by fitting a plane
`value = a + b·x + c·y` by least squares over nearby valid cells (x eastward km,
y northward km) and taking `√(b² + c²)`. Fewer than 6 valid neighbours ⇒ no
gradient, rather than a fabricated one.

Measured near Chennai: **0.0137 °C/km**, a genuine moderate front.

### Penalties

Safety and legality dominate opportunity:

| Condition | Penalty |
|---|---|
| MODERATE risk | −10 |
| HIGH risk | −45 |
| CRITICAL risk | −100 (excluded) |
| Inside a restricted zone | −100 |
| Outside the EEZ | −100 |

## Refusal — the important part

If the measured valid-data fraction over the requested area falls below
`min_valid_data_fraction` (default 25%) or fewer than 4 cells have data, ORCA
returns:

> *"Insufficient data to calculate a reliable potential zone."*

with the measured coverage and the likely cause. **It does not interpolate
across a cloud gap to make the map look complete.**

This is not hypothetical. Measured over 12.5–13.9 °N, 80.2–81.2 °E on
2026-08-26:

| Product | Latest | Valid coverage |
|---|---|---|
| VIIRS chlorophyll **daily** NRT | 2026-07-28 | **0 of 1064 cells — 0%** |
| VIIRS chlorophyll **weekly** | 2026-07-03 | 8.8% |
| VIIRS chlorophyll **monthly** | 2026-07-01 | 48.3% |

South-west monsoon cloud blocks ocean-colour retrieval over the Bay of Bengal.
ORCA therefore uses the **monthly composite**, carries its true date, labels it
a composite rather than a current observation, and lets the staleness reduce
data confidence.

## Real output

Chennai, 30 km radius, 45 candidate cells → 24 scored (the rest correctly
excluded as land or lacking ocean data). Top cell:

```
13.2719, 80.4024   score 82.8/100   band: higher
  chlorophyll   98.5  (w 0.40)   1.204 mg m⁻³
  sst_band     100.0  (w 0.25)   29.11 °C
  sst_front     52.6  (w 0.35)   0.0132 °C/km
```

Scores ranged 49.1–82.8 — real spatial structure, not noise.

## Limitations always shown to the user

- chlorophyll composite date and measured coverage
- SST analysis date and measured coverage
- the explicit "not an official government fishing advisory" note
