"""Vectorized (structure-of-arrays) pricing kernels.

All future cashflows of a portfolio are flattened into contiguous float64
arrays tagged with their bond index.  Per-bond sums are a single
``np.bincount`` (sequential accumulation in input order, same order as the
scalar loop), so every kernel is O(total cashflows) with no Python loop over
bonds.  Root finding runs Newton on *all* bonds simultaneously while keeping a
per-bond sign-verified bracket (bisection fallback), so one pathological bond
can never stall or corrupt the others.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Sequence

import numpy as np

from .curve import DiscountCurve
from .pricing import (PRICE_TOL, SPREAD_MAX, SPREAD_MIN, YIELD_MAX, YIELD_MIN,
                      CashflowSet)


@dataclass(frozen=True)
class FlatBook:
    idx: np.ndarray        # int64  [m]  bond index of each cashflow
    amount: np.ndarray     # float64[m]
    exponent: np.ndarray   # float64[m]
    time: np.ndarray       # float64[m]
    freq: np.ndarray       # float64[n]
    accrued: np.ndarray    # float64[n]
    n: int

    @classmethod
    def from_cashflow_sets(cls, sets: Sequence[CashflowSet]) -> "FlatBook":
        counts = np.fromiter((len(s.amounts) for s in sets), dtype=np.int64, count=len(sets))
        m = int(counts.sum())
        amount = np.fromiter((a for s in sets for a in s.amounts), dtype=float, count=m)
        exponent = np.fromiter((e for s in sets for e in s.exponents), dtype=float, count=m)
        time = np.fromiter((t for s in sets for t in s.times), dtype=float, count=m)
        return cls(
            idx=np.repeat(np.arange(len(sets), dtype=np.int64), counts),
            amount=amount, exponent=exponent, time=time,
            freq=np.fromiter((s.frequency for s in sets), dtype=float, count=len(sets)),
            accrued=np.fromiter((s.accrued for s in sets), dtype=float, count=len(sets)),
            n=len(sets),
        )

    def _sum(self, w: np.ndarray) -> np.ndarray:
        return np.bincount(self.idx, weights=w, minlength=self.n)


# ---------------------------------------------------------------- yield basis
def dirty_from_yield(book: FlatBook, y: np.ndarray) -> np.ndarray:
    v = 1.0 + (y / book.freq)[book.idx]
    return book._sum(book.amount * v ** (-book.exponent))


def _price_and_slope(book: FlatBook, y: np.ndarray):
    f = book.freq[book.idx]
    v = 1.0 + y[book.idx] / f
    pv = book.amount * v ** (-book.exponent)
    return book._sum(pv), book._sum(-book.exponent * pv / (v * f))


def risk(book: FlatBook, y: np.ndarray) -> dict[str, np.ndarray]:
    f_b = book.freq
    v_b = 1.0 + y / f_b
    v = v_b[book.idx]
    e = book.exponent
    pv = book.amount * v ** (-e)
    p = book._sum(pv)
    mac = book._sum(e * pv) / (f_b * p)
    mod = mac / v_b
    conv = book._sum(e * (e + 1.0) * pv) / (f_b * f_b * v_b * v_b * p)
    return {"dirty": p, "macaulay_duration": mac, "modified_duration": mod,
            "convexity": conv, "dv01": mod * p * 1e-4, "yield_elasticity": -mod * y}


# ---------------------------------------------------------------- curve basis
def dirty_from_curve(book: FlatBook, curve: DiscountCurve, spread: np.ndarray | None = None) -> np.ndarray:
    disc = curve.df(book.time)
    if spread is not None:
        disc = disc * np.exp(-spread[book.idx] * book.time)
    return book._sum(book.amount * disc)


def _spread_price_and_slope(book: FlatBook, base_pv: np.ndarray, s: np.ndarray):
    pv = base_pv * np.exp(-s[book.idx] * book.time)
    return book._sum(pv), book._sum(-book.time * pv)


# ---------------------------------------------------------------- root finding
def _solve_decreasing_vec(price_slope: Callable[[np.ndarray], tuple[np.ndarray, np.ndarray]],
                          target: np.ndarray, lo_b: float, hi_b: float, x0: float,
                          tol: float = PRICE_TOL, maxiter: int = 200):
    n = target.shape[0]
    lo = np.full(n, lo_b)
    hi = np.full(n, hi_b)
    p_lo, _ = price_slope(lo)
    p_hi, _ = price_slope(hi)
    feasible = np.isfinite(target) & (target > 0) & (p_lo >= target) & (p_hi <= target)
    x = np.full(n, x0)
    converged = np.zeros(n, dtype=bool)
    active = feasible.copy()
    for _ in range(maxiter):
        if not active.any():
            break
        p, dp = price_slope(x)
        r = p - target
        hit = active & (np.abs(r) <= tol)
        converged |= hit
        active &= ~hit
        lo = np.where(active & (r > 0), x, lo)
        hi = np.where(active & (r < 0), x, hi)
        collapsed = active & ((hi - lo) <= 1e-15 * np.maximum(1.0, np.abs(x)))
        x = np.where(collapsed, 0.5 * (lo + hi), x)
        converged |= collapsed
        active &= ~collapsed
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            step = x - r / dp
        bad = ~np.isfinite(step) | (step <= lo) | (step >= hi)
        x = np.where(active, np.where(bad, 0.5 * (lo + hi), step), x)
    x = np.where(converged, x, np.nan)
    return x, converged, feasible


def yields_from_dirty(book: FlatBook, dirty: np.ndarray, x0: float = 0.05):
    """Returns (yield, converged_mask, feasible_mask); unsolved entries are NaN."""
    return _solve_decreasing_vec(lambda y: _price_and_slope(book, y),
                                 np.asarray(dirty, dtype=float), YIELD_MIN, YIELD_MAX, x0)


def z_spreads(book: FlatBook, curve: DiscountCurve, dirty: np.ndarray):
    base_pv = book.amount * curve.df(book.time)
    return _solve_decreasing_vec(lambda s: _spread_price_and_slope(book, base_pv, s),
                                 np.asarray(dirty, dtype=float), SPREAD_MIN, SPREAD_MAX, 0.0)
