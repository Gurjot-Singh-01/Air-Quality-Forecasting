# Weather-tier ablation plan (P5/P6 specification)

**Status:** **approved by the supervisor at Gate 1, 2026-11-23**, with the amendments recorded
at the time in the Gate 1 corrections round. This document is the specification P5 and P6 must
follow; the answers to the three questions it used to ask are recorded in §1.

**Why this document exists.** `reports/audit/weather_tiers.md` measured the effective lead of
the free archived-forecast series available for this region. The stitched `gfs_seamless`
series uses only the first 0-5 h of each 6-hourly run, so a forecast issued at origin `t`
genuinely had a W2 value for `t+h` only when `h ≤ 5`; horizons 6-24 h were produced by a run
initialised *after* `t`. This plan says how the ablation reports that honestly instead of
quietly turning an oracle into a headline.

A second series, `jma_seamless`, changes the *training-period* problem but not the honesty
rule: it reaches back to 2016, and its lead is **inferred as 0-11 h** from a measured
12-hourly cycle (see `reports/audit/weather_tiers_jma.md`).

## 1. The three questions, answered

| Question | Answer, per the supervisor |
|---|---|
| Keep the deployable/diagnostic split, or drop W2? | **Keep the split. Do not drop W2.** W2-deployable answers the central question without cheating; W2-diagnostic quantifies how much a careless pipeline would overstate; W3 is the labelled ceiling. |
| One masked model, or two horizon groups? | **Two horizon groups, and drop the `w2_available` indicator as a feature.** Pooled, that indicator is 1 exactly when `h ≤ lead` — a *horizon proxy*, not a property of the data, and the model would use it to infer the horizon. A null W2 value and a genuinely missing one are also indistinguishable to the model. A deployed system really would run two models, and the tier comparison exists to answer "what would we ship?". |
| Is the 2023-2025 sub-window the headline? | **Yes for the tier comparison, no for the headline.** The full-record W0 vs W1 comparison stays the headline for "how much does weather add to history". |

## 2. The four tiers

| Tier | Features | Available at `t`? | Horizons | Record | Purpose |
|---|---|---|---|---|---|
| **W0** | Pollution history only | yes | 1-24 h | target from 2015-03-23 | The benchmark that answers the first half of the question |
| **W1** | Observed/reanalysis weather at or before `t` | yes | 1-24 h | 2015-03-23 → | "What do we know now about the air mass" — deployable |
| **W2** | Archived forecast, explicit model (`jma_seamless`, or `gfs_seamless`) | **only inside the measured/inferred lead** | see §5 | JMA: 2016-01 → 2025-08; GFS: 2023-01 → 2025-08 | "What did the forecast say was coming" |
| **W3** | Future reanalysis at `t+h` | **no — oracle** | 1-24 h | full record | Upper bound, reported once, clearly labelled |

W1 carries most of the weather signal a deployable system would have: temperature, humidity,
wind and pressure at the origin describe the boundary layer the pollution sits in. W2 adds
"what is coming", but only for the first hours of each run.

## 3. The two series, and why both are kept

| Series | Resolution | Archive from | Effective lead | Status |
|---|---|---|---|---|
| `jma_seamless` (primary for the tier comparison) | **1.0°** (~110 km), coarse | 2016-01 | **0-11 h, PARTIALLY VERIFIED** (12-hourly cycle measured, ratio at 12 h vs 6 h in `weather_tiers_jma.md`; lead inferred from the cycle, Open-Meteo's stitching documentation and the measured GFS precedent) | Collected, 2016-01 → 2025-08 |
| `gfs_seamless` (secondary, sharper) | **0.25°**, sharp | 2023-01 | **0-5 h, VERIFIED** by matching against 25 per-run archives | Collected, 2023-01 → 2025-08 |

The two together are more informative than either alone: a coarse forecast and a sharp one
over overlapping periods.

**The resolution caveat must appear next to every JMA number.** A 1.0° grid carries less local
detail than 0.25°, so any conclusion of the form "weather adds little to pollution history"
drawn from the JMA tier is **conservative** — it may understate what a sharp forecast would
contribute. That is the safe direction to be wrong in, and the report must say so explicitly
rather than letting a reader conclude the coarse result is the ceiling.

## 4. W2: the two framings, both reported

**W2-deployable.** W2 features are used **only for horizons inside the deployable lead**; every
other horizon reuses the W1 prediction unchanged. Every prediction in this framing could have
been made by a real system at origin `t`. This is the framing that answers *"what do weather
forecasts add beyond pollution history?"* without cheating.

**W2-diagnostic.** W2 features are used for **all 24 horizons**, and the report states in the
same paragraph that horizons beyond the lead contain look-ahead. It is reported **next to** W3
and **never** presented as deployable. Its only job is to show how much of the "forecast
value" a careless pipeline would report is actually future information.

## 5. The paired comparison — exactly as P5 must run it

The tier difference must be attributable to **one** thing: the W2 features. So:

1. Train a **W0 model** and a **W1 model** per horizon over the full training period.
2. For **W2-deployable**, train an **additional model per horizon group**: one model for
   `h ∈ 1…L` (where `L` is the deployable lead: **11 h for JMA**, 5 h for GFS) using
   W0 + W1 + W2 features. For `h > L` the W2-deployable prediction **is the W1 prediction,
   reused unchanged** — not retrained, not re-tuned.
3. Because `w2_available` is a horizon proxy (§1), it is **not** a feature. The split into
   horizon groups removes the need for it: inside each group the W2 block is populated for
   every row, and its absence carries no information.
4. Identical everything else: same splits, same lags, same rolling windows, same
   hyper-parameter budget, same folds. A tier difference must never be a tuning difference.

## 6. Two tables, two training periods — never mixed

**Table A — the tier comparison (common training period).** Train **all** of W0, W1 and
W2-deployable on **2016-01-01 → 2023-08-31**, and evaluate them all on the same frozen test set
(**2023-09-01 → 2024-08-31**). A common period for every tier is what makes the comparison
honest; with `gfs_seamless` alone the W2 model would have seen eight months while W0/W1 saw 8.4
years, which confounds the tier with the training-period length.

`gfs_seamless` appears in this table as a **secondary, sharper W2 variant over 2023→ only**, in
its own clearly-labelled row with its own training period (2023-01 → 2023-08) and its training-row
count — never as if it shared the common period.

**Table B — the weather-value headline (full record).** W0 vs W1 only, trained on the complete
record (**2015-03-23 → 2023-08-31**: the configured `train_start` is 2015-01-01, but the first
PM2.5 reading is 2015-03-23, so no row exists before it) and evaluated on the same frozen test
set. This is the number that answers "what do weather forecasts add beyond pollution history",
and it has a full winter.

**Never put a number from Table A next to a number from Table B.**

## 7. What every tier table must report

1. **The number of training rows for every model.** A tier trained on fewer rows is not
   comparable at face value, and a reviewer will ask.
2. **The horizon profile, not one average.** Skill at `h = 1` and `h = 24` differ, and the W2
   contribution is expected to fall to zero beyond the lead. A single MAE would hide the only
   interesting shape in the result.
3. **The coverage of the test window** (see `reports/audit/air_coverage.md`, "The frozen test
   window"), next to any metric computed on it.
4. **The eight-month caveat, if the fallback is used.** Should the JMA collection or its lead
   analysis fail, train every tier on **2023-01 → 2023-08** for the tier comparison, report the
   training-row counts, and state that the comparison is confounded with training-period length.
5. **W3 labelled exactly once**, in the model card and the app, with the words "oracle — not
   deployable". W3 never shares a column with a real model's score.

## 8. The API trap, recorded

**Never pass `models=` to `archive-api.open-meteo.com`.** The supervisor hit this while writing
the sawtooth test: adding `models=jma_seamless` to an *archive* request made it return
forecast-model output instead of reanalysis, and the comparison silently became
forecast-vs-forecast with a mean error of exactly 0.00 °C over 2,184 hours — a result that looks
like a perfect model and is actually a broken request. `models=` belongs only on
`historical-forecast-api` and `single-runs-api`.

This is enforced: `collect_weather.fetch_window` adds `models=` only for a non-reanalysis
series, and `tests/test_collectors.py::test_the_archive_collector_never_sends_a_model` asserts
it.

## 9. The alternative that was checked and dropped

**NOAA GFS archive at NCEI** was the one candidate for a genuinely lead-time-correct series
(real forecast cycles stored with their initialisation times). It was time-boxed and dropped on
three documented facts, without attempting a download:

1. **Format.** NCEP distributes GFS as GRIB2 per cycle and per forecast hour
   (`gfs.tCCz.pgrb2.0p25.fFFF`, 4 cycles/day), and NCEI's GFS datasets list "Distribution
   Formats: GRIB2". Reading one grid point means decoding whole global fields, which needs a
   GRIB reader that is not in the pinned dependency set — the brief's first kill criterion.
2. **Volume.** NCEP's own archive filing for the 0.25° pgrb2 stream records a data volume rate
   of **~82.5 GB per day** across ~372 files. Even one cycle's forecast set is on the order of a
   gigabyte, so a multi-year window is three orders of magnitude past the ~2 GB budget on an
   8 GB machine.
3. **Coverage of our window.** NCEI's online 0.25° forecast archive is described as
   "approximately two years to present", so it would not cover 2023-01 in any case; the 0.5°
   historical dataset (2006-present) is available **for tape order**, not download.

The AWS Open Data mirror (`noaa-gfs-bdp-pds`) does not change the analysis: same GRIB2, same
volume.
