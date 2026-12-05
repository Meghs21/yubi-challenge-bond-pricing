# Yubi Challenge — Problem 1: High-Precision Bond Pricing Engine

[![docker-build-and-run](https://github.com/Meghs21/yubi-challenge-bond-pricing/actions/workflows/docker.yml/badge.svg)](https://github.com/Meghs21/yubi-challenge-bond-pricing/actions/workflows/docker.yml) [![website](https://github.com/Meghs21/yubi-challenge-bond-pricing/actions/workflows/pages.yml/badge.svg)](https://github.com/Meghs21/yubi-challenge-bond-pricing/actions/workflows/pages.yml)

**Live website: https://meghs21.github.io/yubi-challenge-bond-pricing/**: the tested Python engine running in your browser. No install needed.

A deterministic, vectorized bond pricing engine built for the structures common in Indian corporate debt. It supports SEBI-style day count, actual-days coupons, amortizing principal, and callable/puttable bonds. It turns term sheets and market data into clean/dirty prices, accrued interest, YTM, **yield-to-worst** (with workout date), **XIRR**, duration/convexity/DV01, curve fair value, Z-spread and benchmark spread. It also clears primary-issue bid books and estimates the **price elasticity of demand**.

## One-command run

```bash
make run
# equivalent to:
docker build -t yubi-bond-pricer . && docker run --rm yubi-bond-pricer
```

The container runs **(1)** the full test suite (215 tests), **(2)** the sample portfolio in `data/sample/`, **(3)** a seeded out-of-sample portfolio with 15% deliberately malformed records, and **(4)** a 20,000-bond throughput benchmark. It takes about 90 s on a laptop CPU, and CI enforces a hard 180 s limit.

Without Docker (Python 3.11):

```bash
pip install -r requirements.lock
PYTHONPATH=src python -m pytest
PYTHONPATH=src python -m bondpricer demo --out out
```

### Other commands

```bash
python -m bondpricer price    --bonds data/sample/bonds.csv --market data/sample/market.json --out out/sample [--scalar]
python -m bondpricer generate --n 5000 --seed 9 --adversarial 0.2 --out data/synthetic
python -m bondpricer bench    --n 20000 --seed 11 --out out/benchmark.json
```

## The website

```bash
PYTHONPATH=src python -m bondpricer serve          # http://127.0.0.1:8000
docker run --rm -p 8000:8000 yubi-bond-pricer python -m bondpricer serve --host 0.0.0.0
```

| Page | What it does |
|---|---|
| **Price a bond** | Enter (or pick) a term sheet and a price or yield. It re-prices as you type and shows YTM, yield-to-worst + workout, XIRR, an investor card ("invest ₹10,000 → these payments on these dates", with plain-English notes on calls, puts, amortization, record dates), advisor risk (duration, convexity, DV01, Z-spread, rich/cheap) and a **what-if yield slider** on the engine's price/yield curve against the duration line (the gap is convexity). |
| **Portfolio** | Drop in your own `bonds.csv` (+ optional `market.json`) or use the sample. Investor cards, a sortable advisor table (click a bond to open it in the calculator), CSV download, and **every refused input with its reason**. |
| **Market & auctions** | Par vs bootstrapped zero curve; the auction bid book as a demand curve with issue size and cut-off; bid-to-cover, demand elasticity ± s.e., allotments. |
| **How it works** | Method, formulas, what the tests prove, benchmarks. |

**No finance in JavaScript.** Every page calls one function, `bondpricer.api.handle(route, json)`:

- **Locally**, `serve` (standard library only, no new dependency) answers `POST /api/<route>`.
- **On the hosted site** (GitHub Pages, built by `python -m bondpricer site`) there is no server. The page loads this same package plus NumPy into **Pyodide** (CPython on WebAssembly) and calls `handle` in the browser, so uploaded files never leave the device.

Tests pin the contract:
- the single-bond route returns *exactly* the batch pipeline's row for every sample bond
- price/yield curves are monotone and convex, and lie above the duration tangent
- bad requests come back as error records and never raise, and no NaN reaches JSON
- the server refuses path traversal and oversized bodies
- the static build contains every file the browser engine loads

In-browser and server results were compared field by field on the sample book: **max difference 0**. Running in WebAssembly also surfaced a real bug: index arrays were `int64`, which 32-bit WASM's `bincount` refuses. They are now `np.intp`, identical on 64-bit.

Every `price` run also writes a static `report.html` (investor + advisor views) next to the CSV/JSON.

## Execution flow

```
bonds.csv ──► term-sheet validation ──┐            (bad rows → errors.json, batch continues)
                                      ▼
market.json ─► curve bootstrap ─► per quote: settlement (T+n, holiday calendar)
                 (par → zeros)       └─► coupon schedule (backward from maturity, stubs, EOM)
                                          └─► cashflows + accrued (ex-coupon, amortization aware)
                                               └─► scenarios: maturity + every future call / put date
                                                   │
                 FlatBook: all cashflows of all scenarios of all bonds in contiguous float64 arrays
                                                   ▼
   vectorized safeguarded Newton: price ⇄ yield per scenario → YTW / best put │ XIRR │ Z-spread
                                   risk to workout │ curve fair value
                                                   ▼
             auction clearing + constant-elasticity demand fit (per bid book)
                                                   ▼
   out/pricing_report.{csv,json}  report.html  errors.json  auctions.json  summary.json  benchmark.json
```

## Source layout

| Module | Responsibility |
|---|---|
| `daycount.py` | ACT/365F, ACT/360, 30/360 (ISDA), 30E/360, ACT/ACT-ISDA, ACT/ACT-ICMA, ACT/ACT-SEBI |
| `bizdays.py` | Rule-based holiday calendars (+ runtime holidays), F / MF / P / MP / unadjusted, T+n |
| `schedule.py` | Coupon schedule: backward generation anchored to maturity, short first stub, EOM, truncation at settlement |
| `instruments.py` | `FixedRateBond` term sheet: coupon basis, amortization, call/put schedules, strict validation |
| `pricing.py` | **Scalar reference pricer** (the oracle): cashflows incl. workout scenarios, accrued, price⇄yield, XIRR, risk, Z-spread |
| `batch.py` | **Vectorized kernels** (structure-of-arrays + `bincount`), bracketed Newton across all scenarios at once, XIRR |
| `curve.py` | Par-yield bootstrap, log-linear discount factors, flat-forward extrapolation |
| `elasticity.py` | Uniform-price auction clearing, demand schedule, log-log elasticity fit, arc elasticity |
| `engine.py` | Pipeline orchestration, option scenarios → yield-to-worst, per-bond failure isolation, stage timings |
| `marketdata.py` / `report.py` | Input loading and validation / CSV + JSON output |
| `report_html.py` | Investor & advisor HTML report: rupee cash-flow plan, plain-English option notes, inline SVG charts |
| `api.py` / `server.py` | JSON API used by every front end; stdlib web server + static-site builder |
| `web/` | The website (HTML/CSS/JS, no build step); renders only, never prices |
| `synth.py` / `bench.py` | Seeded synthetic + adversarial data generator / benchmark harness |

## Inputs

**`bonds.csv`**: `bond_id, issue_date, maturity_date, coupon_pct, frequency (1|2|4|12), day_count, bdc, calendar (WEEKENDS|IN|NONE), eom, redemption, settlement_days, ex_coupon_days, coupon_basis (fixed|actual), amortization, call_schedule, put_schedule`

Schedules use `DATE=VALUE;DATE=VALUE`, and every date must be a coupon date. Amortization values are % of original face. Call and put values are the price per 100 outstanding. Example: `call_schedule = 2027-09-30=101;2029-09-30=100`.

**`market.json`**: `valuation_date`, `curve` (par instruments: `tenor_years, par_yield_pct, frequency`), `holidays` (extra dates per calendar), `quotes` (each has **exactly one** of `clean_price` / `yield_pct`), `auctions` (`issue_size`, `bids[{bidder, price, quantity}]`).

## Conventions (all prices per 100 face)

* Yield pricing follows the ICMA street convention: `Dirty = Σ CFᵢ/(1+y/f)^(w+i)`, with `w = measure(settle, next)/measure(notional_start, next)`.
* Accrued interest is `C_period × measure(start, settle)/measure(start, end)`. Under ex-coupon it is negative and the coupon is dropped.
* With `coupon_basis=fixed`, regular coupons are exactly `100·c/f` and a short first stub is pro-rated against its notional regular period. With `actual`, each coupon is `100·c·yearfrac(period)`.
* ACT/ACT-SEBI divides actual days by 365, or by 366 when the period contains an accruing 29 February (start ≤ 29 Feb < end). This is my reading of SEBI's uniform convention.
* Amortization: coupons accrue on the outstanding notional, and partial redemptions are paid at par with that period's coupon. Prices are per 100 **original** face, and `factor` = outstanding / original.
* Options: each future exercise date is a scenario redeemed at its exercise price. YTW = min over {maturity, calls}. A yield quote is priced to worst. `best_put_yield` = max over puts. Risk is measured to the workout date. OAS is not modelled.
* XIRR is the annual effective rate on adjusted payment dates (ACT/365), the same measure as Excel's XIRR.
* Curve pricing discounts at **adjusted payment dates** with ACT/365F time and continuously compounded zeros.

## Tests (`tests/`)

Unit tests cover day counts (including the ISDA ACT/ACT example), calendars and schedules. The invariant tests check:

* par bond = 100 on coupon dates for every convention × frequency
* an amortizer at y = coupon prices at its outstanding principal
* YTW ≤ YTM on every random bond, and YTW equals an independently recomputed minimum
* XIRR closed form for a 1-year zero, and XIRR equals the effective annual rate
* price⇄yield round-trip ≤ 1e-10
* strict monotonicity and convexity of price in yield
* duration and convexity vs finite differences
* a 50-digit `Decimal` oracle (≤ 1e-10)
* vector-scalar parity
* bitwise determinism
* the curve reprices every input to par
* auction no-over-allocation (25 random books)
* every quote is accounted for exactly once (priced or rejected)

Adversarial tests feed NaNs, negative or absurd prices, impossible dates, unknown conventions, ghost bonds, duplicates and matured bonds. They check that the engine never crashes.
