# WORKFLOWS
Updated 2026-12-15.

## Repo workflows (VERIFIED present in `.github/workflows/`; schedules not re-read for this file — read the YAML before relying on timings)
controls, daily, doge, insiders, pulse, recorder, scalper, scan, watch, watchdog, weekly. README (VERIFIED) describes: 5-minute pulse in back-to-back shifts, 10-minute watchdog, nightly scan, morning briefing, insider catch-up, weekly learning. Recorder writes `state/quotes/<date>-*.csv.gz` ("Option quotes" commits).

## Working workflow for Claude (USER-REPORTED rules, VERIFIED practice)
1. Investigate read-only first; report; STOP and wait for approval.
2. Record change per `audit/CHANGE_CONTROL.md` BEFORE change (8 fields); pre-register strategy protocols in `research/`.
3. Implement only the approved scope; run full tests; show results; disclose mistakes.
4. Ask separately before commit/push; ask separately before any merge (user merges).
5. Branch: develop only on `claude/affectionate-edison-9wfyzd`.

## Two-Claude workflow (new, this setup)
See CLAUDE.md: read-order at start, update after each task, A->B and B->A handovers, single active writer.

## Phase roadmap
A done (validator). B (history workflow, `validation-history` branch, version-aware key) — NOT approved. C (strategy research) — NOT approved.
