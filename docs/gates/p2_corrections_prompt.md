# Corrective Prompt — P2 corrections and Gate 1 sign-off

**Send this to Freebuff.** It is self-contained. It applies the owner's Gate 1 decisions and
the supervisor's sign-off, and closes the remaining P2 items. The P2 data and audits are
**accepted** — do not redo them.

---

## 1. Context

The supervisor independently re-verified P2 on 2026-11-23. Summary:

**Accepted as delivered:** the collectors (1,181 guarded requests, 662 immutable monthly files,
manifest with per-file SHA-256, resumable, 0 truncations, 0 row-count mismatches), the
per-year coverage audit, the station-stability audit, the weather-tier provenance report, the
cross-source checks, and the weather-tier plan. `pytest` → 92 passed. `ruff check .` → clean.
No API key outside `.env`. All three data layers correctly git-ignored.

**The owner has decided the two open Gate 1 items.** Apply them.

---

## 2. Decision 1 — the final test window moves (owner's decision, 2026-11-23)

### 2.1 What changes

| | Before | **After** |
|---|---|---|
| Final test set | 2024-09-01 → 2025-08-31 | **2023-09-01 → 2024-08-31** |
| Training data | 2015-01-01 → 2024-08-31 | **2015-03-23 → 2023-08-31** |
| Test coverage (site_113 PM2.5) | 71.9 % | **96.5 %** |
| Winter months in the test set | Dec 2024 only; **Jan and Feb 2025 empty (0 %)** | **Dec 99 %, Jan 98 %, Feb 97 %** |

### 2.2 Why — this must be written into the documentation, not just the config

The most recent twelve months of the record **cannot support an unbiased test set**. The
source export degrades sharply from 2025-01: January, February and March 2025 return **zero
rows for every parameter at every station**, and the `year=2025/month=01` monthly export holds
3,507 rows for 5 stations out of 558. A test set built there would contain **no winter at
all** — and the winter is Delhi's pollution peak (January's monthly median at Shadipur is
~205 µg/m³ against ~48 in September). Evaluating on the observed hours would therefore
**systematically understate the error** and distort every exceedance metric. That is a
biased test set, not a damaged one, and it is worse.

2023-09-01 → 2024-08-31 is the most recent twelve-month window that is fit for purpose, and
it is the **only** recent window that still overlaps the W2 weather series (2023-01 onward),
so the weather ablation survives the change.

### 2.3 What to change

1. `configs/config.yaml` → `splits.train_end: 2023-08-31`, `splits.test_start: 2023-09-01`,
   `splits.test_end: 2024-08-31`. `train_start` stays `2015-01-01` (the first PM2.5 reading is
   2015-03-23 17:00 IST).
2. **Every** document that states the test window: `PROJECT_STATUS.md` (decisions table,
   phase plan, resume instructions), `reports/audit/weather_tier_plan.md`,
   `docs/progress/P2_progress.md`, `docs/learning/*`, `README.md`, and the P0/P1 progress
   records **where they state the old window** — correct those in place with a note, do not
   delete history.
3. **Add the exclusion to the documentation, explicitly.** The period **2024-09-01 →
   2025-08-31 is excluded from evaluation** — it is not silently dropped. Record in
   `PROJECT_STATUS.md` and the model card draft that the most recent year of the record
   exists but cannot be used, because the source export is incomplete, and that this is a
   property of the public CPCB archive rather than of the pipeline.
4. **Re-run the coverage audit** so `reports/audit/air_coverage.md` shows the new test
   window's coverage as a named row, with its per-month coverage and its winter months.
5. Note the interaction with the stale-data narrative: the app will show "last observed
   2025-09-01" while the evaluation window ends 2024-08-31. The app's demonstration forecast
   and the evaluated test set are therefore on different periods. State that plainly in the
   Data-and-limits page spec (P8) — do not let the two be conflated.

---

## 3. Decision 2 — swap the Lucknow cross-city station (owner's decision, 2026-11-23)

### 3.1 Why

The full-record audit (not the 2024-only P0 audit) shows **`site_272` Kendriya Vidyalaya,
Lucknow has three entirely empty years: 2019, 2020 and 2021** — verified directly against
the API (0 PM2.5 rows in each of those years). Its apparent superiority in the P0 audit was
an artefact of looking at 2024 alone.

| Candidate | PM2.5 years | Empty years | Overall coverage | 2019 → 2024 |
|---|---|---|---|---|
| `site_272` Kendriya Vidyalaya, Lucknow | 2015–2025 | **2019, 2020, 2021** | 78.3 % | — |
| `site_297` Talkatora, Lucknow | 2015–2025 | none | 76.7 % | 97 %, 96 %, 95 %, 95 %, 94 %, 96 % |
| **`site_277` Lalbagh, Lucknow** | 2015–2025 | **none** | **82.7 %** | 97 %, 96 %, 97 %, 96 %, 97 %, 95 % |
| `site_276` Nehru Nagar, Kanpur | 2015–2025 | none | 87.0 % | 94 %, 99 %, 98 %, 97 %, 93 %, 98 % |

`site_277` has the highest coverage of the Lucknow candidates, **no empty years**, and
95–97 % across 2019–2024. It is the right cross-city station.

### 3.2 What to change

1. `configs/config.yaml` → `station.cross_city`: replace `site_272` with **`site_277`
   (Lalbagh, Lucknow - CPCB)**. Keep `site_276` (Nehru Nagar, Kanpur).
2. **Collect `site_277` PM2.5** over its full span and remove `site_272`'s files from
   `data/raw/xkdr/` (that layer is git-ignored and regenerable; delete the directory
   deliberately and re-run the collector for the new station).
3. Re-run the coverage audit and regenerate the station comparison table so it shows
   `site_277` instead of `site_272`.
4. Update `reports/audit/station_stability.md` only if it names the cross-city stations.
5. Record the swap and its reason in the decision log.

**Optional, time-boxed to one request.** `site_273` Ardhali Bazar, Varanasi has **no empty
years** and 92–98 % coverage for 2019–2024 (overall 77.5 %, dragged down by 2013 at 7 %).
Adding it gives a **third** cross-city city, which strengthens the robustness claim at
almost no cost. Do it only if it takes minutes; it is not required for Gate 1.

---

## 4. Labelling defect in the Gate 1 summary

The Gate 1 summary says *"site_113 stays primary — homogeneous, 96.8 % coverage in 2024,
p95 274 µg/m³"*. The two figures describe **different periods**, which reads as a single
2024 statistic:

| Period | median | p95 |
|---|---|---|
| 2024 only | 98.05 | **320.32** |
| Whole record (2015-03-23 →) | 79.35 | **273.79** |

Both are correct; the sentence is not. Write it as *"96.8 % coverage in 2024; whole-record
median 79.4 and p95 273.8 µg/m³ (2024 alone: median 98.1, p95 320.3)"*. Fix it in the Gate 1
summary in `docs/progress/P2_progress.md` and in the report you send the owner.

---

## 5. Sign-off on the weather-tier plan — answers to your three open questions

Your `reports/audit/weather_tier_plan.md` asks for the supervisor's decision on three points.
Here it is.

### 5.1 Question 1 — keep the deployable/diagnostic split, or drop W2?

**Keep the split. Do not drop W2.** Your framing is right: W2-deployable answers the central
question without cheating, W2-diagnostic quantifies how much a careless pipeline would
overstate, and W3 is the labelled ceiling. Dropping W2 would throw away the measured finding
that is one of the strongest parts of this project. Approve the plan as written.

### 5.2 Question 2 — one masked model, or two horizon groups?

**Two horizon groups, and drop the `w2_available` indicator as a feature.** Three reasons:

1. In a single pooled model, `w2_available` is 1 exactly when `h ≤ 5` — it is a **horizon
   proxy**, not a property of the data, and the model would lean on it to infer the horizon
   rather than to use the weather.
2. A null W2 value for `h > 5` and a genuinely missing W2 value would be indistinguishable to
   the model. Your `w2_available` column was designed to prevent that, but it cannot: within
   the `h ≤ 5` group the indicator is constant 1 and carries no information, while pooled it
   leaks the horizon. A **separate model per horizon group removes the problem entirely.**
3. A deployed system really would run two models. "What would we actually ship?" is the
   question the tier comparison exists to answer, so the design should match the deployment.

**The comparison must stay paired, so specify it this way:**

- Train a **W0 model** and a **W1 model** per horizon over the full training period
  (2015-03-23 → 2023-08-31).
- For **W2-deployable**, train an **additional model for `h ∈ {1…5}` only**, using
  W0 + W1 + W2 features; for `h > 5` the W2-deployable prediction **is the W1 prediction**,
  reused unchanged.
- The W2-vs-W1 difference is therefore attributable to exactly one thing — the W2 features at
  `h ≤ 5` — with no other change to the model, the data or the period. That is a clean
  paired comparison.

State this in `weather_tier_plan.md` before P5 builds anything.

### 5.3 Question 3 — should the 2023-2025 sub-window be the headline for the weather question?

**Yes for the tier comparison, no for the headline.** Keep your structure: the full-record
W0 vs W1 comparison is the headline for "how much does weather add to history", and the
shorter window is where the tier comparison lives.

**But there is a confound you must now handle, because the test window moved.**
W2 exists only from 2023-01, and the new test window starts 2023-09-01. So a W2 model would
be trained on **2023-01 → 2023-08 — eight months** — while a W0/W1 model is trained on
**8.4 years**. Comparing them would confound the tier with the training-period length, which
is exactly the error the plan was trying to avoid.

**The fix, and it must be in the plan before P5 runs:**

> Run the **tier comparison on a common training period**: train **all** of W0, W1 and
> W2-deployable on **2023-01-01 → 2023-08-31** and evaluate them all on the same frozen test
> set (2023-09-01 → 2024-08-31). Report that table as the *tier comparison*. Separately, and
> clearly labelled as a different experiment with a different training period, report the
> **full-record** W0 vs W1 table (trained 2015-03 → 2023-08) as the *weather-value headline*.

Two tables, two clearly different training periods, each internally consistent. Never put a
number from one table next to a number from the other.

**And one more control you must add:** because the W2 model trains on only eight months, its
sample size is much smaller than W0/W1's. Report the **number of training rows** for every
model in the tier table, and state the eight-month caveat next to the W2 numbers. A reviewer
will ask.

**And one more, to remove any doubt.** The supervisor checked whether *any* Open-Meteo model
has a forecast archive reaching before 2023 — because if one did, the W2 window would extend
back and the eight-month problem would disappear. The result is recorded in
`docs/progress/P2_progress.md` (supervisor section).

### 5.4 A second forecast series — `jma_seamless` — and why it matters

The supervisor's probe found that **one model does have a forecast archive reaching back to
2016**: `jma_seamless` (the JMA global model). Measured on 2026-11-23:

| Model | 2016 | 2018 | 2020 | 2022 | 2024 | Notes |
|---|---|---|---|---|---|---|
| `gfs_seamless` (current) | – | – | – | 48/48 | 48/48 | sharp, 0.25°, lead measured exactly |
| `jma_seamless` | **48/48** | **48/48** | **48/48** | **48/48** | 48/48 | coarse, **1.0° grid** (28.5, 77.0, elev 231 m) |
| `knmi_seamless` | – | 48/48 | 48/48 | 48/48 | 48/48 | also reaches 2018 |
| `best_match` | – | 48/48 | 48/48 | 48/48 | 48/48 | **this is reanalysis — never use it** |

`jma_seamless` is genuinely forecast output (0 of 24 hours identical to reanalysis, mean
|ΔT| = 1.38 °C). Its forecast cycle is **12-hourly**, measured by a sawtooth test: the mean
forecast error against reanalysis, binned by hour-within-cycle, has a clear 12-hour structure
(max/min ratio 3.18 at period 12 h, versus 1.35 at period 6 h).

**This dissolves the eight-month confound.** Collect the `jma_seamless` series for
**2016-01 → 2025-08** and the W2 tier can be trained on a multi-year period, so the tier
comparison can use a genuinely common training window for every tier.

**Required work:**

1. **Collect `jma_seamless` 2016-01 → 2025-08** into
   `data/raw/openmeteo/forecast_model_jma/` — monthly chunks, same manifest discipline,
   same guards. About 128 monthly requests.
2. **Determine the effective lead of the JMA series, as far as the tools allow, and report
   the limit honestly.** The direct method (as used for GFS) needs per-run archives, and
   `single-runs-api` maps `jma_seamless` to `jma_msm`, for which **no runs are archived**
   (verified: 13 consecutive run timestamps, all HTTP 400 "run is not available"). So:
   - **Try the alternate model names** `jma_gsm`, `jma_msm`, `jma_seamless` against
     `single-runs-api` for 2026 dates. If any resolves, use the direct method.
   - If none does, report the JMA lead as **PARTIALLY VERIFIED** with the evidence you do
     have: the 12-hourly cycle (sawtooth, ratio 3.18), Open-Meteo's own documentation
     ("each run's first few hours are stitched"), and the GFS precedent (lead = hour within
     the cycle, measured exactly as 0–5 h for a 6-hourly model, which implies 0–11 h for a
     12-hourly model). **State it as an inference with its basis, not as a measurement.**
3. **State the resolution caveat prominently.** A 1.0° grid is ~110 km. A coarse, smooth
   forecast carries less local detail than a 0.25° one, so **any "weather adds little to
   pollution history" conclusion drawn from the JMA tier is conservative** — it may
   understate what a sharp forecast would contribute. That is the safe direction to be wrong
   in, and it must be said.
4. **Keep `gfs_seamless` as well.** It stays the *sharp* series (2023→) and the only one
   whose effective lead is measured exactly. The two together are more informative than
   either alone: a sharp forecast and a coarse one over the same period.
5. **Amend the tier plan** to the following final structure:

   > **Tier comparison (common training period 2016-01-01 → 2023-08-31, common test set
   > 2023-09-01 → 2024-08-31).** Train W0, W1 and W2-deployable on identical data, identical
   > folds, identical hyper-parameter budget. The W2 series is `jma_seamless` over the whole
   > period; `gfs_seamless` is reported as a secondary, sharper W2 variant over 2023→ only,
   > clearly labelled as having a shorter training period.
   >
   > **Weather-value headline (full record, training 2015-03-23 → 2023-08-31).** W0 vs W1
   > only, on the complete record, with a full winter. This is the number that answers "what
   > do weather forecasts add beyond pollution history".
   >
   > Two tables, two clearly different training periods, each internally consistent. Never
   > place a number from one table beside a number from the other.

6. **Fallback, if the JMA collection or the lead analysis fails.** Fall back to the
   eight-month `gfs_seamless` design: train every tier on 2023-01 → 2023-08 for the tier
   comparison, report the training-row counts, and state the eight-month caveat next to the
   W2 numbers. The tier comparison is then confounded with training-period length and must
   say so.

### 5.5 One API trap to record now

**Never pass `models=` to `archive-api.open-meteo.com`.** The supervisor hit this while
writing the sawtooth test: adding `models=jma_seamless` to an *archive* request made it
return forecast-model output instead of reanalysis, and the comparison silently became
forecast-vs-forecast with a mean error of exactly 0.00 °C over 2,184 hours — a result that
looks like a perfect model and is actually a broken request. The `models=` parameter belongs
only on `historical-forecast-api` and `single-runs-api`. Record this in the decision log and
add a test that asserts the archive collector never sends `models=`.


---

## 6. Findings to carry into P3 (record them; do not act on them now)

1. **Sentinel values.** Several station-years show a maximum of exactly **999.99 µg/m³**
   (site_113 in 2016 and 2017, site_272 in 2016 and 2017, and a max near 999 elsewhere).
   999.99 is a common out-of-range placeholder in air-quality feeds. P3 must **flag** such
   values and quantify how many there are, and decide with evidence whether they are genuine
   extreme spikes or saturation sentinels — **not** delete them because they are extreme.
2. **Timezone consistency.** The air raw layer holds **naive IST** timestamps; the weather raw
   layer holds **tz-aware IST** (`+05:30`). Both are correct as stored, but the P3 join must
   put them on the same footing: `to_utc` for the air side, `dt.tz_convert("UTC")` for the
   weather side. A five-and-a-half-hour mismatch would be nearly invisible in a plot.
3. **Stuck-sensor runs.** The coverage audit reports longest identical-value runs up to 49
   hours. P3's distribution checks should look at those specifically.

---

## 7. Constraints

1. **Do not run any Git command.** The owner handles all Git. Give the owner the commit
   command; do not run it.
2. **Do not re-collect anything that is already collected.** Only `site_277` is new; the
   rest of the raw layer stands.
3. **Do not modify the data already in `data/raw/`** except to remove `site_272`'s
   directory, which is being replaced deliberately.
4. **Do not touch the P0/P1 audit reports.** Correct them only where they state the old test
   window, and add a note.
5. **Do not weaken a test** to make the suite green.
6. **Do not add dependencies.**
7. **Never print, log or copy either API key.**
8. **Write the "Fix applied" section in `docs/progress/P2_progress.md`** listing each item
   above, what you changed and the evidence — and do **not** edit the supervisor's sections.
   Update the index in `docs/progress/README.md`.
9. **Update `PROJECT_STATUS.md`**: the test-window decision, the cross-city swap, the
   decision-log entries, the risk register (the W2 risk now has a measured answer; add the
   "no pre-2023 forecast archive" risk), the experiment log (the supervisor's model-depth
   probe and this session's verification), and the execution log.
10. **No co-author trailer** in the commit message.

---

## 8. Acceptance criteria

1. `configs/config.yaml` has `train_end: 2023-08-31`, `test_start: 2023-09-01`,
   `test_end: 2024-08-31`, and `cross_city` contains `site_277` and `site_276`.
2. `site_277` PM2.5 is collected over its full span; `site_272` is gone from the raw layer,
   the config, the coverage audit and the station comparison table.
3. Every document that states the test window states the **new** one, and the exclusion of
   2024-09 → 2025-08 is stated explicitly with its reason.
4. The coverage audit reports the new test window's coverage and its winter months.
5. The Gate 1 summary's median/p95 sentence labels the period for each figure.
6. `weather_tier_plan.md` contains the supervisor's three answers, the two-horizon-group
   design, the common-training-period rule, the training-row counts, the eight-month
   caveat, and the amended two-series structure (`jma_seamless` primary for the common
   window, `gfs_seamless` secondary and sharp) — or the documented fallback if the JMA
   collection or lead analysis failed.
6b. `data/raw/openmeteo/forecast_model_jma/` exists with the 2016-01 → 2025-08 series, its
   manifest entries, and its own lead analysis (measured if `single-runs-api` resolves an
   alternate JMA model name; otherwise PARTIALLY VERIFIED with the sawtooth evidence and the
   1.0°-resolution caveat).
6c. A test asserts the archive collector never sends `models=` to `archive-api`.
7. `docs/progress/P2_progress.md` has a "Fix applied" section; the index is updated.
8. `pytest` passes (92 or more) and `ruff check .` is clean.
9. No key value and no raw row in any committed file.

---

## 9. Reporting

Short: files changed, `pytest`/`ruff` output, the regenerated audit figures for `site_277`
and the new test window, the sign-off section you added to the tier plan, and **the commit
command for the owner in PowerShell 5.1, with no co-author trailer**:

```powershell
$msg = @'
fix: move the final test window and swap the Lucknow cross-city station

The source export degrades from 2025-01: January to March 2025 are empty at
every station, so the most recent twelve months cannot support an unbiased
test set and contains no winter at all. The final test window moves to
2023-09-01..2024-08-31, which is 96.5% covered with a full winter, and the
excluded period is documented rather than dropped. Kendriya Vidyalaya
Lucknow has three empty years on the full record, so Lalbagh replaces it as
the cross-city station.
'@
git add -A
git commit -m $msg
```

**Never claim success without evidence.** If a test fails, say it fails and show the output.
