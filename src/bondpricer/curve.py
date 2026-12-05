"""Discount curve: bootstrapped from par yields, log-linear DF interpolation.

Time axis: ACT/365F years from the valuation date. Zero rates are continuously
compounded. Interpolation is linear in ln(DF) (piecewise-flat forwards), which
is arbitrage-free for positive forwards and local (a quote only moves its own
neighbouring segments). Beyond the last pillar the last forward is held flat.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np

from .solvers import SolverError, solve_decreasing


@dataclass(frozen=True, slots=True)
class ParInstrument:
    tenor_years: float
    par_yield: float       # decimal, e.g. 0.0675
    frequency: int = 2     # coupon frequency of the par instrument

    def __post_init__(self) -> None:
        if not (math.isfinite(self.tenor_years) and self.tenor_years > 0):
            raise ValueError(f"tenor must be positive, got {self.tenor_years}")
        if not (math.isfinite(self.par_yield) and -0.2 < self.par_yield < 2.0):
            raise ValueError(f"par yield out of range: {self.par_yield}")
        if self.frequency not in (1, 2, 4, 12):
            raise ValueError(f"invalid instrument frequency {self.frequency}")


class DiscountCurve:
    def __init__(self, times: Sequence[float], zero_rates: Sequence[float],
                 instruments: Sequence[ParInstrument] = ()) -> None:
        self.instruments = tuple(instruments)
        t = np.asarray(times, dtype=float)
        r = np.asarray(zero_rates, dtype=float)
        if t.ndim != 1 or t.shape != r.shape or t.size == 0:
            raise ValueError("times and zero_rates must be equal-length 1-D sequences")
        if not (np.all(np.isfinite(t)) and np.all(np.isfinite(r))):
            raise ValueError("non-finite curve input")
        if t[0] <= 0 or np.any(np.diff(t) <= 0):
            raise ValueError("pillar times must be positive and strictly increasing")
        self.times = t
        self.zero_rates = r
        self._t = np.concatenate(([0.0], t))
        self._lndf = np.concatenate(([0.0], -r * t))
        self._tail_fwd = (self._lndf[-1] - self._lndf[-2]) / (self._t[-1] - self._t[-2])

    def log_df(self, t):
        t = np.asarray(t, dtype=float)
        out = np.interp(t, self._t, self._lndf)
        beyond = t > self._t[-1]
        if np.any(beyond):
            out = np.where(beyond, self._lndf[-1] + (t - self._t[-1]) * self._tail_fwd, out)
        return np.where(t <= 0, 0.0, out)

    def df(self, t):
        return np.exp(self.log_df(t))

    def zero_rate(self, t):
        t = np.asarray(t, dtype=float)
        with np.errstate(divide="ignore", invalid="ignore"):
            z = -self.log_df(t) / t
        return np.where(t > 0, z, self.zero_rates[0])

    @classmethod
    def bootstrap(cls, instruments: Sequence[ParInstrument]) -> "DiscountCurve":
        insts = sorted(instruments, key=lambda i: i.tenor_years)
        if not insts:
            raise ValueError("at least one curve instrument is required")
        tenors = [i.tenor_years for i in insts]
        if len(set(tenors)) != len(tenors):
            raise ValueError("duplicate curve tenors")

        times: list[float] = []
        rates: list[float] = []
        for inst in insts:
            T, c, f = inst.tenor_years, inst.par_yield, inst.frequency
            if T <= 1.0 / f + 1e-12 and abs(T * f - round(T * f)) > 1e-9 or T < 1.0 / f:
                # Money-market instrument: single payment, simple interest.
                df_T = 1.0 / (1.0 + c * T)
                if df_T <= 0:
                    raise ValueError(f"invalid money-market quote at {T}y")
                times.append(T)
                rates.append(-math.log(df_T) / T)
                continue
            n = round(T * f)
            if abs(n - T * f) > 1e-9:
                raise ValueError(f"tenor {T}y is not a whole number of {f}x/yr coupon periods")
            coupon_times = np.arange(1, n + 1, dtype=float) / f

            def par_value(r: float, _T=T, _c=c, _f=f, _ct=coupon_times) -> float:
                trial = cls(times + [_T], rates + [r])
                dfs = trial.df(_ct)
                return float(_c / _f * dfs.sum() + dfs[-1])

            try:
                r = solve_decreasing(par_value, 1.0, -0.5, 2.0, ftol=1e-14, xtol=1e-16)
            except SolverError as exc:
                raise ValueError(f"cannot bootstrap {T}y pillar: {exc}") from None
            times.append(T)
            rates.append(r)
        return cls(times, rates, instruments=insts)

    def par_yield_at(self, t: float) -> float:
        """Linear interpolation of the input par yields (flat outside) - benchmark yield."""
        insts = self.instruments
        if not insts:
            raise ValueError("curve was not bootstrapped from par instruments")
        return float(np.interp(t, [i.tenor_years for i in insts], [i.par_yield for i in insts]))
