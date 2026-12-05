"""Indian corporate-bond features: SEBI-style day count, actual coupons,
amortization, call/put options (yield-to-worst) and XIRR."""
from datetime import date

import numpy as np

import pytest

from bondpricer.bizdays import get_calendar
from bondpricer.daycount import DayCount, contains_feb29, year_fraction
from bondpricer import batch
from bondpricer.engine import price_book
from bondpricer.instruments import FixedRateBond, TermSheetError
from bondpricer.marketdata import parse_market
from bondpricer.pricing import (PricingError, build_cashflows, clean_price, dirty_price,
                                risk_measures, xirr, yield_from_clean)
from conftest import cfs_for, make_bond


# ------------------------------------------------------------ SEBI day count
def test_feb29_detection_uses_accruing_days():
    assert contains_feb29(date(2027, 11, 15), date(2028, 5, 15))
    assert contains_feb29(date(2028, 2, 29), date(2028, 3, 1))       # start day accrues
    assert not contains_feb29(date(2027, 3, 1), date(2028, 2, 29))   # end day does not
    assert not contains_feb29(date(2025, 1, 1), date(2026, 12, 31))


def test_sebi_year_fraction():
    assert year_fraction(DayCount.ACT_ACT_SEBI, date(2027, 11, 15), date(2028, 5, 15)) == 182 / 366
    assert year_fraction(DayCount.ACT_ACT_SEBI, date(2026, 6, 30), date(2026, 12, 31)) == 184 / 365
    assert DayCount.parse("ACT/ACT (SEBI)") is DayCount.ACT_ACT_SEBI


def test_actual_coupon_basis_amounts():
    bond = make_bond(issue_date=date(2025, 6, 30), maturity_date=date(2029, 6, 30), frequency=1,
                     coupon_rate=0.0845, day_count=DayCount.ACT_ACT_SEBI, coupon_basis="actual")
    cfs = cfs_for(bond, date(2026, 12, 7))
    # Periods: 2026-27 (365d), 2027-28 (366d, contains 29 Feb 2028), 2028-29 (365d)
    assert cfs.amounts[0] == pytest.approx(8.45, abs=1e-12)
    assert cfs.amounts[1] == pytest.approx(8.45 * 366 / 366, abs=1e-12)
    assert cfs.amounts[2] == pytest.approx(108.45, abs=1e-12)
    # Accrued: 160 days of the 365-day period at 8.45%
    assert cfs.accrued == pytest.approx(8.45 * 160 / 365, abs=1e-12)


def test_actual_basis_semiannual_coupons_vary_with_days():
    bond = make_bond(issue_date=date(2025, 6, 30), maturity_date=date(2028, 6, 30), frequency=2,
                     eom=True, coupon_rate=0.08, day_count=DayCount.ACT_ACT_SEBI, coupon_basis="actual")
    cfs = cfs_for(bond, date(2026, 7, 1))
    # 30 Jun 26 -> 31 Dec 26 = 184 days ; 31 Dec 26 -> 30 Jun 27 = 181 days
    assert cfs.amounts[0] == pytest.approx(8.0 * 184 / 365, abs=1e-12)
    assert cfs.amounts[1] == pytest.approx(8.0 * 181 / 365, abs=1e-12)
    # Fixed basis on the same bond pays exactly c/f each period
    fixed = cfs_for(make_bond(issue_date=date(2025, 6, 30), maturity_date=date(2028, 6, 30), frequency=2,
                              eom=True, coupon_rate=0.08, day_count=DayCount.ACT_ACT_SEBI), date(2026, 7, 1))
    assert fixed.amounts[0] == fixed.amounts[1] == 4.0


def test_actual_basis_accrued_reaches_full_coupon_continuously():
    bond = make_bond(issue_date=date(2025, 6, 30), maturity_date=date(2028, 6, 30), frequency=1,
                     coupon_rate=0.09, day_count=DayCount.ACT_365F, coupon_basis="actual")
    last_day = cfs_for(bond, date(2026, 6, 29))
    assert last_day.accrued == pytest.approx(9.0 * 364 / 365, abs=1e-12)
    # Dirty price is continuous across the coupon date (no jump beyond one day's carry)
    y = 0.08
    before = dirty_price(last_day, y)
    after = dirty_price(cfs_for(bond, date(2026, 6, 30)), y) + 9.0
    assert after == pytest.approx(before * 1.08 ** (1 / 365), rel=1e-6)


def test_invalid_coupon_basis():
    with pytest.raises(TermSheetError):
        make_bond(coupon_basis="weird")


# ------------------------------------------------------------ amortization
AMORT = ((date(2027, 6, 30), 25.0), (date(2028, 6, 30), 25.0), (date(2029, 6, 30), 25.0))


def _amort_bond(**kw):
    base = dict(issue_date=date(2026, 6, 30), maturity_date=date(2030, 6, 30), frequency=1,
                coupon_rate=0.08, amortization=AMORT)
    base.update(kw)
    return make_bond(**base)


def test_amortizing_cashflows_by_hand():
    cfs = cfs_for(_amort_bond(), date(2026, 6, 30))
    # coupon on outstanding + scheduled principal
    assert cfs.amounts == pytest.approx((8.0 + 25, 6.0 + 25, 4.0 + 25, 2.0 + 25), abs=1e-12)
    assert sum(cfs.amounts) - 20.0 == pytest.approx(100.0)       # all principal returned once
    assert cfs.factor == 1.0


def test_amortizing_par_invariant_prices_at_outstanding():
    # At y = coupon on a coupon date, clean price == outstanding principal (per 100 original)
    for settle, outstanding in [(date(2026, 6, 30), 100.0), (date(2027, 6, 30), 75.0),
                                (date(2028, 6, 30), 50.0), (date(2029, 6, 30), 25.0)]:
        cfs = cfs_for(_amort_bond(), settle)
        assert cfs.factor * 100 == pytest.approx(outstanding)
        assert clean_price(cfs, 0.08) == pytest.approx(outstanding, abs=1e-10)


def test_amortizing_accrued_on_outstanding_and_round_trip():
    cfs = cfs_for(_amort_bond(day_count=DayCount.ACT_365F), date(2027, 12, 30))
    assert cfs.accrued == pytest.approx(8.0 * 0.75 * 0.5, abs=1e-12)   # 183 of 366 days, coupon on the 75 outstanding
    p = clean_price(cfs, 0.091)
    assert yield_from_clean(cfs, p) == pytest.approx(0.091, abs=1e-12)


def test_amortizing_shortens_duration():
    plain = cfs_for(_amort_bond(amortization=()), date(2026, 12, 7))
    amort = cfs_for(_amort_bond(), date(2026, 12, 7))
    assert risk_measures(amort, 0.08).macaulay_duration < risk_measures(plain, 0.08).macaulay_duration


@pytest.mark.parametrize("events", [
    ((date(2027, 5, 30), 25.0),),                          # not a coupon date
    ((date(2028, 6, 30), 25.0), (date(2027, 6, 30), 25.0)),  # not increasing
    ((date(2027, 6, 30), 60.0), (date(2028, 6, 30), 40.0)),  # nothing left for maturity
    ((date(2027, 6, 30), -5.0),),                          # negative
    ((date(2030, 6, 30), 25.0),),                          # on maturity
])
def test_invalid_amortization_rejected(events):
    with pytest.raises(TermSheetError):
        _amort_bond(amortization=events)


def test_amortization_csv_parsing():
    row = dict(bond_id="A", issue_date="2026-06-30", maturity_date="2030-06-30", coupon_pct="8",
               frequency="1", day_count="30/360", amortization="2027-06-30=25;2028-06-30=25")
    assert FixedRateBond.from_mapping(row).amortization == ((date(2027, 6, 30), 25.0), (date(2028, 6, 30), 25.0))
    for bad in ("2027-06-30:25", "2027-06-30=abc", "2027-13-30=25"):
        with pytest.raises(TermSheetError):
            FixedRateBond.from_mapping({**row, "amortization": bad})


# ------------------------------------------------------------ call / put options
SETTLE = date(2026, 12, 7)


def _opt_bond(bond_id="C", **kw):
    base = dict(bond_id=bond_id, issue_date=date(2024, 6, 30), maturity_date=date(2034, 6, 30),
                frequency=1, coupon_rate=0.10, calendar="NONE",
                call_schedule=((date(2028, 6, 30), 101.0), (date(2030, 6, 30), 100.0)))
    base.update(kw)
    return make_bond(**base)


def _market(quotes):
    return parse_market({"valuation_date": SETTLE.isoformat(),
                         "curve": [{"tenor_years": t, "par_yield_pct": 7.0} for t in (1, 2, 5, 10, 20)],
                         "quotes": quotes})[0]


def _settle_zero(b):
    return make_bond(**{**{f: getattr(b, f) for f in b.__dataclass_fields__}, "settlement_days": 0})


def test_workout_cashflows_by_hand():
    b = _opt_bond()
    cfs = build_cashflows(b, SETTLE, get_calendar("NONE"), workout=date(2028, 6, 30), workout_price=101.0)
    assert cfs.amounts == pytest.approx((10.0, 10.0 + 101.0))
    assert cfs.maturity == date(2028, 6, 30)
    with pytest.raises(PricingError):
        build_cashflows(b, SETTLE, get_calendar("NONE"), workout=date(2028, 7, 30), workout_price=100.0)
    with pytest.raises(PricingError):
        build_cashflows(b, SETTLE, get_calendar("NONE"), workout=date(2026, 6, 30), workout_price=100.0)


def test_workout_with_amortization_redeems_remainder_at_call_price():
    b = _opt_bond(amortization=((date(2028, 6, 30), 40.0),))
    cfs = build_cashflows(b, SETTLE, get_calendar("NONE"), workout=date(2028, 6, 30), workout_price=102.0)
    assert cfs.amounts[-1] == pytest.approx(10.0 + 40.0 + 60.0 * 1.02)


@pytest.mark.parametrize("vectorized", [True, False])
def test_premium_callable_yield_to_worst_is_a_call(vectorized):
    b = _settle_zero(_opt_bond())
    res = price_book([b], _market([{"bond_id": "C", "clean_price": 112.0}]), vectorized=vectorized)
    r = res.rows[0]
    assert r["workout_type"] == "call" and r["ytw_pct"] < r["ytm_pct"]
    # YTW is the minimum over all scenarios, recomputed independently
    cal = get_calendar("NONE")
    ys = [yield_from_clean(build_cashflows(b, SETTLE, cal), 112.0)]
    for d, px in b.call_schedule:
        ys.append(yield_from_clean(build_cashflows(b, SETTLE, cal, workout=d, workout_price=px), 112.0))
    assert r["ytw_pct"] == pytest.approx(min(ys) * 100, abs=1e-8)
    assert r["workout_date"] == ["2034-06-30", "2028-06-30", "2030-06-30"][ys.index(min(ys))]


def test_discount_callable_works_out_to_maturity():
    b = _settle_zero(_opt_bond())
    r = price_book([b], _market([{"bond_id": "C", "clean_price": 85.0}])).rows[0]
    assert r["workout_type"] == "maturity" and r["ytw_pct"] == pytest.approx(r["ytm_pct"])


def test_yield_quote_on_callable_prices_to_worst():
    b = _settle_zero(_opt_bond())
    r = price_book([b], _market([{"bond_id": "C", "yield_pct": 6.0}])).rows[0]
    plain = cfs_for(_settle_zero(_opt_bond(call_schedule=())), SETTLE)
    assert r["dirty_price"] < dirty_price(plain, 0.06)           # call caps the price
    assert r["ytw_pct"] == pytest.approx(6.0, abs=1e-8)           # quoted yield is the worst yield


def test_put_gives_investor_a_better_yield_on_a_discount_bond():
    b = _settle_zero(_opt_bond(call_schedule=(), put_schedule=((date(2029, 6, 30), 100.0),)))
    r = price_book([b], _market([{"bond_id": "C", "clean_price": 85.0}])).rows[0]
    assert r["best_put_date"] == "2029-06-30" and r["best_put_yield_pct"] > r["ytm_pct"]
    assert r["workout_type"] == "maturity"


def test_option_free_bond_has_maturity_workout_and_no_put():
    b = _settle_zero(_opt_bond(call_schedule=()))
    r = price_book([b], _market([{"bond_id": "C", "clean_price": 99.0}])).rows[0]
    assert (r["workout_type"], r["best_put_yield_pct"]) == ("maturity", None)
    assert r["ytw_pct"] == r["ytm_pct"]


def test_expired_call_dates_are_ignored():
    b = _settle_zero(_opt_bond(call_schedule=((date(2025, 6, 30), 100.0),)))
    r = price_book([b], _market([{"bond_id": "C", "clean_price": 112.0}])).rows[0]
    assert r["workout_type"] == "maturity"


@pytest.mark.parametrize("sched", [((date(2028, 7, 1), 100.0),), ((date(2028, 6, 30), -1.0),),
                                   ((date(2034, 6, 30), 100.0),)])
def test_invalid_option_schedules_rejected(sched):
    with pytest.raises(TermSheetError):
        _opt_bond(call_schedule=sched)
    with pytest.raises(TermSheetError):
        _opt_bond(call_schedule=(), put_schedule=sched)


# ------------------------------------------------------------ XIRR
def test_xirr_one_year_zero_closed_form():
    b = make_bond(issue_date=date(2026, 1, 1), maturity_date=date(2027, 12, 7), coupon_rate=0.0,
                  frequency=1, calendar="NONE", day_count=DayCount.ACT_365F)
    cfs = cfs_for(b, SETTLE)                       # exactly 365 days to the single payment
    assert cfs.times == (1.0,)
    assert xirr(cfs, 92.0) == pytest.approx(100.0 / 92.0 - 1.0, abs=1e-12)


def test_xirr_reprices_and_tracks_annual_ytm(random_book):
    for _, cfs in random_book[:120]:
        d = dirty_price(cfs, 0.08)
        r = xirr(cfs, d)
        assert sum(a * (1 + r) ** -t for a, t in zip(cfs.amounts, cfs.times)) == pytest.approx(d, abs=1e-9)
    # annual bond, unadjusted dates, settled on a coupon date: XIRR ~ ICMA yield
    # (they differ only through 366-day leap years)
    b = make_bond(issue_date=date(2025, 12, 7), maturity_date=date(2031, 12, 7), frequency=1,
                  calendar="NONE", day_count=DayCount.ACT_ACT_ICMA)
    cfs = cfs_for(b, SETTLE)
    assert abs(xirr(cfs, dirty_price(cfs, 0.08)) - 0.08) < 2e-4


def test_xirr_of_semiannual_bond_is_the_effective_annual_rate():
    b = make_bond(issue_date=date(2026, 6, 7), maturity_date=date(2029, 12, 7), frequency=2,
                  calendar="NONE", day_count=DayCount.ACT_ACT_ICMA)
    cfs = cfs_for(b, SETTLE)
    assert xirr(cfs, dirty_price(cfs, 0.08)) == pytest.approx(1.04 ** 2 - 1, abs=3e-4)


def test_xirr_vector_matches_scalar(random_book):
    flat = batch.FlatBook.from_cashflow_sets([c for _, c in random_book])
    dirty = batch.dirty_from_yield(flat, np.full(flat.n, 0.075))
    xr, conv, _ = batch.xirr(flat, dirty)
    assert conv.all()
    ref = np.array([xirr(c, d) for (_, c), d in zip(random_book, dirty)])
    assert np.max(np.abs(xr - ref)) <= 1e-9


@pytest.mark.parametrize("vectorized", [True, False])
def test_engine_reports_xirr(vectorized):
    b = _settle_zero(_opt_bond(call_schedule=()))
    r = price_book([b], _market([{"bond_id": "C", "clean_price": 101.0}]), vectorized=vectorized).rows[0]
    assert r["xirr_pct"] == pytest.approx(xirr(cfs_for(b, SETTLE), r["dirty_price"]) * 100, abs=1e-8)
