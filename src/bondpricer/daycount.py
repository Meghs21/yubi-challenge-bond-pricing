"""Day-count conventions.

Every convention exposes two primitives:

* ``year_fraction(dc, d1, d2)`` - the accrual year fraction between two dates.
* ``measure(dc, d1, d2)`` - the numerator the convention uses when a *ratio* of
  two intervals is needed (accrued-interest fraction, fractional discount
  period).  For ACT/ACT-ICMA that is actual days; for the 30/360 family it is
  30/360 days; for ACT/ACT-ISDA it is the ISDA year fraction.

Pricing code only ever uses ``period_fraction`` (a ratio of two measures), so a
regular coupon period always has fraction exactly 1.0 under every convention.
"""
from __future__ import annotations

import re
from datetime import date
from enum import Enum


def is_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


class DayCount(str, Enum):
    ACT_365F = "ACT/365F"
    ACT_360 = "ACT/360"
    THIRTY_360 = "30/360"          # ISDA 30/360 "bond basis"
    THIRTY_E_360 = "30E/360"       # Eurobond basis
    ACT_ACT_ISDA = "ACT/ACT-ISDA"
    ACT_ACT_ICMA = "ACT/ACT-ICMA"
    # Indian listed corporate debt (SEBI uniform day-count convention, as I read it):
    # actual days / 365, or / 366 when the interest period contains 29 February.
    ACT_ACT_SEBI = "ACT/ACT-SEBI"

    @classmethod
    def parse(cls, raw: str) -> "DayCount":
        key = re.sub(r"[^0-9A-Z]", "", str(raw).upper())
        try:
            return _ALIASES[key]
        except KeyError:
            raise ValueError(f"unknown day-count convention: {raw!r}") from None


_ALIASES = {
    "ACT365F": DayCount.ACT_365F,
    "ACT365FIXED": DayCount.ACT_365F,
    "ACT365": DayCount.ACT_365F,
    "ACTUAL365FIXED": DayCount.ACT_365F,
    "ACT360": DayCount.ACT_360,
    "ACTUAL360": DayCount.ACT_360,
    "30360": DayCount.THIRTY_360,
    "30360ISDA": DayCount.THIRTY_360,
    "BONDBASIS": DayCount.THIRTY_360,
    "30E360": DayCount.THIRTY_E_360,
    "EUROBONDBASIS": DayCount.THIRTY_E_360,
    "ACTACTISDA": DayCount.ACT_ACT_ISDA,
    "ACTACTICMA": DayCount.ACT_ACT_ICMA,
    "ACTACTISMA": DayCount.ACT_ACT_ICMA,
    "ACTACT": DayCount.ACT_ACT_ICMA,
    "ACTACTSEBI": DayCount.ACT_ACT_SEBI,
    "SEBI": DayCount.ACT_ACT_SEBI,  # bond-market default meaning of ACT/ACT
}


def _thirty_360_days(d1: date, d2: date, european: bool) -> int:
    day1, day2 = d1.day, d2.day
    if european:
        day1 = min(day1, 30)
        day2 = min(day2, 30)
    else:
        if day1 == 31:
            day1 = 30
        if day2 == 31 and day1 >= 30:
            day2 = 30
    return 360 * (d2.year - d1.year) + 30 * (d2.month - d1.month) + (day2 - day1)


def _act_act_isda(d1: date, d2: date) -> float:
    if d1.year == d2.year:
        return (d2 - d1).days / (366.0 if is_leap(d1.year) else 365.0)
    first = (date(d1.year + 1, 1, 1) - d1).days / (366.0 if is_leap(d1.year) else 365.0)
    last = (d2 - date(d2.year, 1, 1)).days / (366.0 if is_leap(d2.year) else 365.0)
    return first + (d2.year - d1.year - 1) + last


def contains_feb29(d1: date, d2: date) -> bool:
    """True if some 29 February x satisfies d1 <= x < d2 (the days that accrue)."""
    for y in range(d1.year, d2.year + 1):
        if is_leap(y) and d1 <= date(y, 2, 29) < d2:
            return True
    return False


def year_fraction(dc: DayCount, d1: date, d2: date,
                  ref_start: date | None = None, ref_end: date | None = None,
                  frequency: int | None = None) -> float:
    """Accrual year fraction from ``d1`` to ``d2`` (negative if d2 < d1).

    ACT/ACT-ICMA needs the reference (regular) coupon period and frequency.
    """
    if d2 < d1:
        return -year_fraction(dc, d2, d1, ref_start, ref_end, frequency)
    if dc is DayCount.ACT_365F:
        return (d2 - d1).days / 365.0
    if dc is DayCount.ACT_360:
        return (d2 - d1).days / 360.0
    if dc is DayCount.THIRTY_360:
        return _thirty_360_days(d1, d2, european=False) / 360.0
    if dc is DayCount.THIRTY_E_360:
        return _thirty_360_days(d1, d2, european=True) / 360.0
    if dc is DayCount.ACT_ACT_ISDA:
        return _act_act_isda(d1, d2)
    if dc is DayCount.ACT_ACT_SEBI:
        return (d2 - d1).days / (366.0 if contains_feb29(d1, d2) else 365.0)
    if dc is DayCount.ACT_ACT_ICMA:
        if ref_start is None or ref_end is None or not frequency:
            raise ValueError("ACT/ACT-ICMA requires a reference period and frequency")
        return (d2 - d1).days / (frequency * (ref_end - ref_start).days)
    raise ValueError(f"unsupported day count {dc}")  # pragma: no cover


def measure(dc: DayCount, d1: date, d2: date) -> float:
    """Convention-specific length of [d1, d2] used for ratios of intervals."""
    if dc in (DayCount.ACT_365F, DayCount.ACT_360, DayCount.ACT_ACT_ICMA, DayCount.ACT_ACT_SEBI):
        return float((d2 - d1).days)
    if dc is DayCount.THIRTY_360:
        return float(_thirty_360_days(d1, d2, european=False))
    if dc is DayCount.THIRTY_E_360:
        return float(_thirty_360_days(d1, d2, european=True))
    if dc is DayCount.ACT_ACT_ISDA:
        return _act_act_isda(d1, d2) if d2 >= d1 else -_act_act_isda(d2, d1)
    raise ValueError(f"unsupported day count {dc}")  # pragma: no cover


def period_fraction(dc: DayCount, a: date, b: date, ref_a: date, ref_b: date) -> float:
    """measure(a, b) / measure(ref_a, ref_b)."""
    denom = measure(dc, ref_a, ref_b)
    if denom <= 0:
        raise ValueError(f"degenerate reference period {ref_a}..{ref_b} under {dc.value}")
    return measure(dc, a, b) / denom
