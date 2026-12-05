"""Batch pricing engine: term sheets + market data -> pricing report.

Pipeline (each stage isolates failures per bond):

  validate term sheets -> bootstrap curve -> settlement (T+n on bond calendar)
  -> redemption scenarios (maturity + every future call/put date)
  -> solve all scenario yields in ONE vectorized pass -> yield-to-worst
  -> risk (to the workout date) -> curve fair value -> z-spread
  -> benchmark spread -> auction clearing & demand elasticity

Embedded options are handled as *scenarios*: each exercise date is just
another cashflow set (truncated at that date, redeemed at the exercise
price), so a callable bond adds rows to the flat arrays instead of a Python
loop. Yield-to-worst = min over {maturity, calls}; the best put yield =
max over puts (the investor exercises when it pays).

Accounting invariant: every quote ends up in exactly one of ``rows`` (priced)
or ``errors`` (rejected with a reason).
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from datetime import date

import numpy as np

from . import batch
from .bizdays import HolidayCalendar, get_calendar
from .curve import DiscountCurve
from .elasticity import DemandError, clear_auction, demand_schedule, fit_demand
from .instruments import FixedRateBond, TermSheetError
from .marketdata import MarketData, Quote
from .pricing import (CashflowSet, PricingError, build_cashflows, curve_dirty_price,
                      remaining_schedule,
                      dirty_price, risk_measures, xirr, yield_from_dirty, z_spread)

MATURITY, CALL, PUT = "maturity", "call", "put"
RISK_KEYS = ("macaulay_duration", "modified_duration", "convexity", "dv01", "yield_elasticity")


@dataclass
class EngineResult:
    rows: list[dict]
    errors: list[dict]
    auctions: list[dict]
    curve: DiscountCurve
    timings_ms: dict[str, float] = field(default_factory=dict)
    n_quotes: int = 0  # quotes that reached the engine (each -> one row or one error)
    # for presentation layers: term sheet + maturity-scenario cashflows of each priced bond
    bonds: dict[str, FixedRateBond] = field(default_factory=dict)
    cashflows: dict[str, CashflowSet] = field(default_factory=dict)
    valuation_date: date | None = None


@dataclass(frozen=True)
class Scenario:
    work: int            # index into the work list (one per priced bond)
    kind: str            # maturity | call | put
    date: date
    cfs: CashflowSet


class _Timer:
    def __init__(self) -> None:
        self.out: dict[str, float] = {}

    def lap(self, name: str, t0: float) -> float:
        now = time.perf_counter()
        self.out[name] = round((now - t0) * 1e3, 3)
        return now


def _err(bond_id: str, stage: str, msg: str) -> dict:
    return {"bond_id": bond_id, "stage": stage, "error": msg}


def price_book(bonds: list[FixedRateBond], market: MarketData, *,
               vectorized: bool = True, upstream_errors: list[dict] | None = None) -> EngineResult:
    timer = _Timer()
    t0 = time.perf_counter()
    errors: list[dict] = list(upstream_errors or [])

    by_id: dict[str, FixedRateBond] = {}
    for b in bonds:
        if b.bond_id in by_id:
            errors.append(_err(b.bond_id, "term_sheet", "duplicate bond_id (first definition kept)"))
        else:
            by_id[b.bond_id] = b

    curve = DiscountCurve.bootstrap(market.curve_instruments)
    t0 = timer.lap("curve_bootstrap", t0)

    calendars: dict[str, HolidayCalendar] = {}

    def cal_for(name: str) -> HolidayCalendar:
        if name not in calendars:
            calendars[name] = get_calendar(name, market.holidays.get(name, ()))
        return calendars[name]

    # ---- stage 1: cashflow scenarios (per-bond, failure-isolated)
    seen_quotes: set[str] = set()
    work: list[tuple[Quote, FixedRateBond, CashflowSet]] = []
    extra: list[Scenario] = []
    for q in sorted(market.quotes, key=lambda q: q.bond_id):
        if q.bond_id in seen_quotes:
            errors.append(_err(q.bond_id, "quote", "duplicate quote (first kept)"))
            continue
        seen_quotes.add(q.bond_id)
        bond = by_id.get(q.bond_id)
        if bond is None:
            errors.append(_err(q.bond_id, "quote", "no valid term sheet for this bond_id"))
            continue
        try:
            cal = cal_for(bond.calendar)
            settle = cal.add_business_days(market.valuation_date, bond.settlement_days)
            periods = remaining_schedule(bond, settle, cal)      # generated once per bond
            cfs = build_cashflows(bond, settle, cal, sched=periods)
        except (PricingError, TermSheetError, ValueError) as exc:
            errors.append(_err(q.bond_id, "cashflows", str(exc)))
            continue
        i = len(work)
        work.append((q, bond, cfs))
        for kind, options in ((CALL, bond.call_schedule), (PUT, bond.put_schedule)):
            for d, px in options:
                if d > settle:
                    extra.append(Scenario(i, kind, d, build_cashflows(
                        bond, settle, cal, workout=d, workout_price=px, sched=periods)))
    # base (maturity) scenario of work item i is scenario i; option scenarios follow
    scen = [Scenario(i, MATURITY, w[2].maturity, w[2]) for i, w in enumerate(work)] + extra
    t0 = timer.lap("schedules_cashflows", t0)

    # ---- stage 2: price <-> yield for every scenario, risk, curve analytics
    solve = _solve_vectorized if vectorized else _solve_scalar
    res = solve(work, scen, curve, timer)
    t0 = time.perf_counter()
    rows = _assemble(work, scen, res, curve, errors)
    t0 = timer.lap("report_rows", t0)

    # ---- stage 3: auctions / demand elasticity
    auctions = []
    for book in sorted(market.auctions, key=lambda a: a.bond_id):
        auctions.append(_auction_report(book))
    timer.lap("auctions", t0)

    priced = {r["bond_id"] for r in rows}
    return EngineResult(rows, errors, auctions, curve, timer.out, len(market.quotes),
                        bonds={w[1].bond_id: w[1] for w in work if w[1].bond_id in priced},
                        cashflows={w[1].bond_id: w[2] for w in work if w[1].bond_id in priced},
                        valuation_date=market.valuation_date)


# ----------------------------------------------------------------- solving
def _quoted_yields(work) -> tuple[np.ndarray, np.ndarray]:
    is_price = np.array([w[0].clean_price is not None for w in work], dtype=bool)
    y = np.array([w[0].yield_ if w[0].yield_ is not None else np.nan for w in work])
    return is_price, y


def _worst_price(scen, n: int, scen_dirty: np.ndarray) -> np.ndarray:
    """Price to worst: the issuer calls when that minimises the bond's value."""
    out = scen_dirty[:n].copy()
    for s in range(n, len(scen)):
        if scen[s].kind == CALL:
            out[scen[s].work] = min(out[scen[s].work], scen_dirty[s])
    return out


def _solve_vectorized(work, scen, curve, timer) -> dict:
    t0 = time.perf_counter()
    n = len(work)
    if n == 0:
        return {}
    book = batch.FlatBook.from_cashflow_sets([s.cfs for s in scen])
    owner = np.array([s.work for s in scen], dtype=np.int64)
    t0 = timer.lap("flatten", t0)

    is_price, yq = _quoted_yields(work)
    accrued = book.accrued[:n]
    dirty = np.full(n, np.nan)
    clean_q = np.array([w[0].clean_price if w[0].clean_price is not None else np.nan for w in work])
    dirty = clean_q + accrued
    at_quote = np.full(len(scen), np.nan)
    if (~is_price).any():
        at_quote = batch.dirty_from_yield(book, np.nan_to_num(yq[owner], nan=0.05))
        dirty = np.where(is_price, dirty, _worst_price(scen, n, at_quote))
    target = dirty[owner]
    y_s, conv_s, _ = batch.yields_from_dirty(book, np.where(np.isfinite(target), target, 1.0))
    conv_s &= np.isfinite(target)
    # a yield quote whose maturity scenario is the worst case is reported exactly as quoted
    exact = ~is_price & conv_s[:n] & (dirty == at_quote[:n])
    y_s[:n] = np.where(exact, yq, y_s[:n])
    t0 = timer.lap("yield_solve", t0)

    risk_s = batch.risk(book, np.where(conv_s, y_s, 0.05))
    fair_all = batch.dirty_from_curve(book, curve)
    zs_all, zconv_all, _ = batch.z_spreads(book, curve, np.where(np.isfinite(target), target, 1.0))
    xr, xconv, _ = batch.xirr(book, np.where(np.isfinite(dirty), dirty, 1.0), n_first=n)
    timer.lap("risk_curve_zspread_xirr", t0)
    return {"dirty": dirty, "y_s": y_s, "conv_s": conv_s, "risk_s": risk_s,
            "fair": fair_all[:n], "zs": np.where(zconv_all[:n], zs_all[:n], np.nan),
            "xirr": np.where(xconv, xr, np.nan)}


def _solve_scalar(work, scen, curve, timer) -> dict:
    t0 = time.perf_counter()
    n, m = len(work), len(scen)
    is_price, yq = _quoted_yields(work)
    dirty = np.full(n, np.nan)
    at_quote = np.full(m, np.nan)
    for s, sc in enumerate(scen):
        if not is_price[sc.work]:
            at_quote[s] = dirty_price(sc.cfs, float(yq[sc.work]))
    for i, (q, _b, cfs) in enumerate(work):
        dirty[i] = q.clean_price + cfs.accrued if is_price[i] else at_quote[i]
    if m > n:
        dirty = np.where(is_price, dirty, _worst_price(scen, n, at_quote))

    y_s = np.full(m, np.nan)
    conv_s = np.zeros(m, dtype=bool)
    risk_s = {k: np.full(m, np.nan) for k in RISK_KEYS}
    for s, sc in enumerate(scen):
        d = float(dirty[sc.work])
        if s < n and not is_price[s] and d == at_quote[s]:
            y = float(yq[s])
        else:
            try:
                y = yield_from_dirty(sc.cfs, d)
            except PricingError:
                continue
        y_s[s], conv_s[s] = y, True
        rm = risk_measures(sc.cfs, y)
        for k in RISK_KEYS:
            risk_s[k][s] = getattr(rm, k)

    fair = np.array([curve_dirty_price(w[2], curve) for w in work])
    zs = np.full(n, np.nan)
    xr = np.full(n, np.nan)
    for i, (_q, _b, cfs) in enumerate(work):
        if math.isfinite(dirty[i]) and dirty[i] > 0:
            for arr, fn in ((zs, lambda: z_spread(cfs, curve, float(dirty[i]))),
                            (xr, lambda: xirr(cfs, float(dirty[i])))):
                try:
                    arr[i] = fn()
                except PricingError:
                    pass
    timer.lap("scalar_analytics", t0)
    return {"dirty": dirty, "y_s": y_s, "conv_s": conv_s, "risk_s": risk_s, "fair": fair, "zs": zs,
            "xirr": xr}


# ----------------------------------------------------------------- assembly
def _assemble(work, scen, res, curve, errors) -> list[dict]:
    n = len(work)
    if n == 0:
        return []
    y_s, conv_s = res["y_s"], res["conv_s"]
    workout = list(range(n))                 # scenario index of the worst case per bond
    best_put: list[int | None] = [None] * n
    for s in range(n, len(scen)):
        sc, i = scen[s], scen[s].work
        if not conv_s[s]:
            continue
        if sc.kind == CALL and (not conv_s[workout[i]] or y_s[s] < y_s[workout[i]]):
            workout[i] = s
        if sc.kind == PUT and (best_put[i] is None or y_s[s] > y_s[best_put[i]]):
            best_put[i] = s

    rows = []
    for i, (q, bond, cfs) in enumerate(work):
        d = float(res["dirty"][i])
        if not (conv_s[i] and math.isfinite(d) and d > 0):
            errors.append(_err(q.bond_id, "yield",
                               "quoted price implies a yield outside [-50%, 500%] or is not solvable"))
            continue
        y = float(y_s[i])
        w, bp = workout[i], best_put[i]
        rk = {k: float(res["risk_s"][k][w]) for k in RISK_KEYS}
        fair_clean = float(res["fair"][i]) - cfs.accrued
        zs = float(res["zs"][i])
        clean = d - cfs.accrued
        rows.append({
            "bond_id": q.bond_id,
            "settlement_date": cfs.settlement.isoformat(),
            "quote_type": "price" if q.clean_price is not None else "yield",
            "clean_price": clean,
            "dirty_price": d,
            "accrued_interest": cfs.accrued,
            "factor": cfs.factor,
            "ytm_pct": y * 100.0,
            "ytw_pct": float(y_s[w]) * 100.0,
            "xirr_pct": float(res["xirr"][i]) * 100.0 if math.isfinite(res["xirr"][i]) else None,
            "workout_type": scen[w].kind,
            "workout_date": scen[w].date.isoformat(),
            "best_put_yield_pct": None if bp is None else float(y_s[bp]) * 100.0,
            "best_put_date": None if bp is None else scen[bp].date.isoformat(),
            **rk,
            "curve_fair_clean": fair_clean,
            "rich_cheap": clean - fair_clean,
            "z_spread_bps": zs * 1e4 if math.isfinite(zs) else None,
            "benchmark_spread_bps": (y - curve.par_yield_at(cfs.years_to_maturity)) * 1e4,
            "years_to_maturity": cfs.years_to_maturity,
            "next_coupon_date": cfs.current_period.payment_date.isoformat(),
            "ex_coupon": cfs.ex_coupon,
        })
    return rows


def _auction_report(book) -> dict:
    out: dict = {"bond_id": book.bond_id, "issue_size": book.issue_size}
    try:
        res = clear_auction(book.bids, book.issue_size)
        out.update(cutoff_price=res.cutoff_price, total_allotted=res.total_allotted,
                   total_demand=res.total_demand, bid_to_cover=res.bid_to_cover,
                   fully_subscribed=res.fully_subscribed, allotments=res.allotments)
    except DemandError as exc:
        out["error"] = str(exc)
        return out
    try:
        prices, cum = demand_schedule(book.bids)
        fit = fit_demand(prices, cum)
        out.update(demand_elasticity=fit.elasticity, elasticity_stderr=fit.stderr,
                   fit_r_squared=fit.r_squared, fit_points=fit.n_obs,
                   model_clearing_price=fit.clearing_price(book.issue_size))
    except (DemandError, OverflowError) as exc:
        out["elasticity_error"] = str(exc)
    return out
