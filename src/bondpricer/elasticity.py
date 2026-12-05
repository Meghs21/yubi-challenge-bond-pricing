"""Price elasticity of demand for a bond, from a primary-issue / auction bid book.

Two complementary views:

1. **Exact book clearing** (``clear_auction``): uniform-price auction.  Bids are
   ranked by price (desc), the cut-off is the highest price at which cumulative
   demand covers the issue size, bids strictly above cut-off fill in full and
   bids *at* cut-off fill pro-rata.  Invariants: total allotted ==
   min(issue_size, total demand); no bid is over-allotted.
2. **Constant-elasticity demand curve** (``fit_demand``):
   ln Q(P) = a + eps * ln P, fitted by OLS on the cumulative demand schedule.
   eps is the price elasticity of demand (expected < 0), reported with its
   standard error and R^2, and used to estimate the clearing price for *any*
   issue size (what-if sizing).

The yield-side elasticity of the price itself, (dP/P)/(dy/y) = -D_mod * y, is
computed in the risk layer.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np


class DemandError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Bid:
    bidder: str
    price: float
    quantity: float


@dataclass(frozen=True, slots=True)
class AuctionResult:
    cutoff_price: float | None
    allotments: dict[str, float]
    total_allotted: float
    total_demand: float
    bid_to_cover: float
    fully_subscribed: bool


def _validate_bids(bids: Sequence[Bid]) -> None:
    if not bids:
        raise DemandError("empty bid book")
    seen = set()
    for b in bids:
        if not (math.isfinite(b.price) and b.price > 0):
            raise DemandError(f"bid {b.bidder}: price must be positive")
        if not (math.isfinite(b.quantity) and b.quantity > 0):
            raise DemandError(f"bid {b.bidder}: quantity must be positive")
        if b.bidder in seen:
            raise DemandError(f"duplicate bidder id {b.bidder!r}")
        seen.add(b.bidder)


def clear_auction(bids: Sequence[Bid], issue_size: float) -> AuctionResult:
    _validate_bids(bids)
    if not (math.isfinite(issue_size) and issue_size > 0):
        raise DemandError("issue size must be positive")
    ranked = sorted(bids, key=lambda b: (-b.price, b.bidder))  # deterministic tie order
    total_demand = math.fsum(b.quantity for b in bids)
    allot = {b.bidder: 0.0 for b in bids}

    remaining = issue_size
    cutoff = None
    i = 0
    while i < len(ranked) and remaining > 0:
        level = ranked[i].price
        group = []
        while i < len(ranked) and ranked[i].price == level:
            group.append(ranked[i])
            i += 1
        demand = math.fsum(b.quantity for b in group)
        cutoff = level
        if demand <= remaining:
            for b in group:
                allot[b.bidder] = b.quantity
            remaining -= demand
        else:
            ratio = remaining / demand
            for b in group:
                allot[b.bidder] = b.quantity * ratio
            remaining = 0.0
    total = math.fsum(allot.values())
    return AuctionResult(cutoff, allot, total, total_demand,
                         total_demand / issue_size, total_demand >= issue_size)


def demand_schedule(bids: Sequence[Bid]) -> tuple[np.ndarray, np.ndarray]:
    """Cumulative quantity demanded at each distinct price level (desc)."""
    _validate_bids(bids)
    prices = np.array(sorted({b.price for b in bids}, reverse=True))
    p = np.array([b.price for b in bids])
    q = np.array([b.quantity for b in bids])
    cum = np.array([q[p >= level].sum() for level in prices])
    return prices, cum


@dataclass(frozen=True, slots=True)
class DemandFit:
    elasticity: float
    intercept: float
    stderr: float
    r_squared: float
    n_obs: int

    def quantity_at(self, price: float) -> float:
        return math.exp(self.intercept + self.elasticity * math.log(price))

    def clearing_price(self, quantity: float) -> float:
        if not quantity > 0:
            raise DemandError("quantity must be positive")
        if self.elasticity == 0:
            raise DemandError("perfectly inelastic demand has no clearing price")
        return math.exp((math.log(quantity) - self.intercept) / self.elasticity)


def fit_demand(prices: Sequence[float], quantities: Sequence[float]) -> DemandFit:
    p = np.asarray(prices, dtype=float)
    q = np.asarray(quantities, dtype=float)
    if p.shape != q.shape or p.ndim != 1:
        raise DemandError("prices and quantities must be equal-length vectors")
    if p.size < 3:
        raise DemandError("need at least 3 price levels to fit elasticity")
    if not (np.all(np.isfinite(p)) and np.all(np.isfinite(q)) and np.all(p > 0) and np.all(q > 0)):
        raise DemandError("prices and quantities must be positive and finite")
    x, yv = np.log(p), np.log(q)
    xm, ym = x.mean(), yv.mean()
    sxx = float(((x - xm) ** 2).sum())
    if sxx <= 1e-24:
        raise DemandError("price levels have no variation")
    beta = float(((x - xm) * (yv - ym)).sum() / sxx)
    alpha = float(ym - beta * xm)
    resid = yv - (alpha + beta * x)
    sse = float((resid ** 2).sum())
    sst = float(((yv - ym) ** 2).sum())
    stderr = math.sqrt(sse / (p.size - 2) / sxx)
    r2 = 1.0 - sse / sst if sst > 0 else 1.0
    return DemandFit(beta, alpha, stderr, r2, int(p.size))


def arc_elasticity(p1: float, q1: float, p2: float, q2: float) -> float:
    """Midpoint (arc) elasticity between two observations."""
    if p1 == p2:
        raise DemandError("arc elasticity needs two distinct prices")
    return ((q2 - q1) / ((q1 + q2) / 2)) / ((p2 - p1) / ((p1 + p2) / 2))
