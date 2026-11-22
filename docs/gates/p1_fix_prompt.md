# Corrective Implementation Prompt — P1 defects D1–D8

**Send this to Freebuff after the supervisor's P1 review.** It is self-contained. The
supervisor's review and evidence are in `docs/gates/gate_0_review.md`; the phase record with
the full findings is in `docs/progress/P1_progress.md`.

**Do this before P2 starts.** D1 is blocking: the project is currently running on the public
demo key instead of the owner's personal key.

---

## 1. Context

P1 delivered the project skeleton. The supervisor verified it independently on 2026-11-21 and
confirmed the good parts:

- `pytest` → **45 passed** (supervisor re-ran it)
- `ruff check .` → **All checks passed!** (supervisor re-ran it)
- `python -m airquality validate` → exit 0
- The eight Gate 0 corrections (A1–A8) all landed correctly in `PROJECT_STATUS.md`
- `docs/data_sources.md` carries the XKDR licence, citation and disclaimer **verbatim**, and
  marks CPCB's own terms UNVERIFIED
- `requirements.txt` is a clean 55-pin freeze with no editable-install path, so the Linux CI
  runner cannot inherit a Windows absolute path
- All three PowerShell scripts parse cleanly
- The "no absolute paths" test was correctly narrowed to the `paths:` section rather than
  weakened — the original form would have rejected legitimate API paths like `/v1/meta`
- The guards for the three silent failure modes are real and tested offline

**Eight defects were found.** D1 is blocking. D2 is caused by D1. D3–D7 are small. D8 is a
new convention you must follow from now on.

**A new convention is in force from this prompt onward.** `docs/progress/` holds one file per
phase. Read `docs/progress/README.md` first — it defines the five required sections, who
writes what, and the rule that a phase is not "complete" until the supervisor writes a
verdict there. `docs/progress/P1_progress.md` already exists and contains the supervisor's
findings; **do not edit the supervisor's sections** (they are marked `[SUPERVISOR]`). Your job
is to fix the code and then add your own "Fix applied" record.

---

## 2. Objective

Fix D1–D7, adopt the progress convention, and produce evidence for each fix.

---

## 3. The defects

### D1 — **BLOCKING.** `load_dotenv()` is never called, so `.env` is ignored

`python-dotenv==1.2.4` is a dependency, but nothing calls `load_dotenv()`. `io.api_key()`
reads `os.environ` only, so the owner's key in `.env` is never used and every request falls
back to the public demo key (10,000-row cap, no non-2024 bulk Parquet).

The supervisor's proof, run in the project venv with the owner's `.env` present:

```
USING DEMO KEY? True
KEY PREFIX: aqi_demo_wbf92
RuntimeWarning: XKDR_API_KEY is not set: falling back to the public XKDR demo key...
```

**Required change.** Load the file once, at import time, in `config.py` — the single module
that already owns `PROJECT_ROOT`:

```python
from dotenv import load_dotenv
load_dotenv(PROJECT_ROOT / ".env", override=False)
```

`override=False` is required: a variable set in the shell or by CI must win over the file.
Keep the loud demo-key fallback exactly as it is — it is good design and it is tested.

**Required test.** A test that proves a key in a `.env` file is picked up, and that an
already-set environment variable is **not** overridden by the file. Write the `.env` into
`tmp_path` and point the loader at it — do **not** read or modify the owner's real `.env`, and
never assert on the real key's value.

**Required evidence.** After the fix, run this and paste the output:

```powershell
.\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0,'src'); from airquality.io import api_key; k=api_key(); print('USING DEMO KEY?', k.startswith('aqi_demo_')); print('KEY LENGTH:', len(k))"
```

It must print `USING DEMO KEY? False`. Never print the key itself.

### D2 — `PROJECT_STATUS.md` claims the key is in use

In "Questions only you can answer", the text reads *"**Answered: key supplied** in `.env` as
`XKDR_API_KEY`."* With D1 fixed this becomes true. Confirm it, and — since the key is a
secret — reword so it states the key **is configured** rather than implying it is visible to
you. You must never read the key's value.

### D3 — `downcast()` docstring contradicts the code

The docstring promises values are narrowed *"only when the conversion is exact for this
frame's range; otherwise the column is left alone"*. The code narrows **every** `float64`
column to `float32` unconditionally; only the `int64` branch checks the range.

This is not a numerical problem — `float32` holds ~7 significant digits and PM2.5 has two
decimals — but it is a **teaching** problem, because the docstring is what an interviewer
will read. Do one of:

- **(a)** implement the exactness check the docstring describes: only narrow a float column
  when every value survives the conversion exactly (compare the round-trip); or
- **(b)** rewrite the docstring to describe what the code actually does, and add one sentence
  on *why* unconditional narrowing is safe for this project's data (PM2.5 in µg/m³, two
  decimals, values far below the `float32` precision limit).

Prefer (a) if it is clean, because the guarantee is genuinely useful. Either way, **add a
test** that pins the behaviour you chose.

### D4 — Two sources of truth for the API key

`configs/config.yaml` declares `api.xkdr_key_env: XKDR_API_KEY` and `api.xkdr_demo_key:
aqi_demo_…`, but `io.py` hardcodes `XKDR_API_KEY` as a default argument and `DEMO_KEY` as a
module constant. The config values are **dead** — nothing reads them.

Make `api_key()` read the env-var name and the demo key from the loaded config, so
`configs/config.yaml` is genuinely the single source of truth. Then remove the hardcoded
duplicates from `io.py` and update `tests/test_io.py`, which imports `DEMO_KEY` directly
(import it from the config object instead).

Note the demo key is public and not a secret, so keeping it in `config.yaml` is correct.

### D5 — `ruff` target-version

`pyproject.toml` sets `target-version = "py313"` under a comment that calls it *"Ruff's
newest stable target"* while also naming a 3.15.2 interpreter. Both halves are wrong:
ruff 0.17.6 accepts `py315` (verified — `ruff check --target-version py315` exits 0), and the
project requires `>=3.15`. Set `target-version = "py315"` and rewrite the comment to be
accurate.

### D6 — CI on Python 3.15 has never run

You flagged this honestly, and it is still a risk: the owner pushes in P9, and a red first CI
run is likely rather than possible. Make the workflow resilient:

- Add `allow-prereleases: true` to `actions/setup-python`.
- Use a matrix with `fail-fast: false` over at least two interpreters (for example `["3.15", "3.13"]`)
  so one unavailable interpreter does not take the whole workflow down.
- Prefer an explicit `ubuntu-24.04` runner over `ubuntu-latest` if 3.15 is missing there.
- Keep the comment that the workflow has never been exercised — but update it to say what
  *would* make it green.

Do not claim CI passes. It cannot pass until a remote exists.

### D7 — `collect_openaq.py` has no CLI entry point

The module and its config block exist, but `PLANNED_COMMANDS` in `cli.py` has no
`collect-openaq` entry, so the module cannot be invoked. Either register it as a planned
command, or state in the module's docstring that it is invoked from the audit path. Pick one
and be consistent.

### D8 — Adopt `docs/progress/`

Read `docs/progress/README.md`. From now on:

- Every phase you work on gets a `docs/progress/PN_progress.md` with the five required
  sections.
- You write sections 1, 2 (your own verification), 3 and 5. The supervisor writes the verdict
  and owns section 4's `[SUPERVISOR]` entries.
- Update the index table in `docs/progress/README.md` when a phase starts and when it is
  accepted.
- For this fix round, add a **"Fix applied (P1 corrections)"** record to
  `docs/progress/P1_progress.md` listing each defect, what you changed, and the evidence. Do
  not delete or rewrite the supervisor's findings.

---

## 4. Constraints

1. **Do not run any Git command.** No add, commit, push, checkout, stash or branch. The owner
   handles all Git. End your report with the commit command for the owner to run.
2. **Do not push, tag, deploy or create a remote.**
3. **Never read, print, log or copy the value of the owner's real API key.** Do not open
   `.env` yourself; you may write to a `.env` inside `tmp_path` in a test.
4. **Do not change the public API of the guards** (`assert_not_truncated`, `assert_rows`,
   `to_utc`, `write_parquet`, `api_key`). Their behaviour is verified and tested; fix the
   internals only.
5. **Do not add dependencies.** `python-dotenv` and `tzdata` are already present.
6. **Do not weaken or delete a test** to make the suite green. If you change a behaviour,
   change the test deliberately and say so in the report.
7. **Do not fetch real data.** P2 does that. This round is a fix round.
8. **Do not re-run `_probe/extract_station_pm25.py`.**
9. **Do not modify `docs/progress/README.md`'s conventions** — that file belongs to the
   supervisor. You may update the index table in it.
10. **Leave the other seven P1 phase stubs alone.** This round touches `config.py`, `io.py`,
    `cli.py`, `pyproject.toml`, `configs/config.yaml`, `.github/workflows/ci.yml`, the tests,
    `PROJECT_STATUS.md` and `docs/progress/` — nothing else.

---

## 5. Testing requirements

- The existing **45 tests must still pass**. Count may rise; it must not fall.
- New tests required:
  - a key in a `.env` file is loaded (write the file to `tmp_path`);
  - an environment variable already set is **not** overridden by the file;
  - `downcast()` behaves exactly as its (corrected) docstring states;
  - the demo key is read from the config, not from a module constant.
- No test may touch the network.
- Re-run the full suite and the linter, and paste the real output.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
```

---

## 6. Acceptance criteria

1. `pytest` passes with **0 failures, 0 errors, 0 skipped**. The count is ≥ 45.
2. `ruff check .` is clean.
3. The dotenv proof command prints `USING DEMO KEY? False`.
4. `configs/config.yaml` is the single source of truth for the key env-var name and the demo
   key — no duplicates in `io.py`.
5. `downcast()`'s docstring and code agree, and a test pins the behaviour.
6. `pyproject.toml` has `target-version = "py315"` and an accurate comment.
7. The CI workflow has a resilient matrix and `allow-prereleases: true`.
8. `collect_openaq.py` is reachable or explicitly documented as internal-only.
9. `PROJECT_STATUS.md` no longer implies the key value is visible to the implementer.
10. `docs/progress/P1_progress.md` contains your "Fix applied" record; the index in
    `docs/progress/README.md` is updated.
11. No new dependency, no network access in tests, no key value in any file, log or report.

---

## 7. Reporting requirements

1. **Files changed**, with one line each saying what changed and why.
2. **Evidence per defect** — for D1, the exact output of the proof command; for the rest, the
   specific test that now covers it and its name.
3. **Command output** — `pytest -q` and `ruff check .`, pasted, with the summary lines.
4. **Test count** — before and after, and the names of the new tests.
5. **Anything you did not fix**, and why.
6. **The commit command for the owner**, using the git identity
   `Gurjot-Singh-01 <jotdoraha510@gmail.com>` and a conventional-commit message. **Give it in
   PowerShell form** — the owner runs Windows PowerShell 5.1, and a bash heredoc
   (`$(cat <<'EOF' … EOF)`) will fail there. A correct form is:

   ```powershell
   $msg = @'
   fix: load .env, align config with code, harden CI

   Fixes the P1 review defects: load_dotenv is called so the owner's key in
   .env is actually used; the API key env-var name and demo key come from
   config.yaml instead of module constants; downcast's docstring now matches
   its behaviour; ruff targets py315; the CI workflow gains a resilient
   matrix; and docs/progress/ records the phase trail.
   '@
   git add -A
   git commit -m $msg
   ```

**Never claim success without evidence.** If a test fails, say it fails and show the output.

---

## 8. After this round

The next phase is **P2 — data acquisition, audit and station selection**, which carries:

- the XKDR and Open-Meteo collectors (with the guards actually exercised against live
  responses for the first time);
- the **full-record, per-year coverage audit** for `site_113` plus the backups;
- the **station-location stability check** over the 16-year record;
- the **weather-tier provenance audit** — proving that the default `best_match` model is
  reanalysis, and measuring the effective lead of the stitched `gfs_seamless` series against
  the `single-runs-api` on 2026 data;
- the OpenAQ / CPCB cross-check, reported as aggregate statistics only;
- and `docs/progress/P2_progress.md`.

A separate P2 prompt follows once this round is accepted.
