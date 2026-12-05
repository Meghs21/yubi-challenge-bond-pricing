"""End-to-end engine invariants, adversarial inputs, demand elasticity & auctions."""
import json
import math
import random
from pathlib import Path

import numpy as np
import pytest

from bondpricer.bizdays import get_calendar
from bondpricer.elasticity import (Bid, DemandError, arc_elasticity, clear_auction,
                                   demand_schedule, fit_demand)
from bondpricer.engine import price_book
from bondpricer.instruments import FixedRateBond, TermSheetError
from bondpricer.marketdata import load_bonds, load_market, parse_market
from bondpricer.pricing import build_cashflows, dirty_price
from bondpricer.synth import generate

SAMPLE = Path(__file__).resolve().parents[1] / "data" / "sample"


def _load_synthetic(n, seed, adv):
    rows, raw = generate(n, seed=seed, adversarial_fraction=adv)
    bonds, errs = [], []
    for r in rows:
        try:
            bonds.append(FixedRateBond.from_mapping({k: str(v) for k, v in r.items()}))
        except TermSheetError as exc:
            errs.append(str(exc))
    market, merrs = parse_market(json.loads(json.dumps(raw)))
    return bonds, market, errs, merrs


def _check_row_invariants(res, bonds_by_id, market):
    def b_date(bond_id):
        return bonds_by_id[bond_id].maturity_date.isoformat()

    for r in res.rows:
        vals = [v for v in r.values() if isinstance(v, float)]
        assert all(math.isfinite(v) for v in vals), r["bond_id"]
        assert r["dirty_price"] == pytest.approx(r["clean_price"] + r["accrued_interest"], abs=1e-9)
        assert r["dirty_price"] > 0 and r["modified_duration"] >= 0 and r["convexity"] >= 0
        assert r["ytw_pct"] <= r["ytm_pct"] + 1e-9                  # worst case includes maturity
        assert r["workout_type"] in ("maturity", "call") and 0 < r["factor"] <= 1
        if r["best_put_yield_pct"] is not None:
            assert r["best_put_date"] < b_date(r["bond_id"])
        b = bonds_by_id[r["bond_id"]]
        cal = get_calendar(b.calendar, market.holidays.get(b.calendar, ()))
        cfs = build_cashflows(b, cal.add_business_days(market.valuation_date, b.settlement_days), cal)
        assert dirty_price(cfs, r["ytm_pct"] / 100) == pytest.approx(r["dirty_price"], abs=1e-9)


def test_sample_portfolio_end_to_end():
    bonds, be = load_bonds(SAMPLE / "bonds.csv")
    market, me = load_market(SAMPLE / "market.json")
    res = price_book(bonds, market)
    engine_errs = [e for e in res.errors if e["stage"] != "term_sheet"]
    assert len(res.rows) + len(engine_errs) == res.n_quotes          # every quote accounted once
    assert len(be) == 1 and len(me) == 1                               # broken row + zero-price quote
    assert {e["bond_id"] for e in engine_errs} == {"BROKEN-TERMSHEET", "GHOST-BOND"}
    _check_row_invariants(res, {b.bond_id: b for b in bonds}, market)
    excpn = next(r for r in res.rows if r["bond_id"] == "EXCPN-2030")
    assert excpn["ex_coupon"] and excpn["accrued_interest"] < 0
    a = res.auctions[0]
    assert a["total_allotted"] == pytest.approx(10000) and a["demand_elasticity"] < 0


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_adversarial_out_of_sample_never_crashes(seed):
    bonds, market, terr, merr = _load_synthetic(600, seed, adv=0.3)
    res = price_book(bonds, market)
    engine_errs = [e for e in res.errors if e["stage"] != "term_sheet"]
    assert len(res.rows) + len(engine_errs) == res.n_quotes
    assert terr and merr                                    # adversarial rows were generated
    priced = {r["bond_id"] for r in res.rows}
    assert not any(i.startswith("GHOST") for i in priced)
    assert len(priced) == len(res.rows)                     # no bond priced twice
    _check_row_invariants(res, {b.bond_id: b for b in bonds}, market)


def test_vectorized_and_scalar_engines_agree():
    bonds, market, _, _ = _load_synthetic(300, 42, adv=0.1)
    assert any(b.call_schedule for b in bonds) and any(b.amortization for b in bonds)
    v = price_book(bonds, market, vectorized=True)
    s = price_book(bonds, market, vectorized=False)
    assert [r["bond_id"] for r in v.rows] == [r["bond_id"] for r in s.rows]
    for a, b in zip(v.rows, s.rows):
        assert (a["workout_type"], a["workout_date"]) == (b["workout_type"], b["workout_date"])
        for k in ("clean_price", "ytm_pct", "ytw_pct", "xirr_pct", "modified_duration", "convexity",
                  "curve_fair_clean"):
            if a[k] is None or b[k] is None:
                assert a[k] == b[k], (a["bond_id"], k)
            else:
                assert a[k] == pytest.approx(b[k], abs=1e-8), (a["bond_id"], k)


def test_engine_output_is_deterministic():
    bonds, market, _, _ = _load_synthetic(300, 8, adv=0.1)
    a, b = price_book(bonds, market), price_book(bonds, market)
    assert json.dumps(a.rows) == json.dumps(b.rows) and a.errors == b.errors


def test_duplicate_bonds_and_quotes():
    bonds, market, _, _ = _load_synthetic(20, 3, adv=0.0)
    q0 = market.quotes[0]
    market2 = parse_market({"valuation_date": "2026-12-04",
                            "curve": [{"tenor_years": 1, "par_yield_pct": 6}],
                            "quotes": [{"bond_id": q0.bond_id, "yield_pct": 7}] * 2})[0]
    res = price_book(bonds + [bonds[0]], market2)
    stages = sorted(e["stage"] for e in res.errors)
    assert stages == ["quote", "term_sheet"] and len(res.rows) == 1


def test_market_structure_errors():
    with pytest.raises(ValueError):
        parse_market({"curve": [{"tenor_years": 1, "par_yield_pct": 6}]})
    with pytest.raises(ValueError):
        parse_market({"valuation_date": "2026-12-04", "curve": []})


# ------------------------------------------------------------------ demand
def test_constant_elasticity_recovered_exactly():
    p = np.linspace(98, 102, 9)
    q = 5e40 * p ** -20.0
    fit = fit_demand(p, q)
    assert fit.elasticity == pytest.approx(-20.0, abs=1e-9) and fit.r_squared == pytest.approx(1.0)
    assert fit.clearing_price(fit.quantity_at(100.0)) == pytest.approx(100.0, rel=1e-12)


def test_arc_elasticity():
    assert arc_elasticity(100, 1000, 101, 900) == pytest.approx((-100 / 950) / (1 / 100.5))
    with pytest.raises(DemandError):
        arc_elasticity(1, 1, 1, 2)


@pytest.mark.parametrize("seed", range(25))
def test_auction_allocation_invariants(seed):
    rng = random.Random(seed)
    bids = [Bid(f"b{i}", round(rng.uniform(98, 102), rng.choice([1, 2])), rng.uniform(1, 500))
            for i in range(rng.randint(1, 60))]
    size = rng.uniform(10, 1.5 * sum(b.quantity for b in bids))
    res = clear_auction(bids, size)
    assert res.total_allotted == pytest.approx(min(size, res.total_demand), rel=1e-12)
    for b in bids:
        got = res.allotments[b.bidder]
        assert -1e-12 <= got <= b.quantity * (1 + 1e-12)           # no over-allocation
        if b.price > res.cutoff_price:
            assert got == pytest.approx(b.quantity)                # strictly better bids fill fully
        if b.price < res.cutoff_price:
            assert got == 0.0                                      # worse bids get nothing
    prices, cum = demand_schedule(bids)
    assert np.all(np.diff(prices) < 0) and np.all(np.diff(cum) > 0)  # downward-sloping demand


@pytest.mark.parametrize("bids,size", [
    ([], 10), ([Bid("a", -1, 5)], 10), ([Bid("a", 100, 0)], 10),
    ([Bid("a", 100, 5), Bid("a", 99, 5)], 10), ([Bid("a", 100, 5)], 0),
])
def test_auction_rejects_bad_books(bids, size):
    with pytest.raises(DemandError):
        clear_auction(bids, size)


def test_demand_fit_rejects_degenerate_input():
    with pytest.raises(DemandError):
        fit_demand([100, 101], [5, 4])
    with pytest.raises(DemandError):
        fit_demand([100, 100, 100], [5, 4, 3])
    with pytest.raises(DemandError):
        fit_demand([100, 101, -1], [5, 4, 3])
