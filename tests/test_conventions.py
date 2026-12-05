"""Unit tests: day counts, calendars, schedules."""
from datetime import date, timedelta

import random

import pytest

from bondpricer.bizdays import BusinessDayConvention as BDC, get_calendar
from bondpricer.daycount import DayCount, measure, period_fraction, year_fraction
from bondpricer.schedule import add_months, generate_schedule


# ------------------------------------------------------------------ day counts
def test_act_act_isda_example_across_leap_year():
    # ISDA 2006 example: 1 Nov 2003 -> 1 May 2004 = 61/365 + 121/366
    yf = year_fraction(DayCount.ACT_ACT_ISDA, date(2003, 11, 1), date(2004, 5, 1))
    assert yf == pytest.approx(61 / 365 + 121 / 366, abs=1e-15)


def test_act_act_icma_regular_period_is_exactly_one_over_freq():
    s, e = date(2003, 11, 1), date(2004, 5, 1)
    assert year_fraction(DayCount.ACT_ACT_ICMA, s, e, s, e, 2) == 0.5


@pytest.mark.parametrize("d1,d2,dc,days", [
    (date(2007, 1, 31), date(2007, 2, 28), DayCount.THIRTY_360, 28),
    (date(2007, 1, 30), date(2007, 3, 31), DayCount.THIRTY_360, 60),   # D2=31 & D1>=30 -> 30
    (date(2007, 2, 28), date(2007, 3, 31), DayCount.THIRTY_360, 33),   # D1<30 keeps D2=31
    (date(2007, 2, 28), date(2007, 3, 31), DayCount.THIRTY_E_360, 32), # Eurobond: always 31->30
    (date(2007, 8, 31), date(2008, 2, 29), DayCount.THIRTY_E_360, 179),
])
def test_thirty_360_family(d1, d2, dc, days):
    assert measure(dc, d1, d2) == days
    assert year_fraction(dc, d1, d2) == pytest.approx(days / 360)


@pytest.mark.parametrize("dc", list(DayCount))
def test_antisymmetry_and_zero_length(dc):
    a, b = date(2024, 2, 29), date(2027, 8, 31)
    assert measure(dc, a, a) == 0
    if dc is not DayCount.ACT_ACT_ICMA:
        assert year_fraction(dc, b, a) == pytest.approx(-year_fraction(dc, a, b))


@pytest.mark.parametrize("dc", list(DayCount))
def test_regular_period_fraction_is_one(dc):
    s, e = date(2025, 8, 31), date(2026, 2, 28)
    assert period_fraction(dc, s, e, s, e) == 1.0


def test_daycount_aliases_and_rejection():
    assert DayCount.parse("act/365 fixed") is DayCount.ACT_365F
    assert DayCount.parse("30E/360") is DayCount.THIRTY_E_360
    assert DayCount.parse("Bond Basis") is DayCount.THIRTY_360
    with pytest.raises(ValueError):
        DayCount.parse("ACT/999")
    with pytest.raises(ValueError):
        year_fraction(DayCount.ACT_ACT_ICMA, date(2024, 1, 1), date(2024, 6, 1))


# ------------------------------------------------------------------ calendars
def test_business_day_conventions():
    cal = get_calendar("WEEKENDS")
    sat = date(2026, 1, 31)  # Saturday, month end
    assert cal.adjust(sat, BDC.FOLLOWING) == date(2026, 2, 2)
    assert cal.adjust(sat, BDC.MODIFIED_FOLLOWING) == date(2026, 1, 30)
    assert cal.adjust(sat, BDC.PRECEDING) == date(2026, 1, 30)
    assert cal.adjust(date(2026, 2, 1), BDC.MODIFIED_PRECEDING) == date(2026, 2, 2)
    assert cal.adjust(sat, BDC.UNADJUSTED) == sat


def test_fixed_and_explicit_holidays_and_settlement_lag():
    cal = get_calendar("IN", [date(2027, 1, 27)])
    # Mon 25 Jan 2027 T+1 skips Republic Day (26th, rule-based) and the explicit 27th.
    assert cal.add_business_days(date(2027, 1, 25), 1) == date(2027, 1, 28)
    # T+0 on a Saturday rolls to Monday
    assert cal.add_business_days(date(2026, 12, 5), 0) == date(2026, 12, 7)
    with pytest.raises(ValueError):
        cal.add_business_days(date(2026, 12, 5), -1)
    with pytest.raises(ValueError):
        get_calendar("MARS")


# ------------------------------------------------------------------ schedules
def test_add_months_eom_and_clamping():
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert add_months(date(2024, 2, 29), 6, eom=True) == date(2024, 8, 31)
    assert add_months(date(2024, 2, 29), 6, eom=False) == date(2024, 8, 29)
    assert add_months(date(2024, 1, 15), -13) == date(2022, 12, 15)


def test_regular_schedule():
    cal = get_calendar("NONE")
    s = generate_schedule(date(2020, 1, 15), date(2025, 1, 15), 2, BDC.UNADJUSTED, cal, False)
    assert len(s) == 10 and not any(p.is_stub for p in s)
    assert all(a.accrual_end == b.accrual_start for a, b in zip(s, s[1:]))
    assert s[0].accrual_start == date(2020, 1, 15) and s[-1].accrual_end == date(2025, 1, 15)


def test_short_first_stub():
    cal = get_calendar("NONE")
    s = generate_schedule(date(2025, 2, 10), date(2032, 5, 15), 2, BDC.UNADJUSTED, cal, False)
    assert s[0].is_stub and not any(p.is_stub for p in s[1:])
    assert s[0].accrual_end == date(2025, 5, 15) and s[0].notional_start == date(2024, 11, 15)


def test_no_day_of_month_drift_without_eom():
    cal = get_calendar("NONE")
    s = generate_schedule(date(2027, 8, 31), date(2030, 8, 31), 2, BDC.UNADJUSTED, cal, False)
    ends = [p.accrual_end for p in s]
    assert date(2030, 2, 28) in ends and date(2029, 8, 31) in ends


def test_eom_rule_keeps_month_ends():
    cal = get_calendar("NONE")
    s = generate_schedule(date(2024, 2, 29), date(2027, 2, 28), 4, BDC.UNADJUSTED, cal, True)
    assert all(p.accrual_end.day == {2: 28, 5: 31, 8: 31, 11: 30}[p.accrual_end.month] for p in s)


def test_payment_dates_adjusted_accrual_dates_not():
    cal = get_calendar("WEEKENDS")
    s = generate_schedule(date(2025, 1, 31), date(2027, 1, 31), 2, BDC.MODIFIED_FOLLOWING, cal, True)
    p = next(p for p in s if p.accrual_end == date(2026, 1, 31))   # Saturday
    assert p.payment_date == date(2026, 1, 30)


@pytest.mark.parametrize("freq", [0, 3, 6, 24])
def test_invalid_frequency(freq):
    with pytest.raises(ValueError):
        generate_schedule(date(2020, 1, 1), date(2025, 1, 1), freq, BDC.UNADJUSTED, get_calendar("NONE"))


def test_truncated_schedule_equals_tail_of_full_schedule():
    rng = random.Random(3)
    cal = get_calendar("IN")
    for _ in range(300):
        issue = date(2000, 1, 1) + timedelta(days=rng.randint(0, 9000))
        mat = issue + timedelta(days=rng.randint(40, 15000))
        freq, eom = rng.choice([1, 2, 4, 12]), rng.random() < 0.5
        cut = issue + timedelta(days=rng.randint(0, (mat - issue).days - 1))
        full = generate_schedule(issue, mat, freq, BDC.MODIFIED_FOLLOWING, cal, eom)
        tail = generate_schedule(issue, mat, freq, BDC.MODIFIED_FOLLOWING, cal, eom, from_date=cut)
        assert tail == tuple(p for p in full if p.accrual_end > cut)
