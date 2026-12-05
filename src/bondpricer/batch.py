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


def _price_and_slope(book: FlatBook, y: np.ndarray, sel: np.ndarray | None = None):
    idx, amt, e = (book.idx, book.amount, book.exponent) if sel is None else \
        (book.idx[sel], book.amount[sel], book.exponent[sel])
    f = book.freq[idx]
    v = 1.0 + y[idx] / f
    pv = amt * v ** (-e)
    return (np.bincount(idx, weights=pv, minlength=book.n),
            np.bincount(idx, weights=-e * pv / (v * f), minlength=book.n))


def approx_yield(book: FlatBook, dirty: np.ndarray) -> np.ndarray:
    """Closed-form YTM approximation used as the Newton seed:
    (average annual gain) / (average capital employed)."""
    total = book._sum(book.amount)
    last = np.zeros(book.n)
    np.maximum.at(last, book.idx, book.exponent)
    years = np.maximum(last / book.freq, 1e-6)
    with np.errstate(divide="ignore", invalid="ignore"):
        y0 = (total - dirty) / years / ((dirty + 100.0) / 2.0)
    return np.clip(np.nan_to_num(y0, nan=0.05), YIELD_MIN + 1e-6, YIELD_MAX - 1e-6)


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


def _spread_price_and_slope(book: FlatBook, base_pv: np.ndarray, s: np.ndarray,
                            sel: np.ndarray | None = None):
    idx, bpv, t = (book.idx, base_pv, book.time) if sel is None else \
        (book.idx[sel], base_pv[sel], book.time[sel])
    pv = bpv * np.exp(-s[idx] * t)
    return (np.bincount(idx, weights=pv, minlength=book.n),
            np.bincount(idx, weights=-t * pv, minlength=book.n))


# ---------------------------------------------------------------- root finding
def _solve_decreasing_vec(price_slope: Callable[..., tuple[np.ndarray, np.ndarray]],
                          cf_idx: np.ndarray, target: np.ndarray, lo_b: float, hi_b: float,
                          x0: float | np.ndarray,
                          tol: float = PRICE_TOL, maxiter: int = 200):
    n = target.shape[0]
    lo = np.full(n, lo_b)
    hi = np.full(n, hi_b)
    p_lo, _ = price_slope(lo)
    p_hi, _ = price_slope(hi)
    feasible = np.isfinite(target) & (target > 0) & (p_lo >= target) & (p_hi <= target)
    x = np.broadcast_to(np.asarray(x0, dtype=float), (n,)).copy()
    x = np.where((x > lo) & (x < hi), x, 0.5 * (lo + hi))
    converged = np.zeros(n, dtype=bool)
    active = feasible.copy()
    for _ in range(maxiter):
        if not active.any():
            break
        # only re-price cashflows of bonds still iterating (converged ones are frozen)
        p, dp = price_slope(x, active[cf_idx])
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


def yields_from_dirty(book: FlatBook, dirty: np.ndarray, x0: float | None = None):
    """Returns (yield, converged_mask, feasible_mask); unsolved entries are NaN."""
    dirty = np.asarray(dirty, dtype=float)
    seed = approx_yield(book, dirty) if x0 is None else x0
    return _solve_decreasing_vec(lambda y, sel=None: _price_and_slope(book, y, sel), book.idx,
                                 dirty, YIELD_MIN, YIELD_MAX, seed)


def xirr(book: FlatBook, dirty: np.ndarray, n_first: int | None = None):
    """Vectorized XIRR: the yield kernel with exponent = ACT/365 time to the
    actual payment date and annual compounding. ``n_first`` restricts the solve
    to bonds 0..n_first-1 (cashflows are stored bond-contiguously)."""
    n = book.n if n_first is None else n_first
    m = int(np.searchsorted(book.idx, n))
    sub = FlatBook(idx=book.idx[:m], amount=book.amount[:m], exponent=book.time[:m],
                   time=book.time[:m], freq=np.ones(n), accrued=book.accrued[:n], n=n)
    return yields_from_dirty(sub, np.asarray(dirty, dtype=float)[:n])


def z_spreads(book: FlatBook, curve: DiscountCurve, dirty: np.ndarray):
    base_pv = book.amount * curve.df(book.time)
    return _solve_decreasing_vec(lambda s, sel=None: _spread_price_and_slope(book, base_pv, s, sel),
                                 book.idx, np.asarray(dirty, dtype=float), SPREAD_MIN, SPREAD_MAX, 0.0)
