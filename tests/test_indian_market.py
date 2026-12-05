"""Indian corporate-bond features: SEBI-style day count, actual coupons,
amortization, call/put options (yield-to-worst) and XIRR."""
from datetime import date

import pytest

from bondpricer.daycount import DayCount, contains_feb29, year_fraction
from bondpricer.pricing import clean_price, dirty_price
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
    from bondpricer.instruments import TermSheetError
    with pytest.raises(TermSheetError):
        make_bond(coupon_basis="weird")
