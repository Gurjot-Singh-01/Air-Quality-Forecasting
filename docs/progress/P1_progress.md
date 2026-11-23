# P1 — Scaffold and environment

**Status:** complete — fix round applied 2026-11-22 closes D1–D8; **supervisor re-review 2026-11-22: D1–D8 accepted; D9 fixed 2026-11-22 — P1 CLOSED, P2 may start**; **D9 fixed 2026-11-22** (see the closing section — the supervisor's finding and verdict above are unchanged)
*(this line read "complete, with one blocking defect open (D1)" until 2026-11-22, when D1 was
fixed; corrected in place and explained in the "Fix applied" section at the end)*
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
| The eight A1–A8 corrections landed | **VERIFIED** | Read `PROJECT_STATUS.md` | All present: W2 → `gfs_seamless` + 2023-01→2025-08 window; exceedance → 24-hour mean > 60; test window → 2024-09-01→2025-08-31 *(superseded 2026-11-23: the window is now 2023-09-01→2024-08-31, because Jan–Mar 2025 are empty at every station and the older window therefore had no winter)*; `site_5964` → Ghatkopar (2023-11-14); `site_5678` → RVCE-Mailasandra (2022-12-14); XKDR no-warranty risk row; demo-key experiment row; re-verification execution-log row |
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

---

## Fix applied (P1 corrections) — 2026-11-22

All eight defects from the supervisor's review (`docs/gates/p1_fix_prompt.md`) are closed.
Nothing in the supervisor's sections above was edited; the only change outside this section is
the status line, which was corrected in place and is explained there.

| Defect | What changed | Evidence |
|---|---|---|
| **D1** — `.env` never read | `config.py` gained `load_env_file()` and calls it once at import: `load_dotenv(<project root>/.env, override=False)`. A missing file returns `False` instead of raising, so a fresh clone and CI still import. `io.api_key()` is unchanged in behaviour. | `USING DEMO KEY? False`, `KEY LENGTH: 47` (key value never printed). Tests: `test_a_key_written_to_a_dotenv_file_is_picked_up`, `test_an_existing_environment_variable_beats_the_dotenv_file`, `test_a_missing_dotenv_file_is_not_an_error` |
| **D2** — status file implied the key was in use | `PROJECT_STATUS.md` now says the key is **configured** in `.env`, that the code loads it, and that the value is never read or printed by the implementer. | Read `PROJECT_STATUS.md` — "Blockers" item 1 and "Questions only you can answer" item 1 |
| **D3** — `downcast()` docstring contradicted the code | Took option **(a)**: a float column is narrowed only when `float64 → float32 → float64` reproduces every value exactly (NaN compares equal). Inexact columns stay float64. Docstring now describes that and says why PM2.5 symptoms narrow in practice. | Tests: `test_downcast_leaves_a_float_column_that_would_lose_precision` (0.1 stays float64), `test_downcast_treats_missing_floats_as_exact`, `test_downcast_narrows_in_range_integers_and_leaves_out_of_range_ones`, `test_downcast_never_touches_datetimes_or_objects`; the pre-existing `test_downcast_narrows_floats_and_keeps_values` still pins the narrowing case |
| **D4** — two sources of truth for the key | The `DEMO_KEY` constant is gone from `io.py`. `api_key()` reads `api.xkdr_key_env` and `api.xkdr_demo_key` from the loaded config; `env_var=` and `demo_key=None` still work as explicit overrides. `DEMO_KEY` is no longer imported by the tests. | `test_key_env_var_name_and_demo_key_come_from_the_config` (monkeypatches the settings block to names that exist nowhere else), `test_io_module_holds_no_demo_key_literal`, `test_missing_personal_key_falls_back_loudly` (asserts against `config.api["xkdr_demo_key"]`) |
| **D5** — ruff target `py313` | `target-version = "py315"` with a comment that states the requirement and the verification, not a claim about "newest stable". | `ruff check --target-version py315` → `All checks passed!`; `ruff check .` → `All checks passed!` |
| **D6** — CI never ran on 3.15 | `runs-on: ubuntu-24.04`, `strategy.fail-fast: false`, matrix `["3.15", "3.13"]`, `allow-prereleases: true`, job name includes the interpreter version. The comment now says what would make it green instead of only that it has never run. | Read `.github/workflows/ci.yml`. **Still UNVERIFIED** — no remote exists until P9, so the workflow has not been executed and is not claimed to pass |
| **D7** — `collect_openaq.py` unreachable | Registered `collect-openaq: P2` in `PLANNED_COMMANDS`, so `python -m airquality collect-openaq` exits 3 with the phase message. Chosen over documenting it as internal-only because P2 will want a manual cross-check run. The module itself was not touched. | `test_collect_openaq_is_reachable_from_the_cli` |
| **D8** — no `docs/progress/` trail | This file follows the five-section convention; the index in `docs/progress/README.md` was updated; this "Fix applied" section is the implementer's record. The supervisor's sections are untouched. | Read this file and the README index |

**Real command output, 2026-11-22 (project venv):**

```
$ .\.venv\Scripts\python.exe -m pytest -q
.......................................................                  [100%]
55 passed in 3.69s

$ .\.venv\Scripts\python.exe -m ruff check .
All checks passed!

$ .\.venv\Scripts\python.exe -c "... api_key() ..."
USING DEMO KEY? False
KEY LENGTH: 47

$ .\.venv\Scripts\python.exe -m ruff check --target-version py315 --select E,F .
All checks passed!
```

**Test count:** 45 before, **55 after** (+10, none weakened or deleted). New tests:
`test_a_key_written_to_a_dotenv_file_is_picked_up`,
`test_an_existing_environment_variable_beats_the_dotenv_file`,
`test_a_missing_dotenv_file_is_not_an_error`,
`test_key_env_var_name_and_demo_key_come_from_the_config`,
`test_io_module_holds_no_demo_key_literal`,
`test_downcast_leaves_a_float_column_that_would_lose_precision`,
`test_downcast_treats_missing_floats_as_exact`,
`test_downcast_narrows_in_range_integers_and_leaves_out_of_range_ones`,
`test_downcast_never_touches_datetimes_or_objects`,
`test_collect_openaq_is_reachable_from_the_cli`.

**Not fixed, deliberately.** The CI workflow's first run, and whether Python 3.15 has a
`setup-python` build on `ubuntu-24.04`, remain UNVERIFIED until a remote exists. No data was
fetched and no other phase stub was touched.

**What is still not proven:** that a *live* XKDR request uses the personal key end to end. The
key is now read from `.env` and the demo-key warning no longer fires, but P2 makes the first
real request, so "the project can collect data" stays UNVERIFIED until then.

---

## Supervisor re-review — 2026-11-22 `[SUPERVISOR]`

**Verdict: D1–D8 accepted. One new defect (D9) introduced by the D6 fix is open.**

### Independent re-verification

Every claim in the "Fix applied" section above was re-checked by the supervisor, in the project
venv, without relying on the implementer's report.

| Check | Result |
|---|---|
| `pytest -q` | **55 passed in 4.67s** — matches; 0 failures, 0 skipped |
| `ruff check .` | **All checks passed!** |
| `python -m airquality validate` | exit 0, `configuration OK` |
| **D1 proof** | `USING DEMO KEY? False`, `KEY LENGTH: 47`, **no demo-key warning**. The owner's key is now the one in use. **Accepted.** |
| D4 — key literals in `src/` | Grep for `aqi_demo_\|XKDR_API_KEY` across `src/airquality/*.py`: **none**. Both names now live only in `configs/config.yaml`. **Accepted.** |
| D3 — `downcast()` | Now narrows a float column only when `float64 → float32 → float64` reproduces every value exactly (`np.array_equal(..., equal_nan=True)`); inexact columns stay float64. The docstring and the code now agree, and it explains why PM2.5 narrows in practice. **Accepted** (option (a) was the right call). |
| D5 — ruff target | `target-version = "py315"`, comment corrected. **Accepted.** |
| D7 — `collect-openaq` | `python -m airquality collect-openaq` → exit 3 with the phase message. **Accepted.** |
| D2 — status wording | `PROJECT_STATUS.md` now says the key is *configured* and that the value is never read or printed. **Accepted.** |
| D8 — progress trail | `docs/progress/README.md` index updated; this file has the five required sections plus the implementer's record. The supervisor's sections above were not edited. **Accepted.** |
| Source encoding | Checked directly as UTF-8: no mojibake in `io.py`. A console rendering artefact in an earlier supervisor read — **not** a file defect. |

### D9 — **NEW, OPEN.** The CI matrix contradicts `requires-python`. `[SUPERVISOR]`

The D6 fix added a second matrix leg, `python-version: ["3.15", "3.13"]`, while `pyproject.toml`
declares `requires-python = ">=3.15"`. pip enforces `Requires-Python`, so the 3.13 leg **cannot
pass**: `pip install -e . --no-deps` fails with *"Package 'airquality' requires a different
Python: 3.13.x not in '>=3.15'"*.

**Evidence.** `src/airquality.egg-info/PKG-INFO` carries `Requires-Python: >=3.15`, and the
specifier pip evaluates rejects 3.13 and 3.14:

```
3.13.7: allowed=False
3.14.0: allowed=False
3.15.2: allowed=True
```

**Why this matters more than a red badge.** A matrix leg that is *guaranteed* to fail is worse
than no fallback: it makes CI permanently red and teaches the owner to ignore a red CI signal.
The 3.15 leg is the one that matters; 3.13 was added as insurance and is in fact unrunnable.

**Required fix.** Make the matrix match the project's declared support: `["3.15"]` only, keeping
`ubuntu-24.04`, `allow-prereleases: true` and `fail-fast: false`. If Python 3.15 is genuinely
unavailable on the runner, that is a loud, correct failure for a project that requires 3.15 —
not something to paper over by testing on an unsupported interpreter.

*Alternative* (only if a genuine multi-interpreter signal is wanted): keep the 3.13 leg but make
the editable install conditional, because `pyproject.toml` already sets
`pythonpath = ["src"]` for pytest — so `pytest -q` and `ruff check .` run without the package
being installed. Note that the pinned `pandas==3.1.1` / `pyarrow==26.0.1` wheels for cp313
would also need checking.

### D10 — **P3, observational.** The build backend is not in the lock file

`setuptools` is absent from the venv and from `requirements.txt`, so `pip install -e . --no-deps`
works only because pip's **build isolation** downloads it. `pip install -e . --no-build-isolation`
fails locally with `Cannot import build backend 'setuptools.build_meta'`. CI is unaffected
(build isolation downloads it there too), but a "single lock file" philosophy argues for pinning
the backend explicitly — add `setuptools>=68` to the dev extra and to the lock. Low priority.

### P1 is accepted

With D9 open, P1 is **accepted with one one-line configuration fix outstanding**. The blocker
is cleared: the personal key is read, the guards are real, the corrections are in place, and the
phase record is honest about what remains unproven. **P2 may start once D9 is closed** — it does
not need a remote, and it does not need CI.

### Updated §5 boundary

**Proven now:** the skeleton runs, the configuration is strict and self-validating, the three
silent-failure modes are guarded and tested, the Gate 0 corrections are in the status file, the
licence obligations are recorded, the key in `.env` is genuinely read, and the suite is green
(55 tests).

**Still not proven:** no collector has ever run against a live API; CI has never executed; and
the project's central question is entirely unanswered. The honest summary is unchanged: *the
skeleton is in place and tested; the data has not yet been fetched.*

---

## D9 — fixed 2026-11-22

*Implementer's note. The supervisor's D9 finding and the D1–D8 verdict above are unchanged.*

**What was wrong.** The D6 fix added a second matrix leg, `python-version: ["3.15", "3.13"]`,
while `pyproject.toml` declares `requires-python = ">=3.15"`. pip enforces `Requires-Python`, so
the 3.13 leg fails at `pip install -e . --no-deps` with *"Package 'airquality' requires a
different Python: 3.13.x not in '>=3.15'"* — a leg that is guaranteed red on every run.

**What changed.** `.github/workflows/ci.yml` only: the matrix is now `python-version: ["3.15"]`,
and the header comment states the rule (the matrix matches `requires-python`) instead of
describing a fallback that cannot install the package. `runs-on: ubuntu-24.04`,
`allow-prereleases: true`, `fail-fast: false`, the interpreter in the job name and the
25-minute timeout are unchanged. Nothing under `src/`, no test, no config and no other job step
was touched.

**Why this fix rather than the alternative.** The alternative (keep 3.13 and make the editable
install conditional, relying on `pythonpath = ["src"]`) would test an interpreter the package
explicitly does not support, and the cp313 wheels for the pinned `pandas==3.1.1` /
`pyarrow==26.0.1` are unverified. If Python 3.15 is genuinely unavailable on the runner, that is
a loud and correct failure for a project that requires 3.15.

**Evidence — pyproject and the workflow now agree:**

```
pyproject.toml:  requires-python = ">=3.15"
ci.yml:          python-version: ["3.15"]        # single leg
ci.yml:          runs-on: ubuntu-24.04, allow-prereleases: true, fail-fast: false
```

**Local checks after the change (project venv, 2026-11-22):**

```
$ .\.venv\Scripts\python.exe -m pytest -q
55 passed

$ .\.venv\Scripts\python.exe -m ruff check .
All checks passed!
```

**D9 is closed; CI's first run is still UNVERIFIED.** No remote exists until P9, so the workflow
has still never executed and is not claimed to pass. The 3.15 leg remains the only claim worth
making, and it will be settled by the first push.

**D10 — not done (deliberate).** `setuptools` is still absent from the venv and from
`requirements.txt`, so `pip install -e . --no-build-isolation` fails locally; CI is unaffected
because build isolation fetches the backend. The prompt marked this optional and P3-scoped, and
this phase's constraint is not to add dependencies, so it is left for P3 rather than done
quietly. P2 does not depend on it.
