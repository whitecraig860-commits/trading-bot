# Offline session validator: design record (rule version VS-2)

**Status: Phase A only. Offline code and tests. Not deployed, not scheduled, no workflow, no branch.**
Code: `research/validate_session.py`, `research/market_calendar.py`. Tests: `tests/test_validate_session.py`
(fixtures in `tests/fixtures/validation/`).

## What this validates, and what it does not

It checks whether the saved records for a session are **complete and internally consistent**: the recorder saved, each bot
reached the end of its own operating hours, and quotes were live while the market was open.

It says **nothing about whether any strategy is profitable or has an edge**. A result of `complete` means the records are
complete, not that the strategy is good. It never invents trades or market data, and a missing file is never read as
"bot not running" or "strategy failed": it is `unknown / investigate`.

## LEGACY TELEGRAM NOTICE (unchanged behaviour, documented on purpose)

The Telegram validation line continues to read `audit/validation_log.csv`, the **legacy, unverified** log. Its date labels
(UTC dates, early runs), first-row-wins behaviour and weekday pattern are known to be unreliable. **The new validator does not make
that log reliable and does not change it.** Day counts and deviation counts shown in Telegram must be treated as unverified until a
separate, explicitly approved change to `tracker/weekly.py` is made. `.github/workflows/daily.yml`, `tracker/weekly.py` and all Telegram
behaviour are untouched by this work.

## Hard boundaries (enforced by the safety tests)

Standard library only. No network, market data, credentials, Telegram, broker or exchange. Never imports or runs bot, recorder or
workflow code. Reads saved records and local git history through read-only `git log / show / ls-tree / rev-parse` only. Writes only
into an explicitly supplied directory that is **outside the repository**, never overwrites a file (`open(..., "x")`), and never
appends to a legacy-format log. The only environment variables read are `PATH` and `HOME` (to launch read-only git).

## Version history (how a report's rules are identified)

Every result and every text report carries `rule_version` and `constants_hash` (header line `rule VS-2 (constants ...)`). The hash is
computed from the rule version **and** every constant, so a version bump always changes it, and a pinned-hash test fails if any constant
changes without a deliberate version bump. **Limit:** the hash does not cover the validator's logic, so a change to a rule that is not a
constant needs an explicit version bump under change control; the test cannot detect it.

| Version | Status | Constants hash | What it did |
|---|---|---|---|
| VS-1, development snapshot A | **never committed, never recorded in any history file**; only in the first Phase A report and scratch output | `42f707cf4652` (constants only) | shares exit slack 120 s; DOGE fixed $0.05 cash tolerance; a US session with every record check passing reported a plain `complete` even on the unverified calendar |
| VS-1, development snapshot B | **never committed, never recorded**; only in the report after the first review corrections | `6b9d0e88f128` (constants only) | slack 30 s; DOGE tolerance `0.005 * (2n - 1)` (valid but needlessly loose); `complete (provisional calendar)`; no per-trade DOGE reconciliation |
| **VS-2** | **current** | `846a92331447` (rule version + constants) | slack 30 s; DOGE constant half-cent tolerance and per-trade cost reconciliation (below); open positions reconciled through the cost chain; missing or malformed DOGE records are `unknown / investigate` |

A report labelled `rule VS-1` is a development report: it is not evidence and is not comparable with VS-2. The two VS-1 hashes were
computed from the constants alone, so they are not comparable with the VS-2 hash method either. Nothing in the repository, and no
history file, carries a VS-1 result. **Phase B note (not implemented, not authorised):** the history key `us:<date>:session` does not
contain the rule version, so a future VS-2 result for a date that already had a final row from an older rule version would be written as
a "correction". No such row exists anywhere, so this cannot occur now, but Phase B must make the key (or the reader) version-aware before
any history is written.

## Calendar: PROVISIONAL AND UNVERIFIED

`research/market_calendar.py` is a hand-entered table, **not an authoritative exchange calendar**. Only 26 Nov (no recorder files)
and 27 Nov (quotes freeze at 13:15, consistent with a 13:00 early close) are corroborated by this project's own records.
`VALID_THROUGH = 2026-12-31` is an **expiry limit, not proof of accuracy**: outside 2026-01-01..2026-12-31 the validator refuses to
assess (`unknown / investigate`). If records exist on a date the table lists as closed, the result is `unknown / investigate`
(calendar or records need checking). The table must be compared with the exchange's published calendar before anyone relies on it.

**Status qualifier (review correction).** While the calendar is unverified, a US session whose record checks all pass is reported as
`complete (provisional calendar)` (shown as `COMPLETE (PROVISIONAL CALENDAR)` in the text report), never as a plain `complete`.
A plain `complete` needs `calendar_verified = true`, which requires `market_calendar.VERIFIED = True` **and** `PROVISIONAL = False`;
both stay as they are until the table has been compared with the exchange's published calendar and that change is approved. The
expiry date never sets either. A result missing the field is treated as unverified. Every US result carries `calendar_verified`
and the calendar block's `provisional` / `verified` fields (machine-readable), and the text report prints
`calendar_verified: false`. Expired calendars stay `unknown / investigate`. Every hand-entered closure or early close that no saved
record corroborates carries an `entry_disclosure`: **24 Dec 2026 (listed as a 13:00 early close) is UNVERIFIED and UNCORROBORATED,
and nothing in this project confirms it is an early close**; 27 Nov is corroborated only by this project's own records.

## Constants (one block in `validate_session.py`, frozen; never tuned against results; a change needs change control and a new rule version)

| Constant | Value | Notes |
|---|---|---|
| STALE_LAG_SECONDS | 60 | `poll_time - quote_time` above this is stale |
| MAX_ROW_ISSUE_RATE | 0.05 | D1-D4, strictly above flags |
| MAX_STALE_POLL_FRACTION | 0.05 | P1 |
| MAX_STALE_SPAN_SECONDS | 300 | P2 |
| MIN_POLL_COVERAGE | 0.95 | P3, strictly below flags |
| MAX_POLL_GAP_SECONDS | 300 | P4 |
| POLL_CADENCE_SECONDS | 5 | expected-poll count |
| RECORDER_COMPLETE_POLL | 16:05 | recorder polled to 16:10+ on every normal day and on the 27 Nov early close |
| OPTIONS_FLAT | 15:55 | options bots' flat time |
| OPTIONS_FIRST_DECISION_BY | 10:00 | **added in Phase A**, not in earlier reports |
| SHARES_LAST_CHECK | 14:00 | shares bots' final scheduled check |
| SHARES_EXIT_DEADLINE | 15:45 | shares time-exit |
| SHARES_EXIT_SLACK_SECONDS | 30 | **added in Phase A (120 reduced to 30 on review)**: polling slack after 15:45; every real time-exit was recorded 3-7 s after 15:45:00 |
| DOGE_BAR_MINUTES / DOGE_LAST_BAR_OPEN | 15 / 23:45 | last bar of a UTC day opens 23:45Z |
| DOGE_RUN_GAP_MINUTES | 15 | informational |
| DOGE_LAG_MINUTES | 30 | `checked - last` |
| DOGE_PNL_ROUNDING_USD | 0.005 | half a cent: the most the final balance can differ from the whole-cent stored values, for any number of trades (replaces the fixed $0.05) |
| DOGE_CASH_FLOAT_EPS_USD | 0.000001 | floating-point allowance, also the tolerance of the per-trade cost chain |

**DOGE cash reconciliation (integrity flags only).** Each ledger snapshot is reconciled against itself using stored fields only.
Derivation, from `tracker/dogebot.py` as read (never run): the starting cash `start_usd` is a whole-cent number; at each buy the whole
(unrounded) cash is spent and the stored cost is `cost_k = round(cash, 2)`; at each sell the stored pnl is
`pnl_k = round(usd_k - cost_k, 2)`. Because `cost_k` is a whole-cent number, `round(usd_k - cost_k, 2) = round(usd_k, 2) - cost_k`: the pnl
rounding and the cost rounding **cancel**, and the next buy stores `cost_(k+1) = round(usd_k, 2) = cost_k + pnl_k`. The stored pnl values
therefore telescope, `sum(pnl) = round(usd_n, 2) - start_usd`, and `cash - (start_usd + sum(pnl)) = usd_n - round(usd_n, 2)`, at most half a
cent **for any number of trades**. (An earlier VS-1 snapshot used `0.005 * (2n - 1)`: valid, but it ignored the cancellation and grew without
limit, so it became too weak on long ledgers. No maximum trade count or invented threshold is needed with the constant bound.)
The checks:

* **a.** the first trade's `cost` equals `start_usd`;
* **b.** each later trade's `cost` equals the previous trade's `cost` plus its stored `pnl` (tolerance: the float allowance only, because
  every stored value is whole cents);
* **c.** no position open: `cash` equals `start_usd + sum(stored pnl)` within `0.005 + 0.000001` (within `0.000001` when there is no closed trade);
* **d.** position open: its `cost` equals the last closed trade's `cost + pnl` (or `start_usd` if none), and `cash` is 0 (the bot spends
  the whole balance at entry). An open position is therefore reconciled through the chain, not skipped.

A missing or malformed record is never a pass: `trades` absent or not a list, a trade that is not a record, a missing, non-numeric,
boolean, NaN or infinite `cost` or `pnl`, a missing or non-numeric `start_usd` or `cash`, a missing `open` key, an `open` that is neither
empty nor a record, or an open record without a numeric `cost` are all `unknown / investigate`, as is any mismatch. The only unexplained
exception is a balance landing within float precision of an exact half cent (about 1 chance in 10^10 per trade), which would show as a
one-cent difference and be reported, never silently accepted. The result's metrics record how many snapshots were reconciled
(`cash_reconciliation`). None of this calculates, reports or depends on profitability: a loss and a gain with consistent records give
identical validator output. On the real local ledger all 27 snapshots (25 closed, 2 with an open position) reconcile; the latest
4-trade ledger differs by $0.003005, inside the half-cent bound.

These were set before the validator existed, but the 17 existing sessions had already been seen, so they are **not an out-of-sample
test**; they are policy values.

## Stale-quote definitions

Row-based (denominators in brackets): **D1** invalid or missing `poll_time` [all rows]; **D2** unusable `quote_time` [R_s];
**D3** clock-ahead (`quote_time` later than `poll_time`) [R_s]; **D4** duplicate (`poll_time`, `contract`) rows [R_s].
Poll-based: **P1** stale polls / in-session polls; **P2** longest first-to-last span of consecutive stale polls (seconds);
**P3** coverage = in-session polls / expected polls ((close - 09:30) / 5 s); **P4** longest gap between consecutive in-session polls.

R_s = in-session rows after de-duplication (the **last** row per key is kept). In-session = `poll_time` on the session date,
09:30:00 <= t < close (16:00, or 13:00 on early-close days). A row with a missing/unparseable or wrong-date `poll_time` is invalid
and excluded from everything except D1. An unusable `quote_time` counts as infinite lag; clock-ahead rows count as lag 0 (not stale).
A poll is stale when its **median** row lag exceeds 60 s, so a poll with no usable rows is stale, and a poll whose rows are half or
more unusable is stale (conservative). A poll that returned nothing writes no rows and is therefore invisible except as a gap (P4).
Post-close rows are excluded, because the indicative feed stamps quotes with the poll time after the close.

## Completion evidence

* **Recorder:** the latest commit touching `state/quotes/<date>-*` must be a recorder save (subject `Option quotes ...`, not a merge),
  contain untruncated quote files, have a last poll at or after 16:05, and be dated no earlier than that poll.
  A merge/import commit gives **`pending: commit evidence unavailable`** (this is what the 13-24 Nov history shows).
  Without any local git history the result is **`pending: commit evidence unavailable`**: completion is never inferred from copied files.
* **Final state save:** state files are read **as they exist in the final recorder commit**, so an unchanged file still counts. A file
  changed by a later commit is `unknown / investigate`.
* **Options bots** (hours 09:45-15:30, flat 15:55): `open` empty, last decision at or after 15:55 (not 16:00), decision log started by
  10:00, every trade has an exit time. Last decision before 15:55 is an intermediate save (`pending`). Zero trades is
  `no trades as expected`. A position still open after 15:55 is `open position at close` (investigate).
* **Shares bots** (checks 10:00-14:00 only): **`done: true` is set when a trade is ENTERED, so it never establishes completion by
  itself.** No trade: last check `14:00` and `done` false = `no trades as expected`; an earlier last check is `pending`. A trade needs
  `exit` and `exit_t` (the open-trade form simply lacks them) on the session date by 15:45 + slack. A trade without an exit is
  `open position at close`.
* **DOGE** (UTC days, separate from the stock calendar, 24/7): the ledger holds **no bar history**, so the 96 expected bars are **not
  validated**. A UTC day is `complete` when a ledger snapshot at or after the day's end has `last` >= 23:45Z (the bot replays every closed
  bar since its last save, so the first snapshot after the day ends covers it). No snapshot after day end = `pending`; snapshots that do not
  reach the final bar = `ledger lag`; no snapshots = `unknown / investigate`. Snapshot gaps, `checked - last` lag and delayed-run counts are
  **informational only**; the local ledger history shows saves 6-26 hours apart, so gaps are routine. Only integrity concerns (the cash
  reconciliation above, `last` after `checked`, `last` moving backwards, earlier trades changing) make it `unknown / investigate`.
  Nothing infers a failed bot, a missing bar or an invented trade.

## Statuses

`complete` (needs a verified calendar), `complete (provisional calendar)`, `pending`, `stale quotes` (P1/P2), `quality flagged` (D1-D4, P3, P4, no polls), `unknown / investigate`,
`no trades as expected`, `no session` (closed per provisional calendar, no records), `open position at close`, `ledger lag`.
Overall precedence: unknown > pending > stale/quality > complete (provisional calendar) > complete.

## Append-only history

Rows: `row_id, key, written_at_utc, rule_version, validity (final | correction | legacy), supersedes, status, content_hash, payload`.
A duplicate run (same content hash as the displayed row) writes nothing. A different result is a new **correction** row naming the row
it supersedes; the original is never changed. Legacy rows are read from a copy, tagged `legacy`, and are never final: a legacy row alone
displays as `unverified legacy`; the first new result for its key supersedes the first legacy row. The displayed row is the single row nothing supersedes;
anything ambiguous (two heads, a row superseded twice, a missing target, a cycle, duplicate ids) is a **`conflict`** and no further rows are written.

## Known limitations

* The calendar is provisional and unverified (above).
* The local git history ends 29 Nov (December has no commit evidence here); 13-24 Nov exist only as one import merge; only 25 and 27 Nov have real save sequences.
* The expected-family set is supplied by the caller; the validator never decides a bot should have run from a missing file.
* The shares/options expected-versus-live **comparison** and any recomputation from bars are **not** included (they need market data; offline only).
* DOGE snapshot cadence on `live-data` is only known from a stale local ref (27 saves over 12 days).
* Thresholds are policy values, not an out-of-sample result. A passing validator proves records are complete, not that a strategy works.

## Phase B and C

Not part of this work: no workflow, no `validation-history` branch, no network or API access, no change to `daily.yml`, `weekly.py`,
any bot, recorder or DOGE code. Each needs separate explicit approval.
