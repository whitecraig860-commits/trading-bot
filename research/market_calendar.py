"""
PROVISIONAL, UNVERIFIED US stock-market calendar for the offline session validator (Phase A).

THIS IS NOT AN AUTHORITATIVE EXCHANGE CALENDAR.
  * The entries below were typed in by hand from general knowledge. Nothing was fetched or checked against the exchange.
  * Only two dates are corroborated by this project's own saved records (see CORROBORATED); every other entry is unverified.
  * VALID_THROUGH is an EXPIRY LIMIT, not proof of accuracy: after it the validator refuses to make assessments.
    Reaching a date before VALID_THROUGH does not mean the table is right for that date.
  * Before anyone relies on this table, compare it with the exchange's own published calendar.

Standard library only. No network. Pure functions of the date.
"""

from __future__ import annotations

from datetime import date

PROVISIONAL = True
# A session can reach a plain COMPLETE status only if VERIFIED is True AND PROVISIONAL is False. Both stay as they are until someone
# has compared this table with the exchange's own published calendar and the change has been approved. The expiry date does not set them.
VERIFIED = False
LABEL = ("PROVISIONAL / UNVERIFIED hand-entered calendar. Not an authoritative exchange calendar. "
         "VALID_THROUGH is an expiry limit, not proof of accuracy.")

VALID_FROM = date(2026, 1, 1)
VALID_THROUGH = date(2026, 12, 31)

NORMAL_CLOSE = "16:00"
EARLY_CLOSE_TIME = "13:00"

# Full-day closures (weekdays only). Hand-entered, unverified.
HOLIDAYS = {
    date(2026, 1, 1): "New Year's Day",
    date(2026, 1, 19): "Martin Luther King Jr. Day",
    date(2026, 2, 16): "Washington's Birthday",
    date(2026, 4, 3): "Good Friday",
    date(2026, 5, 25): "Memorial Day",
    date(2026, 6, 19): "Juneteenth",
    date(2026, 7, 3): "Independence Day (observed)",
    date(2026, 9, 7): "Labor Day",
    date(2026, 11, 26): "Thanksgiving Day",
    date(2026, 12, 25): "Christmas Day",
}

# 13:00 early closes. Hand-entered, unverified.
# 2026-12-24 (Christmas Eve) is UNVERIFIED and UNCORROBORATED: it is NOT confirmed as an early close by anything. It is a
# hand-entered guess; no saved record of this project covers that date yet.
EARLY_CLOSES = {
    date(2026, 11, 27): "Day after Thanksgiving",
    date(2026, 12, 24): "Christmas Eve",
}

# The only entries that this project's saved records agree with. This is corroboration, not verification.
CORROBORATED = {
    date(2026, 11, 26): "no recorder files exist for this date (consistent with a closure)",
    date(2026, 11, 27): "recorder quotes stop updating at 13:15 NY, consistent with a 13:00 early close",
}


def _disclosure(day: date, what: str) -> dict:
    if day in CORROBORATED:
        return {"entry_disclosure": f"hand-entered and unverified; corroborated only by this project's own records ({CORROBORATED[day]})"}
    return {"entry_disclosure": f"UNVERIFIED and UNCORROBORATED: hand-entered; NOT confirmed as {what} by the exchange or by any "
                                "saved record"}


def session_info(day: date) -> dict:
    """Describe one date. status is one of:
    calendar_expired  - outside [VALID_FROM, VALID_THROUGH]; NO assessment may be made
    closed_weekend, closed_holiday, early_close, open
    The result always carries provisional=True, verified (False until independently verified) and the label.
    A hand-entered closure or early close that no saved record corroborates carries an explicit `entry_disclosure`."""
    base = {"date": day.isoformat(), "provisional": PROVISIONAL, "verified": VERIFIED and not PROVISIONAL, "label": LABEL,
            "valid_from": VALID_FROM.isoformat(), "valid_through": VALID_THROUGH.isoformat(),
            "corroborated_by_records": CORROBORATED.get(day)}
    if day < VALID_FROM or day > VALID_THROUGH:
        return {**base, "status": "calendar_expired", "close": None, "name": None,
                "note": "date outside the table's coverage window; no definitive assessment is allowed"}
    if day.weekday() >= 5:
        return {**base, "status": "closed_weekend", "close": None, "name": "weekend"}
    if day in HOLIDAYS:
        return {**base, "status": "closed_holiday", "close": None, "name": HOLIDAYS[day], **_disclosure(day, "a closure")}
    if day in EARLY_CLOSES:
        return {**base, "status": "early_close", "close": EARLY_CLOSE_TIME, "name": EARLY_CLOSES[day],
                **_disclosure(day, "an early close")}
    return {**base, "status": "open", "close": NORMAL_CLOSE, "name": None}


def is_trading_day(info: dict) -> bool:
    return info["status"] in ("open", "early_close")
