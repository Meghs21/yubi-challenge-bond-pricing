"""The HTML report must be faithful to the engine: same bonds, same money, no
injected markup, no NaNs leaking into what an investor reads."""
from __future__ import annotations

import math
from datetime import date
from pathlib import Path

import pytest

from bondpricer.engine import price_book
from bondpricer.marketdata import load_bonds, load_market
from bondpricer.report_html import inr, investor_plan, render_html

DATA = Path(__file__).resolve().parents[1] / "data" / "sample"


@pytest.fixture(scope="module")
def sample():
    bonds, be = load_bonds(DATA / "bonds.csv")
    market, me = load_market(DATA / "market.json")
    return price_book(bonds, market, upstream_errors=be + me)


@pytest.fixture(scope="module")
def page(sample):
    return render_html(sample)


def test_every_priced_bond_and_every_reject_is_shown(sample, page):
    for r in sample.rows:
        assert r["bond_id"] in page
    for e in sample.errors:
        assert e["stage"] in page


def test_no_nan_or_inf_reaches_the_page(page):
    for bad in (">nan", "nan%", ">inf", "inf%", "None"):
        assert bad not in page


def test_principal_plus_coupon_equals_cashflow(sample):
    for cfs in sample.cashflows.values():
        assert len(cfs.principals) == len(cfs.amounts)
        for a, p in zip(cfs.amounts, cfs.principals):
            assert 0.0 <= p <= a + 1e-12


def test_investor_money_is_the_engine_cashflows_scaled(sample):
    invest = 10_000.0
    for r in sample.rows:
        plan = investor_plan(sample, r["bond_id"], invest)
        cfs = sample.cashflows[r["bond_id"]]
        assert plan["total"] == pytest.approx(sum(cfs.amounts) * invest / r["dirty_price"], rel=1e-12)
        assert sum(p["principal"] for p in plan["payments"]) == pytest.approx(
            sum(cfs.principals) * invest / r["dirty_price"], rel=1e-12)
        # discounting the rupee flows at the bond's XIRR gives back exactly what was invested
        y = r["xirr_pct"] / 100
        pv = sum(p["total"] * (1 + y) ** -((p["date"] - date.fromisoformat(r["settlement_date"])).days / 365)
                 for p in plan["payments"])
        assert pv == pytest.approx(invest, rel=1e-8)


def test_bullet_bond_returns_full_face_as_principal(sample):
    r = next(r for r in sample.rows if not sample.bonds[r["bond_id"]].amortization
             and r["workout_type"] == "maturity" and sample.bonds[r["bond_id"]].redemption == 100.0)
    plan = investor_plan(sample, r["bond_id"], 10_000.0)
    principal = sum(p["principal"] for p in plan["payments"])
    assert principal == pytest.approx(plan["face"] * r["factor"], rel=1e-12)


def test_callable_worst_case_is_explained(sample, page):
    calls = [r for r in sample.rows if r["workout_type"] == "call"]
    assert calls, "sample should contain a bond that works out to a call"
    assert "worst case" in page


def test_input_strings_are_escaped(sample):
    hostile = '<script>alert(1)</script>'
    r0 = sample.rows[0]
    old = r0["bond_id"]
    try:
        sample.rows[0] = {**r0, "bond_id": hostile}
        sample.bonds[hostile] = sample.bonds[old]
        sample.cashflows[hostile] = sample.cashflows[old]
        sample.errors.append({"bond_id": hostile, "stage": "parse", "error": "<img src=x onerror=1>"})
        html = render_html(sample)
    finally:
        sample.rows[0] = r0
        sample.bonds.pop(hostile)
        sample.cashflows.pop(hostile)
        sample.errors.pop()
    assert "<script>" not in html and "<img" not in html
    assert "&lt;script&gt;" in html


@pytest.mark.parametrize("x,expected", [
    (0, "₹0"), (999, "₹999"), (1000, "₹1,000"), (12345, "₹12,345"), (123456, "₹1,23,456"),
    (1234567.891, "₹12,34,568"), (-25000, "-₹25,000"), (10000000, "₹1,00,00,000"),
])
def test_indian_digit_grouping(x, expected):
    assert inr(x) == expected


def test_indian_grouping_keeps_decimals():
    assert inr(123456.5, 2) == "₹1,23,456.50"
    assert not math.isnan(float(inr(1.0, 2)[1:]))
