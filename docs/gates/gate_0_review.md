# Gate 0 Review — Technical Supervisor's Independent Assessment

**Reviewer:** Technical Supervisor (independent of the implementation session that produced P0)
**Date:** 2026-11-21
**Subject:** P0 research plan for the Air Quality Forecasting project (PM2.5, India)
**Verdict:** **APPROVE WITH CONDITIONS** — see §8

---

## 0. What this review did, and its limits

Every technical claim in the P0 report was **re-derived from scratch** in this session rather
than accepted. The evidence below comes from live HTTP requests made on **2026-11-21** against
the real endpoints, plus direct inspection of the repository and of the `_probe/` artefacts.

**What was independently executed and verified:** the XKDR API (meta, parameters, stations,
measurements, file manifest, bulk parquet), the Open-Meteo archive / historical-forecast /
previous-runs / single-runs APIs, OpenAQ v2 and v3, the XKDR licence page, the Vonter licence
text held in `_probe/`, the CPCB NAAQS notification, the installed Python and every core
dependency version, and the Parquet schema (via DuckDB).

**What was NOT executed, and therefore remains unverified:** the Vonter 15-minute release zips
(large downloads, deliberately skipped), the CPCB CCR portal archives, OpenAQ with a real key,
and NASA FIRMS. Claims that depend on these are marked accordingly and none of them is
load-bearing for the Gate 0 decision.

**Repository state was read from `.git/` metadata files directly**, not by running `git`,
because the owner retains all Git operations.

### One environment change was made

`duckdb` was installed into the **global** Python interpreter
(`C:\Users\AETHER\AppData\Local\Python\pythoncore-3.15-64`) to inspect the Parquet schema.
It is a dependency the project needs anyway, but it is a global change the owner should know
about. To undo it:

```powershell
python -m pip uninstall duckdb
```

No project file, configuration file, or Git state was modified by this review. The two files
under `docs/gates/` are new and additive.

---

## 1. Executive project assessment

**What the project is.** A portfolio-grade system that forecasts hourly PM2.5 for one Indian
CPCB ground station over a 1–24 h horizon, built on a defensible chronological validation
framework, with a weather-tier ablation answering one central question: *how much of tomorrow's
PM2.5 can be predicted from pollution history alone, and what do weather forecasts add beyond
that?* It ends as a tested, CI-checked repository with a Streamlit app and an Architecture tab.

**Current verified state.** The repository contains **only** `AGENTS.md`, `CLAUDE.md`,
`PROJECT_STATUS.md`, `.gitignore` and `.github/copilot-instructions.md`, plus a git-ignored
`_probe/` scratch folder. There is **no** `src/`, `configs/`, `tests/`, `data/`, `docs/`,
`models/`, `notebooks/` or `app/`. Exactly **one** commit exists (`0310901`, "docs: add P0
research plan and project memory files"). P1 has not started. Nothing has been implemented,
so nothing can be broken — but nothing is proven either.

**Overall technical assessment.** The P0 plan is **substantially better than the brief it came
from**. The data-source reasoning (CC BY 4.0 over ODbL share-alike), the station choice made
from a real measurement audit rather than fame, the discovery that the pollution record stops
in September 2025, and the honesty about staleness are all genuine strengths and all hold up
under independent testing. The plan's *spine* — chronological splits, a purge gap, honest
baselines, a weather-tier ablation — is correct.

**The three most important concerns:**

1. **The weather tier W2, as designed, does not exist in the form the plan assumes.** The
   Open-Meteo Historical Forecast API's default model returns values **byte-identical to
   reanalysis** — so using it as "archived forecasts available at `t`" would silently turn W2
   into the W3 oracle and produce look-ahead leakage. This is the single highest-impact
   finding in this review and it sits directly under the project's central question.
2. **One factual error changes a Gate 0 decision.** The plan states the public demo key
   "works for 2024 only". That is false for the measurements API, and it is the premise on
   which P2 was declared blocked pending an API key. P2 is **not** blocked.
3. **The exceedance metric is specified against the wrong statistic.** The brief asks for
   exceedance of the "24-hour PM2.5 standard" evaluated *hourly*. A 24-hour standard cannot be
   evaluated on an instantaneous hourly value without biasing the event rate.

A secondary but real concern: the local evidence chain is broken. The numbers in
`PROJECT_STATUS.md` are **correct** (I reproduced all of them), but the `_probe/` artefacts
that are supposed to prove them are stale and partly mislabelled, so the repository as it
stands cannot regenerate its own evidence.

---

## 2. Repository and documentation audit

### Files and components inspected

| Path | Bytes | Status |
|---|---|---|
| `AGENTS.md` | 1,867 | Present, sound, 8 numbered rules + 6 project facts |
| `CLAUDE.md` | 44 | Present, correct one-liner |
| `.github/copilot-instructions.md` | 44 | Present, correct one-liner |
| `.gitignore` | 523 | Present. Correctly ignores `.env*` (with `!.env.example`), `_probe/`, `data/raw|interim|processed/`, `.venv/`, `models/*.joblib` |
| `PROJECT_STATUS.md` | 26,747 | Present, 262 lines, well structured |
| `_probe/` (12 files) | ~19 MB | Git-ignored scratch — scripts, JSON/CSV evidence, 17.9 MB stale `cpcb-aqi.csv.gz` |
| `.cloud-attachments/` | — | Chat attachment cache, ignored |
| `.freebuff/` | — | Tool metadata, ignored |

**Git state (read from `.git/` files, no Git commands run):** branch `main`, single commit
`0310901` by `Gurjot-Singh-01 <jotdoraha510@gmail.com>`, dated 2026-11-20. The commit message
is signed "Generated with Codebuff" — the previous implementation session used Codebuff, not
Freebuff. Not a defect, but worth recording so the owner knows which tool produced the plan.

### Existing architecture

Only the *planned* architecture exists, as ASCII art plus prose in `PROJECT_STATUS.md`: XKDR
and Open-Meteo → collectors → raw/interim Parquet → `validate.py` → `clean.py` → `features.py`
→ `splits.py` → `baselines.py`/`models.py`/`train.py` → `evaluate.py` → `intervals.py` →
Streamlit app. The leakage boundary is correctly identified as living in exactly one place
(the forecast-origin logic), and that is the right place for it.

### What is present and what is missing

**Present:** the plan, the data-source registry, the station audit, the decision/experiment/
execution logs, the risk register with kill criteria, and the questions for the owner.

**Missing (all of it is P1–P10 work, correctly not started):** every line of code, the
config file, the test suite, the CI workflow, the README, the LICENSE, the CHANGELOG,
`docs/data_sources.md`, `docs/data_dictionary.md`, `docs/model_card.md`,
`docs/evaluation_report.md`, the `docs/learning/` notes, and the `docs/architecture/` diagrams.

**Missing that P0 itself should have produced:**

- **No `README.md`.** Not fatal at P0, but the master prompt lists it as a root file and the
  repository currently has no entry point for a human visitor.
- **No `LICENSE`.** The master prompt specifies MIT for the code. The data licence is a
  separate matter and must not be conflated with it.
- **No `docs/data_sources.md`.** Decision 4 (committing a CC BY 4.0 sample) *requires* an
  attribution file to exist before any sample is committed. It should be created in P1, not P8.
- **No written attribution text.** The XKDR licence imposes a specific attribution
  requirement (see §5, Decision 4). It is not recorded anywhere in the repository. This must be
  captured in P1 before any data is committed.

### Inconsistencies between documentation and implementation

There is no implementation, so the inconsistencies are all *within* the documentation:

1. **`PROJECT_STATUS.md` line 10 and `_probe/README.md` both state the demo key "works for
   2024 only".** It does not. See §3.
2. **`PROJECT_STATUS.md` mislabels two stations** in the candidate table (see §3, claim 9).
3. **The `_probe/` evidence does not reproduce the `PROJECT_STATUS.md` tables.** The
   `xkdr_audit.py` script contains a *different* candidate list with hand-typed, mostly wrong
   station labels, and `xkdr_2024_coverage.json` is that older run's output. The status file's
   14-station table was produced by a later run whose script and artefact were never saved.
4. **`_probe/openmeteo_histforecast.json` is a 2021 sample**, so it does not evidence the
   2017 claim it is listed beside in the probe README.
5. **The plan never mentions the XKDR data disclaimer.** The source's own site states the data
   is published as received, is labelled *preliminary and not fully validated*, and **has not
   been validated by XKDR for regulatory, legal or health decisions**. For a public-health-
   adjacent project this belongs in the README, the model card and the app.

---

## 3. P0 verification report

| # | Freebuff's claim | Status | Evidence (this session, 2026-11-21) | Assessment |
|---|---|---|---|---|
| 1 | XKDR is the primary source: 196,521,834 rows, 558 stations, 15 parameters, 2009-01 → 2026-03 | **Verified** | Live `GET /v1/meta` → `measurements.rows=196521834`, `stations=558`, `parameters=15`, `first_month=2009-01`, `last_month=2026-03`, `exported_at=2026-09-30` | Exactly as claimed |
| 2 | PM2.5: 554 stations / 17,844,093 rows | **Verified** | Live `GET /v1/parameters` → `PM2.5: n_stations=554, n_rows=17844093` | Exactly as claimed |
| 3 | `collected_at` is **naive IST** and must be converted on ingest | **Verified** | `/v1/meta.timezone_note`: "collected_at is a naive timestamp in Indian Standard Time (UTC+05:30)". Bulk Parquet schema: `collected_at TIMESTAMP` (no tz), all strings length 19, no offset | Correct, and the mandatory cleaning step is real |
| 4 | "The public demo key works for **2024 only**" | **Incorrect** | Live, demo key, `site_113` PM2.5: 2023 → HTTP 200, 8,215 rows; 2024 → 8,501 rows; 2025 → 3,513 rows; 2026 → 0 rows (station has no data). The 403 message for bulk parquet says: *"The demo key can only read the station, parameter and manifest files and the **2024** month files."* | **Only the bulk-Parquet route is 2024-limited.** The measurements API serves every year. This is the premise on which P2 was declared blocked — it is false |
| 5 | Demo key is capped at 10,000 rows/query | **Verified** | Live: `site_113`, 2020-01-01→2021-12-31 → HTTP 200, exactly 10,001 lines, headers `x-row-count: 10000`, `x-truncated: true` | Real, but **truncates silently** — must be asserted on in the collector |
| 6 | Demo key can read 2024 bulk Parquet | **Verified** | Live `GET /v1/files/v1/measurements/year=2024/month=01/data.parquet` → HTTP 200, 7,674,743 bytes, magic `PAR1`; DuckDB: 4,002,852 rows, 511 stations, 14 parameters, 7.6 MB/month (~92 MB for 2024) | Confirmed. One month ≈ 7.6 MB — cheap |
| 7 | Non-2024 bulk Parquet needs an own key | **Verified** | Live `GET .../year=2019/month=01/data.parquet` → HTTP 403, `error: demo_key` | Confirmed |
| 8 | The 14-station 2024 coverage table | **Verified** | Re-ran the measurement for all 14 stations from the live API. **Every single cell reproduces exactly** — e.g. `site_113`: 8,501 rows / 354 days ≥18 h / 88 winter days / median 98.0 / p95 320.3; `site_276`: 8,623 / 355 / 90 / 41.5 / 120.8; `site_307`: 7,592 / 313 / 88 / 25.0 / 103.2 | The table is **accurate**. Its local evidence file is not — see §2 |
| 9 | `site_5964` = "Worli, Mumbai – MPCB", record "2017+"; `site_5678` = "Silk Board, Bengaluru – KSPCB", record "2017+" | **Incorrect** | `xkdr_stations.json`: `site_5964` = **"Ghatkopar, Mumbai - BMC"**, `first_seen` **2023-11-14**; `site_5678` = **"RVCE-Mailasandra, Bengaluru - KSPCB"**, `first_seen` **2022-12-14**. The other 12 station names are correct | Two mislabelled stations with wrong record spans. They are not the primary and do not block Gate 1, but must be corrected before the table is cited anywhere |
| 10 | `site_113` = Shadipur, Delhi - CPCB, 2009-01-01 → 2025-09-01, 16.7 y | **Verified** | `xkdr_stations.json`: name, city Delhi, `first_seen=2009-01-01`, `last_seen=2025-09-01`, `n_rows=1,270,865` | Correct |
| 11 | Seasonal sanity check: 2024 monthly medians Jan 205.1 … Nov 242.6, Jul 30.6 | **Verified** | Recomputed from the live 2024 pull for `site_113`. All 12 months match to 0.1 µg/m³ (Jan 205.1, Feb 94.9, Mar 93.7, Apr 100.8, May 129.2, Jun 107.8, Jul 30.6, Aug 43.9, Sep 48.0, Oct 85.7, Nov 242.6, Dec 155.3) | The signal is real; parsing is correct |
| 12 | Hourly coverage justifies hourly forecasting (no daily fallback) | **Verified** | Every candidate station has 274–363 usable days of 366 and 62–91 winter days; `site_113` 354/366 and 88 winter days | Kill criterion does not trigger. Hourly stands |
| 13 | Open-Meteo archive (W1) has data back to 1940 | **Verified** | Live: 1940, 1979 and 1990 all HTTP 200 with `temperature_2m, relative_humidity_2m, wind_speed_10m, wind_direction_10m, precipitation, pressure_msl` | Ample history for a full-season test set |
| 14 | Open-Meteo Historical Forecast (W2) has real data from **2017** | **Verified numerically, but misleading in substance** | Live: 2014/2015 → HTTP 400 (range starts 2016-01-01); **2016 → HTTP 200 but 0/48 non-null**; 2017, 2018, 2021 → 48/48 non-null | The numbers are right. But see claim 15 — the 2017+ series is *reanalysis*, not forecast |
| 15 | W2 = "archived forecasts genuinely available at `t`", deployable, trainable on archived forecasts | **Incorrect as specified** | Live: `historical-forecast-api` **default (`best_match`)** vs `archive-api` → **identical 744/744 rows** across a full month (2024-01) for T/WS/RH/precip; identical 24/24 on 2025-10-20; identical 720/720 on 2021-06. `previous-runs-api` (`past_days=800`) → also **identical 24/24** to reanalysis. `single-runs-api` has runs **only from ~2026-04-02**. Genuine forecast series exist **only with an explicit `models=`**: `gfs_seamless` → 0/744 identical, mean \|ΔT\| ≈ 3.2–4.6 °C; `ecmwf_ifs04` → 0/744 identical, mean \|ΔT\| ≈ 0.9 °C | **The default W2 source is an oracle.** Using it as designed is look-ahead leakage. Also `lead_time` on `previous-runs-api` does **not** change values (0/6/12/24 h all identical), so it cannot give lead-time-correct forecasts either. See §4 for the corrected design |
| 16 | OpenAQ v3 → 401 without a key; v1/v2 → 410 | **Verified** | Live: v3 `{"message":"Unauthorized. A valid API key must be provided in the X-API-Key header."}`; v2 `{"message":"Gone. Version 1 and Version 2 API endpoints are retired..."}` | Correct; the source stays a cross-check option at most |
| 17 | data.gov.in is real-time only, not an archive | **Partially verified** | Live with the sample key I had → HTTP 403 `{"error":"Key not authorised"}`. The endpoint's shape is a current-reading feed | The conclusion (unusable as training data) is sound; the specific "sample public key works" statement could not be reproduced |
| 18 | Vonter archive is **ODbL-1.0, share-alike**, with some CPCB copyright | **Verified** | `_probe/vonter_README.md` (a copy of the repo README): "Open Database License: http://opendatacommons.org/licenses/odbl/1.0/ ... If you publicly use any adapted version ... you must also offer that adapted database under the ODbL" | Correct. The reasoning for not making it primary is sound |
| 19 | Vonter schema: 29 columns incl. station-level AT, RH, WS, WD, RF, SR, BP; 15-minute data; UTC timestamps | **Verified (from local copy)** | `_probe/vonter_DATA.md` data dictionary lists all 29 variables with those met columns and states "Timestamp ... in UTC (15-minute interval data)" | Holds. The W1 ablation using on-site met is genuinely possible |
| 20 | XKDR licence = CC BY 4.0 | **Verified** | Live `https://airquality.xkdr.org/`: "The compilation is released under Creative Commons Attribution 4.0: use it for anything, including commercial work, and credit India Air Quality Database, XKDR Forum together with the sources, the Central Pollution Control Board's Continuous Ambient Air Quality Monitoring network and the US Department of State via AirNow." Citation format: "XKDR Forum (2026). India Air Quality Database. https://airquality.xkdr.org" | Correct — **and** it carries an explicit attribution obligation the project has not yet recorded |
| 21 | XKDR data carries no warranty and is not validated for health decisions | **New finding (not in the plan)** | Same page: "No warranty. The data is provided as is ... published as received from the monitoring networks, which themselves label readings preliminary and not fully validated, and it has not been validated by XKDR for regulatory, legal or health decisions." | Must reach the README, the model card and the app |
| 22 | Exceedance threshold = 60 µg/m³ (India NAAQS, 24-h PM2.5) | **Verified** | CPCB NAAQS notification, 18 Nov 2009 (No. B-29016/20/90/PCI-L): PM2.5 annual 40 µg/m³, **24 hours 60 µg/m³**; PM10 24 h 100; SO2 24 h 80; NO2 24 h 80. Cross-confirmed in CPCB's own monthly Delhi station tables | The number is right. The *application* of it is wrong — see §4 |
| 23 | Python 3.15.2; cp315 wheels for the whole stack (pandas 3.1.1, pyarrow 26.0.1, lightgbm 4.7.0, streamlit 1.67.0) | **Verified** | Live `python --version` → 3.15.2. `pip index versions` → pandas 3.1.1, pyarrow 26.0.1, numpy 2.5.5, scikit-learn 1.9.1, lightgbm 4.7.0, streamlit 1.67.0, duckdb 2.0.1, joblib 1.6.0, plotly 7.1.0, matplotlib 3.11.2, pytest 9.2.0, ruff 0.17.6 | Every version matches the claim exactly. No wheel risk |
| 24 | P0 is complete and committed | **Verified** | `.git/logs/HEAD`: one entry, `0310901`, "docs: add P0 research plan and project memory files" | Committed. (Note: commit message is signed "Generated with Codebuff") |
| 25 | The `_probe/` artefacts evidence the P0 tables | **Incorrect** | `_probe/xkdr_audit.py` hardcodes a *different* candidate list with wrong labels: `site_108`→"Anand Vihar" (actually **Aya Nagar, Delhi - IMD**), `site_5964`→"Worli, Mumbai" (actually **Ghatkopar, Mumbai - BMC**), `site_5678`→"Silk Board, Bengaluru" (actually **RVCE-Mailasandra**), `site_5464`→"Shastripuram, Agra" (actually **Manoharpur, Agra**), `site_5363`→"Velachery, Chennai" (actually **Perungudi**), `site_5604`→"Zoo Park, Hyderabad" (actually **Kokapet**), `site_1405`→"Talkatora, Lucknow" (actually **Nishant Ganj Lucknow**, record ends 2019-08). `site_113` does not appear in the script at all | The **numbers** in `PROJECT_STATUS.md` are correct (claim 8), but the repository cannot regenerate its own evidence. Anyone re-running `_probe/xkdr_audit.py` gets a different, partly mislabelled table |

---

## 4. Technical and data-science assessment

### 4.1 Data engineering

**Sound:** Parquet + DuckDB + downcast dtypes is exactly right for 8 GB / no GPU. Chunked
month-sized fetches are right. The naive-IST → UTC conversion is correctly identified as
mandatory and testable, and I confirmed the source really is naive IST. Keeping `data/raw/`
immutable and git-ignored is right.

**Issues to fix in P1–P2:**

- **Silent truncation is the top data-integrity risk.** The API returns HTTP 200 with
  `x-truncated: true` at 10,000 rows. A collector that only checks the status code will
  silently write a truncated year that looks complete. The collector **must** read
  `x-truncated` / `x-row-count` and fail loudly, and must chunk below the cap.
- **Silent empty results are the second risk.** A multi-station query
  (`station=site_113,site_114,site_115`) returns **HTTP 200 with 0 rows** — no error. A
  collector that loops over stations must validate the expected row count, not just the
  status code.
- **The naive-IST conversion needs a second guard.** Because the source has no timezone, a
  naive `.tz_localize` is a silent correctness landmine. Convert with an explicit
  `Asia/Kolkata` → `UTC` and **assert** the round-trip on a sample.
- **Station identity needs a stability check.** `xkdr_stations.json` carries one coordinate
  pair per station for the whole record. If a station was relocated mid-record, its whole
  history is mislabelled. Shadipur, Anand Vihar and ITO have all been relocated at some
  point in the real world. The P2 audit must check for this (the Vonter archive's station
  naming by authority helps) before a 16-year single-station record is treated as homogeneous.

### 4.2 The weather tiers — the central technical issue

The brief's tier table is right and the plan adopts it. The problem is that **the data
available for W2 is not what the plan assumed**, and the plan does not yet know it.

**What I established empirically:**

| Source | Series | Relationship to reanalysis | Usable as W2? |
|---|---|---|---|
| `archive-api` (W1/W3) | ERA5 / IFS analysis | is the reanalysis | W3 oracle — yes, as the oracle |
| `historical-forecast-api`, **default `best_match`** | stitched runs | **byte-identical to reanalysis** (744/744 rows, 3 months, 4 variables) | **No — it is the oracle in disguise** |
| `previous-runs-api` (`past_days`) | previous runs | **byte-identical to reanalysis** (24/24) | **No** |
| `previous-runs-api` with `lead_time=` | 0/6/12/24/48 h | **identical across all lead times** | **No — `lead_time` does not differentiate** |
| `single-runs-api` | true per-run forecasts | genuinely a forecast | **No — runs only archived from ~2026-04-02** |
| `historical-forecast-api` with **explicit `models=`** | stitched forecast-model output | **0/744 identical**, mean \|ΔT\| 3.2–4.6 °C (gfs_seamless), 0.9 °C (ecmwf_ifs04) | **Yes, with caveats** |

**Why the default collapses onto reanalysis.** Open-Meteo's Historical Forecast API stitches
"the first hours of each successive model run" into a continuous series, and its default
`best_match` resolution for the archive period lands on the same analysis product the archive
API serves. The forecast *archive* for named models is much shallower than the *analysis*
archive: `gfs_seamless` and `ecmwf_ifs04` return **all-null before ~2023** (verified for 2017,
2019, 2021) even though the default model returns full values for those years.

**Therefore the corrected W2 design is:**

- **W2 must be built from an explicit model** — `gfs_seamless` primary (all five variables
  non-null from 2023), `ecmwf_ifs04` secondary (T/WS/precip/pressure from 2023, RH only from
  ~2025). Never the default.
- **The W2 window is 2023-01 → 2025-08** (before the test set), with the test window
  2024-09 → 2025-08 fully inside it. That is ~20 months of pre-test W2, not the 8+ years the
  plan assumed.
- **A second caveat must be disclosed.** Because the series is stitched from "each run's first
  hours", the value valid at `t+h` comes from a run initialised *near* `t+h`, not at `t`. The
  effective lead is roughly 0–6 h, so for horizons beyond about 6 h the W2 feature was **not
  strictly available at the forecast origin `t`**. This is a genuine, unavoidable limitation
  of the only free archived-forecast source that covers the period.
- **The mitigation is elegant and cheap:** the `single-runs-api` *does* archive true runs from
  2026-04 onward. So the stitching assumption can be **measured directly** on 2026 data — pick
  an origin `t` in 2026, fetch the run initialised at or before `t`, and compare its lead-`h`
  values against the historical-forecast series at the same valid times. That pins the
  effective lead down empirically, and it is the kind of methodological verification that
  makes the project defensible in an interview. It needs no PM2.5 data, only weather.
- **Consequence for the ablation.** Report W0/W1 over the full record, and report
  W2/W3 as a **second, explicitly windowed ablation** over 2023-01 → 2025-08, labelled with
  its shorter window, its explicit-model basis and its effective-lead caveat. The risk
  register's kill criterion #3 ("if the 2017+ overlap is under 4 years … restrict to W0/W1")
  effectively triggers — but for a different and better-understood reason than the plan
  assumed, and the correct response is to window and label, not to delete the tier.

**Free of charge:** the explicit-model W2 series is the *only* free archived forecast that
covers the test period, and it is genuinely different from reanalysis — which is exactly what
makes the W2-vs-W3 comparison informative rather than circular.

### 4.3 Target, horizons and metrics

**Correct:** hourly target, 1–24 h horizons, direct per-horizon vs stacked vs recursive
benchmark, MAE/RMSE/bias/skill-vs-persistence/MASE, no MAPE, event metrics by horizon, and
errors broken down by horizon, season and pollution tier. Purge gap ≥ max_lag + 24 h. Frozen
test set. All good.

**The exceedance metric is wrong as specified.** The brief asks for "exceedance of the current
national 24-hour PM2.5 standard (verify the number) with precision, recall and F1 by horizon",
and the number is indeed 60 µg/m³ — but NAAQS defines that on a **24-hour average**. Evaluating
`PM2.5(t+h) > 60` on an *hourly* value is not an exceedance of the standard; it is an
instantaneous threshold that fires far more often (at Shadipur the hourly median alone is
98 µg/m³ and p95 is 320 µg/m³). The fix:

- **Primary event target:** the 24-hour rolling (or calendar-day) mean of PM2.5 exceeding
  60 µg/m³ — the actual standard, and what a public-health reader would expect.
- **Secondary:** the instantaneous hourly value above 60 µg/m³, reported separately, labelled
  "instantaneous", and explicitly **not** described as a NAAQS exceedance.
- Event *precision/recall/F1* are then computed on the 24-hour-mean target, per horizon, with
  the horizon offset handled explicitly (a 24-hour mean is itself a 24-hour window, so the
  label for horizon `h` is the mean over `[t+h, t+h+23]`).

**One more correction on the test window.** The plan says the final test set is "the most
recent 12 months of the station record (≈2024-09 → 2025-09)". I pulled `site_113` for 2025:
the station has **no data at all for January, February and March 2025**, and only **24 rows**
in September 2025. The window is therefore **2024-09-01 → 2025-08-31** (exactly 12 complete
months, containing one full winter: Dec 2024, Jan 2025, Feb 2025). Training runs
2009-01-01 → 2024-08-31, about 15.7 years. The status file's "2025-09-01" boundary must be
written as an **exclusive** end, or the test set gains three empty months.

### 4.4 Software engineering

The planned structure is good and the simplifications are justified (one source of truth for
versions, `pathlib` throughout, no `setup.py`, logic in `src/` and thin notebooks). Two
additions are worth making in P1:

- **A `docs/learning/` note per phase is in the brief but is not costed in the 78-hour
  estimate.** It is also the single highest-leverage item for the stated goal ("be able to
  explain every part in an interview"). It should be budgeted explicitly, not left as
  goodwill.
- **`pyproject.toml` + `requirements.txt` as "one source of truth for versions, one for
  tooling"** is a little muddled — `requirements.txt` is itself a lock file, not a "tooling"
  file. Pick one: `pyproject.toml` declares ranges and `requirements.txt` is the **pinned**
  lock, with a comment saying so. State the relationship explicitly in P1 so nobody later
  wonders which one is authoritative.

### 4.5 Application and presentation

The honesty requirements (stale-data banner, "last observed" vs "live", forecasts-are-
estimates) are exactly right and are the part most portfolio projects get wrong. Three
additions:

- Carry the XKDR "preliminary, not fully validated, not validated for health decisions"
  disclaimer into the app's Data-and-limits page and the model card.
- The app must show the **effective lead time of the W2 tier** next to the W2 forecast
  (e.g. "weather inputs: archived forecast-model output, effective lead ≈ 0–6 h"), because the
  app's forecast horizon is 24 h and a reader would otherwise assume a genuine 24-h-ahead
  forecast.
- The central question's answer must be stated with its scope: the W2/W3 part of the answer
  applies to 2023+, not to the full record.

---

## 5. Gate 0 decision review

### Decision 1 — XKDR API key

**Decision.** Get a personal key, but do not let it block P1 or P2.

**Recommendation: get the key (2 minutes), start work immediately without waiting for it.**

**Reasoning and evidence.** The plan's premise — "the demo key works for 2024 only" — is
false for the measurements API. I pulled `site_113` PM2.5 with the demo key for 2023
(8,215 rows), 2024 (8,501) and 2025 (3,513). The 2024-only restriction applies to the
**bulk Parquet** route (`GET /v1/files/...`), whose 403 says so explicitly. For a single
station and a single pollutant, one year is ~8,784 rows, comfortably under the 10,000-row cap,
so the measurements API works for **every year of the record** using the demo key. Two
pollutants for one station need two annual queries each. The only things a personal key buys
are (a) bulk Parquet for all years (410 MB, ~7.6 MB per month) and (b) no row cap.

**Risks and trade-offs.** The demo key is a shared public credential on a vendor's front page;
it may be rate-limited or revoked without notice, which would make the pipeline
irreproducible for a third party. The project's own reproducibility goal argues for the
own key — but only for a *documented* reason, and the plan's stated reason was wrong.

**Approval required?** No, and it must not be a blocker. Getting it is still worthwhile.

**Your exact action** (this one *is* a human step — Cloudflare's check):

1. Open <https://airquality.xkdr.org/signup>, register with name + email, complete the
   Cloudflare human check.
2. Create the file `<project>\.env` with one line (do **not** paste the key into chat):

   ```
   XKDR_API_KEY=<your-key>
   ```

3. Confirm `C:\Users\AETHER\My Programs\Python Programs\My python programs\Personal\Projects\Air Quality Forecasting\.gitignore`
   contains `.env` and `!.env.example`. It already does — `.env` is ignored and
   `.env.example` is explicitly allowed in. Freebuff will create `.env.example` in P1 with
   `XKDR_API_KEY=` as a placeholder.

The collector should read `XKDR_API_KEY` from the environment and **fall back to the demo key
with a loud warning** if it is absent, so the project still runs for a reviewer who has not
registered.

### Decision 2 — OpenAQ API key

**Decision.** Do not obtain it. Classify as **optional**, and do not let it block anything.

**Reasoning.** OpenAQ's value here is an independent cross-check of the same CPCB feed.
Three things argue against spending the owner's time on it: per-location licence metadata
means some locations are not freely usable, OpenAQ location identifiers do not map cleanly to
CPCB `site_` identifiers, and the comparison would cover only a fraction of the record.

**A better cross-check is already free.** CPCB publishes monthly PM2.5 station tables that
include Delhi stations (IHBAS, ITO, DTU, Sirifort, NSIT) with the NAAQS 60 µg/m³ reference
stated explicitly. Comparing our derived 24-hour means for `site_113`/`site_114`/`site_117`/
`site_115` against CPCB's own published monthly values is a **stronger** validation than
OpenAQ: it is the authority's own number, not a third party's re-derivation, it needs no key,
and it is citable in a portfolio. Vonter remains the second independent check (already
downloaded, stays git-ignored, ODbL share-alike).

**If you still want OpenAQ:** register at <https://explore.openaq.org/register> and put the key
in `.env` as `OPENAQ_API_KEY`. But it is a P3 stretch item, not a Gate 0 or P2 blocker.

### Decision 3 — Station selection

**Decision.** Accept Shadipur (`site_113`) as the primary station. Use the backups for
**generalisation testing**, not for fallback and not as extra training data. Correct the two
mislabelled rows. Add three conditions before Gate 1 sign-off.

**Reasoning.** The audit is sound and I reproduced all 14 rows exactly. Shadipur has the
longest record, the densest coverage, complete winter coverage and the strongest exceedance
signal (p95 320 µg/m³ against a 60 µg/m³ standard), which keeps the event metrics from being
degenerate. IHBAS (`site_114`) is a useful low-pollution contrast (2024 median 62.8 vs 98.0).
NSIT Dwarka (`site_115`) is the closest like-for-like alternative.

**The brief is right to warn that fallback, separate evaluation and training are not
interchangeable.** Concretely:

- **Training + final evaluation:** `site_113` only.
- **Same-city generalisation (train on 113 → test on 115/114):** a genuine, publishable
  result. It tests whether the model learned Delhi-shaping dynamics or one sensor's quirks.
- **Cross-city transfer (train on 113 → test on Lucknow `site_272` / Kanpur `site_276`):**
  meaningful *only* as a transfer test, never as training data — Delhi winter chemistry is
  not Lucknow winter chemistry, and mixing them would blur exactly the question the project
  asks. `site_272` (362 usable days, 89 winter days) is the better of the two Lucknow
  candidates; `site_297` has only 82 winter days.
- **Fallback:** `site_115` is the fallback *only* in the sense of "if `site_113` fails a
  coverage re-check in P2". It is not a runtime fallback in the app.
- **Not for training:** none of the above. If cross-station training is ever attempted, it
  needs its own experiment with station as a feature and its own write-up. Out of scope now.

**Conditions to satisfy before Gate 1 is finalised:**

1. **Full-record coverage for `site_113`, year by year** — not just 2024. The 2024 audit is
   strong; the 16-year record's weak years must be known before they become a training-set
   surprise. (I already confirmed 2025 has a 3-month hole; other years need the same check.)
2. **Station-location stability** — confirm `site_113` was not relocated or re-instrumented
   mid-record. If it was, the record must be split or the affected years flagged.
3. **Correct the audit table** — `site_5964` is *Ghatkopar, Mumbai – BMC* (from 2023-11-14)
   and `site_5678` is *RVCE-Mailasandra, Bengaluru – KSPCB* (from 2022-12-14); neither is
   "Worli" or "Silk Board", and neither has a "2017+" record. Their coverage numbers are
   correct; only the names and spans are wrong. The `site_113` monthly-median sanity check
   stands.

**Approval required?** Yes — Gate 1 is yours, and this is the substance of it. I recommend
approving `site_113` subject to the three conditions above.

### Decision 4 — Committing a sample dataset

**Decision.** **Yes, commit a small derived sample**, under the conditions below.

**Reasoning.** The licence permits it, and I read the actual text rather than trusting the
label: *"The compilation is released under Creative Commons Attribution 4.0: use it for
anything, including commercial work, and credit India Air Quality Database, XKDR Forum
together with the sources, the Central Pollution Control Board's Continuous Ambient Air
Quality Monitoring network and the US Department of State via AirNow."* The required citation
form is *"XKDR Forum (2026). India Air Quality Database. https://airquality.xkdr.org"*.

CC BY 4.0 permits redistribution and adaptation, including commercially, with attribution.
Redistributing a processed subset of the data with attribution is squarely within it.
**This is a licence-reading, not legal advice** — see the caveat below.

**Conditions for the sample:**

1. **Scope.** 2023–2024 hourly PM2.5 for `site_113` and `site_114` only, as Parquet, with
   float32 for the value column and a single timezone-aware UTC `timestamp` column. Target
   ≤ 5 MB. Rationale: enough for CI, tests and the app's History page; small enough not to
   bloat the repository.
2. **Attribution.** Create `docs/data_sources.md` **before** committing the sample, containing
   the XKDR citation above, the two upstream sources (CPCB CAAQMS, US Dept of State via
   AirNow), the retrieval date, the exact API endpoint and query parameters, and the
   transformations applied (IST → UTC, hourly aggregation, station filter). The README carries
   a short attribution block linking to it. The repository `LICENSE` stays **MIT for the
   code**, and the README states clearly that the data is **CC BY 4.0** and that data licences
   do not follow the code licence.
3. **Provenance sidecar.** Ship a JSON sidecar with the sample recording: source URL, endpoint,
   query parameters, retrieval timestamp, row count, and a **SHA-256 checksum** of the file.
   A committed sample with recorded provenance is auditable; an opaque binary is not.
4. **Prefer regeneration over a blob.** Where practical, ship the **script** that regenerates
   the sample plus the checksum, so a reviewer can verify it rather than trust it. The sample
   itself is still committed so CI and the app work with no key and no network.
5. **CI impact.** With the sample at ≤ 5 MB, `pytest` and `ruff` can run against real data in
   CI with no network and no secrets — which is what the brief requires. Add the sample path
   to `.gitignore` exceptions so it is *not* ignored, and keep `data/raw|interim|processed/`
   ignored.

**Legal uncertainty to flag explicitly (not advice):** XKDR's CC BY 4.0 grant covers *its
compilation*. The underlying CPCB data is © CPCB, and **CPCB's own terms of use have not been
verified** in this session — the project's own registry marks them UNVERIFIED. A reader
enabling OpenAQ/ODbL elsewhere flags the same pattern. Mitigation: keep the committed sample
small and clearly attributed, record that CPCB's terms are unverified, and note in
`docs/data_sources.md` that the sample is a redacted/aggregated derivative distributed under
the compilation's CC BY 4.0 grant. If the owner wants a firmer position before publishing,
that is a question for CPCB or a lawyer, not for me.

**Vonter-derived artefacts stay out of the repository.** ODbL share-alike is triggered by
public use of an adapted database; the project's plan to keep everything Vonter-derived
git-ignored is correct, and the cross-check results should be reported as **aggregate
statistics and a figure**, never as a redistributed Vonter-derived table.

---

## 6. Critical issues and risk register

| # | Issue | Priority | Impact | Mitigation / condition to reconsider |
|---|---|---|---|---|
| 1 | **W2 default model is byte-identical to reanalysis** → W2 becomes the W3 oracle; look-ahead leakage under the project's central question | **P0** | Invalidates the W2 tier and the headline ablation | Build W2 only from explicit `models=` (`gfs_seamless`, `ecmwf_ifs04`); add a P2 test asserting the W2 series differs from the archive; measure the stitched effective lead against `single-runs-api` on 2026 data; window W2/W3 to 2023-01 → 2025-08 and label it. **Reconsider W2 entirely if the explicit-model series also proves identical to reanalysis for any year used** |
| 2 | **"Demo key is 2024-only" is false** → P2 was declared blocked on a false premise | **P0** | Wasted owner action and a false blocker; the owner may think the project cannot start | Correct `PROJECT_STATUS.md` and `_probe/README.md`. Start P2 now. Owner should still register (for bulk Parquet and reproducibility), but it is not a blocker |
| 3 | **Exceedance metric applies a 24-hour standard to hourly values** | **P0** | The headline event metric overstates exceedance frequency; a reviewer who knows NAAQS will catch it | Primary target = 24-hour mean > 60 µg/m³; hourly version reported separately as "instantaneous", explicitly not a NAAQS exceedance |
| 4 | **Silent truncation at 10,000 rows** (`x-truncated: true`, HTTP 200) | **P1** | Silent, plausible-looking data loss across the whole record | Collector asserts `x-truncated == false` and checks row counts against expected hours; chunk below the cap |
| 5 | **Silent empty results** on unsupported query syntax (multi-station comma → HTTP 200, 0 rows) | **P1** | A whole station silently missing | Per-station queries only; assert non-zero and expected row counts; fail loudly |
| 6 | **Test window is 2024-09 → 2025-09, but the station has no Jan–Mar 2025 data and only 24 rows in Sep 2025** | **P1** | Three empty months in the final test set; a frozen test set that is partly empty | Define the test set as **2024-09-01 → 2025-08-31 inclusive** (12 complete months, one winter). Training = 2009-01-01 → 2024-08-31 |
| 7 | **XKDR "no warranty / preliminary / not validated for health decisions" disclaimer is absent from the plan** | **P1** | Credibility risk on a public-health-adjacent project | Carry into README, model card, app Data-and-limits page |
| 8 | **Local evidence chain broken** — `_probe/xkdr_audit.py` has a different candidate list with mostly wrong labels; `site_113` absent from it | **P1** | The repo cannot reproduce its own P0 table; a reviewer re-running the probe sees different numbers | Re-save the script that produced the 14-station table with **labels read from `xkdr_stations.json`, never hand-typed**; re-run and confirm it reproduces the status table |
| 9 | **Two stations mislabelled** in the audit table (`site_5964`, `site_5678`) with wrong record spans | **P2** | A wrong station in a portfolio table is an avoidable credibility hit | Correct names and spans; drop them from the candidate list (they are not needed) |
| 10 | **Station-location stability over 16 years unknown** | **P1** | A relocated station silently breaks the homogeneity assumption | P2 audit: check for relocation/re-instrumentation; split or flag affected years |
| 11 | **W2 window is 2023+, not 2017+** → risk register kill criterion #3 triggers | **P1** | The ablation cannot be run over the full record | Report W0/W1 over the full record; report W2/W3 as a windowed, labelled secondary ablation. Explicitly state the window in the README and model card |
| 12 | **78-hour estimate omits the learning notes, the weather-tier audit and a realistic P8/P9** | **P2** | Schedule slip late in the project, when it is hardest to recover | Re-budget to ≈ 95 h / ≈ 11 weeks (see §7) |
| 13 | **Data is ~14 months stale** (record ends 2025-09-01) | **P1** | A reviewer may mistake the app for a live service | Stale banner, "last observed" timestamp, demonstration framing; document the manual CPCB route for fresher data |
| 14 | **ODbL contamination** if Vonter-derived data is committed | **P1** | Licence infection of public artefacts | All committed artefacts derive from CC BY 4.0 XKDR; Vonter-derived data stays git-ignored; report Vonter cross-checks as aggregate statistics only |
| 15 | **No `README.md`, `LICENSE` or `docs/data_sources.md`** | **P2** | Nothing for a visitor to read; Decision 4 cannot be satisfied | Create in P1 (README stub + LICENSE + data_sources.md), fill in later |
| 16 | **8 GB / no GPU limits** | **P3** | Memory blow-ups, slow iteration | Parquet column pruning, downcast dtypes, DuckDB pushdown, benchmark on horizons 1/3/6/12/24 before all 24; if a fold needs > 4 GB, shrink the feature matrix before the model |
| 17 | **Archify installation risk** (P8) | **P3** | P8 blocker | Confirmed available: repo Apache-2.0, latest release v3.2.0, `ARCHIFY_UPDATE_CHECK_DISABLED=1`; fallback to hand-authored SVG/HTML diagrams |
| 18 | **Test-set contamination by habit** | **P2** | Invalidates the entire evaluation | Frozen split file + checksum, P7 run exactly once, no tuning after |
| 19 | **CPCB's own terms of use unverified** | **P2** | Legal uncertainty behind the CC BY 4.0 grant | Record explicitly as UNVERIFIED in `docs/data_sources.md`; keep the committed sample small; do not present it as legal advice |

---

## 7. Recommended implementation roadmap

### 7.1 On the 78-hour estimate

The phase structure is sound. The **effort estimate is too low**, because several items the
brief mandates were not costed. My re-estimate:

| Phase | Original | Revised | Why it changes |
|---|---|---|---|
| P1 Scaffold | 3 h | **4 h** | + `docs/data_sources.md` with the XKDR attribution text, README stub, LICENSE |
| P2 Collectors + audit | 7 h | **11 h** | + weather-tier provenance audit (the W2 finding), + station-stability check, + full-record per-year coverage, + truncation/emptiness guards |
| P3 Cleaning + EDA | 9 h | **10 h** | + explicit IST→UTC alignment test suite |
| P4 Splits/features/baselines | 11 h | **11 h** | — |
| P5 Features + benchmark | 13 h | **13 h** | — |
| P6 Improvement + uncertainty + W0–W3 ablation | 12 h | **17 h** | + the ablation is now four separate data pipelines over two windows, each needing its own train/serve check |
| P7 Final test | 3 h | **4 h** | + model card, checksum, one-shot discipline |
| P8 Streamlit app + Architecture | 9 h | **13 h** | Seven pages plus embedded Archify diagrams, light/dark and narrow-window checks |
| P9 Tests, CI, docs | 7 h | **10 h** | + `docs/learning/` notes per phase (6 files) and `interview_notes.md`, + secret scan |
| P10 Final report | 4 h | **4 h** | — |
| **Total** | **78 h** | **≈ 97 h** | **≈ 11 weeks at 9 h/week** |

Two deliberate de-scoping recommendations to protect the core: **drop the optional LSTM/CNN
extension** (it adds schedule risk and interview value is low relative to cost) and **make the
OpenAQ cross-check optional** in favour of the CPCB monthly-bulletin cross-check. Both are
additive if the schedule allows; neither should compete with P4–P6.

### 7.2 Phases, acceptance criteria and exit conditions

**P1 — Scaffold and environment** *(after P0 corrections)*
Deliverables: directory tree per the master prompt (with the four documented simplifications),
`pyproject.toml`, pinned `requirements.txt`, `.python-version`, `.gitignore` +
`.gitattributes`, `.env.example`, `configs/config.yaml` (all lags, windows, horizons, paths,
thresholds — no magic numbers in code), `src/airquality/` package skeleton with `config.py`,
`io.py`, `cli.py`, `python -m airquality <command>` CLI, `scripts/*.ps1`, empty-skeleton tests,
`.github/workflows/ci.yml`, plus `README.md` (stub), `LICENSE` (MIT, code only) and
`docs/data_sources.md` (XKDR attribution + citation + licence table).
**Acceptance:** `python -m venv .venv` succeeds; `pip install -r requirements.txt` resolves
on 3.15.2; `python -m airquality --help` runs; `pytest` passes on the empty skeleton; `ruff
check` clean; CI is green with no network and no secrets; `configs/config.yaml` loads and is
the only source of tunables.
**Exit:** all of the above demonstrated with pasted output, plus the P0 corrections applied to
`PROJECT_STATUS.md`.

**P2 — Collectors, audit, station selection → GATE 1**
Deliverables: `collect_air.py` (chunked, resumable, truncation-asserting, per-station only),
`collect_weather.py` (archive/reanalysis + explicit-model historical forecast), the
**weather-tier provenance audit** script and its report, the full-record per-year coverage
audit for `site_113` (+ backups), the station-stability check, the corrected 14-station table,
and `reports/` evidence.
**Acceptance:** the whole 2009→2025 record for `site_113` PM2.5 is present in
`data/raw/` with row counts matching the API; zero silent truncations; the W2 provenance
report shows the explicit-model series differing from reanalysis and states the measured
effective lead; the corrected audit table reproduces from a saved script.
**Exit:** owner approves source + station at Gate 1.

**P3 — Cleaning, validation report, DuckDB audit SQL, EDA**
Deliverables: `validate.py`, `clean.py`, `docs/validation_report.md`, the audit SQL in
`docs/`, and purposeful EDA figures with written findings.
**Acceptance:** every question in the brief has a figure and a written answer, each with a
pre-registered expectation compared against the result; duplicates and gaps are explicit;
implausible values are flagged not deleted; the maximum gap length is set from the audit and
documented; IST→UTC is asserted by test.
**Exit:** clean dataset + findings + validation report.

**P4 — Splits, features, evaluate, baselines, vertical slice → the checkpoint that matters**
Deliverables: `splits.py`, `features.py`, `evaluate.py`, `baselines.py`, the forecast-origin
module, and one CLI command from raw data to a 24-h baseline forecast plus a plot.
**Acceptance:** the leakage tests in the brief pass (mutating any value after `t` does not
change features at `t`; no training target period overlaps validation after the purge gap;
splits strictly ordered); the three baselines report MAE/RMSE/bias/skill/MASE at every
horizon; the exceedance metric uses the corrected 24-hour-mean definition; the vertical slice
runs end to end from raw data with one command.
**Exit:** a working system, not an assembly of parts.

**P5 — Features, horizon strategies, model benchmark**
Deliverables: the feature set, horizon strategies A/B/C, and the model benchmark (Ridge,
RandomForest, HistGradientBoosting, LightGBM, XGBoost) under identical validation with
training time and memory recorded.
**Acceptance:** all models compared on the same folds; raw vs log1p tested; errors always
reported in µg/m³; "why this model and not the others" answerable with numbers.
**Exit:** benchmark table + documented choice rationale.

**P6 — Tuning, importance, error analysis, intervals, W0–W3 ablation → GATE 2**
Deliverables: time-aware tuning, permutation importance, error analysis, split conformal
intervals with measured coverage, and the four-tier ablation.
**Acceptance:** the ablation reports W0/W1 over the full record and W2/W3 over the labelled
2023-01 → 2025-08 window, with the effective-lead caveat stated; coverage is measured, not
assumed; small model differences are quantified with a moving block bootstrap, or honestly
reported as not significant.
**Exit:** owner approves the final model at Gate 2, with the test set still untouched.

**P7 — Final test, once.** Evaluate the approved model and all baselines on the frozen test
set exactly once. Record results as they are. Save the model and its checksum. **No
re-tuning afterwards, ever.**
**Acceptance:** results recorded, worse-than-validation explained if it happens, model +
checksum saved, test set not re-run.

**P8 — Streamlit app + Architecture tab.** Seven pages, no API key required, stale-data
banner, "last observed" vs "live" distinction, W2 effective-lead disclosure, the XKDR
disclaimer, and four Archify diagrams (system architecture, data flow with the leakage
boundary and weather tiers, training/evaluation workflow, app forecast sequence) with the JSON
sources and HTML committed and PNGs exported.
**Acceptance:** runs from bundled artefacts only; renders in light and dark themes and at
narrow width; diagrams claim nothing that is unimplemented; downloads work; no external
network dependency except noted links.

**P9 — Tests, CI, docs, GitHub readiness → GATE 3.** Full test suite, green CI on offline
fixture data, `docs/model_card.md`, `docs/data_dictionary.md`, `docs/evaluation_report.md`,
`docs/learning/*`, `CHANGELOG.md`, README complete with CI badge, secret scan of the working
tree and history, and the repository description/topics text for the owner to paste.
**Acceptance:** CI green with no network and no secrets; no secrets in tree or history; all
definition-of-done items ticked or explicitly stated as unfinished.

**P10 — Final report.** `docs/evaluation_report.md` plus the summary, including the answer to
the central question with its scope, limitations and future work.

### 7.3 Explicit conditions for moving between phases

1. No phase starts before its predecessor's acceptance criteria are **demonstrated with
   output**, not asserted.
2. Gates 0, 1, 2 and 3 require the owner's approval in writing.
3. The final test set is not read, loaded, inspected or plotted before P7.
4. Any new dependency needs a decision-log entry with its reason.
5. Every phase ends with `PROJECT_STATUS.md` updated (decision log, experiment log including
   failures, execution log with commands and one-line outcomes).

---

## 8. Gate 0 verdict

# APPROVE WITH CONDITIONS

**Why.** The substance of P0 is sound and survives independent testing. The data source is
correct, correctly licensed and verified at the source; the station choice is data-driven and
I reproduced all 14 audit rows exactly; the weather sources behave as described; the licence
and dependency claims are exact; the staleness problem was found and is honestly reported. The
plan's architecture, validation design and central question are right. **There is no
foundational error requiring rework, and no reason to hold the project.**

**Why not a plain APPROVE.** Three conditions must be met before the project is running on
correct foundations, and two of them change the project's substantive content:

1. **The W2 tier must be rebuilt on explicit models, and the default must be proven
   reanalysis.** As written, the plan's W2 source is an oracle in disguise, which would put
   look-ahead leakage directly under the central question. This is a correction to the
   project's most important experiment, not a cosmetic fix.
2. **The exceedance metric must be redefined on the 24-hour mean**, since NAAQS 60 µg/m³ is a
   24-hour standard.
3. **The test window must be 2024-09-01 → 2025-08-31**, and the demo-key blocker must be
   lifted so P2 can start immediately.

**What happens next.** The owner completes the four Gate 0 decisions (§5) — one of which is a
two-minute registration — and sends the **P1 implementation prompt** (delivered alongside this
review as `docs/gates/gate_0_freebuff_prompt_p1.md`) to Freebuff. P1 begins immediately; P2
does not wait for the API key.

---

## 9. Next action, in priority order

1. **Owner:** register for the XKDR key (<https://airquality.xkdr.org/signup>) and put it in
   `.env` as `XKDR_API_KEY`. **Not a blocker** — P1/P2 start now either way.
2. **Owner:** reply "APPROVED" to this Gate 0 review (or send corrections).
3. **Owner:** decide Decision 2 — my recommendation is to skip OpenAQ and use CPCB's monthly
   bulletins as the external cross-check instead.
4. **Owner:** approve Decision 3 (Shadipur primary, backups for generalisation testing) with
   the three Gate 1 conditions.
5. **Owner:** approve Decision 4 (commit a ≤ 5 MB CC BY 4.0 sample with attribution and
   provenance sidecar).
6. **Owner:** send the P1 prompt to Freebuff.
7. **Freebuff (P1):** apply the P0 corrections to `PROJECT_STATUS.md` and `_probe/README.md`
   first — they are listed verbatim at the top of the P1 prompt.

---

## Appendix A — The P0 corrections Freebuff must apply first

| # | File | Current text | Correct text |
|---|---|---|---|
| A1 | `PROJECT_STATUS.md` (blocker list) and `_probe/README.md` | "The public demo key works for 2024 only" / "restricted to 2024 files" | The demo key's **measurements API** serves all years (10,000 rows/query cap); only **bulk Parquet** downloads are limited to 2024 |
| A2 | `PROJECT_STATUS.md` (registry, XKDR row) | "Demo key: 10,000 rows/query, 2024 files only" | "Demo key: 10,000 rows/query, **all years via `/v1/measurements`**; bulk Parquet limited to 2024 (`/v1/files` → HTTP 403 otherwise)" |
| A3 | `PROJECT_STATUS.md` (station table) | `site_5964` = "Worli, Mumbai – MPCB", span "2017+" | **"Ghatkopar, Mumbai – BMC"**, span **2023-11-14 → 2025-09-01** |
| A4 | `PROJECT_STATUS.md` (station table) | `site_5678` = "Silk Board, Bengaluru – KSPCB", span "2017+" | **"RVCE-Mailasandra, Bengaluru – KSPCB"**, span **2022-12-14 → 2025-09-01** |
| A5 | `PROJECT_STATUS.md` (decision log / registry) | W2 = "Open-Meteo Historical Forecast from 2017", "genuinely deployable" | The **default** model returns values **identical to reanalysis**; W2 must use **explicit `models=`** (`gfs_seamless`, `ecmwf_ifs04`), available from **~2023**, with the stitched effective-lead caveat. Add a decision-log entry with the 2026-11-21 evidence |
| A6 | `PROJECT_STATUS.md` (decision 9) | "Final test set = the most recent 12 months (≈2024-09 → 2025-09)" | **2024-09-01 → 2025-08-31 inclusive** (the station has **no data Jan–Mar 2025** and only 24 rows in Sep 2025). Training = 2009-01-01 → 2024-08-31 |
| A7 | `PROJECT_STATUS.md` (risk register) | Kill criterion #3 assumed a 2017+ W2 window | Restate: the genuine W2 window is **2023-01 → 2025-08**; the ablation is windowed and labelled |
| A8 | `PROJECT_STATUS.md` (new decision-log entry) | — | **Event metric definition**: NAAQS 60 µg/m³ is a **24-hour average**; the primary exceedance target is the 24-hour mean > 60 µg/m³. Hourly values above 60 are reported separately as "instantaneous" and are **not** NAAQS exceedances |
| A9 | `PROJECT_STATUS.md` (new risk + README note) | — | **XKDR disclaimer**: "No warranty … published as received … labelled preliminary and not fully validated … not validated by XKDR for regulatory, legal or health decisions." Must appear in the README, model card and app |
| A10 | `PROJECT_STATUS.md` (execution log) | — | Add the 2026-11-21 supervisor verification session: which endpoints were called, what was measured, and the two mislabelled stations. `PROJECT_STATUS.md` is append-only — do not delete existing entries |

## Appendix B — Evidence summary

**Live endpoints exercised on 2026-11-21** (read-only; the only credential used was the
vendor's publicly published demo key, as the previous session did):

- `https://airquality.xkdr.org/v1/meta`, `/v1/parameters`, `/v1/stations`,
  `/v1/measurements` (multiple years and stations), `/v1/files`,
  `/v1/files/v1/measurements/year=2024/month=01/data.parquet` (HTTP 200),
  `/v1/files/v1/measurements/year=2019/month=01/data.parquet` (HTTP 403)
- `https://archive-api.open-meteo.com/v1/archive` (1940, 1979, 1990, 2021-06, 2023-07,
  2024-01, 2024-05, 2025-10)
- `https://historical-forecast-api.open-meteo.com/v1/forecast` (2014–2025; `best_match`,
  `gfs_seamless`, `ecmwf_ifs04`, `ecmwf_ifs025`, `icon_seamless`)
- `https://previous-runs-api.open-meteo.com/v1/forecast` (`past_days` 10/400/800; `lead_time`
  0/6/12/24/48)
- `https://single-runs-api.open-meteo.com/v1/forecast` (`run=` for 2024–2026)
- `https://api.openaq.org/v3/locations` (401), `/v2/locations` (410)
- `https://api.data.gov.in/resource/3b01bcb8-…` (403)
- `https://airquality.xkdr.org/` (licence and attribution text)

**External sources cited:**

- CPCB National Ambient Air Quality Standards, notification dated 18 November 2009
  (No. B-29016/20/90/PCI-L) — PM2.5 24-hour 60 µg/m³, annual 40 µg/m³.
  <https://leap.unep.org/sites/default/files/legislation/files/in-act-2009-b-29016-20-90-pci-l-publication-document.pdf>
- XKDR Forum, *India Air Quality Database* — CC BY 4.0, citation form, no-warranty notice and
  attribution requirement. <https://airquality.xkdr.org>
- Open-Meteo, *Historical Forecast API* documentation — "Historical forecasts archived from
  the Weather Forecast API … Each run's first few hours are stitched into a continuous hourly
  timeseries"; model availability table (ECMWF IFS HRES 9 km from 2017-01-01; GFS from
  2021-03-23); "Coverage starts around 2022." <https://open-meteo.com/en/docs/historical-forecast-api>
- Open-Meteo, *Historical Weather API* — ERA5 from 1940, ERA5-Land from 1950, ECMWF IFS
  analysis at 9 km from 2017. <https://open-meteo.com/en/docs/historical-weather-api>
- Open-Meteo, *Previous Runs API* — archived runs at fixed lead-time offsets; GFS from March 2021,
  JMA from 2018. <https://open-meteo.com/en/docs/previous-runs-api>
- Vonter, *india-cpcb-aqi* — Open Database License 1.0 (ODbL) with share-alike and
  attribution obligations; some contents © CPCB. <https://github.com/Vonter/india-cpcb-aqi>
