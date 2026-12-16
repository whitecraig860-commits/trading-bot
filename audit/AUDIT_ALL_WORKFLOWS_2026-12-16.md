# Audit: trading bot system and all 11 GitHub Actions workflows
Dated 2026-12-16. Inspection only. Author: Claude (cloud session). New file; no existing document was changed.
Nothing was run that trades, fetched market data, changed a workflow, changed a setting, or touched a secret.

## 0. Scope, method, limits
Evidence labels: **VERIFIED** (read in code/config/GitHub API this session), **USER-REPORTED**, **INFERRED**, **UNKNOWN**.
Read: all 11 `.github/workflows/*.yml`; `config.toml`; `tracker/*.py`, `scalper.py`, `bot.py` (headers, order paths, controls); `audit/BOTS.md`, `RETIRED.md`, `audit/DATA_INTEGRITY.md`, `audit/CHANGE_CONTROL.md`; GitHub Actions run history through `gh api` (read-only, REST); existing tests.
- Code compared with `origin/main`: this branch differs from main only in `audit/validation_log.csv` and `audit/flagged_trades.md` among code/audit paths; workflows and code are identical (VERIFIED). Main is 116 commits ahead, almost all bot-state commits.
- Run history was read for the latest 100 runs per workflow (the API page size). Older runs, GitHub job logs beyond the tail, repository secret values, Telegram, and the live dashboard were NOT inspected.
- Tests re-run: 136 + 21 + 14 + 19 = 190 tests, all passed (VERIFIED, this session). Tests prove code behaviour on fixtures, not trading performance.
- Three separate questions are kept apart throughout: **A. code exists**, **B. executed successfully**, **C. demonstrated performance**. No completion percentages are given.

## 1. Summary table
| # | Workflow | Role | Trades? | A code | B recent success (latest runs) | C performance |
|---|---|---|---|---|---|---|
| 1 | controls | pause/resume switch | no | yes | **no runs ever found** | n/a |
| 2 | daily | legacy validation + Telegram ranking | no | yes | 14 ok / 2 fail (of 16) | n/a |
| 3 | doge | DOGE dip-buy paper ledger | paper (file) | yes | 38 ok / 0 fail (all runs since 27 Nov) | not demonstrated ("promising, not proven") |
| 4 | insiders | insider filings (manual only) | no (feeds swing) | yes | last run 3 Nov | not tested |
| 5 | pulse | 5-min market/news/alerts hub | alerts + file paper | yes | 67 ok, 32 cancelled (by design), 1 running | not demonstrated |
| 6 | recorder | option-quote recorder + all QQQ/SPY paper bots | paper (file ledgers) | yes | 80 ok, 2 cancelled, 1 fail | options bots net negative; one shares bot small positive, tiny sample |
| 7 | scalper | retired 0DTE scalper | would be Alpaca PAPER | yes | 38 "success" = exits at once (retired) | failed its test (retired) |
| 8 | scan | nightly swing scanner | paper (file) | yes | 52 ok / 0 fail | UNKNOWN (not examined) |
| 9 | watch | 30-min watch (manual only now) | no | yes | last run 3 Nov | n/a |
| 10 | watchdog | restarts recorder/pulse, Telegram alert | no | yes | latest 100 ok | n/a |
| 11 | weekly | Friday Telegram ranking | no | yes | 3 ok / 1 fail (21 Nov) | n/a |

## 2. Per-workflow audit

### 2.1 controls.yml, "Bot controls (pause / resume)"
1. Purpose: manual emergency pause/resume of the paper bots. 2. Trades/analyses: nothing; writes `controls.json`. 3. Trigger: `workflow_dispatch` only (choice: pause ALL / resume ALL / pause one / resume one / show). 4. Code: a shell `gh api` GET then PUT of `controls.json` on the `live-data` branch; `tracker/controls.py` reads it at most once a minute. 5. Dependencies: GitHub token, `jq`, branch `live-data`. 6. Not a bot. 7. **Never executed: no run found in history (VERIFIED).** 8. No last run. 9. The file records `updated` and `note`. 10. Gaps/risks: (a) the pause is read only inside the recorder's bots (`qqqbot`, `sharesbot`); `dogebot.py`, the scan/swing paper account, the pulse and the scalper do not read it (VERIFIED by grep), so "pause ALL bots" is not all bots; (b) untested end to end; (c) anyone with repo write access can flip it; (d) if the file was never read bots trade normally.
Checklist: [x] code exists [ ] ever executed [ ] pause verified to stop new entries in a live session [ ] covers DOGE and swing paper [ ] alert on pause change.

### 2.2 daily.yml, "Daily check ... and validation log"
1. Purpose: validate two "promising" bots against their tested rules and send a ranked Telegram summary. 2. Analyses saved results. 3. Cron `47 21 * * 1-5` UTC + manual. 4. `research/validate_daily.py` (legacy, read-only market data), commit `audit/validation_log.csv`, then `tracker/weekly.py --daily --send`. 5. Alpaca data keys, Telegram, pandas. 6. Analysis only. 7. Yes: 14 successes. 8. Latest listed run 2026-12-15 success; failures 24 Nov and 26 Nov (26 Nov: "message too long", fixed, USER-REPORTED + PR title; 24 Nov cause UNKNOWN). 9. Yes: `audit/validation_log.csv`, Telegram. 10. Gaps: the validator step is `continue-on-error: true`, so its failure is silent; the legacy log is the one earlier found unverified and is still what the Telegram line uses; the Phase A validator (VS-2) is not wired in (by instruction).
Checklist: [x] code [x] executes [x] output recorded [ ] validator failures visible [ ] legacy log replaced by verified validator (needs approval).

### 2.3 doge.yml, "Dogecoin dip-buy paper bot"
1. Purpose: paper-trade a DOGE dip rule. 2. DOGE/USD, long only. 3. Cron `4,19,34,49 * * * *`, concurrency group `doge`. 4. `tracker/dogebot.py`: buy when a 15-min bar closes >8% below the close 16 bars (4 h) earlier and no trade is open; exit +5% / -5% / 12 h (48 bars); costs 0.25% fee + 0.05% slippage each side; £1,000 start; replays every closed bar since the last check. 5. Alpaca crypto data (no key), Telegram, GitHub token. 6. Paper ledger, no orders. 7. Yes: all 38 runs succeeded. 8. Latest 2026-12-15 success. **Only 38 scheduled runs exist between 27 Nov and 15 Dec against about 1,800 scheduled slots: GitHub is not running most scheduled starts (INFERRED from the count and from the repo's own comments).** The replay design compensates for missed runs. 9. Ledger saved (`state/doge/state.json` per code; the file's header says `doge.json` on live-data: documentation mismatch). My offline validator reconciled the ledger's cash arithmetic; it does not validate the 96 bars (no bar history stored). 10. Gaps: rule labelled "promising, not proven" (t 2.71 against the project's own 3.0 bar); not read by the pause switch; no loss limit; fills are assumed at bar closes plus fixed slippage, not real crypto order books; GBP/USD rate is a constant (1/0.76).
Checklist: [x] code [x] executes [x] ledger saved [ ] bars stored for audit [ ] pause switch honoured [ ] out-of-sample evidence [ ] realistic fills evidence.

### 2.4 insiders.yml
1. Purpose: read SEC insider-buying filings. 2. US insider purchases. 3. Manual only (schedule removed; the pulse does it). 4. `python bot.py insiders`, commits `state`. 5. SEC site, `SEC_USER_AGENT`, Telegram. 6. Analysis/alerts; feeds the "copy insiders" swing setup. 7. Last runs 1 and 3 Nov (2 successes), nothing since via this workflow. 8. No errors in the 2 runs. 9. State files. 10. Gaps: the insider-copy setup is "not yet independently tested" (RETIRED.md); duplicate path (pulse also reads filings); `if: always()` commits state even after a failed read.
Checklist: [x] code [x] ran in Nov [ ] current use via this file [ ] independent test of the copy rule.

### 2.5 pulse.yml, "Market pulse (every 5 minutes)"
1. Purpose: the hub: market reading, news, Trump posts, 30-min watch, SEC feed, nightly scan, briefing, bot-health note. 2. Watchlist, indices, news, filings. 3. Hourly cron 06:07-20:07 UTC weekdays plus each shift starts the next (`gh workflow run pulse.yml`), 355-min timeout. 4. `python bot.py pulse --every 5 --for 320` (bot.py is 4,972 lines; detail not re-audited here). 5. yfinance/Yahoo, Google News, Yahoo RSS, trumpstruth.org, SEC, Telegram, GitHub token. 6. Alerts + file-based paper account; scalper start disabled (`start_scalper=false`). 7. Yes: 67 successes, 32 cancelled (expected: queued extra starts are cancelled, per the file's own comment), 1 in progress. 8. Hand-over chain is visible: shifts start about every 5 h 25 min (02:25, 07:50, 13:15, 18:40, 00:05 UTC on 15-16 Dec), so coverage appears continuous. 9. State committed to main. 10. Risks: it pushes with `git pull --rebase -X theirs`, which resolves conflicts by keeping this run's version; several jobs write `state/` on main at once (pulse, recorder, scalper, scan, daily), so a lost update is possible (UNKNOWN whether it has happened); free feeds that block cloud IPs; its alerts are not trades.
Checklist: [x] code [x] executes [x] state saved [ ] concurrent-write safety shown [ ] alert accuracy measured (the bot's own 30/120-min follow-ups exist; not examined).

### 2.6 recorder.yml, "Option price recorder and QQQ paper bot (no orders)"
1. Purpose: record QQQ option bid/ask every 5 s and run every QQQ/SPY options and shares paper bot. 2. QQQ 0DTE/next-expiry options within $6 of price; SPY shares/options variants. 3. Backup cron `5 13,14 * * 1-5`; the watchdog and each run start the next while the market is open. 4. `tracker/recorder.py` calls each bot's `on_poll`; the bots buy at the recorded ask and sell at the recorded bid with a 3% fee setting (`qqqbot.py` constants: target +2.5%, stop -6%, 10 min hold for the baseline; many variants, see `audit/BOTS.md`). Stale-quote guard: only quotes stamped within 60 s may trade. 5. Alpaca market-data key, Telegram, GitHub token. 6. Paper trading to file ledgers; no order is sent (VERIFIED: no order call in `tracker/`). 7. Yes: 80 successes, 2 cancelled, 1 failure (20 Nov; cause not recoverable from the log tail). 8. Latest run 2026-12-15 17:51 UTC success; quote files exist through 15 Dec. 9. Yes: quotes, per-bot ledgers, `audit/flagged_trades.*`. 10. Risks: ~23 options families are near-copies of one signal, so results are not independent; known data defects (19-20 Nov stale quotes, 25 Nov truncated file and gap; 11 trades flagged); fills at displayed bid/ask take no account of size or queue; one daily-cap (+$50/-$100) bot is "pending PR #39" per BOTS.md; the register is dated 20 Nov and is out of date.
Checklist: [x] code [x] executes [x] ledgers and quotes saved [ ] independent fill model validated [ ] data-gap handling for every day [ ] register refreshed.

### 2.7 scalper.yml, "0DTE scalper"
1. Purpose (historic): intraday 0DTE options trading on Alpaca paper. 2. SPY/QQQ/IWM options. 3. Cron `20 13,14 * * 1-5`. 4. `scalper.py run` exits immediately because `[scalper] retired = true` (VERIFIED in config and code). If it were switched on, it would place orders: `scalper.py:694` calls `submit_order`, against `TradingClient(..., paper=True)` hard-coded (VERIFIED), so a real-money order is not possible from this code. 5. Alpaca keys, Telegram, optional TA-Lib. 6. Retired (paper). 7. 38 "successes" are the retired no-op, not trading. 8. Newest scalper state file is 11 Nov. 9. Old results saved (`state/scalper_*.json`). 10. Result recorded in `RETIRED.md`: -0.23R over 3,318 trades (not re-verified here). Risks: the workflow still hands live-looking secrets (Alpaca key/secret, Telegram) to a job that does nothing; an accidental config edit could re-enable it; ask whether to keep the schedule at all.
Checklist: [x] code [x] no-op runs [ ] trading demonstrated (it failed its test) [ ] decide: keep, disable the schedule, or remove secrets from this job.

### 2.8 scan.yml, "Setup scanner"
1. Purpose: nightly swing scan of the watchlist. 2. Daily bars; pullback and insider-copy setups (breakout retired 11 Nov). 3. Cron `43 2 * * *`; backup only, since the pulse runs the scan at 00:25 UTC. 4. `python bot.py scan`: pullback = RSI(2) < 10 while above the 200-day average, trailing exit; copy-insiders; the config has sizing, daily/weekly loss limits (10% / 25% of £1,000) and an open-risk cap (30%). 5. yfinance/Yahoo, SEC, Telegram. 6. Alerts plus a file-based paper account. 7. Yes: 52 successes, 0 failures. 8. Latest 2026-12-15. 9. `state/paper.json`, `scan_log.csv`. 10. Gaps: pullback/copy "not yet independently tested" (RETIRED.md); I did not examine the paper account's results (UNKNOWN); free data adjustments and survivorship not audited; starts the pulse (extra coupling).
Checklist: [x] code [x] executes [x] state saved [ ] paper results reviewed [ ] independent test of both setups [ ] cost realism checked.

### 2.9 watch.yml, "Market watch"
Manual only since the pulse absorbed the 30-min check. `python bot.py watch` (big-move, breakout-in-progress and news alerts), commits `state`. Last 12 runs date from 28 Oct to 3 Nov. Alerts only; no trades. Gap: superseded; keep or delete is a decision for the user.
Checklist: [x] code [x] ran in Oct/Nov [ ] still needed.

### 2.10 watchdog.yml
1. Purpose: keep the recorder and pulse running; tell Telegram. 3. Cron every 10 minutes. 4. Shell: checks recorder runs and the live-page heartbeat (`live.json`), cancels frozen runs, restarts them; restarts the pulse (3 tries) and sends Telegram messages. 7. Latest 100 runs all succeeded, but they span 9 Nov to 15 Dec (about 3 a day against 144 a day scheduled), so it is **not** actually running every 10 minutes (VERIFIED count; INFERRED cause: GitHub skipping scheduled starts). The pulse/recorder hand-over chains are what keeps things running. 9. No performance record needed. 10. Risks: it is the only workflow with failure alerts; it is itself a scheduled job that GitHub throttles; Telegram token is passed on a curl command line (masked in logs); `exit 1` when it cannot restart the pulse.
Checklist: [x] code [x] executes [ ] delivers its promised 10-minute cadence [ ] alert delivery tested [ ] independent dead-man's switch outside GitHub.

### 2.11 weekly.yml
1. Purpose: Friday Telegram ranking of the bots. 3. Cron `37 21 * * 5`. 4. `tracker/weekly.py --send`, reads saved results. 7. 3 successes, 1 failure (21 Nov; cause not recoverable from the log tail). 8. Last run 12 Dec success. 9. Telegram message only; no stored weekly report file. 10. Gaps: no consolidated stored report; ranking by raw P&L of correlated near-copy bots overstates breadth.
Checklist: [x] code [x] executes [ ] stored report [ ] ranking adjusted for shared signals.

## 3. Whole-system assessment
- **Connected?** Yes, loosely and by design: scan starts the pulse; each pulse shift starts the next; the recorder chain restarts itself; the watchdog restarts both; controls writes a file on `live-data`; daily/weekly read the committed state. VERIFIED from the YAML. They share data through git: bot state is committed to `main`, the live page and switch live on `live-data` (INFERRED from file contents).
- **Independent or shared?** Shared files and shared signal code: the 11 "family 1" options bots use one signal (`audit/BOTS.md`); the shares and one-a-day options bots are one strategy in two instruments.
- **Risk limits/sizing/loss controls:** options bots trade 1 contract; the baseline stops after 2 losses in a row (`MAX_LOSSES_IN_A_ROW = 2`); swing account has position, daily, weekly and open-risk limits in `config.toml`; DOGE is fully invested per trade with +/-5% exits and no loss limit. The pause switch covers only the recorder's bots.
- **Are paper results reliable? Not yet.** Costs are partly modelled (bid/ask, 3% fee setting; DOGE fee plus slippage; swing 0.25%/side in the research). Known defects: stale-quote trades, a truncated 25 Nov file, decision logs starting late on 25 and 27 Nov, assumed fills with no size impact, correlated duplicate bots, and tiny samples (13 Nov to 7 Dec in my read-only analysis: 1,026 closed options paper trades across 23 near-copy families, net -$3,488.66 on the local data).
- **Secrets:** workflows pass only repository secrets through `env`; no key-like literal was found by a pattern scan of `*.py/*.toml/*.json/*.yml` (limited check). Secret values and key permissions were not inspected: whether `ALPACA_KEY` is paper-only is UNKNOWN. The repository is **public** (VERIFIED), so all committed trade state is public, and nine early commits still contain a personal email address (history rewrite approved earlier, not completed as far as I can verify). Actions are pinned to tags (`@v7`), not commit hashes. Several workflows have `contents: write` for state commits.
- **Failure alerts:** only the watchdog sends Telegram messages. No workflow has an `if: failure()` alert step. GitHub's own failure e-mails reached the owner on 26 Nov (USER-REPORTED).
- **Dashboard/consolidated report:** a live GitHub Pages dashboard and a daily/weekly Telegram ranking exist; the stored register `audit/BOTS.md` is static (20 Nov). No automatically generated, cost-aware consolidated performance report was found.
- **Scheduling reliability:** observed run counts for doge (38) and watchdog (about 3 a day) show GitHub skipping most schedule-only starts; hand-over chains keep the pulse and recorder going. Reliance on schedule-only workflows is a weakness.

## 4. Before any SEPARATE decision to consider live trading (not a recommendation)
All of these would be preconditions, not triggers: independent out-of-sample evidence per strategy, pre-registered and including costs; independent (not near-copy) bots counted once; verified calendar and data-quality validation running on every session; fills tested against real executions on a paper broker for weeks; written loss limits enforced everywhere, including a pause that covers every bot; verified paper-only keys, a rotated and documented secret inventory, a private repository or removal of personal data from history; failure alerts that work when GitHub itself is the problem; a rehearsed shutdown; and your own explicit written approval at the time. Executing successfully does not imply a profitable or safe strategy.

## 5. Overall development checklist
- [ ] Decide fate of scalper, insiders, watch (disable schedules / remove secrets).
- [ ] Run the controls workflow in a supervised session and confirm what it stops.
- [ ] Make the pause cover DOGE and the swing account (needs approval: bot change).
- [ ] Failure alerts (e.g. `if: failure()` steps), independent heartbeat (needs approval: workflow change).
- [ ] Complete the git-history email rewrite or accept it; consider private repo.
- [ ] Verify Alpaca key type; rotate if unsure (user action).
- [ ] Wire the VS-2 validator behind a separate Phase B approval; verify the 2026 calendar before 31 Dec.
- [ ] Refresh `audit/BOTS.md` (dated 20 Nov); resolve PR #39 status.
- [ ] Store a consolidated, cost-aware performance report.
- [ ] Investigate 20 Nov recorder, 21 Nov weekly and 24 Nov daily failure causes (logs not recoverable here).

## 6. Not verified / limits
Run counts are for the latest 100 runs per workflow; the paper account in `state/paper.json`, the swing scanner's results, the live dashboard, the Telegram messages and secret values were not examined; GitHub log tails did not show failure causes for three old failures; run start times in GitHub differ from cron times for several workflows and I did not determine why.
