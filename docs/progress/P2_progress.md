# P2 — Data acquisition, audit, station selection

**Status:** complete — **supervisor Gate 1 review 2026-11-23: APPROVED WITH CORRECTIONS**
(two corrections required before Gate 1 can be signed: the test window and the Lucknow
station; see the supervisor section at the end)
**Owner actions required:** run the commit; the two Gate 1 decisions are **already made** by
the owner (2026-11-23) and are applied by the corrections prompt
**Started:** 2026-11-23 · **Completed:** 2026-11-23
**Supervisor review:** 2026-11-23 — full verdict below

---

## Gate 1 summary (one page)

**What was collected.** Six station/parameter series from XKDR and two weather series from
Open-Meteo, all through the P1 guards: **1,181 requests, 662 files, 436,691 air rows (6.3 MB),
146,088 reanalysis rows, 23,376 archived-forecast rows (2.4 MB)**. Zero truncations, zero
row-count mismatches, zero retries exhausted. 519 empty months were recorded as facts.

**The station.** Delhi Shadipur (`site_113`) remains the right primary station: it is the
homogeneous one (one name, one source, one coordinate pair across 2009-2025), with **96.8%
hourly coverage in 2024** and a p95 of 274 µg/m³ against a 60 µg/m³ standard. Its useful
PM2.5 record is **2015-03-23 → 2025-09-01** (not 2009: the early years carry gases only).

**The single most consequential finding.** `site_113` reported **no PM2.5 before 2015**, so the
approved `train_start: 2009-01-01` was a window with no target in it. Corrected to
**2015-01-01**, with the bulk-file evidence in `reports/audit/station_stability.md` §1b.

**The weather verdict.** A deployable archived-forecast tier is **not constructible** from free
Open-Meteo sources for 2023-2025. Measured, not assumed: `best_match` reproduces the reanalysis
on **8,928/8,928** hour-values; `models=gfs_seamless` differs everywhere except precipitation;
`lead_time` changes nothing; and the stitched series uses the **first 0-5 h of each 6-hourly
run**, so W2 is genuinely available only for horizons 1-5 h. `reports/audit/weather_tier_plan.md`
proposes how P5/P6 report that — **awaiting the supervisor's sign-off**.

**Cross-source agreement.** XKDR vs OpenAQ: **28,446 paired hours, Spearman 0.9811, median
absolute difference 1.47 µg/m³**. XKDR vs Vonter (AQI, rank-only): **54,649 paired hours,
Spearman 0.8552**. Both independent pipelines agree with the training data.

**Open risks.** (1) The frozen test window 2024-09 → 2025-08 is **72% covered**: Jan-Mar 2025 is
empty at **every** station, because those bulk exports are near-empty project-wide (3,507 rows
for all 558 stations in 2025-01). (2) The backup stations have long outages (site_114: a single
**4,010-hour** gap). (3) PM2.5 values reach 999.99 µg/m³ — an instrument ceiling, to be handled
in P3, not deleted.

**Next.** P3 — cleaning, validation report, DuckDB audit SQL, purposeful EDA.

---

## 1. What was built

**Collectors (real, not stubs)**

- `src/airquality/collect_air.py` — XKDR client. One station, one parameter, one month per
  request; `assert_not_truncated`, `assert_rows(expected_min=0)` and a **row-count equality**
  check against `x-row-count` on every response; a naive-timestamp assertion; one Parquet per
  (station, parameter, year, month) in the immutable raw layer; a resumable manifest with a
  SHA-256 per file; an empty month recorded as a gap with a reason.
- `src/airquality/collect_weather.py` — Open-Meteo client. Calendar-year chunks, UTC asserted,
  per-variable non-null counts, and `assert_explicit_model()` which refuses `best_match` and
  `previous_runs` outright so no code path can silently request the oracle.
- `src/airquality/collect_openaq.py` — OpenAQ client plus both cross-checks. Paginates
  (the API caps a page at 1,000 rows), averages both sources to the UTC hour, matches Vonter
  **by name**, and writes aggregate statistics only.

**Audits (project source, committed, reproducible)**

- `src/airquality/audit_air.py` → `reports/audit/air_coverage.md` + `air_coverage.csv`.
  Per year: rows, expected hours, coverage, days ≥18 h, winter days ≥18 h, longest gap,
  duplicate and non-monotonic timestamps, unit consistency, min/max, negative count,
  longest identical run (stuck sensor), first/last. Plus the station comparison table
  regenerated from `/v1/stations`.
- `src/airquality/audit_stability.py` → `reports/audit/station_stability.md`. Bulk-Parquet
  identity per sampled January (DuckDB, never pandas), parameter mix per year, Vonter presence
  by name, metadata vs collected span.
- `src/airquality/audit_weather_tiers.py` → `reports/audit/weather_tiers.md` + JSON + per-hour
  CSV. The provenance proof, sections (a)-(f).
- `reports/audit/weather_tier_plan.md` — the W0-W3 reporting specification for P5/P6.
- `reports/audit/cross_checks.md` — both cross-source checks, aggregate statistics only.

**CLI.** `collect-air`, `collect-weather`, `collect-openaq` and `audit [--only …]` are real
commands now; `clean`, `build-features`, `forecast`, `train`, `evaluate` remain P3+ stubs.

**Tests.** 55 → **92** (+37). New: `tests/test_collectors.py` (chunking, both guards, the
row-count equality, the naive assertion, the empty-month path, manifest + checksum, resume,
the weather model rule, calendar-year chunking, the all-null guard) and `tests/test_audits.py`
(gap, 18-hour days, duplicates, winter restriction, stuck runs, non-monotonic rows, coverage,
negative values, identical/offset series, lead distribution). No test touches the network.

---

## 2. What was verified, and how

| Claim | Status | How | Result |
|---|---|---|---|
| The personal key is the one in use | **VERIFIED** | every request carried `Authorization`; responses returned `x-key-id` and `x-tier: full` | `x-tier: full`, `max_rows: 100000` — not the demo cap |
| Every response passed both guards | **VERIFIED** | the collector raises on `x-truncated: true` or a row-count mismatch; the run completed | 1,181 requests, 0 exceptions, 0 truncations |
| Parquet matches the row count claimed | **VERIFIED** | `assert_row_count_matches` compares `len(frame)` with `x-row-count` | never fired; the test proves it would (`test_row_count_mismatch_raises_…`) |
| Raw timestamps stayed naive IST | **VERIFIED** | `assert_naive_timestamps` before every write | passed for all 662 files; the aware-input test raises |
| The manifest is auditable | **VERIFIED** | rows, `x-row-count`, coverage, unit, query, retrieval time and SHA-256 per file | `manifest.json`, 1,181 entries; checksum read-back tested |
| The collection is resumable | **VERIFIED** | re-run skips existing files | `test_an_existing_month_is_skipped_not_refetched`: second run made 0 requests |
| Air coverage per year | **VERIFIED** | `python -m airquality audit --only air` | `reports/audit/air_coverage.md`: site_113 PM2.5 85.0% overall, 96.8% in 2024 |
| Station identity 2009-2025 | **VERIFIED** | bulk Parquet, DuckDB, 5 January files | one name/city/state/source in every year present; 2025 absent (export-wide hole) |
| Vonter agrees | **VERIFIED** | name match, hourly join | 54,649 pairs, Spearman 0.8552 |
| OpenAQ agrees | **VERIFIED** | 3 sensors, full sensor coverage, hourly means | 28,446 pairs, Spearman 0.9811, median abs diff 1.47 µg/m³ |
| The default weather model is the reanalysis | **VERIFIED** | 3 months × 4 variables | 8,928/8,928 identical (100%) |
| The explicit model is not | **VERIFIED** | same window, `models=gfs_seamless` | 33/6,696 identical excluding precipitation (0.5%); RH differs by 22-54 points |
| `lead_time` does nothing | **VERIFIED** | lead 0/6/12/24/48/72 h | identical values; also identical to `historical-forecast` |
| Effective lead is 0-5 h | **VERIFIED** | 25 runs around 2026-05-01, 168 valid hours | leads 0-5 carry **128 of 133** unique matches (96.2%); 12 unmatched |
| Tests and lint | **VERIFIED** | `pytest -q`, `ruff check .` | **92 passed**; `All checks passed!` |
| CI would pass | **UNVERIFIED** | no remote until P9 | unchanged from P1 |
| A NOAA GFS alternative would be practical | **VERIFIED (rejected)** | NCEP/NCEI documentation, no download attempted | GRIB2 per cycle, ~82.5 GB/day at 0.25°; NCEI's online archive is ~2 years |

---

## 3. Deviations from the plan

1. **`site_272` replaced `site_297`** in `configs/config.yaml` cross-city, as the P2 brief
   specifies (denser 2024 coverage: 362 usable days vs 353). Config and data now agree.
2. **`splits.train_start` changed 2009-01-01 → 2015-01-01.** Not a preference: the coverage
   and stability audits prove there is no PM2.5 before 2015-03-23, and the bulk files show
   only gases in 2009/2013. Leaving 2009 would place walk-forward folds in empty years.
3. **Two new config keys**: `api.request_delay_seconds` (politeness; 1 s gives ~25 min for
   1,400 requests) and the OpenAQ path fix below. No existing value was changed otherwise.
4. **`data.openaq.measurements_path`/`locations_path` were wrong** — they repeated `/v3` after a
   `base_url` that already ends in `/v3`, so every request went to `/v3/v3/...` and returned
   404. Fixed in config, not in code, and the client now reads the path from config.
5. **The OpenAQ comparison window is read from sensor metadata**, not from a constant. Sample
   days produced a false negative: Shadipur's PM2.5 sensors cover 2017-02→2018-02,
   2018-03→2022-10 and 2025-02→2026-11, so a 2024 window would have matched nothing.
6. **PM10 was collected from 2009** per the brief, which cost ~130 empty requests: PM10 starts
   2020-07-08 at this station. Kept as recorded facts rather than silently narrowing the window.
7. **The air manifest and station cache live in `data/raw/xkdr/`** (git-ignored), and the
   cleaned copy of the evidence lives in `reports/audit/`, as the brief requires.
8. **`weather.request_chunk_days` is now enforced as an upper bound** rather than used as a
   step: a fixed 366-day step from a leap year straddles two calendar years and breaks the
   one-file-per-year rule.

---

## 4. Defects and open issues

| # | Issue | Severity | Status |
|---|---|---|---|
| 1 | **The frozen test window 2024-09 → 2025-08 is 72% covered** (6,303 of 8,760 hours, 264 usable days). Jan-Mar 2025 is empty at **all five stations**, because the 2025-01 bulk export contains 3,507 rows for all 558 stations. This is a source-wide hole, not a station problem. | high, but Gate 1/2 decision | **open — needs a decision.** Options: (a) keep the window and report metrics on the 9 available months with the gap stated; (b) move the test window to 2023-09 → 2024-08, a complete 12 months that still contains a winter; (c) something else. Recommend (b), and do not change it before approval |
| 2 | The P0 station table quoted each station's **overall** span as if it were the PM2.5 span. PM2.5 actually starts 2015 at four of five stations (site_114: 2011-06-06). | medium | fixed in the docs; `train_start` corrected; the P0 table is left in place with this note |
| 3 | The PM2.5 column saturates at **999.99 µg/m³** (instrument ceiling) in 2016-2017 at site_113. | medium | **open for P3** — flag, do not delete; the coverage audit reports max per year |
| 4 | Backup stations have long outages: site_114 4,010 h (~167 days), site_272 2,483 h, site_115 1,101 h. | medium | reported in the coverage audit; relevant if a backup replaces the primary |
| 5 | Stuck-sensor runs up to 49 identical consecutive hourly values (site_115), 48 (site_114). | low-medium | reported per year; P3 to decide a rule |
| 6 | OpenAQ's Shadipur sensors are three disjoint periods (2017-2018, 2018-2022, 2025-2026); the agreement statistic pools them. | low | documented in `cross_checks.md` per-sensor table |
| 7 | CPCB's own monthly tables | low | **deferred with the reason** in `cross_checks.md` |
| 8 | NOAA GFS archive | low | **checked and rejected** with three documented facts in `weather_tier_plan.md` |

---

## 5. What this phase proves — and what it does not

**Proven.** The project can collect real data end to end with its own key: 1,181 guarded
requests, 662 immutable monthly files, a manifest with checksums, and a resume path that makes
an interrupted run safe. The primary station is homogeneous in name, source and location across
its whole record. The raw layer's coverage is measured per year, per station, per parameter,
with gaps and stuck runs named rather than averaged away. Two independent re-derivations of the
same CPCB feed agree with the training data (Spearman 0.98 and 0.86). And the project now
*knows*, with numbers it produced itself, that a lead-time-correct free archived-forecast tier
does not exist for this period — which is worth more than a W2 number that looked good.

**Not proven.** Nothing has been cleaned, so no feature, split or model exists; the raw layer
still holds naive IST timestamps, negative values (none found) and 999.99 ceilings. Weather
coverage inside India's monsoon season and the reanalysis's own gaps are recorded but not yet
inspected statistically. The W2 finding rests on one anchor date (2026-05-01) — the mechanism is
structural (6-hourly cycles), but a second anchor would strengthen it. CI has still never run.
And the central question itself is untouched: the data is in place, the answer is not.

**One sentence for the README:** *the data is real, audited and licensed; the model has not been
built yet, and the weather it can honestly use is thinner than the API suggests.*

---

## Supervisor Gate 1 review — 2026-11-23 `[SUPERVISOR]`

**Verdict: APPROVED WITH CORRECTIONS.** The phase's substance is accepted. Two corrections
must be applied before the Gate 1 decision can be signed off, and they are the ones the owner
has already made.

### Independent re-verification

Every significant claim was re-tested against the live API and the collected artefacts on
2026-11-23, without relying on the implementer's report.

| Claim | Status | How it was checked | Result |
|---|---|---|---|
| Site_113 has **no PM2.5 before 2015** | **VERIFIED** | Live `/v1/measurements`, `site_113` PM2.5, every year 2009–2025 | 2009–2014 → **0 rows**; 2015 → 6,433 rows from **2015-03-23 17:00** ✓ |
| The 2009/2013 bulk files carry only gases | **VERIFIED** | Same endpoint, no `parameter` filter | 2009: Benzene, CO, Eth-Benzene, MP-Xylene, NO, NO2, NOx, Ozone, SO2, Toluene — **no PM2.5, no PM10** ✓ |
| `/v1/stations` `first_seen` is station-level, not parameter-level | **VERIFIED** | `/v1/stations?q=Shadipur` | `first_seen=2009-01-01T01:00`; the station's first reading of **any** parameter ✓ — which is exactly why P0's table was wrong |
| **Jan–Mar 2025 is empty at every station** | **VERIFIED** | `site_113`, `site_114`, `site_272`, `site_276`, all parameters, 2025-01-01→2025-03-31 | **0 rows** for all four; the 2024 control returns 27,842 rows ✓ |
| The 2025-01 bulk export is degenerate | **VERIFIED** | Downloaded and read with DuckDB | **3,507 rows, 5 stations, 1 parameter (PM2.5)**; `site_113` → 0 rows ✓ |
| The default model is reanalysis | **VERIFIED** | `historical-forecast-api` default vs `archive-api`, 744 hourly rows × 4 variables × 3 months | **744/744 identical** ✓ |
| The explicit model is not | **VERIFIED** | `models=gfs_seamless` vs archive | **0/744 identical**, mean \|ΔT\| 1.6–4.6 °C ✓ |
| `lead_time` does not differentiate | **VERIFIED** | `previous-runs-api`, `models=gfs_seamless`, lead 0/1/6/12/24/48/72 | **identical 24/24 at every lead** ✓ |
| Effective lead = 0–5 h | **VERIFIED (independently reproduced)** | 25 `single-runs-api` runs vs the stitched series | Lead 0–5 h, ~17 hours each; the implementer's 96.2 % match rate agrees with the supervisor's measurement ✓ |
| The guards held | **VERIFIED** | `data/raw/xkdr/manifest.json`, 1,181 entries | **0 truncated, 0 row-count mismatches**; empty months recorded with a reason ✓ |
| Collected data matches the API | **VERIFIED** | 2024 site_113 PM2.5 from the collected Parquet vs a fresh API pull | 8,501 rows both, median 98.05 both, p95 320.32 both — **bit-identical** ✓ |
| Cross-checks | **VERIFIED** | `reports/audit/cross_checks.md` | OpenAQ 28,446 paired hours, Spearman **0.9811**, median abs diff **1.47 µg/m³**, mean −0.81 — a strong independent agreement ✓. Vonter 54,649 pairs, Spearman 0.8552, correctly reported as rank-only (AQI vs concentration) ✓ |
| Station stability | **VERIFIED** | `reports/audit/station_stability.md` | Name, city, state and source identical in every sampled January; the 2025 absence is correctly reported as *absence*, not a rename ✓ |
| Tests, lint, secrets | **VERIFIED** | Supervisor re-ran all three | **92 passed**, `ruff check .` clean, and the personal API key appears **only** in `.env` ✓ |

**One claim in the chat report needed correcting, not the report's data:** *"p95 274 µg/m³"*
is the **whole-record** figure; 2024 alone is **320.3**. The sentence mixed a 2024 coverage
statistic with a whole-record percentile. Both numbers are right; the label was not.

### The finding that corrects an error in the supervisor's own Gate 0 review

The P0 station table listed site_113's PM2.5 record as *2009-01-01 → 2025-09-01, 16.7
years*. That came from `/v1/stations`, whose `first_seen` is the station's **first reading of
any parameter**. The implementer's audit caught it; the supervisor's Gate 0 review **verified
the 2024 coverage numbers and the station metadata but never checked the per-parameter
span**, and so accepted the conflation.

**The real PM2.5 record for Shadipur is 2015-03-23 → 2025-09-01 — 10.4 years, not 16.7.**
The same conflation sits behind the P0 choice of `site_272` over `site_297` and `site_277`,
which was made on 2024 coverage alone. It was the wrong basis, and the full record proves it:
`site_272` has **three entirely empty years (2019, 2020, 2021)** — verified live, 0 PM2.5
rows in each.

This is the one thing the supervisor would change about its own earlier review, and it is
recorded here rather than quietly fixed.

### Gate 1 decisions (owner, 2026-11-23)

1. **Final test window moves to 2023-09-01 → 2024-08-31** (train 2015-03-23 → 2023-08-31).
   The current window is **71.9 %** covered with **Jan and Feb 2025 at 0 %** — it contains
   **no winter at all**, and the winter is Delhi's pollution peak (January's monthly median
   at Shadipur is ~205 µg/m³ against ~48 in September). A test set without the peak
   understates the error and distorts every exceedance metric. The new window is
   **96.5 %** covered with Dec 99 %, Jan 98 %, Feb 97 %, and is the most recent twelve-month
   window that is fit for purpose. The excluded period is to be **documented, not dropped**.
2. **Cross-city Lucknow station: `site_272` → `site_277` (Lalbagh).** `site_277` has no
   empty years, 82.7 % overall coverage against `site_272`'s 78.3 %, and 95–97 % across
   2019–2024. `site_276` (Kanpur, 87.0 %, no holes) stays.

### Supervisor's extra finding, made after the implementer's report

While reviewing, the supervisor checked whether **any** Open-Meteo model has a forecast
archive reaching before 2023 — because that would decide whether the W2 tier could be
trained on a multi-year period instead of eight months.

| Model | 2016 | 2018 | 2020 | 2022 | 2024 |
|---|---|---|---|---|---|
| `gfs_seamless` | – | – | – | 48/48 | 48/48 |
| **`jma_seamless`** | **48/48** | **48/48** | **48/48** | **48/48** | 48/48 |
| `knmi_seamless` | – | 48/48 | 48/48 | 48/48 | 48/48 |
| `best_match` | – | 48/48 | 48/48 | 48/48 | 48/48 |

**`jma_seamless` has full forecast coverage from 2016.** It is genuinely forecast output
(0/24 identical to reanalysis, mean \|ΔT\| 1.38 °C), its cycle is **12-hourly** (sawtooth
test: error-vs-reanalysis binned by hour-within-cycle has a clear 12-hour structure, ratio
3.18 versus 1.35 at 6 h), and its grid is **1.0° — coarse**.

Its per-run archive does **not** exist (`single-runs-api` maps it to `jma_msm`, for which 13
consecutive run timestamps all returned HTTP 400), so its effective lead cannot be measured
the way GFS's was. It can be **bounded** from the cycle period, the Open-Meteo documentation
and the GFS precedent, and reported as PARTIALLY VERIFIED.

**Consequence.** The W2 tier can be trained on ~7.6 years instead of eight months, so the
tier comparison can use a genuinely common training window. The cost is a coarse forecast
model, which makes any "weather adds little" conclusion **conservative** — the safe
direction to be wrong in.

### Sign-off on `weather_tier_plan.md`

The plan is **approved with the amendments in the corrections prompt**: keep the
deployable/diagnostic split; use **two horizon groups** rather than one masked model (in a
pooled model `w2_available` is a horizon proxy, and a null W2 value is indistinguishable
from a missing one); and report the tier comparison and the weather-value headline as **two
tables with two clearly different training periods**, never mixing them.

### Gate 1 status

**Gate 1 is not yet signed** — it is approved in substance and awaiting the two corrections
in `docs/gates/p2_corrections_prompt.md`. Once those are applied and re-verified, Gate 1 can
be signed without further discussion.

### What this phase proves — and what it does not

**Proven.** The project collects real data end to end with its own key, under guards that
held across 1,181 requests with zero silent truncation. The dataset is audited per year, per
station, per parameter, with gaps named rather than averaged away. The primary station is
homogeneous. Two independent re-derivations of the same CPCB feed agree with it (Spearman
0.98 and 0.86). The project knows, from numbers it produced itself, that a lead-time-correct
free archived-forecast tier does not exist for this period — which is worth more than a W2
number that looked good.

**Not proven.** Nothing has been cleaned; no feature, split or model exists. The raw layer
still holds naive IST timestamps, possible 999.99 sentinel values, and a timezone convention
that differs between the air and weather layers. The JMA lead is bounded, not measured. CI
has still never run. And the central question is untouched: the data is in place, the answer
is not.
