# bondpricer: a high-precision bond pricing engine for Indian debt

**Yubi Engineering Campus Challenge, Problem 1** · Meghna Mandawra · VIT Chennai (23BAI1196)

[![docker-build-and-run](https://github.com/Meghs21/yubi-challenge-bond-pricing/actions/workflows/docker.yml/badge.svg)](https://github.com/Meghs21/yubi-challenge-bond-pricing/actions/workflows/docker.yml) [![website](https://github.com/Meghs21/yubi-challenge-bond-pricing/actions/workflows/pages.yml/badge.svg)](https://github.com/Meghs21/yubi-challenge-bond-pricing/actions/workflows/pages.yml)

### ▶ Try it live: https://meghs21.github.io/yubi-challenge-bond-pricing/
The same tested Python engine, running inside your browser. Nothing to install.

---

## In 30 seconds

You give it a list of bonds (term sheets) and today's market (prices or yields, a yield curve, auction bids). For every bond it tells you:

- **what it is worth:** clean price, dirty price, accrued interest
- **what you earn:** yield to maturity, **yield-to-worst** (and *when* that worst case happens), **XIRR**
- **how risky it is:** duration, convexity, DV01
- **whether it is cheap or expensive** against the government curve: curve fair value, Z-spread, benchmark spread
- for new issues, **who wins the auction and how sensitive demand is to price** (demand elasticity)

It handles the things that make Indian corporate bonds (NCDs) awkward: the SEBI day count, coupons based on actual days, principal paid back in instalments, and call/put options. Bad rows never crash the run. They get rejected with a reason, and every other bond still gets priced.

Numbers that matter:

| | |
|---|---|
| Automated tests | **215**, all passing in CI |
| Accuracy vs a 50-digit reference | **≤ 1e-10** per ₹100 face |
| Fast path vs slow reference path | max difference **2.1e-12** |
| Throughput (vectorized kernel, one laptop core) | **16,938 bonds/s** |
| Full Docker run (tests + 3 demos + benchmark) | ~90 s, CI limit 180 s |

---

## Run it

**One command (Docker):**
```bash
make run
# same as: docker build -t yubi-bond-pricer . && docker run --rm yubi-bond-pricer
```
This runs, in order:
1. all 215 tests
2. the sample portfolio in `data/sample/`
3. a fresh portfolio where **15% of rows are deliberately broken**, to prove nothing crashes
4. a 20,000-bond speed benchmark

**Without Docker (Python 3.11):**
```bash
pip install -r requirements.lock
PYTHONPATH=src python -m pytest                          # tests
PYTHONPATH=src python -m bondpricer demo --out out       # the same demo as Docker
PYTHONPATH=src python -m bondpricer serve                # website on http://127.0.0.1:8000
```

**Other commands:**
```bash
python -m bondpricer price    --bonds data/sample/bonds.csv --market data/sample/market.json --out out/sample
python -m bondpricer generate --n 5000 --seed 9 --adversarial 0.2 --out data/synthetic
python -m bondpricer bench    --n 20000 --seed 11 --out out/benchmark.json
python -m bondpricer site     --out _site              # build the static website
```

Outputs land in `out/`: `pricing_report.csv/json`, `errors.json` (every rejected input and why), `auctions.json`, `summary.json`, `benchmark.json`, and `report.html` (a readable investor + advisor report).

---

## How I understood the problem

Yubi runs a marketplace where companies raise debt and investors (institutions, and increasingly retail investors through online bond platforms) buy it. Every single trade on such a platform needs **one number everybody agrees on: the price**, and the yield that comes with it.

Getting that number wrong is expensive in a very boring way. A bond's price is a sum of many small discounted payments, and tiny convention differences (how many days in a year, whether a holiday moves a payment, who gets a coupon near its date) change the answer in the 4th or 5th decimal. On ₹100 crore of bonds, a 0.01 error in price per ₹100 is ₹1 lakh. So I read the problem as having three hard requirements:

1. **Correct to the last decimal**, following the conventions the Indian market actually uses, not just the textbook formula.
2. **Fast enough for a whole book**, not one bond at a time. A platform re-prices thousands of bonds whenever the market moves.
3. **Never let one bad row break the batch.** Real term sheets have typos. One wrong date should reject *that bond*, with a reason, and the run should carry on.

The rest of this README explains every design decision against those three goals: what I chose, **why**, and what I gave up.

---

## Design decisions, and why

### 1. Python + NumPy, with `float64`, checked against a 50-digit oracle

**What:** The engine is Python. The heavy maths is NumPy arrays of 64-bit floats.

**Why:** Python reads almost like the maths, which makes the formulas easy to review and defend, and NumPy gives near-C speed when you work on whole arrays at once. The obvious worry is "floats aren't exact, use `Decimal` for money". So I tested it rather than assume either way: a test re-prices bonds with Python's `Decimal` at 50 significant digits and checks my float answer agrees to **1e-10 per ₹100**. That is far below the paise level anyone quotes at. `Decimal` was about **100× slower**, so float64 is accurate enough *and* fast.

**Gave up:** bit-for-bit decimal arithmetic. I don't need it for pricing (it would matter for ledger accounting, which is a different system).

### 2. Two pricers: a slow "obviously right" one and a fast one

**What:** `pricing.py` prices one bond at a time with plain loops (the **reference**, or "oracle"). `batch.py` prices *all* bonds at once with array tricks (the **fast path**). Tests check they agree on random bonds: the max gap is **2.1e-12**.

**Why:** Fast code is hard to read, and hard-to-read code hides bugs. If I only had the fast version, a reviewer would have to trust my array indexing. With two independent implementations agreeing to 12 decimals, a bug would have to exist identically in both, which is very unlikely. It's the same idea as checking a hand calculation with a calculator.

**Gave up:** some duplicated logic. Worth it for the confidence.

### 3. The yield formula: the ICMA street convention

The core equation is the one bond desks quote with:

```
Dirty price = Σ  CFᵢ / (1 + y/f)^(w + i)        i = 0, 1, 2, ...
```

- `CFᵢ` = each future payment (coupon, plus principal at the end)
- `y` = yield, `f` = coupons per year (1, 2, 4 or 12)
- `w` = the **fraction of the current coupon period still to go**, measured with the bond's own day count: `w = days(settlement → next coupon) / days(period start → next coupon)`

**Why this formula and not a simpler one:**
- `(1 + y/f)` compounds once per coupon period, which is exactly how the yield is *quoted* (a "7.10% semi-annual" yield). Using continuous or annual compounding would give a number that doesn't match any screen a trader looks at.
- The fractional `w` is what makes the price move smoothly day by day between coupon dates, instead of jumping. Measuring it **in the bond's own day count** (not just days/365) is what the ICMA rule says, and it guarantees a regular period counts as exactly 1. A test checks this: a bond whose yield equals its coupon prices at **exactly 100** on a coupon date, for every day count × frequency combination.

### 4. Clean price, dirty price and accrued interest

**What:** `Dirty = Clean + Accrued`, with `Accrued = coupon for the period × (days since last coupon / days in period)`.

**Why:** The money that changes hands is the **dirty** price. But markets **quote clean** prices, because the clean price doesn't jump up and down around coupon dates, so you can compare bonds fairly. The engine accepts either a clean price or a yield as the quote and outputs both prices, so nobody has to do that subtraction by hand.

**Ex-coupon (record date):** In India, the coupon goes to whoever holds the bond on the *record date*, a few days before payment. If you buy after that, you don't get the coming coupon. So the engine drops that coupon from your cash flows and the accrued interest goes **negative**: you pay less, because the seller will collect a coupon that partly covers days when you own the bond. Skipping this would overprice every bond bought in that window.

### 5. Seven day-count conventions, including SEBI's

**What:** ACT/365F, ACT/360, 30/360 (ISDA), 30E/360, ACT/ACT-ISDA, ACT/ACT-ICMA, and **ACT/ACT-SEBI**.

**Why:** "How many days count, and out of how many per year" is the single biggest source of small pricing differences. Indian government bonds, corporate NCDs, money-market paper and international bonds each use different rules, and a pricing platform has to accept all of them. SEBI's uniform rule for listed debt divides actual days by **365, or by 366 when the period contains a 29 February**. I implemented that as "366 if 29 Feb falls inside the period being accrued" (start ≤ 29 Feb < end). That is my reading of the circular, and it is written down here so it can be challenged. All day counts go through **one function signature** returning a ratio, so adding an eighth convention means adding one function, not touching the pricer.

### 6. Coupon schedules are built backwards from maturity

**What:** Coupon dates are generated by stepping back from the maturity date. Any odd-length bit ends up as a **short first period** (a "stub"), and end-of-month rules are respected (a bond maturing 30 June pays on 31 December, not 30 December).

**Why:** Maturity is the one date every term sheet fixes, and coupon dates are usually defined relative to it, so building forwards from issue would drift. The schedule is also **cut off at the settlement date**, because we only need future periods. That one change took the 20,000-bond run from 26 s to 11.7 s (logged honestly in SUBMISSION.md, Flaw 2).

### 7. Settlement dates and holidays

**What:** A trade settles **T+n business days**, using a holiday calendar (`IN`, `WEEKENDS` or `NONE`, plus extra holidays from `market.json`). Payment dates falling on holidays move by Following / Modified Following / Preceding rules.

**Why:** The price you pay depends on the settlement date (it sets the accrued interest), and a payment pushed from Saturday to Monday is received 2 days later. **XIRR and curve pricing use the real (adjusted) payment dates**, because that is when cash actually arrives. Yield pricing keeps the unadjusted schedule, because that is how the street convention is defined. Each method uses the dates its definition asks for.

### 8. Fixed coupons vs actual-days coupons

**What:** `coupon_basis = fixed` pays exactly `coupon / f` each period. `actual` pays `coupon × (actual days / year)`, so a 184-day half-year pays slightly more than a 181-day one.

**Why:** Many Indian NCDs pay interest on actual days, while government bonds pay fixed halves. Treating an actual-days bond as fixed gets every single coupon slightly wrong, so it had to be a per-bond setting.

### 9. Amortizing bonds (principal returned in instalments)

**What:** The term sheet can say, for example, "repay 25% of face on these dates". Coupons are then paid on the **remaining** principal, and prices are still quoted per ₹100 of *original* face, with a `factor` column showing how much is outstanding.

**Why:** Amortizing NCDs are common in Indian structured and NBFC debt. Pricing them like bullet bonds massively overstates the coupons. The test: an amortizer whose yield equals its coupon must price at exactly its outstanding principal, and it does.

### 10. Calls and puts → yield-to-worst

**What:** Every future call or put date becomes its own **scenario**: "what if the bond ends here, at this price?". The engine prices every scenario and reports:
- **Yield-to-worst (YTW)** = the lowest yield across maturity and all call dates, plus the **workout date** where that happens
- **Best put yield** = the highest yield across the put dates
- duration and risk **measured to the workout date**, because that is the bond's realistic life

**Why YTW:** A **call** lets the *issuer* repay early, and they do that when it suits *them* (when rates fall), which is the worst case for you. So the honest number to show an investor is the worst one. This is also how Indian and global markets quote callable bonds. A test checks **YTW ≤ YTM on every random bond**, and that YTW equals a minimum recomputed independently.

**Why not a full option model (OAS):** That needs an interest-rate volatility model and a tree or simulation. It's the right next step, but it would add assumptions the problem doesn't give us data for, and YTW is what the market actually quotes. It's listed under "next steps" instead of half-done.

### 11. XIRR, as well as YTM

**What:** XIRR is the single annual rate that makes the actual payments, on their actual dates, add back up to what you paid (`Σ CF / (1+r)^(days/365)`), the same as Excel's `XIRR`.

**Why both:** YTM is the market's *quoting* convention, but retail investors and their advisors think in XIRR, because that is what mutual-fund statements and Excel show. Giving both lets someone compare a bond with an FD or a fund on equal terms. A test checks the two agree where they should (for a 1-year zero, XIRR has a closed form).

### 12. Solving for yield: Newton's method, with a safety net

There is no formula that turns a price back into a yield, so we have to search for it.

**What:** Newton's method (`y_next = y − (Price(y) − target) / Price'(y)`), starting from a smart guess (the classic "approximate YTM" = average yearly gain ÷ average money invested), **inside a bracket** that always contains the answer. If a Newton step would jump outside the bracket, it falls back to bisection for that step. It stops when the price matches to **1e-10**.

**Why Newton:** Price is a smooth curve in yield and we already have its slope (that's duration), so Newton needs only a handful of steps for a normal bond.
**Why the bracket:** Plain Newton can shoot off to nonsense on weird bonds (deep discount, very short life, near-zero coupon). The bracket guarantees an answer is always found when one exists, and when none exists (say, a price nobody could pay), the bond is rejected with a reason instead of returning garbage.
**Why it's fast for a book:** All bonds iterate **together** as arrays. Bonds that have converged are frozen and skipped, so 20,000 bonds cost about as many array passes as the slowest bond.

### 13. Risk: duration, convexity, DV01

**What:** Modified duration (% price change per 1% yield move), convexity (how that sensitivity itself changes), DV01 (₹ change per 0.01% move).

**Why:** These are the numbers an advisor or treasury desk uses to answer "how much can I lose if rates rise?". Duration alone is a straight-line estimate. **Convexity** is the curve's bend, which is why real prices beat the duration estimate. The website's yield slider shows exactly this gap. Tests compare the formulas against brute-force finite differences.

### 14. Yield curve: par bootstrap with log-linear discount factors

**What:** The market file gives par yields for a few maturities (like a government curve). The engine **bootstraps** them into discount factors one maturity at a time, and between maturities interpolates **linearly in log(discount factor)**. Past the last point it keeps the last forward rate flat.

**Why this interpolation:**
- It is equivalent to a constant forward rate between points, so forwards never go negative or wiggle wildly the way a spline can (no free-money gaps in the curve).
- It is **local**: changing the 5-year quote only changes the curve near 5 years, not the 1-year end. That makes results explainable.
- A test checks the curve **re-prices every input instrument back to exactly par**, the basic sanity check for any bootstrapped curve.

### 15. Is the bond cheap or expensive? Curve value, Z-spread, benchmark spread

**What:**
- **Curve fair value** = the bond's cash flows discounted on the government curve.
- **Z-spread** = the single extra rate you add to the whole curve so the bond's curve value equals its market price.
- **Benchmark spread** = the bond's yield minus the government par yield at the same maturity.

**Why all three:** The benchmark spread is the quick number people quote ("+120 bps over G-sec"). The Z-spread is the more accurate one, because it uses the whole curve rather than one point, which matters for amortizing and callable bonds whose cash arrives early. The website labels each bond **rich** or **cheap** from these.

### 16. Auctions and demand elasticity

**What:** For a new issue, the bid book (who bids what price for how much) is cleared as a **uniform-price auction**: fill from the highest price down until the issue size is reached; everyone pays the cut-off price; bids exactly at the cut-off share what's left **pro-rata**. Then I fit

```
ln(Quantity) = a + ε · ln(Price)
```

by ordinary least squares on the cumulative demand curve. **ε is the price elasticity of demand**: if ε = −40, a 1% higher price means about 40% less demand.

**Why log-log:** In a log-log fit the slope *is* the elasticity directly, the same at every point, with no unit conversions. That makes it a single number an issuer can act on ("we can't price this 0.5% tighter without losing a fifth of the book"). The fit also reports R² and a standard error, so a badly-fitting book is visible instead of hidden. Because the fitted curve is a formula, it can also answer what-if questions, such as "what cut-off price would we get if we issued ₹200 crore instead of ₹150 crore?". It needs at least 3 distinct price levels. Tests check that an auction **never allots more than the issue size** across 25 random books.

**Also reported:** the bond's *yield* elasticity of price, `−modified duration × yield`, the price-side counterpart.

### 17. Bad data never breaks the batch

**What:** Every stage (reading the term sheet, the quote, the curve, pricing) validates its input. A failure goes to `errors.json` with the **bond, the stage and a readable reason**, and the run continues. A test checks that **every quote ends up in exactly one place**: priced, or rejected. Nothing is silently dropped.

**Why:** On a real platform, data arrives from many issuers and arrangers, and some of it will be wrong. A pricing run that dies on row 4,812 is useless at 9 a.m. The demo deliberately feeds in 15% broken rows (NaN prices, impossible dates, unknown conventions, matured bonds, duplicates, bonds that don't exist) to prove this.

### 18. Deterministic results

**What:** Same input → same output, **bit for bit**, every run (tested). Synthetic data is seeded.

**Why:** In finance, "why did the price change?" must always have an answer in the *inputs*. If results changed between runs, nobody could audit them.

### 19. The website: no maths in JavaScript

**What:** The site at the top of this page has a bond calculator (re-prices as you type, shows a rupee payment plan, risk and a what-if yield slider), a portfolio upload, market & auction charts, and a "how it works" page.

**Why built this way:**
- **The browser never calculates a price itself.** Every page calls one Python function, `bondpricer.api.handle(...)`. If I had re-written the formulas in JavaScript, there would be two engines that could disagree, and only one of them tested.
- **Locally**, `python -m bondpricer serve` (Python standard library only) answers those calls.
- **On the public site** there is no server at all: the page loads this same Python package into the browser using **Pyodide** (Python compiled to WebAssembly). It costs nothing to host, never sleeps, and uploaded CSV files never leave your computer.
- I compared browser vs server on every field of every sample bond: **difference 0**. Running in WebAssembly also exposed a real bug (index arrays were `int64`, which 32-bit WebAssembly refuses), fixed to `np.intp` and pinned by a test.
- The first visit takes a few seconds to download Python; the chip in the header shows when the engine is ready.

---

## How I know it's correct

215 tests in `tests/`. In plain words, they check that:

- **Textbook truths hold:** a bond whose yield equals its coupon is worth exactly 100 on a coupon date, for all 7 day counts × 4 frequencies; an amortizer at its coupon yield is worth its outstanding principal.
- **Round trips are exact:** price → yield → price returns to within 1e-10.
- **The shape is right:** price always falls as yield rises, and the curve bends the right way (convex).
- **Risk numbers match brute force:** duration and convexity equal finite-difference estimates.
- **Options behave:** YTW ≤ YTM on every random bond.
- **XIRR is right:** it matches the closed form for a 1-year zero, and re-prices the dirty price.
- **Precision is real:** agreement with a 50-digit `Decimal` calculation.
- **Fast = slow:** vectorized and reference pricers agree on random bonds.
- **The curve reprices its inputs to par.**
- **Auctions never over-allot.**
- **Nothing is lost:** every quote is priced or rejected, exactly once; garbage input never crashes.
- **The website shows the engine's numbers:** the API returns exactly the batch pipeline's row, and the server refuses path tricks and oversized uploads.

Edge cases covered: short stubs, 29 February, ex-coupon, expired calls, zero-coupon bonds, negative yields, one day to maturity.

---

## Performance

Windows 11 laptop (AMD Zen 3), one thread, Python 3.11, NumPy 2.2. 20,000 seeded bonds with every feature switched on (742k cash flows).

| Metric | Result |
|---|---|
| Vectorized kernel (yield + risk) | **16,938 bonds/s** |
| Speed-up vs reference pricer | 5.0× |
| Reference pricer latency p50 / p95 / p99 | 157 / 1,170 / 2,174 µs |
| End-to-end (reading, schedules, pricing, output) | 911 bonds/s |
| Max fast-vs-reference difference | 2.1e-12 |

**Where the time goes:** about 75% of end-to-end time is building coupon schedules in plain Python, not the maths. That is the first thing to fix at 10× scale.

---

## Limits and what I'd do next

- **Cache cash flows per bond:** term sheets rarely change, prices change every second, so only the fast kernel should re-run on a market tick.
- **Vectorize schedule building** with NumPy `datetime64`, and **shard across processes**. Each bond is priced independently, so this is safe.
- **Option-adjusted spread (OAS)** with a short-rate tree, for a volatility-aware value of calls and puts.
- **Floating-rate and inflation-linked bonds** (this engine is fixed-rate only).
- The SEBI 29-Feb rule is my reading of the circular. If Yubi's convention differs, it's one function to change.

---

## Reference

### Inputs

**`bonds.csv`:** `bond_id, issue_date, maturity_date, coupon_pct, frequency (1|2|4|12), day_count, bdc, calendar (WEEKENDS|IN|NONE), eom, redemption, settlement_days, ex_coupon_days, coupon_basis (fixed|actual), amortization, call_schedule, put_schedule`

Schedules are written `DATE=VALUE;DATE=VALUE` and every date must be a coupon date. Amortization values are % of original face; call/put values are the price per 100 outstanding. Example: `call_schedule = 2027-09-30=101;2029-09-30=100`.

**`market.json`:** `valuation_date`, `curve` (par instruments: `tenor_years, par_yield_pct, frequency`), `holidays` (extra dates per calendar), `quotes` (each with **exactly one** of `clean_price` / `yield_pct`), `auctions` (`issue_size`, `bids[{bidder, price, quantity}]`).

### Flow

```
bonds.csv ──► term-sheet validation ──┐            (bad rows → errors.json, batch continues)
                                      ▼
market.json ─► curve bootstrap ─► per quote: settlement (T+n, holiday calendar)
                 (par → zeros)       └─► coupon schedule (backward from maturity, stubs, EOM)
                                          └─► cash flows + accrued (ex-coupon, amortization aware)
                                               └─► scenarios: maturity + every future call / put date
                                                   │
                 FlatBook: all cash flows of all scenarios of all bonds in flat float64 arrays
                                                   ▼
   vectorized bracketed Newton: price ⇄ yield per scenario → YTW / best put │ XIRR │ Z-spread
                                   risk to workout │ curve fair value
                                                   ▼
             auction clearing + log-log demand fit (per bid book)
                                                   ▼
   out/pricing_report.{csv,json}  report.html  errors.json  auctions.json  summary.json  benchmark.json
```

### Source layout

| Module | What it does |
|---|---|
| `daycount.py` | The 7 day-count conventions |
| `bizdays.py` | Holiday calendars, business-day rules, T+n settlement |
| `schedule.py` | Coupon dates: backwards from maturity, stubs, end-of-month, cut at settlement |
| `instruments.py` | The bond term sheet (coupon basis, amortization, calls/puts) and its validation |
| `pricing.py` | **Reference pricer**, one bond at a time: cash flows, accrued, price⇄yield, XIRR, risk, Z-spread |
| `batch.py` | **Fast pricer**: all bonds as flat arrays, bracketed Newton for everything at once |
| `curve.py` | Par bootstrap, log-linear discount factors |
| `elasticity.py` | Auction clearing, demand curve, log-log elasticity fit |
| `engine.py` | Runs the pipeline, builds call/put scenarios → YTW, isolates failures per bond |
| `marketdata.py`, `report.py` | Reading/validating inputs; CSV + JSON outputs |
| `report_html.py` | The investor & advisor HTML report |
| `api.py`, `server.py` | The JSON API every front end uses; local web server and static-site builder |
| `web/` | The website (plain HTML/CSS/JS, no build step). It displays results, never calculates them |
| `synth.py`, `bench.py` | Seeded test-data generator (including broken rows) and the benchmark |

### Use of AI

I built this with Claude Code as a pair programmer and checked every formula against hand calculations and the tests above. `SUBMISSION.md` (section 8) lists three real mistakes found during the build, and how each was caught and fixed.
