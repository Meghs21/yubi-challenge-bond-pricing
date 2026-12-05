import random
from datetime import date

import pytest

from bondpricer.bizdays import BusinessDayConvention, get_calendar
from bondpricer.daycount import DayCount
from bondpricer.instruments import FixedRateBond
from bondpricer.pricing import build_cashflows
from bondpricer.synth import _random_bond

VAL = date(2026, 12, 4)


def make_bond(**kw) -> FixedRateBond:
    base = dict(bond_id="T", issue_date=date(2020, 1, 15), maturity_date=date(2030, 1, 15),
                coupon_rate=0.07, frequency=2, day_count=DayCount.THIRTY_360,
                bdc=BusinessDayConvention.UNADJUSTED, calendar="NONE", eom=False)
    base.update(kw)
    return FixedRateBond(**base)


def cfs_for(bond: FixedRateBond, settle: date):
    return build_cashflows(bond, settle, get_calendar(bond.calendar))


def random_cashflow_sets(n: int, seed: int):
    """Seeded random (bond, cashflow set) pairs covering every convention."""
    rng = random.Random(seed)
    out = []
    i = 0
    while len(out) < n:
        row = _random_bond(rng, i, VAL)
        i += 1
        bond = FixedRateBond.from_mapping({k: str(v) for k, v in row.items()})
        cal = get_calendar(bond.calendar)
        settle = cal.add_business_days(VAL, bond.settlement_days)
        if settle >= bond.maturity_date:
            continue
        out.append((bond, build_cashflows(bond, settle, cal)))
    return out


@pytest.fixture(scope="session")
def random_book():
    return random_cashflow_sets(400, seed=1234)
