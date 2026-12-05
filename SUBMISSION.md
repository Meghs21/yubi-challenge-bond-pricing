**Submission Header:** Problem 1 – High-Precision Bond Pricing Engine
**Candidate Name:** Meghna Mandawra
**Institution & Roll Identifier:** VIT Chennai | 23BAI1196
**GitHub Repository Link:** https://github.com/Meghs21/yubi-challenge-bond-pricing
**Target Commit Hash:** `7991317a125a3d7adf0949a77163585de71890e3` (code-complete commit; the next commit only records this hash)

## 1. Problem Definition
Price fixed-income instruments deterministically and at scale, including Indian corporate-debt structures: SEBI day count, actual-days coupons, amortization, calls and puts. Honour every term-sheet convention; produce prices, yields, risk and spreads; quantify price elasticity of demand. Bad inputs must never corrupt a batch.

## 2. Solution Approach
1. `make run` reads `bonds.csv` and `market.json` (par curve, quotes, bid books).
2. Each quote (clean price or yield) settles T+n on its holiday calendar; schedule, accrued and redemption scenarios are built.
3. Outputs: clean/dirty, accrued, YTM, **yield-to-worst with workout date**, best put yield, **XIRR**, duration/convexity/DV01 to workout, curve fair value, Z-spread, benchmark spread, factor. Bid books give auction cut-off, allotments and demand elasticity.
4. Rejects go to `errors.json` with stage and reason.

**Trade-offs:** a scalar reference pricer sits beside the vectorized kernel, so every result has an oracle. float64 over Decimal: a 50-digit oracle test bounds error at ≤1e-10 per 100 face, at ~100× the speed.

## 3. User Interface
CLI (`price`, `generate`, `bench`, `demo`) writes CSV/JSON and `report.html`. **Investors** see what ₹10,000 returns, when, at what XIRR, with plain-English call/put notes. **Advisors** see YTW/workout, spreads, the curve, auctions and every rejected input.

## 4. System Architecture & Technical Approach
- **Yield (ICMA):** `Dirty(y) = Σ CFᵢ(1+y/f)^-(w+i)`. One ratio API for all day counts, so a regular period is exactly 1; six standard conventions plus **ACT/ACT-SEBI** (366 when 29 Feb accrues).
- **Coupons:** `fixed` (c/f) or `actual` (c × year-fraction), on outstanding notional for amortizers.
- **Options as scenarios:** each future call/put date is a truncated cash-flow set redeemed at the exercise price. All scenarios share one flat array and one vectorized Newton pass. YTW = min over {maturity, calls}.
- **XIRR:** the same kernel, exponent = ACT/365 time to the *adjusted* payment date.
- **Throughput:** structure-of-arrays plus `np.bincount`; bracketed Newton from a closed-form seed; converged entries freeze.
- **Curve:** par bootstrap, log-linear discount factors.
- **Elasticity:** yield elasticity `−D_mod·y`; demand elasticity from OLS on `ln Q = a + ε ln P` over the bid book; uniform-price auction, pro-rata at cut-off.

## 5. Invariants, Concurrency & Edge Conditions
191 automated tests prove:
- par = 100 on coupon dates (7 day counts × 4 frequencies)
- an amortizer at y = coupon prices at outstanding principal
- price⇄yield ≤1e-10; monotone, convex price
- duration/convexity match finite differences
- **YTW ≤ YTM on every random bond**, and equals an independent minimum
- XIRR reprices the dirty price
- the curve reprices its inputs
- vector equals scalar (including workout); runs are bitwise deterministic
- auctions never over-allot; every quote lands in exactly one of rows/errors
- report rupee flows discount back to ₹10,000 at the XIRR

Edge cases: stubs, 29 Feb, ex-coupon, expired calls, zero coupons, negative yields, 1 day to maturity, NaN prices, malformed schedules, duplicates, ghost bonds. Seeded portfolios are ~19% callable, ~14% amortizing, plus a 15% malformed run. Pricing is pure per bond, so sharding is safe.

## 6. Empirical Benchmarks
Windows 11, AMD Zen 3 laptop, single thread, Python 3.11.4, NumPy 2.2.6; 20,000 seeded bonds, all features, 742k cash flows.

| Metric | Result |
|---|---|
| Vector kernel (yield + risk) | **16,938 bonds/s** |
| Vector vs scalar speedup | 5.0× |
| Scalar latency p50/p95/p99 | 157 / 1,170 / 2,174 µs |
| End-to-end | 911 bonds/s |
| Max vector−scalar difference | 2.1e-12 |

The full Docker run passes GitHub Actions under a hard 180 s limit.

## 7. Trade-Off Analysis & Scalability Limits
- **Bottleneck at 10×:** Python schedule construction (~75% of end-to-end).
- **Remediation:** cache cash flows per term sheet and settlement (ticks only re-run the kernel); shard across processes; vectorize schedules with `datetime64`.
- **Not modelled:** volatility-dependent option value (OAS lattice) is next; YTW is the market's quoting convention.

## 8. AI Assistance Audit Log
**Tools:** Claude Code (Claude Opus 5.5). I verified every formula against hand calculations and tests.

**Flaw 1:** a bootstrap condition, `T <= 1/f + ε and … or T < 1/f`, relied on and/or precedence, making its first clause dead code. Replaced with one explicit rule, pinned by tests (`refactor(curve)`).

**Flaw 2:** the first schedule generator built every period since issue. cProfile showed 26 s in `monthrange` for 20k bonds; truncating at settlement gave 11.7 s, with identical output on 300 random bonds (`perf(schedule)`). Option scenarios regressed it by rebuilding schedules per exercise date; one schedule per bond fixed that (`perf(engine)`).
