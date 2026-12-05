"""Scalar reference pricer (the oracle the vectorized engine must match).

Street-convention (ICMA) yield pricing, per 100 face:

    Dirty(y) = sum_i CF_i / (1 + y/f) ** e_i,   e_i = w + i,  i = 0..n-1
    w        = measure(settle, next) / measure(notional_start, next)
    AI       = C_cur * measure(start, settle) / measure(start, next)
    Clean    = Dirty - AI

Coupon basis "fixed": regular coupons are exactly 100*c/f and a short first
stub pays 100*c/f * measure(start, end) / measure(notional_start, end).
Coupon basis "actual": every coupon is 100*c*year_fraction(start, end).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta

from .bizdays import HolidayCalendar
from .curve import DiscountCurve
from .daycount import DayCount, period_fraction, year_fraction
from .instruments import FixedRateBond
from .schedule import Period, generate_schedule
from .solvers import SolverError, solve_decreasing

YIELD_MIN = -0.5     # -50 %: well inside (-f, inf) for every supported frequency
YIELD_MAX = 5.0      # 500 %
SPREAD_MIN = -0.5
SPREAD_MAX = 5.0
PRICE_TOL = 1e-10    # per 100 face


class PricingError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class CashflowSet:
    bond_id: str
    frequency: int
    settlement: date
    maturity: date                   # final redemption date of THIS scenario (maturity or exercise)
    amounts: tuple[float, ...]       # per 100 face, future cashflows only
    exponents: tuple[float, ...]     # discount periods from settlement (yield basis)
    times: tuple[float, ...]         # ACT/365F years settlement -> payment date (curve basis)
    payment_dates: tuple[date, ...]
    accrued: float
    ex_coupon: bool
    current_period: Period
    factor: float = 1.0              # outstanding / original face at settlement
    principals: tuple[float, ...] = ()  # principal part of each amount (rest is coupon)

    @property
    def years_to_maturity(self) -> float:
        return (self.maturity - self.settlement).days / 365.0


def remaining_schedule(bond: FixedRateBond, settlement: date, cal: HolidayCalendar) -> tuple[Period, ...]:
    """Coupon periods from the one containing ``settlement`` to maturity."""
    if settlement < bond.issue_date:
        raise PricingError(f"{bond.bond_id}: settlement {settlement} before issue {bond.issue_date}")
    if settlement >= bond.maturity_date:
        raise PricingError(f"{bond.bond_id}: settlement {settlement} on/after maturity {bond.maturity_date}")
    return generate_schedule(bond.issue_date, bond.maturity_date, bond.frequency,
                             bond.bdc, cal, bond.eom, from_date=settlement)


def build_cashflows(bond: FixedRateBond, settlement: date, cal: HolidayCalendar, *,
                    workout: date | None = None, workout_price: float | None = None,
                    sched: tuple[Period, ...] | None = None) -> CashflowSet:
    """Future cashflows per 100 original face.

    With ``workout`` (a call/put exercise date), the bond is assumed redeemed on
    that coupon date at ``workout_price`` per 100 of outstanding notional.
    ``sched`` lets callers reuse one ``remaining_schedule`` across all of a
    bond's redemption scenarios instead of regenerating it per scenario.
    """
    if sched is None:
        sched = remaining_schedule(bond, settlement, cal)
    dc = bond.day_count
    k = next(i for i, p in enumerate(sched) if p.accrual_end > settlement)
    cur = sched[k]

    actual = bond.coupon_basis == "actual" and dc is not DayCount.ACT_ACT_ICMA

    def coupon(p: Period) -> float:
        if actual:
            return 100.0 * bond.coupon_rate * year_fraction(dc, p.accrual_start, p.accrual_end)
        if not p.is_stub:
            return bond.coupon_per_period
        return bond.coupon_per_period * period_fraction(dc, p.accrual_start, p.accrual_end,
                                                        p.notional_start, p.accrual_end)

    w = period_fraction(dc, settlement, cur.accrual_end, cur.notional_start, cur.accrual_end)
    amort = dict(bond.amortization)
    c_cur = coupon(cur) * bond.outstanding(cur.accrual_start) / 100.0
    acc_frac = period_fraction(dc, cur.accrual_start, settlement, cur.accrual_start, cur.accrual_end)

    ex = (bond.ex_coupon_days > 0
          and settlement >= cur.accrual_end - timedelta(days=bond.ex_coupon_days))
    if ex:
        accrued = -c_cur * (1.0 - acc_frac)   # buyer is short the rest of this coupon
    else:
        accrued = c_cur * acc_frac

    amounts, exps, times, pays, prin = [], [], [], [], []
    last = len(sched) - 1
    end_date, end_price = bond.maturity_date, bond.redemption
    if workout is not None:
        if workout_price is None or not (math.isfinite(workout_price) and workout_price > 0):
            raise PricingError(f"{bond.bond_id}: invalid exercise price {workout_price}")
        last = next((i for i, p in enumerate(sched) if p.accrual_end == workout), None)
        if last is None or workout <= settlement:
            raise PricingError(f"{bond.bond_id}: exercise date {workout} is not a future coupon date")
        end_date, end_price = workout, workout_price
    amortizing = bool(bond.amortization)
    for j, p in enumerate(sched[k:]):
        out = bond.outstanding(p.accrual_start) if amortizing else 100.0
        amt = coupon(p) * out / 100.0
        if j == 0 and ex:
            amt = 0.0            # coupon goes to the record-date holder; principal still flows
        scheduled = amort.get(p.accrual_end, 0.0)
        principal = scheduled
        if k + j == last:
            principal += (out - scheduled) * end_price / 100.0
        amt += principal
        if amt == 0.0:
            continue
        amounts.append(amt)
        prin.append(principal)
        exps.append(w + j)
        times.append(max(0.0, (p.payment_date - settlement).days / 365.0))
        pays.append(p.payment_date)
        if k + j == last:
            break

    return CashflowSet(bond.bond_id, bond.frequency, settlement, end_date,
                       tuple(amounts), tuple(exps), tuple(times), tuple(pays),
                       accrued, ex, cur, bond.outstanding(settlement) / 100.0, tuple(prin))


def dirty_price(cfs: CashflowSet, y: float) -> float:
    v = 1.0 + y / cfs.frequency
    total = 0.0
    for a, e in zip(cfs.amounts, cfs.exponents):
        total += a * v ** (-e)
    return total


def dirty_price_derivative(cfs: CashflowSet, y: float) -> float:
    f = cfs.frequency
    v = 1.0 + y / f
    total = 0.0
    for a, e in zip(cfs.amounts, cfs.exponents):
        total += -a * e * v ** (-e) / (v * f)
    return total


def clean_price(cfs: CashflowSet, y: float) -> float:
    return dirty_price(cfs, y) - cfs.accrued


def yield_from_dirty(cfs: CashflowSet, dirty: float, x0: float = 0.05) -> float:
    if not dirty > 0:
        raise PricingError(f"{cfs.bond_id}: dirty price must be positive, got {dirty}")
    try:
        return solve_decreasing(lambda y: dirty_price(cfs, y), dirty, YIELD_MIN, YIELD_MAX,
                                dg=lambda y: dirty_price_derivative(cfs, y), x0=x0,
                                ftol=PRICE_TOL)
    except SolverError as exc:
        raise PricingError(f"{cfs.bond_id}: yield outside [{YIELD_MIN:.0%}, {YIELD_MAX:.0%}] ({exc})") from None


def yield_from_clean(cfs: CashflowSet, clean: float) -> float:
    return yield_from_dirty(cfs, clean + cfs.accrued)


@dataclass(frozen=True, slots=True)
class RiskMeasures:
    dirty: float
    macaulay_duration: float   # years
    modified_duration: float   # years
    convexity: float           # years^2
    dv01: float                # price change per 1bp, per 100 face
    yield_elasticity: float    # (dP/P) / (dy/y) = -ModDur * y


def risk_measures(cfs: CashflowSet, y: float) -> RiskMeasures:
    f = cfs.frequency
    v = 1.0 + y / f
    p = s1 = s2 = 0.0
    for a, e in zip(cfs.amounts, cfs.exponents):
        pv = a * v ** (-e)
        p += pv
        s1 += e * pv
        s2 += e * (e + 1.0) * pv
    mac = s1 / (f * p)
    mod = mac / v
    conv = s2 / (f * f * v * v * p)
    return RiskMeasures(p, mac, mod, conv, mod * p * 1e-4, -mod * y)


def curve_dirty_price(cfs: CashflowSet, curve: DiscountCurve, spread: float = 0.0) -> float:
    dfs = curve.df(list(cfs.times))
    total = 0.0
    for a, d, t in zip(cfs.amounts, dfs, cfs.times):
        total += a * float(d) * math.exp(-spread * t)
    return total


def z_spread(cfs: CashflowSet, curve: DiscountCurve, dirty: float) -> float:
    dfs = [float(d) for d in curve.df(list(cfs.times))]

    def g(s: float) -> float:
        total = 0.0
        for a, d, t in zip(cfs.amounts, dfs, cfs.times):
            total += a * d * math.exp(-s * t)
        return total

    def dg(s: float) -> float:
        total = 0.0
        for a, d, t in zip(cfs.amounts, dfs, cfs.times):
            total += -t * a * d * math.exp(-s * t)
        return total

    try:
        return solve_decreasing(g, dirty, SPREAD_MIN, SPREAD_MAX, dg=dg, x0=0.0, ftol=PRICE_TOL)
    except SolverError as exc:
        raise PricingError(f"{cfs.bond_id}: z-spread not solvable ({exc})") from None


def xirr(cfs: CashflowSet, dirty: float) -> float:
    """Annual effective yield on actual (adjusted) payment dates, ACT/365:
    solves sum CF_i * (1 + r) ** -t_i = dirty, t_i = days(settle, pay_i) / 365.
    This is the XIRR measure (Excel XIRR, and the yield SEBI asks issuers to quote)."""
    if not dirty > 0:
        raise PricingError(f"{cfs.bond_id}: dirty price must be positive, got {dirty}")

    def g(r: float) -> float:
        total = 0.0
        for a, t in zip(cfs.amounts, cfs.times):
            total += a * (1.0 + r) ** (-t)
        return total

    def dg(r: float) -> float:
        total = 0.0
        for a, t in zip(cfs.amounts, cfs.times):
            total += -t * a * (1.0 + r) ** (-t - 1.0)
        return total

    try:
        return solve_decreasing(g, dirty, YIELD_MIN, YIELD_MAX, dg=dg, x0=0.05, ftol=PRICE_TOL)
    except SolverError as exc:
        raise PricingError(f"{cfs.bond_id}: XIRR not solvable ({exc})") from None
