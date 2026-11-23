# PROJECT STATUS: Air Quality Forecasting (PM2.5, India)

## Where we are (always current)

- **Status:** Gate 0 **APPROVED with conditions** (2026-11-21); P1 complete (D1–D9 closed, committed by the owner); **P2 complete 2026-11-23 — data collected and audited, awaiting the Gate 1 verdict**
- **Current phase / gate:** P2 done → **Gate 1** (approve the data source and station). P3 has not started.
- **Last completed task:** P2 (2026-11-23) — **1,181 guarded requests, 662 monthly Parquet files, 436,691 air rows, 2.4 MB of weather**, four committed audit reports; **92** offline tests pass, `ruff` clean
- **Next action:** Supervisor reviews `docs/progress/P2_progress.md` → Gate 1. Two decisions are owed: the frozen test window's empty Jan–Mar 2025, and the W0–W3 reporting plan in `reports/audit/weather_tier_plan.md`.
- **Blockers / things only the owner can provide:**
  1. ~~An XKDR API key~~ — **resolved 2026-11-21, wired up 2026-11-22:** the key is **configured** in `.env` as `XKDR_API_KEY`, and `config.load_env_file()` now loads that file at import time (`override=False`), so `io.api_key()` uses it. The implementer never reads, prints or copies the value; the evidence is `api_key()` reporting `USING DEMO KEY? False` without exposing it. The demo key stays a fallback only (10,000 rows/query, no non-2024 bulk Parquet).
  2. ~~Approval of the plan~~ — **given 2026-11-21** at Gate 0, with corrections A1–A8 now applied.
  3. ~~Approval of the station~~ — **given 2026-11-21:** Delhi Shadipur (`site_113`) accepted, with `site_115`/`site_114` as same-city backups and Lucknow/Kanpur for cross-city robustness.
  4. ~~An OpenAQ key~~ — **resolved 2026-11-21:** the owner supplied one (`OPENAQ_API_KEY`), used only for independent cross-validation of a sample of readings.
  - Remaining owner action: **run the P2 commit** (the assistant is not permitted to run Git in this phase).
- **Last updated:** 2026-11-23

---

## Approved plan

**Approved at Gate 0 on 2026-11-21**, with corrections A1–A8 from `docs/gates/gate_0_freebuff_prompt_p1.md`
applied in place and recorded in the decision log. The P0 decisions stand except where a later entry
amends them; the phase plan and gates are unchanged.

Scope, phases and gates are as in the master prompt (P0–P10, gates 0–3). What follows records the decisions P0 forced, each labelled by evidence strength.

### The central question (unchanged, and it is the spine of the README)

> How much of tomorrow's PM2.5 can be predicted from the pollution history alone, and what do weather forecasts add beyond that?

### Decisions taken in P0

| # | Decision | Label | Evidence |
|---|---|---|---|
| 1 | Target = hourly **PM2.5 in µg/m³** at one ground station; horizons **1–24 h**; hourly resolution is viable, so **no fallback to daily** | VERIFIED | 2024 hourly coverage 95–99% at every candidate station (see audit table) |
| 2 | Primary pollution source = **XKDR India Air Quality Database** | VERIFIED | Live API probe 2026-11-20; see registry |
| 3 | Weather = **Open-Meteo**: reanalysis for W1, archived **explicit-model** forecast for W2 | VERIFIED + AMENDED 2026-11-21 | W2 must name a model (`gfs_seamless`); the API's default `best_match` is byte-identical to the reanalysis and would be an oracle (decision log, 2026-11-21) |
| 4 | Primary station = **Delhi, Shadipur (site_113)**; backups NSIT Dwarka (site_115), IHBAS (site_114) | VERIFIED (data quality) + ASSUMED (suitability) | 16.7-year record, densest 2024 hourly coverage, full winter coverage |
| 5 | Second/third cities for robustness = **Lucknow (site_297 / site_277)**, **Kanpur (site_276)** | VERIFIED (data quality) | 14.8–16.5-year records, ≥346 usable days in 2024 |
| 6 | Exceedance metric = the **24-hour mean** of PM2.5 above **60 µg/m³** (India NAAQS 24-hour standard; annual standard 40) | VERIFIED (standard) + ASSUMED (metric form) | CPCB NAAQS notification, 18 Nov 2009. Because the standard is a 24-h average, a single hourly value above 60 is **not** a NAAQS exceedance and will never be labelled one |
| 7 | Python = the installed **3.15.2**, pinned in `.python-version` | VERIFIED | `pip --dry-run` resolves cp315 wheels for pandas 3.1.1, pyarrow 26.0.1, scikit-learn, lightgbm 4.7.0, streamlit 1.67.0 |
| 8 | Data stored as **Parquet** with UTC timestamps, displayed in Asia/Kolkata | ASSUMED | standard practice; XKDR ships naive **IST** timestamps, so UTC conversion is a mandatory cleaning step (and a test) |
| 9 | **Final test set = 2024-09-01 → 2025-08-31 inclusive** (12 complete months incl. one full winter); training = 2009-01-01 → 2024-08-31 | VERIFIED (availability) | `site_113` has **no data at all for Jan–Mar 2025** and only **24 rows in Sep 2025**, so "the most recent 12 months" would have been mostly empty. Corrected 2026-11-21 |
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
| **XKDR India Air Quality Database** (primary) | https://airquality.xkdr.org | 2026-11-20 | **CC BY 4.0** — commercial use, redistribution and adaptation allowed with credit | Demo key: **every year** through `/v1/measurements`, capped at **10,000 rows/query** (`x-truncated: true`); bulk Parquet (`/v1/files/...`) is **2024-only** — any other month returns 403 `{"error":"demo_key"}`. Own key: `max_rows` 100,000 observed, 30 s query timeout. **A `User-Agent` header is mandatory:** without it Cloudflare returns 403 `error code: 1010` | 558 stations, **196,521,834** rows, 15 pollutants, **2009-01 → 2026-03**; PM2.5 = 554 stations / 17,844,093 rows. `collected_at` is **naive IST**. Bulk Parquet, one file per month, ~410 MB total. Endpoints: `/v1/meta`, `/v1/stations`, `/v1/parameters`, `/v1/measurements`, `/v1/files`. **No warranty:** *"The data is provided as is, published as received from the monitoring networks, which themselves label readings preliminary and not fully validated, and it has not been validated by XKDR for regulatory, legal or health decisions."* This sentence must reach the README, the model card and the app's data-and-limits page |
| **Vonter india-cpcb-aqi** (supplementary) | github.com/Vonter/india-cpcb-aqi | 2026-11-20 | **ODbL-1.0 — share-alike.** "Some individual contents … under copyright by CPCB" | GitHub download only | 15-minute station data, per-year release zips **2014–2025** (13.5 MB → 780 MB per year). Schema verified: 29 columns, UTC timestamps, PM2.5/PM10/NO/NO2/NOx/NH3/SO2/CO/O3/VOC **plus station-level AT, RH, WS, WD, RF, SR, BP**. Repo's `data/cpcb-aqi.csv.gz` is **stale** (ends 2023-12-31, 248 stations) — use the release assets instead |
| **CPCB CCR / CAAQMS** (official authority) | https://airquality.cpcb.gov.in/ccr/ | 2026-11-20 (HTTP 200) | © CPCB; **terms of use UNVERIFIED** | No documented API; JS single-page app | The legal origin of all the above. Exposes a `Station_List.xlsx` and per-station archives. **Workflow: documented manual download → ingest.** We will not script against it unless its own terms say we may |
| **OpenAQ v3** | https://api.openaq.org/v3 | 2026-11-20 | Per-location licences via `/v3/locations` and `/v3/licenses` (fields: `commercialUseAllowed`, `attributionRequired`, `shareAlikeRequired`) | **60/min, 2,000/h** | **401 Unauthorized** without a key (verified). v1/v2 return **410 Gone**. Free key from explore.openaq.org/register. Kept as a **cross-validation** option only |
| **data.gov.in "Real time AQI"** | api.data.gov.in | 2026-11-20 | GODL-India (UNVERIFIED for this resource) | Sample public key works | **Real-time snapshot only — not a historical archive.** Verified response is a current-reading feed. Unusable as training data |
| **Princeton CPCB 2015–2019** | doi.org/10.34770/60j3-yp02 | search only (UNVERIFIED by download) | **CC BY 4.0** | Static download | Hourly PM2.5, PM10, SO2, NO2, O3, all India, 2015–2019. Redundant with XKDR, which extends further. Retained as a **frozen reference** if XKDR ever changes |
| **Open-Meteo Historical Weather (reanalysis)** | archive-api.open-meteo.com | 2026-11-20 | **CC BY 4.0**, free for non-commercial use | **10,000/day, 5,000/h, 600/min**, no key | Verified data back to **1940**. Variables verified: `temperature_2m` (°C), `relative_humidity_2m` (%), `wind_speed_10m` (km/h), `wind_direction_10m` (°), `precipitation` (mm), `pressure_msl` (hPa). Grid cell for Delhi returned 28.576, 77.187, elevation 214 m |
| **Open-Meteo Historical Forecast (W2)** | historical-forecast-api.open-meteo.com | 2026-11-20, amended 2026-11-21 | CC BY 4.0 | as above | **Amended 2026-11-21:** the default `best_match` model returns values **byte-identical to the reanalysis** (744/744 hours checked), so it is an oracle in disguise and must never be used for W2. `previous-runs-api` behaves the same and ignores `lead_time`. Genuine archived forecasts exist only with an explicit `models=`: `gfs_seamless` (all variables non-null from ≈2023) or `ecmwf_ifs04` (RH only from ≈2025). **W2 window = 2023-01 → 2025-08, `models=gfs_seamless`**; effective lead measured in P2 |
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
| Ghatkopar, Mumbai – BMC | site_5964 | 2023-11-14 → 2025-09-01 | 8,299 | 343 | 85 | 21.3 | 87.5 |
| RVCE-Mailasandra, Bengaluru – KSPCB | site_5678 | 2022-12-14 → 2025-09-01 | 7,004 | 274 | 62 | 39.3 | 108.8 |

**Coordinates** for the shortlist were taken from `/v1/stations` on 2026-11-21 (not from memory): `site_113` 28.6514781, 77.1473105; `site_115` 28.60909, 77.0325413; `site_114` 28.6811736, 77.3025234; `site_117` 28.628624, 77.24106; `site_301` 28.647622, 77.315809; `site_272` 26.906111, 80.948222; `site_297` 26.83399722, 80.8917361; `site_276` 26.4703136, 80.3229863. The well-known "81,680 µg/m³"-style coordinate noise of Indian station metadata is absent here, so the values are usable as-is.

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
| 2026-11-21 | **W2 uses an explicit model only** (`gfs_seamless`), window **2023-01 → 2025-08** | default `best_match`; `previous-runs-api`; `single-runs-api` | Supervisor verification: `best_match` matched the reanalysis on **744/744** hours (T, WS, RH, precipitation) for 2024-01 and 24/24 for 2025-10-20; `previous-runs-api` likewise, and `lead_time` 0/6/12/24/48 gave identical values; `single-runs-api` only archives from ≈2026-04-02. `gfs_seamless` differs from reanalysis on **0/744** identical rows (mean \|ΔT\| ≈ 3.2–4.6 °C). Using the default would have leaked the answer into W2 |
| 2026-11-21 | **Exceedance = 24-hour mean > 60 µg/m³** | hourly value > 60; AQI categories; annual standard | The NAAQS standard is a 24-h average (annual 40). At Shadipur the hourly *median* is 98 µg/m³, so an hourly threshold would mark most of the record as "exceeding" and make the metric meaningless. Hourly >60 may be reported as "instantaneous", never as a NAAQS exceedance |
| 2026-11-21 | **Final test set = 2024-09-01 → 2025-08-31**; train = 2009-01-01 → 2024-08-31 | "last 12 months" (2024-09 → 2025-09) | Verified: `site_113` has no data for Jan, Feb or Mar 2025 and 24 rows in Sep 2025. The last-12-months window would have been a test set with a quarter of it empty. The chosen window is 12 complete months and still contains a full winter |
| 2026-11-21 | XKDR access model recorded correctly: demo key covers **all years** on `/v1/measurements` (10,000-row cap); only **bulk Parquet is 2024-only**. A `User-Agent` header is mandatory | "demo key is 2024-only" (wrong); no header | Verified by query and by the vendor's own `/v1/files` behaviour. Without a `User-Agent`, Cloudflare returns 403 `error code: 1010` even with a valid key — `io.py` always sends one. `io.py` also asserts `x-truncated == false` and a non-zero `x-row-count`, because a truncated or empty 200 is the failure mode that would otherwise corrupt P2 silently |
| 2026-11-21 | **OpenAQ added as a cross-validation source** (key supplied by the owner) | ignore OpenAQ; rely on Vonter only | Independent re-derivation of the same CPCB feed with per-location licences. Used **only** to compare a sample of readings and to report agreement statistics, never as a training input, so its licence cannot reach any committed artefact. Client lives behind `collect_openaq.py` in P2 |
| 2026-11-21 | `tzdata` added as a dependency | rely on pandas' bundled timezone handling | `zoneinfo` on Windows ships no IANA database; `tzdata` makes `ZoneInfo("Asia/Kolkata")` work on the owner's machine and in CI without a system package |
| 2026-11-22 | **`.env` is loaded by `config.py` at import** (`load_dotenv(..., override=False)`), and `io.api_key()` reads the env-var name and demo key from `config.yaml` | load `.env` in every entry point; keep the key literal in `io.py` | python-dotenv was already a dependency but nothing called it, so the owner's key was silently ignored (P1 defect D1). One import-time load in the module that owns `PROJECT_ROOT` fixes it for the CLI, the app and the tests at once. `override=False` keeps shell/CI variables authoritative. The config keys are no longer dead code (D4) |
| 2026-11-21 | P1 tree deviations: `data/raw|interim|processed/README.md` instead of only `.gitkeep`; `reports/figures/` and `docs/architecture/` hold `.gitkeep`; package is `src/airquality/` with `python -m airquality` | follow the tree literally | The layer READMEs explain why each layer is git-ignored, which a bare `.gitkeep` cannot; nothing else changed |
| 2026-11-23 | **PM2.5 at `site_113` starts 2015-03-23, not 2009; `splits.train_start` corrected 2009-01-01 → 2015-01-01** | keep 2009 (the metadata `first_seen`); switch station | Measured: every monthly API request for 2009-01→2015-02 returned zero rows, and the 2009/2013 bulk files contain **only** gases (NO, NO2, SO2, O3, benzene, toluene, xylenes) for this station — no PM2.5, no PM10. The P0 table quoted the station's overall span as the PM2.5 span. A training window starting in 2009 would put walk-forward folds in years with no target. Evidence: `reports/audit/air_coverage.md`, `station_stability.md` §1b |
| 2026-11-23 | **W2 is not deployable beyond h = 5 h.** The ablation will use W0/W1 (full record) + W2-deployable (h ≤ 5) + W2-diagnostic and W3 as clearly-labelled look-ahead/oracle | drop W2 entirely; use `best_match`; use `previous-runs` with `lead_time` | Measured in-repo (`reports/audit/weather_tiers.md`): `best_match` is 8,928/8,928 identical to reanalysis; `gfs_seamless` differs on 99.5% of non-precipitation hour-values; `lead_time` 0/6/12/24/48/72 gives identical series; the stitched series reproduces only the first 0-5 h of each 6-hourly run (128 of 133 unique matches). Plan: `reports/audit/weather_tier_plan.md`, awaiting sign-off |
| 2026-11-23 | **Collectors chunk one station × one parameter × one month per request, and assert `len(frame) == x-row-count`** | chunk by year; allow multi-station queries | 1,181 requests produced 0 truncations and 0 mismatches. A multi-station query was verified to return HTTP 200 with zero rows, and a station-month of two parameters would exceed the 10,000-row cap |
| 2026-11-23 | **Vonter and OpenAQ are matched by station NAME, never by id** | join on `station_id` | The id spaces differ: Vonter's `site_115` is "Shadipur Delhi CPCB" while XKDR's `site_115` is NSIT Dwarka. An id join compared two different stations and reported the primary as absent from Vonter |
| 2026-11-23 | **OpenAQ client paginates (1,000 rows/page), averages both sides to the UTC hour, and reads each sensor's coverage window from `/v3/sensors/{id}`** | pair rows directly; hardcode a window | OpenAQ reports every 15 minutes, so direct pairing duplicates rows and a single page silently truncates; sample-day probing produced a false "no overlap" because Shadipur's sensors cover 2017-2018, 2018-2022 and 2025-2026 only. Result: 28,446 paired hours, Spearman 0.9811 |
| 2026-11-23 | **`site_272` replaces `site_297`** as the Lucknow cross-city station; `data.openaq` paths corrected (they repeated `/v3` after a base_url that already ends in `/v3`, so every request 404'd) | keep `site_297`; leave the paths | The P2 brief selects the denser 2024 record (362 usable days / 89 winter days vs 353 / 82) and the coverage audit decides if that holds. The path bug was provable: `/v3/v3/sensors/…` returned 404 |
| 2026-11-23 | **NOAA GFS archive rejected** as the lead-time-correct fallback | download and decode it | GRIB2 per cycle (`gfs.tCCz.pgrb2.0p25.fFFF`, 4 cycles/day), NCEP's own filing records **~82.5 GB/day** for the 0.25° stream, and NCEI's online 0.25° forecast archive is only "approximately two years" while the 0.5° history is tape-order. Past the ~2 GB / no-new-GRIB-reader kill criteria. Recorded in `weather_tier_plan.md` |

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
| 2026-11-21 | Does the demo key really stop at 2024? | demo key, `site_113` PM2.5 by year | HTTP status, rows | 2023 → 8,215 rows; 2024 → 8,501; 2025 → 3,513 — all 200. Non-2024 **bulk file** → 403 `{"error":"demo_key"}` | The row cap, not the year, is the demo key's real limit. Corrected A1 |
| 2026-11-21 | Why did a valid key still return 403? | `GET /v1/stations` with and without `User-Agent` | status | Without `User-Agent`: 403 `error code: 1010` (Cloudflare). With it: 200, 558 stations, `truncated: false` | `io.py` must always send a `User-Agent`; this is now a code-level guarantee, not a habit |
| 2026-11-21 | Are the station coordinates trustworthy? | `/v1/stations`, 8 shortlisted ids | lat/lon | All within their cities (e.g. `site_113` 28.6515, 77.1473) | Yes; used verbatim in `configs/config.yaml` |
| 2026-11-23 | Does the collection work end to end with the personal key? | `python -m airquality collect-air --delay 0.4` | files, rows, guard trips | **1,181 requests → 662 files, 436,691 rows, 6.3 MB; 519 months recorded empty; 0 truncations, 0 row-count mismatches** | Yes. `x-tier: full` on every response, so the personal key was in use |
| 2026-11-23 | When does PM2.5 actually start at each station? | collected record + January bulk files (2009, 2013, 2017, 2021, 2025) | first PM2.5 hour | site_113 2015-03-23, site_115 2015-03-23, site_272 2015-03-28, site_276 2015-05-12, **site_114 2011-06-06**; the 2009 and 2013 files carry gases only | The P0 spans were station-lifetime, not PM2.5 spans. `train_start` corrected |
| 2026-11-23 | How usable is the frozen test window (2024-09 → 2025-08)? | site_113 PM2.5, hourly | rows, coverage, usable days | **6,303 of 8,760 hours (71.9%), 264 days with ≥18 h**; Jan-Mar 2025 empty at all five stations, and the 2025-01 bulk export holds 3,507 rows for all 558 stations | A source-wide hole, not a station problem. **Open Gate 1 decision** |
| 2026-11-23 | Is the default weather model really the reanalysis? | `best_match` vs `archive-api`, 2023-03 / 2024-01 / 2025-07 | identical hour-values | **8,928 of 8,928 identical (100%)**, all four variables | Confirmed in-repo, three separate months |
| 2026-11-23 | Is the explicit model different? | `models=gfs_seamless` vs reanalysis, same windows | identical, mean abs diff | **33 of 6,696 identical excluding precipitation (0.5%)**; \|ΔT\| 3.2-4.6 °C, \|ΔRH\| 23-54 points, \|ΔWS\| 2.2-5.8 km/h | Yes — the only candidate worth testing further |
| 2026-11-23 | Does `lead_time` select a run? | `previous-runs-api`, leads 0/6/12/24/48/72 over 2025-06-01→11 | identical values | **identical across every lead time AND identical to `historical-forecast`** | No. It is not a lead |
| 2026-11-23 | What is the effective lead of the stitched series? | 25 `single-runs-api` runs (T-72h…T+72h, 6-hourly) vs stitched `gfs_seamless`, T = 2026-05-01Z | lead distribution | leads 0,1,2,3,4,5 → 20,22,20,23,22,21 hours; **128 of 133 unique matches (96.2%)**; 12 hours matched no run; isolated coincidental matches at 16/37/64/77/108 h | **The stitched series uses the first 0-5 h of each 6-hourly run.** W2 is available only for horizons 1-5 |
| 2026-11-23 | Do the two independent pipelines agree with XKDR? | Vonter hourly AQI, name-matched, 2017-2023; OpenAQ, 3 sensors, 2017-2026 | paired hours, Spearman, median abs diff | Vonter: **54,649 pairs, ρ = 0.8552**; OpenAQ: **28,446 pairs, ρ = 0.9811, median abs diff 1.47 µg/m³, mean −0.81** | Both agree. The OpenAQ statistic is the strongest external validation the project has |
| 2026-11-23 | FAILED: OpenAQ request paths | `GET https://api.openaq.org/v3/v3/sensors/…` | HTTP status | **404** — `base_url` already ends in `/v3` and the config path repeated it | Fixed in `configs/config.yaml`, not by patching around it in code |
| 2026-11-23 | Is the NOAA GFS archive a practical W2 source? | NCEP/NCEI product documentation (no download attempted) | format, volume, coverage | GRIB2 per cycle; **~82.5 GB/day** at 0.25°; NCEI online 0.25° forecasts ≈ 2 years, 0.5° history tape-order | Dropped: needs a GRIB reader and three orders of magnitude more data than the budget |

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
| 2026-11-21 | **Independent re-verification session** (technical supervisor; separate from the P0 probes) | `docs/gates/gate_0_review.md` Appendix B — endpoint list, demo-key behaviour, `User-Agent` requirement, W2 model identity, station names, test-window availability | This is the session that produced corrections A1–A8. The original P0 entries above are unchanged |
| 2026-11-21 | `GET /v1/stations` (personal key, with `User-Agent`) | 200, 558 stations, `truncated: false`; coordinates written into `configs/config.yaml` |
| 2026-11-21 | `python -m venv .venv` (P1) | venv created on Python 3.15.2 |
| 2026-11-21 | `pip install pandas numpy scikit-learn matplotlib plotly requests joblib python-dotenv pyyaml pyarrow duckdb streamlit pytest ruff tzdata` | 55 distributions installed, every one a cp315 wheel — no source builds. Then `pip freeze > requirements.txt` |
| 2026-11-21 | `pip install -e . --no-deps` | editable install succeeds; `python -m airquality` works without setting `PYTHONPATH` |
| 2026-11-21 | `python -m pytest -q` | **45 passed** in 2.9 s (first run: 44 passed, 1 failed — my own over-broad "no absolute path" regex rejected legitimate API paths like `/v1/meta`; the test was rewritten to check the `paths:` section, not the whole file) |
| 2026-11-21 | `ruff check .` | **All checks passed** (after fixing 5 × E501 and 1 × UP035) |
| 2026-11-21 | `python -m airquality --help`, `config`, `validate` | all exit 0; `validate` prints `configuration OK` |
| 2026-11-22 | `python -c "from airquality.io import api_key; …"` (D1 proof) | `USING DEMO KEY? False`, `KEY LENGTH: 47` — the `.env` key is now the key in use; the value was never printed |
| 2026-11-22 | `python -m pytest -q` (after the P1 fix round) | **55 passed** in 3.69 s — 45 before, 10 new tests |
| 2026-11-22 | `ruff check .` and `ruff check --target-version py315` | `All checks passed!` for both — py315 is a valid target for ruff 0.17.6 |
| 2026-11-23 | `python -m airquality collect-weather --delay 0.5` | 17 reanalysis years (146,088 rows) + 3 forecast years (23,376 rows), 20 requests, every variable non-null |
| 2026-11-23 | `python -m airquality collect-air --delay 0.4` | **662 files written, 519 empty months recorded, 436,691 rows, 1,181 requests**, no guard fired (≈23 min) |
| 2026-11-23 | `python -m airquality audit --only weather` | `reports/audit/weather_tiers.md` + `.json` + `_leads.csv`; 25 single runs + 3 comparison months |
| 2026-11-23 | `python -m airquality audit --only stability` | `reports/audit/station_stability.md`; downloaded 5 January bulk files (38 KB-3.8 MB), read with DuckDB |
| 2026-11-23 | `python -m airquality audit --only air` | `air_coverage.md` + 34-row `air_coverage.csv`; per-year table for all six series, station comparison regenerated from `/v1/stations` |
| 2026-11-23 | `python -m airquality collect-openaq` | `reports/audit/cross_checks.md`; Vonter 54,649 pairs ρ=0.8552, OpenAQ 28,446 pairs ρ=0.9811 |
| 2026-11-23 | `python -m pytest -q` / `ruff check .` (after P2) | **92 passed in ~12 s** (55 → 92, +37 tests); `All checks passed!` |

---

## Phase checklist

- [x] **P0** Research and plan — 2026-11-20 (this file)
- [x] P1 Scaffold and environment — 2026-11-21 (config, I/O guards, CLI, 45 offline tests, ruff clean, CI workflow)
- [x] P2 Data acquisition, audit, station selection → **Gate 1** — 2026-11-23 (data, four audit reports, 92 tests; verdict pending)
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
| 3 | **W2 is not deployable.** Measured in P2 (2026-11-23): the free archived-forecast series has an effective lead of **0-5 h** only (`reports/audit/weather_tiers.md`), and it exists only from 2023-01 | W2 models train on 2023+ only; features beyond h = 5 would be look-ahead | **Measured answer:** report W0/W1 on the full record, then a 2023-01 → 2025-08 comparison of W0 vs W1 vs **W2-deployable (h ≤ 5)** vs W3 oracle; run the all-horizon W2 only as a labelled diagnostic. Plan in `reports/audit/weather_tier_plan.md`, awaiting sign-off | If the supervisor prefers, drop W2 entirely and report the measured non-availability as the finding |
| 4 | **ODbL contamination** if Vonter-derived data is committed | Licence infection of public artifacts | All committed artifacts derive from CC BY 4.0 XKDR; anything Vonter-derived stays git-ignored | Any artifact of unclear provenance is excluded from the repo |
| 5 | **Workstation limits** (8 GB RAM, no GPU, 500 MB+ per-year files) | Memory blowups; slow iteration | Parquet column pruning, downcast dtypes, DuckDB pushdown, fetch in month-sized chunks; benchmark on horizons 1/3/6/12/24 before running all 24 | If a benchmark fold needs >4 GB, reduce the feature matrix before reducing model quality |
| 6 | **Archify installation** (Node v24.21.0 present; v3.2.0 confirmed, Apache-2.0) | P8 blocker if it fails | Confirmed: repo Apache-2.0, latest release **v3.2.0 (2026-10-19)**, `llms.txt` installed via `npx skills add`, `ARCHIFY_UPDATE_CHECK_DISABLED=1` | If it cannot run, hand-author SVG/HTML diagrams with identical content and log it |
| 7 | **Small model differences** making "why this model" arbitrary | Weak interview answer | Moving-block bootstrap on validation errors; if differences are not significant, say so | — |
| 8 | Test-set leakage by habit (re-running after tuning) | Invalidates the whole evaluation | Frozen split file + checksum; P7 run once; no tuning after | — |
| 9 | **XKDR publishes data "as received"** — preliminary, not validated by XKDR, no warranty | A reader could treat forecasts or "exceedance" counts as regulatory or health advice | Carry XKDR's verbatim no-warranty sentence in the README, the model card and the app's data-and-limits page; state that readings are preliminary and that the app is a demonstration | Any wording that implies regulatory or health authority is removed before Gate 3 |
| 10 | **Silent partial data** — a truncated 200 response or an empty multi-station query looks like success | Corrupted training set discovered weeks later | `io.assert_not_truncated` + `io.assert_rows` + a row-count equality check against `x-row-count`; collectors query one station, one parameter, one month at a time | Any collector that cannot prove completeness aborts the run rather than writing a partial file |
| 11 | **The frozen test window is only 72% covered.** 2024-09 → 2025-08 has 6,303 of 8,760 hours at `site_113` (264 usable days) because Jan-Mar 2025 is empty at **every** station | Test metrics would average over 9 months and a 3-month hole, silently | Report the window's coverage with every metric and the missing months named; **open Gate 1 decision**: keep the window, or move it to 2023-09 → 2024-08 (complete 12 months, still contains a winter) | If the supervisor keeps the window, no metric may be reported without its coverage |
| 12 | **PM2.5 begins 2015, not 2009**, at four of five stations (site_114 excepted) | A 2009 `train_start` would place walk-forward folds in empty years; the usable record is ~10.5 years, not 16.7 | Corrected `train_start` to 2015-01-01 with the bulk-file evidence; state the effective record length in the README and model card | If a model needs more history than 2015-2025 offers, add site_114 (2011+) as a robustness check rather than lengthening the primary record |
| 13 | **Instrument ceiling at 999.99 µg/m³** and long gaps at the backups (site_114: 4,010 h; site_272: 2,483 h) | A ceiling is a censored value, not a measurement; a backup with a 5-month hole may not be a backup | Flag ceilings and gaps in P3 rather than deleting or capping them; report per-year to identify affected periods | If a backup's usable coverage falls below the primary's by more than 10 points, say so at Gate 2 |

---

## Questions only you can answer

All five were raised at Gate 0 and are resolved as of 2026-11-21. Kept here as the record of what was asked.

1. **XKDR key.** ~~Should I build against the demo key or wait for a real one?~~ **Answered: the key is configured** in `.env` as `XKDR_API_KEY`, and since 2026-11-22 the code loads that file at import (`config.load_env_file`, `override=False`) so the key is genuinely the one in use — verified by `USING DEMO KEY? False`. **The key's value is never read, printed or committed by the implementer.** The demo-key restriction was also corrected (A1): it limits rows and bulk-file months, not years.
2. **OpenAQ key.** ~~Do you want one for cross-validation?~~ **Answered: supplied** (`OPENAQ_API_KEY`). Cross-validation is in scope for P2, as a sampling check only.
3. **Station.** ~~Do you accept Delhi, Shadipur (site_113)?~~ **Answered: approved**, with `site_115`/`site_114` as same-city backups and Lucknow/Kanpur for cross-city robustness.
4. **Commit policy for derived data.** ~~May a small CC BY 4.0 derived sample be committed?~~ **Answered: approved**, with attribution. Still bounded: no raw data, no Vonter-derived artefact, nothing large.
5. **Git identity.** **Answered:** `Gurjot-Singh-01 <jotdoraha510@gmail.com>`, already configured globally. The assistant does not run Git in P1; the owner commits.

---

## Resume instructions

1. Read this file and `AGENTS.md` first. Do not redo P0 or P1.
2. Environment: `.venv` exists (Python 3.15.2). Re-activate with `.venv\Scripts\Activate.ps1`; rebuild with `scripts/setup.ps1` if needed. Versions are pinned in `requirements.txt`.
3. Raw data lives in `data/raw/` and is **git-ignored**. `_probe/` is git-ignored too.
4. Do **not** re-run `_probe/extract_station_pm25.py` (slow, broken, superseded).
5. Do not touch the final test set before P7.

## P1 execution note (2026-11-21)

Delivered: `src/airquality/` (config, io guards, 12 phase stubs, CLI), `configs/config.yaml`
(every tunable, station coordinates from `/v1/stations`), `tests/` (45 offline tests),
`docs/` (data sources, data dictionary, model card, evaluation report stub, learning notes),
`scripts/setup.ps1`, `scripts/run_pipeline.ps1`, `scripts/run_app.ps1`,
`.github/workflows/ci.yml`, `README.md`, `LICENSE`, `CHANGELOG.md`, `.python-version`,
`.gitattributes`.

Real output, this session:

```
$ python -m pytest -q
.............................................                            [100%]
45 passed in 2.87s

$ ruff check .
All checks passed!

$ python -m airquality validate
configuration OK: <project>\configs\config.yaml
```

No test touches the network. `pytest` mocks the two HTTP failure modes with a four-line
`FakeResponse`, so the guards are tested without a single request.

Deviations from the P1 prompt's tree (all recorded in the decision log):

- `data/raw|interim|processed/README.md` added next to the `.gitkeep` files; those folders are
  git-ignored, so the READMEs exist for the owner on disk and explain each layer.
- `data/app/README.md` is committed alongside its `.gitkeep` because that layer *is* committed.
- `collect_openaq.py` added as a stub — the owner supplied an OpenAQ key, and the phase `P2`
  contract is clearer if the cross-check has a module from the start.

### P1 fix round (2026-11-22)

The supervisor's P1 review found eight defects (`docs/gates/p1_fix_prompt.md`,
`docs/progress/P1_progress.md` §4). All are closed: `.env` is loaded at import (D1), the
status file no longer implies the key is visible (D2), `downcast()` now does what its docstring
says and leaves inexact float columns at 64-bit (D3), the key env-var name and demo key come
from `configs/config.yaml` only (D4), ruff targets `py315` (D5), CI has a `fail-fast: false`
matrix over 3.15/3.13 with `allow-prereleases` on `ubuntu-24.04` (D6), `collect-openaq` is a
registered command (D7), and `docs/progress/` now carries the phase trail (D8). Evidence is in
`docs/progress/P1_progress.md`.

Known gaps, honestly: `pip install -e .` warns that `project.license` as a table is deprecated
(fixed by using the SPDX string); the CI workflow has never run, because there is no remote
until P9, so Python 3.15 availability on the runner is UNVERIFIED.

## P2 execution note (2026-11-23)

**Delivered.** Real collectors (`collect_air.py`, `collect_weather.py`, `collect_openaq.py`),
three audit modules (`audit_air.py`, `audit_stability.py`, `audit_weather_tiers.py`), four
committed reports under `reports/audit/`, the W0-W3 plan, 37 new offline tests, and a CLI where
`collect-air`, `collect-weather`, `collect-openaq` and `audit` actually run.

**Collected.** 1,181 guarded requests → 662 monthly Parquet files, 436,691 air rows (6.3 MB),
17 reanalysis years (146,088 rows) and 3 archived-forecast years (23,376 rows). 519 empty
months are recorded as facts with a reason. No truncation, no row-count mismatch.

| Series | Files | Rows | Span (naive IST) | Coverage | Size |
|---|---|---|---|---|---|
| site_113 PM2.5 | 124 | 81,965 | 2015-03-23 → 2025-09-01 | 85.0% | 1.22 MB |
| site_113 PM10 | 60 | 40,852 | 2020-07-08 → 2025-09-01 | 77.7% | 0.61 MB |
| site_114 PM2.5 | 156 | 98,299 | 2011-06-06 → 2025-09-01 | 74.8% | 1.48 MB |
| site_115 PM2.5 | 116 | 76,745 | 2015-03-23 → 2025-09-01 | 79.6% | 1.14 MB |
| site_272 PM2.5 | 85 | 54,927 | 2015-03-28 → 2025-09-01 | 78.3% | 0.81 MB |
| site_276 PM2.5 | 121 | 83,903 | 2015-05-12 → 2025-08-29 | 87.0% | 1.05 MB |

**Real output, this session:**

```
$ python -m airquality collect-air --delay 0.4
collected 662 new files, 0 existing, 519 empty months, 436691 rows total, 1181 requests

$ python -m pytest -q
92 passed

$ ruff check .
All checks passed!
```

**Three findings worth more than the row counts.** (1) PM2.5 starts in 2015, not 2009 — the
P0 span was the station's lifetime, not the pollutant's. (2) The free archived-forecast series
has a measured effective lead of 0-5 h, so half the planned weather ablation is not deployable;
`weather_tier_plan.md` proposes how to report that honestly. (3) Vonter and OpenAQ assign
different station ids than XKDR, so name matching is mandatory — an id join compared the wrong
station and reported the primary as absent.

**Not proven.** No cleaning, no features, no splits, no model. CI still has not run. The W2
measurement rests on one anchor date; the mechanism is structural but a second anchor would
strengthen it.

## Gate summaries

- **Gate 0 — 2026-11-21:** plan approved with conditions (corrections A1–A8 applied). Owner
  supplied the XKDR and OpenAQ keys, accepted `site_113`, and approved small CC BY 4.0 derived
  samples in the repository.
- **Gate 1 — 2026-11-23:** data collected and audited; **awaiting the supervisor's verdict**.
  Source and station recommendation unchanged (`site_113`, XKDR PM2.5, 2015-03 → 2025-09). Two
decisions are owed: the test window's empty Q1 2025, and the W0-W3 reporting plan.
