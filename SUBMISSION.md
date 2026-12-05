**Submission Header:** Problem 1 – High-Precision Bond Pricing Engine
**Candidate Name:** Meghna Mandawra
**Institution & Roll Identifier:** VIT Chennai | 23BAI1196
**GitHub Repository Link:** https://github.com/Meghs21/yubi-challenge-bond-pricing
**Target Commit Hash:** `19dfc4141b8c4b58fa7116f79c7446f4390337e4` (code-complete commit; the next commit only records this hash)

## 1. Problem Definition
Price fixed-rate bonds deterministically and at scale. The engine must honour each term sheet's conventions: day count, frequency, stubs, end-of-month, business days, settlement lag and ex-coupon. From market data it produces prices, yields, risk measures and spreads, and it quantifies price elasticity of demand. Bad inputs must never corrupt a batch.

## 2. Solution Approach
1. The user supplies `bonds.csv` and `market.json` (par curve, quotes, optional bid books) and runs `make run`.
2. Each quote (clean price *or* yield) settles at T+n on its calendar. Its schedule and accrued interest are built, and its yield or price is solved.
3. Outputs: clean/dirty price, accrued interest, YTM, duration, convexity, DV01, yield elasticity, curve fair value, rich/cheap, Z-spread and benchmark spread. Bid books yield the auction cut-off, allotments and fitted demand elasticity.
4. Rejected inputs go to `errors.json` with stage and reason.

**Trade-offs:** I keep a scalar reference pricer beside the vectorized kernel, which duplicates code but gives a built-in oracle. I chose float64 over Decimal: a 50-digit oracle test bounds the error at ≤1e-10 per 100 face, at about 100× the speed.

## 3. User Interface
CLI (`price`, `generate`, `bench`, `demo`) with a console table plus CSV/JSON reports.

## 4. System Architecture & Technical Approach
- **Yield (ICMA):** `Dirty(y) = Σ CFᵢ(1+y/f)^-(w+i)`, where `w` is the remaining fraction of the notional period. AI = `C·measure(start,settle)/measure(start,end)`, so a regular period is exactly 1 under all six day counts.
- **Schedule:** generated backward from the maturity anchor (no day drift) and truncated at settlement, so cost is O(remaining coupons).
- **Curve:** par yields are bootstrapped to zeros. Interpolation is log-linear in DF (piecewise-flat forwards).
- **Throughput:** all cashflows sit in contiguous float64 arrays tagged by bond, and per-bond sums use `np.bincount`. Newton solves every bond at once, with a per-bond sign-checked bracket and bisection fallback. It starts from a closed-form YTM seed, and converged bonds are frozen.
- **Elasticity:** yield elasticity is `−D_mod·y`. Demand elasticity ε comes from OLS on `ln Q = a + ε ln P` over the cumulative bid schedule, which also gives a what-if clearing price. Uniform-price auction clearing allots pro-rata at the cut-off.

## 5. Invariants, Concurrency & Edge Conditions
Tested invariants (135 tests):
- Dirty = Clean + AI.
- A par bond is 100 on coupon dates for 6 conventions × 4 frequencies.
- Price⇄yield round-trip ≤1e-10.
- Price is strictly decreasing and convex in yield.
- Duration and convexity match finite differences.
- The curve reprices its inputs to par.
- Vector equals scalar, and runs are bitwise deterministic.
- Auctions never over-allot and respect price priority.
- Every quote lands in exactly one of rows/errors.

Edge cases: stubs, EOM/leap years, month-end holidays, ex-coupon (negative AI), zero coupons, negative yields, 1 day to maturity, settlement outside the bond's life, NaN or absurd prices, impossible dates, unknown conventions, duplicates and ghost bonds. These run on seeded out-of-sample portfolios, including a 15% malformed run.

The engine is pure per bond, so sharding by bond is safe.

## 6. Empirical Benchmarks
Environment: Windows 11, AMD Zen 3 laptop, single thread, Python 3.11.4, NumPy 2.2.6. Data: 20,000 seeded synthetic bonds, 0–40y, frequency 1/2/4/12, 734,798 cashflows.

| Metric | Result |
|---|---|
| Vector kernel (yield + risk) | **18,136 bonds/s** |
| Vector vs scalar speedup | 5.1× |
| Scalar yield latency p50 / p95 / p99 | 161 / 1,078 / 1,920 µs |
| End-to-end, including schedules | 1,321 bonds/s |
| Max yield difference, vector vs scalar | 1.4e-12 |

## 7. Trade-Off Analysis & Scalability Limits
- **Bottleneck at 10×:** Python schedule construction is 77% of end-to-end time, around 2 min for 200k bonds. Memory is fine (≈235 MB of cashflow arrays).
- **Remediation:** (1) Cache cashflows per term sheet and settlement date, since intraday ticks only re-run the kernel. (2) Shard bonds across processes and merge by `bond_id`. (3) Vectorize schedules with `datetime64`.
- **Accepted costs:** exact per-bond conventions over template caching, and masked copies so that only unconverged bonds are recomputed.

## 8. AI Assistance Audit Log
**Tools:** Claude Code (Claude Opus 5.5) for scaffolding, tests and docs. I checked every formula against hand calculations and the tests.

**Flaw 1 (muddled logic):** the AI's money-market test in the bootstrap, `T <= 1/f + ε and |T·f − round(T·f)| > 1e-9 or T < 1/f`, relied on unparenthesised `and`/`or` precedence, which made the first clause dead code. Fix: one explicit `T < 1/f − ε` branch. `T = 1/f` is deliberately a one-coupon par bond, and non-integer tenors are rejected. Covered by the par-repricing and validation tests.

**Flaw 2 (performance assumption):** the first schedule generator built every period since issue. cProfile showed 26 s in `add_months`/`monthrange` for 20k bonds. Fix: truncate at settlement and use a month-length lookup, taking it to 11.7 s. `test_truncated_schedule_equals_tail_of_full_schedule` proves identical output on 300 random bonds.
