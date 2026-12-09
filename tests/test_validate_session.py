"""
Offline tests for research/validate_session.py and research/market_calendar.py (Phase A).

Run (writes no bytecode into the repository):
    python3 -B -m unittest discover -s tests -p test_validate_session.py -v

Two kinds of test, kept in separate classes:
  * Historical*  - use COPIES of this project's own saved records (tests/fixtures/validation/real_*) or the repository's existing
                   local git history, read-only.
  * Synthetic*   - use data generated here in temporary directories. They prove logic, not anything about real sessions.
  * Safety*      - prove the boundaries (no writes outside the output dir, no network, no bot code, repeatable, repo untouched).
No test touches the network, credentials, a bot, a recorder, or any existing audit log. All outputs go to temp directories.
"""

import sys

sys.dont_write_bytecode = True  # never write __pycache__ into the repository

import ast
import builtins
import csv
import gzip
import hashlib
import io
import json
import os
import re
import socket
import subprocess
import tempfile
import unittest
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
FIX = HERE / "fixtures" / "validation"
sys.path.insert(0, str(REPO / "research"))

import market_calendar as mc  # noqa: E402
import validate_session as vs  # noqa: E402

NYZ, UTC = ZoneInfo("America/New_York"), timezone.utc
DAY = date(2026, 12, 3)  # a normal Thursday
EARLY = date(2026, 11, 27)  # early close
NOW = datetime(2026, 12, 5, 9, 0, 0)  # explicit "now" (naive NY) - results never depend on the real clock


# ---------------------------------------------------------------------------------------------------------------- builders
def ny_utc(day: date, hms: str) -> datetime:
    h, m, s = (int(x) for x in hms.split(":"))
    return datetime(day.year, day.month, day.day, h, m, s, tzinfo=NYZ).astimezone(UTC)


def fmt(t: datetime) -> str:
    return t.strftime("%Y-%m-%d %H:%M:%S")


QCOLS = ["poll_time", "contract", "expiry", "type", "strike", "bid", "ask", "bid_size", "ask_size", "quote_time", "last",
         "last_time", "qqq", "feed"]


def poll_rows(day, start="09:30:00", end="15:59:55", step=5, contracts=("C1", "P1"), lag=lambda t: 0, skip=lambda t: False):
    rows = []
    t = datetime.strptime(f"{day} {start}", "%Y-%m-%d %H:%M:%S")
    stop = datetime.strptime(f"{day} {end}", "%Y-%m-%d %H:%M:%S")
    while t <= stop:
        if not skip(t):
            for c in contracts:
                rows.append({"poll_time": fmt(t), "contract": c, "expiry": str(day), "type": c[0], "strike": "640.0", "bid": "1.0",
                             "ask": "1.1", "bid_size": "1", "ask_size": "1", "quote_time": fmt(t - timedelta(seconds=lag(t))),
                             "last": "1.0", "last_time": fmt(t - timedelta(minutes=15)), "qqq": "640", "feed": "indicative"})
        t += timedelta(seconds=step)
    return rows


def full_day(day, close="16:00", end_poll="16:10:30", lag=lambda t: 0, skip=lambda t: False):
    last_in = (datetime.strptime(f"{day} {close}:00", "%Y-%m-%d %H:%M:%S") - timedelta(seconds=5)).strftime("%H:%M:%S")
    rows = poll_rows(day, "09:30:00", last_in, lag=lag, skip=skip)
    post_start = datetime.strptime(f"{day} {close}:00", "%Y-%m-%d %H:%M:%S").strftime("%H:%M:%S")
    rows += poll_rows(day, post_start, end_poll)  # after the close, quote stamps simply track the poll (as in the real feed)
    return rows


def gz_bytes(rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, QCOLS, extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    return gzip.compress(buf.getvalue().encode(), mtime=0)  # mtime=0: byte-identical output on every run (repeatability test)


def jb(obj):
    return json.dumps(obj).encode()


def opts_state(day, first="09:30:04", last="16:10:05", open_=None, trades=None):
    return jb({"trades": trades or [], "open": open_, "range_done": [], "sent": [], "seen_bars": 0,
               "decisions": [{"t": f"{day} {first}", "out": "no signal"}, {"t": f"{day} {last}", "out": "no signal"}]})


def closed_trade(day):
    return {"t": f"{day} 09:45:03", "exit_t": f"{day} 10:09:32", "exit": 5.0, "pnl": 1.0}


def shares_trade(day, exit_t="15:45:04"):
    t = {"side": 1, "t": f"{day} 10:10:04", "entry": 600.0, "qty": 1.0, "atr": 1.0, "best": 0.0}
    if exit_t:
        t.update(exit=601.0, exit_t=f"{day} {exit_t}", why="time", pnl_usd=1.0)
    return t


def shares_state(day, trade=None, done=False, checked=("10:00", "14:00")):
    return jb({"trade": trade, "done": done, "sent": [], "checked": list(checked), "decisions": []})


def good_states(day):
    return {"qqqbot": opts_state(day, trades=[closed_trade(day)]), "qqqbot_oneaday": opts_state(day), "sharesbot": shares_state(day)}


def build_git(day, rows, *, final_ny="16:11:29", final_offset_days=0, subject=None, parents=1, states=None, mid_states=None,
              after_states=None):
    """Synthetic commit history: optional mid-day commit, the recorder's final commit, optional later commit."""
    subject = subject or f"Option quotes {day}"
    qpath = f"state/quotes/{day}-0930.csv.gz"
    states = good_states(day) if states is None else states
    commits = []
    if mid_states is not None:
        mid = {qpath: gz_bytes([r for r in rows if r["poll_time"][11:16] < "12:50"])}
        mid.update({f"state/{f}/{day}.json": b for f, b in mid_states.items()})
        commits.append((vs.Commit("c_mid", ny_utc(day, "12:50:00"), subject, 1), mid))
    final = {qpath: gz_bytes(rows)}
    final.update({f"state/{f}/{day}.json": b for f, b in states.items()})
    commits.append((vs.Commit("c_final", ny_utc(day + timedelta(days=final_offset_days), final_ny), subject, parents), final))
    if after_states is not None:
        later = dict(final)
        later.update({f"state/{f}/{day}.json": b for f, b in after_states.items()})
        commits.append((vs.Commit("c_after", ny_utc(day + timedelta(days=1), "09:00:00"), "later edit", 1), later))
    return vs.StaticGit(commits)


def check_day(day=DAY, rows=None, now=NOW, expected=(), **kw):
    rows = full_day(day) if rows is None else rows
    return vs.validate_us_session(day, now=now, git=build_git(day, rows, **kw), expected_families=expected)


def fam(res, name):
    return next(f for f in res["families"] if f["family"] == name)


def Z(day, hhmm):  # aware UTC time on a date
    h, m = hhmm.split(":")
    return datetime(day.year, day.month, day.day, int(h), int(m), tzinfo=UTC)


def dsnap(checked, last, trades=None, start=1000.0, cash=None, open_=None, src="s"):
    trades = [dict(t) for t in (trades or [])]  # copies: the helper never alters a caller's trade
    prev = start
    for t in trades:  # stored costs chain from the starting capital (as the real bot's do) unless a test sets one explicitly
        t.setdefault("cost", round(prev, 2))
        if isinstance(t.get("pnl"), (int, float)) and not isinstance(t.get("pnl"), bool):
            prev = t["cost"] + t["pnl"]
    cash = start + sum(t["pnl"] for t in trades) if cash is None else cash
    st = {"start_usd": start, "cash": cash, "open": open_, "trades": trades, "last": last.isoformat(), "checked": checked.isoformat()}
    return {"commit_time": checked, "state": st, "source": src}


def dtrade(entry, exit_, pnl=-10.0):
    return {"t": entry.isoformat(), "entry": 0.04, "exit_t": exit_.isoformat(), "exit": 0.038, "pnl": pnl, "why": "stop"}


# ======================================================================================================================
# CALENDAR (synthetic - tests the provisional table's mechanics, not its accuracy)
# ======================================================================================================================
class SyntheticCalendarTests(unittest.TestCase):
    def test_labelled_provisional_and_unverified(self):
        info = mc.session_info(DAY)
        self.assertTrue(info["provisional"])
        self.assertIn("PROVISIONAL", info["label"])
        self.assertIn("UNVERIFIED", mc.LABEL.upper())
        self.assertIn("NOT AN AUTHORITATIVE EXCHANGE CALENDAR", mc.__doc__)
        self.assertIn("expiry limit", mc.LABEL)

    def test_valid_through_is_an_expiry_limit(self):
        self.assertEqual(mc.VALID_THROUGH, date(2026, 12, 31))
        self.assertEqual(mc.session_info(date(2026, 12, 31))["status"], "open")  # inside the limit
        self.assertEqual(mc.session_info(date(2027, 1, 4))["status"], "calendar_expired")
        self.assertEqual(mc.session_info(date(2025, 12, 31))["status"], "calendar_expired")

    def test_kinds_of_day(self):
        self.assertEqual(mc.session_info(DAY)["status"], "open")
        self.assertEqual(mc.session_info(DAY)["close"], "16:00")
        self.assertEqual(mc.session_info(date(2026, 12, 5))["status"], "closed_weekend")
        self.assertEqual(mc.session_info(date(2026, 11, 26))["status"], "closed_holiday")
        self.assertEqual(mc.session_info(EARLY)["status"], "early_close")
        self.assertEqual(mc.session_info(EARLY)["close"], "13:00")

    def test_only_two_dates_are_corroborated_by_records(self):
        self.assertEqual(set(mc.CORROBORATED), {date(2026, 11, 26), date(2026, 11, 27)})
        self.assertIsNotNone(mc.session_info(EARLY)["corroborated_by_records"])
        self.assertIsNone(mc.session_info(DAY)["corroborated_by_records"])

    def test_holidays_and_early_closes_are_weekdays(self):
        for d in list(mc.HOLIDAYS) + list(mc.EARLY_CLOSES):
            self.assertLess(d.weekday(), 5, d)
            self.assertTrue(mc.VALID_FROM <= d <= mc.VALID_THROUGH)


# ======================================================================================================================
# CONSTANTS AND RULE VERSION
# ======================================================================================================================
class SyntheticConstantsTests(unittest.TestCase):
    def test_frozen_values(self):
        K = vs.K
        self.assertEqual(vs.RULE_VERSION, "VS-2")
        self.assertEqual((K.STALE_LAG_SECONDS, K.MAX_ROW_ISSUE_RATE, K.MAX_STALE_POLL_FRACTION, K.MAX_STALE_SPAN_SECONDS,
                          K.MIN_POLL_COVERAGE, K.MAX_POLL_GAP_SECONDS), (60, 0.05, 0.05, 300, 0.95, 300))
        self.assertEqual((K.RECORDER_COMPLETE_POLL, K.OPTIONS_FLAT, K.SHARES_LAST_CHECK, K.SHARES_EXIT_DEADLINE),
                         ("16:05", "15:55", "14:00", "15:45"))
        self.assertEqual((K.DOGE_BAR_MINUTES, K.DOGE_LAST_BAR_OPEN, K.DOGE_RUN_GAP_MINUTES, K.DOGE_LAG_MINUTES),
                         (15, "23:45", 15, 30))
        self.assertEqual(K.SHARES_EXIT_SLACK_SECONDS, 30)
        self.assertEqual((K.DOGE_PNL_ROUNDING_USD, K.DOGE_CASH_FLOAT_EPS_USD), (0.005, 0.000001))
        self.assertEqual(vs.RULE_VERSION, "VS-2")
        self.assertFalse(hasattr(K, "DOGE_CASH_TOLERANCE_USD"))  # the fixed $0.05 allowance no longer exists
        with self.assertRaises(Exception):
            K.STALE_LAG_SECONDS = 1  # frozen dataclass

    VS2_CONSTANTS = {
        "DOGE_BAR_MINUTES": 15, "DOGE_CASH_FLOAT_EPS_USD": 1e-06, "DOGE_LAG_MINUTES": 30, "DOGE_LAST_BAR_OPEN": "23:45",
        "DOGE_PNL_ROUNDING_USD": 0.005, "DOGE_RUN_GAP_MINUTES": 15, "MAX_POLL_GAP_SECONDS": 300, "MAX_ROW_ISSUE_RATE": 0.05,
        "MAX_STALE_POLL_FRACTION": 0.05, "MAX_STALE_SPAN_SECONDS": 300, "MIN_POLL_COVERAGE": 0.95,
        "OPTIONS_FIRST_DECISION_BY": "10:00", "OPTIONS_FLAT": "15:55", "POLL_CADENCE_SECONDS": 5,
        "RECORDER_COMPLETE_POLL": "16:05", "SESSION_OPEN": "09:30", "SHARES_EXIT_DEADLINE": "15:45",
        "SHARES_EXIT_SLACK_SECONDS": 30, "SHARES_LAST_CHECK": "14:00", "STALE_LAG_SECONDS": 60}
    VS2_HASH = "846a92331447"

    def test_vs2_constants_and_hash_are_pinned(self):
        # Changing ANY constant (or the rule version) must fail here until the version is bumped under change control.
        # Limit: the hash covers constants and the version only, not validator logic; a logic change needs a version bump too.
        import dataclasses
        self.assertEqual(dataclasses.asdict(vs.K), self.VS2_CONSTANTS)
        self.assertEqual(vs.CONSTANTS_HASH, self.VS2_HASH)
        recomputed = hashlib.sha256(json.dumps({"rule_version": "VS-2", "constants": self.VS2_CONSTANTS}, sort_keys=True).encode()).hexdigest()[:12]
        self.assertEqual(recomputed, self.VS2_HASH)

    def test_hash_is_distinct_from_every_development_vs1_hash_and_changes_with_the_version(self):
        for old in ("42f707cf4652", "6b9d0e88f128"):  # VS-1 development snapshots (computed from the constants alone)
            self.assertNotEqual(vs.CONSTANTS_HASH, old)
        other = hashlib.sha256(json.dumps({"rule_version": "VS-3", "constants": self.VS2_CONSTANTS}, sort_keys=True).encode()).hexdigest()[:12]
        self.assertNotEqual(other, self.VS2_HASH)  # same constants, different version -> different hash

    def test_every_result_carries_the_rule_version_and_constants_hash(self):
        for res in (check_day(), vs.validate_doge_day(date(2026, 12, 1), [], Z(date(2026, 12, 3), "00:00"))):
            self.assertEqual((res["rule_version"], res["constants_hash"]), ("VS-2", self.VS2_HASH))
        self.assertIn("rule VS-2 (constants 846a92331447)", vs.render_report(check_day()))

    def test_every_result_carries_the_rule_version(self):
        self.assertEqual(check_day()["rule_version"], "VS-2")
        self.assertEqual(vs.validate_doge_day(date(2026, 12, 1), [], Z(date(2026, 12, 3), "00:00"))["rule_version"], "VS-2")
        self.assertEqual(vs.validate_us_session(date(2027, 1, 4), now=NOW)["rule_version"], "VS-2")


# ======================================================================================================================
# QUOTE QUALITY (synthetic)
# ======================================================================================================================
class SyntheticQuoteQualityTests(unittest.TestCase):
    def q(self, rows, close="16:00"):
        return vs.quote_quality(rows, DAY, close)

    def test_clean_full_day_has_no_flags(self):
        q = self.q(full_day(DAY))
        self.assertEqual(q["flags"], [])
        self.assertEqual(q["polls_in_session"], 4680)
        self.assertEqual(q["P3_poll_coverage"], 1.0)
        self.assertGreater(q["rows_out_of_session"], 0)  # post-close rows are excluded from the in-session denominators

    def test_d1_missing_and_invalid_poll_time(self):
        rows = poll_rows(DAY, end="09:49:55")  # 240 polls x 2 = 480 rows
        for i in range(24):  # exactly 5% of 480 rows -> not flagged
            rows[i]["poll_time"] = "" if i % 2 else "garbage"
        q = self.q(rows)
        self.assertEqual(q["rows_invalid_poll_time"], 24)
        self.assertEqual(q["D1_invalid_poll_rate"], 0.05)
        self.assertNotIn("D1", q["flags"])
        rows[24]["poll_time"] = ""  # 25/480 > 5%
        self.assertIn("D1", self.q(rows)["flags"])

    def test_wrong_date_poll_time_counts_as_invalid(self):
        rows = poll_rows(DAY, end="09:30:55")
        rows[0]["poll_time"] = "2026-12-02 09:30:00"
        self.assertEqual(self.q(rows)["rows_invalid_poll_time"], 1)

    def test_d2_unusable_quote_time_is_infinite_lag(self):
        rows = poll_rows(DAY, end="09:30:55", contracts=("C1", "P1", "C2"))  # 12 polls x 3 rows
        for r in rows[:3]:  # every row of the first poll has an unusable quote_time -> a poll with no usable rows
            r["quote_time"] = "not a time"
        rows[3].pop("quote_time")  # missing field entirely, but only 1 of 3 rows of the second poll
        q = self.q(rows)
        self.assertEqual(q["rows_unusable_quote_time"], 4)
        self.assertEqual(q["polls_stale"], 1)  # the all-unusable poll is stale; 1 unusable row of 3 leaves the median fresh

    def test_d2_half_unusable_rows_in_a_poll_make_it_stale(self):
        rows = poll_rows(DAY, end="09:30:00")  # one poll, 2 rows
        rows[0]["quote_time"] = "x"
        self.assertEqual(self.q(rows)["polls_stale"], 1)  # median of [inf, 0] is inf: documented, conservative behaviour

    def test_d2_flagged_above_five_percent(self):
        rows = poll_rows(DAY, end="09:30:55")  # 24 rows
        for r in rows[:2]:  # 2/24 = 8.3% > 5%
            r["quote_time"] = ""
        self.assertIn("D2", self.q(rows)["flags"])

    def test_d3_clock_ahead_is_not_stale_but_is_counted(self):
        rows = poll_rows(DAY, end="09:30:55")
        for r in rows[:2]:
            r["quote_time"] = "2026-12-03 09:30:30"  # later than poll_time 09:30:00
        q = self.q(rows)
        self.assertEqual(q["rows_clock_ahead"], 2)
        self.assertEqual(q["polls_stale"], 0)
        self.assertIn("D3", q["flags"])  # 2/24 > 5%

    def test_d4_duplicates_keep_the_last_row(self):
        rows = poll_rows(DAY, end="09:30:55")
        stale_copies = [dict(rows[0], quote_time="2026-12-03 09:00:00"), dict(rows[1], quote_time="2026-12-03 09:00:00")]
        rows = stale_copies + rows  # the later (fresh) copy of the same (poll_time, contract) must win
        q = self.q(rows)
        self.assertEqual(q["rows_duplicate"], 2)
        self.assertEqual(q["rows_in_session_kept"], 24)
        self.assertEqual(q["rows_stale"], 0)
        self.assertEqual(q["D4_duplicate_rate"], round(2 / 24, 6))
        self.assertIn("D4", q["flags"])  # 2/24 = 8.3% > 5%
        one = self.q([stale_copies[0]] + poll_rows(DAY, end="09:30:55"))
        self.assertEqual(one["rows_duplicate"], 1)
        self.assertNotIn("D4", one["flags"])  # 1/24 = 4.2% is under the threshold

    def test_p1_boundary_at_five_percent(self):
        rows = poll_rows(DAY, end="09:38:15", lag=lambda t: 120 if t.second == 0 and t.minute in (31, 33, 35, 37, 39) and False else 0)
        # 100 polls (09:30:00-09:38:15); make exactly 5 non-consecutive polls stale
        stale_times = {datetime(2026, 12, 3, 9, 31, 0), datetime(2026, 12, 3, 9, 32, 0), datetime(2026, 12, 3, 9, 33, 0),
                       datetime(2026, 12, 3, 9, 34, 0), datetime(2026, 12, 3, 9, 35, 0)}
        rows = poll_rows(DAY, end="09:38:15", lag=lambda t: 120 if t in stale_times else 0)
        q = self.q(rows)
        self.assertEqual(q["polls_in_session"], 100)
        self.assertEqual(q["P1_stale_poll_fraction"], 0.05)
        self.assertNotIn("P1", q["flags"])
        stale_times.add(datetime(2026, 12, 3, 9, 36, 0))
        self.assertIn("P1", self.q(poll_rows(DAY, end="09:38:15", lag=lambda t: 120 if t in stale_times else 0))["flags"])

    def test_p2_long_stale_run_is_caught_even_when_overall_percentage_is_small(self):
        def run(end_stale):
            return self.q(full_day(DAY, lag=lambda t: 120 if datetime(2026, 12, 3, 10, 0, 0) <= t <= end_stale else 0))
        ok = run(datetime(2026, 12, 3, 10, 5, 0))  # span exactly 300 s
        self.assertEqual(ok["P2_longest_stale_span_s"], 300.0)
        self.assertNotIn("P2", ok["flags"])
        bad = run(datetime(2026, 12, 3, 10, 5, 5))  # span 305 s
        self.assertIn("P2", bad["flags"])
        self.assertLess(bad["P1_stale_poll_fraction"], 0.05)  # the percentage alone would NOT have caught it
        self.assertNotIn("P1", bad["flags"])

    def test_p3_coverage_late_start(self):
        q = self.q(full_day(DAY, skip=lambda t: t < datetime(2026, 12, 3, 10, 31, 0)))
        self.assertIn("P3", q["flags"])
        self.assertLess(q["P3_poll_coverage"], 0.95)

    def test_p4_longest_gap_boundary(self):
        def gap(seconds):
            a = poll_rows(DAY, "09:30:00", "09:40:00")
            b = poll_rows(DAY, "09:40:00", "09:50:00")
            shift = timedelta(seconds=seconds)
            b = [dict(r, poll_time=fmt(datetime.strptime(r["poll_time"], "%Y-%m-%d %H:%M:%S") + shift - timedelta(seconds=0)),
                      quote_time=fmt(datetime.strptime(r["quote_time"], "%Y-%m-%d %H:%M:%S") + shift)) for r in b if r["poll_time"] > a[-1]["poll_time"]]
            return self.q(a + b)["P4_longest_poll_gap_s"]
        self.assertEqual(gap(295), 300.0)  # last poll 09:40:00, next 09:40:05+295 = 09:45:00 -> 300 s, not flagged
        rows = poll_rows(DAY, "09:30:00", "09:40:00") + poll_rows(DAY, "09:45:05", "09:50:00")
        self.assertIn("P4", self.q(rows)["flags"])  # 305 s
        rows = poll_rows(DAY, "09:30:00", "09:40:00") + poll_rows(DAY, "09:45:00", "09:50:00")
        self.assertNotIn("P4", self.q(rows)["flags"])  # exactly 300 s

    def test_staleness_after_the_close_is_ignored_and_the_early_close_window_applies(self):
        # normal close: quotes freeze after 16:00 -> no flag
        rows = poll_rows(DAY, "09:30:00", "15:59:55") + poll_rows(DAY, "16:00:00", "16:10:30", lag=lambda t: 3600)
        self.assertEqual(self.q(rows)["flags"], [])
        # early close (13:00): quotes freeze at 13:15 like 27 Nov -> in-session window ends at 13:00, so not flagged
        rows = (poll_rows(EARLY, "09:30:00", "12:59:55") + poll_rows(EARLY, "13:00:00", "16:10:30", lag=lambda t: 3600))
        self.assertEqual(vs.quote_quality(rows, EARLY, "13:00")["flags"], [])
        # the same data judged against a 16:00 window WOULD be stale (why the calendar matters)
        self.assertIn("P1", vs.quote_quality(rows, EARLY, "16:00")["flags"])

    def test_truncated_gzip_keeps_complete_lines_only(self):
        data = gz_bytes(poll_rows(DAY, end="09:35:00"))
        rows, trunc = vs.read_quote_bytes(data[: len(data) // 2])
        self.assertTrue(trunc)
        self.assertGreater(len(rows), 0)
        for r in rows:
            self.assertIsNotNone(vs.parse_ts(r["poll_time"]))  # no partial last line
        rows, trunc = vs.read_quote_bytes(data)
        self.assertFalse(trunc)

    def test_no_rows_at_all_is_flagged_not_divided_by_zero(self):
        q = self.q([])
        self.assertIn("NO_POLLS", q["flags"])


# ======================================================================================================================
# US SESSION (synthetic commit histories)
# ======================================================================================================================
class SyntheticUsSessionTests(unittest.TestCase):
    def test_normal_session_is_complete(self):
        res = check_day(expected=("qqqbot", "sharesbot"))
        self.assertEqual(res["status"], vs.S_COMPLETE_PROVISIONAL, res["reasons"])
        self.assertEqual(res["commit_evidence"], "available")
        self.assertEqual(fam(res, "qqqbot")["status"], vs.S_COMPLETE)
        self.assertEqual(fam(res, "qqqbot_oneaday")["status"], vs.S_NO_TRADES)
        self.assertEqual(fam(res, "sharesbot")["status"], vs.S_NO_TRADES)
        self.assertIn("nothing about whether any strategy is profitable", res["interpretation"].replace("says nothing about whether any "
                      "strategy is profitable", "nothing about whether any strategy is profitable"))

    def test_early_close_session_with_quotes_frozen_after_close(self):
        rows = full_day(EARLY, close="13:00", end_poll="16:10:54", lag=lambda t: 3600 if t.hour >= 13 else 0)
        res = check_day(EARLY, rows, now=datetime(2026, 11, 30, 9), final_ny="16:11:29")
        self.assertEqual(res["calendar"]["status"], "early_close")
        self.assertEqual(res["quote_quality"]["flags"], [])
        self.assertEqual(res["status"], vs.S_COMPLETE_PROVISIONAL, res["reasons"])

    def test_weekend_with_no_records_is_no_session(self):
        sat = date(2026, 12, 5)
        res = vs.validate_us_session(sat, now=datetime(2026, 12, 8), git=vs.StaticGit([(vs.Commit("x", Z(sat, "12:00"), "x", 1), {})]))
        self.assertEqual(res["status"], vs.S_NO_SESSION)

    def test_weekend_with_records_is_unknown_not_assumed(self):
        sat = date(2026, 12, 5)
        res = vs.validate_us_session(sat, now=datetime(2026, 12, 8), git=build_git(sat, full_day(sat)))
        self.assertEqual(res["status"], vs.S_UNKNOWN)
        self.assertIn("calendar or records need checking", res["reasons"][0])

    def test_holiday_with_and_without_records(self):
        hol = date(2026, 11, 26)
        empty = vs.StaticGit([(vs.Commit("x", Z(hol, "12:00"), "x", 1), {})])
        self.assertEqual(vs.validate_us_session(hol, now=datetime(2026, 11, 30), git=empty)["status"], vs.S_NO_SESSION)
        self.assertEqual(vs.validate_us_session(hol, now=datetime(2026, 11, 30), git=build_git(hol, full_day(hol)))["status"], vs.S_UNKNOWN)

    def test_expired_calendar_refuses_assessment(self):
        d = date(2027, 1, 4)
        res = vs.validate_us_session(d, now=datetime(2027, 1, 6), git=build_git(d, full_day(d)))
        self.assertEqual(res["status"], vs.S_UNKNOWN)
        self.assertEqual(res["calendar"]["status"], "calendar_expired")
        self.assertIsNone(res["recorder"])
        self.assertEqual(res["families"], [])
        self.assertIn("no definitive assessment", res["reasons"][0])

    def test_stale_quote_period_gives_stale_quotes(self):
        rows = full_day(DAY, lag=lambda t: 300 if datetime(2026, 12, 3, 11, 0, 0) <= t <= datetime(2026, 12, 3, 11, 20, 0) else 0)
        res = check_day(rows=rows)
        self.assertEqual(res["status"], vs.S_STALE)
        self.assertIn("P2", res["quote_quality"]["flags"])

    def test_polling_gap_gives_quality_flagged(self):
        rows = full_day(DAY, skip=lambda t: datetime(2026, 12, 3, 11, 0, 0) <= t < datetime(2026, 12, 3, 11, 10, 0))
        res = check_day(rows=rows)
        self.assertEqual(res["status"], vs.S_QUALITY)
        self.assertIn("P4", res["quote_quality"]["flags"])

    def test_missing_recorder_commit_is_unknown_never_not_running(self):
        res = vs.validate_us_session(DAY, now=NOW, git=vs.StaticGit([(vs.Commit("x", Z(DAY, "12:00"), "other", 1), {"readme": b"x"})]))
        self.assertEqual(res["status"], vs.S_UNKNOWN)
        self.assertNotIn("not running", json.dumps(res).replace("was not running", "").replace("not proof the bot was not running", ""))

    def test_expected_family_with_missing_file_is_unknown_not_not_running(self):
        res = check_day(expected=("qqqbot_picks",))
        f = fam(res, "qqqbot_picks")
        self.assertEqual(f["status"], vs.S_UNKNOWN)
        self.assertEqual(res["status"], vs.S_UNKNOWN)
        self.assertIn("not proof", f["reasons"][0])

    def test_family_files_present_are_not_required_unless_expected(self):
        res = check_day(states={"qqqbot": opts_state(DAY)})
        self.assertEqual([f["family"] for f in res["families"]], ["qqqbot"])
        self.assertEqual(res["status"], vs.S_COMPLETE_PROVISIONAL)

    def test_delayed_recorder_save_next_day_is_still_evidenced(self):
        res = check_day(final_ny="06:00:00", final_offset_days=1, now=datetime(2026, 12, 6, 9))
        self.assertEqual(res["status"], vs.S_COMPLETE_PROVISIONAL, res["reasons"])
        self.assertGreater(res["recorder"]["save_delay_after_session_close_min"], 600)

    def test_recorder_last_poll_before_1605_is_pending(self):
        res = check_day(rows=full_day(DAY, end_poll="16:04:55"))
        self.assertEqual(res["status"], vs.S_PENDING)
        self.assertIn("before 16:05", " ".join(res["reasons"]))

    def test_recorder_last_poll_exactly_1605_is_accepted(self):
        self.assertEqual(check_day(rows=full_day(DAY, end_poll="16:05:00"))["status"], vs.S_COMPLETE_PROVISIONAL)

    def test_final_commit_before_its_own_last_poll_is_inconsistent(self):
        res = check_day(final_ny="16:08:00")  # rows run to 16:10:30
        self.assertEqual(res["status"], vs.S_UNKNOWN)

    def test_merge_or_import_commit_is_commit_evidence_unavailable(self):
        res = check_day(subject="Merge pull request #43 from x", parents=2)
        self.assertEqual(res["status"], vs.S_PENDING)
        self.assertEqual(res["commit_evidence"], "unavailable")
        self.assertIn("commit evidence unavailable", res["reasons"][0])

    def test_git_unavailable_never_infers_completion_from_copied_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "state" / "quotes").mkdir(parents=True)
            (root / "state" / "quotes" / f"{DAY}-0930.csv.gz").write_bytes(gz_bytes(full_day(DAY)))
            for f, b in good_states(DAY).items():
                (root / "state" / f).mkdir(parents=True)
                (root / "state" / f / f"{DAY}.json").write_bytes(b)
            res = vs.validate_us_session(DAY, now=NOW, git=vs.NoGit(), copy=vs.DirSource(root))
        self.assertEqual(res["status"], vs.S_PENDING)
        self.assertEqual(res["commit_evidence"], "unavailable")
        self.assertIn("commit evidence unavailable", res["reasons"][0])
        self.assertIn("NOT evidence of completion", res["content_only"]["label"])
        self.assertEqual(res["content_only"]["quote_quality"]["flags"], [])  # informational content is still reported
        text = vs.render_report(res)
        self.assertIn("NOT evidence of completion", text)  # the text report cannot show copied-file 'complete' unlabelled
        self.assertIn("content: complete", text)
        self.assertNotIn("  qqqbot                 complete", text)

    def test_truncated_quote_file_in_final_commit_is_pending(self):
        git = build_git(DAY, full_day(DAY))
        path = f"state/quotes/{DAY}-0930.csv.gz"
        data = git.trees["c_final"][path]
        git.trees["c_final"][path] = data[: len(data) // 2]
        res = vs.validate_us_session(DAY, now=NOW, git=git)
        self.assertEqual(res["status"], vs.S_PENDING)
        self.assertIn("truncated", " ".join(res["reasons"]))

    def test_session_day_not_ended_is_pending(self):
        res = check_day(now=datetime(2026, 12, 3, 18, 0, 0))
        self.assertEqual(res["status"], vs.S_PENDING)

    # ---- options family ----
    def test_options_intermediate_save_is_pending(self):
        res = check_day(states={"qqqbot": opts_state(DAY, last="15:53:05")})
        self.assertEqual(fam(res, "qqqbot")["status"], vs.S_PENDING)
        self.assertEqual(res["status"], vs.S_PENDING)

    def test_options_decision_at_exactly_1555_is_accepted(self):
        res = check_day(states={"qqqbot": opts_state(DAY, last="15:55:00")})
        self.assertEqual(fam(res, "qqqbot")["status"], vs.S_NO_TRADES)

    def test_options_does_not_require_a_decision_at_the_market_close(self):
        # a bot that stopped deciding at 15:56 is complete: its own hours end at the 15:55 flat time
        res = check_day(states={"qqqbot": opts_state(DAY, last="15:56:10", trades=[closed_trade(DAY)])})
        self.assertEqual(fam(res, "qqqbot")["status"], vs.S_COMPLETE)

    def test_options_open_position_after_flat_time(self):
        res = check_day(states={"qqqbot": opts_state(DAY, open_={"t": f"{DAY} 15:00:00", "type": "C"})})
        self.assertEqual(fam(res, "qqqbot")["status"], vs.S_OPEN)
        self.assertEqual(res["status"], vs.S_UNKNOWN)

    def test_options_open_position_before_flat_time_is_just_intermediate(self):
        res = check_day(states={"qqqbot": opts_state(DAY, last="14:00:00", open_={"t": f"{DAY} 13:00:00"})})
        self.assertEqual(fam(res, "qqqbot")["status"], vs.S_PENDING)

    def test_options_late_start_cannot_establish_no_trades(self):
        res = check_day(states={"qqqbot": opts_state(DAY, first="12:33:00")})
        self.assertEqual(fam(res, "qqqbot")["status"], vs.S_UNKNOWN)
        self.assertIn("entry window", fam(res, "qqqbot")["reasons"][0])

    def test_options_trade_without_exit_while_flat_is_unknown(self):
        res = check_day(states={"qqqbot": opts_state(DAY, trades=[{"t": f"{DAY} 10:00:00", "exit_t": None}])})
        self.assertEqual(fam(res, "qqqbot")["status"], vs.S_UNKNOWN)

    def test_options_decisions_on_another_date_or_unreadable_state(self):
        other = jb({"trades": [], "open": None, "decisions": [{"t": "2026-12-02 09:30:00"}, {"t": "2026-12-02 16:00:00"}]})
        self.assertEqual(fam(check_day(states={"qqqbot": other}), "qqqbot")["status"], vs.S_UNKNOWN)
        self.assertEqual(fam(check_day(states={"qqqbot": b"{not json"}), "qqqbot")["status"], vs.S_UNKNOWN)
        self.assertEqual(fam(check_day(states={"qqqbot": jb({"x": 1})}), "qqqbot")["status"], vs.S_UNKNOWN)

    # ---- shares family ----
    def test_shares_done_true_alone_is_not_completion(self):
        # done is set at ENTRY; a trade without an exit record is an open position, not a finished session
        res = check_day(states={"sharesbot": shares_state(DAY, trade=shares_trade(DAY, exit_t=None), done=True, checked=("10:00", "10:10"))})
        self.assertEqual(fam(res, "sharesbot")["status"], vs.S_OPEN)
        self.assertEqual(res["status"], vs.S_UNKNOWN)

    def test_shares_done_true_with_exit_is_complete(self):
        res = check_day(states={"sharesbot": shares_state(DAY, trade=shares_trade(DAY), done=True, checked=("10:00", "10:10"))})
        self.assertEqual(fam(res, "sharesbot")["status"], vs.S_COMPLETE)

    def test_shares_final_1400_check_without_trade_is_no_trades(self):
        self.assertEqual(fam(check_day(), "sharesbot")["status"], vs.S_NO_TRADES)

    def test_shares_intermediate_save_before_1400_is_pending(self):
        res = check_day(states={"sharesbot": shares_state(DAY, checked=("10:00", "12:30"))})
        self.assertEqual(fam(res, "sharesbot")["status"], vs.S_PENDING)
        self.assertEqual(res["status"], vs.S_PENDING)

    def test_shares_inconsistent_states_are_unknown(self):
        self.assertEqual(fam(check_day(states={"sharesbot": shares_state(DAY, done=True)}), "sharesbot")["status"], vs.S_UNKNOWN)
        self.assertEqual(fam(check_day(states={"sharesbot": shares_state(DAY, trade=shares_trade(DAY), done=False)}), "sharesbot")["status"], vs.S_UNKNOWN)
        self.assertEqual(fam(check_day(states={"sharesbot": shares_state(DAY, checked=())}), "sharesbot")["status"], vs.S_UNKNOWN)
        self.assertEqual(fam(check_day(states={"sharesbot": shares_state(DAY, trade={"side": 1}, done=True)}), "sharesbot")["status"], vs.S_UNKNOWN)

    def test_shares_exit_deadline_with_slack(self):
        # slack is 30 s: the deadline is 15:45:30 inclusive
        def st(t):
            return fam(check_day(states={"sharesbot": shares_state(DAY, trade=shares_trade(DAY, t), done=True)}), "sharesbot")["status"]
        self.assertEqual(st("15:45:29"), vs.S_COMPLETE)
        self.assertEqual(st("15:45:30"), vs.S_COMPLETE)
        self.assertEqual(st("15:45:31"), vs.S_UNKNOWN)
        self.assertEqual(st("15:46:59"), vs.S_UNKNOWN)  # the old 120 s slack would have accepted this
        self.assertEqual(st("11:02:00"), vs.S_COMPLETE)  # a stop/trail exit well before the deadline

    def test_shares_slack_is_30_and_historical_exits_still_classify_as_expected(self):
        self.assertEqual(vs.K.SHARES_EXIT_SLACK_SECONDS, 30)
        # every real time-exit seen in the records was recorded 3-7 s after 15:45:00 (15:45:03 .. 15:45:07)
        for sec in (3, 4, 5, 6, 7):
            res = check_day(states={"sharesbot": shares_state(DAY, trade=shares_trade(DAY, f"15:45:{sec:02d}"), done=True)})
            self.assertEqual(fam(res, "sharesbot")["status"], vs.S_COMPLETE, sec)
        # the 3 December trail exit (13:20:04) is nowhere near the deadline and is unaffected
        trail = shares_trade(DAY, "13:20:04")
        trail["why"] = "trail"
        res = check_day(states={"sharesbot": shares_state(DAY, trade=trail, done=True)})
        self.assertEqual(fam(res, "sharesbot")["status"], vs.S_COMPLETE)

    def test_unchanged_file_in_final_commit_still_counts(self):
        shares = shares_state(DAY, trade=shares_trade(DAY), done=True, checked=("10:00", "10:10"))
        mid = {"sharesbot": shares, "qqqbot": opts_state(DAY, last="12:49:00")}
        final = {"sharesbot": shares, "qqqbot": opts_state(DAY)}
        res = check_day(states=final, mid_states=mid)
        f = fam(res, "sharesbot")
        self.assertEqual(f["status"], vs.S_COMPLETE)
        self.assertTrue(f["evidence"]["file_unchanged_in_final_commit"])  # last touched by the mid-day commit, still in the final tree
        self.assertFalse(fam(res, "qqqbot")["evidence"]["file_unchanged_in_final_commit"])

    def test_file_modified_after_the_final_commit_is_unknown(self):
        changed = opts_state(DAY, trades=[closed_trade(DAY), closed_trade(DAY)])  # genuinely different bytes from the final-commit file
        res = check_day(after_states={"qqqbot": changed})
        self.assertEqual(fam(res, "qqqbot")["status"], vs.S_UNKNOWN)
        # an identical re-commit of the same bytes is NOT a modification
        same = check_day(after_states={"qqqbot": good_states(DAY)["qqqbot"]})
        self.assertEqual(fam(same, "qqqbot")["status"], vs.S_COMPLETE)
        self.assertIn("AFTER the final", fam(res, "qqqbot")["reasons"][0])

    def test_intermediate_save_then_final_save(self):
        mid = {"qqqbot": opts_state(DAY, last="15:53:05")}
        final = {"qqqbot": opts_state(DAY, last="16:10:05")}
        self.assertEqual(fam(check_day(states=final, mid_states=mid), "qqqbot")["status"], vs.S_NO_TRADES)  # final commit is read, not the mid-day one

    def test_expected_family_present_and_missing_never_says_not_running(self):
        text = json.dumps(check_day(expected=("sharesbot_spy",)))
        self.assertNotIn('"not running"', text)


# ======================================================================================================================
# PROVISIONAL-CALENDAR STATUS (an unverified calendar can never give an unqualified COMPLETE)
# ======================================================================================================================
class _VerifiedCalendar:
    """Test double standing in for a calendar someone has independently verified. The real module is never verified."""
    session_info = staticmethod(lambda d: {**mc.session_info(d), "provisional": False, "verified": True})
    is_trading_day = staticmethod(mc.is_trading_day)


class _CalendarMissingVerifiedKey:
    session_info = staticmethod(lambda d: {k: v for k, v in mc.session_info(d).items() if k != "verified"})
    is_trading_day = staticmethod(mc.is_trading_day)


class SyntheticCalendarStatusTests(unittest.TestCase):
    def run_with(self, calendar, day=DAY, rows=None, now=NOW):
        rows = full_day(day) if rows is None else rows
        return vs.validate_us_session(day, now=now, git=build_git(day, rows), calendar=calendar)

    def test_real_calendar_is_never_verified(self):
        self.assertTrue(mc.PROVISIONAL)
        self.assertFalse(mc.VERIFIED)
        self.assertFalse(mc.session_info(DAY)["verified"])

    def test_unverified_calendar_gives_qualified_complete_everywhere(self):
        res = check_day()
        self.assertEqual(res["status"], "complete (provisional calendar)")
        self.assertNotEqual(res["status"], vs.S_COMPLETE)
        self.assertIs(res["calendar_verified"], False)           # machine-readable
        self.assertIs(res["calendar"]["provisional"], True)
        self.assertIs(res["calendar"]["verified"], False)
        self.assertTrue(any("PROVISIONAL" in r for r in res["reasons"]))
        text = vs.render_report(res)
        self.assertIn("status: COMPLETE (PROVISIONAL CALENDAR)", text)  # human-readable headline carries the caveat
        self.assertIn("calendar_verified: false", text)
        self.assertNotIn("status: COMPLETE\n", text)
        # and it survives a JSON round trip (the machine-readable output)
        back = json.loads(json.dumps(res))
        self.assertEqual((back["status"], back["calendar_verified"]), ("complete (provisional calendar)", False))

    def test_only_a_verified_calendar_gives_plain_complete(self):
        res = self.run_with(_VerifiedCalendar)
        self.assertEqual(res["status"], vs.S_COMPLETE, res["reasons"])
        self.assertIs(res["calendar_verified"], True)
        self.assertIn("status: COMPLETE\n", vs.render_report(res))
        self.assertNotIn("PROVISIONAL CALENDAR", vs.render_report(res))

    def test_missing_verified_key_fails_safe_to_unverified(self):
        res = self.run_with(_CalendarMissingVerifiedKey)
        self.assertEqual(res["status"], vs.S_COMPLETE_PROVISIONAL)
        self.assertIs(res["calendar_verified"], False)

    def test_provisional_flag_alone_cannot_be_overridden_by_the_verified_flag(self):
        # both locks are needed: VERIFIED True with PROVISIONAL still True stays unverified
        with mock.patch.object(mc, "VERIFIED", True):
            self.assertFalse(mc.session_info(DAY)["verified"])
            self.assertEqual(check_day()["status"], vs.S_COMPLETE_PROVISIONAL)

    def test_qualification_does_not_hide_worse_results(self):
        # precedence is unchanged: unknown / pending / stale outrank the qualified complete
        self.assertEqual(check_day(rows=full_day(DAY, end_poll="16:04:55"))["status"], vs.S_PENDING)
        self.assertEqual(check_day(states={"sharesbot": shares_state(DAY, trade=shares_trade(DAY, exit_t=None), done=True)})["status"], vs.S_UNKNOWN)
        self.assertEqual(self.run_with(_VerifiedCalendar, rows=full_day(DAY, end_poll="16:04:55"))["status"], vs.S_PENDING)

    def test_expired_calendar_stays_unknown_even_with_perfect_records(self):
        d = date(2027, 1, 4)
        res = vs.validate_us_session(d, now=datetime(2027, 1, 6), git=build_git(d, full_day(d)))
        self.assertEqual(res["status"], vs.S_UNKNOWN)
        self.assertIs(res["calendar_verified"], False)
        self.assertNotIn("complete", res["status"])
        self.assertIn("status: UNKNOWN / INVESTIGATE", vs.render_report(res))

    def test_no_us_result_can_carry_plain_complete_with_the_real_calendar(self):
        for res in (check_day(), check_day(EARLY, full_day(EARLY, close="13:00", end_poll="16:10:54",
                                                           lag=lambda t: 3600 if t.hour >= 13 else 0), now=datetime(2026, 11, 30, 9))):
            self.assertNotEqual(res["status"], vs.S_COMPLETE)

    def test_24_december_is_marked_unverified_and_uncorroborated(self):
        xmas_eve = date(2026, 12, 24)
        info = mc.session_info(xmas_eve)
        self.assertEqual(info["status"], "early_close")           # still what the table lists...
        self.assertIsNone(info["corroborated_by_records"])         # ...but nothing corroborates it
        self.assertFalse(info["verified"])
        self.assertIn("UNVERIFIED", info["entry_disclosure"])
        self.assertIn("UNCORROBORATED", info["entry_disclosure"])
        self.assertIn("NOT confirmed", info["entry_disclosure"])
        self.assertNotIn("confirmed as an early close by", info["entry_disclosure"].replace("NOT confirmed as an early close by", ""))
        self.assertIn("UNVERIFIED and UNCORROBORATED", mc.session_info(date(2026, 12, 25))["entry_disclosure"])
        res = vs.validate_us_session(xmas_eve, now=datetime(2026, 12, 28), git=build_git(xmas_eve, full_day(xmas_eve, close="13:00")))
        text = vs.render_report(res)
        self.assertIn("UNCORROBORATED", text)
        self.assertIn("calendar_verified: false", text)
        self.assertEqual(res["calendar"]["entry_disclosure"], info["entry_disclosure"])

    def test_27_november_disclosure_says_only_corroborated_by_own_records(self):
        d = mc.session_info(EARLY)["entry_disclosure"]
        self.assertIn("corroborated only by this project's own records", d)
        self.assertNotIn("UNCORROBORATED", d)


# ======================================================================================================================
# DOGE (synthetic)
# ======================================================================================================================
class SyntheticDogeTests(unittest.TestCase):
    D = date(2026, 12, 5)  # a Saturday: DOGE has no weekend or holiday skip

    def test_complete_utc_day_on_a_saturday(self):
        snaps = [dsnap(Z(self.D, "10:04"), Z(self.D, "09:45")), dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"))]
        res = vs.validate_doge_day(self.D, snaps, Z(date(2026, 12, 6), "06:00"))
        self.assertEqual(res["status"], vs.S_COMPLETE, res["reasons"])
        self.assertFalse(res["bars_assessed"])
        self.assertIn("NOT validated", res["bar_note"])
        self.assertEqual(vs.validate_doge_day(date(2026, 12, 6), snaps + [dsnap(Z(date(2026, 12, 7), "01:00"), Z(date(2026, 12, 6), "23:45"))],
                                              Z(date(2026, 12, 7), "06:00"))["status"], vs.S_COMPLETE)  # Sunday too

    def test_day_not_ended_is_pending(self):
        res = vs.validate_doge_day(self.D, [dsnap(Z(self.D, "10:04"), Z(self.D, "09:45"))], Z(self.D, "23:00"))
        self.assertEqual(res["status"], vs.S_PENDING)

    def test_no_snapshots_is_unknown_not_a_failure(self):
        res = vs.validate_doge_day(self.D, [], Z(date(2026, 12, 7), "00:00"))
        self.assertEqual(res["status"], vs.S_UNKNOWN)
        self.assertIn("not evidence of a failed bot", res["reasons"][0])

    def test_no_snapshot_after_day_end_is_pending_delayed_not_failed(self):
        res = vs.validate_doge_day(self.D, [dsnap(Z(self.D, "10:04"), Z(self.D, "09:45"))], Z(date(2026, 12, 8), "00:00"))
        self.assertEqual(res["status"], vs.S_PENDING)
        self.assertIn("not a bot failure", res["reasons"][0])

    def test_snapshot_after_end_but_ledger_behind_is_ledger_lag_until_a_later_one_covers(self):
        behind = dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:15"), src="b")
        res = vs.validate_doge_day(self.D, [behind], Z(date(2026, 12, 7), "00:00"))
        self.assertEqual(res["status"], vs.S_LAG)
        covered = vs.validate_doge_day(self.D, [behind, dsnap(Z(date(2026, 12, 6), "05:00"), Z(date(2026, 12, 6), "04:45"), src="c")], Z(date(2026, 12, 7), "00:00"))
        self.assertEqual(covered["status"], vs.S_COMPLETE)
        self.assertEqual(covered["metrics"]["covering_snapshot"], "c")

    def test_delayed_snapshots_are_informational_only(self):
        snaps = [dsnap(Z(self.D, "01:00"), Z(self.D, "00:45")), dsnap(Z(self.D, "07:30"), Z(self.D, "07:15")),  # 6.5 h gap
                 dsnap(Z(date(2026, 12, 6), "02:00"), Z(self.D, "23:45"))]  # 18.5 h gap
        res = vs.validate_doge_day(self.D, snaps, Z(date(2026, 12, 6), "12:00"))
        self.assertEqual(res["status"], vs.S_COMPLETE)
        self.assertGreaterEqual(res["metrics"]["delayed_gaps_over_run_gap"], 2)
        self.assertGreater(res["metrics"]["max_snapshot_gap_minutes"], 6 * 60)
        self.assertIn("informational only", res["reasons"][-1])

    def test_ledger_lag_metric_uses_checked_minus_last(self):
        snaps = [dsnap(Z(self.D, "10:40"), Z(self.D, "10:00")), dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"))]
        res = vs.validate_doge_day(self.D, snaps, Z(date(2026, 12, 6), "06:00"))
        self.assertEqual(res["metrics"]["snapshots_with_ledger_lag"], 1)
        self.assertEqual(res["status"], vs.S_COMPLETE)  # lag alone never makes it a failure

    def test_utc_boundary_trade_is_attributed_to_the_right_days(self):
        t = dtrade(Z(self.D, "23:45"), Z(date(2026, 12, 6), "00:15"))
        snaps = [dsnap(Z(date(2026, 12, 6), "00:20"), Z(date(2026, 12, 6), "00:00"), trades=[t])]
        a = vs.validate_doge_day(self.D, snaps, Z(date(2026, 12, 7), "00:00"))
        self.assertEqual((a["metrics"]["trades_entered_in_day"], a["metrics"]["trades_exited_in_day"]), (1, 0))
        b = vs.validate_doge_day(date(2026, 12, 6), snaps + [dsnap(Z(date(2026, 12, 7), "00:20"), Z(date(2026, 12, 6), "23:45"), trades=[t])],
                                 Z(date(2026, 12, 8), "00:00"))
        self.assertEqual((b["metrics"]["trades_entered_in_day"], b["metrics"]["trades_exited_in_day"]), (0, 1))

    def test_integrity_cash_mismatch(self):
        snaps = [dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=[dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"))], cash=950.0)]
        res = vs.validate_doge_day(self.D, snaps, Z(date(2026, 12, 7), "00:00"))
        self.assertEqual(res["status"], vs.S_UNKNOWN)
        self.assertTrue(any("cash" in c for c in res["integrity_concerns"]))

    # ---- DOGE cash reconciliation: constant half-cent tolerance + per-trade cost chain (integrity flags only) ----
    @staticmethod
    def simulate_bot(n, seed=7):
        """Replays the arithmetic of tracker/dogebot.py (read, not run): the whole unrounded cash is spent at each buy, the stored
        cost is round(cash, 2), cash becomes usd at each sell and the stored pnl is round(usd - stored_cost, 2)."""
        import random
        rnd = random.Random(seed)
        start = round(1000 * 1.3158, 2)
        cash, trades = start, []
        for _ in range(n):
            cost = round(cash, 2)
            usd = cash * (1 - 0.001) * (1 + rnd.uniform(-0.06, 0.06)) * (1 - 0.001)
            trades.append({"cost": cost, "pnl": round(usd - cost, 2)})
            cash = usd
        return start, cash, trades

    def snap_from(self, start, cash, trades, **kw):
        full = [{**dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"), t["pnl"]), "cost": t["cost"]} for t in trades]
        return dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=full, start=start, cash=cash, **kw)

    def run_day(self, *snaps):
        return vs.validate_doge_day(self.D, list(snaps), Z(date(2026, 12, 7), "00:00"))

    def test_tolerance_is_a_constant_half_a_cent_for_any_trade_count(self):
        K = vs.K
        self.assertAlmostEqual(vs.doge_cash_tolerance(0), K.DOGE_CASH_FLOAT_EPS_USD)  # no closed trade: cash must equal start_usd
        for n in (1, 2, 4, 10, 100, 1000):
            self.assertAlmostEqual(vs.doge_cash_tolerance(n), 0.005 + 0.000001, places=12)
        self.assertEqual(vs.doge_cash_tolerance(1), vs.doge_cash_tolerance(1000))  # does NOT grow with trade count

    def test_bot_arithmetic_stays_within_half_a_cent_and_the_chain_is_exact_for_any_trade_count(self):
        worst = 0.0
        for seed in range(40):
            for n in (0, 1, 2, 3, 5, 10, 25, 60, 150):
                start, cash, trades = self.simulate_bot(n, seed)
                diff = abs(cash - (start + sum(t["pnl"] for t in trades)))
                worst = max(worst, diff)
                self.assertLessEqual(diff, vs.doge_cash_tolerance(n), (seed, n))
                st = self.snap_from(start, cash, trades)["state"]
                self.assertEqual(vs.reconcile_doge_ledger(st), ([], "closed"), (seed, n))
        self.assertLessEqual(worst, 0.005 + 0.000001)

    def test_validator_accepts_simulated_ledgers_at_every_trade_count(self):
        for n in (0, 1, 2, 4, 5, 10, 25, 60, 150):
            start, cash, trades = self.simulate_bot(n, 3)
            res = self.run_day(self.snap_from(start, cash, trades))
            self.assertEqual((res["status"], res["integrity_concerns"]), (vs.S_COMPLETE, []), n)
            self.assertEqual(res["metrics"]["cash_reconciliation"], {"closed_ok": 1, "open_chain_ok": 0, "failed_or_not_reconcilable": 0})

    def test_unexplained_cash_differences_are_unknown_at_every_trade_count(self):
        for n in (0, 1, 4, 10, 40, 150):
            tol = vs.doge_cash_tolerance(n)
            exp = 1000.0 + sum([-10.0] * n)
            trades = [dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"), -10.0) for _ in range(n)]
            for delta, expected in ((tol * 0.9, vs.S_COMPLETE), (-tol * 0.9, vs.S_COMPLETE),
                                    (tol + 0.001, vs.S_UNKNOWN), (-(tol + 0.001), vs.S_UNKNOWN), (0.5, vs.S_UNKNOWN), (-50.0, vs.S_UNKNOWN)):
                res = self.run_day(dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=trades, cash=exp + delta))
                self.assertEqual(res["status"], expected, (n, delta, res["integrity_concerns"]))
                if expected == vs.S_UNKNOWN:
                    self.assertTrue(any("more than the" in c and "rounding can explain" in c for c in res["integrity_concerns"]))

    def test_a_two_cent_gap_is_caught_at_every_trade_count_where_the_old_growing_bound_would_have_hidden_it(self):
        for n in (1, 4, 10, 100):  # the old bound was 0.005 * (2n - 1): 2 cents passed from n = 3 on
            trades = [dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"), -1.0) for _ in range(n)]
            res = self.run_day(dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=trades, cash=1000.0 - n + 0.02))
            self.assertEqual(res["status"], vs.S_UNKNOWN, n)

    def test_first_cost_must_reconcile_with_starting_capital(self):
        t = {**dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"), -10.0), "cost": 999.0}  # start_usd is 1000.0
        res = self.run_day(dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=[t], cash=990.0))
        self.assertEqual(res["status"], vs.S_UNKNOWN)
        self.assertTrue(any("trade 1" in c and "starting capital" in c for c in res["integrity_concerns"]), res["integrity_concerns"])
        self.assertEqual(res["metrics"]["cash_reconciliation"]["failed_or_not_reconcilable"], 1)

    def test_each_later_cost_must_reconcile_with_previous_cost_plus_previous_pnl(self):
        mk = lambda pnl, **kw: {**dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"), pnl), **kw}
        trades = [mk(-10.0), mk(-10.0, cost=989.99), mk(-10.0)]  # trade 2 should be 990.0; the helper chains trade 3 from trade 2
        res = self.run_day(dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=trades, cash=970.0))
        self.assertEqual(res["status"], vs.S_UNKNOWN)
        chain = [c for c in res["integrity_concerns"] if "does not reconcile with trade" in c]
        self.assertEqual(len(chain), 1, res["integrity_concerns"])  # only trade 2 is named: a break does not cascade
        self.assertIn("trade 2", chain[0])

    def test_a_chain_break_is_caught_even_when_the_total_cash_still_balances(self):
        mk = lambda pnl, cost: {**dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"), pnl), "cost": cost}
        # costs 1000 / 980 / 990: pnl +20 then -10 would give 1000 / 1020 / 1010; the cash identity alone (1010) cannot see it
        res = self.run_day(dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=[mk(20.0, 1000.0), mk(-10.0, 980.0)], cash=1010.0))
        self.assertEqual(res["status"], vs.S_UNKNOWN)
        self.assertTrue(any("trade 2" in c for c in res["integrity_concerns"]))
        self.assertFalse(any("differs from start_usd" in c for c in res["integrity_concerns"]))  # the totals did balance

    def test_missing_pnl_is_unknown_not_a_pass(self):
        t = dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"))
        del t["pnl"]
        res = self.run_day(dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=[t], cash=1000.0))
        self.assertEqual(res["status"], vs.S_UNKNOWN)
        self.assertTrue(any("'pnl' is missing" in c for c in res["integrity_concerns"]))

    def test_missing_cost_is_unknown_not_a_pass(self):
        full = dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=[dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"))])
        del full["state"]["trades"][0]["cost"]
        res = self.run_day(full)
        self.assertEqual(res["status"], vs.S_UNKNOWN)
        self.assertTrue(any("'cost' is missing" in c for c in res["integrity_concerns"]))

    def test_malformed_records_are_unknown_never_a_crash_and_never_a_pass(self):
        import copy
        base = dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=[dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"))])
        nan, inf = float("nan"), float("inf")

        def broken(mutate):
            snap = copy.deepcopy(base)
            mutate(snap["state"])
            return snap
        cases = {
            "trades None": lambda st: st.update(trades=None), "trades string": lambda st: st.update(trades="x"),
            "trades dict": lambda st: st.update(trades={}), "trades missing": lambda st: st.pop("trades"),
            "trade is None": lambda st: st.update(trades=[None]), "trade is string": lambda st: st.update(trades=["x"]),
            "trade is number": lambda st: st.update(trades=[5]),
            "pnl string": lambda st: st["trades"][0].update(pnl="abc"), "pnl True": lambda st: st["trades"][0].update(pnl=True),
            "pnl NaN": lambda st: st["trades"][0].update(pnl=nan), "pnl inf": lambda st: st["trades"][0].update(pnl=inf),
            "pnl None": lambda st: st["trades"][0].update(pnl=None),
            "cost string": lambda st: st["trades"][0].update(cost="990"), "cost NaN": lambda st: st["trades"][0].update(cost=nan),
            "cost -inf": lambda st: st["trades"][0].update(cost=-inf), "cost bool": lambda st: st["trades"][0].update(cost=False),
            "start_usd missing": lambda st: st.pop("start_usd"), "start_usd None": lambda st: st.update(start_usd=None),
            "start_usd string": lambda st: st.update(start_usd="1000"), "start_usd NaN": lambda st: st.update(start_usd=nan),
            "cash missing": lambda st: st.pop("cash"), "cash None": lambda st: st.update(cash=None),
            "cash NaN": lambda st: st.update(cash=nan), "cash inf": lambda st: st.update(cash=inf),
            "open key absent": lambda st: st.pop("open"), "open string": lambda st: st.update(open="yes"),
            "open list": lambda st: st.update(open=[1]), "open number": lambda st: st.update(open=1),
            "open record without cost": lambda st: st.update(open={"t": "x"}, cash=0.0),
            "open cost NaN": lambda st: st.update(open={"cost": nan}, cash=0.0),
            "open cost string": lambda st: st.update(open={"cost": "990"}, cash=0.0),
        }
        for name, mutate in cases.items():
            snap = broken(mutate)
            concerns, mode = vs.reconcile_doge_ledger(snap["state"])
            self.assertTrue(concerns, name)
            self.assertEqual(mode, "not_reconcilable", name)
            res = self.run_day(snap)
            self.assertEqual(res["status"], vs.S_UNKNOWN, name)
            self.assertTrue(res["integrity_concerns"], name)
            self.assertEqual(res["metrics"]["cash_reconciliation"]["failed_or_not_reconcilable"], 1, name)

    def test_reconcile_never_raises_on_arbitrary_garbage(self):
        import random
        rnd = random.Random(11)
        pool = [None, True, False, 0, 1, -1, 1.5, float("nan"), float("inf"), "", "x", [], {}, [None], {"cost": 1}, {"pnl": "a", "cost": None}]
        for _ in range(500):
            st = {k: rnd.choice(pool) for k in rnd.sample(["trades", "start_usd", "cash", "open", "last"], rnd.randint(0, 5))}
            if rnd.random() < 0.5:
                st["trades"] = [{k: rnd.choice(pool) for k in rnd.sample(["cost", "pnl", "t"], rnd.randint(0, 3))} for _ in range(rnd.randint(0, 4))]
            concerns, mode = vs.reconcile_doge_ledger(st)  # must not raise
            self.assertIn(mode, ("closed", "open_chain", "not_reconcilable"))
            self.assertIsInstance(concerns, list)
            snap = {"commit_time": Z(date(2026, 12, 6), "00:20"), "state": {**st, "checked": Z(date(2026, 12, 6), "00:20").isoformat(),
                                                                              "last": Z(self.D, "23:45").isoformat()}, "source": "g"}
            vs.validate_doge_day(self.D, [snap], Z(date(2026, 12, 7), "00:00"))  # whole validator must not raise either

    def test_an_open_position_is_reconciled_through_the_chain_not_skipped(self):
        # start 1000, one closed trade (cost 1000, pnl -10) -> 990 balance spent at entry: open cost 990, cash 0
        t = dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"), -10.0)
        good = dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=[t], cash=0.0, open_={"t": Z(self.D, "23:00").isoformat(), "cost": 990.0})
        res = self.run_day(good)
        self.assertEqual((res["status"], res["integrity_concerns"]), (vs.S_COMPLETE, []))
        self.assertEqual(res["metrics"]["cash_reconciliation"], {"closed_ok": 0, "open_chain_ok": 1, "failed_or_not_reconcilable": 0})
        # no closed trade yet: the open cost is the starting capital
        first = dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), cash=0.0, open_={"cost": 1000.0})
        self.assertEqual(self.run_day(first)["status"], vs.S_COMPLETE)

    def test_open_position_that_does_not_reconcile_is_unknown(self):
        t = dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"), -10.0)
        for opn, cash, text in (({"cost": 989.0}, 0.0, "open position cost"), ({"cost": 990.0}, 10.0, "cash is 10.00 while a position is open"),
                                ({"cost": 990.0}, 990.0, "cash is 990.00 while a position is open"), ({"t": "x"}, 0.0, "'cost' is missing")):
            res = self.run_day(dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=[t], cash=cash, open_=opn))
            self.assertEqual(res["status"], vs.S_UNKNOWN, (opn, cash))
            self.assertTrue(any(text in c for c in res["integrity_concerns"]), (opn, cash, res["integrity_concerns"]))
        # the old behaviour (cash 10 with an unreconcilable open record was silently skipped) is gone
        old = dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), cash=10.0, open_={"t": Z(self.D, "23:00").isoformat()})
        self.assertEqual(self.run_day(old)["status"], vs.S_UNKNOWN)

    def test_closed_trade_chain_is_still_checked_while_a_position_is_open(self):
        mk = lambda pnl, **kw: {**dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"), pnl), **kw}
        res = self.run_day(dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=[mk(-10.0), mk(-10.0, cost=980.0)],
                                 cash=0.0, open_={"cost": 970.0}))
        self.assertEqual(res["status"], vs.S_UNKNOWN)
        self.assertTrue(any("trade 2" in c for c in res["integrity_concerns"]))

    def test_reconciliation_never_touches_or_reports_profitability(self):
        import copy
        def run(pnl):
            snaps = [dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=[dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"), pnl)])]
            before = copy.deepcopy(snaps)
            res = vs.validate_doge_day(self.D, snaps, Z(date(2026, 12, 7), "00:00"))
            self.assertEqual(snaps, before)  # inputs untouched
            return res
        a, b = run(-500.0), run(+900.0)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))  # a loss or a gain gives the identical result
        flat = json.dumps({k: v for k, v in a.items() if k != "interpretation"}).lower()  # the fixed disclaimer names "profitable"
        for word in ("profit", "pnl", "return", "win rate", "sharpe"):
            self.assertNotIn(word, flat)
        self.assertNotIn("pnl", json.dumps(a["metrics"]).lower())

    def test_real_ledger_snapshot_reconciles(self):
        st = json.loads((FIX / "real_doge_ledger_checked_2026-12-08T15-33Z.json").read_text())
        self.assertEqual(vs.reconcile_doge_ledger(st), ([], "closed"))
        self.assertLessEqual(abs(st["cash"] - (st["start_usd"] + sum(t["pnl"] for t in st["trades"]))), 0.005)  # real difference: $0.003

    def test_integrity_last_after_checked_and_unaligned_last(self):
        bad = dsnap(Z(date(2026, 12, 6), "00:20"), Z(date(2026, 12, 6), "01:00"))
        self.assertEqual(vs.validate_doge_day(self.D, [bad], Z(date(2026, 12, 7), "00:00"))["status"], vs.S_UNKNOWN)
        odd = dsnap(Z(date(2026, 12, 6), "00:20"), datetime(2026, 12, 5, 23, 50, tzinfo=UTC))
        self.assertTrue(any("boundary" in c for c in vs.validate_doge_day(self.D, [odd], Z(date(2026, 12, 7), "00:00"))["integrity_concerns"]))

    def test_integrity_trades_changed_or_disappeared_and_last_going_backwards(self):
        t = dtrade(Z(self.D, "10:00"), Z(self.D, "11:00"))
        a = dsnap(Z(self.D, "12:00"), Z(self.D, "11:45"), trades=[t])
        b = dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "23:45"), trades=[])  # the earlier trade vanished
        res = vs.validate_doge_day(self.D, [a, b], Z(date(2026, 12, 7), "00:00"))
        self.assertTrue(any("earlier trades changed" in c for c in res["integrity_concerns"]))
        c = dsnap(Z(date(2026, 12, 6), "00:20"), Z(self.D, "11:00"), trades=[t])
        res = vs.validate_doge_day(self.D, [a, c], Z(date(2026, 12, 7), "00:00"))
        self.assertTrue(any("moved backwards" in x for x in res["integrity_concerns"]))
        self.assertEqual(res["status"], vs.S_UNKNOWN)

    def test_snapshot_without_valid_checked_is_ignored_and_reported(self):
        junk = {"commit_time": None, "state": {"last": "x"}, "source": "junk"}
        res = vs.validate_doge_day(self.D, [junk], Z(date(2026, 12, 7), "00:00"))
        self.assertEqual(res["status"], vs.S_UNKNOWN)
        self.assertTrue(res["integrity_concerns"])

    def test_nothing_in_a_doge_result_infers_a_failed_bot_or_invented_trades(self):
        for snaps in ([], [dsnap(Z(self.D, "10:00"), Z(self.D, "09:45"))]):
            text = json.dumps(vs.validate_doge_day(self.D, snaps, Z(date(2026, 12, 8), "00:00"))).lower()
            self.assertNotIn("not running", text)
            self.assertNotIn("bot failed", text)


# ======================================================================================================================
# APPEND-ONLY HISTORY (synthetic)
# ======================================================================================================================
def mk_row(rid, key="us:2026-12-03:session", validity="final", sup="", status="complete", ch="h"):
    return {"row_id": rid, "key": key, "written_at_utc": "2026-12-04T00:00:00Z", "rule_version": "VS-2", "validity": validity,
            "supersedes": sup, "status": status, "content_hash": ch, "payload": "{}"}


class SyntheticHistoryTests(unittest.TestCase):
    KEY = "us:2026-12-03:session"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "validation_history.csv"
        self.addCleanup(self.tmp.cleanup)

    def rec(self, result, minute=0):
        return vs.record_result(self.path, self.KEY, result, datetime(2026, 12, 4, 0, minute, 0, tzinfo=UTC))

    def test_first_record_is_final_and_duplicate_run_is_a_no_op(self):
        r1 = self.rec({"rule_version": "VS-2", "status": "complete", "n": 1})
        self.assertEqual((r1["action"], r1["validity"]), ("written", "final"))
        before = self.path.read_bytes()
        r2 = self.rec({"rule_version": "VS-2", "status": "complete", "n": 1}, minute=5)  # duplicate run, later clock
        self.assertEqual(r2["action"], "duplicate-no-op")
        self.assertEqual(self.path.read_bytes(), before)  # nothing appended, nothing changed

    def test_correction_names_what_it_supersedes_and_leaves_the_original_unchanged(self):
        r1 = self.rec({"rule_version": "VS-2", "status": "complete", "n": 1})
        original = self.path.read_bytes()
        r2 = self.rec({"rule_version": "VS-2", "status": "pending", "n": 2}, minute=5)
        self.assertEqual((r2["action"], r2["validity"], r2["supersedes"]), ("written", "correction", r1["row_id"]))
        self.assertTrue(self.path.read_bytes().startswith(original))  # append-only: the old bytes are intact
        rows, fmt = vs.read_history(self.path)
        eff = vs.effective_rows(rows)[self.KEY]
        self.assertEqual((eff["state"], eff["row_id"], eff["status"]), ("effective", r2["row_id"], "pending"))

    def test_repeated_corrections_display_the_newest_and_keep_the_chain(self):
        ids = [self.rec({"rule_version": "VS-2", "status": s, "n": i}, minute=i)["row_id"] for i, s in enumerate(["a", "b", "c", "d"])]
        rows, _ = vs.read_history(self.path)
        self.assertEqual(len(rows), 4)
        eff = vs.effective_rows(rows)[self.KEY]
        self.assertEqual((eff["row_id"], eff["status"], eff["chain"]), (ids[3], "d", ids))
        self.assertEqual([r["validity"] for r in rows], ["final", "correction", "correction", "correction"])
        self.assertEqual([r["supersedes"] for r in rows], [""] + ids[:3])
        # a repeat of the SAME result as the newest row is again a no-op
        self.assertEqual(self.rec({"rule_version": "VS-2", "status": "d", "n": 3}, minute=9)["action"], "duplicate-no-op")

    def test_reverting_to_an_earlier_result_is_a_new_correction_not_a_duplicate(self):
        self.rec({"rule_version": "VS-2", "status": "a"})
        self.rec({"rule_version": "VS-2", "status": "b"}, minute=1)
        r = self.rec({"rule_version": "VS-2", "status": "a"}, minute=2)
        self.assertEqual(r["action"], "written")
        self.assertEqual(len(vs.read_history(self.path)[0]), 3)

    def test_conflicting_chains_are_reported_not_resolved(self):
        cases = {
            "two rows supersede the same row": [mk_row("a"), mk_row("b", validity="correction", sup="a"), mk_row("c", validity="correction", sup="a")],
            "broken chain": [mk_row("a"), mk_row("b", validity="correction", sup="zzz")],
            "cycle": [mk_row("a", validity="correction", sup="b"), mk_row("b", validity="correction", sup="a")],
            "two finals": [mk_row("a"), mk_row("b")],
            "duplicate row id": [mk_row("a"), mk_row("a", validity="correction", sup="a")],
            "correction without target": [mk_row("a"), mk_row("b", validity="correction")],
            "final with target": [mk_row("a"), mk_row("b", validity="final", sup="a")],
        }
        for name, rows in cases.items():
            with self.subTest(name):
                eff = vs.effective_rows(rows)[self.KEY]
                self.assertEqual(eff["state"], "conflict", name)
                self.assertIsNone(eff["row_id"])
                self.assertTrue(eff["issues"])

    def test_record_result_refuses_to_pile_on_a_conflict(self):
        with open(self.path, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=vs.HISTORY_FIELDS)
            w.writeheader()
            w.writerows([mk_row("a"), mk_row("b")])
        before = self.path.read_bytes()
        r = self.rec({"rule_version": "VS-2", "status": "x"})
        self.assertEqual(r["action"], "refused-conflict")
        self.assertEqual(self.path.read_bytes(), before)

    def test_legacy_row_alone_is_never_final(self):
        legacy = [{"row_id": "legacy-1", "key": self.KEY, "validity": "legacy", "supersedes": "", "status": "match: no trade"}]
        eff = vs.effective_rows(legacy)[self.KEY]
        self.assertEqual(eff["state"], "unverified legacy")
        self.assertNotEqual(eff["state"], "effective")

    def test_first_new_result_for_a_legacy_key_supersedes_the_legacy_row(self):
        legacy = [{"row_id": "legacy-1", "key": self.KEY, "validity": "legacy", "supersedes": "", "status": "x", "content_hash": "",
                   "written_at_utc": "", "rule_version": "legacy", "payload": "{}"},
                  {"row_id": "legacy-2", "key": self.KEY, "validity": "legacy", "supersedes": "", "status": "y", "content_hash": "",
                   "written_at_utc": "", "rule_version": "legacy", "payload": "{}"}]
        r = vs.record_result(self.path, self.KEY, {"rule_version": "VS-2", "status": "complete"}, datetime(2026, 12, 4, tzinfo=UTC), legacy_rows=legacy)
        self.assertEqual((r["validity"], r["supersedes"]), ("correction", "legacy-1"))
        rows, _ = vs.read_history(self.path)
        self.assertIn("legacy-2", rows[0]["payload"])  # the other legacy duplicate is named in the payload
        eff = vs.effective_rows(rows + legacy)[self.KEY]
        self.assertEqual((eff["state"], eff["row_id"]), ("effective", r["row_id"]))

    def test_old_format_legacy_csv_is_readable_even_when_ragged_and_is_never_appended_to(self):
        legacy = Path(self.tmp.name) / "validation_log.csv"
        legacy.write_text("date,bot,status,note\n2026-12-03,shares,match,ok\n2026-12-03,options,match,ok,EXTRA,FIELDS\n")
        rows, fmt = vs.read_history(legacy)
        self.assertEqual((fmt, len(rows)), ("legacy", 2))
        self.assertTrue(all(r["validity"] == "legacy" for r in rows))
        before = legacy.read_bytes()
        with self.assertRaises(vs.OutputRefused):
            vs.record_result(legacy, "us:2026-12-03:shares", {"rule_version": "VS-2", "status": "x"}, datetime(2026, 12, 4, tzinfo=UTC))
        self.assertEqual(legacy.read_bytes(), before)

    def test_history_and_legacy_for_the_same_key_use_the_legacy_key_convention(self):
        rows, _ = vs.read_history(self.write_legacy("date,bot,status\n2026-12-03,shares,match\n"))
        self.assertEqual(rows[0]["key"], "us:2026-12-03:shares")

    def write_legacy(self, text):
        p = Path(self.tmp.name) / "legacy_copy.csv"
        p.write_text(text)
        return p

    def test_missing_file_reads_as_empty(self):
        self.assertEqual(vs.read_history(Path(self.tmp.name) / "nope.csv"), ([], "missing"))

    def test_every_written_row_carries_the_rule_version(self):
        self.rec({"rule_version": "VS-2", "status": "a"})
        self.assertEqual({r["rule_version"] for r in vs.read_history(self.path)[0]}, {"VS-2"})

    def test_history_writes_are_deterministic(self):
        outs = []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as t:
                p = Path(t) / "h.csv"
                for i, s in enumerate(["a", "b", "b", "c"]):
                    vs.record_result(p, self.KEY, {"rule_version": "VS-2", "status": s}, datetime(2026, 12, 4, 0, i, 0, tzinfo=UTC))
                outs.append(p.read_bytes())
        self.assertEqual(outs[0], outs[1])


# ======================================================================================================================
# HISTORICAL (copies of real records; read-only git history)
# ======================================================================================================================
class HistoricalCopyTests(unittest.TestCase):
    def raw(self, name):
        return (FIX / name).read_bytes()

    def test_real_shares_spy_state_with_a_closed_trade_is_complete(self):
        f = vs.eval_shares("sharesbot_spy", self.raw("real_state_sharesbot_spy_2026-12-07.json"), date(2026, 12, 7))
        self.assertEqual(f["status"], vs.S_COMPLETE, f)
        self.assertEqual(f["evidence"]["exit_reason"], "time")

    def test_real_shares_state_with_no_trade_is_no_trades(self):
        f = vs.eval_shares("sharesbot", self.raw("real_state_sharesbot_2026-12-07.json"), date(2026, 12, 7))
        self.assertEqual((f["status"], f["evidence"]["last_check"]), (vs.S_NO_TRADES, "14:00"))

    def test_real_options_states(self):
        one = vs.eval_options("qqqbot_oneaday", self.raw("real_state_qqqbot_oneaday_2026-12-07_TRIMMED_decisions.json"), date(2026, 12, 7))
        self.assertEqual(one["status"], vs.S_NO_TRADES, one)
        main = vs.eval_options("qqqbot", self.raw("real_state_qqqbot_2026-12-07_TRIMMED_decisions.json"), date(2026, 12, 7))
        self.assertEqual(main["status"], vs.S_COMPLETE, main)
        self.assertEqual(main["evidence"]["trades"], 3)

    def test_real_options_state_judged_against_the_wrong_date_is_unknown(self):
        f = vs.eval_options("qqqbot", self.raw("real_state_qqqbot_2026-12-07_TRIMMED_decisions.json"), date(2026, 12, 4))
        self.assertEqual(f["status"], vs.S_UNKNOWN)

    def test_real_doge_ledger_integrity_and_a_complete_utc_day(self):
        st = json.loads(self.raw("real_doge_ledger_checked_2026-12-08T15-33Z.json"))
        snap = {"commit_time": None, "state": st, "source": "real-copy"}
        res = vs.validate_doge_day(date(2026, 12, 7), [snap], Z(date(2026, 12, 9), "00:00"))
        self.assertEqual(res["integrity_concerns"], [], res["integrity_concerns"])  # cash == start_usd + sum(pnl) on real data
        self.assertEqual(res["status"], vs.S_COMPLETE)  # its `last` (8 Dec 15:15Z) is past the end of 7 Dec
        self.assertEqual(vs.validate_doge_day(date(2026, 12, 8), [snap], Z(date(2026, 12, 9), "00:00"))["status"], vs.S_PENDING)
        # the ledger has no bar history, and the validator says so
        self.assertFalse(res["bars_assessed"])

    def test_real_quote_excerpt_has_no_row_level_problems(self):
        rows, trunc = vs.read_quote_bytes((FIX / "real_excerpt_quotes_2026-12-07_first120rows.csv").read_bytes(), gz=False)
        self.assertEqual((len(rows), trunc), (120, False))
        q = vs.quote_quality(rows, date(2026, 12, 7), "16:00")
        for k in ("D1_invalid_poll_rate", "D2_unusable_quote_rate", "D3_clock_ahead_rate", "D4_duplicate_rate"):
            self.assertEqual(q[k], 0.0, k)
        self.assertEqual(q["rows_stale"], 0)

    def test_real_legacy_log_copy_is_all_unverified_legacy(self):
        rows, fmt = vs.read_history(FIX / "real_legacy_validation_log_copy.csv")
        self.assertEqual(fmt, "legacy")
        self.assertGreater(len(rows), 5)
        self.assertTrue(all(r["validity"] == "legacy" for r in rows))
        for key, eff in vs.effective_rows(rows).items():
            self.assertEqual(eff["state"], "unverified legacy", key)


class HistoricalGitTests(unittest.TestCase):
    """Reads this repository's EXISTING local git history, read-only. Skipped (loudly) only if that history is not present."""

    def setUp(self):
        self.git = vs.LocalGit(REPO)
        if not self.git.available() or not self.git.commits_touching("state/quotes/2026-11-27-*"):
            self.skipTest("local git history for 2026-11-27 is not available in this checkout")

    def test_27_nov_early_close_from_real_git_history(self):
        res = vs.validate_us_session(EARLY, now=datetime(2026, 11, 30, 9), git=self.git)
        self.assertEqual(res["calendar"]["status"], "early_close")
        self.assertEqual(res["commit_evidence"], "available")
        self.assertTrue(res["recorder"]["final_commit_subject"].startswith("Option quotes"))
        self.assertGreaterEqual(res["recorder"]["last_poll"][11:16], "16:05")
        self.assertEqual(res["quote_quality"]["flags"], [])  # frozen quotes after 13:15 fall outside the 13:00 window
        self.assertGreaterEqual(len(res["families"]), 4)

    def test_imported_dates_show_commit_evidence_unavailable(self):
        d = date(2026, 11, 16)
        if not self.git.commits_touching(f"state/quotes/{d}-*"):
            self.skipTest("no history for 2026-11-16")
        res = vs.validate_us_session(d, now=datetime(2026, 11, 30, 9), git=self.git)
        self.assertEqual((res["status"], res["commit_evidence"]), (vs.S_PENDING, "unavailable"))

    def test_real_git_does_not_allow_writing_subcommands(self):
        for sub in ("push", "commit", "checkout", "fetch", "pull", "reset", "clean", "config", "gc", "add", "branch", "merge"):
            with self.assertRaises(PermissionError):
                self.git._run(sub)


class SyntheticLocalGitIntegrationTests(unittest.TestCase):
    """LocalGit against a throwaway repository created in a temp directory (never the project repository)."""

    def git(self, tmp, *args, when=None):
        env = {"PATH": os.environ["PATH"], "HOME": tmp, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
        if when:
            env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = when
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", tmp, *args], check=True, env=env,
                       capture_output=True)

    def test_complete_session_from_a_real_git_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.git(tmp, "init", "-q")
            qdir = Path(tmp, "state", "quotes")
            qdir.mkdir(parents=True)
            qdir.joinpath(f"{DAY}-0930.csv.gz").write_bytes(gz_bytes(full_day(DAY)))
            for f, b in good_states(DAY).items():
                Path(tmp, "state", f).mkdir(parents=True)
                Path(tmp, "state", f, f"{DAY}.json").write_bytes(b)
            self.git(tmp, "add", "-A")
            self.git(tmp, "commit", "-q", "-m", f"Option quotes {DAY}", when="2026-12-03T21:11:29+00:00")  # 16:11:29 New York
            res = vs.validate_us_session(DAY, now=NOW, git=vs.LocalGit(tmp))
        self.assertEqual(res["status"], vs.S_COMPLETE_PROVISIONAL, res["reasons"])
        self.assertEqual(res["recorder"]["final_commit_ny"], f"{DAY} 16:11:29")


# ======================================================================================================================
# SAFETY
# ======================================================================================================================
def repo_snapshot() -> dict:
    out = {}
    for root, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for f in files:
            p = Path(root) / f
            out[str(p.relative_to(REPO))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def run_all_flows(tmp: Path):
    """A representative run of everything the validator can do, writing only into tmp."""
    git = build_git(DAY, full_day(DAY), mid_states=good_states(DAY))
    res = vs.validate_us_session(DAY, now=NOW, git=git, expected_families=("qqqbot",))
    dres = vs.validate_doge_day(date(2026, 12, 5), [dsnap(Z(date(2026, 12, 6), "00:20"), Z(date(2026, 12, 5), "23:45"))], Z(date(2026, 12, 7), "00:00"))
    hist = tmp / "validation_history.csv"
    vs.record_result(hist, "us:2026-12-03:session", res, datetime(2026, 12, 4, tzinfo=UTC))
    vs.record_result(hist, "us:2026-12-03:session", res, datetime(2026, 12, 4, 0, 5, tzinfo=UTC))  # duplicate run
    vs.record_result(hist, "doge:2026-12-05:ledger", dres, datetime(2026, 12, 7, tzinfo=UTC))
    vs.write_new_file(tmp, "report.txt", vs.render_report(res))
    # command line, from a directory of copied files
    copy = tmp / "copy"
    (copy / "state" / "quotes").mkdir(parents=True)
    (copy / "state" / "quotes" / f"{DAY}-0930.csv.gz").write_bytes(gz_bytes(full_day(DAY)))
    (copy / "state" / "qqqbot").mkdir(parents=True)
    (copy / "state" / "qqqbot" / f"{DAY}.json").write_bytes(opts_state(DAY))
    ledger = tmp / "ledger.json"
    ledger.write_text(json.dumps(dsnap(Z(date(2026, 12, 6), "00:20"), Z(date(2026, 12, 5), "23:45"))["state"]))
    with mock.patch("sys.stdout", new=io.StringIO()):
        vs.main(["us", "--date", str(DAY), "--now", "2026-12-05 09:00:00", "--copy", str(copy), "--out", str(tmp / "out_us")])
        vs.main(["doge", "--date", "2026-12-05", "--now", "2026-12-07T00:00:00+00:00", "--ledger-copy", str(ledger), "--out", str(tmp / "out_doge")])
    return res, dres


class SafetyTests(unittest.TestCase):
    def test_1_no_real_bot_recorder_or_repository_file_is_modified(self):
        before = repo_snapshot()
        with tempfile.TemporaryDirectory() as tmp:
            run_all_flows(Path(tmp))
            if vs.LocalGit(REPO).available():
                vs.validate_us_session(EARLY, now=datetime(2026, 11, 30, 9), git=vs.LocalGit(REPO))
                vs.main(["us", "--date", "2026-11-27", "--now", "2026-11-30 09:00:00", "--git", str(REPO), "--out", str(Path(tmp) / "real")])
        after = repo_snapshot()
        changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        self.assertEqual(changed, [], f"repository files changed: {changed}")

    def test_2_existing_audit_logs_cannot_be_overwritten(self):
        log, cc = REPO / "audit" / "validation_log.csv", REPO / "audit" / "CHANGE_CONTROL.md"
        h = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (log, cc) if p.exists()}
        with self.assertRaises(vs.OutputRefused):
            vs.record_result(log, "us:2026-12-03:shares", {"rule_version": "VS-2", "status": "x"}, datetime(2026, 12, 4, tzinfo=UTC))
        with self.assertRaises(vs.OutputRefused):
            vs.write_new_file(REPO / "audit", "validation_log.csv", "x")
        with self.assertRaises(vs.OutputRefused):
            vs.write_new_file(REPO / "audit", "CHANGE_CONTROL.md", "x")
        self.assertEqual({p: hashlib.sha256(p.read_bytes()).hexdigest() for p in h}, h)
        # outside the repo, an existing file is still never overwritten ('x' mode)
        with tempfile.TemporaryDirectory() as tmp:
            vs.write_new_file(tmp, "a.txt", "one")
            with self.assertRaises(FileExistsError):
                vs.write_new_file(tmp, "a.txt", "two")
            self.assertEqual((Path(tmp) / "a.txt").read_text(), "one")

    def test_3_cannot_write_outside_the_supplied_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            for bad in ("../escape.txt", "/etc/escape.txt", "a/b.txt", "..", "", "x\x00y"):
                with self.assertRaises(vs.OutputRefused, msg=repr(bad)):
                    vs.write_new_file(tmp, bad, "x")
            link = Path(tmp) / "link"
            link.symlink_to(REPO / "audit")  # a symlink that points into the repository
            with self.assertRaises(vs.OutputRefused):
                vs.write_new_file(link, "x.txt", "x")
            for inside in (REPO, REPO / "state", REPO / "audit", REPO / "tracker", REPO / ".github", REPO / "tests", REPO / "research"):
                with self.assertRaises(vs.OutputRefused, msg=str(inside)):
                    vs.write_new_file(inside, "new.txt", "x")
            with self.assertRaises(vs.OutputRefused):
                vs.main(["doge", "--date", "2026-12-05", "--now", "2026-12-07T00:00:00+00:00", "--out", str(REPO / "audit")])
        self.assertFalse((REPO / "audit" / "x.txt").exists() or (REPO / "audit" / "new.txt").exists())

    def test_3b_every_write_during_a_full_run_is_inside_the_output_directory(self):
        writes, makedirs = [], []
        real_open, real_mkdir = builtins.open, os.mkdir

        def spy_open(file, mode="r", *a, **k):
            if any(c in str(mode) for c in "wax+"):
                writes.append(Path(file).resolve())
            return real_open(file, mode, *a, **k)

        def spy_mkdir(path, *a, **k):
            makedirs.append(Path(path).resolve())
            return real_mkdir(path, *a, **k)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_r = Path(tmp).resolve()
            with mock.patch("builtins.open", spy_open), mock.patch("io.open", spy_open), mock.patch("os.mkdir", spy_mkdir):
                run_all_flows(tmp_r)
        self.assertTrue(writes)
        for p in writes + makedirs:
            self.assertTrue(tmp_r == p or tmp_r in p.parents, f"write outside the output directory: {p}")

    def test_4_no_network_is_attempted(self):
        def blocker():
            return mock.Mock(side_effect=AssertionError("network attempted"))
        with mock.patch.object(socket.socket, "connect", blocker()) as c, mock.patch("socket.create_connection", blocker()) as cc, \
                mock.patch("socket.getaddrinfo", blocker()) as gai, mock.patch("socket.gethostbyname", blocker()) as ghb:
            with tempfile.TemporaryDirectory() as tmp:
                run_all_flows(Path(tmp))
            for m in (c, cc, gai, ghb):
                self.assertEqual(m.call_count, 0)
            # the blockers really would trip: prove the guard works (otherwise a zero count would mean nothing)
            with self.assertRaises(AssertionError):
                socket.getaddrinfo("example.invalid", 80)
            self.assertEqual(gai.call_count, 1)
        allowed = {"__future__", "argparse", "csv", "fnmatch", "hashlib", "io", "json", "os", "re", "statistics", "subprocess",
                   "sys", "zlib", "dataclasses", "datetime", "pathlib", "zoneinfo", "market_calendar"}
        for f in (REPO / "research" / "validate_session.py", REPO / "research" / "market_calendar.py"):
            tree = ast.parse(f.read_text())
            names = set()
            for n in ast.walk(tree):
                if isinstance(n, ast.Import):
                    names |= {a.name.split(".")[0] for a in n.names}
                elif isinstance(n, ast.ImportFrom):
                    names.add((n.module or "").split(".")[0])
            self.assertLessEqual(names, allowed, f"{f.name} imports outside the allowed standard-library set: {names - allowed}")

    def test_4b_no_credentials_are_read(self):
        # The only environment variables the validator touches are PATH and HOME (to launch read-only git); nothing else is read.
        for f in (REPO / "research" / "validate_session.py", REPO / "research" / "market_calendar.py"):
            src = f.read_text()
            self.assertNotIn("getenv", src)
            names = set(re.findall(r"environ\.get\(\s*[\"'](\w+)[\"']", src)) | set(re.findall(r"environ\[\s*[\"'](\w+)[\"']", src))
            self.assertLessEqual(names, {"PATH", "HOME"}, f"{f.name} reads environment variables: {names}")

    def test_5_repeated_runs_give_identical_results(self):
        a = json.dumps(check_day(expected=("qqqbot",)), sort_keys=True)
        b = json.dumps(check_day(expected=("qqqbot",)), sort_keys=True)
        self.assertEqual(a, b)
        outs = []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as tmp:
                run_all_flows(Path(tmp))
                outs.append({str(p.relative_to(tmp)): p.read_bytes() for p in sorted(Path(tmp).rglob("*")) if p.is_file()})
        self.assertEqual(outs[0], outs[1])

    def test_6_no_test_or_module_can_run_a_bot(self):
        banned_prefixes = ("tracker", "qqqbot", "sharesbot", "dogebot", "recorder", "weekly", "one_a_day_study", "validate_daily",
                           "alpaca", "requests", "yfinance")
        for name in list(sys.modules):
            self.assertFalse(name.split(".")[0] in banned_prefixes, f"module loaded: {name}")
        for f in (REPO / "research" / "validate_session.py", REPO / "research" / "market_calendar.py"):
            tree = ast.parse(f.read_text())
            calls = {ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
            for banned in ("os.system", "os.popen", "os.execv", "os.execvp", "os.spawnl", "os.fork", "eval", "exec", "__import__", "importlib.import_module"):
                self.assertNotIn(banned, calls, f"{f.name} calls {banned}")
            self.assertLessEqual({c for c in calls if c.startswith("subprocess.")}, {"subprocess.run"})
        # the only subprocess call builds a read-only git command
        seen = []
        def fake_run(cmd, **k):
            seen.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        with mock.patch("subprocess.run", fake_run):
            vs.LocalGit("somewhere").available()
            vs.LocalGit("somewhere").commits_touching("state/quotes/x")
            vs.LocalGit("somewhere").read("abc", "p")
            vs.LocalGit("somewhere").list("abc", "state")
        self.assertEqual(len(seen), 4)
        for cmd in seen:
            self.assertEqual(cmd[:3], ["git", "--no-optional-locks", "-C"])
            self.assertIn(cmd[4], vs.ALLOWED_GIT)
        self.assertEqual(vs.ALLOWED_GIT, frozenset({"log", "show", "ls-tree", "rev-parse"}))

    def test_7_the_new_files_do_not_modify_existing_validator_inputs(self):
        # the legacy validator and workflows are only ever referenced as text, never imported or edited
        tree = (REPO / "research" / "validate_session.py").read_text()
        self.assertNotIn("import validate_daily", tree)
        self.assertNotIn("weekly", "".join(l for l in tree.splitlines() if l.startswith(("import", "from"))))


if __name__ == "__main__":
    unittest.main()
