"""Invariants of the scalar reference pricer."""
import random
from datetime import date
from decimal import Decimal, getcontext

import pytest

from bondpricer.daycount import DayCount
from bondpricer.instruments import FixedRateBond, TermSheetError
from bondpricer.pricing import (PricingError, clean_price, dirty_price, risk_measures,
                                yield_from_clean, yield_from_dirty)
from conftest import cfs_for, make_bond


@pytest.mark.parametrize("dc", list(DayCount))
@pytest.mark.parametrize("freq", [1, 2, 4, 12])
def test_par_bond_on_coupon_date_prices_at_par(dc, freq):
    bond = make_bond(day_count=dc, frequency=freq, coupon_rate=0.0725)
    cfs = cfs_for(bond, date(2025, 1, 15))
    assert cfs.accrued == 0.0
    assert clean_price(cfs, 0.0725) == pytest.approx(100.0, abs=1e-10)


def test_zero_coupon_closed_form():
    bond = make_bond(coupon_rate=0.0, frequency=2, day_count=DayCount.ACT_365F)
    cfs = cfs_for(bond, date(2026, 12, 7))
    (e,) = cfs.exponents
    assert cfs.amounts == (100.0,)
    assert dirty_price(cfs, 0.06) == pytest.approx(100.0 / 1.03 ** e, rel=1e-15)


def test_accrued_interest_30_360_by_hand():
    cfs = cfs_for(make_bond(), date(2026, 12, 7))  # last coupon 15 Jul 2026
    # 30/360: 15 Jul -> 7 Dec = 142 days of 180 ; coupon 3.5
    assert cfs.accrued == pytest.approx(3.5 * 142 / 180, abs=1e-14)
    assert cfs.exponents[0] == pytest.approx(38 / 180, abs=1e-14)


def test_accrued_is_linear_and_resets_on_coupon_date():
    bond = make_bond(day_count=DayCount.ACT_ACT_ICMA)
    ai = [cfs_for(bond, date(2026, 7, 15).replace(day=15 + k)).accrued for k in range(0, 10)]
    steps = {round(b - a, 12) for a, b in zip(ai, ai[1:])}
    assert len(steps) == 1 and ai[0] == 0.0


def test_dirty_equals_clean_plus_accrued(random_book):
    for _, cfs in random_book:
        assert dirty_price(cfs, 0.07) == pytest.approx(clean_price(cfs, 0.07) + cfs.accrued, abs=1e-12)


def test_ex_coupon_negative_accrued_and_coupon_dropped():
    bond = make_bond(ex_coupon_days=15)
    cum = cfs_for(make_bond(), date(2026, 1, 7))
    ex = cfs_for(bond, date(2026, 1, 7))   # within 15 days of 15 Jan
    assert ex.ex_coupon and ex.accrued < 0
    assert ex.accrued == pytest.approx(-3.5 * 8 / 180, abs=1e-14)
    assert len(ex.amounts) == len(cum.amounts) - 1
    # Dirty price drops by the PV of the coupon the buyer no longer receives
    assert dirty_price(cum, 0.07) - dirty_price(ex, 0.07) == pytest.approx(3.5 / 1.035 ** cum.exponents[0], abs=1e-10)


def test_price_yield_round_trip_out_of_sample(random_book):
    rng = random.Random(99)
    worst = 0.0
    for _, cfs in random_book:
        y = rng.uniform(-0.01, 0.25)
        p = clean_price(cfs, y)
        y2 = yield_from_clean(cfs, p)
        worst = max(worst, abs(clean_price(cfs, y2) - p))
    assert worst <= 1e-10


def test_price_strictly_decreasing_and_convex(random_book):
    ys = [-0.02 + 0.01 * k for k in range(30)]
    for _, cfs in random_book[:100]:
        ps = [dirty_price(cfs, y) for y in ys]
        assert all(a > b for a, b in zip(ps, ps[1:]))
        assert all(ps[i - 1] + ps[i + 1] - 2 * ps[i] >= -1e-9 for i in range(1, len(ps) - 1))


def test_risk_matches_finite_differences(random_book):
    h = 1e-5
    for _, cfs in random_book[:150]:
        y = 0.065
        r = risk_measures(cfs, y)
        p, up, dn = dirty_price(cfs, y), dirty_price(cfs, y + h), dirty_price(cfs, y - h)
        assert r.modified_duration == pytest.approx((dn - up) / (2 * h * p), rel=1e-6, abs=1e-8)
        assert r.convexity == pytest.approx((up + dn - 2 * p) / (h * h * p), rel=1e-4, abs=1e-4)
        assert r.dv01 == pytest.approx(r.modified_duration * p * 1e-4)
        assert r.macaulay_duration <= cfs.exponents[-1] / cfs.frequency + 1e-12
        assert r.yield_elasticity == pytest.approx(-r.modified_duration * y)


def test_high_precision_parity_with_decimal_oracle(random_book):
    getcontext().prec = 50
    for _, cfs in random_book[:60]:
        y = Decimal("0.0725")
        v = 1 + y / cfs.frequency
        exact = sum(Decimal(a) * (-(Decimal(e)) * v.ln()).exp() for a, e in zip(cfs.amounts, cfs.exponents))
        assert abs(Decimal(dirty_price(cfs, 0.0725)) - exact) < Decimal("1e-10")


def test_negative_yields_supported():
    cfs = cfs_for(make_bond(coupon_rate=0.005), date(2026, 12, 7))
    y = yield_from_clean(cfs, 110.0)
    assert y < 0 and clean_price(cfs, y) == pytest.approx(110.0, abs=1e-10)


@pytest.mark.parametrize("settle", [date(2030, 1, 15), date(2031, 1, 1), date(2019, 12, 31)])
def test_settlement_outside_life_rejected(settle):
    with pytest.raises(PricingError):
        cfs_for(make_bond(), settle)


def test_near_maturity_extreme_price_rejected_not_crashed():
    cfs = cfs_for(make_bond(), date(2030, 1, 14))
    assert len(cfs.amounts) == 1
    with pytest.raises(PricingError):
        yield_from_clean(cfs, 90.0)       # implied yield ~ thousands of %
    assert yield_from_clean(cfs, 99.99) > 0


@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan")])
def test_non_positive_price_rejected(bad):
    cfs = cfs_for(make_bond(), date(2026, 12, 7))
    with pytest.raises(PricingError):
        yield_from_dirty(cfs, bad)


@pytest.mark.parametrize("kw", [
    dict(coupon_rate=-0.01), dict(coupon_rate=float("nan")), dict(frequency=3),
    dict(maturity_date=date(2019, 1, 1)), dict(redemption=0.0), dict(bond_id=" "),
    dict(settlement_days=-1), dict(ex_coupon_days=200),
])
def test_invalid_term_sheets_rejected(kw):
    with pytest.raises(TermSheetError):
        make_bond(**kw)


def test_term_sheet_parsing_rejects_garbage():
    good = dict(bond_id="X", issue_date="2020-01-01", maturity_date="2030-01-01", coupon_pct="7",
                frequency="2", day_count="30/360")
    assert FixedRateBond.from_mapping(good).coupon_rate == pytest.approx(0.07)
    for k, v in [("frequency", "2.5"), ("issue_date", "2026-02-30"), ("coupon_pct", "abc"),
                 ("day_count", "ACT/999")]:
        with pytest.raises(TermSheetError):
            FixedRateBond.from_mapping({**good, k: v})
    with pytest.raises(TermSheetError):
        FixedRateBond.from_mapping({k: v for k, v in good.items() if k != "coupon_pct"})
