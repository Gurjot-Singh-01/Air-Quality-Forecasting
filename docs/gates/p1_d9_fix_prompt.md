# Corrective Prompt — P1 defect D9 (CI matrix)

**Send this to Freebuff.** It is a five-minute change. D1–D8 are accepted by the supervisor;
this closes the one defect the D6 fix introduced.

---

## 1. Context

The supervisor re-verified the P1 fix round on 2026-11-22 and **accepted D1–D8**. The blocking
defect is cleared: the owner's key in `.env` is genuinely read (`USING DEMO KEY? False`,
`KEY LENGTH: 47`), the suite is green at 55 tests, `ruff check .` is clean, and the Gate 0
corrections are in place.

**One new defect was introduced by the D6 fix.**

---

## 2. The defect — D9

`.github/workflows/ci.yml` now runs this matrix:

```yaml
    strategy:
      fail-fast: false
      matrix:
        python-version: ["3.15", "3.13"]
```

But `pyproject.toml` declares:

```toml
requires-python = ">=3.15"
```

pip enforces `Requires-Python`. The 3.13 leg **cannot pass**: its `pip install -e . --no-deps`
step fails with *"Package 'airquality' requires a different Python: 3.13.x not in '>=3.15'"*.

**Evidence (supervisor, 2026-11-22):** `src/airquality.egg-info/PKG-INFO` carries
`Requires-Python: >=3.15`, and the specifier pip evaluates rejects the lower interpreters:

```
3.13.7: allowed=False
3.14.0: allowed=False
3.15.2: allowed=True
```

**Why this matters.** A matrix leg that is guaranteed to fail is worse than no fallback: CI
stays permanently red on one leg, and the owner learns to ignore a red CI signal — which is
exactly the habit that lets a real failure through later. The 3.15 leg is the one that
matters.

---

## 3. Required change

**In `.github/workflows/ci.yml`, change the matrix to the interpreters the project actually
supports:**

```yaml
    strategy:
      fail-fast: false
      matrix:
        python-version: ["3.15"]
```

Keep everything else as it is: `runs-on: ubuntu-24.04`, `allow-prereleases: true`, the
interpreter in the job name, and the timeout.

**Update the header comment** so it states the rule rather than describing a fallback that does
not exist. Something like:

```
# NOTE: this workflow has never run — there is no remote yet (the owner pushes in P9).
# The matrix carries only Python 3.15, which is what pyproject.toml declares
# (requires-python = ">=3.15"). A 3.13 leg was tried as a fallback and removed: pip enforces
# Requires-Python, so that leg could never install the package and would have been red on
# every run. If 3.15 is unavailable on the runner, that is a loud and correct failure for a
# project that requires 3.15. Until a first run exists, every CI claim is UNVERIFIED.
```

**Also record the change** in `docs/progress/P1_progress.md` under the supervisor's
"Supervisor re-review" section: add a short "D9 — fixed 2026-11-22" note with what you changed
and the evidence. Do not edit or delete the supervisor's D9 finding or the D1–D8 verdict.

---

## 4. Optional — D10, P3, only if you have the time

`setuptools` is absent from the venv and from `requirements.txt`, so
`pip install -e . --no-deps` works only because pip's build isolation downloads it. A local
`pip install -e . --no-build-isolation` fails with
`Cannot import build backend 'setuptools.build_meta'`.

CI is unaffected. But the project's philosophy is "one lock file", and the build backend
belongs in it. Add `setuptools>=68` to the `[project.optional-dependencies] dev` list in
`pyproject.toml` and to `requirements.txt`, then re-run the freeze so the two stay consistent.

If you do this, note it in the same progress note. If you do not, say so — it is a P3 item
and P2 must not wait for it.

---

## 5. Constraints

1. **Do not run any Git command.** The owner handles all Git.
2. **Do not change anything else.** In particular, do not touch `src/`, the tests, the config,
   or the rest of the CI workflow. The supervisor's findings are recorded in
   `docs/progress/P1_progress.md`; leave them alone.
3. **Do not add dependencies** beyond the optional D10 item above.
4. **Do not re-run `_probe/extract_station_pm25.py`.**
5. **Never read or print the owner's API key.**

---

## 6. Acceptance criteria

1. The CI matrix contains only `["3.15"]`.
2. The header comment explains the rule and no longer describes a removed fallback.
3. `pytest -q` still reports **55 passed** (or more), `ruff check .` is still clean.
4. `docs/progress/P1_progress.md` has a D9 fix note with evidence, and the supervisor's verdict
   text is unchanged.
5. `docs/progress/README.md`'s P1 index row is updated to reflect that D9 is closed.
6. No other file changed.

---

## 7. Reporting

Short: the files changed, the `pytest`/`ruff` output, the D9 note you added, and **the commit
command for the owner in PowerShell 5.1 form, with no co-author trailer** — the owner has
decided not to co-author anyone yet, so the message must contain only the subject and body.

```powershell
$msg = @'
fix: align CI matrix with the declared Python support

The 3.13 matrix leg could never install the package, because pip enforces
Requires-Python and pyproject.toml declares >=3.15. A leg that is guaranteed
to fail trains the reader to ignore a red CI signal, so the matrix now carries
only the interpreter the project supports.
'@
git add -A
git commit -m $msg
```

**Never claim success without evidence.** If a test fails, say it fails and show the output.
