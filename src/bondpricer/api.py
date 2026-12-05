"""JSON API over the engine - the single entry point for every front end.

``handle(route, payload_json) -> response_json`` is called by

* the local web server (``python -m bondpricer serve``), and
* the browser itself on the hosted site, where this same package runs under
  Pyodide (CPython compiled to WebAssembly).

So the website never re-implements finance in JavaScript: every number it
shows comes from the tested Python engine. Responses are plain JSON (dates as
ISO strings, NaN/inf as null) and never raise - bad input comes back as
``{"ok": false, "errors": [...]}`` exactly like the batch pipeline's error records.
"""
from __future__ import annotations

import csv
import io
import json
import math
from datetime import date
from pathlib import Path
from typing import Any

from .elasticity import DemandError, demand_schedule
from .engine import EngineResult, price_book
from .marketdata import parse_bond_rows, parse_bonds_csv, parse_market
from .pricing import clean_price, risk_measures
from .report_html import investor_notes, investor_plan

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "sample"   # overridden under Pyodide
MAX_CSV_BYTES = 5_000_000
MAX_BONDS = 20_000
DEFAULT_INVEST = 10_000.0


class ApiError(ValueError):
    pass


# ------------------------------------------------------------------ helpers
def jsonable(x: Any) -> Any:
    if isinstance(x, dict):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    if isinstance(x, date):
        return x.isoformat()
    if isinstance(x, bool) or x is None or isinstance(x, str):
        return x
    if isinstance(x, int):
        return x
    try:
        f = float(x)                       # numpy scalars included
    except (TypeError, ValueError):
        return str(x)
    return f if math.isfinite(f) else None


def _sample_market() -> dict:
    return json.loads((DATA_DIR / "market.json").read_text(encoding="utf-8"))


def _sample_csv() -> str:
    return (DATA_DIR / "bonds.csv").read_text(encoding="utf-8")


def _invest(payload: dict) -> float:
    v = payload.get("invest", DEFAULT_INVEST)
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ApiError("invest must be a number") from None
    if not (math.isfinite(v) and 0 < v <= 1e12):
        raise ApiError("invest must be between 0 and 10^12")
    return v


def _plan(res: EngineResult, bond_id: str, invest: float) -> dict:
    p = investor_plan(res, bond_id, invest)
    return {"payments": p["payments"], "total": p["total"], "interest": p["interest"],
            "gain": p["gain"], "face": p["face"], "notes": investor_notes(res, bond_id)}


def _curve(res: EngineResult) -> dict:
    c = res.curve
    return {"par": [[i.tenor_years, i.par_yield * 100] for i in c.instruments],
            "zero": [[float(t), float(r) * 100] for t, r in zip(c.times, c.zero_rates)]}


# ------------------------------------------------------------------ routes
def health(_: dict) -> dict:
    from . import __version__
    return {"ok": True, "engine": "bondpricer", "version": __version__}


def sample(_: dict) -> dict:
    text = _sample_csv()
    return {"ok": True, "bonds": list(csv.DictReader(io.StringIO(text))), "bonds_csv": text,
            "market": _sample_market()}


def price(payload: dict) -> dict:
    """Price ONE bond from a term sheet + a clean-price or yield quote."""
    bond = payload.get("bond")
    quote = payload.get("quote") or {}
    if not isinstance(bond, dict):
        raise ApiError("'bond' must be an object of term-sheet fields")
    bond = {k: ("" if v is None else str(v)) for k, v in bond.items()}
    bond.setdefault("bond_id", "MY-BOND")
    if not str(bond.get("bond_id", "")).strip():
        bond["bond_id"] = "MY-BOND"
    invest = _invest(payload)

    bonds, errors = parse_bond_rows([bond])
    raw = payload.get("market") or _sample_market()
    raw = {**raw, "auctions": []}
    if payload.get("valuation_date"):
        raw["valuation_date"] = str(payload["valuation_date"])
    q = {"bond_id": bond["bond_id"]}
    if quote.get("clean_price") not in (None, ""):
        q["clean_price"] = quote["clean_price"]
    elif quote.get("yield_pct") not in (None, ""):
        q["yield_pct"] = quote["yield_pct"]
    else:
        raise ApiError("quote needs clean_price or yield_pct")
    raw["quotes"] = [q]
    market, merr = parse_market(raw)
    errors += merr
    if errors:
        return {"ok": False, "errors": errors}

    res = price_book(bonds, market)
    if not res.rows:
        return {"ok": False, "errors": res.errors}
    row = res.rows[0]
    cfs = res.cashflows[row["bond_id"]]

    # price/yield curve of the maturity scenario around the quoted yield (shows convexity)
    y0 = row["ytm_pct"] / 100.0
    lo, hi = max(-0.05, y0 - 0.03), y0 + 0.03
    grid = [lo + (hi - lo) * i / 60 for i in range(61)]
    curve_pts = [[y * 100, clean_price(cfs, y)] for y in grid]
    # the chart is the maturity scenario, so its tangent needs maturity-scenario risk
    # (row risk is measured to the workout date, which differs for a callable)
    rm = risk_measures(cfs, y0)

    return {"ok": True, "row": row, "plan": _plan(res, row["bond_id"], invest),
            "price_yield": curve_pts,
            "maturity_risk": {"dirty": rm.dirty, "modified_duration": rm.modified_duration,
                              "convexity": rm.convexity, "clean": rm.dirty - cfs.accrued},
            "cashflows_per_100": {
                "dates": cfs.payment_dates, "amounts": cfs.amounts, "principals": cfs.principals},
            "valuation_date": res.valuation_date, "timings_ms": res.timings_ms}


def portfolio(payload: dict) -> dict:
    """Price a whole book (CSV of term sheets + market JSON); defaults to the sample."""
    text = payload.get("bonds_csv") or _sample_csv()
    if len(text.encode("utf-8")) > MAX_CSV_BYTES:
        raise ApiError(f"bonds CSV larger than {MAX_CSV_BYTES // 1_000_000} MB")
    raw = payload.get("market") or _sample_market()
    if not isinstance(raw, dict):
        raise ApiError("market must be a JSON object")
    invest = _invest(payload)

    bonds, errors = parse_bonds_csv(text)
    if len(bonds) > MAX_BONDS:
        raise ApiError(f"at most {MAX_BONDS} bonds per request")
    try:
        market, merr = parse_market(raw)
    except (ValueError, KeyError, TypeError) as exc:
        return {"ok": False, "errors": [{"bond_id": "market.json", "stage": "market", "error": str(exc)}]}
    res = price_book(bonds, market, upstream_errors=errors + merr)

    books = {b.bond_id: b for b in market.auctions}
    auctions = []
    for a in res.auctions:
        a = dict(a)
        book = books.get(a["bond_id"])
        if book is not None:
            try:
                px, cum = demand_schedule(book.bids)
                a["demand"] = [[float(p), float(c)] for p, c in zip(px, cum)]
            except DemandError:
                pass
        auctions.append(a)

    show = res.rows[:200]                 # investor cards for the first 200 bonds
    return {"ok": True, "rows": res.rows, "errors": res.errors, "auctions": auctions,
            "curve": _curve(res), "valuation_date": res.valuation_date,
            "investor": {r["bond_id"]: _plan(res, r["bond_id"], invest) for r in show},
            "timings_ms": res.timings_ms, "n_quotes": res.n_quotes, "n_bonds": len(bonds)}


ROUTES = {"health": health, "sample": sample, "price": price, "portfolio": portfolio}


def handle(route: str, payload_json: str = "{}") -> str:
    """Route a request; always returns JSON, never raises."""
    try:
        fn = ROUTES.get(route)
        if fn is None:
            raise ApiError(f"unknown route {route!r}")
        payload = json.loads(payload_json or "{}")
        if not isinstance(payload, dict):
            raise ApiError("request body must be a JSON object")
        out = fn(payload)
    except (ApiError, ValueError, KeyError, TypeError) as exc:
        out = {"ok": False, "errors": [{"bond_id": "", "stage": "request", "error": str(exc)}]}
    return json.dumps(jsonable(out), ensure_ascii=False, allow_nan=False)
