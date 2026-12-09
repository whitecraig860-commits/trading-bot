"""
Offline session validator (Phase A, rule version VS-2).

WHAT THIS CHECKS: that the saved records for a session are COMPLETE and CONSISTENT (recorder saved, bots finished, quotes
were live while the market was open). It says NOTHING about whether any strategy is profitable.

HARD BOUNDARIES (enforced by tests/test_validate_session.py):
  * Python standard library only. No network, no market data, no credentials, no Telegram, no broker/exchange.
  * Never imports or runs any bot, recorder or workflow code.
  * Reads saved records and local git history (read-only git subcommands only).
  * Writes ONLY into an explicitly supplied output directory that is outside the repository, and never overwrites a file.
  * Never modifies any existing audit log. The legacy audit/validation_log.csv is only ever read (from a copy).
  * A missing file never means "bot not running" and never means "strategy failed" - it means unknown / investigate.

Entry points: validate_us_session(), validate_doge_day(), record_result()/effective_rows() (append-only history), main().
"""

from __future__ import annotations

import argparse
import csv
import fnmatch
import hashlib
import io
import json
import os
import re
import statistics
import subprocess
import sys
import zlib
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import market_calendar  # noqa: E402  (provisional, unverified calendar; same directory)

RULE_VERSION = "VS-2"  # VS-1 was a never-committed development version; see audit/VALIDATION_DESIGN.md (version history)
NY = ZoneInfo("America/New_York")
UTC = timezone.utc
REPO_ROOT = Path(__file__).resolve().parent.parent
INF = float("inf")


# ======================================================================================================================
# CONSTANTS (one block; fixed before implementation; never tuned against results; changes need change control and a new
# RULE_VERSION). Items marked [added in Phase A] were NOT in the earlier design reports and are flagged for your review.
# ======================================================================================================================
@dataclass(frozen=True)
class Constants:
    # --- quote quality: poll-based thresholds (P1-P4) and row-based thresholds (D1-D4) ---
    STALE_LAG_SECONDS: int = 60            # row is stale / poll is stale when lag (poll_time - quote_time) exceeds this
    POLL_CADENCE_SECONDS: int = 5          # recorder poll cadence used for the expected-poll count
    MAX_ROW_ISSUE_RATE: float = 0.05       # D1..D4: flagged when the rate is strictly above this
    MAX_STALE_POLL_FRACTION: float = 0.05  # P1: stale polls / in-session polls, strictly above -> flag
    MAX_STALE_SPAN_SECONDS: int = 300      # P2: longest first-to-last span of consecutive stale polls, strictly above -> flag
    MIN_POLL_COVERAGE: float = 0.95        # P3: observed polls / expected polls, strictly below -> flag
    MAX_POLL_GAP_SECONDS: int = 300        # P4: longest gap between consecutive in-session polls, strictly above -> flag
    SESSION_OPEN: str = "09:30"
    # --- recorder and bots (their own operating hours, from their code and saved records) ---
    RECORDER_COMPLETE_POLL: str = "16:05"  # recorder's last poll must reach this (it polled to 16:10-16:12 on every normal day,
    #                                        and to 16:10 even on the 27 Nov early close: it does not know about early closes)
    OPTIONS_FLAT: str = "15:55"            # options bots flatten at 15:55; last decision must reach it
    OPTIONS_FIRST_DECISION_BY: str = "10:00"  # [added in Phase A] decision log must start by this, else entry window unevidenced
    SHARES_LAST_CHECK: str = "14:00"       # shares bots' final scheduled check
    SHARES_EXIT_DEADLINE: str = "15:45"    # shares time-exit
    SHARES_EXIT_SLACK_SECONDS: int = 30    # [added in Phase A; 120 -> 30 on review] polling slack after the 15:45 deadline
    #                                        (every real time-exit was recorded 3-7 s after 15:45:00)
    # --- DOGE (UTC, 15-minute bars) ---
    DOGE_BAR_MINUTES: int = 15
    DOGE_LAST_BAR_OPEN: str = "23:45"      # last bar of a UTC day opens at 23:45Z
    DOGE_RUN_GAP_MINUTES: int = 15         # informational "delayed execution" gap between saved snapshots
    DOGE_LAG_MINUTES: int = 30             # informational/blocking "ledger lag": checked - last above this
    # DOGE cash reconciliation (integrity flags only; never a profit figure). See doge_cash_tolerance() and reconcile_doge_ledger().
    DOGE_PNL_ROUNDING_USD: float = 0.005   # final balance vs whole-cent stored values differ by at most half a cent, whatever n is
    DOGE_CASH_FLOAT_EPS_USD: float = 0.000001  # floating-point allowance on balances of about $1,000 (also the per-trade chain tolerance)


K = Constants()
# The hash covers the rule version AND every constant, so a version bump always changes it (the VS-1 development hashes were
# computed from the constants alone and are therefore not comparable). It does NOT cover the validator's logic: a change to a
# rule that is not a constant still needs an explicit RULE_VERSION bump (change control), and the pinned-hash test cannot detect it.
CONSTANTS_HASH = hashlib.sha256(json.dumps({"rule_version": RULE_VERSION, "constants": asdict(K)}, sort_keys=True).encode()).hexdigest()[:12]

# ---- statuses ----
S_COMPLETE = "complete"
S_COMPLETE_PROVISIONAL = "complete (provisional calendar)"  # every record check passed, but the calendar is unverified
S_PENDING = "pending"
S_STALE = "stale quotes"
S_QUALITY = "quality flagged"
S_UNKNOWN = "unknown / investigate"
S_NO_TRADES = "no trades as expected"
S_NO_SESSION = "no session"
S_OPEN = "open position at close"
S_LAG = "ledger lag"
INTERPRETATION = ("Data completeness and consistency only. This result says nothing about whether any strategy is profitable "
                  "or has an edge.")

OPTIONS_PREFIX, SHARES_PREFIX = "qqqbot", "sharesbot"


# ======================================================================================================================
# Time helpers
# ======================================================================================================================
def parse_ts(v) -> datetime | None:
    """Parse a timestamp into a NAIVE New York wall-clock datetime (quote/state files are NY wall-clock). None if invalid."""
    if v is None:
        return None
    s = str(v).strip()
    if len(s) < 16 or (" " not in s and "T" not in s):
        return None
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    if d.tzinfo is not None:
        d = d.astimezone(NY).replace(tzinfo=None)
    return d


def parse_utc(v) -> datetime | None:
    """Parse an ISO timestamp into an aware UTC datetime (DOGE ledger and git times). None if invalid or naive."""
    if v is None:
        return None
    try:
        d = datetime.fromisoformat(str(v).strip())
    except ValueError:
        return None
    if d.tzinfo is None:
        return None
    return d.astimezone(UTC)


def hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def ny_naive(d: datetime) -> datetime:
    return d.astimezone(NY).replace(tzinfo=None)


# ======================================================================================================================
# Sources of saved records (all read-only)
# ======================================================================================================================
class DirSource:
    """A directory holding COPIED records (state/..., etc.). Opened read-only."""

    def __init__(self, root):
        self.root = Path(root)

    def list(self, prefix: str) -> list[str]:
        base = self.root / prefix
        if not base.is_dir():
            return []
        return sorted(str(p.relative_to(self.root)).replace(os.sep, "/") for p in base.rglob("*") if p.is_file())

    def read(self, path: str) -> bytes | None:
        p = self.root / path
        if not p.is_file():
            return None
        with open(p, "rb") as fh:
            return fh.read()


@dataclass(frozen=True)
class Commit:
    sha: str
    time: datetime  # aware UTC
    subject: str
    parents: int


ALLOWED_GIT = frozenset({"log", "show", "ls-tree", "rev-parse"})


class LocalGit:
    """Read-only access to a local git repository's existing history. Only log/show/ls-tree/rev-parse are allowed; nothing
    here can write, fetch, check out, commit or push. No network is involved."""

    def __init__(self, repo):
        self.repo = str(repo)

    def _run(self, *args: str) -> subprocess.CompletedProcess:
        if not args or args[0] not in ALLOWED_GIT:
            raise PermissionError(f"git subcommand not allowed: {args[:1]}")
        cmd = ["git", "--no-optional-locks", "-C", self.repo, *args]
        env = {"PATH": os.environ.get("PATH", ""), "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0",
               "LC_ALL": "C", "HOME": os.environ.get("HOME", "/nonexistent")}
        return subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, env=env, timeout=120, check=False)

    def available(self) -> bool:
        try:
            return self._run("rev-parse", "--git-dir").returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def commits_touching(self, pathspec: str, ref: str = "HEAD") -> list[Commit]:
        r = self._run("log", ref, "--format=%H%x1f%cI%x1f%P%x1f%s", "--", pathspec)
        out = []
        if r.returncode != 0:
            return out
        for line in r.stdout.decode("utf-8", "replace").splitlines():
            parts = line.split("\x1f")
            if len(parts) < 4:
                continue
            t = parse_utc(parts[1])
            if t is None:
                continue
            out.append(Commit(parts[0], t, parts[3], len(parts[2].split())))
        return out

    def read(self, sha: str, path: str) -> bytes | None:
        r = self._run("show", f"{sha}:{path}")
        return r.stdout if r.returncode == 0 else None

    def list(self, sha: str, prefix: str) -> list[str]:
        r = self._run("ls-tree", "-r", "--name-only", sha, prefix.rstrip("/") + "/")
        return sorted(r.stdout.decode("utf-8", "replace").split("\n")) if r.returncode == 0 else []


class NoGit:
    """Stands for 'local git history is unavailable'."""

    def available(self) -> bool:
        return False

    def commits_touching(self, pathspec, ref="HEAD"):
        return []

    def read(self, sha, path):
        return None

    def list(self, sha, prefix):
        return []


class StaticGit:
    """In-memory git stand-in for tests: commits in chronological order, each with a full tree {path: bytes}.
    A commit 'touches' a path when that path's content differs from the previous commit's (or is new), like git."""

    def __init__(self, commits: list[tuple[Commit, dict[str, bytes]]]):
        self.commits = sorted(commits, key=lambda c: c[0].time)
        self.trees = {c.sha: tree for c, tree in self.commits}

    def available(self) -> bool:
        return True

    def commits_touching(self, pathspec: str, ref: str = "HEAD") -> list[Commit]:
        out, prev = [], {}
        for c, tree in self.commits:
            hit = any(fnmatch.fnmatchcase(p, pathspec) and prev.get(p) != b for p, b in tree.items())
            if hit:
                out.append(c)
            prev = tree
        return list(reversed(out))

    def read(self, sha: str, path: str) -> bytes | None:
        return self.trees.get(sha, {}).get(path)

    def list(self, sha: str, prefix: str) -> list[str]:
        return sorted(p for p in self.trees.get(sha, {}) if p.startswith(prefix.rstrip("/") + "/"))


# ======================================================================================================================
# Quote files and the stale-quote definitions (frozen; see audit/VALIDATION_DESIGN.md)
# ======================================================================================================================
def read_quote_bytes(data: bytes, gz: bool = True) -> tuple[list[dict], bool]:
    """Return (rows, truncated). A truncated gzip keeps its complete lines; a partial last line is dropped."""
    truncated = False
    if gz:
        # zlib's incremental decoder returns everything decodable before a truncation point (gzip.GzipFile would raise and
        # discard the partial data). A stream that does not reach its end marker is reported as truncated.
        d = zlib.decompressobj(wbits=31)
        try:
            raw = d.decompress(data)
            truncated = not d.eof
        except zlib.error:
            raw, truncated = b"", True
    else:
        raw = data
    text = raw.decode("utf-8", "replace")
    if truncated and text and not text.endswith("\n"):
        text = text[: text.rfind("\n") + 1]
    rows = list(csv.DictReader(io.StringIO(text)))
    return rows, truncated


def quote_quality(rows: list[dict], day: date, close_hm: str, truncated_files: int = 0) -> dict:
    """Frozen definitions.
    Row-based (denominator in brackets):
      D1 invalid poll_time rows [all rows]; D2 unusable quote_time rows [R_s]; D3 clock-ahead rows [R_s]; D4 duplicate rows [R_s].
    Poll-based:
      P1 stale polls / in-session polls; P2 longest stale span (s); P3 coverage = polls / expected; P4 longest poll gap (s).
    R_s = in-session rows after removing duplicates (keep the LAST row per (poll_time, contract)). In-session = poll_time on the
    session date, 09:30:00 <= t < close. A poll is stale when its median row lag exceeds STALE_LAG_SECONDS; an unusable
    quote_time counts as infinite lag; clock-ahead rows count as lag 0; a poll with no usable rows is therefore stale."""
    open_t, close_t = hm(K.SESSION_OPEN), hm(close_hm)
    total = len(rows)
    invalid_poll = out_of_session = dup = 0
    kept: dict[tuple, tuple[datetime, float, str]] = {}
    first_any = last_any = None
    for r in rows:
        pt = parse_ts(r.get("poll_time"))
        if pt is None or pt.date() != day:
            invalid_poll += 1
            continue
        if first_any is None or pt < first_any:
            first_any = pt
        if last_any is None or pt > last_any:
            last_any = pt
        if not (open_t <= pt.time() < close_t):
            out_of_session += 1
            continue
        key = (pt, r.get("contract"))
        if key in kept:
            dup += 1
        qt = parse_ts(r.get("quote_time"))
        if qt is None:
            kept[key] = (pt, INF, "unusable")
        else:
            lag = (pt - qt).total_seconds()
            kept[key] = (pt, 0.0, "ahead") if lag < 0 else (pt, lag, "ok")
    r_s = len(kept)
    unusable = sum(1 for v in kept.values() if v[2] == "unusable")
    ahead = sum(1 for v in kept.values() if v[2] == "ahead")
    stale_rows = sum(1 for v in kept.values() if v[1] > K.STALE_LAG_SECONDS)
    polls: dict[datetime, list[float]] = {}
    for pt, lag, _ in kept.values():
        polls.setdefault(pt, []).append(lag)
    times = sorted(polls)
    n_polls = len(times)
    expected = ((datetime.combine(day, close_t) - datetime.combine(day, open_t)).total_seconds()) / K.POLL_CADENCE_SECONDS
    stale_flags = [statistics.median(polls[t]) > K.STALE_LAG_SECONDS for t in times]
    best = 0.0
    start = None
    for t, s in zip(times, stale_flags):
        if s:
            start = start or t
            best = max(best, (t - start).total_seconds())
        else:
            start = None
    max_gap = max(((b - a).total_seconds() for a, b in zip(times, times[1:])), default=0.0)

    def rate(n, d):
        return None if not d else round(n / d, 6)

    m = {
        "rows_total": total, "rows_invalid_poll_time": invalid_poll, "rows_out_of_session": out_of_session,
        "rows_duplicate": dup, "rows_in_session_kept": r_s, "rows_unusable_quote_time": unusable,
        "rows_clock_ahead": ahead, "rows_stale": stale_rows, "polls_in_session": n_polls, "polls_stale": sum(stale_flags),
        "polls_expected": round(expected, 3), "truncated_files": truncated_files,
        "D1_invalid_poll_rate": rate(invalid_poll, total), "D2_unusable_quote_rate": rate(unusable, r_s),
        "D3_clock_ahead_rate": rate(ahead, r_s), "D4_duplicate_rate": rate(dup, r_s),
        "P1_stale_poll_fraction": rate(sum(stale_flags), n_polls), "P2_longest_stale_span_s": best,
        "P3_poll_coverage": rate(n_polls, expected), "P4_longest_poll_gap_s": max_gap,
        "first_poll_any": first_any.strftime("%Y-%m-%d %H:%M:%S") if first_any else None,
        "last_poll_any": last_any.strftime("%Y-%m-%d %H:%M:%S") if last_any else None,
    }
    flags = []
    if not total or not n_polls:
        flags.append("NO_POLLS")
    else:
        if (m["D1_invalid_poll_rate"] or 0) > K.MAX_ROW_ISSUE_RATE:
            flags.append("D1")
        if (m["D2_unusable_quote_rate"] or 0) > K.MAX_ROW_ISSUE_RATE:
            flags.append("D2")
        if (m["D3_clock_ahead_rate"] or 0) > K.MAX_ROW_ISSUE_RATE:
            flags.append("D3")
        if (m["D4_duplicate_rate"] or 0) > K.MAX_ROW_ISSUE_RATE:
            flags.append("D4")
        if (m["P1_stale_poll_fraction"] or 0) > K.MAX_STALE_POLL_FRACTION:
            flags.append("P1")
        if best > K.MAX_STALE_SPAN_SECONDS:
            flags.append("P2")
        if (m["P3_poll_coverage"] or 0) < K.MIN_POLL_COVERAGE:
            flags.append("P3")
        if max_gap > K.MAX_POLL_GAP_SECONDS:
            flags.append("P4")
    m["flags"] = flags
    return m


# ======================================================================================================================
# Bot-family completion rules (read the state file AS IT EXISTS IN THE FINAL RECORDER COMMIT)
# ======================================================================================================================
def _loads(raw: bytes | None):
    if raw is None:
        return None
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None


def eval_options(name: str, raw: bytes | None, day: date) -> dict:
    """Options-bot family: flat at 15:55; decision log must cover the entry window and reach 15:55."""
    out = {"family": name, "kind": "options", "status": S_UNKNOWN, "reasons": [], "evidence": {}}
    s = _loads(raw)
    if not isinstance(s, dict) or not isinstance(s.get("decisions"), list) or "open" not in s or not isinstance(s.get("trades"), list):
        out["reasons"].append("state file unreadable or not in the recognised options-bot shape")
        return out
    stamps = [parse_ts(d.get("t")) for d in s["decisions"] if isinstance(d, dict)]
    valid = [t for t in stamps if t is not None and t.date() == day]
    out["evidence"] = {"decisions": len(stamps), "valid_decision_stamps": len(valid), "trades": len(s["trades"]),
                       "open": s["open"] is not None}
    if not valid:
        out["reasons"].append("no valid decision timestamps for the session date")
        return out
    first, last = min(valid), max(valid)
    out["evidence"].update(first_decision=first.strftime("%H:%M:%S"), last_decision=last.strftime("%H:%M:%S"))
    if last.time() < hm(K.OPTIONS_FLAT):
        out["status"] = S_PENDING
        out["reasons"].append(f"intermediate save: last decision {last:%H:%M:%S} is before {K.OPTIONS_FLAT}")
        return out
    if s["open"] is not None:
        out["status"] = S_OPEN
        out["reasons"].append("a position is still recorded as open after the 15:55 flat time")
        return out
    if first.time() > hm(K.OPTIONS_FIRST_DECISION_BY):
        out["reasons"].append(f"decision log starts at {first:%H:%M:%S}, after {K.OPTIONS_FIRST_DECISION_BY}: the entry window "
                              "is not evidenced, so completeness cannot be established")
        return out
    open_trades = [t for t in s["trades"] if not (isinstance(t, dict) and parse_ts(t.get("exit_t")))]
    if open_trades:
        out["reasons"].append(f"{len(open_trades)} trade(s) lack a valid exit time although no position is open")
        return out
    if s["trades"]:
        out["status"] = S_COMPLETE
    else:
        out["status"] = S_NO_TRADES
        out["reasons"].append("session evidenced as complete with zero trades")
    return out


def eval_shares(name: str, raw: bytes | None, day: date) -> dict:
    """Shares-bot family: checks 10:00-14:00 only; a trade needs an exit record by 15:45 (+slack). NOTE: the bot sets
    done=true when it ENTERS a trade, so done=true alone is never completion."""
    out = {"family": name, "kind": "shares", "status": S_UNKNOWN, "reasons": [], "evidence": {}}
    s = _loads(raw)
    if not isinstance(s, dict) or "trade" not in s or "done" not in s or not isinstance(s.get("checked"), list):
        out["reasons"].append("state file unreadable or not in the recognised shares-bot shape")
        return out
    trade, done = s["trade"], s["done"]
    checks = sorted(c for c in s["checked"] if isinstance(c, str) and re.fullmatch(r"\d\d:\d\d", c))
    out["evidence"] = {"done": done, "has_trade": trade is not None, "checks": len(checks),
                       "last_check": checks[-1] if checks else None}
    if trade is None:
        if done is True:
            out["reasons"].append("done=true without a trade is inconsistent with the bot's logic")
            return out
        if not checks:
            out["reasons"].append("no decision checks recorded")
            return out
        if hm(checks[-1]) < hm(K.SHARES_LAST_CHECK):
            out["status"] = S_PENDING
            out["reasons"].append(f"intermediate save: last check {checks[-1]} is before {K.SHARES_LAST_CHECK}")
            return out
        out["status"] = S_NO_TRADES
        out["reasons"].append(f"final {K.SHARES_LAST_CHECK} check recorded with no trade")
        return out
    if not isinstance(trade, dict) or not all(k in trade for k in ("side", "t", "entry", "qty")) or parse_ts(trade.get("t")) is None:
        out["reasons"].append("trade record not in the recognised shape")
        return out
    ex_t = parse_ts(trade.get("exit_t"))
    if trade.get("exit") is None or ex_t is None:
        out["status"] = S_OPEN
        out["reasons"].append("trade has no exit record (open, or exit not recorded); a trade key without 'exit'/'exit_t' is "
                              "the bot's open-trade form")
        return out
    out["evidence"].update(exit_t=ex_t.strftime("%Y-%m-%d %H:%M:%S"), exit_reason=trade.get("why"))
    if done is not True:
        out["reasons"].append("trade exists but done is not true (inconsistent)")
        return out
    deadline = datetime.combine(day, hm(K.SHARES_EXIT_DEADLINE)) + timedelta(seconds=K.SHARES_EXIT_SLACK_SECONDS)
    if ex_t.date() != day:
        out["reasons"].append("exit time is not on the session date")
        return out
    if ex_t > deadline:
        out["reasons"].append(f"exit recorded at {ex_t:%H:%M:%S}, after the {K.SHARES_EXIT_DEADLINE} deadline (+slack)")
        return out
    out["status"] = S_COMPLETE
    return out


def eval_family(name: str, raw: bytes | None, day: date) -> dict:
    if name.startswith(SHARES_PREFIX):
        return eval_shares(name, raw, day)
    return eval_options(name, raw, day)


# ======================================================================================================================
# US-session validation
# ======================================================================================================================
def _result_base(day: date, now: datetime, cal: dict) -> dict:
    return {"rule_version": RULE_VERSION, "constants_hash": CONSTANTS_HASH, "kind": "us_session",
            "session_date": day.isoformat(), "now_ny": now.strftime("%Y-%m-%d %H:%M:%S"), "calendar": cal,
            "calendar_verified": bool(cal.get("verified", False)),  # fail-safe: absent or false means NOT verified
            "status": S_UNKNOWN, "reasons": [], "commit_evidence": "not evaluated", "recorder": None,
            "quote_quality": None, "families": [], "content_only": None, "interpretation": INTERPRETATION}


def _family_names(paths: list[str], day: date) -> list[str]:
    pat = re.compile(rf"^state/((?:{OPTIONS_PREFIX}|{SHARES_PREFIX})[^/]*)/{day.isoformat()}\.json$")
    return sorted({m.group(1) for p in paths for m in [pat.match(p)] if m})


def _quotes_from(source, day: date, sha: str | None = None) -> tuple[list[dict], int, int]:
    rows, trunc, files = [], 0, 0
    prefix = f"state/quotes/{day.isoformat()}-"
    names = [p for p in source.list(sha, "state/quotes")] if sha is not None else source.list("state/quotes")
    for p in names:
        if not p.startswith(prefix) or not p.endswith((".csv.gz", ".csv")):
            continue
        data = source.read(sha, p) if sha is not None else source.read(p)
        if data is None:
            continue
        r, t = read_quote_bytes(data, gz=p.endswith(".gz"))
        rows.extend(r)
        files += 1
        trunc += int(t)
    return rows, trunc, files


def _finalise(res: dict, recorder_status, qflags, fams, reasons) -> None:
    """Precedence unknown > pending > stale/quality > complete. A plain `complete` needs a VERIFIED calendar; with an unverified one
    the best possible result is `complete (provisional calendar)`. An expired calendar never reaches here (unknown / investigate)."""
    unknown = recorder_status == S_UNKNOWN or any(f["status"] in (S_UNKNOWN, S_OPEN) for f in fams)
    pending = recorder_status == S_PENDING or any(f["status"] == S_PENDING for f in fams)
    if unknown:
        res["status"] = S_UNKNOWN
    elif pending:
        res["status"] = S_PENDING
    elif any(f in ("P1", "P2") for f in qflags):
        res["status"] = S_STALE
    elif qflags:
        res["status"] = S_QUALITY
    elif res["calendar_verified"]:
        res["status"] = S_COMPLETE
    else:
        res["status"] = S_COMPLETE_PROVISIONAL
        reasons.append("calendar is PROVISIONAL / UNVERIFIED: the record checks passed, but whether this date was a normal full "
                       "session or an early close rests on an unverified hand-entered calendar")
    res["reasons"] = reasons


def validate_us_session(day: date, *, now: datetime, git=None, copy: DirSource | None = None,
                        expected_families: tuple[str, ...] = (), calendar=market_calendar) -> dict:
    """Validate one New York session. `now` is a NAIVE New York wall-clock time (explicit, so results are reproducible).
    `git` supplies commit evidence (LocalGit/StaticGit); without it the result is `pending: commit evidence unavailable`
    and nothing is inferred complete from copied files. `copy` is an optional directory of copied records, used only for
    informational content checks when commit evidence is unavailable."""
    cal = calendar.session_info(day)
    res = _result_base(day, now, cal)
    git = git if git is not None else NoGit()
    if cal["status"] == "calendar_expired":
        res["reasons"] = ["calendar expired or outside its coverage window: no definitive assessment is made"]
        return res
    present = False
    if git.available():
        present = bool(git.commits_touching(f"state/quotes/{day.isoformat()}-*"))
    if copy is not None:
        present = present or bool(_quotes_from(copy, day)[2])
    if not calendar.is_trading_day(cal):
        if present:
            res["reasons"] = [f"records exist for a date the provisional calendar lists as closed ({cal['status']}): "
                              "calendar or records need checking"]
            return res
        res["status"], res["reasons"] = S_NO_SESSION, [f"closed per provisional calendar: {cal['name']}"]
        return res
    if now < datetime.combine(day + timedelta(days=1), time(0, 0)):
        res["status"], res["reasons"] = S_PENDING, ["session day has not ended yet (relative to the supplied 'now')"]
        return res
    close = cal["close"]
    if not git.available():
        res["status"], res["commit_evidence"] = S_PENDING, "unavailable"
        res["reasons"] = ["commit evidence unavailable: completion is not inferred from copied files"]
        if copy is not None:
            rows, trunc, files = _quotes_from(copy, day)
            fams = [eval_family(n, copy.read(f"state/{n}/{day.isoformat()}.json"), day)
                    for n in _family_names(copy.list("state"), day)]
            res["content_only"] = {"label": "informational only, NOT evidence of completion", "quote_files": files,
                                   "quote_quality": quote_quality(rows, day, close, trunc) if files else None, "families": fams}
        return res
    # --- git evidence available ---
    commits = git.commits_touching(f"state/quotes/{day.isoformat()}-*")
    if not commits:
        res["reasons"] = ["no recorder commit found for a trading day: cause not determined (investigate); this does not "
                          "mean any bot was not running"]
        return res
    final = commits[0]
    final_ny = ny_naive(final.time)
    res["recorder"] = {"final_commit": final.sha, "final_commit_ny": final_ny.strftime("%Y-%m-%d %H:%M:%S"),
                       "final_commit_subject": final.subject, "commits_touching_quotes": len(commits)}
    if final.parents > 1 or not final.subject.startswith("Option quotes"):
        res["status"], res["commit_evidence"] = S_PENDING, "unavailable"
        res["reasons"] = [f"commit evidence unavailable: the latest commit touching the quotes ('{final.subject[:50]}') is not a "
                          "recorder save (merge or import), so the original save time is not evidenced"]
        return res
    res["commit_evidence"] = "available"
    if final_ny.date() < day:
        res["reasons"] = ["final recorder commit is dated before the session date: inconsistent evidence"]
        return res
    rows, trunc, files = _quotes_from(git, day, final.sha)
    if not files:
        res["reasons"] = ["final recorder commit contains no quote file for the date"]
        return res
    q = quote_quality(rows, day, close, trunc)
    res["quote_quality"] = q
    reasons, rec_status = [], S_COMPLETE
    last_poll = parse_ts(q["last_poll_any"])
    if trunc:
        rec_status = S_PENDING
        reasons.append("a quote file is truncated (incomplete gzip): save not complete")
    elif last_poll is None:
        rec_status = S_UNKNOWN
        reasons.append("no valid poll timestamps in the quote files")
    elif last_poll.time() < hm(K.RECORDER_COMPLETE_POLL):
        rec_status = S_PENDING
        reasons.append(f"recorder's last poll {last_poll:%H:%M:%S} is before {K.RECORDER_COMPLETE_POLL}: intermediate or "
                       "interrupted save")
    elif final_ny < last_poll:
        rec_status = S_UNKNOWN
        reasons.append("final commit time is earlier than the last poll it contains: inconsistent evidence")
    res["recorder"].update(last_poll=q["last_poll_any"], first_poll=q["first_poll_any"], quote_files=files,
                           save_delay_after_session_close_min=round((final_ny - datetime.combine(day, hm(close))).total_seconds() / 60, 1))
    names = _family_names(git.list(final.sha, "state"), day)
    fams = []
    for n in names:
        path = f"state/{n}/{day.isoformat()}.json"
        f = eval_family(n, git.read(final.sha, path), day)
        touches = git.commits_touching(path)
        if touches:
            f["evidence"]["last_commit_touching_file_ny"] = ny_naive(touches[0].time).strftime("%Y-%m-%d %H:%M:%S")
            f["evidence"]["file_unchanged_in_final_commit"] = touches[0].sha != final.sha
            if touches[0].time > final.time:
                f["status"] = S_UNKNOWN
                f["reasons"].append("file was modified by a commit AFTER the final recorder commit")
        fams.append(f)
    for n in expected_families:
        if n not in names:
            fams.append({"family": n, "kind": "expected", "status": S_UNKNOWN, "evidence": {},
                         "reasons": ["expected family has no state file in the final recorder commit: unknown / investigate "
                                     "(a missing file is not proof the bot was not running)"]})
    fams.sort(key=lambda f: f["family"])
    res["families"] = fams
    for f in fams:
        if f["status"] not in (S_COMPLETE, S_NO_TRADES):
            reasons.append(f"{f['family']}: {f['status']} - {'; '.join(f['reasons'])}")
    if q["flags"]:
        reasons.append("quote-quality flags: " + ", ".join(q["flags"]))
    _finalise(res, rec_status, q["flags"], fams, reasons)
    return res


# ======================================================================================================================
# DOGE (UTC days; separate from the stock calendar; ledger snapshots only - the ledger has NO bar history)
# ======================================================================================================================
def load_ledger_snapshots(git, ref: str, path: str, since: datetime, until: datetime) -> list[dict]:
    snaps = []
    for c in git.commits_touching(path, ref):
        if since <= c.time <= until:
            st = _loads(git.read(c.sha, path))
            if isinstance(st, dict):
                snaps.append({"commit_time": c.time, "state": st, "source": c.sha[:10]})
    return snaps


def _num(v) -> float | None:
    """A finite real number, or None. Booleans, strings, None, NaN and infinities are NOT numbers here (NaN would otherwise
    make every comparison False and let a damaged record pass silently)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if (f - f) == 0.0 else None  # NaN and +/-infinity fail: nan - nan and inf - inf are not 0


def doge_cash_tolerance(n_closed_trades: int) -> float:
    """Largest |cash - (start_usd + sum of stored pnl)| the bot's own rounding can explain with no position open.

    CONSTANT half a cent (plus a tiny float allowance) for any number of closed trades; exactly zero (plus the allowance) for
    none, because with no closed trade cash must equal start_usd. Derivation, from tracker/dogebot.py as read (never run):
      * start cash = start_usd, a whole-cent number. At each buy the whole unrounded cash is spent and the stored cost is
        cost_k = round(cash, 2); cash becomes 0. At each sell cash becomes usd_k and the stored pnl is
        pnl_k = round(usd_k - cost_k, 2).
      * cost_k is a whole-cent number, so round(usd_k - cost_k, 2) = round(usd_k, 2) - cost_k: the pnl rounding and the cost
        rounding CANCEL, and the next buy stores cost_(k+1) = round(usd_k, 2) = cost_k + pnl_k.
      * Summing, the stored pnl values telescope: sum(pnl_k) = round(usd_n, 2) - start_usd, so
        cash - (start_usd + sum(pnl)) = usd_n - round(usd_n, 2), which is at most half a cent for ANY n.
      The only exception is a usd_k that lands within float precision of an exact half cent (about 1 chance in 10^10 per trade);
      that would show as a one-cent difference and is reported as unknown / investigate, never silently accepted.
    An earlier version of this check used 0.005 * (2n - 1), a valid but far looser worst case that ignored the cancellation.
    Used ONLY for the integrity flag; no profit figure is derived from it."""
    return (K.DOGE_PNL_ROUNDING_USD if int(n_closed_trades) > 0 else 0.0) + K.DOGE_CASH_FLOAT_EPS_USD


def reconcile_doge_ledger(st: dict) -> tuple[list[str], str]:
    """Reconcile ONE ledger snapshot against itself using only stored fields. Returns (concerns, mode); mode is
    'closed' (no open position: cash identity checked), 'open_chain' (open position: its cost and the zero cash checked) or
    'not_reconcilable' (missing or malformed records). Any concern makes the day unknown / investigate. Never raises, never
    computes profitability, never treats missing or malformed data as a pass.

    Checks (all on stored values; the tolerance for the per-trade chain is the float allowance only, because every stored cost
    and pnl is a whole-cent number and the cancellation above makes the chain exact):
      a. the first trade's cost equals start_usd;
      b. each later trade's cost equals the previous trade's cost plus the previous trade's stored pnl;
      c. no position open: cash equals start_usd + sum(stored pnl) within doge_cash_tolerance(n);
      d. position open: its cost equals the last closed trade's cost + pnl (or start_usd when none), and cash is 0 (the bot
         spends the whole balance at entry)."""
    eps = K.DOGE_CASH_FLOAT_EPS_USD
    bad: list[str] = []
    raw = st.get("trades")
    if not isinstance(raw, list):
        return ["'trades' is missing or not a list: the ledger cannot be reconciled"], "not_reconcilable"
    start, cash = _num(st.get("start_usd")), _num(st.get("cash"))
    if start is None:
        bad.append("start_usd is missing or not a finite number")
    if cash is None:
        bad.append("cash is missing or not a finite number")
    costs: list[float | None] = []
    pnls: list[float | None] = []
    for i, t in enumerate(raw, 1):
        if not isinstance(t, dict):
            bad.append(f"trade {i} is not a record")
            continue
        c, p = _num(t.get("cost")), _num(t.get("pnl"))
        if c is None:
            bad.append(f"trade {i}: 'cost' is missing or not a finite number")
        if p is None:
            bad.append(f"trade {i}: 'pnl' is missing or not a finite number")
        costs.append(c)
        pnls.append(p)
    if "open" not in st:
        bad.append("'open' is missing: whether a position is open cannot be told")
    opn = st.get("open")
    oc = None
    if opn is not None:
        if not isinstance(opn, dict):
            bad.append("'open' is neither empty nor a record")
        else:
            oc = _num(opn.get("cost"))
            if oc is None:
                bad.append("open position: 'cost' is missing or not a finite number")
    if bad:
        return bad, "not_reconcilable"
    if costs and abs(costs[0] - start) > eps:
        bad.append(f"trade 1: cost {costs[0]:.2f} does not reconcile with the starting capital {start:.2f}")
    for i in range(1, len(costs)):
        exp = costs[i - 1] + pnls[i - 1]
        if abs(costs[i] - exp) > eps:
            bad.append(f"trade {i + 1}: cost {costs[i]:.2f} does not reconcile with trade {i} cost {costs[i - 1]:.2f} "
                       f"plus its stored pnl {pnls[i - 1]:+.2f} (= {exp:.2f})")
    if opn is None:
        tol = doge_cash_tolerance(len(costs))
        exp = start + sum(pnls)
        diff = cash - exp
        if abs(diff) > tol:
            bad.append(f"cash {cash:.2f} differs from start_usd + sum(pnl) {exp:.2f} by {diff:+.4f}, more than the "
                       f"{tol:.6f} that the bot's rounding can explain")
        return bad, "closed"
    prev = costs[-1] + pnls[-1] if costs else start
    if abs(oc - prev) > eps:
        bad.append(f"open position cost {oc:.2f} does not reconcile with the preceding balance {prev:.2f}")
    if abs(cash) > eps:
        bad.append(f"cash is {cash:.2f} while a position is open (the bot spends the whole balance at entry, so cash must be 0)")
    return bad, "open_chain"


def _trade_list(st: dict) -> list[dict]:
    t = st.get("trades")
    return [x for x in t if isinstance(x, dict)] if isinstance(t, list) else []


def _trade_key(t: dict):
    return (t.get("t"), t.get("entry"), t.get("exit_t"))


def validate_doge_day(day: date, snapshots: list[dict], now_utc: datetime) -> dict:
    """Validate one UTC day of the DOGE ledger. Never claims 96 bars were validated (no bar history exists) and never infers a
    failed bot, missing bar or invented trade from a missing snapshot or a lag."""
    start = datetime.combine(day, time(0, 0), tzinfo=UTC)
    end = start + timedelta(days=1)
    res = {"rule_version": RULE_VERSION, "constants_hash": CONSTANTS_HASH, "kind": "doge_utc_day", "utc_date": day.isoformat(),
           "now_utc": now_utc.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"), "status": S_UNKNOWN, "reasons": [],
           "bars_assessed": False, "bar_note": "The ledger holds no bar history; the 96 expected 15-minute bars are NOT validated.",
           "metrics": {}, "integrity_concerns": [], "interpretation": INTERPRETATION}
    if now_utc < end:
        res["status"], res["reasons"] = S_PENDING, ["UTC day has not ended yet"]
        return res
    parsed = []
    for s in snapshots:
        st = s.get("state") or {}
        chk, last = parse_utc(st.get("checked")), parse_utc(st.get("last"))
        if chk is None:
            res["integrity_concerns"].append(f"snapshot {s.get('source')} has no valid 'checked' timestamp; ignored")
            continue
        parsed.append((chk, last, st, s))
    parsed.sort(key=lambda x: x[0])
    if not parsed:
        res["reasons"] = ["no usable ledger snapshots available: unknown / investigate (this is not evidence of a failed bot)"]
        return res
    # ---- integrity across snapshots (the only checks possible without bars) ----
    prev = None
    recon = {"closed_ok": 0, "open_chain_ok": 0, "failed_or_not_reconcilable": 0}
    for chk, last, st, s in parsed:
        tag = s.get("source")
        if last is not None and last > chk:
            res["integrity_concerns"].append(f"snapshot {tag}: 'last' is after 'checked'")
        if last is not None and (last.minute % K.DOGE_BAR_MINUTES or last.second):
            res["integrity_concerns"].append(f"snapshot {tag}: 'last' is not on a {K.DOGE_BAR_MINUTES}-minute boundary")
        trades = _trade_list(st)
        concerns, mode = reconcile_doge_ledger(st)
        for c in concerns:
            res["integrity_concerns"].append(f"snapshot {tag}: {c}")
        recon["failed_or_not_reconcilable" if concerns else mode + "_ok"] += 1
        for t in trades:
            a, b = parse_utc(t.get("t")), parse_utc(t.get("exit_t"))
            if a and b and b < a:
                res["integrity_concerns"].append(f"snapshot {tag}: a trade exits before it enters")
        if prev is not None:
            pchk, plast, ptrades = prev
            if last is not None and plast is not None and last < plast:
                res["integrity_concerns"].append(f"snapshot {tag}: 'last' moved backwards")
            if [_trade_key(t) for t in trades[: len(ptrades)]] != [_trade_key(t) for t in ptrades]:
                res["integrity_concerns"].append(f"snapshot {tag}: earlier trades changed or disappeared")
        prev = (chk, last, trades)
    # ---- completeness of the UTC day ----
    last_bar = start + timedelta(hours=int(K.DOGE_LAST_BAR_OPEN[:2]), minutes=int(K.DOGE_LAST_BAR_OPEN[3:]))
    after = [p for p in parsed if p[0] >= end]
    covering = [p for p in after if p[1] is not None and p[1] >= last_bar]
    in_day = [p for p in parsed if start <= p[0] < end]
    gaps = [(b[0] - a[0]).total_seconds() / 60 for a, b in zip(parsed, parsed[1:]) if b[0] > start and a[0] < end]
    lags = [(p[0] - p[1]).total_seconds() / 60 for p in in_day if p[1] is not None]
    day_trades = {}
    for _, _, st, _ in parsed[-1:]:
        for t in _trade_list(st):
            a, b = parse_utc(t.get("t")), parse_utc(t.get("exit_t"))
            day_trades.setdefault("entered", 0)
            day_trades.setdefault("exited", 0)
            day_trades["entered"] += int(bool(a and start <= a < end))
            day_trades["exited"] += int(bool(b and start <= b < end))
    res["metrics"] = {
        "snapshots_considered": len(parsed), "snapshots_in_day": len(in_day), "cash_reconciliation": recon,
        "scheduled_runs_per_day_if_every_15_min": 96,
        "delayed_gaps_over_run_gap": sum(1 for g in gaps if g > K.DOGE_RUN_GAP_MINUTES),
        "max_snapshot_gap_minutes": round(max(gaps), 1) if gaps else None,
        "snapshots_with_ledger_lag": sum(1 for g in lags if g > K.DOGE_LAG_MINUTES),
        "max_checked_minus_last_minutes": round(max(lags), 1) if lags else None,
        "trades_entered_in_day": day_trades.get("entered"), "trades_exited_in_day": day_trades.get("exited"),
        "covering_snapshot": covering[0][3].get("source") if covering else None,
        "first_snapshot_after_day_end": after[0][3].get("source") if after else None,
    }
    notes = ["snapshot gaps and 'delayed' counts are informational only: saves can be hours apart, and the bot replays every "
             "closed bar since its last check, so gaps do not skip or invent trades"]
    if covering:
        res["status"] = S_COMPLETE
        notes.insert(0, f"a snapshot at/after day end has last >= {K.DOGE_LAST_BAR_OPEN}Z, so the ledger had processed bars to the "
                        "end of the UTC day (bar contents not validated)")
    elif after:
        res["status"] = S_LAG
        notes.insert(0, "snapshots exist after the day ended but none has 'last' reaching the day's final bar: ledger lag "
                        "(cause not determined; not a bot failure)")
    else:
        res["status"] = S_PENDING
        notes.insert(0, "no ledger snapshot at or after the end of the UTC day: delayed workflow execution, an unsaved run, or "
                        "unavailable history (cause not determined; not a bot failure)")
    if res["integrity_concerns"]:
        res["status"] = S_UNKNOWN
        notes.insert(0, "data-integrity concerns found: unknown / investigate")
    res["reasons"] = notes
    return res


# ======================================================================================================================
# Output safety: reports and history may only be written into an explicit directory OUTSIDE the repository
# ======================================================================================================================
class OutputRefused(Exception):
    pass


def resolve_output_dir(out_dir) -> Path:
    p = Path(out_dir).resolve()
    root = REPO_ROOT.resolve()
    if p == root or root in p.parents:
        raise OutputRefused(f"output directory {p} is inside the repository {root}; Phase A writes outside it only")
    return p


def safe_path(out_dir, name: str) -> Path:
    d = resolve_output_dir(out_dir)
    if not name or name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
        raise OutputRefused(f"unsafe output file name: {name!r}")
    p = d / name
    if p.resolve().parent != d:
        raise OutputRefused(f"output path escapes {d}")
    return p


def write_new_file(out_dir, name: str, text: str) -> Path:
    p = safe_path(out_dir, name)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "x", encoding="utf-8") as fh:  # 'x': never overwrite
        fh.write(text)
    return p


# ======================================================================================================================
# Append-only history, legacy rows, corrections
# ======================================================================================================================
HISTORY_FIELDS = ["row_id", "key", "written_at_utc", "rule_version", "validity", "supersedes", "status", "content_hash", "payload"]


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def content_hash(result: dict) -> str:
    return hashlib.sha256(canonical_json(result).encode()).hexdigest()[:16]


def legacy_key(row: dict) -> str:
    return f"us:{row.get('date')}:{row.get('bot')}"


def read_history(path) -> tuple[list[dict], str]:
    """Read a history OR a legacy-format CSV (read-only). Returns (rows, format) where format is 'history', 'legacy' or
    'missing'. Legacy rows get validity='legacy' and an id derived from their own text; they are never treated as final.
    Tolerant of ragged rows (unlike a strict reader), so a changed header cannot make the legacy log unreadable."""
    p = Path(path)
    if not p.is_file():
        return [], "missing"
    with open(p, "r", newline="", encoding="utf-8") as fh:
        text = fh.read()
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        return [], "history"
    if "row_id" in header and "supersedes" in header:
        rows = [dict(zip(header, r)) for r in reader if r]
        return rows, "history"
    rows = []
    for r in reader:
        if not r:
            continue
        d = dict(zip(header, r))
        rid = "legacy-" + hashlib.sha1(canonical_json(r).encode()).hexdigest()[:12]
        rows.append({"row_id": rid, "key": legacy_key(d), "written_at_utc": "", "rule_version": "legacy", "validity": "legacy",
                     "supersedes": "", "status": d.get("status", ""), "content_hash": "", "payload": canonical_json(d)})
    return rows, "legacy"


def effective_rows(rows: list[dict]) -> dict[str, dict]:
    """Per key, choose the row to DISPLAY. Legacy rows are never final. Non-legacy rows form supersedes chains; the displayed row is
    the single row that nothing supersedes. Ambiguity (two heads, a row superseded twice, a missing target, a cycle, a duplicate id,
    a correction without a target, a final with a target) is reported as 'conflict' - the latest-written row is never picked silently."""
    by_key: dict[str, list[dict]] = {}
    for r in rows:
        by_key.setdefault(r["key"], []).append(r)
    out = {}
    for key, rs in sorted(by_key.items()):
        new = [r for r in rs if r["validity"] != "legacy"]
        legacy = [r for r in rs if r["validity"] == "legacy"]
        if not new:
            out[key] = {"state": "unverified legacy", "row_id": legacy[0]["row_id"], "status": legacy[0]["status"],
                        "legacy_rows": len(legacy), "issues": [], "chain": []}
            continue
        issues = []
        ids = [r["row_id"] for r in rs]
        if len(set(ids)) != len(ids):
            issues.append("duplicate row_id")
        known = set(ids)
        targets: dict[str, list[str]] = {}
        for r in new:
            sup = r["supersedes"]
            if r["validity"] == "correction" and not sup:
                issues.append(f"correction {r['row_id']} has no supersedes target")
            if r["validity"] == "final" and sup:
                issues.append(f"final {r['row_id']} must not supersede anything")
            if sup:
                if sup not in known:
                    issues.append(f"broken chain: {r['row_id']} supersedes unknown {sup}")
                targets.setdefault(sup, []).append(r["row_id"])
        for t, who in targets.items():
            if len(who) > 1:
                issues.append(f"multiple rows supersede {t}: {', '.join(sorted(who))}")
        heads = [r for r in new if r["row_id"] not in targets]
        if len(heads) != 1:
            issues.append(f"{len(heads)} unsuperseded rows (expected exactly 1)")
        by_id = {r["row_id"]: r for r in rs}
        chain = []
        if len(heads) == 1:
            cur, seen = heads[0], set()
            while cur is not None:
                if cur["row_id"] in seen:
                    issues.append("cycle in supersedes chain")
                    break
                seen.add(cur["row_id"])
                chain.append(cur["row_id"])
                cur = by_id.get(cur["supersedes"]) if cur["supersedes"] else None
        if issues:
            out[key] = {"state": "conflict", "row_id": None, "status": None, "legacy_rows": len(legacy), "issues": sorted(set(issues)),
                        "chain": chain[::-1]}
        else:
            out[key] = {"state": "effective", "row_id": heads[0]["row_id"], "status": heads[0]["status"], "legacy_rows": len(legacy),
                        "issues": [], "chain": chain[::-1]}
    return out


def record_result(history_path, key: str, result: dict, now_utc: datetime, legacy_rows: list[dict] | None = None) -> dict:
    """Append-only. Returns {action: written|duplicate-no-op|refused-conflict, ...}.
      * duplicate run (same content as the effective row) -> nothing is written
      * different content -> a NEW 'correction' row naming the row it supersedes; the original is untouched
      * first record for a key with legacy rows -> a 'correction' superseding the first legacy row (others noted in the payload)
      * any conflict in the key's chain -> refuses to write more rows."""
    p = safe_path(Path(history_path).parent, Path(history_path).name)
    existing, fmt = read_history(p)
    if fmt == "legacy":
        raise OutputRefused("refusing to append to a legacy-format file: existing audit logs are never modified")
    ch = content_hash(result)
    allrows = existing + list(legacy_rows or [])
    eff = effective_rows(allrows).get(key)
    validity, supersedes, extra = "final", "", {}
    if eff is not None:
        if eff["state"] == "conflict":
            return {"action": "refused-conflict", "issues": eff["issues"]}
        if eff["state"] == "effective":
            head = next(r for r in allrows if r["row_id"] == eff["row_id"])
            if head["content_hash"] == ch:
                return {"action": "duplicate-no-op", "row_id": head["row_id"]}
            validity, supersedes = "correction", head["row_id"]
        else:  # unverified legacy only
            leg = [r for r in allrows if r["key"] == key and r["validity"] == "legacy"]
            validity, supersedes = "correction", leg[0]["row_id"]
            extra = {"also_legacy_row_ids": [r["row_id"] for r in leg[1:]]}
    stamp = now_utc.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    row_id = hashlib.sha256(f"{key}|{stamp}|{ch}|{supersedes}".encode()).hexdigest()[:12]
    payload = canonical_json({**({"_note": extra} if extra else {}), "result": result})
    row = {"row_id": row_id, "key": key, "written_at_utc": stamp, "rule_version": result.get("rule_version", RULE_VERSION),
           "validity": validity, "supersedes": supersedes, "status": result.get("status", ""), "content_hash": ch, "payload": payload}
    new_file = not p.exists()
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=HISTORY_FIELDS)
        if new_file:
            w.writeheader()
        w.writerow(row)
    return {"action": "written", "row_id": row_id, "validity": validity, "supersedes": supersedes}


# ======================================================================================================================
# Report rendering and command line
# ======================================================================================================================
def render_report(res: dict) -> str:
    L = [f"VALIDATION REPORT  rule {res['rule_version']} (constants {res['constants_hash']})",
         f"kind: {res['kind']}   date: {res.get('session_date') or res.get('utc_date')}   status: {res['status'].upper()}", ""]
    for r in res.get("reasons", []):
        L.append(f"- {r}")
    if res["kind"] == "us_session":
        cal = res["calendar"]
        L.append(f"calendar: {cal['status']} ({cal.get('name') or '-'}) - "
                 + ("VERIFIED" if res.get("calendar_verified") else "PROVISIONAL, UNVERIFIED (calendar_verified: false)"))
        if cal.get("entry_disclosure"):
            L.append(f"calendar entry: {cal['entry_disclosure']}")
        L.append(f"commit evidence: {res['commit_evidence']}")
        if res.get("recorder"):
            L.append(f"recorder: {json.dumps(res['recorder'], sort_keys=True)}")
        q = res.get("quote_quality") or (res.get("content_only") or {}).get("quote_quality")
        if q:
            L.append("quote quality: " + ", ".join(f"{k}={q[k]}" for k in
                     ("D1_invalid_poll_rate", "D2_unusable_quote_rate", "D3_clock_ahead_rate", "D4_duplicate_rate",
                      "P1_stale_poll_fraction", "P2_longest_stale_span_s", "P3_poll_coverage", "P4_longest_poll_gap_s")) + f"; flags={q['flags']}")
        co = res.get("content_only")
        if co:
            L.append(f"copied-file content ({co['label']}); the statuses below are what the COPIED files alone show:")
        fams = res.get("families") or (co or {}).get("families") or []
        for f in fams:
            st = f["status"] if res.get("families") else f"content: {f['status']}"
            L.append(f"  {f['family']:<22} {st:<32} {'; '.join(f['reasons'])[:110]}")
    else:
        L.append(res["bar_note"])
        L.append("metrics: " + json.dumps(res["metrics"], sort_keys=True))
        for c in res["integrity_concerns"]:
            L.append(f"integrity concern: {c}")
    L += ["", res["interpretation"]]
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Offline session validator (no network, no credentials, no market data).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    us = sub.add_parser("us")
    us.add_argument("--date", required=True)
    us.add_argument("--now", required=True, help="naive New York time, 'YYYY-MM-DD HH:MM:SS'")
    us.add_argument("--git", help="local git repository to read commit evidence from (read-only)")
    us.add_argument("--copy", help="directory of COPIED records (informational when git is unavailable)")
    us.add_argument("--expect", default="", help="comma-separated families expected to have a state file")
    us.add_argument("--out", required=True, help="output directory OUTSIDE the repository")
    dg = sub.add_parser("doge")
    dg.add_argument("--date", required=True)
    dg.add_argument("--now", required=True, help="aware UTC time, e.g. 2026-12-08T09:00:00+00:00")
    dg.add_argument("--git")
    dg.add_argument("--ref", default="origin/live-data")
    dg.add_argument("--ledger-copy", help="a single copied ledger file (one snapshot)")
    dg.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    resolve_output_dir(a.out)  # refuse early
    day = date.fromisoformat(a.date)
    if a.cmd == "us":
        git = LocalGit(a.git) if a.git else None
        res = validate_us_session(day, now=datetime.fromisoformat(a.now), git=git, copy=DirSource(a.copy) if a.copy else None,
                                  expected_families=tuple(x for x in a.expect.split(",") if x))
        stem = f"us_{day.isoformat()}"
    else:
        now = parse_utc(a.now)
        if now is None:
            raise SystemExit("--now must be an aware UTC timestamp")
        snaps = []
        if a.git:
            snaps = load_ledger_snapshots(LocalGit(a.git), a.ref, "doge.json", datetime.combine(day, time(0), tzinfo=UTC) - timedelta(days=2),
                                          datetime.combine(day, time(0), tzinfo=UTC) + timedelta(days=3))
        if a.ledger_copy:
            with open(a.ledger_copy, "rb") as fh:
                st = _loads(fh.read())
            if isinstance(st, dict):
                snaps.append({"commit_time": None, "state": st, "source": "copy"})
        res = validate_doge_day(day, snaps, now)
        stem = f"doge_{day.isoformat()}"
    write_new_file(a.out, stem + ".json", json.dumps(res, sort_keys=True, indent=1) + "\n")
    write_new_file(a.out, stem + ".txt", render_report(res))
    print(render_report(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
