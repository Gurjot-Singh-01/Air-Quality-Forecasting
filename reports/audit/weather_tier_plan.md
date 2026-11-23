# Weather-tier ablation plan (P5/P6 specification)

**Status:** proposed by the implementer 2026-11-23; awaiting the supervisor's sign-off at
Gate 1 before P5 or P6 relies on it.

**Why this document exists.** `reports/audit/weather_tiers.md` measured the effective lead of
the only free archived-forecast series available for this region: the stitched
`gfs_seamless` series uses the first 0-5 h of each 6-hourly run. A forecast issued at origin
`t` therefore only had the W2 value for `t+h` when `h ≤ 5`. Horizons 6-24 h would be using a
model run initialised *after* `t`. This plan says how the ablation reports that honestly
instead of quietly turning an oracle into a headline.

## The four tiers

| Tier | Features | Available at `t`? | Horizons | Record | Purpose |
|---|---|---|---|---|---|
| **W0** | Pollution history only | yes | 1-24 h | 2009-2025 | The benchmark that answers the first half of the question |
| **W1** | Observed/reanalysis weather at or before `t` | yes | 1-24 h | 2009-2025 | "What do we know now about the air mass" — deployable |
| **W2** | Archived forecast (`gfs_seamless`, explicit) | **only for `h ≤ 5`** | see framings | 2023-2025 | "What did the forecast say was coming" |
| **W3** | Future reanalysis at `t+h` | **no — oracle** | 1-24 h | 2009-2025 | Upper bound, reported once, clearly labelled |

W1 is the tier that carries most of the weather signal a deployable system would have:
temperature, humidity, wind and pressure at the origin describe the boundary layer the
pollution is sitting in. W2 adds "what is coming", but only for the first five hours.

## W2: the two framings, both reported

**W2-deployable.** W2 features are used **only for horizons `h ≤ 5`**; horizons 6-24 h use
W0+W1 features. Every prediction in this framing could have been made by a real system at
origin `t`. This is the framing that answers *"what do weather forecasts add beyond pollution
history?"* without cheating.

**W2-diagnostic.** W2 features are used for **all 24 horizons**, and the report states in the
same paragraph that horizons 6-24 h contain look-ahead. It is reported **next to** W3 and
**never** presented as deployable. Its only job is to show how much of the "forecast value"
that a careless pipeline would report is actually future information.

## Which is the headline

**W2-deployable is the headline.** The central question is about what a forecast issued now
can know, so the deployable comparison is the answer:

> W0 (pollution history alone) → W1 (+ weather at the origin) → W2-deployable (+ forecast for
> the first five hours).

The W3 oracle sits beside that table as a labelled ceiling, and W2-diagnostic sits beside W3 as
a labelled cautionary case. Neither is ever cited as a result about forecasting skill.

## What P5 and P6 must execute

1. **Feature construction is per-horizon.** Each training row is `(origin t, horizon h)`; the
   W2 block is populated only when `h ≤ 5` in the deployable framing, and left null otherwise
   with an explicit `w2_available` indicator column, so a model cannot mistake a null for a
   value.
2. **One model per tier, identical everything else.** Same splits, same lags, same rolling
   windows, same hyper-parameter budget. A tier difference must not be a tuning difference.
3. **W2's record is shorter.** The archived forecast starts in 2023-01, so the W2 comparison
   runs on 2023-01 → 2025-08 while W0/W1 run on the full record. The headline table therefore
   reports **both** windows: full-record W0 vs W1, and 2023-2025 W0 vs W1 vs W2-deployable vs
   W3. Comparing a short-window W2 against a long-window W0 would confound the tier with the
   period.
4. **Report the horizon profile, not one average.** Skill at `h = 1` and `h = 24` differ, and
   the W2 contribution is expected to fall to zero beyond `h = 5`. A single MAE would hide the
   only interesting shape in the result.
5. **Label W3 exactly once.** In the model card and the app, W3 appears with the words
   "oracle — not deployable" and is never in the same column as a real model's score.

## Open questions for the supervisor (sign-off requested)

1. **Is the deployable/diagnostic split the right framing**, or should W2 be dropped entirely
   and reported only as a measured non-availability?
2. **Should W2-deployable be a single model with a masked feature block, or two horizon
   groups** (`h ≤ 5` trained with W2, `h > 5` trained without)? The single-model version keeps
   one model per tier and is simpler; the two-group version is what a deployed system would
   actually do.
3. **Should the 2023-2025 sub-window be the headline** for the weather question, given that
   the full record cannot support W2? The proposal keeps the full record as the headline for
   W0/W1 and reports the shorter window for the tier comparison.

If the answer to (1) is "drop W2", this document collapses to W0/W1/W3 and the phase plan is
unchanged in cost.

## The alternative that was checked and dropped

**NOAA GFS archive at NCEI** was the one candidate for a genuinely lead-time-correct series
(real forecast cycles stored with their initialisation times). It was time-boxed and dropped
on three documented facts, without attempting a download:

1. **Format.** NCEP distributes GFS as GRIB2 per cycle and per forecast hour
   (`gfs.tCCz.pgrb2.0p25.fFFF`, 4 cycles/day), and NCEI's GFS datasets list "Distribution
   Formats: GRIB2". Reading one grid point means decoding whole global fields, which needs a
   GRIB reader that is not in the pinned dependency set — the brief's first kill criterion.
2. **Volume.** NCEP's own archive filing for the 0.25° pgrb2 stream records a data volume rate
   of **~82.5 GB per day** across ~372 files. Even one cycle's forecast set is on the order of
   a gigabyte, so 2023-01 → 2025-08 is three orders of magnitude past the ~2 GB budget on an
   8 GB machine.
3. **Coverage of our window.** NCEI's online 0.25° forecast archive is described as
   "approximately two years to present", i.e. it would not cover 2023-01 in any case; the
   0.5° historical dataset (2006-present) is available **for tape order**, not download.

The AWS Open Data mirror (`noaa-gfs-bdp-pds`) does not change the analysis: same GRIB2, same
volume.

The measurement above (single-runs-api, which *does* archive runs with initialisation times,
but only from 2026-04) is the honest substitute: it proves the property of the series this
project can actually get, at a cost of 26 requests.
