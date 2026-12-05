# Yubi Challenge — Problem 1: High-Precision Bond Pricing Engine

[![docker-build-and-run](https://github.com/Meghs21/yubi-challenge-bond-pricing/actions/workflows/docker.yml/badge.svg)](https://github.com/Meghs21/yubi-challenge-bond-pricing/actions/workflows/docker.yml)

A deterministic, vectorized fixed-rate bond pricing engine. It turns term sheets and market data into clean/dirty prices, accrued interest, yield-to-maturity, duration/convexity/DV01, curve fair value, Z-spread and benchmark spread. It also clears primary-issue bid books and estimates the **price elasticity of demand**.

## One-command run

```bash
make run
# equivalent to:
docker build -t yubi-bond-pricer . && docker run --rm yubi-bond-pricer
```

The container runs **(1)** the full test suite (135 tests), **(2)** the sample portfolio in `data/sample/`, **(3)** a seeded out-of-sample portfolio with 15% deliberately malformed records, and **(4)** a 20,000-bond throughput benchmark. It takes about 70 s on a laptop CPU.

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

## Execution flow

```
bonds.csv ──► term-sheet validation ──┐            (bad rows → errors.json, batch continues)
                                      ▼
market.json ─► curve bootstrap ─► per quote: settlement (T+n, holiday calendar)
                 (par → zeros)       └─► coupon schedule (backward from maturity, stubs, EOM)
                                          └─► future cashflows + accrued interest (ex-coupon aware)
                                                   │
                         FlatBook: all cashflows of all bonds in contiguous float64 arrays
                                                   ▼
             vectorized safeguarded Newton: price ⇄ yield, Z-spread │ risk │ curve fair value
                                                   ▼
             auction clearing + constant-elasticity demand fit (per bid book)
                                                   ▼
   out/pricing_report.{csv,json}  errors.json  auctions.json  summary.json  benchmark.json
```

## Source layout

| Module | Responsibility |
|---|---|
| `daycount.py` | ACT/365F, ACT/360, 30/360 (ISDA), 30E/360, ACT/ACT-ISDA, ACT/ACT-ICMA |
| `bizdays.py` | Rule-based holiday calendars (+ runtime holidays), F / MF / P / MP / unadjusted, T+n |
| `schedule.py` | Coupon schedule: backward generation anchored to maturity, short first stub, EOM, truncation at settlement |
| `instruments.py` | `FixedRateBond` term sheet + strict validation / CSV parsing |
| `pricing.py` | **Scalar reference pricer** (the oracle): cashflows, accrued, price⇄yield, risk, Z-spread |
| `batch.py` | **Vectorized kernels** (structure-of-arrays + `bincount`), bracketed Newton across all bonds at once |
| `curve.py` | Par-yield bootstrap, log-linear discount factors, flat-forward extrapolation |
| `elasticity.py` | Uniform-price auction clearing, demand schedule, log-log elasticity fit, arc elasticity |
| `engine.py` | Pipeline orchestration, per-bond failure isolation, stage timings |
| `marketdata.py` / `report.py` | Input loading and validation / CSV + JSON output |
| `synth.py` / `bench.py` | Seeded synthetic + adversarial data generator / benchmark harness |

## Inputs

**`bonds.csv`**: `bond_id, issue_date, maturity_date, coupon_pct, frequency (1|2|4|12), day_count, bdc, calendar (WEEKENDS|IN|NONE), eom, redemption, settlement_days, ex_coupon_days`

**`market.json`**: `valuation_date`, `curve` (par instruments: `tenor_years, par_yield_pct, frequency`), `holidays` (extra dates per calendar), `quotes` (each has **exactly one** of `clean_price` / `yield_pct`), `auctions` (`issue_size`, `bids[{bidder, price, quantity}]`).

## Conventions (all prices per 100 face)

* Yield pricing follows the ICMA street convention: `Dirty = Σ CFᵢ/(1+y/f)^(w+i)`, with `w = measure(settle, next)/measure(notional_start, next)`.
* Accrued interest is `C_period × measure(start, settle)/measure(start, end)`. Under ex-coupon it is negative and the coupon is dropped.
* Regular coupons are exactly `100·c/f`. A short first stub is pro-rated against its notional regular period.
* Curve pricing discounts at **adjusted payment dates** with ACT/365F time and continuously compounded zeros.

## Tests (`tests/`)

Unit tests cover day counts (including the ISDA ACT/ACT example), calendars and schedules. The invariant tests check:

* par bond = 100 on coupon dates for every convention × frequency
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
