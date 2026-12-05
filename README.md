# Yubi Challenge — Problem 1: High-Precision Bond Pricing Engine

[![docker-build-and-run](https://github.com/Meghs21/yubi-challenge-bond-pricing/actions/workflows/docker.yml/badge.svg)](https://github.com/Meghs21/yubi-challenge-bond-pricing/actions/workflows/docker.yml)

A deterministic, vectorized bond pricing engine built for the structures common in Indian corporate debt. It supports SEBI-style day count, actual-days coupons, amortizing principal, and callable/puttable bonds. It turns term sheets and market data into clean/dirty prices, accrued interest, YTM, **yield-to-worst** (with workout date), **XIRR**, duration/convexity/DV01, curve fair value, Z-spread and benchmark spread. It also clears primary-issue bid books and estimates the **price elasticity of demand**.

## One-command run

```bash
make run
# equivalent to:
docker build -t yubi-bond-pricer . && docker run --rm yubi-bond-pricer
```

The container runs **(1)** the full test suite (191 tests), **(2)** the sample portfolio in `data/sample/`, **(3)** a seeded out-of-sample portfolio with 15% deliberately malformed records, and **(4)** a 20,000-bond throughput benchmark. It takes about 90 s on a laptop CPU, and CI enforces a hard 180 s limit.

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

### The report a person actually reads: `report.html`

Every `price` / `demo` run also writes a self-contained `out/sample/report.html` (no network, no JS dependencies), styled after Yubi's public visual language. It is a candidate demo, not a Yubi product, and uses no logos.

- **For investors.** Each bond answers "I invest ₹10,000 today: what lands in my account, and when?" It shows the return p.a. (XIRR), the rupee total, a stacked interest/principal payment chart with a payment calendar, and plain-English notes: *"The issuer can repay early on 30 Sep 2027 … Plan for 5.90%"*, early principal on amortizers, put dates, record-date (ex-coupon) effects, premium/discount.
- **For advisors & desks.** A portfolio table (clean, accrued, YTM, yield-to-worst + workout, XIRR, duration, DV01, Z-spread, rich/cheap vs curve, outstanding factor), the par vs bootstrapped zero curve, auction cut-off / bid-to-cover / demand elasticity, and **every rejected input with its reason**.

The rupee figures are the engine's own cash flows scaled by `invest / dirty`. Tests check that discounting them at the reported XIRR returns exactly ₹10,000 and that input strings are HTML-escaped.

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
