**Submission Header:** Problem 1 – High-Precision Bond Pricing Engine
**Candidate Name:** Meghna Mandawra
**Institution & Roll Identifier:** VIT Chennai | 23BAI1196
**GitHub Repository Link:** https://github.com/Meghs21/yubi-challenge-bond-pricing
**Target Commit Hash:** `65f049daadf0a3500088ec89b561e5fca8dbd9a8` (code-complete commit; the next commit only records this hash)

## 1. Problem Definition
Price fixed-income instruments deterministically and at scale. That includes the structures common in Indian corporate debt: SEBI-style day count, actual-days coupons, amortization, and call/put options. The engine must honour every term-sheet convention, derive cash flows, and produce prices, yields, risk and spreads. It must also quantify price elasticity of demand. Bad inputs must never corrupt a batch.

## 2. Solution Approach
1. The user supplies `bonds.csv` and `market.json` (par curve, quotes, bid books) and runs `make run`.
2. Each quote (clean price or yield) settles at T+n on its holiday calendar, and its schedule, accrued interest and redemption scenarios are built.
3. Outputs: clean/dirty price, accrued, YTM, **yield-to-worst with workout date**, best put yield, **XIRR**, duration/convexity/DV01 to workout, curve fair value, Z-spread, benchmark spread and factor. Bid books give the auction cut-off, allotments and demand elasticity.
4. Rejects go to `errors.json` with stage and reason.

**Trade-offs:** I keep a scalar reference pricer beside the vectorized kernel, so every result has an oracle. I chose float64 over Decimal: a 50-digit oracle test bounds the error at ≤1e-10 per 100 face, at about 100× the speed.

## 3. User Interface
CLI (`price`, `generate`, `bench`, `demo`) with a console table plus CSV/JSON reports.

## 4. System Architecture & Technical Approach
- **Yield (ICMA):** `Dirty(y) = Σ CFᵢ(1+y/f)^-(w+i)`. All day counts use one ratio API, so a regular period is exactly 1. Six standard conventions are supported, plus **ACT/ACT-SEBI** (365, or 366 when 29 Feb accrues).
- **Coupons:** `fixed` (c/f) or `actual` (c × period year-fraction). Amortization pays coupons on the outstanding notional.
- **Options as scenarios:** each future call/put date is another cash-flow set, truncated and redeemed at the exercise price. All scenarios share one flat array and one vectorized Newton pass. YTW = min over {maturity, calls}; a yield quote prices to worst.
- **XIRR:** the same kernel with exponent = ACT/365 time to the *adjusted* payment date.
- **Throughput:** structure-of-arrays plus `np.bincount`. Bracketed Newton runs on all scenarios at once from a closed-form seed, and converged entries freeze.
- **Curve:** a par bootstrap with log-linear discount factors.
- **Elasticity:** yield elasticity `−D_mod·y`. Demand elasticity from OLS on `ln Q = a + ε ln P` over the cumulative bid book. A uniform-price auction allots pro-rata at the cut-off.

## 5. Invariants, Concurrency & Edge Conditions
175 automated tests prove these invariants:
- par = 100 on coupon dates (7 day counts × 4 frequencies)
- an amortizer at y = coupon prices at its outstanding principal
- price⇄yield ≤1e-10
- monotone, convex price
- duration/convexity match finite differences
- **YTW ≤ YTM on every random bond**
- YTW equals an independently recomputed minimum
- XIRR reprices the dirty price and equals the effective annual rate
- the curve reprices its inputs to par
- vector equals scalar, including the workout chosen, and runs are bitwise deterministic
- auctions never over-allot
- every quote lands in exactly one of rows/errors

Edge cases: stubs, 29 Feb boundaries, ex-coupon, expired calls, calls on amortization dates, zero coupons, negative yields, 1 day to maturity, NaN or absurd prices, malformed schedules, duplicates and ghost bonds. These run on seeded portfolios (~19% callable, ~14% amortizing), plus a 15% malformed run. The engine is pure per bond, so sharding is safe.

## 6. Empirical Benchmarks
Environment: Windows 11, AMD Zen 3 laptop, single thread, Python 3.11.4, NumPy 2.2.6. Data: 20,000 seeded synthetic bonds, all features enabled, 742k cash flows.

| Metric | Result |
|---|---|
| Vector kernel (yield + risk) | **16,938 bonds/s** |
| Vector vs scalar speedup | 5.0× |
| Scalar yield latency p50/p95/p99 | 157 / 1,170 / 2,174 µs |
| End-to-end (schedules, options, XIRR, Z-spread) | 911 bonds/s |
| Max vector−scalar yield difference | 2.1e-12 |

The full Docker run (tests, sample, adversarial, benchmark) passes GitHub Actions under a hard 180 s limit.

## 7. Trade-Off Analysis & Scalability Limits
- **Bottleneck at 10×:** Python schedule construction is about 75% of end-to-end time.
- **Remediation:** (1) Cache cash flows per term sheet and settlement date, since intraday ticks only re-run the kernel. (2) Shard bonds across processes. (3) Vectorize schedules with `datetime64`.
- **Not modelled:** volatility-dependent option value (OAS via a short-rate lattice) is the next step. YTW is the market's quoting convention.

## 8. AI Assistance Audit Log
**Tools:** Claude Code (Claude Opus 5.5). I verified every formula against hand calculations and tests.

**Flaw 1:** a bootstrap condition, `T <= 1/f + ε and … or T < 1/f`, relied on and/or precedence, which made its first clause dead code. Replaced with one explicit rule and pinned by tests (commit `refactor(curve)`).

**Flaw 2:** the first schedule generator built every period since issue. cProfile showed 26 s in `monthrange` for 20k bonds; truncating at settlement took it to 11.7 s, with identical output proven on 300 random bonds (`perf(schedule)`). Adding option scenarios regressed it again, because each exercise date rebuilt the schedule. One schedule per bond fixed that (`perf(engine)`).
