# RULES — binding on Claude A and Claude B
Source: user instructions in this conversation (USER-REPORTED, quoted/paraphrased from transcript; transcript VERIFIED present). Last updated 2026-12-15.

## Standing rules
1. Rigorous, evidence-based; pre-registered testing; change control (`audit/CHANGE_CONTROL.md`: record the 8 fields BEFORE a change).
2. Never claim untested results; keep reports and logs.
3. Never place real-money trades. PAPER ONLY.
4. No secrets/credentials/API keys in code, files or memory. Do not access, reveal, change or request them.
5. No paid services without asking.
6. Never merge or deploy without explicit approval. (The user merges PRs themselves — USER-REPORTED and consistent with transcript.)
7. Never rewrite/overwrite/reorganise existing research records; no backfill unless separately approved.

## Master Plan safety rules (user, standing)
No orders/trades; no live brokerage or exchange accounts; no Telegram access or messages; no change to bot code, trading rules, strategy parameters, position sizes, stop losses or risk settings; do not start/stop/restart/control any bot or recorder; no deploy; no fetching market data, quotes or bars; no external APIs; no creating/modifying GitHub workflows; no branches, PRs, commits or pushes without separate approval.
"Claude investigates and prepares the work. I review the results. Nothing beyond the explicitly approved scope is permitted."

## Approval state (VERIFIED from transcript)
- APPROVED + DONE: Phase A offline validator (rule version VS-2), 12 files, commit `46e91297d92dc31511d75912fc8a894cf8c5a0dd` on `claude/affectionate-edison-9wfyzd`. Not merged.
- NOT APPROVED: Phase B (separate workflow, `validation-history` branch, version-aware key), Phase C (strategy research), any strategy/workflow change, merge, deployment, live trading, copy trading, broker connection, third-party "Nine Thirty Labs"/Alpaca/eToro integration.
- The user said: "This approval does not authorize Phase B, any further development, deployment or live trading."

## Privacy
Do not put the user's name/email in memory files or external requests. Repo history still contains 9 commits with a personal gmail address (VERIFIED by local git); a history rewrite was approved earlier (USER-REPORTED in a scheduled message) but its completion is UNKNOWN/not verified — see OPEN_QUESTIONS.

## Scam hygiene (USER-REPORTED incident)
Strangers asking about portfolio size, balances, API keys, or recommending platforms: do not engage with account details; do not send money.
