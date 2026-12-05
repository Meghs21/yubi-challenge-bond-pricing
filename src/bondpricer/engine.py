"""Batch pricing engine: term sheets + market data -> pricing report.

Pipeline (each stage isolates failures per bond):

  validate term sheets -> bootstrap curve -> settlement (T+n on bond calendar)
  -> schedule & cashflows -> solve yield or price -> risk -> curve fair value
  -> z-spread -> benchmark spread -> auction clearing & demand elasticity

Accounting invariant: every quote ends up in exactly one of ``rows`` (priced)
or ``errors`` (rejected with a reason).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from . import batch
from .bizdays import HolidayCalendar, get_calendar
from .curve import DiscountCurve
from .elasticity import DemandError, clear_auction, demand_schedule, fit_demand
from .instruments import FixedRateBond, TermSheetError
from .marketdata import MarketData, Quote
from .pricing import (CashflowSet, PricingError, build_cashflows, dirty_price,
                      risk_measures, yield_from_dirty, z_spread)


@dataclass
class EngineResult:
    rows: list[dict]
    errors: list[dict]
    auctions: list[dict]
    curve: DiscountCurve
    timings_ms: dict[str, float] = field(default_factory=dict)
    n_quotes: int = 0  # quotes that reached the engine (each -> one row or one error)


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

    # ---- stage 1: cashflows (per-bond, failure-isolated)
    seen_quotes: set[str] = set()
    work: list[tuple[Quote, FixedRateBond, CashflowSet]] = []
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
            cfs = build_cashflows(bond, settle, cal)
        except (PricingError, TermSheetError, ValueError) as exc:
            errors.append(_err(q.bond_id, "cashflows", str(exc)))
            continue
        work.append((q, bond, cfs))
    t0 = timer.lap("schedules_cashflows", t0)

    # ---- stage 2: price <-> yield, risk, curve analytics
    rows = (_analytics_vectorized if vectorized else _analytics_scalar)(work, curve, errors, timer)
    t0 = time.perf_counter()

    # ---- stage 3: auctions / demand elasticity
    auctions = []
    for book in sorted(market.auctions, key=lambda a: a.bond_id):
        auctions.append(_auction_report(book))
    timer.lap("auctions", t0)

    return EngineResult(rows, errors, auctions, curve, timer.out, len(market.quotes))


def _row(q: Quote, cfs: CashflowSet, curve: DiscountCurve, dirty: float, y: float,
         rk: dict, fair_dirty: float, zs: float | None) -> dict:
    bench = curve.par_yield_at(cfs.years_to_maturity)
    fair_clean = fair_dirty - cfs.accrued
    clean = dirty - cfs.accrued
    return {
        "bond_id": q.bond_id,
        "settlement_date": cfs.settlement.isoformat(),
        "quote_type": "price" if q.clean_price is not None else "yield",
        "clean_price": clean,
        "dirty_price": dirty,
        "accrued_interest": cfs.accrued,
        "ytm_pct": y * 100.0,
        "macaulay_duration": rk["macaulay_duration"],
        "modified_duration": rk["modified_duration"],
        "convexity": rk["convexity"],
        "dv01": rk["dv01"],
        "yield_elasticity": rk["yield_elasticity"],
        "curve_fair_clean": fair_clean,
        "rich_cheap": clean - fair_clean,
        "z_spread_bps": None if zs is None else zs * 1e4,
        "benchmark_spread_bps": (y - bench) * 1e4,
        "years_to_maturity": cfs.years_to_maturity,
        "next_coupon_date": cfs.current_period.payment_date.isoformat(),
        "ex_coupon": cfs.ex_coupon,
    }


def _analytics_vectorized(work, curve, errors, timer) -> list[dict]:
    t0 = time.perf_counter()
    if not work:
        return []
    book = batch.FlatBook.from_cashflow_sets([w[2] for w in work])
    t0 = timer.lap("flatten", t0)

    n = book.n
    is_price = np.array([w[0].clean_price is not None for w in work])
    y = np.array([w[0].yield_ if w[0].yield_ is not None else np.nan for w in work])
    target = np.array([(w[0].clean_price + w[2].accrued) if w[0].clean_price is not None else np.nan
                       for w in work])
    ok = np.ones(n, dtype=bool)
    if is_price.any():
        solved, conv, feas = batch.yields_from_dirty(book, np.where(is_price, target, 1.0))
        y = np.where(is_price, solved, y)
        ok &= ~is_price | conv
    dirty = np.where(is_price, target, batch.dirty_from_yield(book, np.where(is_price, 0.0, y)))
    ok &= np.isfinite(dirty) & (dirty > 0)
    t0 = timer.lap("yield_solve", t0)

    y_safe = np.where(ok, y, 0.05)
    rk = batch.risk(book, y_safe)
    fair = batch.dirty_from_curve(book, curve)
    zs, zconv, _ = batch.z_spreads(book, curve, np.where(ok, dirty, 1.0))
    t0 = timer.lap("risk_curve_zspread", t0)

    rows = []
    for i, (q, _bond, cfs) in enumerate(work):
        if not ok[i]:
            errors.append(_err(q.bond_id, "yield",
                               "quoted price implies a yield outside [-50%, 500%] or is not solvable"))
            continue
        rki = {k: float(v[i]) for k, v in rk.items()}
        rows.append(_row(q, cfs, curve, float(dirty[i]), float(y[i]), rki, float(fair[i]),
                         float(zs[i]) if zconv[i] else None))
    timer.lap("report_rows", t0)
    return rows


def _analytics_scalar(work, curve, errors, timer) -> list[dict]:
    t0 = time.perf_counter()
    rows = []
    for q, _bond, cfs in work:
        try:
            if q.clean_price is not None:
                dirty = q.clean_price + cfs.accrued
                y = yield_from_dirty(cfs, dirty)
            else:
                y = q.yield_
                dirty = dirty_price(cfs, y)
            rm = risk_measures(cfs, y)
        except PricingError:
            errors.append(_err(q.bond_id, "yield",
                               "quoted price implies a yield outside [-50%, 500%] or is not solvable"))
            continue
        fair = float((np.asarray([a for a in cfs.amounts]) * curve.df(list(cfs.times))).sum())
        try:
            zs = z_spread(cfs, curve, dirty)
        except PricingError:
            zs = None
        rk = {"macaulay_duration": rm.macaulay_duration, "modified_duration": rm.modified_duration,
              "convexity": rm.convexity, "dv01": rm.dv01, "yield_elasticity": rm.yield_elasticity}
        rows.append(_row(q, cfs, curve, dirty, y, rk, fair, zs))
    timer.lap("scalar_analytics", t0)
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
