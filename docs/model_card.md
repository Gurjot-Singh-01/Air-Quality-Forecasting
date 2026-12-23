# Model card — hourly PM2.5 at Shadipur, Delhi (`site_113`)

## Intended use

A research demonstration of a 24-hour PM2.5 forecasting pipeline for one Indian monitoring
station. It answers a modelling question: how much of tomorrow's PM2.5 can be forecast from
pollution history alone, and what do weather forecasts add?

**Explicit non-use.** It is **not** a public-health warning system, a regulatory tool or an
advisory service. It must not be used to decide whether to go outside, close a school,
whether an air-quality limit has been met, or whether to issue an advisory.

**No warranty (verbatim, XKDR Forum).** "No warranty. The data is provided as is, without
warranty of any kind. It is published as received from the monitoring networks, which
themselves label readings preliminary and not fully validated, and it has not been validated
by XKDR for regulatory, legal or health decisions."

## Data and licences

- **Target:** hourly PM2.5 at CPCB Shadipur, Delhi (`site_113`), from the India Air Quality
  Database, XKDR Forum (CC BY 4.0), built from CPCB's CAAQMS network and the US Department
  of State via AirNow.
- **Weather:** Open-Meteo ERA5 reanalysis and archived forecasts (CC BY 4.0).
- **Licences:** the code is MIT; committed derived data under `data/app/` is CC BY 4.0 and
  carries the attribution in `docs/data_sources.md`. Nothing from the ODbL Vonter archive is
  committed.

## The model and the two periods

The served model is a ridge regression per horizon (strategy A, tier W1, α = 10.0, long
lags kept), fitted on every origin from 2015-01-01 whose target lands strictly before the
frozen test window (the 192 h purge rule, per horizon; 1,225,866 training rows over the 24
fits). It is stored as JSON in `data/app/final_model.json` with its feature order,
standardiser, coefficients, intercept and checksums.

- **Frozen evaluation window:** 2023-09-01 → 2024-08-31 local (2023-08-31T18:30Z →
  2024-08-31T18:30Z), read once. The model is fitted on data before 2023-09 and has not been
  refitted. 8,480 of 8,784 hours were observed (96.539 %); 350 days have at least 18 hours.
- **App demonstration period:** origin 2026-11-08 13:30 UTC, the archive's newest hour whose
  previous 168 hours are complete. This is a different, later period. A forecast shown in
  the app is **not** a test-set forecast and has **no measured error**.

All numbers below are from `reports/final/final_evaluation.json` and
`docs/evaluation_report.md`.

## Headline metrics (frozen window, 24 of 24 horizons beat persistence on MAE)

| horizon | rows | model MAE | persistence MAE | seasonal persistence MAE | R² | bias (obs − pred) |
|---|---|---|---|---|---|---|
| 1 | 6,846 | 20.58 | 21.93 | 62.90 | 0.847 | +1.06 |
| 3 | 6,714 | 34.47 | 41.55 | 62.57 | 0.624 | +2.59 |
| 6 | 6,677 | 39.66 | 55.50 | 61.92 | 0.545 | +2.79 |
| 12 | 6,617 | 41.27 | 57.13 | 62.50 | 0.543 | +5.14 |
| 23 | 6,590 | 42.21 | 49.64 | 62.26 | 0.552 | +6.39 |
| 24 | 6,586 | 42.71 | 47.97 | 62.65 | 0.545 | +6.49 |

- At **h = 1** the gain over persistence is small: 20.58 vs 21.93 µg/m³, about **6 % better**.
- At **h = 12** it is 41.27 vs 57.13 µg/m³; at **h = 24** it is 42.71 vs 47.97 µg/m³, about
  **11 % better**. The thinnest margin is h = 23 (skill 0.225).
- Seasonal persistence (the same hour yesterday, 168 h back) is published per horizon in the
  same JSON: it scores 62.90 / 62.50 / 62.65 µg/m³ at h = 1 / 12 / 24, and the ridge model is
  lower at every one of the 24 horizons.
- **R²** is about **0.54** at the headline horizons (0.543 at h = 12, 0.545 at h = 24).
- **90 % block-conformal interval:** half-width about **±48 µg/m³** (±48.07 for h = 1–12,
  ±47.63 for h = 13–24); empirical coverage is 0.929 at h = 1–12 and 0.907 at h = 13–24
  against nominal 0.900. Winter coverage is 0.885 at 90 % (−1.5 points).
- Rows are those every arm could score (159,299 origin–horizon pairs over 24 horizons).
  The reported `skill_vs_persistence` is against persistence built from `lag_1`; the table's
  persistence MAE is the stronger baseline from the origin hour's own value, so the MAE
  comparison is the conservative one.

## What weather adds

On the frozen window the W0-vs-W1 MAE difference (`MAE(W0) − MAE(W1)`, positive means weather
helps) is not separable from noise — every 24-hour block-bootstrap interval contains zero:

| cut | rows | MAE gap (µg/m³) | 95 % interval |
|---|---|---|---|
| h = 12 | 6,840 | +0.233 | [−0.113, +0.590] |
| h = 24 | 6,821 | +0.172 | [−0.334, +0.745] |
| 1–24 h pooled | 164,290 | +0.239 | [−0.017, +0.489] |
| winter, 1–24 h pooled | 44,491 | +0.403 | [−0.003, +0.821] |
| W2 diagnostic inside its 11 h lead | 75,562 | +0.200 | [−0.081, +0.476] |

This **contradicts the validation folds**, where the observed-weather block added 0.66 µg/m³
[0.27, 1.07] at h = 12 (interval excluding zero) and 0.47 [−0.07, +1.02] at h = 24. The
frozen window was never used for a decision, so its null is the answer to quote: pollution
history does essentially all the work at day-ahead.

**Sensitivity arm.** `hist_gradient_boosting` was checked and is never a candidate. Candidate
minus sensitivity MAE is −1.86, −0.52, +0.80, +0.74 and +0.14 µg/m³ at h = 1, 3, 6, 12 and
24; the two arms sit inside the project's 1.0 µg/m³ tie band everywhere and swap places
between h = 3 and h = 6.

## The decline rule

The model uses listwise deletion: if any feature is missing there is no prediction. In
practice the previous 168 hours must be observed; nothing is imputed. At h = 24 on the frozen
window, 8,167 rows had an observed target, 6,821 were scored and **1,346 (16.48 %) were
declined**; among scored rows `hours_since_observation` is zero for 100.00 %. The app
declines the same way: at the demo origin, 88 of the 169 selectable origins over the last
seven days are served and 81 are declined.

## Known limitations

- **One station, one 12-month window, one seed.** Nothing here generalises to another city,
  year or station without re-checking.
- **The model has no non-negativity constraint.** A linear model can produce a negative
  concentration; at the current demo origin none is negative (range 95.79–164.95 µg/m³).
- **Peak episodes are badly under-forecast.** In the 2026-11-08 episode (outside the
  evaluation window, so this is not a test-set metric) the archive records 756.75 µg/m³ at
  `site_113` at 16:30 UTC. The forecast issued from 13:30 UTC predicted 164.95 µg/m³ for that
  h = 3 hour — an under-forecast of about 592 µg/m³; carrying the 12:30 reading (175.58) forward
  was off by about 581.
- **The exceedance event is easy and is not strong evidence of skill.** At h = 24 the
  24-hour-mean exceedance (> 60 µg/m³) reaches F1 0.954 on 3,949 rows, but the actual
  exceedance rate is **0.769** (about 77 % of days exceed), and **climatology scores F1 0.935
  on the same rows** (persistence 0.929, seasonal persistence 0.925). The threshold and
  event metric were not changed.
- **Missing history is declined, not imputed.** Stale rows are refused; a production system
  must make the same choice explicit.
- **The app is an offline replay on archived data.** It is not live, makes no network
  request, and the 2026-11 period has no measured error.

*Sources: `reports/final/final_evaluation.json`, `reports/final/final_evaluation.md`,
`docs/evaluation_report.md`, `data/app/provenance.json`.*
