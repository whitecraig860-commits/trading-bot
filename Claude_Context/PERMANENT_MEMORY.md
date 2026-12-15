# PERMANENT MEMORY — durable facts (labelled)
Updated 2026-12-15.

## Person/context
- User is UK-based (USER-REPORTED/INFERRED from £ and UK/NY time displays) and non-technical; wants plain language. Merges PRs themselves on GitHub. Wants "tell me before you change anything".

## System (VERIFIED from repo at 46e9129)
- Repo `whitecraig860-commits/trading-bot`; 53 commits visible locally; branches: `main`, `live-data`, session branch `claude/affectionate-edison-9wfyzd`.
- 11 GitHub Actions workflows: controls, daily, doge, insiders, pulse, recorder, scalper, scan, watch, watchdog, weekly.
- Bot families in `state/`: ~23 options families (`qqqbot*`, incl. brakes, clone, combo, five, his, news, oneaday, open30, original, picks, skipweak, trail, trailtrend, plus `_ctx` twins), shares bots, SPY variants, DOGE paper bot.
- Dashboard: GitHub Pages at whitecraig860-commits.github.io ("QQQ Paper Bots") (VERIFIED from screenshot in transcript; not re-fetched).
- Fresh start: all bots reset to £1,000 from 27 Nov 2026 except the shares one-a-day bot (kept) (USER-REPORTED, PR title in transcript).
- Legacy validation: `research/validate_daily.py` + `audit/validation_log.csv` (read by `tracker/weekly.py` via pandas — do not change columns).

## Phase A validator (VERIFIED, committed)
`research/validate_session.py` (VS-2, stdlib only), `research/market_calendar.py` (PROVISIONAL, VERIFIED=False, valid to 2026-12-31; 24 Dec early close UNCORROBORATED), `tests/test_validate_session.py` (136 tests, all passed at sign-off), `audit/VALIDATION_DESIGN.md`, 8 fixtures. Constants hash `846a92331447`. Nothing references it; no workflow runs it.
Key facts: 96 DOGE bars NOT validated (ledger has no bar history); `done:true` never proves shares completion; plain `complete` impossible while calendar unverified (status `complete (provisional calendar)`).

## Data findings (VERIFIED read-only analyses; not independent)
- 25 Nov: truncated gzip quote file, 540 s stale span, decision logs start 12:33:55 → options families unknown/investigate (data-quality warning, not a proven bad trade).
- Entry-time analysis (16 days 13 Nov–7 Dec, 23 families, 1,026 closed paper trades, families near-copies so NOT independent): overall −$3,488.66; stops −$19,474 vs targets +$14,356; 09:30–10:00 entries +$145.92. The data does NOT show 9:45–10:00 is "best"; the cluster is trade COUNT (bots start 09:45).
- Third-party "Nine Thirty Labs" Alpaca bot screenshots: unverified marketing; his own page says most ideas fail and fills are worse than paper.

## Lessons
Claude previously made and disclosed errors: treating `done:true` as completion, early-close threshold 13:10, 42% stale claim, "96 bars verifiable", legacy log append compatibility. Always disclose corrections.
