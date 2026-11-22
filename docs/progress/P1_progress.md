# P1 — Scaffold and environment

**Status:** complete, **with one blocking defect open** (D1 below)
**Owner actions required:** run the commit (see §4) — the commands in the implementer's report
were bash and would have failed in PowerShell
**Started:** 2026-11-21 · **Completed:** 2026-11-21
**Supervisor review:** 2026-11-21

---

## 1. What was built

**Package (`src/airquality/`)**

| Module | Purpose |
|---|---|
| `config.py` | Strict YAML loader → frozen dataclasses; `validate_config` returns every inconsistency instead of raising on the first; `PROJECT_ROOT` resolution |
| `io.py` | The two silent-failure guards, `api_key()` demo fallback, the single IST→UTC conversion, Parquet helpers, dtype downcasting |
| `cli.py` | `python -m airquality <command>`; `config` and `validate` live, eight planned commands registered as stubs |
| `collect_air.py`, `collect_weather.py`, `collect_openaq.py` | P2 stubs; the real contract is stated in each docstring |
| `validate.py`, `clean.py`, `features.py`, `splits.py`, `baselines.py`, `models.py`, `train.py`, `evaluate.py`, `intervals.py`, `forecast.py` | Phase stubs, each naming the constraint it must honour |

**Configuration and tooling:** `configs/config.yaml` (every tunable), `pyproject.toml`,
`requirements.txt` (55 pinned packages), `.python-version`, `.gitattributes`, `.env.example`,
`scripts/{setup,run_pipeline,run_app}.ps1`, `.github/workflows/ci.yml`.

**Tests:** `tests/{conftest,test_config,test_io,test_cli}.py` — 45 tests, no network.

**Docs:** `README.md`, `LICENSE` (MIT, code only), `CHANGELOG.md`, `docs/data_sources.md`,
`docs/{data_dictionary,model_card,evaluation_report}.md` (stubs),
`docs/learning/{01_p0_p1,interview_notes}.md`, `notebooks/README.md`,
`data/{raw,interim,processed,app}/README.md`, `models/README.md`.

**Corrections:** A1–A8 applied to `PROJECT_STATUS.md`; A1 plus a stale-label warning applied
to `_probe/README.md`.

---

## 2. What was verified, and how

Everything in this section was re-checked by the supervisor on 2026-11-21, independently of the
implementer's report.

| Claim | Status | How it was checked | Result |
|---|---|---|---|
| Test suite passes | **VERIFIED** | `.\.venv\Scripts\python.exe -m pytest -q` run by the supervisor | **45 passed in 6.56s** — matches the reported count |
| Lint is clean | **VERIFIED** | `.\.venv\Scripts\python.exe -m ruff check .` run by the supervisor | **All checks passed!** |
| The config loads and validates | **VERIFIED** | `python -m airquality validate` | Exit 0, `configuration OK` |
| The eight A1–A8 corrections landed | **VERIFIED** | Read `PROJECT_STATUS.md` | All present: W2 → `gfs_seamless` + 2023-01→2025-08 window; exceedance → 24-hour mean > 60; test window → 2024-09-01→2025-08-31; `site_5964` → Ghatkopar (2023-11-14); `site_5678` → RVCE-Mailasandra (2022-12-14); XKDR no-warranty risk row; demo-key experiment row; re-verification execution-log row |
| The licence record is in place | **VERIFIED** | Read `docs/data_sources.md` | XKDR licence, citation and disclaimer are **verbatim**; CPCB terms marked UNVERIFIED; ODbL handled as "nothing derived is committed"; OpenAQ scoped to aggregate statistics only |
| `requirements.txt` is CI-safe | **VERIFIED** | Read the file | 55 plain pins, **no editable-install path**, so the Linux runner cannot inherit a Windows absolute path |
| PowerShell scripts are valid | **VERIFIED** | `[Parser]::ParseFile` on all three `.ps1` files | **OK** `setup.ps1`, `run_pipeline.ps1`, `run_app.ps1` — no syntax errors |
| The IST→UTC conversion is correct | **VERIFIED** | Read `test_io.py` and the implementation | `2024-01-01 00:00` IST → `2023-12-31T18:30:00Z`; aware series are rejected rather than reinterpreted |
| The two silent-failure guards are real | **VERIFIED** | Read `io.py` + `test_io.py` | `x-truncated: true` raises `TruncatedResponseError`; a zero-row 200 raises `InsufficientRowsError`; both tested with a `FakeResponse`, no network |
| The "no absolute paths" test was **not** weakened | **VERIFIED** | Read `test_config.py` | The rewrite narrowed the check to the `paths:` section, which is correct — the old form would have rejected legitimate API paths such as `/v1/meta`. `test_escaping_or_absolute_paths_are_rejected` still covers `../outside`, `/absolute/path`, `C:/absolute/path` |
| The `.env` key is actually read at runtime | **INCORRECT** | Ran `api_key()` in the project venv with the owner's `.env` present | **It is not.** See D1 |
| CI would pass on the runner | **UNVERIFIED** | Read `.github/workflows/ci.yml`; no remote exists | `python-version: "3.15"` on `ubuntu-latest` has never been exercised. Honest, but see D6 |

---

## 3. Deviations from the plan

1. **OpenAQ was added as a stub module, a config block and a registry row** rather than being
   deferred entirely. Reasonable: it costs one file, it is not a training input, and it cannot
   affect the licence story. *Supervisor note:* its CLI command was not registered, so
   `collect_openaq.py` has no entry point (D7).
2. **`tzdata` was added as a dependency.** Justified and correct: `zoneinfo` has no IANA
   database on Windows without it, so `Asia/Kolkata` would fail on this machine and in CI.
   Decision-log-worthy — confirm it is recorded there.
3. **Two facts went into code rather than docs:** the mandatory `User-Agent` header (Cloudflare
   answers `403 error code: 1010` without one) and station coordinates sourced from
   `/v1/stations` rather than hardcoded. Both correct.
4. **`requirements.txt` is a full `pip freeze`** and `pyproject.toml` carries no versions, so
   there is exactly one place versions live. Correct, and the freeze is clean (no editable
   path).
5. **`data/{raw,interim,processed}/README.md` exist on disk but are not committed**, because
   those folders are git-ignored. Acceptable, but the layer documentation then does not ship
   with the repository.

---

## 4. Defects and open issues

### D1 — **BLOCKING.** The `.env` file is never read. `[SUPERVISOR]`

`python-dotenv==1.2.4` is installed, but `load_dotenv()` is called **nowhere** in the codebase.
`io.api_key()` reads `os.environ` only, so the key the owner placed in `.env` is ignored and
every runtime request falls back to the public demo key.

**Proof** (run by the supervisor, in the project venv, with the owner's `.env` present):

```
USING DEMO KEY? True
KEY PREFIX: aqi_demo_wbf92
RuntimeWarning: XKDR_API_KEY is not set: falling back to the public XKDR demo key...
```

**Why this blocks P2.** The demo key is capped at 10,000 rows per query and cannot download
non-2024 bulk Parquet. P2 would silently run on the demo key — the exact limitation we just
lifted at Gate 0. The warning fires, so it is *visible*, but a warning is not a fix.

**Fix.** Load the file once, at import time, without overriding a real environment variable:

```python
# config.py, after PROJECT_ROOT is defined
from dotenv import load_dotenv
load_dotenv(PROJECT_ROOT / ".env", override=False)
```

`override=False` matters: a variable set in the shell or in CI must win over the file.

### D2 — `PROJECT_STATUS.md` states the key is in use, which is currently false. `[SUPERVISOR]`

The "Questions only you can answer" section says: *"**Answered: key supplied** in `.env` as
`XKDR_API_KEY`."* That was true of the file, but not of the code. Fix D1 and the statement
becomes true; leave D1 open and the status file is making an unsupported claim, which
`AGENTS.md` rule 4 forbids.

### D3 — `downcast()` has a docstring that contradicts its code. `[SUPERVISOR]`

The docstring promises *"Values are only narrowed when the conversion is exact for this frame's
range; otherwise the column is left alone"*. The code narrows **every** `float64` column to
`float32` unconditionally; only the `int64` path checks the range.

For PM2.5 in µg/m³ this is numerically harmless — `float32` holds ~7 significant digits, far
more than the source's two decimals — so this is **not** a data-correctness bug. It is a
teaching bug: the docstring is the thing a reader (or an interviewer) will quote, and it
describes behaviour the code does not have. Either implement the exactness check or correct
the docstring to say what the code does, and state *why* unconditional narrowing is safe here.
Add a test for the behaviour you end up with.

### D4 — Two sources of truth for the API key. `[SUPERVISOR]`

`configs/config.yaml` declares `api.xkdr_key_env: XKDR_API_KEY` and `api.xkdr_demo_key:
aqi_demo_…`, but `io.py` hardcodes `XKDR_API_KEY` as a default argument and `DEMO_KEY` as a
module constant. **The config values are dead** — nothing reads them. The project's own rule
is one source of truth per fact; make `api_key()` read both from the config, or delete the
config keys. (`tests/test_io.py` imports `DEMO_KEY` directly, so it needs updating too.)

### D5 — `ruff` target-version is `py313` while the project requires `>=3.15`. `[SUPERVISOR]`

The comment says *"Ruff's newest stable target; the interpreter is 3.15.2"*, but `py313` is
not ruff 0.17.6's newest target — `py315` is accepted (verified: `ruff check --target-version
py315` exits 0). The comment is also self-contradictory. Set `target-version = "py315"` and
fix the comment.

### D6 — CI on Python 3.15 is a first-run unknown. `[SUPERVISOR]`

The implementer flagged this honestly. Since the owner pushes in P9, a red first CI run is
likely rather than possible. Cheap insurance: add `allow-prereleases: true` to
`actions/setup-python`, and/or a matrix with `fail-fast: false` on a second Python version so
one unavailable interpreter does not take the whole workflow down. Also confirm `ubuntu-latest`
has a 3.15 build at all — `ubuntu-24.04` is safer than `ubuntu-latest` if 3.15 is missing.

### D7 — `collect_openaq.py` has no CLI entry point. `[SUPERVISOR]`

The module exists and the config block exists, but `PLANNED_COMMANDS` in `cli.py` has no
`collect-openaq` entry. Either register it or state in the module docstring that it is called
from the audit path.

### D8 — `docs/progress/` did not exist. `[SUPERVISOR]` — now created

See `docs/progress/README.md` for the convention. This file is the first entry. **Every future
phase prompt must require the implementer to write `docs/progress/PN_progress.md` and update
the index in that README.**

---

## 5. What this phase proves — and what it does not

**Proven.** The skeleton runs on Python 3.15.2; the configuration is strict, typed and
self-validating; the three silent-failure modes found during P0 verification (truncated
response, empty response, naive timestamp) are guarded in one place and covered by offline
tests; the eight Gate 0 corrections are in the status file; the licence obligations are
written down before any data is committed; and the test suite and linter are green on this
machine.

**Not proven.** Nothing has been downloaded, so **no collector has ever run against a live
API** — the guards are tested against fakes, not against the real header behaviour. The
`.env` key is not being used (D1). CI has never run. No model, no feature, no split and no
metric exists yet. The claim "the project can collect data" is currently **UNVERIFIED** — and
it becomes verifiable the moment D1 is fixed and one real request is made.

**One sentence for the README:** *the skeleton is in place and tested; the data has not yet
been fetched.*
