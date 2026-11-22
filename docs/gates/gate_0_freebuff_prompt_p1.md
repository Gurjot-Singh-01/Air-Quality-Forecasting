# Implementation Prompt — Phase P1 (Scaffold & Environment) + P0 Corrections

**Send this to Freebuff verbatim.** It is self-contained: Freebuff does not need this
conversation, and it must not read `docs/gates/gate_0_review.md` to know what to do — though
it is welcome to read it for context.

**Owner action required before this prompt is sent:** reply `APPROVED` to the Gate 0 review.
The XKDR API key is **not** required to start.

---

## 1. Context

**Project.** `Air Quality Forecasting` — a portfolio-grade system forecasting hourly PM2.5
(µg/m³) at one CPCB ground station for horizons 1–24 h, answering one central question:
*how much of tomorrow's PM2.5 can be predicted from pollution history alone, and what do
weather forecasts add beyond that?*

**Location.**
`C:\Users\AETHER\My Programs\Python Programs\My python programs\Personal\Projects\Air Quality Forecasting`

**Current state (verified 2026-11-21).**
- P0 is complete and committed as a single commit (`0310901`). The repository contains only
  `AGENTS.md`, `CLAUDE.md`, `PROJECT_STATUS.md`, `.gitignore`, `.github/copilot-instructions.md`
  and a git-ignored `_probe/` scratch folder.
- **There is no `src/`, `configs/`, `tests/`, `data/`, `docs/` (beyond `docs/gates/`),
  `models/`, `notebooks/` or `app/` yet.** P1 creates the skeleton of these.
- Python 3.15.2 is installed and is the pinned version. **No virtual environment exists yet.**
- The XKDR public demo key works and is already known to the project; a personal key may or may
  not exist yet. P1 must work without any key.

**Facts established by the supervisor's independent verification (2026-11-21) that P1 must
respect:**

| Fact | Consequence for P1 |
|---|---|
| The XKDR `Authorization: Bearer <key>` header is required for `/v1/measurements` | `config.py` must load the key from the environment and must not hardcode it |
| The XKDR demo key caps queries at **10,000 rows** and returns HTTP 200 with `x-truncated: true` | `io.py` must expose a helper that asserts `x-truncated == false` and checks `x-row-count` |
| A multi-station query (`station=a,b,c`) returns **HTTP 200 with 0 rows** | `io.py` must assert a non-zero row count; collectors query one station at a time |
| `collected_at` is a **naive IST** timestamp (`/v1/meta.timezone_note`); Parquet stores it as `TIMESTAMP` with no offset | `io.py`/`config.py` must define the IST→UTC conversion in exactly one place, with `Asia/Kolkata` explicit |
| The XKDR licence requires the credit line *"India Air Quality Database, XKDR Forum"* plus the upstream sources (CPCB CAAQMS, US Dept of State via AirNow), and the citation form *"XKDR Forum (2026). India Air Quality Database. https://airquality.xkdr.org"* | `docs/data_sources.md` must exist in P1 with this text verbatim |
| XKDR states: *"No warranty … published as received from the monitoring networks, which themselves label readings preliminary and not fully validated, and it has not been validated by XKDR for regulatory, legal or health decisions."* | This must be recorded in `docs/data_sources.md` and in `PROJECT_STATUS.md` now, so it is not forgotten when the app is built |
| The repo `LICENSE` is **MIT for the code**; the **data** stays CC BY 4.0 | `LICENSE` and `docs/data_sources.md` must state this distinction explicitly |

**A note on the previous session's tool:** the P0 commit is signed *"Generated with Codebuff"*.
That is fine and needs no change. Do not rewrite history.

---

## 2. Objective

Deliver a **runnable, tested project skeleton** plus the **P0 documentation corrections**, so
that P2 (data acquisition) can begin immediately afterwards without any further setup work.

Two deliverables, in order:

- **Task A — P0 corrections** to `PROJECT_STATUS.md` and `_probe/README.md` (§3). Small, but
  they must land *before* P1's scaffolding, because the config file and the data-source
  documentation are written against the corrected facts.
- **Task B — the P1 scaffold** (§4).

---

## 3. Task A — P0 corrections (do this first)

Apply the corrections below to `PROJECT_STATUS.md` and `_probe/README.md`. **Append-only where
the file's own rules require it:** do not delete existing log entries; add new entries and
amend specific factual statements in place, and note each amendment in the decision log and
execution log with today's date (2026-11-21).

Every correction below was verified by the supervisor against live endpoints on 2026-11-21.

### A1 — The demo-key restriction is misstated (two files)

- `PROJECT_STATUS.md`, in the blockers list and in the XKDR row of the data source registry.
- `_probe/README.md`, in the note about the demo key.

**Current (incorrect):** the demo key "works for 2024 only" / "is restricted to 2024 files".

**Correct:** the demo key's **measurements API (`/v1/measurements`) serves every year**, capped
at 10,000 rows per query. Only **bulk Parquet downloads (`/v1/files/...`) are limited to 2024**;
a non-2024 month file returns HTTP 403 with `{"error": "demo_key"}`. Verified: `site_113`
PM2.5 returned 8,215 rows for 2023, 8,501 for 2024 and 3,513 for 2025 with the demo key.

**Also update:** the blocker list. The XKDR key is **no longer a blocker for P2** — it is
wanted for bulk Parquet and for reproducibility, and the owner is registering for it, but
P2 proceeds with the demo key in the meantime. Reflect that in "Where we are" → "Blockers".

### A2 — Station table: two stations are misnamed

- `site_5964` is **not** "Worli, Mumbai – MPCB" with a "2017+" record. It is
  **"Ghatkopar, Mumbai – BMC"**, record **2023-11-14 → 2025-09-01**.
- `site_5678` is **not** "Silk Board, Bengaluru – KSPCB" with a "2017+" record. It is
  **"RVCE-Mailasandra, Bengaluru – KSPCB"**, record **2022-12-14 → 2025-09-01**.

The 2024 coverage numbers for both rows are correct — leave them alone. The other 12 station
names in the table are correct. Derive names from the station metadata, never from memory.

### A3 — The W2 weather tier needs a new decision-log entry

Add a decision-log entry dated 2026-11-21 recording:

- The Open-Meteo Historical Forecast API's **default** (`best_match`) model returns values
  **byte-identical to the reanalysis** served by the Historical Weather API — verified
  identical on 744/744 hourly rows for 2024-01 across temperature, wind speed, relative
  humidity and precipitation, and on 24/24 rows for 2025-10-20. Using the default as the W2
  tier would make W2 an oracle in disguise and introduce look-ahead leakage.
- The `previous-runs-api` is likewise identical to reanalysis for historical dates, and its
  `lead_time` parameter does **not** change the returned values (0/6/12/24/48 h all identical).
- The `single-runs-api` archives genuine per-run forecasts but only from about **2026-04-02**.
- Genuine archived forecast series therefore exist only via an **explicit `models=`** parameter:
  `gfs_seamless` (all variables non-null from about 2023) and `ecmwf_ifs04` (temperature, wind,
  precipitation, pressure from about 2023; relative humidity only from about 2025). Verified:
  `gfs_seamless` differs from reanalysis on 0/744 identical rows with mean |ΔT| ≈ 3.2–4.6 °C.
- **Decision:** W2 will be built from an explicit model only, never the default; the W2 window
  is **2023-01 → 2025-08**; the effective-lead caveat of the stitched series will be measured
  and documented in P2; the W2/W3 ablation is reported as a **windowed, explicitly labelled**
  secondary ablation.

Also amend the data source registry's W2 row and the risk register's kill criterion #3 (which
currently assumes a 2017+ W2 window).

### A4 — The final test window is wrong

`PROJECT_STATUS.md` currently describes the final test set as "the most recent 12 months
(≈2024-09 → 2025-09)". Verified: `site_113` has **no data at all for January, February and
March 2025**, and only **24 rows in September 2025**.

- The final test set is **2024-09-01 → 2025-08-31 inclusive** (12 complete months, containing
  one full winter: December 2024, January 2025, February 2025).
- Training data runs **2009-01-01 → 2024-08-31** (about 15.7 years).

### A5 — The exceedance metric needs a decision-log entry

Add a decision-log entry dated 2026-11-21 recording: the Indian NAAQS 24-hour PM2.5 standard
is **60 µg/m³** (CPCB notification, 18 November 2009 — annual 40 µg/m³). Because that is a
**24-hour average**, the primary exceedance target will be the **24-hour mean** of PM2.5
exceeding 60 µg/m³. The instantaneous hourly value above 60 µg/m³ may be reported separately
as an "instantaneous" metric but must **not** be described as a NAAQS exceedance, because at
Shadipur the hourly median alone is 98 µg/m³.

### A6 — Record the XKDR no-warranty notice

Add to the data source registry's XKDR row and to the risk register: *"No warranty. The data
is provided as is, published as received from the monitoring networks, which themselves label
readings preliminary and not fully validated, and it has not been validated by XKDR for
regulatory, legal or health decisions."* This must reach the README, the model card and the
Streamlit app's data-and-limits page later — record it now so it is not lost.

### A7 — Append the supervisor verification session to the execution log

Add a row dated 2026-11-21 recording what was independently verified and how (the endpoint
list is in `docs/gates/gate_0_review.md` §Appendix B). Label it as an independent
re-verification session, distinct from the original P0 probes. Do not delete or rewrite the
original P0 execution log.

### A8 — Update "Where we are"

Set the status to reflect that Gate 0 has been reviewed and approved with conditions by the
technical supervisor, that P1 is starting, and that the XKDR key is wanted but not blocking.

---

## 4. Task B — the P1 scaffold

### 4.1 Files to create

```
<project>/
├── README.md                     (stub: title, one-paragraph overview, the central question,
│                                  status line "under construction", licence split, licence badge)
├── LICENSE                       (MIT — code only. Say so in the first line.)
├── CHANGELOG.md                  (Keep a Changelog format; entry: "0.1.0 - P0/P1 scaffold")
├── .python-version               (3.15.2 — one line, no trailing newline issues)
├── .gitattributes                (text=auto eol=lf for code; *.ps1 text eol=crlf; *.parquet binary)
├── .env.example                  (XKDR_API_KEY=  with a comment saying it is optional and
│                                  where to get one; NO real value ever)
├── pyproject.toml                (project metadata, ruff config, pytest config)
├── requirements.txt              (PINNED versions — the single lock file)
├── configs/
│   └── config.yaml               (every tunable: paths, lags, rolling windows, horizons,
│                                  season definitions, thresholds, station id, split dates)
├── src/airquality/
│   ├── __init__.py
│   ├── config.py                 (load config.yaml + env; typed accessors; no magic numbers)
│   ├── io.py                     (paths, Parquet read/write helpers, API request helper)
│   ├── collect_air.py            (stub with a clear docstring — real implementation in P2)
│   ├── collect_weather.py        (stub — real implementation in P2)
│   ├── validate.py  clean.py  features.py  splits.py
│   ├── baselines.py  models.py  train.py  evaluate.py
│   ├── intervals.py  forecast.py
│   └── cli.py                    (python -m airquality <command>)
├── scripts/
│   ├── setup.ps1                 (create venv, install requirements)
│   ├── run_pipeline.ps1          (stub)
│   └── run_app.ps1               (stub)
├── tests/
│   ├── conftest.py
│   ├── test_config.py
│   ├── test_io.py
│   └── test_cli.py
├── notebooks/
│   └── .gitkeep                  (or a README stub — notebooks come in P3/P5)
├── data/{raw,interim,processed}/  (each with a .gitkeep and a one-line README explaining
│                                  the layer; all three remain git-ignored)
├── data/app/                     (empty for now; committed in P8 — add a .gitkeep)
├── models/                       (.gitkeep + README noting model artefacts are git-ignored)
├── reports/figures/              (.gitkeep)
├── docs/
│   ├── data_sources.md           (REQUIRED IN P1 — see 4.3)
│   ├── data_dictionary.md         (stub)
│   ├── model_card.md              (stub)
│   ├── evaluation_report.md       (stub)
│   ├── learning/                  (01_p0_p1.md — see 4.5)
│   ├── architecture/              (empty; P8)
│   └── gates/                     (already exists — the supervisor's Gate 0 review)
└── .github/workflows/ci.yml       (ruff + pytest on offline data only)
```

Adjust the tree if you find a better arrangement, but **record any deviation and its reason in
the decision log** — the master prompt explicitly permits simplification with justification.
The four simplifications already agreed with the owner (Archify folder kept, notebooks thin,
`data/app/` committed, no `setup.py`) are to be preserved.

### 4.2 `configs/config.yaml` — the rules

Every number the project will ever use lives here, **except** the values that belong to the
licence text or the data itself. At minimum:

- `paths:` raw / interim / processed / app / models / reports, all relative to the project root.
- `station:` primary `site_113`, city, name, latitude, longitude, and the backups.
- `target:` parameter `PM2.5`, unit `µg/m³`, timezone `Asia/Kolkata`, storage timezone `UTC`.
- `horizons:` 1–24, plus the benchmark subset `[1, 3, 6, 12, 24]`.
- `lags:` [1, 2, 3, 6, 12, 24, 48, 168]; `rolling_windows:` [3, 6, 12, 24, 168].
- `splits:` test start/end `2024-09-01` / `2025-08-31`, `purge_gap_hours` = max lag (168) + 24,
  walk-forward fold definitions, and the calibration window for conformal intervals.
- `thresholds:` `naaqs_pm25_24h = 60`, plus the rolling window used to form the 24-hour mean.
- `weather:` tiers W0–W3, the grid cell, the variable list, and the explicit `models=` to use
  for W2.
- `data:` the XKDR base URL, the endpoint paths, `max_rows_per_query = 10000`, and the chunk size.
- `api:` key names (`XKDR_API_KEY`) and timeouts, with the demo-key fallback documented.

`config.py` must load it with `pathlib`, resolve every path relative to the project root
(never an absolute path, never a hardcoded string), and expose it as typed objects. Add a
`validate` subcommand that checks the config is internally consistent (e.g. the test window
does not overlap the training window; the purge gap is at least max lag + 24).

### 4.3 `docs/data_sources.md` — required in P1

This file must exist before any data is committed (P2 onward). It is the licence record.

For **each** source: name, URL, licence and its exact terms, what may and may not be
redistributed, the required attribution text verbatim, and the provenance of anything derived
from it.

For XKDR, include verbatim:

- Licence: *"The compilation is released under Creative Commons Attribution 4.0: use it for
  anything, including commercial work, and credit India Air Quality Database, XKDR Forum
  together with the sources, the Central Pollution Control Board's Continuous Ambient Air
  Quality Monitoring network and the US Department of State via AirNow."*
- Citation: *"XKDR Forum (2026). India Air Quality Database. https://airquality.xkdr.org"*
- Disclaimer: *"No warranty. The data is provided as is, without warranty of any kind. It is
  published as received from the monitoring networks, which themselves label readings
  preliminary and not fully validated, and it has not been validated by XKDR for regulatory,
  legal or health decisions."*
- The timezone note: *"collected_at is a naive timestamp in Indian Standard Time (UTC+05:30)."*
- **Mark CPCB's own terms of use as UNVERIFIED** — the compilation's licence is clear, the
  upstream authority's terms are not. Do not present any of this as legal advice.

Also record: Open-Meteo (CC BY 4.0, both the archive and historical-forecast APIs, and the
explicit-model W2 caveat from A3), the Vonter ODbL-1.0 share-alike source (**nothing derived
from it may be committed; it is for internal cross-checking only, and results are reported as
aggregate statistics**), OpenAQ (optional; per-location licences, key required), and CPCB
CCR (terms UNVERIFIED; manual download only, never scripted).

### 4.4 `io.py` — the guards that matter

`io.py` is where the two silent-failure modes from verification get their home. Implement
now, even though the collectors come in P2:

- `request_json` / `request_csv` — a single HTTP entry point that sets the `Authorization`
  header when a key is present, sets a timeout, retries with backoff on 429/5xx, and raises a
  clear exception on any non-200.
- `assert_not_truncated(response)` — reads the `x-truncated` and `x-row-count` headers and
  **raises** if the response was truncated. Never silently accept a partial result.
- `assert_rows(response, expected_min)` — raises if a response contains fewer rows than
  expected. This catches the multi-station-query-returns-zero-rows trap.
- `api_key()` — reads `XKDR_API_KEY` from the environment; if absent, returns the public
  demo key **and emits a loud warning** that the demo key is row-capped and cannot fetch
  non-2024 bulk Parquet. Never hardcode a *personal* key.
- `to_utc(naive_df, column)` — the **single** place that converts naive IST to UTC, using an
  explicit `Asia/Kolkata`, with a docstring explaining why a naive localise would silently
  corrupt the data. Add a round-trip assertion helper.
- `write_parquet` / `read_parquet` helpers that write with sensible compression and downcast
  dtypes, and that never overwrite a raw file (raw is immutable).

### 4.5 `docs/learning/01_p0_p1.md`

The brief requires a learning note per phase. Write this one: what P0 and P1 did, why the
data source and station were chosen, the five interview questions this phase raises with
answers, and the main pitfalls (naive timestamps, row caps, licence obligations, the meaning
of "as received" data). Keep it concise — this is a portfolio project, so this file is part
of the deliverable, not homework.

Also start `docs/learning/interview_notes.md` with the running questions: why this source,
why this station, why this split, what leakage is guarded against, what would you do
differently.

### 4.6 `configs/config.yaml`, `scripts/*.ps1` and CI

- `scripts/setup.ps1`: create `.venv`, activate, `pip install -r requirements.txt`. Print the
  exact commands it runs. Must not require admin rights.
- `scripts/run_pipeline.ps1` and `scripts/run_app.ps1`: honest stubs for now.
- `.github/workflows/ci.yml`: run `ruff check` and `pytest` on **Python 3.15**, with **no
  network access and no secrets**. Pin the action versions. Fail the build on any lint error
  or test failure. Do not attempt to install the full data stack in CI if that is slow — but
  do install everything the tests import.

---

## 5. Constraints — what must not happen

1. **Do not run any Git command.** No `git add`, `git commit`, `git push`, `git checkout`,
   `git stash` or branch operation. The owner handles all Git. When you finish, list the files
   you created and changed and give the owner the exact commit command to run.
2. **Do not push, tag, deploy or create a remote.** Not even a dry run.
3. **Do not re-run `_probe/extract_station_pm25.py`.** It is slow and broken. Leave it in
   place as a record of what was tried; note in the probe README that it must not be re-run.
4. **Do not download real data in P1.** P1 builds the skeleton; the collectors arrive in P2.
   If you need a fixture, generate a small **synthetic** one — never a slice of raw data.
5. **Do not hardcode any key, token, password or absolute path.** Keys come from the
   environment; paths come from `config.yaml` relative to the project root.
6. **Do not add a dependency** that is not already justified. Core set: pandas, numpy,
   scikit-learn, matplotlib, plotly, requests, joblib, python-dotenv, pyyaml, pyarrow,
   duckdb, streamlit, pytest, ruff. lightgbm and xgboost are permitted (P5) — record the
   reason in the decision log if you add them now. Every new dependency needs a decision-log
   entry explaining why.
7. **Do not touch the final test set.** The test window (2024-09-01 → 2025-08-31) is
   configuration for now. No data exists yet; do not fetch it.
8. **Do not modify `_probe/` artefacts** except to correct the demo-key sentence in
   `_probe/README.md` (A1) and, if you wish, to note in `_probe/README.md` that
   `xkdr_audit.py` contains stale candidate labels and that the authoritative 14-station
   table lives in `PROJECT_STATUS.md`. **Do not delete** any probe file.
9. **Do not create documentation that duplicates `PROJECT_STATUS.md`.** The status file is the
   single source of truth for status, decisions, risks and logs.
10. **Do not rewrite `AGENTS.md`.** It is correct as it stands.

---

## 6. Testing requirements

The skeleton tests must be real tests, not smoke assertions. At minimum:

- `test_config.py`
  - `config.yaml` loads; every documented key is present.
  - Every path resolves under the project root; no absolute paths appear in the file.
  - The test window does not overlap the training window.
  - The purge gap is ≥ max lag + horizon.
  - The 24-hour rolling window used for the exceedance target is 24.
- `test_io.py`
  - `to_utc` converts a known naive IST timestamp to the correct UTC instant, and the
    round-trip is stable.
  - A timestamp at 2024-01-01 00:00 IST becomes 2023-12-31 18:30 UTC — assert this exact value.
  - `assert_not_truncated` raises when the `x-truncated: true` header is present, and does not
    raise when it is `false`.
  - `assert_rows` raises on a zero-row response.
  - `api_key()` returns the demo key and warns when no personal key is set.
- `test_cli.py`
  - `python -m airquality --help` exits 0.
  - `python -m airquality config` prints the resolved configuration.
  - `python -m airquality validate` exits 0 on the shipped config and exits non-zero on a
    deliberately broken config (e.g. test window before the training window).
- **No test may touch the network.** Mock or avoid the network entirely.

Then run, and paste the real output:

```powershell
.\.venv\Scripts\Activate.ps1
python -m pytest -v
ruff check .
```

**If any test fails, report the failure honestly with its output. Do not weaken or delete a
test to make the suite green.**

---

## 7. Acceptance criteria

P1 is complete only when **all** of these are true and demonstrated with output:

1. `python -m venv .venv` succeeds on Python 3.15.2; `pip install -r requirements.txt`
   resolves and installs without building from source.
2. `python -m airquality --help`, `python -m airquality config` and
   `python -m airquality validate` all run successfully.
3. `pytest` passes with **zero** failures and **zero** errors.
4. `ruff check .` is clean.
5. No file contains a hardcoded absolute path, a real API key, or a secret.
6. `configs/config.yaml` contains every tunable listed in §4.2, and no numeric literal that
   the project will later need to tune appears anywhere in `src/`.
7. `docs/data_sources.md` exists and contains the XKDR attribution, citation and disclaimer
   text **verbatim** as given in §4.3, plus the UNVERIFIED marking for CPCB's terms.
8. `README.md`, `LICENSE` and `CHANGELOG.md` exist and state the MIT-for-code / CC BY 4.0-for-data
   split.
9. All eight P0 corrections (A1–A8) are applied and visible in `PROJECT_STATUS.md`.
10. `PROJECT_STATUS.md` is updated: "Where we are" reflects P1 in progress/complete; the
    decision log has the three new entries (W2 tier, exceedance metric, test window); the risk
    register has the XKDR no-warranty entry; the execution log has the 2026-11-21
    re-verification entry; the phase checklist has P1 ticked with the date.
11. `.github/workflows/ci.yml` exists and is a valid workflow that would run `ruff` and
    `pytest` on Python 3.15 with no network and no secrets.
12. `docs/learning/01_p0_p1.md` and the start of `docs/learning/interview_notes.md` exist.
13. `git status` (read-only inspection only) shows **no** raw data, no `.env`, no `.venv`,
    no `__pycache__`, and no `models/*.joblib`.

---

## 8. Reporting requirements

Report back with:

1. **Files created and changed** — a full list, grouped by "created" and "modified", with a
   one-line purpose for each new source file.
2. **Design decisions** — anything you chose differently from this prompt, and why. Include
   any deviation from the directory tree and any config key you renamed.
3. **Commands run and their results** — the actual output of the venv creation, the install,
   `pytest -v` and `ruff check .`. Paste the real output, including the summary lines. If
   something failed, say so and explain.
4. **Test results** — the pass/fail count and the names of any tests that were skipped or
   marked `xfail`, with the reason.
5. **Known limitations** — anything incomplete, stubbed, or deferred to P2, and anything you
   were unsure about.
6. **Unresolved issues** — anything that needs the owner's decision or a human action.
7. **The commit command for the owner** — a single `git add`/`git commit` pair with a
   conventional-commit message, using the git identity the owner configured
   (`Gurjot-Singh-01 <jotdoraha510@gmail.com>`). Do not run it.

**Never claim success without evidence.** If a test fails, say it fails and show the output.
A reported failure is useful; a falsely reported pass is worse than no report at all.

---

## 9. After P1

The next phase (P2) is the data acquisition and audit phase. It carries two extra tasks that
this prompt does not cover, so that P1 stays focused:

- The **weather-tier provenance audit** (the W2 finding in A3), which measures the effective
  lead of Open-Meteo's stitched forecast series against the `single-runs-api` on 2026 data.
- The **full-record, per-year coverage audit** for `site_113` and the station-location
  stability check.

A separate P2 prompt covering both will follow once P1 is accepted.
