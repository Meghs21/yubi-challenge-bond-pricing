"""The website's contract: the JSON API is the engine (same numbers as the batch
pipeline), never raises, never emits NaN, and the server/static build expose
exactly the files the in-browser engine needs - and nothing outside them."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pytest

from bondpricer import api
from bondpricer.batch import FlatBook
from bondpricer.server import Handler, build_site, engine_manifest
from http.server import ThreadingHTTPServer

DATA = Path(__file__).resolve().parents[1] / "data" / "sample"


def call(route, payload=None):
    raw = api.handle(route, json.dumps(payload or {}))
    return json.loads(raw)            # strict JSON: would fail on NaN/Infinity tokens


@pytest.fixture(scope="module")
def sample():
    return call("sample")


@pytest.fixture(scope="module")
def book():
    return call("portfolio")


# ------------------------------------------------------------------ API = engine
def test_single_bond_route_matches_batch_pipeline_exactly(sample, book):
    quotes = {}
    for q in sample["market"]["quotes"]:          # engine keeps the FIRST of duplicate quotes
        quotes.setdefault(q["bond_id"], q)
    by_id = {r["bond_id"]: r for r in book["rows"]}
    checked = 0
    for b in sample["bonds"]:
        if b["bond_id"] not in by_id:
            continue
        q = {k: v for k, v in quotes[b["bond_id"]].items() if k != "bond_id"}
        r = call("price", {"bond": b, "quote": q})
        assert r["ok"], r
        for k, v in by_id[b["bond_id"]].items():
            assert r["row"][k] == v, (b["bond_id"], k)
        checked += 1
    assert checked == len(book["rows"]) == 16


def test_price_yield_curve_is_decreasing_convex_and_above_duration_line(sample):
    for b in sample["bonds"]:
        if b["bond_id"] in ("BROKEN-TERMSHEET",):
            continue
        r = call("price", {"bond": b, "quote": {"yield_pct": 7.0}})
        assert r["ok"]
        pts = r["price_yield"]
        ys, ps = np.array([p[0] for p in pts]), np.array([p[1] for p in pts])
        assert np.all(np.diff(ps) < 0)                       # monotone
        assert np.all(np.diff(ps, 2) > -1e-9)               # convex
        mr, y0 = r["maturity_risk"], r["row"]["ytm_pct"]
        tangent = mr["clean"] - mr["modified_duration"] * mr["dirty"] * (ys - y0) / 100
        assert np.all(ps >= tangent - 1e-9)                  # convexity: curve above tangent


def test_investor_amount_scales(sample):
    b = next(x for x in sample["bonds"] if x["bond_id"] == "GOV-IN-2034")
    a = call("price", {"bond": b, "quote": {"clean_price": 103.1}, "invest": 10_000})
    c = call("price", {"bond": b, "quote": {"clean_price": 103.1}, "invest": 25_000})
    assert c["plan"]["total"] == pytest.approx(2.5 * a["plan"]["total"], rel=1e-12)


# ------------------------------------------------------------------ never raises
@pytest.mark.parametrize("route,body", [
    ("nope", "{}"), ("price", "not json"), ("price", "[1,2]"), ("price", "{}"),
    ("price", json.dumps({"bond": {"bond_id": "X"}, "quote": {"clean_price": 100}})),
    ("price", json.dumps({"bond": {"bond_id": "X", "issue_date": "2025-01-01", "maturity_date": "2030-01-01",
                                   "coupon_pct": "7", "frequency": "2", "day_count": "30/360"},
                          "quote": {"clean_price": -5}})),
    ("price", json.dumps({"bond": {"bond_id": "X", "issue_date": "2025-01-01", "maturity_date": "2030-01-01",
                                   "coupon_pct": "7", "frequency": "2", "day_count": "30/360"},
                          "quote": {"yield_pct": 7}, "invest": "lots"})),
    ("portfolio", json.dumps({"market": {"valuation_date": "bad"}})),
    ("portfolio", json.dumps({"market": [1]})),
])
def test_bad_requests_come_back_as_error_records(route, body):
    out = json.loads(api.handle(route, body))
    assert out["ok"] is False and out["errors"] and all("error" in e for e in out["errors"])


def test_garbage_upload_prices_nothing_and_says_why():
    out = call("portfolio", {"bonds_csv": "garbage\n,,,\n"})
    assert out["ok"] and out["rows"] == []
    assert {e["stage"] for e in out["errors"]} >= {"term_sheet", "quote"}


def test_uploaded_book_isolates_bad_rows(sample):
    text = sample["bonds_csv"] + "EVIL<script>,2030-01-01,2020-01-01,7,2,30/360,,,,,,,,,,\n"
    out = call("portfolio", {"bonds_csv": text})
    assert out["ok"] and len(out["rows"]) == 16
    assert any(e["bond_id"] == "EVIL<script>" and e["stage"] == "term_sheet" for e in out["errors"])


def test_jsonable_has_no_nan_and_iso_dates():
    from datetime import date
    out = api.jsonable({"a": float("nan"), "b": np.float64(1.5), "c": date(2026, 1, 2), "d": (1, np.inf)})
    assert out == {"a": None, "b": 1.5, "c": "2026-01-02", "d": [1, None]}


def test_index_arrays_use_platform_int():
    """WebAssembly is 32-bit: index arrays must be intp or bincount refuses them in the browser."""
    from bondpricer.pricing import CashflowSet
    from datetime import date
    from bondpricer.schedule import Period
    p = Period(date(2026, 1, 1), date(2026, 7, 1), date(2026, 1, 1), date(2026, 7, 1), False)
    cfs = CashflowSet("X", 2, date(2026, 1, 1), date(2026, 7, 1), (100.0,), (1.0,), (0.5,),
                      (date(2026, 7, 1),), 0.0, False, p)
    assert FlatBook.from_cashflow_sets([cfs]).idx.dtype == np.intp


# ------------------------------------------------------------------ server & static build
@pytest.fixture(scope="module")
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.headers.get("Content-Type"), r.read()


def test_server_serves_site_engine_and_api(server):
    assert get(server + "/")[0] == 200 and b"bondpricer" in get(server + "/")[2]
    manifest = json.loads(get(server + "/engine/manifest.json")[2])
    assert "api.py" in manifest["files"]
    for f in manifest["files"]:
        assert get(f"{server}/engine/bondpricer/{f}")[0] == 200
    req = urllib.request.Request(server + "/api/portfolio", data=b"{}", method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        assert json.loads(r.read())["ok"] is True


@pytest.mark.parametrize("path", ["/../README.md", "/engine/bondpricer/../../../README.md",
                                  "/data/sample/../../Dockerfile", "/%2e%2e/Dockerfile", "/nope.html"])
def test_server_refuses_paths_outside_its_mounts(server, path):
    with pytest.raises(urllib.error.HTTPError) as ei:
        get(server + path)
    assert ei.value.code == 404


def test_server_rejects_oversized_body(server):
    req = urllib.request.Request(server + "/api/portfolio", data=b"x" * 10, method="POST",
                                 headers={"Content-Length": str(api.MAX_CSV_BYTES + 2_000_000)})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except (ConnectionError, urllib.error.URLError):
        code = 413                    # server closed the connection after refusing
    assert code == 413


def test_static_build_contains_everything_the_browser_engine_loads(tmp_path):
    out = build_site(tmp_path / "site")
    manifest = json.loads((out / "engine" / "manifest.json").read_text())
    assert manifest == engine_manifest()
    for f in manifest["files"]:
        assert (out / "engine" / "bondpricer" / f).is_file()
    for f in manifest["data"]:
        assert (out / "data" / "sample" / f).read_bytes() == (DATA / f).read_bytes()
    for f in ("index.html", "app.js", "engine.js", "charts.js", "styles.css", ".nojekyll"):
        assert (out / f).is_file()
