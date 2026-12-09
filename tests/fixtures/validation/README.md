# Fixtures for tests/test_validate_session.py

Two kinds of data are used by the tests. They are kept apart on purpose.

## 1. Copied HISTORICAL records (the `real_*` files)

Copies of this project's own saved records, taken from a read-only scratch copy of the repository (through 8 Dec 2026).
Nothing was fetched from any API. The originals were not touched.

| File | What it is | Altered? |
|---|---|---|
| `real_excerpt_quotes_2026-12-07_first120rows.csv` | first 120 data rows of the first 7 Dec recorder quote file | rows unmodified; only the first 120 kept |
| `real_state_sharesbot_2026-12-07.json` | QQQ shares bot state, 7 Dec (no trade, last check 14:00) | no |
| `real_state_sharesbot_spy_2026-12-07.json` | SPY shares bot state, 7 Dec (one closed trade, `done: true`) | no |
| `real_state_qqqbot_2026-12-07_TRIMMED_decisions.json` | main options bot state, 7 Dec | **decisions trimmed to the first 3 and last 3** (3 trades kept) |
| `real_state_qqqbot_oneaday_2026-12-07_TRIMMED_decisions.json` | one-a-day options bot state, 7 Dec (no trades) | **decisions trimmed to the first 3 and last 3** |
| `real_doge_ledger_checked_2026-12-08T15-33Z.json` | DOGE ledger snapshot (`checked` 8 Dec 15:33 UTC) | no |
| `real_legacy_validation_log_copy.csv` | copy of `audit/validation_log.csv` (legacy, unverified) | no |

## 2. SYNTHETIC data

Everything else the tests use (full-day quote files, commit sequences, stale periods, corrupt rows, conflicting correction chains,
DOGE snapshot histories, and so on) is generated inside the tests, in temporary directories, and is synthetic. Synthetic tests prove
the validator's logic; they say nothing about real sessions.

No fixture contains credentials or secrets.
