"""Throughput / latency benchmark on seeded synthetic portfolios."""
from __future__ import annotations

import platform
import statistics
import time

import numpy as np

from . import batch
from .engine import price_book
from .marketdata import parse_market
from .instruments import FixedRateBond
from .pricing import yield_from_dirty
from .synth import generate


def _pct(xs, q):
    return float(np.percentile(np.asarray(xs), q))


def run(n: int = 20000, seed: int = 11, scalar_sample: int = 2000, repeats: int = 5) -> dict:
    rows, raw = generate(n, seed=seed, adversarial_fraction=0.0, auctions=0)
    bonds = [FixedRateBond.from_mapping({k: str(v) for k, v in r.items()}) for r in rows]
    market, _ = parse_market(raw)

    t = time.perf_counter()
    res = price_book(bonds, market, vectorized=True)
    e2e_s = time.perf_counter() - t

    # Isolate the numeric kernel: rebuild cashflows once, then time solves.
    from .bizdays import get_calendar
    from .pricing import build_cashflows
    by_id = {b.bond_id: b for b in bonds}
    sets, dirty = [], []
    for q in market.quotes:
        b = by_id[q.bond_id]
        cal = get_calendar(b.calendar)
        cfs = build_cashflows(b, cal.add_business_days(market.valuation_date, b.settlement_days), cal)
        if q.clean_price is not None:
            sets.append(cfs)
            dirty.append(q.clean_price + cfs.accrued)
    book = batch.FlatBook.from_cashflow_sets(sets)
    dirty = np.array(dirty)

    vec_times = []
    for _ in range(repeats):
        t = time.perf_counter()
        y, conv, _ = batch.yields_from_dirty(book, dirty)
        batch.risk(book, np.where(conv, y, 0.05))
        vec_times.append(time.perf_counter() - t)
    vec_s = statistics.median(vec_times)

    m = min(scalar_sample, len(sets))
    lat_us = []
    for cfs, d in zip(sets[:m], dirty[:m]):
        t = time.perf_counter()
        yield_from_dirty(cfs, float(d))
        lat_us.append((time.perf_counter() - t) * 1e6)
    scalar_per_bond_s = sum(lat_us) / m / 1e6
    vec_per_bond_s = vec_s / len(sets)

    max_dev = float(np.max(np.abs(np.array([yield_from_dirty(c, float(d)) for c, d in zip(sets[:m], dirty[:m])])
                                  - y[:m])))
    return {
        "environment": {"python": platform.python_version(), "numpy": np.__version__,
                        "machine": platform.machine(), "processor": platform.processor() or "n/a"},
        "portfolio": {"bonds": n, "priced": len(res.rows), "rejected": len(res.errors),
                      "price_quoted_bonds_in_kernel": len(sets), "cashflows": int(book.amount.size)},
        "end_to_end_seconds": round(e2e_s, 3),
        "end_to_end_bonds_per_sec": round(len(res.rows) / e2e_s, 1),
        "engine_stage_ms": res.timings_ms,
        "vector_kernel_yield_plus_risk_ms_median": round(vec_s * 1e3, 3),
        "vector_kernel_bonds_per_sec": round(len(sets) / vec_s, 1),
        "scalar_yield_latency_us": {"p50": round(_pct(lat_us, 50), 2), "p95": round(_pct(lat_us, 95), 2),
                                    "p99": round(_pct(lat_us, 99), 2), "max": round(max(lat_us), 2)},
        "vector_vs_scalar_speedup_x": round(scalar_per_bond_s / vec_per_bond_s, 1),
        "max_abs_yield_diff_vector_vs_scalar": max_dev,
    }
