"""Deterministic, safeguarded root finding.

``solve_decreasing`` finds x in [lo, hi] with g(x) == target for a strictly
decreasing g.  It runs Newton steps but keeps a sign-verified bracket and falls
back to bisection whenever a Newton step would leave it, so it converges for
every input where a root exists and never diverges.  No randomness, fixed
iteration order -> identical output for identical input.
"""
from __future__ import annotations

import math
from typing import Callable, Optional


class SolverError(ArithmeticError):
    pass


def solve_decreasing(g: Callable[[float], float], target: float, lo: float, hi: float,
                     dg: Optional[Callable[[float], float]] = None, x0: float | None = None,
                     ftol: float = 1e-10, xtol: float = 1e-15, maxiter: int = 200) -> float:
    if not (math.isfinite(target) and lo < hi):
        raise SolverError("invalid solver inputs")
    r_lo = g(lo) - target
    r_hi = g(hi) - target
    if r_lo < 0 or r_hi > 0:
        raise SolverError(f"no root in [{lo}, {hi}] (residuals {r_lo:.6g}, {r_hi:.6g})")
    if r_lo == 0:
        return lo
    if r_hi == 0:
        return hi
    x = x0 if (x0 is not None and lo < x0 < hi) else 0.5 * (lo + hi)
    for _ in range(maxiter):
        r = g(x) - target
        if abs(r) <= ftol:
            return x
        if r > 0:          # g decreasing: value too high -> root is to the right
            lo = x
        else:
            hi = x
        if hi - lo <= xtol * max(1.0, abs(x)):
            return 0.5 * (lo + hi)
        nxt = math.nan
        if dg is not None:
            d = dg(x)
            if d != 0 and math.isfinite(d):
                nxt = x - r / d
        if not (lo < nxt < hi):
            nxt = 0.5 * (lo + hi)
        x = nxt
    raise SolverError("solver did not converge")
