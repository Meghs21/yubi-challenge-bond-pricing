"""Coupon schedule generation.

Dates are generated *backward from maturity*, each one computed directly from
the maturity anchor (``maturity - k * step``) rather than iteratively, so there
is no day-of-month drift (31 -> 30 -> 28 ...).  Any irregularity becomes a short
first stub.  Accrual dates stay unadjusted (bond market convention); payment
dates are adjusted with the bond's business-day convention.
"""
from __future__ import annotations

from datetime import date
from typing import NamedTuple

from .bizdays import BusinessDayConvention, HolidayCalendar

VALID_FREQUENCIES = (1, 2, 4, 12)


_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def days_in_month(y: int, m: int) -> int:
    if m == 2 and y % 4 == 0 and (y % 100 != 0 or y % 400 == 0):
        return 29
    return _DAYS[m - 1]


def is_month_end(d: date) -> bool:
    return d.day == days_in_month(d.year, d.month)


def add_months(d: date, months: int, eom: bool = False) -> date:
    y, m0 = divmod(d.year * 12 + (d.month - 1) + months, 12)
    last = days_in_month(y, m0 + 1)
    if eom and is_month_end(d):
        return date(y, m0 + 1, last)
    return date(y, m0 + 1, min(d.day, last))


def is_coupon_date(d: date, maturity: date, frequency: int, eom: bool) -> bool:
    """True if ``d`` is an (unadjusted) coupon date strictly before maturity."""
    step = 12 // frequency
    months = (maturity.year - d.year) * 12 + (maturity.month - d.month)
    if months <= 0 or months % step:
        return False
    return add_months(maturity, -months, eom and is_month_end(maturity)) == d


class Period(NamedTuple):
    accrual_start: date      # unadjusted
    accrual_end: date        # unadjusted
    payment_date: date       # adjusted
    notional_start: date     # start of the regular period ending at accrual_end
    is_stub: bool


def generate_schedule(issue: date, maturity: date, frequency: int,
                      bdc: BusinessDayConvention, cal: HolidayCalendar,
                      eom: bool = True, from_date: date | None = None) -> tuple[Period, ...]:
    """Coupon periods of the bond.

    If ``from_date`` is given, only periods ending after it are returned (the
    first one is the period containing ``from_date``).  Generation runs backward
    from maturity, so this makes cost O(remaining coupons) instead of
    O(all coupons since issue) - the dominant cost for seasoned monthly paper.
    """
    if frequency not in VALID_FREQUENCIES:
        raise ValueError(f"frequency must be one of {VALID_FREQUENCIES}, got {frequency}")
    if maturity <= issue:
        raise ValueError("maturity must be after issue date")
    step = 12 // frequency
    eom = eom and is_month_end(maturity)

    ends = [maturity]
    k = 1
    while True:
        d = add_months(maturity, -k * step, eom)
        if d <= issue:
            first_start = issue
            break
        if from_date is not None and d <= from_date:
            first_start = d          # regular period boundary: no stub
            break
        ends.append(d)
        k += 1
    ends.reverse()  # ascending coupon dates, last == maturity

    periods = []
    starts = [first_start] + ends[:-1]
    n = len(ends)
    for i, (start, end) in enumerate(zip(starts, ends)):
        notional = start if i else add_months(maturity, -n * step, eom)
        periods.append(Period(
            accrual_start=start,
            accrual_end=end,
            payment_date=cal.adjust(end, bdc),
            notional_start=notional,
            is_stub=(notional != start),
        ))
    return tuple(periods)
