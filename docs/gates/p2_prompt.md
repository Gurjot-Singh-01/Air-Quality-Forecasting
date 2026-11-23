# Implementation Prompt — Phase P2 (Data acquisition, audit, station selection) → GATE 1

**Send this to Freebuff.** It is self-contained. The supervisor's P2 review will be written to
`docs/progress/P2_progress.md`; the phase conventions are in `docs/progress/README.md` — read
that file first.

**Gate 0 and Gate 1 are both approved.** P1 is closed (D1–D8 accepted, D9 fixed 2026-11-22).
The owner's XKDR and OpenAQ keys are configured in `.env` and are working.

---

## 1. Context

**Project.** Hourly PM2.5 forecasting for Delhi Shadipur (`site_113`), horizons 1–24 h,
answering one question: *how much of tomorrow's PM2.5 comes from pollution history alone, and
what do weather forecasts add beyond that?*

**State as of 2026-11-23.** P0 (research plan, 8 Gate 0 corrections applied), P1 (skeleton,
typed config, I/O guards, 55 offline tests, CI workflow) are complete and committed. The
personal API key is genuinely read from `.env` — the supervisor verified
`USING DEMO KEY? False`. Nothing has ever been downloaded: the project still has **zero rows
of real data**.

**Architecture reminders.** Raw data is immutable and git-ignored; interim and processed layers
are git-ignored; `data/app/` is committed; the leakage boundary is the forecast-origin logic
in P4. `configs/config.yaml` is the single source of truth for every tunable.

**What already exists to build on.**

| Asset | Where |
|---|---|
| `io.assert_not_truncated`, `io.assert_rows` | `src/airquality/io.py` — the two silent-failure guards |
| `io.to_utc` | the single naive-IST → UTC conversion, tested |
| `io.write_parquet` | refuses to overwrite anything in the raw layer |
| `io.api_key()` | reads `api.xkdr_key_env` / `api.xkdr_demo_key` from config |
| `config.data.xkdr`, `config.data.openaq`, `config.weather` | endpoints, chunk sizes, models |
| Collector contracts | the docstrings in `collect_air.py`, `collect_weather.py`, `collect_openaq.py` |
| Vonter hourly AQI file (local, git-ignored) | `_probe/cpcb-aqi.csv.gz` — 17.9 MB, 248 stations, through 2023-12-31 |
| XKDR station metadata (local, git-ignored) | `_probe/xkdr_stations.json` — 558 stations |

**A methodological finding that reframes this phase.** The supervisor measured the effective
lead of the only free archived-forecast series available for this region (full evidence and
recipe in §5.3). The short version:

> The Open-Meteo Historical Forecast API stitches the **first hours of each successive model
> run** into a continuous series. Measured against the per-run archive on 2026 data, the
> stitched `gfs_seamless` series uses **lead 0–5 h of each 6-hourly GFS cycle**. A forecast
> issued at origin `t` therefore only had the value for `t+h` available if `h ≤ 5`.
> **For horizons 6–24 h, that value was produced by a run initialised after `t` — it is
> look-ahead.**

Also measured and ruling out two tempting shortcuts:

- The **default** `best_match` model on both the Historical Forecast API and the Previous
  Runs API returns values **byte-identical to reanalysis** (744/744 hourly rows over a full
  month, four variables, three separate months tested). Using it as "archived forecast" would
  make W2 an oracle in disguise.
- The Previous Runs API's `lead_time` parameter **does not differentiate the series** — with
  `models=gfs_seamless`, lead times 0, 1, 6, 12, 24, 48 and 72 h all returned **identical**
  values for the same valid times.

So a genuinely lead-time-correct W2 tier is **not constructible** from free Open-Meteo
sources for the 2023–2025 period. §5.3 specifies how to prove this in the project's own
repository rather than taking my word for it, and §5.4 specifies how to report the ablation
honestly given it.

---

## 2. Objective

Produce the real dataset, prove its provenance, and hand the owner the evidence needed to
approve the data source and station at Gate 1.

Four workstreams, in this order:

| | Workstream | Deliverable |
|---|---|---|
| **A** | Air-quality collector | `data/raw/xkdr/` populated for the primary, backup and cross-city stations, plus a manifest |
| **B** | Weather collector | `data/raw/openmeteo/` populated for the reanalysis series and the explicit-model forecast series |
| **C** | Audits | coverage table, station-stability check, weather-tier provenance report |
| **D** | Cross-checks | XKDR vs Vonter and vs OpenAQ, reported as aggregate statistics |

**C is the scientifically load-bearing workstream.** A and B are mechanical; C is where the
project earns its credibility. Do not let A and B look like the deliverable — the deliverable
is C.

---

## 3. Workstream A — the air-quality collector

### 3.1 What to collect

| Station | Role | Parameter | Span |
|---|---|---|---|
| `site_113` Shadipur, Delhi | primary | PM2.5 | 2009-01 → 2025-09 |
| `site_113` Shadipur, Delhi | primary | PM10 | 2009-01 → 2025-09 |
| `site_115` NSIT Dwarka, Delhi | same-city backup | PM2.5 | full available span |
| `site_114` IHBAS, Dilshad Garden | same-city backup, low-pollution contrast | PM2.5 | full available span |
| `site_272` Kendriya Vidyalaya, Lucknow | cross-city | PM2.5 | full available span |
| `site_276` Nehru Nagar, Kanpur | cross-city | PM2.5 | full available span |

**Why PM10 for the primary only:** P3's EDA asks how PM2.5 relates to PM10 and other
pollutants. PM10 is the single most informative second pollutant, and one station is enough to
answer it. Adding more pollutants multiplies the request count for no methodological gain.

**Why `site_272` and not `site_297`:** `site_272` has denser 2024 coverage (362 usable days,
89 winter days vs 353/82). If the coverage audit says otherwise, say so — the audit decides.

### 3.2 Rules that are not optional

1. **One station per request.** `station=a,b,c` returns HTTP 200 with **zero rows**. A
   multi-station request looks like success and yields nothing.
2. **One parameter per request.** This is the constraint that actually bites: PM2.5 **and**
   PM10 for one station-year is ~17,000 rows, which exceeds the 10,000-row cap. The API
   answers HTTP 200 with `x-truncated: true`. Chunk by month *and* by parameter.
3. **Every response goes through both guards**, before anything is written:
   `io.assert_not_truncated(response)` and `io.assert_rows(response, expected_min=1)`.
4. **Assert equality, not just a minimum.** Compare the number of rows *parsed from the body*
   with the `x-row-count` header. A mismatch is a silent data-loss event and must raise.
5. **Record the expected hours per chunk** (28/29/30/31 days × 24) so the manifest shows
   coverage per month, not just a count.
6. **A missing month is a fact, not an error.** The station genuinely has no data for
   January–March 2025. Record it as zero rows with a reason, and continue. Never fabricate a
   row, never fail the whole run.
7. **Raw is exactly what the API sent.** Keep the timestamp column as `collected_at`, still
   naive IST. Do **not** convert in the collector — the conversion belongs to P3's `clean.py`,
   which is already tested. But **assert** that every raw timestamp is naive before writing, so
   a future change to the source cannot slip past.
8. **Write one Parquet per (station, parameter, year, month)** to
   `data/raw/xkdr/<station>/<parameter>/<year>/<month>.parquet`. The raw layer is immutable —
   `io.write_parquet` already refuses to overwrite it.
9. **Resumable.** Skip a file that already exists. The owner may stop and restart the run.
10. **Politeness.** A small delay between requests, and a bounded retry with backoff on 429
    and 5xx. `io.request` already retries; use it rather than writing your own HTTP client.
11. **Never print or log the key.** `io.api_key()` handles it; do not read `.env` yourself.

### 3.3 The manifest

Write `data/raw/xkdr/manifest.json` (it is inside the git-ignored raw layer, so it is a local
working artefact; a cleaned copy goes to `reports/audit/` in §5.1). Per file, record:

- station id, parameter, year, month
- rows returned, rows parsed, `x-row-count`, `x-truncated`
- hours expected in the month, coverage fraction
- first and last timestamp in the chunk
- the exact endpoint and query parameters used
- the retrieval timestamp
- the SHA-256 checksum of the written Parquet file
- the unit string as returned by the API

### 3.4 Expected volume

About 1,400 monthly requests for PM2.5 across six stations over ~17 years, plus ~200 for PM10
on the primary — roughly **1,600 requests**, 15–30 minutes at a one-second politeness delay.
All of it is small: the full 16.7-year PM2.5 record for `site_113` is ~125,000 rows, which is
a couple of megabytes of Parquet. **This is not a big-data problem** — do not treat it as one,
and do not add chunking complexity the data does not need.

---

## 4. Workstream B — the weather collector

### 4.1 What to collect

For the grid cell in `config.weather.grid` (28.576, 77.187, elevation 214 m), the variables in
`config.weather.variables`, stored with **UTC** timestamps:

| Series | Source | Window | Purpose |
|---|---|---|---|
| `reanalysis` | `archive-api.open-meteo.com/v1/archive` | 2009-01 → 2025-08 | **W1** (weather at or before the origin) and **W3** (future reanalysis — the oracle) |
| `forecast_model` | `historical-forecast-api.open-meteo.com/v1/forecast` with `models=gfs_seamless` | 2023-01 → 2025-08 | the **W2** candidate series |

**Never use the default `best_match` for anything except the §5.3 provenance proof.** It is
reanalysis. If a code path can request it without an explicit `models=`, that path is a bug.

### 4.2 Rules

1. **UTC timestamps**, converted with `io.to_utc` or by requesting `timezone=UTC` from the API
   and asserting the result is tz-aware. Pick one and be consistent.
2. **Chunk by year** (`config.weather.request_chunk_days` is 366 — confirm it against the
   API's behaviour and change the config if yearly chunks fail).
3. **Assert non-null.** A request that returns 48 hours of nulls is a silent failure mode we
   already found in this data source. Assert that the variables you asked for are non-null,
   and record the non-null count per chunk.
4. **Same manifest discipline as Workstream A**: endpoint, parameters, retrieval timestamp,
   checksum, non-null counts, grid cell.
5. **Respect the limits**: 10,000 requests/day, 5,000/hour, 600/minute. This phase needs a few
   dozen requests. Record the total count.

---

## 5. Workstream C — the audits (the important part)

Create `src/airquality/audit_air.py`, `src/airquality/audit_weather_tiers.py` and
`src/airquality/audit_stability.py`. These are **project source, not scratch** — they ship in
the repository, they are committed, and they are the reproducible evidence for every claim the
project makes. The `_probe/` folder is git-ignored scratch and is the wrong home for this.

Outputs go to `reports/audit/` as Markdown tables and small CSVs, and are **committed**. They
are small.

### 5.1 `reports/audit/air_coverage.md` — the coverage audit

For every station and parameter collected, for **every year** of the record (not just 2024 —
the P0 audit only covered 2024, which is why the January–March 2025 hole was a surprise):

- row count, hours expected, coverage %
- number of days with ≥18 valid hours
- winter (DJF) days with ≥18 valid hours
- longest gap in hours
- duplicate timestamps; non-monotonic timestamps
- unit consistency (all values µg/m³?)
- value range, count of negative values
- **stuck-sensor detection**: longest run of consecutive identical values (a sensor reporting
  the same number for days is broken, not stable)
- first and last timestamp, and the span of the record

Then a **station comparison table** — the corrected P0 table, regenerated: station name,
city, record span, rows, coverage %, median, p95. **Station names must be read from
`/v1/stations` (or the station metadata), never typed by hand.** The P0 probe table got six of
its ten labels wrong; that is exactly the failure mode to design out.

### 5.2 `reports/audit/station_stability.md` — is one station really one station?

`site_113` carries a single coordinate pair for its whole 16.7-year record in the source
metadata. If Shadipur was relocated, re-instrumented or renamed mid-record, the record is not
homogeneous and every downstream claim is affected. Check and report:

1. **Name and source stability** from the bulk Parquet. The monthly Parquet files carry
   `station_name`, `state_name`, `city_name` and `source` per row, and your personal key can
   download them for every year. Download the **January** file for a sample of years
   (2009, 2013, 2017, 2021, 2025 — about 38 MB total) and check that `site_113` appears with
   the same name and source in each. Use DuckDB to read them; do not load them into pandas.
2. **Presence across the record** from the local Vonter hourly file
   (`_probe/cpcb-aqi.csv.gz`, through 2023-12-31): does the station appear in every year, and
   does its name change?
3. **Metadata consistency**: `first_seen` / `last_seen` in `/v1/stations` versus the actual
   first and last timestamps you collected.

**Conclusion required:** is `site_113` a single, homogeneous station over 2009–2025? If not,
which years must be flagged or dropped. State it plainly, with the evidence.

### 5.3 `reports/audit/weather_tiers.md` — the provenance proof

This report is the methodological centrepiece of the project. It must contain, with numbers:

**(a) The default model is reanalysis.** For at least three dates spread across the W2 window,
fetch `historical-forecast-api` with the default `best_match` and with the
`archive-api` reanalysis, and compare hourly. Report how many of the hourly rows are
**identical** (the supervisor measured 744/744 over a full month) and the mean absolute
difference for each variable.

**(b) The explicit model is not.** Same comparison with `models=gfs_seamless`. Report the
identical-row count and the mean absolute difference for temperature, wind speed, humidity and
precipitation. The supervisor measured 0/744 identical with mean |ΔT| between 1.6 °C and
4.6 °C depending on the month.

**(c) The Previous Runs API does not add lead-time information.** With
`models=gfs_seamless`, request lead times 0, 6, 12, 24, 48 and 72 h for the same valid times
and show that the values are **identical**. Also show that `previous-runs` returns the same
series as `historical-forecast` for the same model.

**(d) The effective lead of the stitched series — the measurement.** This is the part the
supervisor wrote, and it works. Reproduce it:

- The `single-runs-api` archives genuine per-run forecasts, but only from about **2026-04-02**.
  Fetch the runs `gfs_seamless` initialised at `T-72h, T-66h, … T+72h` in 6-hourly steps,
  where `T` is any 2026 timestamp with data (the supervisor used `T = 2026-05-01T00:00Z`).
  Each run returns 168 valid hours from its initialisation time.
- Fetch the **stitched** `historical-forecast-api` series with `models=gfs_seamless` for the
  same valid times.
- For each valid time `u`, find which run's value the stitched series equals, and compute the
  lead `L = u − (that run's initialisation time)`.
- Report the **distribution of L**. The supervisor's measurement: leads 0, 1, 2, 3, 4 and 5 h
  occur equally often (once per 6-hourly cycle), i.e. **the stitched series uses the first six
  hours of each run**.
- Expect roughly 80–90 % of hours to match exactly. Hours that match no run are themselves a
  finding — report them and say what you think they are (a blend, or a second model).

**(e) The consequence, stated as a rule.** A forecast issued at origin `t` had the W2 value
for `t+h` available only if `h ≤ L`, i.e. **only for horizons 1–5 h**. For horizons 6–24 h the
value was produced by a run initialised *after* `t`.

**(f) The honest conclusion.** A deployable W2 tier — archived forecasts genuinely available
at the origin — is **not constructible** from free sources for this region and period. State
that plainly. It is a finding, not a failure, and it is worth more than a number that looks
better than the truth.

### 5.4 `reports/audit/weather_tier_plan.md` — how the ablation will be reported

Turn §5.3 into a specification the P5/P6 work can execute, with the supervisor's sign-off
before it is used. Propose, and justify:

- **W0** — pollution history only. Deployable. Full horizon 1–24 h. Full record.
- **W1** — observed/reanalysis weather at or before `t`. Deployable. Full horizon. Full record.
- **W2** — the explicit-model forecast series. **Two framings, both reported:**
  - *deployable subset*: W2 features used only for horizons `h ≤ 5`; W0/W1 for `h > 5`;
  - *diagnostic*: W2 used for all 24 horizons, explicitly labelled as containing look-ahead
    beyond `h = 5`, reported **next to** W3 and never presented as deployable.
- **W3** — future reanalysis. **Oracle.** Reported once, clearly labelled, never deployed.

State which framing answers the central question, and which is the headline.

### 5.5 One bounded investigation — a genuinely lead-time-correct source? *(optional, 30 minutes)*

Before accepting that W2 cannot be constructed, check one alternative: the **NOAA GFS archive
at NCEI**, which stores genuine forecast cycles with their initialisation times.

**Time-box it to 30 minutes and a documented decision.** The kill criterion: if it needs GRIB2
parsing beyond one well-known library, or a download above ~2 GB, **document the finding and
drop it**. Do not let it eat the phase. Whatever you conclude, record it in the decision log
with the reason — "we looked and here is why we did not use it" is worth more than silence.

---

## 6. Workstream D — cross-checks

Reported as **aggregate statistics only**. No OpenAQ-derived or Vonter-derived value is ever
committed (ODbL share-alike; per-location OpenAQ licences). Numbers in a table and a figure are
fine; a redistributed table is not.

1. **XKDR vs Vonter** (the stronger check — an independent re-derivation of the same CPCB
   feed). Use the local `_probe/cpcb-aqi.csv.gz` hourly AQI file. Note it is an **AQI** series,
   not a concentration series, so convert or compare carefully and say exactly what you
   compared. Report the number of paired hours, the agreement in rank, and any systematic
   offset.
2. **XKDR vs OpenAQ.** The owner has an OpenAQ key configured. Match OpenAQ locations to CPCB
   stations by name and city, take the overlapping period, and report the median absolute
   difference and the number of paired hours. Expect few matched stations and a short overlap —
   **report that honestly**, including a match rate of zero if that is the outcome. A null
   result reported properly is still a result.
3. **CPCB's own published monthly tables** *(optional, time-boxed)*. CPCB publishes monthly
   PM2.5 tables including Delhi stations (IHBAS, ITO, NSIT). Comparing our derived 24-hour
   means against CPCB's own published numbers is the strongest external check available and
   needs no key. Time-box it; if the numbers are not machine-locatable quickly, document that
   and move on.

---

## 7. Constraints

1. **Do not run any Git command.** No add, commit, push, checkout, stash, branch or tag. The
   owner handles all Git. End with the commit command for the owner.
2. **Do not push, tag or deploy.** Do not create a remote.
3. **Never print, log or copy the API key values.** `io.api_key()` handles both keys.
4. **Do not commit anything under `data/raw/`, `data/interim/` or `data/processed/`.** They
   are git-ignored. `reports/audit/` **is** committed — that is where the evidence lives.
5. **Do not touch the final test set.** The test window is 2024-09-01 → 2025-08-31. Collecting
   it is fine; **loading it into a training or evaluation pipeline is not**. This phase
   collects data only. Do not build features, splits or models.
6. **Do not modify `configs/config.yaml`'s existing values** unless a value is provably wrong;
   if it is, change it and log the change with the evidence. Add new keys as needed.
7. **Do not re-run `_probe/extract_station_pm25.py`.** It is slow and broken. Do not modify
   anything in `_probe/` except appending a note if you must.
8. **Do not add dependencies** beyond what is already pinned, except `lightgbm`/`xgboost` if
   you decide P5 needs them — and that is a P5 decision, not P2's. Every new dependency needs a
   decision-log entry.
9. **Do not change `src/airquality/io.py`'s guard behaviour or `config.py`'s loading.** They
   are reviewed and tested. If a guard is genuinely wrong, say so in your report instead of
   changing it silently.
10. **Write `docs/progress/P2_progress.md`** using the five-section convention, and update the
    index in `docs/progress/README.md`. The supervisor writes the verdict; you write what you
    built, what you verified and how, your deviations, and what remains unproven.
11. **Update `PROJECT_STATUS.md`**: status line, decision log (the W2 finding, the W2 plan, the
    source decision, any new dependencies), risk register (the W2 effective-lead risk now has
    a measured answer), experiment log (every probe and audit, including failures), and the
    execution log (commands and one-line outcomes). Append-only — never delete history.
12. **No co-author trailer** in the commit message. The owner has decided not to co-author
    anyone yet.

---

## 8. Testing requirements

The existing **55 tests must still pass**. Add tests for anything with logic:

- The collector's chunking produces the expected (station, parameter, year, month) list.
- The row-count equality assertion fires when `x-row-count` disagrees with the parsed body.
- The truncation guard fires on a response with `x-truncated: true`.
- The naive-timestamp assertion fires on a tz-aware input.
- The manifest records what it claims to record, and a checksum is verified on read-back.
- Resume logic: an existing file is skipped, not re-fetched or overwritten.
- The coverage audit computes coverage, longest gap and stuck-sensor runs correctly against a
  **synthetic** frame with a known answer (hand-computed, like the metric tests in the brief).

**No test may touch the network.** Mock the HTTP layer, as `tests/test_io.py` already does with
`FakeResponse`.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
```

---

## 9. Acceptance criteria

**A — air collector**
1. `data/raw/xkdr/` contains one Parquet per (station, parameter, year, month) for the six
   station/parameter combinations in §3.1.
2. The manifest records every file with rows, checksum, coverage and the query used.
3. Every response passed both guards; **zero** silent truncations; the row-count equality
   assertion never fired (and the test proves it would have).
4. The primary station's record spans 2009-01 → 2025-09 with the January–March 2025 gap
   recorded as a fact.

**B — weather collector**
5. `data/raw/openmeteo/reanalysis/` covers 2009-01 → 2025-08; `…/forecast_model/` covers
   2023-01 → 2025-08, both with all six configured variables and non-null counts recorded.
6. No request anywhere uses the default `best_match` outside the provenance audit.

**C — audits**
7. `reports/audit/air_coverage.md` has a per-year table for every station/parameter, with all
   the measures in §5.1.
8. The station comparison table in that report is **regenerated from the API metadata**, and
   the six mislabelled rows from the P0 probe are gone.
9. `reports/audit/station_stability.md` states whether `site_113` is homogeneous over the
   record, with the evidence and any years to flag.
10. `reports/audit/weather_tiers.md` contains §5.3 (a)–(f), including the **measured effective
    lead** with its distribution, the 2026 run-by-run method, and the availability rule.
11. `reports/audit/weather_tier_plan.md` specifies how W0–W3 will be reported, with the
    supervisor's sign-off requested in your report before P5/P6 rely on it.
12. The NOAA GFS alternative was either checked or explicitly time-boxed out, with the reason
    in the decision log.

**D — cross-checks**
13. At least the Vonter cross-check is done and reported as aggregate statistics with the
    number of paired hours and the agreement measure. The OpenAQ and CPCB checks are done or
    explicitly deferred with a reason.

**Process**
14. `docs/progress/P2_progress.md` exists with the five sections; the index is updated.
15. `PROJECT_STATUS.md` has the new decision, risk, experiment and execution entries.
16. `pytest` passes with 0 failures and ≥ 55 tests; `ruff check .` is clean.
17. No key value, no raw data, no `.venv`, no `__pycache__`, no egg-info in the working tree.
18. **A Gate 1 summary** for the owner: what was collected, the key evidence, the station
    recommendation, the weather-tier conclusion, the open risks, and what happens next — one
    page, in your report and at the top of `docs/progress/P2_progress.md`.

---

## 10. Reporting requirements

1. **What was collected** — a table: station, parameter, span, files, rows, total size on
   disk, coverage %.
2. **Evidence per audit claim**, with the command that produced it.
3. **The measured effective lead**, with the distribution and the method, exactly as §5.3(d)
   specifies. If your measurement differs from the supervisor's, **report yours and say why** —
   do not adjust yours to match.
4. **The Gate 1 summary** (see §9.18).
5. **Anything that failed.** A failed audit, a missing station, an unreachable endpoint — all
   of it, with the output. A failure you report is useful; one you hide is fatal.
6. **Anything you decided that I did not specify**, and why.
7. **The commit command for the owner**, in PowerShell 5.1 form, with **no co-author trailer**:

   ```powershell
   $msg = @'
   feat: collect PM2.5 and weather data, add provenance and coverage audits

   Collects the full station record and the Open-Meteo series with truncation
   and row-count guards on every response, then proves the provenance of the
   weather tiers: the default model is reanalysis, and the explicit-model
   series has a measured 0-5 h effective lead, so a deployable archived-forecast
   tier is not constructible for this period.
   '@
   git add -A
   git commit -m $msg
   ```

**Never claim success without evidence.** If a test fails, say it fails and show the output.
A reported failure is useful; a falsely reported pass is worse than no report at all.

---

## 11. After P2

The next phase is **P3 — cleaning, validation report, DuckDB audit SQL and purposeful EDA**,
which turns the raw layer into a clean dataset with a validation report and answers the EDA
questions in the brief. A separate P3 prompt follows once P2 is accepted at Gate 1.
