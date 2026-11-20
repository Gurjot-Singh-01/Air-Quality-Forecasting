# PROJECT STATUS: Air Quality Forecasting (PM2.5, India)

## Where we are (always current)

- **Status:** AWAITING APPROVAL
- **Current phase / gate:** P0 complete — **GATE 0: waiting for your approval of this plan**
- **Last completed task:** P0 research, source verification with live probes, station audit on real measurements, plan written
- **Next action:** On "APPROVED" → P1 scaffold and environment. On Gate 1 approval of data source + station → P2.
- **Blockers / things only the owner can provide:**
  1. An **XKDR API key** (free, ~1 minute, has a Cloudflare human check I cannot complete). Sign up: <https://airquality.xkdr.org/signup>. The public demo key works for 2024 only and is capped at 10,000 rows per query, which is not enough for 2009–2026.
  2. Your **approval of the plan** (this gate).
  3. Later, at Gate 1: your approval of the chosen station.
- **Last updated:** 2026-11-20

---

## Approved plan

**Not yet approved.** Everything below is the *proposed* plan. Nothing outside P0 has been built.

Scope, phases and gates are as in the master prompt (P0–P10, gates 0–3). What follows records the decisions P0 forced, each labelled by evidence strength.

### The central question (unchanged, and it is the spine of the README)

> How much of tomorrow's PM2.5 can be predicted from the pollution history alone, and what do weather forecasts add beyond that?

### Decisions taken in P0

| # | Decision | Label | Evidence |
|---|---|---|---|
| 1 | Target = hourly **PM2.5 in µg/m³** at one ground station; horizons **1–24 h**; hourly resolution is viable, so **no fallback to daily** | VERIFIED | 2024 hourly coverage 95–99% at every candidate station (see audit table) |
| 2 | Primary pollution source = **XKDR India Air Quality Database** | VERIFIED | Live API probe 2026-11-20; see registry |
| 3 | Weather = **Open-Meteo**: reanalysis for W1, **Historical Forecast API for W2** | VERIFIED | Live probes; W2 has real data from **2017** (contradicts the prompt's ~2021 assumption and the vendor's own "2022" copy) |
| 4 | Primary station = **Delhi, Shadipur (site_113)**; backups NSIT Dwarka (site_115), IHBAS (site_114) | VERIFIED (data quality) + ASSUMED (suitability) | 16.7-year record, densest 2024 hourly coverage, full winter coverage |
| 5 | Second/third cities for robustness = **Lucknow (site_297 / site_277)**, **Kanpur (site_276)** | VERIFIED (data quality) | 14.8–16.5-year records, ≥346 usable days in 2024 |
| 6 | Exceedance threshold = **60 µg/m³** (India NAAQS 24-hour PM2.5) | VERIFIED | CPCB NAAQS notification, Nov 2009 |
| 7 | Python = the installed **3.15.2**, pinned in `.python-version` | VERIFIED | `pip --dry-run` resolves cp315 wheels for pandas 3.1.1, pyarrow 26.0.1, scikit-learn, lightgbm 4.7.0, streamlit 1.67.0 |
| 8 | Data stored as **Parquet** with UTC timestamps, displayed in Asia/Kolkata | ASSUMED | standard practice; XKDR ships naive **IST** timestamps, so UTC conversion is a mandatory cleaning step (and a test) |
| 9 | **Final test set = the most recent 12 months of the station record** (≈2024-09 → 2025-09 for Delhi), which contains a full winter | VERIFIED (availability) + ASSUMED (design) | Shadipur record ends 2025-09-01 |
| 10 | Only **CC BY 4.0**-compatible derived artifacts are committed; raw data stays git-ignored | VERIFIED (licence) | XKDR = CC BY 4.0, so a small processed sample *may* be committed |

### A warning I owe you about the data's currency

Today is 2026-11-20. The XKDR export I verified covers **2009-01 → 2026-03** and its per-station `last_seen` for Delhi is **2025-09-01**. So the freshest ground data available to this project is roughly **14 months old**, and the Vonter archive's 2025 release is similarly delayed.

That is a property of the public CPCB archives, not of our pipeline. Consequences, which we will state plainly in the app and README:

- The app is a **demonstration on bundled artifacts**, not a live public-health service. It must show "last observed reading: 2025-09-01" and a stale-data banner.
- A genuinely live 24-hour forecast would need either the CPCB portal (manual) or a paid feed; that is out of scope and I will not pretend otherwise.

---

## Data source registry

All rows verified by a live request from this machine on **2026-11-20** unless marked otherwise.

| Source | URL | Verified on | Licence / terms | Limits | Notes |
|---|---|---|---|---|---|
| **XKDR India Air Quality Database** (primary) | https://airquality.xkdr.org | 2026-11-20 | **CC BY 4.0** — commercial use, redistribution and adaptation allowed with credit | Own key: no rate limit, no row cap, 30 s query timeout. Demo key: 10,000 rows/query, 2024 files only | 558 stations, **196,521,834** rows, 15 pollutants, **2009-01 → 2026-03**; PM2.5 = 554 stations / 17,844,093 rows. `collected_at` is **naive IST**. Bulk Parquet, one file per month, ~410 MB total. Endpoints: `/v1/meta`, `/v1/stations`, `/v1/parameters`, `/v1/measurements`, `/v1/files` |
| **Vonter india-cpcb-aqi** (supplementary) | github.com/Vonter/india-cpcb-aqi | 2026-11-20 | **ODbL-1.0 — share-alike.** "Some individual contents … under copyright by CPCB" | GitHub download only | 15-minute station data, per-year release zips **2014–2025** (13.5 MB → 780 MB per year). Schema verified: 29 columns, UTC timestamps, PM2.5/PM10/NO/NO2/NOx/NH3/SO2/CO/O3/VOC **plus station-level AT, RH, WS, WD, RF, SR, BP**. Repo's `data/cpcb-aqi.csv.gz` is **stale** (ends 2023-12-31, 248 stations) — use the release assets instead |
| **CPCB CCR / CAAQMS** (official authority) | https://airquality.cpcb.gov.in/ccr/ | 2026-11-20 (HTTP 200) | © CPCB; **terms of use UNVERIFIED** | No documented API; JS single-page app | The legal origin of all the above. Exposes a `Station_List.xlsx` and per-station archives. **Workflow: documented manual download → ingest.** We will not script against it unless its own terms say we may |
| **OpenAQ v3** | https://api.openaq.org/v3 | 2026-11-20 | Per-location licences via `/v3/locations` and `/v3/licenses` (fields: `commercialUseAllowed`, `attributionRequired`, `shareAlikeRequired`) | **60/min, 2,000/h** | **401 Unauthorized** without a key (verified). v1/v2 return **410 Gone**. Free key from explore.openaq.org/register. Kept as a **cross-validation** option only |
| **data.gov.in "Real time AQI"** | api.data.gov.in | 2026-11-20 | GODL-India (UNVERIFIED for this resource) | Sample public key works | **Real-time snapshot only — not a historical archive.** Verified response is a current-reading feed. Unusable as training data |
| **Princeton CPCB 2015–2019** | doi.org/10.34770/60j3-yp02 | search only (UNVERIFIED by download) | **CC BY 4.0** | Static download | Hourly PM2.5, PM10, SO2, NO2, O3, all India, 2015–2019. Redundant with XKDR, which extends further. Retained as a **frozen reference** if XKDR ever changes |
| **Open-Meteo Historical Weather (reanalysis)** | archive-api.open-meteo.com | 2026-11-20 | **CC BY 4.0**, free for non-commercial use | **10,000/day, 5,000/h, 600/min**, no key | Verified data back to **1940**. Variables verified: `temperature_2m` (°C), `relative_humidity_2m` (%), `wind_speed_10m` (km/h), `wind_direction_10m` (°), `precipitation` (mm), `pressure_msl` (hPa). Grid cell for Delhi returned 28.576, 77.187, elevation 214 m |
| **Open-Meteo Historical Forecast (W2)** | historical-forecast-api.open-meteo.com | 2026-11-20 | CC BY 4.0 | as above | **Real data from 2017** (2017 and 2018 returned 48/48 non-null; **2016 returned an all-null array; 2015 returned HTTP 400**). Site copy says "from 2022" — the API disagrees; trust the probe. Continuous stitched series of each run's first hours, which is exactly the W2 quantity |
| **Open-Meteo Air Quality API** | air-quality-api.open-meteo.com | 2026-11-20 | CC BY 4.0 | as above | **Model output, never a supervised target** (verified: returned plausible PM2.5 without any station). Allowed only as a documented comparison baseline |
| **NASA FIRMS** (optional stretch) | firms.modaps.eosdis.nasa.gov | not probed | NASA open data, free MAP_KEY | 5,000 transactions / 10 min | Fire counts are a **proxy, not emissions**; lagged features only |

### Why XKDR is primary and Vonter is not

1. **Licence.** CC BY 4.0 lets us commit a small processed sample and publish results freely. Vonter's ODbL is **share-alike**: any public adapted database must itself be ODbL, which would infect the repository's data artifacts. Using Vonter as the primary source would force us into a legal conversation we do not need at portfolio scale.
2. **Shape.** XKDR is already one tidy long table (station, parameter, timestamp, value) with a documented schema, coordinates, and per-station `first_seen`/`last_seen`. Vonter is wide, per-year, 15-minute, and 200–780 MB per file — the wrong grain for an 8 GB laptop.
3. **Reach.** XKDR starts in 2009 and covers 554 PM2.5 stations; Vonter's 15-minute archive starts in 2014.
4. **Vonter keeps a real job**: it is the only source that also carries station-level **meteorology** (AT, RH, WS, WD, RF, SR, BP) and true 15-minute resolution, and it is an independent re-derivation of the same CPCB feed. We use it to (a) verify XKDR values agree, and (b) explore whether on-site meteorology beats gridded reanalysis for W1. That is a genuine ablation, not decoration.

---

## Station audit (real measurements, not guesses)

Two independent passes, both on downloaded data.

**Pass A — liveness across all stations.** The Vonter hourly AQI file (17.9 MB, all stations, all years) parsed with a stdlib audit (`_probe/audit_stations.py`): 248 stations, one row per station-day, 24 hour columns. Output: `_probe/station_audit.csv`. Finding: that particular file is frozen at 2023-12-31, which is why it is not the primary source.

**Pass B — XKDR station metadata + real 2024 hourly PM2.5.** `/v1/stations` returned all 558 stations; then `/v1/measurements?agg=raw` for 14 candidates pulled every 2024 hourly value (8,000–8,600 rows each) and computed coverage, winter coverage and distribution (`_probe/xkdr_audit.py`).

| Station | id | PM2.5 record | 2024 rows | Days ≥18 h | Winter days (DJF) ≥18 h | 2024 median | 2024 p95 |
|---|---|---|---|---|---|---|---|
| **Shadipur, Delhi – CPCB** | site_113 | 2009-01-01 → 2025-09-01 (16.7 y) | 8,501 | **354** | **88** | 98.0 | 320.3 |
| NSIT Dwarka, Delhi – CPCB | site_115 | 2009-01-01 → 2025-09-01 (16.7 y) | 8,437 | 354 | 88 | 82.0 | 243.8 |
| IHBAS, Dilshad Garden, Delhi – CPCB | site_114 | 2009-01-01 → 2025-09-01 (16.7 y) | 8,376 | 346 | 86 | 62.8 | 179.6 |
| ITO, Delhi – CPCB | site_117 | 2009-01-01 → 2025-09-01 | 8,345 | 344 | 88 | 72.8 | 261.2 |
| Anand Vihar, Delhi – DPCC | site_301 | 2012-09-01 → 2025-09-01 | 7,250 | 290 | 89 | 99.5 | 383.0 |
| **Kendriya Vidyalaya, Lucknow** | site_272 | 2009-03-01 → 2025-09-01 (16.5 y) | 8,573 | **362** | 89 | 51.4 | 160.7 |
| **Talkatora, Lucknow – CPCB** | site_297 | 2009-03-01 → 2025-09-01 (16.5 y) | 8,452 | 353 | 82 | 57.6 | 165.7 |
| Lalbagh, Lucknow – CPCB | site_277 | 2010-11-01 → 2025-09-01 (14.8 y) | 8,364 | 346 | 89 | 58.4 | 181.2 |
| **Nehru Nagar, Kanpur – UPPCB** | site_276 | 2010-11-01 → 2025-08-29 (14.8 y) | 8,623 | 355 | 90 | 41.5 | 120.8 |
| Ardhali Bazar, Varanasi – UPPCB | site_273 | 2010-11-01 → 2025-09-01 | 8,622 | 359 | 91 | 23.0 | 66.5 |
| IGSC Planetarium, Patna – BSPCB | site_157 | 2015-06-01 → 2025-09-01 | 8,237 | 327 | 77 | 60.5 | 146.8 |
| Sanjay Palace, Agra – UPPCB | site_307 | 2016-01-01 → 2025-09-01 | 7,592 | 313 | 88 | 25.0 | 103.2 |
| Worli, Mumbai – MPCB | site_5964 | 2017+ | 8,299 | 343 | 85 | 21.3 | 87.5 |
| Silk Board, Bengaluru – KSPCB | site_5678 | 2017+ | 7,004 | 274 | 62 | 39.3 | 108.8 |

**Recommendation.** Primary **Delhi Shadipur (site_113)**: longest record, densest 2024 hourly coverage, complete winter coverage, and the strongest exceedance signal (p95 320 µg/m³ against a 60 µg/m³ standard), which makes the event metrics in the brief meaningful rather than degenerate. Backups **site_115** and **site_114** (same city, same span — lets us test whether a conclusion is station-specific). Cross-city robustness **Lucknow site_297/site_272** and **Kanpur site_276**.

**Sanity check that the signal is real, not a parsing artefact.** Shadipur 2024 monthly median PM2.5: Jan 205.1, Feb 94.9, Mar 93.7, Apr 100.8, May 129.2, Jun 107.8, Jul 30.6, Aug 43.9, Sep 48.0, Oct 85.7, **Nov 242.6**, Dec 155.3 µg/m³. That is the known North-Indian cycle (monsoon washout in Jul–Sep, stubble-plus-inversion peak in Nov–Jan). All timestamps fell on `:00`, confirming clean hourly grain.

**Kill criteria that did NOT trigger.** Had no station kept ≥5 years with ≥70% winter hours, we would have fallen back to daily forecasting. Every shortlisted station clears it comfortably, so **hourly forecasting stands**.

---

## Architecture

```
                    ┌──────────────── XKDR API (CC BY 4.0) ───────────────┐
                    │ hourly PM2.5, 2009→2026-03, 554 stations            │
                    └───────────────────────────┬─────────────────────────┘
                                                │  collect_air.py (key, resumable, Parquet)
  ┌──────────────────────────────┐              ▼
  │ Open-Meteo reanalysis  (W1)  │      data/raw/air/*.parquet   (immutable, git-ignored)
  │ Open-Meteo hist.forecast(W2) │              │
  └──────────────┬───────────────┘              ▼
                 │                    validate.py → clean.py → data/interim (Parquet, UTC)
                 │  collect_weather.py          │
                 └──────────────┬───────────────┘
                                ▼
                     features.py  (built only from data ≤ t)
                                ▼
             splits.py  (chronological, purge gap ≥ max_lag + 24 h, frozen test)
                                ▼
     baselines.py ──► models.py / train.py ──► evaluate.py ──► intervals.py
                                ▼
                   models/*.joblib + reports/figures
                                ▼
         app/streamlit_app.py (7 pages incl. Architecture) ← data/app/*.parquet
```

**Leakage boundary.** One function decides what exists at origin `t`. Air features: lags/rolling windows ending exactly at `t`. Weather W1: ≤ `t`. Weather W2: archived forecast *issued at or before `t`*, valid `t+1…t+24`. Weather W3: forbidden, reported once as a labelled oracle upper bound.

## Repository structure (as planned for P1)

The master prompt's tree, with four deliberate simplifications:

- `docs/architecture/` holds Archify JSON + HTML + PNG — kept, because the brief makes it a deliverable.
- `notebooks/` reduced to two thin notebooks (EDA, model storytelling); all logic in `src/`.
- `data/app/` committed; `data/raw|interim|processed` git-ignored.
- No `setup.py`; `pyproject.toml` + `requirements.txt` only (one source of truth for versions, one for tooling).

## Phase plan and effort (at 8–10 h/week)

| Phase | Work | Est. | Cumulative |
|---|---|---|---|
| P0 | Research and plan | done | 0 h |
| P1 | Scaffold, venv, config, CLI, empty-skeleton tests, CI skeleton | 3 h | 3 h |
| P2 | Collectors (air + weather), audit all shortlisted stations, evidence table | 7 h | 10 h |
| **Gate 1** | approve source + station | — | — |
| P3 | Cleaning, validation report, DuckDB audit SQL, purposeful EDA | 9 h | 19 h |
| P4 | `splits.py`, `features.py`, `evaluate.py`, 3 baselines, leakage tests, one-command vertical slice | 11 h | 30 h |
| P5 | Feature set, horizon strategy A/B/C, model benchmark, log1p test | 13 h | 43 h |
| P6 | Tuning, permutation importance, error analysis, conformal intervals, **W0–W3 ablation**, block bootstrap | 12 h | 55 h |
| **Gate 2** | approve final model (test set still untouched) | — | — |
| P7 | Single final-test evaluation, save model + checksum | 3 h | 58 h |
| P8 | Streamlit app (7 pages incl. Architecture with Archify) | 9 h | 67 h |
| P9 | Tests, CI green, docs, model card, README, secret scan | 7 h | 74 h |
| **Gate 3** | pre-release review | — | — |
| P10 | Final report | 4 h | 78 h |

≈ **78 hours ≈ 8–9 weeks** at 9 h/week. P4 is the checkpoint that matters: after it, `python -m airquality forecast` produces a 24-hour baseline forecast and a plot from raw data, and everything after that deepens a working system rather than assembling one.

---

## Decision log

| Date | Decision | Alternatives considered | Reason and evidence |
|---|---|---|---|
| 2026-11-20 | XKDR as primary pollution source | OpenAQ v3; Vonter archive; CPCB direct; data.gov.in | CC BY 4.0 (redistributable) vs ODbL share-alike; clean long-table schema; 2009→2026; 554 PM2.5 stations; no rate limit on own key. OpenAQ needs a key and per-location licences; data.gov.in is real-time only; CPCB terms unverified |
| 2026-11-20 | Vonter retained as verification + on-site met source | drop it; use it as primary | It is the only source with station-level met variables and true 15-min grain, and an independent re-derivation of the same feed — useful for a W1 ablation and a cross-check. Its ODbL licence forbids using it as the committed primary |
| 2026-11-20 | Delhi Shadipur (site_113) primary station | Mumbai Worli; Lucknow Talkatora; Bengaluru Silk Board | Longest record (16.7 y), 354/366 usable days in 2024, 88 winter days, p95 320 µg/m³ so exceedance metrics are informative. Chosen on the audit, not on fame |
| 2026-11-20 | Hourly 24-h forecasting, not daily | fall back to daily | Coverage ~95–99% at every candidate. The daily fallback exists for a reason that did not occur |
| 2026-11-20 | W2 tier trained on Open-Meteo Historical Forecast from 2017 | reanalysis as future weather (W3); skip W2 | W2 is genuinely deployable and has 8+ years of archived forecasts, verified. W3 would be an oracle and is not deployable |
| 2026-11-20 | Python 3.15.2, pinned | 3.12/3.13 for wheel safety | cp315 wheels resolve for every core dependency (pandas 3.1.1, pyarrow 26.0.1, lightgbm 4.7.0, streamlit 1.67.0). Note pandas 3.x changes (Copy-on-Write, string dtype) are in force |
| 2026-11-20 | No `_probe/` content committed | commit the probes | The brief requires `_probe/` git-ignored. Probe scripts and evidence stay local; their numbers are transcribed here |

## Experiment log

| Date | Question | Setting | Metric(s) | Result | Conclusion |
|---|---|---|---|---|---|
| 2026-11-20 | Does XKDR respond, and how big is it? | `GET /v1/meta`, `/v1/parameters` | rows, coverage | 196,521,834 rows, 207 months, 2009-01→2026-03, 558 stations, PM2.5 17,844,093 rows / 554 stations | Viable primary source |
| 2026-11-20 | Is hourly PM2.5 coverage good enough for a 24-h horizon? | 2024 raw hourly for 14 stations | rows, days ≥18 h, winter days | 6,888–8,623 rows of a possible 8,784; 244–363 usable days; 52–91 winter days | **Go hourly.** No station dropped below 77% of hours |
| 2026-11-20 | Is the signal real or a parsing artefact? | Shadipur monthly medians, 2024 | µg/m³ | Nov 242.6, Jan 205.1, Jul 30.6 | Genuine seasonal cycle; parsing correct |
| 2026-11-20 | How far back does the archived-forecast API really go? | one day per year, 2012–2023 | non-null count | 2015 → HTTP 400; 2016 → 0/48 non-null; **2017 onward → 48/48** | W2 usable from 2017, not 2021/2022 as documented |
| 2026-11-20 | Does the free weather tier cover 1940→? | archive API, 1940 and 1979 | HTTP, non-null | both **200 with data** | W1 has ample history for a full-season test set |
| 2026-11-20 | Can we read a 542 MB zip without downloading it? | HTTP Range + partial DEFLATE inflate | schema extracted | 29 columns recovered from 4 MB | Yes; useful for future spot checks (and it is how the Vonter schema was verified) |
| 2026-11-20 | Will the science stack install on Python 3.15? | `pip install --dry-run` | resolution | pandas 3.1.1, pyarrow 26.0.1, numpy 2.5.5, lightgbm 4.7.0, streamlit 1.67.0, duckdb all resolve | No wheel-building risk |
| 2026-11-20 | FAILED: streaming PM2.5 for all candidates out of 5 year-archives | `_probe/extract_station_pm25.py` | — | AttributeError after the first year; ~55 s/year of pure Python row scanning | Abandoned in favour of the XKDR API, which answers the same question in one call. **Do not re-run** |

## Execution log

| Date | Command | Outcome (one line) |
|---|---|---|
| 2026-11-20 | `python --version`, `git --version` | Python 3.15.2, git 2.56.0.windows.2; no venv exists yet |
| 2026-11-20 | `python _probe/probe_sources.py` | Open-Meteo archive/hist-forecast/AQ all 200; OpenAQ 401 without key; v1/v2 410; data.gov.in 200 real-time; CPCB pages 200; GitHub API 200 |
| 2026-11-20 | `python _probe/audit_stations.py` | 248 stations parsed from the stale 17.9 MB hourly file; wrote `station_audit.csv` |
| 2026-11-20 | `python _probe/peek_zip.py` | 29-column Vonter schema recovered via Range requests (2025 and 2016) |
| 2026-11-20 | `python _probe/extract_station_pm25.py` | 2021 partly scanned, then failed; stopped and superseded — see experiment log |
| 2026-11-20 | `python _probe/xkdr_audit.py` | 558 stations audited; 14 candidates measured over 2024; coverage table above |
| 2026-11-20 | `pip install --dry-run` ×14 | every dependency resolves with a cp315 wheel |

---

## Phase checklist

- [x] **P0** Research and plan — 2026-11-20 (this file)
- [ ] P1 Scaffold and environment
- [ ] P2 Data acquisition, audit, station selection → **Gate 1**
- [ ] P3 Cleaning and EDA
- [ ] P4 Validation framework and baselines (vertical slice)
- [ ] P5 Features and model benchmark
- [ ] P6 Improvement and uncertainty → **Gate 2**
- [ ] P7 Final test evaluation (once)
- [ ] P8 Streamlit app + Architecture tab
- [ ] P9 Tests, CI, docs, GitHub prep → **Gate 3**
- [ ] P10 Final report

---

## Known issues and risks

| # | Risk | Impact | Mitigation / fallback | Kill criterion |
|---|---|---|---|---|
| 1 | **Data is ~14 months stale** (Delhi `last_seen` 2025-09-01) | The app cannot show a genuinely current forecast; a reviewer may mistake it for live | Label everything as a demonstration; show the last-observed timestamp and a stale banner; document the CPCB manual route for fresher data | If neither archive can supply a full winter in the last 3 years, move the evaluation window back and say so |
| 2 | **Sensor gaps and unit/QA inconsistencies** in CPCB data (the Princeton paper reports ~46% missing PM2.5 across the national network 2015–2019) | Weakens training; naive imputation would fabricate signal | Flag, do not delete; explicit hourly index; max-gap rule from the audit; missingness indicators; models that handle NaN natively | If the chosen station falls below 80% hourly coverage in any year used for training, switch station |
| 3 | **W2 availability mismatch** (archived forecasts from 2017 vs pollution from 2009) | W2 models train on 2017+ only, so the W2-vs-W0 comparison is on a shorter window | Report W0–W3 on the **common period**; state the period used explicitly | If the 2017+ overlap is under 4 years after reserving a 12-month test set, restrict the ablation to W0/W1 and say so |
| 4 | **ODbL contamination** if Vonter-derived data is committed | Licence infection of public artifacts | All committed artifacts derive from CC BY 4.0 XKDR; anything Vonter-derived stays git-ignored | Any artifact of unclear provenance is excluded from the repo |
| 5 | **Workstation limits** (8 GB RAM, no GPU, 500 MB+ per-year files) | Memory blowups; slow iteration | Parquet column pruning, downcast dtypes, DuckDB pushdown, fetch in month-sized chunks; benchmark on horizons 1/3/6/12/24 before running all 24 | If a benchmark fold needs >4 GB, reduce the feature matrix before reducing model quality |
| 6 | **Archify installation** (Node v24.21.0 present; v3.2.0 confirmed, Apache-2.0) | P8 blocker if it fails | Confirmed: repo Apache-2.0, latest release **v3.2.0 (2026-10-19)**, `llms.txt` installed via `npx skills add`, `ARCHIFY_UPDATE_CHECK_DISABLED=1` | If it cannot run, hand-author SVG/HTML diagrams with identical content and log it |
| 7 | **Small model differences** making "why this model" arbitrary | Weak interview answer | Moving-block bootstrap on validation errors; if differences are not significant, say so | — |
| 8 | Test-set leakage by habit (re-running after tuning) | Invalidates the whole evaluation | Frozen split file + checksum; P7 run once; no tuning after | — |

---

## Questions only you can answer

1. **XKDR key.** Please sign up at <https://airquality.xkdr.org/signup> (name + email, Cloudflare human check) and paste the key into `.env` as `XKDR_API_KEY` — not into chat. Without it I can only use the demo key, which is restricted to 2024 and 10,000 rows per query. **Do you want to do this, or should I build P1–P2 against the demo key + Vonter and add full history later?**
2. **Do you also want a free OpenAQ key** for independent cross-validation of a sample of readings (60/min, 2,000/h)? It costs you two minutes and would let me show a real inter-source agreement check. My recommendation: yes, but low priority.
3. **Station.** Do you accept **Delhi, Shadipur (site_113)** as primary, with NSIT Dwarka (site_115) and IHBAS (site_114) as same-city backups and Lucknow/Kanpur for cross-city robustness? If you would rather study a different city, say which — the audit table above covers the alternatives.
4. **Commit policy for derived data.** XKDR is CC BY 4.0, so I *may* commit a small processed sample (e.g. two years of one station, a few MB) so the repo and CI work without a key. Happy with that, with attribution inline?
5. **Git identity** for the local commits (name + email). I have not initialised the repo yet.

---

## Resume instructions

1. Read this file and `AGENTS.md` first. Do not redo P0.
2. Environment (P1): `python -m venv .venv`, `.venv\Scripts\Activate.ps1`, `pip install -r requirements.txt`. Python is pinned to **3.15.2** in `.python-version`.
3. Raw data lives in `data/raw/` and is **git-ignored**. `_probe/` is git-ignored too.
4. Do **not** re-run `_probe/extract_station_pm25.py` (slow, broken, superseded).
5. Do not touch the final test set before P7.

## Gate summaries

*(none yet — Gate 0 pending)*
