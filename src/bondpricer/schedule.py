"""Coupon schedule generation.

Dates are generated *backward from maturity*, each one computed directly from
the maturity anchor (``maturity - k * step``) rather than iteratively, so there
is no day-of-month drift (31 -> 30 -> 28 ...).  Any irregularity becomes a short
first stub.  Accrual dates stay unadjusted (bond market convention); payment
dates are adjusted with the bond's business-day convention.
"""
from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import date

from .bizdays import BusinessDayConvention, HolidayCalendar

VALID_FREQUENCIES = (1, 2, 4, 12)


def is_month_end(d: date) -> bool:
    return d.day == monthrange(d.year, d.month)[1]


def add_months(d: date, months: int, eom: bool = False) -> date:
    total = d.year * 12 + (d.month - 1) + months
    y, m0 = divmod(total, 12)
    last = monthrange(y, m0 + 1)[1]
    if eom and is_month_end(d):
        return date(y, m0 + 1, last)
    return date(y, m0 + 1, min(d.day, last))


@dataclass(frozen=True, slots=True)
class Period:
    accrual_start: date      # unadjusted
    accrual_end: date        # unadjusted
    payment_date: date       # adjusted
    notional_start: date     # start of the regular period ending at accrual_end
    is_stub: bool


def generate_schedule(issue: date, maturity: date, frequency: int,
                      bdc: BusinessDayConvention, cal: HolidayCalendar,
                      eom: bool = True) -> tuple[Period, ...]:
    if frequency not in VALID_FREQUENCIES:
        raise ValueError(f"frequency must be one of {VALID_FREQUENCIES}, got {frequency}")
    if maturity <= issue:
        raise ValueError("maturity must be after issue date")
    step = 12 // frequency

    ends = [maturity]
    k = 1
    while True:
        d = add_months(maturity, -k * step, eom)
        if d <= issue:
            break
        ends.append(d)
        k += 1
    ends.reverse()  # ascending coupon dates, last == maturity

    periods = []
    starts = [issue] + ends[:-1]
    n = len(ends)
    for i, (start, end) in enumerate(zip(starts, ends)):
        notional = add_months(maturity, -(n - i) * step, eom)
        periods.append(Period(
            accrual_start=start,
            accrual_end=end,
            payment_date=cal.adjust(end, bdc),
            notional_start=notional,
            is_stub=(notional != start),
        ))
    return tuple(periods)
