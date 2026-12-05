"""Seeded synthetic market generator for out-of-sample and stress testing.

Produces random but *valid-by-construction* term sheets across every supported
convention, a Nelson-Siegel par curve, consistent quotes (prices derived from
random yields via the reference pricer), auction books with a known demand
elasticity, and - optionally - a fraction of deliberately malformed records.
Same seed -> byte-identical output.
"""
from __future__ import annotations

import math
import random
from datetime import date, timedelta

from .bizdays import BusinessDayConvention, get_calendar
from .daycount import DayCount
from .instruments import FixedRateBond, TermSheetError
from .pricing import PricingError, build_cashflows, dirty_price
from .schedule import add_months

CURVE_TENORS = (0.25, 0.5, 1, 2, 3, 5, 7, 10, 15, 20, 30, 40)
FIELDS = ("bond_id", "issue_date", "maturity_date", "coupon_pct", "frequency", "day_count",
          "bdc", "calendar", "eom", "redemption", "settlement_days", "ex_coupon_days",
          "coupon_basis", "amortization", "call_schedule", "put_schedule")


def nelson_siegel(t: float, b0: float, b1: float, b2: float, tau: float) -> float:
    x = t / tau
    g = (1 - math.exp(-x)) / x
    return b0 + b1 * g + b2 * (g - math.exp(-x))


def make_curve(rng: random.Random) -> list[dict]:
    b0, b1, b2 = rng.uniform(0.055, 0.075), rng.uniform(-0.02, 0.01), rng.uniform(-0.01, 0.02)
    tau = rng.uniform(1.5, 5.0)
    return [{"tenor_years": t, "par_yield_pct": round(100 * nelson_siegel(t, b0, b1, b2, tau), 4),
             "frequency": 2} for t in CURVE_TENORS]


def _coupon_dates(issue: date, maturity: date, freq: int, eom: bool) -> list[date]:
    out, k = [], 1
    while True:
        d = add_months(maturity, -k * (12 // freq), eom)
        if d <= issue:
            return sorted(out)
        out.append(d)
        k += 1


def _events(pairs) -> str:
    return ";".join(f"{d.isoformat()}={v}" for d, v in pairs)


def _random_features(rng: random.Random, issue: date, maturity: date, freq: int, eom: bool) -> dict:
    """Indian-market features: actual-days coupons, amortization, calls, puts."""
    dates = _coupon_dates(issue, maturity, freq, eom)
    out = {"coupon_basis": "actual" if rng.random() < 0.3 else "fixed",
           "amortization": "", "call_schedule": "", "put_schedule": ""}
    if len(dates) >= 4 and rng.random() < 0.15:
        picks = sorted(rng.sample(dates[len(dates) // 2:], k=min(3, len(dates) // 2)))
        out["amortization"] = _events((d, rng.choice((10, 15, 20, 25))) for d in picks)
    if len(dates) >= 2 and rng.random() < 0.2:
        picks = sorted(rng.sample(dates, k=min(rng.randint(1, 3), len(dates))))
        out["call_schedule"] = _events((d, rng.choice((100, 100.5, 101, 102))) for d in picks)
    if len(dates) >= 2 and rng.random() < 0.1:
        out["put_schedule"] = _events([(rng.choice(dates), 100)])
    return out


def _random_bond(rng: random.Random, i: int, val: date) -> dict:
    freq = rng.choice((1, 2, 2, 2, 4, 12))
    issue = val - timedelta(days=rng.randint(0, 15 * 365))
    min_life = max((val - issue).days + 10, 60)
    maturity = issue + timedelta(days=rng.randint(min_life, min_life + 40 * 365))
    zero = rng.random() < 0.05
    ex_days = 0 if rng.random() < 0.8 else min(rng.choice((7, 15, 21)), 365 // freq - 1)
    eom = rng.choice(("true", "false"))
    return {
        "bond_id": f"SYN{i:06d}",
        "issue_date": issue.isoformat(),
        "maturity_date": maturity.isoformat(),
        "coupon_pct": 0.0 if zero else round(rng.uniform(0.5, 12.0), 2),
        "frequency": freq,
        "day_count": rng.choice([d.value for d in DayCount]),
        "bdc": rng.choice([b.value for b in BusinessDayConvention]),
        "calendar": rng.choice(("WEEKENDS", "IN")),
        "eom": eom,
        "redemption": 100 if rng.random() < 0.9 else rng.choice((101, 102.5)),
        "settlement_days": rng.choice((0, 1, 1, 2)),
        "ex_coupon_days": ex_days,
        **_random_features(rng, issue, maturity, freq, eom == "true"),
    }


def _quote_for(rng: random.Random, row: dict, val: date, base_yield: float) -> dict | None:
    try:
        bond = FixedRateBond.from_mapping({k: str(v) for k, v in row.items()})
        cal = get_calendar(bond.calendar)
        settle = cal.add_business_days(val, bond.settlement_days)
        cfs = build_cashflows(bond, settle, cal)
    except (TermSheetError, PricingError, ValueError):
        return None
    y = base_yield + rng.uniform(0.0, 0.04) + rng.gauss(0, 0.001)
    if rng.random() < 0.5:
        return {"bond_id": row["bond_id"], "yield_pct": round(y * 100, 6)}
    clean = dirty_price(cfs, y) - cfs.accrued
    return {"bond_id": row["bond_id"], "clean_price": round(clean, 4)}


def make_auction(rng: random.Random, bond_id: str, n_bids: int = 40) -> dict:
    """Bids drawn from a constant-elasticity demand curve plus noise."""
    eps = -rng.uniform(15, 60)          # bond demand is very price-elastic
    ref = rng.uniform(97, 103)
    bids = []
    for k in range(n_bids):
        p = round(ref * (1 + rng.uniform(-0.01, 0.01)), 4)
        q = round(max(1.0, 100 * (p / ref) ** eps * rng.uniform(0.6, 1.4)), 2)
        bids.append({"bidder": f"B{k:03d}", "price": p, "quantity": q})
    total = sum(b["quantity"] for b in bids)
    return {"bond_id": bond_id, "issue_size": round(total * rng.uniform(0.4, 0.9), 2), "bids": bids}


_ADVERSARIAL_ROWS = (
    {"coupon_pct": -1.0},                                   # negative coupon
    {"maturity_date": "2001-01-01"},                        # maturity before issue
    {"day_count": "ACT/999"},                               # unknown convention
    {"frequency": 3},                                       # unsupported frequency
    {"frequency": 2.5},                                     # non-integer frequency
    {"issue_date": "2026-02-30"},                           # impossible date
    {"redemption": 0},                                      # zero redemption
    {"calendar": "MARS"},                                   # unknown calendar
    {"coupon_pct": "nan"},                                  # NaN
    {"amortization": "2027-01-01=150"},                     # redeems more than the bond
    {"call_schedule": "garbage"},                           # unparseable option schedule
    {"put_schedule": "2026-12-31=-100"},                    # negative put price
    {"coupon_basis": "lunar"},                              # unknown coupon basis
)
_ADVERSARIAL_QUOTES = (
    {"clean_price": -5.0}, {"clean_price": 0.0}, {"clean_price": 1e-7},
    {"clean_price": 1e7}, {"yield_pct": 900.0}, {"clean_price": 99, "yield_pct": 5},
    {}, {"clean_price": "abc"},
)


def generate(n: int, seed: int = 7, valuation: date = date(2026, 12, 4),
             adversarial_fraction: float = 0.0, auctions: int = 3) -> tuple[list[dict], dict]:
    rng = random.Random(seed)
    curve = make_curve(rng)
    base = curve[5]["par_yield_pct"] / 100
    rows, quotes = [], []
    for i in range(n):
        row = _random_bond(rng, i, val=valuation)
        rows.append(row)
        q = _quote_for(rng, row, valuation, base)
        if q is not None:
            quotes.append(q)

    n_bad = int(round(n * adversarial_fraction))
    for j in range(n_bad):
        kind = j % 4
        if kind == 0:   # broken term sheet (+ a quote that must be rejected too)
            row = _random_bond(rng, n + j, valuation)
            row.update(_ADVERSARIAL_ROWS[j % len(_ADVERSARIAL_ROWS)])
            rows.append(row)
            quotes.append({"bond_id": row["bond_id"], "clean_price": 100.0})
        elif kind == 1 and rows:  # absurd quote on a valid bond (new id so it is not a duplicate)
            row = dict(_random_bond(rng, n + j, valuation))
            rows.append(row)
            quotes.append({"bond_id": row["bond_id"], **_ADVERSARIAL_QUOTES[j % len(_ADVERSARIAL_QUOTES)]})
        elif kind == 2:  # quote for a bond that does not exist
            quotes.append({"bond_id": f"GHOST{j:05d}", "clean_price": 100.0})
        else:            # already-matured bond
            row = _random_bond(rng, n + j, valuation)
            row["issue_date"] = "2010-01-15"
            row["maturity_date"] = (valuation - timedelta(days=rng.randint(1, 900))).isoformat()
            rows.append(row)
            quotes.append({"bond_id": row["bond_id"], "clean_price": 100.0})

    ids = [r["bond_id"] for r in rows[:n]]
    books = [make_auction(rng, ids[k]) for k in range(min(auctions, len(ids)))]
    market = {"valuation_date": valuation.isoformat(), "curve": curve,
              "holidays": {"IN": []}, "quotes": quotes, "auctions": books}
    return rows, market
