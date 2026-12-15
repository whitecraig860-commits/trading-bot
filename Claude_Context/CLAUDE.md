# CLAUDE.md — Trading Bot (paper-only) shared-memory entry point
Created 2026-12-15 by Claude (cloud session, Claude Code). Label legend: VERIFIED (seen in repo/transcript/tool output), USER-REPORTED (user said so, unchecked), INFERRED (my reading), UNKNOWN.

## Project
Trading Bot — PAPER-ONLY QQQ/SPY options bots, shares bots, a DOGE paper bot, dashboard, recorder, validator. Repo `whitecraig860-commits/trading-bot`. Owner category: **Personal** (INFERRED: personal paper trading by a UK-based individual; no business evidence). Not Resale Supplies Ltd / 35 Gear / Cars Local.

## START OF EVERY SESSION (Claude A and Claude B) — read in this order
1. RULES.md  2. PROJECT_STATUS.md  3. SESSION_STATE.md  4. NEXT_TASK.md
5. Your incoming handover: Claude A reads HANDOVER_TO_A.md; Claude B reads HANDOVER_TO_B.md
6. DAILY_LOG.md (today's entry)  7. WEEKLY_SUMMARY.md (this week)
Then PERMANENT_MEMORY.md / DECISIONS.md / OPEN_QUESTIONS.md as needed.

## DURING / END OF EVERY SESSION
- After EVERY meaningful task or decision: update PROJECT_STATUS, SESSION_STATE, DAILY_LOG, DECISIONS (if a decision), CHANGE_LOG (if a file/system changed).
- Write your outgoing handover: **Claude A writes HANDOVER_TO_B.md; Claude B writes HANDOVER_TO_A.md.**
- Every record entry must state: author (A/B + session), timestamp (UTC), changed paths, tests run + results, approvals relied on (quote the user's words/date).
- **One active writer at a time.** Before writing, set `ACTIVE WRITER` in SESSION_STATE.md; the other Claude is read-only until it is released. If the field is set and stale (>24h), ask the user.

## HARD RULES (full text in RULES.md)
Paper only. No real-money trades, no live broker/exchange connection, no secrets in files, no merge/deploy/commit/push/PR/branch without explicit approval, no workflow/bot/strategy/parameter changes, no Telegram, no market-data fetches, no backfill. Never claim untested results. Label every fact.

## Where the files are
These 16 files currently live in the cloud session scratchpad (NOT on the user's Mac, NOT in the repo). See FILES_AND_ATTACHMENTS_INDEX.md for the exact path and save status.
