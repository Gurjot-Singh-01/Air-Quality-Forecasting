# Phase progress records

One file per phase, named `PN_progress.md` (`P1_progress.md`, `P2_progress.md`, …).

## Who writes what

- **Freebuff** writes the progress record for each phase as part of the phase's work, and
  updates it when the phase's scope changes.
- **The technical supervisor** reads the progress record **alongside** the phase's report,
  and writes the verification verdict into it.
- The progress record is **evidence, not narration**. It is the place where "we did this" and
  "we checked that" live together, so a reader never has to guess which claims were verified.

## Required structure

Every progress file uses these five headings, in this order:

```markdown
# P<N> — <phase name>

**Status:** planned | in progress | complete | blocked
**Owner actions required:** <what only the owner can do, or "none">
**Started / completed:** <dates>

## 1. What was built
<the deliverables, as a list, one line each>

## 2. What was verified, and how
<each important claim, the command that checked it, and the observed result.
 Label every claim VERIFIED / ASSUMED / UNVERIFIED.>

## 3. Deviations from the plan
<anything done differently, and why>

## 4. Defects and open issues
<found by either party, with status. The supervisor's findings are marked
 [SUPERVISOR].>

## 5. What this phase proves — and what it does not
<the honest boundary. What is now demonstrated, and what is still untested.>
```

## Rules

1. **Never delete history.** Correct a line in place only if it is factually wrong, and note
   the correction in the section that owns it.
2. **Every "VERIFIED" needs a command and an observed result**, not a description of intent.
3. **Assumptions are listed as ASSUMED, not buried.** An unverified assumption is a finding.
4. **The supervisor's findings are not edited by the implementer.** If the supervisor is wrong,
   the supervisor changes it, with a note.
5. **A phase is "complete" only when the supervisor has written a verdict here.** Not when the
   implementer says it is finished.
6. These files live in the repository and are committed like any other source of truth. They
   replace the need for a long chat recap — the chat carries the decisions, these carry the
   trail.

## Index

| Phase | File | Status |
|---|---|---|
| P0 | (see `PROJECT_STATUS.md` — P0 predates this convention) | complete |
| P1 | [`P1_progress.md`](P1_progress.md) | **complete** — D1–D8 accepted, D9 fixed 2026-11-22; P2 may start |
| P2 | [`P2_progress.md`](P2_progress.md) | **complete** — Gate 1 **SIGNED 2026-11-23** after the corrections were applied (test window moved to 2023-09-01 → 2024-08-31 and the old period excluded; `site_277` replaced `site_272`; `jma_seamless` collected and analysed; tier plan signed off) and independently re-verified. P3 may start |
| P3 | [`P3_progress.md`](P3_progress.md) | not started — spec in `docs/gates/p3_prompt.md` |
