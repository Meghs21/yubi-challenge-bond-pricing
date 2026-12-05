/* bondpricer web app - single page, hash routed, no framework.
 * All finance happens in Python (see engine.js); this file only renders. */

// ------------------------------------------------------------------ formatting
const inr = (x, d = 0) => x == null || !isFinite(x) ? "—" :
  (x < 0 ? "-" : "") + "₹" + Math.abs(x).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d });
const pct = (x, d = 2) => x == null || !isFinite(x) ? "—" : `${x.toFixed(d)}%`;
const num = (x, d = 2) => x == null || !isFinite(x) ? "—" : x.toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d });
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const fdate = iso => { if (!iso) return "—"; const [y, m, d] = iso.split("-").map(Number); return `${d} ${MONTHS[m - 1]} ${y}`; };
const FREQ = { 1: "Yearly", 2: "Half-yearly", 4: "Quarterly", 12: "Monthly" };
const $ = (sel, root = document) => root.querySelector(sel);
const app = () => document.getElementById("app");
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

function parseCSV(text) {
  const rows = []; let row = [], cur = "", q = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) { if (c === '"' && text[i + 1] === '"') { cur += '"'; i++; } else if (c === '"') q = false; else cur += c; }
    else if (c === '"') q = true;
    else if (c === ",") { row.push(cur); cur = ""; }
    else if (c === "\n" || c === "\r") { if (c === "\r" && text[i + 1] === "\n") i++; row.push(cur); rows.push(row); row = []; cur = ""; }
    else cur += c;
  }
  if (cur || row.length) { row.push(cur); rows.push(row); }
  const [head, ...body] = rows.filter(r => r.some(v => v.trim() !== ""));
  return (body || []).map(r => Object.fromEntries(head.map((h, i) => [h.trim(), r[i] ?? ""])));
}

function loading(msg = "Pricing…") { return `<div class="loading"><div class="spin"></div>${esc(msg)}</div>`; }
function errBox(errors) {
  return `<div class="err-box"><b>The engine refused this input</b> (nothing is guessed):<ul class="notes">${
    errors.map(e => `<li>${e.stage ? `<b>${esc(e.stage)}</b>: ` : ""}${esc(e.error)}</li>`).join("")}</ul></div>`;
}

// ------------------------------------------------------------------ shared data
const State = { sample: null, portfolio: null, portfolioLabel: "", invest: 10000, lastBond: null };

async function getSample() {
  if (!State.sample) State.sample = await Engine.call("sample");
  return State.sample;
}
function sampleQuote(id) {
  const q = State.sample.market.quotes.find(q => q.bond_id === id);
  return q ? (q.clean_price != null ? { clean_price: q.clean_price } : { yield_pct: q.yield_pct }) : { yield_pct: 8 };
}

// ------------------------------------------------------------------ shared components
function investorCard(id, row, plan, { warm = true, compact = false } = {}) {
  const called = row.workout_type === "call";
  const head = called ? row.ytw_pct : row.xirr_pct;
  const pays = plan.payments, last = pays.length ? pays[pays.length - 1].date : null;
  const invest = plan.total - plan.gain;
  return `<div class="card ${warm ? "warm" : "cool"}">
    <div style="display:flex;justify-content:space-between;gap:10px;align-items:flex-start">
      <div><h3>${esc(id)}</h3><div class="muted small">Settles ${fdate(row.settlement_date)} · ${pays.length} payment${pays.length === 1 ? "" : "s"}${row.factor < 0.9999 ? ` · ${num(row.factor * 100, 0)}% outstanding` : ""}</div></div>
      ${called ? `<span class="pill call">Callable · worst case</span>` : row.best_put_yield_pct != null ? `<span class="pill put">Puttable</span>` : ""}
    </div>
    <div class="grid3" style="margin-top:14px;gap:10px">
      <div class="kpi"><span>${called ? "Worst-case return p.a." : "Your return p.a."}</span><b>${pct(head)}</b></div>
      <div class="kpi"><span>You invest</span><b>${inr(invest)}</b></div>
      <div class="kpi"><span>You receive</span><b>${inr(plan.total)}</b></div>
    </div>
    <p class="story">${called ? "If the bond is not called early: i" : "I"}nvest ${inr(invest)} today and receive ${pays.length} payment${pays.length === 1 ? "" : "s"} totalling
      <b>${inr(plan.total)}</b>, of which ${inr(plan.interest)} is interest${last ? `, the last on <b>${fdate(last)}</b>` : ""}.</p>
    <ul class="notes">${plan.notes.map(n => `<li>${esc(n)}</li>`).join("")}</ul>
    ${paymentChart(pays, inr, fdate, compact ? { height: 170 } : {})}
    <div class="legend"><span><i class="sw" style="background:${C.blue}"></i>Interest</span><span><i class="sw" style="background:${C.coral}"></i>Principal back</span><span>Hover a bar for the exact amounts</span></div>
    <details class="adv" style="margin-top:10px"><summary>Payment calendar</summary>
      <div class="tbl-wrap" style="margin-top:8px;max-height:260px"><table><thead><tr><th>Date</th><th>Interest</th><th>Principal</th><th>Total</th></tr></thead><tbody>
      ${pays.map(p => `<tr><td>${fdate(p.date)}</td><td>${inr(p.interest, 2)}</td><td>${inr(p.principal, 2)}</td><td><b>${inr(p.total, 2)}</b></td></tr>`).join("")}
      </tbody></table></div></details>
  </div>`;
}

function richCheap(rc) {
  if (rc == null) return "—";
  if (rc > 0.005) return `<span class="down">▲ rich ${rc.toFixed(2)}</span>`;
  if (rc < -0.005) return `<span class="up">▼ cheap ${Math.abs(rc).toFixed(2)}</span>`;
  return "fair";
}

// ------------------------------------------------------------------ pages
const Pages = {};

Pages.home = async () => {
  app().innerHTML = `
  <section class="hero">
    <div>
      <span class="pill" style="margin-bottom:18px">Indian bonds &amp; NCDs · SEBI day count · calls, puts, amortization</span>
      <h1>Fixed returns,<br><span class="grad">priced precisely.</span></h1>
      <p class="sub">Know exactly what a bond pays, when it pays, and what you really earn: price, yield, yield-to-worst and XIRR from a pricing engine that 215 tests hold to 10<sup>−10</sup>.</p>
      <div class="ctas"><a class="btn primary" href="#/price">Price a bond →</a><a class="btn ghost" href="#/portfolio">Explore a portfolio</a></div>
    </div>
    <div class="hero-card" id="hero-live">${loading("Pricing a live example…")}</div>
  </section>
  <section class="stats">
    <div class="stat"><b>16,938</b><span>bonds priced per second (vector kernel)</span></div>
    <div class="stat"><b>2.1e-12</b><span>max gap between fast and reference pricers</span></div>
    <div class="stat"><b>215</b><span>automated tests, incl. invariants on random bonds</span></div>
    <div class="stat"><b>7</b><span>day-count conventions, incl. ACT/ACT-SEBI</span></div>
  </section>
  <section class="sec"><h2>Built for both sides of the table</h2><p class="lead">The same numbers, said the way each person needs to hear them.</p>
    <div class="grid2">
      <div class="card warm feature"><div class="ico">₹</div><h3>For investors</h3>
        <p>Put in ₹10,000 and see every rupee that comes back and the date it lands. If an issuer can repay early, you see the worst case first, in plain words.</p>
        <p style="margin-top:14px"><a href="#/price">Try the calculator →</a></p></div>
      <div class="card cool feature"><div class="ico">⌁</div><h3>For advisors &amp; desks</h3>
        <p>Yield-to-worst with workout date, XIRR, duration, DV01, Z-spread, and rich/cheap against the curve for a whole book, plus auction cut-offs and demand elasticity.</p>
        <p style="margin-top:14px"><a href="#/portfolio">Open the portfolio view →</a></p></div>
    </div>
  </section>
  <section class="sec"><h2>Why you can trust the number</h2><p class="lead">Precision, honesty about the catch, and no silent failures.</p>
    <div class="grid3">
      <div class="card feature"><div class="ico">≡</div><h3>Exact, every time</h3><p>Price and yield round-trip within 10<sup>−10</sup> per ₹100. Same input, same bits out, on every run.</p></div>
      <div class="card feature"><div class="ico">!</div><h3>Says what the catch is</h3><p>Calls, puts, amortization and record dates change what you earn. Each one is explained in words, not buried in a footnote.</p></div>
      <div class="card feature"><div class="ico">✕</div><h3>Refuses bad data</h3><p>A broken term sheet or a zero price is rejected with a reason. It never quietly corrupts the rest of the book.</p></div>
    </div>
  </section>`;
  try {
    await getSample();
    const id = "NCD-CALL-2031";
    const bond = State.sample.bonds.find(b => b.bond_id === id);
    const r = await Engine.call("price", { bond, quote: sampleQuote(id), invest: 10000 });
    if (!r.ok) throw new Error(r.errors[0].error);
    const el = $("#hero-live"); if (!el) return;
    el.innerHTML = `
      <div class="card">
        <div class="muted small">Live example · priced just now in ${r._ms.toFixed(0)} ms</div>
        <h3 style="margin-top:4px">A 9.25% callable NCD at ₹${r.row.clean_price.toFixed(2)}</h3>
        <div class="grid2" style="grid-template-columns:1fr 1fr;gap:10px;margin-top:14px">
          <div class="kpi"><span>Looks like</span><b>${pct(r.row.ytm_pct)}</b><em>yield to maturity</em></div>
          <div class="kpi"><span>Plan for</span><b class="grad">${pct(r.row.ytw_pct)}</b><em>if called on ${fdate(r.row.workout_date)}</em></div>
        </div>
        ${paymentChart(r.plan.payments, inr, fdate, { height: 150 })}
      </div>
      <div class="card warm"><b>Why the gap?</b><p class="small" style="margin:6px 0 0">The issuer can repay early at ₹101 while you paid ₹${r.row.clean_price.toFixed(2)}. The engine prices every call date and shows you the worst one.</p></div>`;
    wireTips(el);
  } catch (e) {
    const el = $("#hero-live"); if (el) el.innerHTML = errBox([{ error: String(e.message || e) }]);
  }
};

// ---------------- calculator
const FIELDS = [
  ["bond_id", "Bond name"], ["issue_date", "Issue date"], ["maturity_date", "Maturity date"], ["coupon_pct", "Coupon"],
  ["frequency", "Interest paid"], ["day_count", "Day count"], ["coupon_basis", "Coupon basis"], ["bdc", "Business-day rule"],
  ["calendar", "Holiday calendar"], ["eom", "End of month"], ["redemption", "Redemption"], ["settlement_days", "Settlement"],
  ["ex_coupon_days", "Record date"], ["call_schedule", "Call dates"], ["put_schedule", "Put dates"], ["amortization", "Amortization"],
];
const opts = (list, sel) => list.map(([v, t]) => `<option value="${esc(v)}" ${String(v) === String(sel) ? "selected" : ""}>${esc(t)}</option>`).join("");

Pages.price = async (params) => {
  app().innerHTML = loading("Starting the engine…");
  await getSample();
  const presets = State.sample.bonds.filter(b => State.sample.market.quotes.some(q => q.bond_id === b.bond_id) && b.bond_id !== "BROKEN-TERMSHEET");
  const startId = params.get("bond") || (State.lastBond && State.lastBond.bond.bond_id) || "NCD-CALL-2031";
  let bond, quote;
  if (State.lastBond && State.lastBond.bond.bond_id === startId) ({ bond, quote } = State.lastBond);
  else { bond = presets.find(b => b.bond_id === startId) || presets[0]; quote = sampleQuote(bond.bond_id); }
  const qType = quote.clean_price != null ? "price" : "yield";

  app().innerHTML = `
  <div style="margin-bottom:22px"><h2>Price a bond</h2><p class="muted" style="margin:6px 0 0">Change any field; the engine re-prices as you type. Start from a real-looking term sheet or enter your own.</p></div>
  <div class="calc">
    <form class="card form stack" id="bf" autocomplete="off" onsubmit="return false">
      <label class="f">Start from<select id="preset">${opts([["", "— my own bond —"], ...presets.map(b => [b.bond_id, `${b.bond_id} · ${b.coupon_pct}% · ${b.maturity_date.slice(0, 4)}`])], bond.bond_id)}</select></label>
      <label class="f">Bond name<input name="bond_id" value="${esc(bond.bond_id)}" maxlength="40"></label>
      <div class="row2">
        <label class="f">Coupon (% a year)<input name="coupon_pct" type="number" step="0.01" min="0" max="100" value="${esc(bond.coupon_pct)}"></label>
        <label class="f">Interest paid<select name="frequency">${opts([[1, "Yearly"], [2, "Half-yearly"], [4, "Quarterly"], [12, "Monthly"]], bond.frequency)}</select></label>
      </div>
      <div class="row2">
        <label class="f">Issue date<input name="issue_date" type="date" value="${esc(bond.issue_date)}"></label>
        <label class="f">Maturity date<input name="maturity_date" type="date" value="${esc(bond.maturity_date)}"></label>
      </div>
      <div class="f" style="gap:8px"><span style="font-size:13px;font-weight:500">Market quote</span>
        <div style="display:flex;gap:10px;align-items:center">
          <div class="seg" id="qtype"><button type="button" data-q="price" class="${qType === "price" ? "on" : ""}">Price</button><button type="button" data-q="yield" class="${qType === "yield" ? "on" : ""}">Yield</button></div>
          <input id="qval" type="number" step="0.01" value="${esc(qType === "price" ? quote.clean_price : quote.yield_pct)}" aria-label="quote value">
        </div>
        <span class="hint muted tiny" id="qhint">${qType === "price" ? "Clean price per ₹100 face" : "Yield in % a year (to worst, for callables)"}</span>
      </div>
      <label class="f">Amount to invest (₹)<input id="invest" type="number" min="1" step="1000" value="${State.invest}"></label>
      <details class="adv"><summary>Conventions, options &amp; amortization</summary>
        <div class="stack" style="margin-top:12px">
          <div class="row2">
            <label class="f">Day count<select name="day_count">${opts(["ACT/ACT-SEBI", "ACT/365F", "ACT/360", "30/360", "30E/360", "ACT/ACT-ISDA", "ACT/ACT-ICMA"].map(v => [v, v]), bond.day_count)}</select></label>
            <label class="f">Coupon basis<select name="coupon_basis">${opts([["fixed", "Fixed per period"], ["actual", "Actual days"]], bond.coupon_basis || "fixed")}</select></label>
          </div>
          <div class="row2">
            <label class="f">Business-day rule<select name="bdc">${opts(["FOLLOWING", "MODIFIED_FOLLOWING", "PRECEDING", "MODIFIED_PRECEDING", "UNADJUSTED"].map(v => [v, v.replace("_", " ").toLowerCase()]), bond.bdc || "MODIFIED_FOLLOWING")}</select></label>
            <label class="f">Holiday calendar<select name="calendar">${opts([["IN", "India"], ["WEEKENDS", "Weekends only"], ["NONE", "None"]], bond.calendar || "IN")}</select></label>
          </div>
          <div class="row3">
            <label class="f">Settle T+<input name="settlement_days" type="number" min="0" max="30" value="${esc(bond.settlement_days || 1)}"></label>
            <label class="f">Record days<input name="ex_coupon_days" type="number" min="0" value="${esc(bond.ex_coupon_days || 0)}"></label>
            <label class="f">Redeems at<input name="redemption" type="number" step="0.01" value="${esc(bond.redemption || 100)}"></label>
          </div>
          <label class="f">End-of-month rule<select name="eom">${opts([["true", "Coupons stay on month end"], ["false", "Same day each period"]], String(bond.eom ?? "true").toLowerCase())}</select></label>
          <label class="f">Issuer call dates <span class="hint">date=price; e.g. 2027-09-30=101;2029-09-30=100</span><input name="call_schedule" value="${esc(bond.call_schedule || "")}" placeholder="none"></label>
          <label class="f">Investor put dates <span class="hint">date=price</span><input name="put_schedule" value="${esc(bond.put_schedule || "")}" placeholder="none"></label>
          <label class="f">Amortization <span class="hint">date=% of face repaid early</span><input name="amortization" value="${esc(bond.amortization || "")}" placeholder="none"></label>
          <label class="f">Valuation date<input id="vdate" type="date" value="${esc(State.sample.market.valuation_date)}"></label>
        </div>
      </details>
      <div class="tiny muted" id="ms"></div>
    </form>
    <div class="results" id="res">${loading()}</div>
  </div>`;

  const form = $("#bf");
  let qt = qType, seq = 0;
  const readBond = () => {
    const fd = new FormData(form), b = {};
    for (const [k] of FIELDS) b[k] = (fd.get(k) ?? "").toString().trim();
    return b;
  };
  const run = async () => {
    const my = ++seq;
    const b = readBond(), v = $("#qval").value;
    const q = qt === "price" ? { clean_price: v } : { yield_pct: v };
    State.invest = +$("#invest").value || 10000;
    State.lastBond = { bond: b, quote: qt === "price" ? { clean_price: +v } : { yield_pct: +v } };
    const r = await Engine.call("price", { bond: b, quote: q, invest: State.invest, valuation_date: $("#vdate").value });
    if (my !== seq) return;                        // a newer request superseded this one
    $("#ms").textContent = `Priced by the Python engine (${Engine.mode === "server" ? "local server" : "in your browser"}) in ${r._ms.toFixed(1)} ms`;
    renderPriceResult(r, b);
  };
  const go = debounce(run, 220);
  form.addEventListener("input", e => { if (e.target.id !== "preset") go(); });
  $("#preset").addEventListener("change", e => {
    const b = presets.find(p => p.bond_id === e.target.value);
    if (!b) return;
    State.lastBond = { bond: b, quote: sampleQuote(b.bond_id) };
    location.hash = `#/price?bond=${encodeURIComponent(b.bond_id)}`;   // hashchange re-renders
  });
  $("#qtype").addEventListener("click", e => {
    const t = e.target.closest("button"); if (!t) return;
    qt = t.dataset.q;
    $("#qtype").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === t));
    $("#qhint").textContent = qt === "price" ? "Clean price per ₹100 face" : "Yield in % a year (to worst, for callables)";
    const last = State.lastResult;
    if (last && last.ok) $("#qval").value = qt === "price" ? last.row.clean_price.toFixed(4) : last.row.ytw_pct.toFixed(4);
    go();
  });
  run();
};

function renderPriceResult(r, b) {
  const el = $("#res"); if (!el) return;
  State.lastResult = r;
  if (!r.ok) { el.innerHTML = errBox(r.errors); return; }
  const row = r.row, called = row.workout_type === "call";
  el.innerHTML = `
    <div class="grid4">
      <div class="card kpi"><span>Clean price</span><b>₹${num(row.clean_price, 4)}</b><em>per ₹100 face · dirty ₹${num(row.dirty_price, 4)}</em></div>
      <div class="card kpi"><span>Yield to maturity</span><b>${pct(row.ytm_pct, 3)}</b><em>street convention</em></div>
      <div class="card kpi"><span>Yield to worst</span><b ${called ? 'class="grad"' : ""}>${pct(row.ytw_pct, 3)}</b><em>${called ? `if called ${fdate(row.workout_date)}` : "works out at maturity"}</em></div>
      <div class="card kpi"><span>XIRR</span><b>${pct(row.xirr_pct, 3)}</b><em>on actual payment dates</em></div>
    </div>
    ${investorCard(row.bond_id, row, r.plan)}
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:baseline;gap:10px;flex-wrap:wrap"><h3>For advisors</h3><span class="muted small">per ₹100 face · settlement ${fdate(row.settlement_date)}</span></div>
      <div class="metric-grid" style="margin-top:12px">
        <div><span>Accrued interest</span><b>${num(row.accrued_interest, 4)}</b></div>
        <div><span>Modified duration</span><b>${num(row.modified_duration, 3)} yrs</b></div>
        <div><span>Macaulay duration</span><b>${num(row.macaulay_duration, 3)} yrs</b></div>
        <div><span>Convexity</span><b>${num(row.convexity, 2)}</b></div>
        <div><span>DV01</span><b>${num(row.dv01, 4)}</b></div>
        <div><span>Z-spread</span><b>${num(row.z_spread_bps, 1)} bp</b></div>
        <div><span>Spread to benchmark</span><b>${num(row.benchmark_spread_bps, 1)} bp</b></div>
        <div><span>vs curve fair value</span><b>${richCheap(row.rich_cheap)}</b></div>
        <div><span>Curve fair (clean)</span><b>${num(row.curve_fair_clean, 4)}</b></div>
        <div><span>Best put yield</span><b>${row.best_put_yield_pct == null ? "—" : `${pct(row.best_put_yield_pct, 3)}`}</b></div>
        <div><span>Next coupon</span><b>${fdate(row.next_coupon_date)}${row.ex_coupon ? ' <span class="pill">ex</span>' : ""}</b></div>
        <div><span>Outstanding</span><b>${num(row.factor * 100, 1)}%</b></div>
      </div>
    </div>
    <div class="card" id="whatif">
      <h3>What if market yields move?</h3>
      <p class="muted small" style="margin:4px 0 0">Bond prices fall when yields rise. The curve is the engine's price at 61 yields; the dashed line is the duration estimate. The gap between them is convexity.</p>
      <div id="pychart"></div>
      <div class="legend"><span><i class="sw line" style="background:${C.coral}"></i>Price from the engine (to maturity)</span><span><i class="sw line" style="background:${C.slate}"></i>Duration estimate</span></div>
      <div class="slider-row"><span class="small muted">Yield</span><input type="range" id="ys" min="0" max="60" step="1" value="30" aria-label="market yield"><b id="yv" class="mono"></b></div>
      <div class="whatif" id="wi"></div>
    </div>`;
  wireTips(el);
  const pts = r.price_yield, y0 = row.ytm_pct, mr = r.maturity_risk, p0 = mr.clean, slope = -mr.modified_duration * mr.dirty / 100;
  const tangent = pts.map(([y]) => [y, p0 + slope * (y - y0)]);
  const units = (r.plan.total - r.plan.gain) / row.dirty_price;  // multiples of ₹100 face the investor owns
  const draw = i => {
    const [y, p] = pts[i];
    $("#pychart").innerHTML = lineChart(
      [{ name: "Engine price", label: "Engine", color: C.coral, pts }, { name: "Duration", label: "Duration", color: C.slate, pts: tangent, dash: "5 4" }],
      { xFmt: v => `${v.toFixed(1)}%`, yFmt: v => `₹${v.toFixed(1)}`, xLabel: "market yield", yLabel: "clean price", marker: [y, p], height: 260 });
    $("#yv").textContent = `${y.toFixed(2)}%`;
    const dp = p - p0, money = dp * units;
    $("#wi").innerHTML = Math.abs(y - y0) < 1e-9
      ? `At today's yield of <b>${y0.toFixed(2)}%</b> the price is <b>₹${p0.toFixed(2)}</b>. Drag the slider.`
      : `If yields ${y > y0 ? "rise" : "fall"} to <b>${y.toFixed(2)}%</b> (${y > y0 ? "+" : ""}${((y - y0) * 100).toFixed(0)} bp), the price becomes <b>₹${p.toFixed(2)}</b>:
         your ${inr(r.plan.total - r.plan.gain)} holding would be worth <b class="${money >= 0 ? "up" : "down"}">${money >= 0 ? "+" : "−"}${inr(Math.abs(money))}</b> on paper.
         Duration alone would say ₹${(p0 + slope * (y - y0)).toFixed(2)}.`;
  };
  const ys = $("#ys");
  let i0 = pts.reduce((bi, p, i) => Math.abs(p[0] - y0) < Math.abs(pts[bi][0] - y0) ? i : bi, 0);
  ys.max = pts.length - 1; ys.value = i0;
  ys.addEventListener("input", () => draw(+ys.value));
  draw(i0);
}

// ---------------- portfolio
Pages.portfolio = async () => {
  app().innerHTML = `
  <div style="display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap">
    <div><h2>Portfolio</h2><p class="muted" style="margin:6px 0 0">Price a whole book of term sheets in one pass, in the same format the CLI uses.</p></div>
    <div class="toolbar">
      <button class="btn ghost sm" id="use-sample">Use sample book</button>
      <a class="btn ghost sm" href="data/sample/bonds.csv" download="bonds_template.csv">Download CSV template</a>
    </div>
  </div>
  <div class="drop" id="drop" style="margin-top:18px">
    <b>Drop your <code>bonds.csv</code> here</b> <span class="muted">(and optionally a <code>market.json</code>)</span> or
    <label class="btn ghost sm" style="margin-left:6px">Choose files<input type="file" id="files" accept=".csv,.json" multiple hidden></label>
    <div class="tiny muted" style="margin-top:6px">Files stay on this device: they go only to the engine (${Engine.mode === "browser" ? "running in this tab" : "your local server"}).</div>
  </div>
  <div id="pf" style="margin-top:22px"></div>`;

  const runWith = async (payload, label) => {
    $("#pf").innerHTML = loading(`Pricing ${label}…`);
    const r = await Engine.call("portfolio", { ...payload, invest: State.invest });
    State.portfolio = r; State.portfolioLabel = label; State.portfolioCsv = payload.bonds_csv || State.sample.bonds_csv;
    renderPortfolio();
  };
  $("#use-sample").onclick = () => runWith({}, "the sample book");
  const handleFiles = async files => {
    let csv = null, market = null;
    for (const f of files) {
      if (f.size > 5e6) { $("#pf").innerHTML = errBox([{ stage: "upload", error: `${f.name} is larger than 5 MB` }]); return; }
      const t = await f.text();
      if (f.name.toLowerCase().endsWith(".json")) {
        try { market = JSON.parse(t); } catch (e) { $("#pf").innerHTML = errBox([{ stage: "upload", error: `${f.name} is not valid JSON` }]); return; }
      } else csv = t;
    }
    if (!csv && !market) return;
    await runWith({ bonds_csv: csv || undefined, market: market || undefined },
      [csv && "your bonds", market && "your market data"].filter(Boolean).join(" with "));
  };
  $("#files").onchange = e => handleFiles([...e.target.files]);
  const drop = $("#drop");
  drop.addEventListener("dragover", e => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", e => { e.preventDefault(); drop.classList.remove("over"); handleFiles([...e.dataTransfer.files]); });

  await getSample();
  if (State.portfolio) renderPortfolio(); else runWith({}, "the sample book");
};

function renderPortfolio(tab = "investor") {
  const r = State.portfolio, el = $("#pf"); if (!el) return;
  if (!r.ok) { el.innerHTML = errBox(r.errors); return; }
  const ms = Object.values(r.timings_ms || {}).reduce((a, b) => a + b, 0);
  el.innerHTML = `
    <div class="grid4">
      <div class="card warm kpi"><span>Bonds priced</span><b>${r.rows.length}</b><em>${esc(State.portfolioLabel)}</em></div>
      <div class="card cool kpi"><span>Inputs refused</span><b>${r.errors.length}</b><em>each with a reason</em></div>
      <div class="card warm kpi"><span>Engine time</span><b>${ms.toFixed(0)} ms</b><em>schedules, yields, risk, spreads</em></div>
      <div class="card cool kpi"><span>Valuation date</span><b>${fdate(r.valuation_date)}</b><em>${r.auctions.length} auction book${r.auctions.length === 1 ? "" : "s"}</em></div>
    </div>
    <div class="tabs" id="ptabs">
      <button data-t="investor">For investors</button><button data-t="advisor">For advisors &amp; desks</button><button data-t="rejected">Refused inputs (${r.errors.length})</button>
    </div>
    <div id="ptab"></div>`;
  $("#ptabs").onclick = e => { const b = e.target.closest("button"); if (b) showTab(b.dataset.t); };
  showTab(tab);
}

function showTab(t) {
  const r = State.portfolio, el = $("#ptab");
  $("#ptabs").querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.t === t));
  if (t === "investor") {
    const ids = Object.keys(r.investor);
    el.innerHTML = `<div class="toolbar" style="margin-bottom:14px"><input id="q" placeholder="Search bonds…" style="max-width:280px">
      <span class="muted small">Every card assumes ${inr(State.invest)} invested today at the market price${r.rows.length > ids.length ? ` · first ${ids.length} bonds shown` : ""}.</span></div>
      <div class="grid2" id="cards"></div>`;
    const draw = q => {
      const rows = r.rows.filter(x => r.investor[x.bond_id] && x.bond_id.toLowerCase().includes(q.toLowerCase()));
      $("#cards").innerHTML = rows.map((x, i) => investorCard(x.bond_id, x, r.investor[x.bond_id], { warm: i % 2 === 0, compact: true })).join("") || `<p class="muted">No bonds match.</p>`;
      wireTips($("#cards"));
    };
    $("#q").oninput = e => draw(e.target.value); draw("");
  } else if (t === "advisor") {
    const cols = [
      ["bond_id", "Bond", v => `<b>${esc(v)}</b>`], ["clean_price", "Clean", v => num(v, 4)], ["accrued_interest", "Accrued", v => num(v, 4)],
      ["ytm_pct", "YTM", v => pct(v, 3)], ["ytw_pct", "YTW", (v, x) => `${pct(v, 3)} ${x.workout_type === "call" ? `<span class="pill call">call ${fdate(x.workout_date)}</span>` : ""}`],
      ["xirr_pct", "XIRR", v => pct(v, 3)], ["best_put_yield_pct", "Put yield", v => v == null ? "—" : pct(v, 3)],
      ["modified_duration", "Mod dur", v => num(v, 3)], ["convexity", "Convexity", v => num(v, 1)], ["dv01", "DV01", v => num(v, 4)],
      ["z_spread_bps", "Z-spread bp", v => num(v, 1)], ["benchmark_spread_bps", "Bench bp", v => num(v, 1)], ["rich_cheap", "vs curve", v => richCheap(v)],
      ["factor", "Outstanding", v => `${num(v * 100, 1)}%`],
    ];
    let key = "bond_id", asc = true;
    const terms = Object.fromEntries(parseCSV(State.portfolioCsv || "").map(b => [b.bond_id, b]));
    const draw = () => {
      const rows = [...r.rows].sort((a, b) => { const x = a[key], y = b[key]; const c = x == null ? 1 : y == null ? -1 : x < y ? -1 : x > y ? 1 : 0; return asc ? c : -c; });
      el.innerHTML = `<div class="toolbar" style="margin-bottom:12px"><span class="muted small">Click a column to sort · click a bond to open it in the calculator.</span>
        <button class="btn ghost sm" id="dl" style="margin-left:auto">Download results CSV</button></div>
        <div class="tbl-wrap"><table><thead><tr>${cols.map(([k, h]) => `<th data-k="${k}" class="${k === key ? `sorted ${asc ? "asc" : ""}` : ""}">${h}</th>`).join("")}</tr></thead>
        <tbody>${rows.map(x => `<tr class="clickable" data-id="${esc(x.bond_id)}">${cols.map(([k, , f]) => `<td>${f(x[k], x)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
      el.querySelectorAll("th").forEach(th => th.onclick = () => { asc = th.dataset.k === key ? !asc : true; key = th.dataset.k; draw(); });
      el.querySelectorAll("tr.clickable").forEach(tr => tr.onclick = () => {
        const id = tr.dataset.id, b = terms[id]; if (!b) return;
        const row = r.rows.find(x => x.bond_id === id);   // open it at the price this book was valued at
        State.lastBond = { bond: b, quote: { clean_price: +row.clean_price.toFixed(6) } };
        location.hash = `#/price?bond=${encodeURIComponent(id)}`;
      });
      $("#dl").onclick = () => {
        const keys = Object.keys(r.rows[0] || {});
        const csv = [keys.join(","), ...r.rows.map(x => keys.map(k => { const v = x[k]; const s = v == null ? "" : String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; }).join(","))].join("\n");
        const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" })); a.download = "pricing_report.csv"; a.click();
      };
    };
    draw();
  } else {
    el.innerHTML = r.errors.length ? `<p class="muted small">Bad records are isolated: they are listed here and the rest of the book is priced normally.</p>
      <div class="tbl-wrap"><table><thead><tr><th>Bond</th><th class="l">Stage</th><th class="l">Reason</th></tr></thead><tbody>
      ${r.errors.map(e => `<tr><td>${esc(e.bond_id)}</td><td class="l"><span class="pill">${esc(e.stage)}</span></td><td class="l">${esc(e.error)}</td></tr>`).join("")}</tbody></table></div>`
      : `<div class="ok-box">Every input was valid.</div>`;
  }
}

// ---------------- market
Pages.market = async () => {
  app().innerHTML = loading("Bootstrapping the curve…");
  await getSample();
  const r = State.portfolio && State.portfolio.ok ? State.portfolio : await Engine.call("portfolio", { invest: State.invest });
  if (!State.portfolio) { State.portfolio = r; State.portfolioLabel = "the sample book"; State.portfolioCsv = State.sample.bonds_csv; }
  if (!r.ok) { app().innerHTML = errBox(r.errors); return; }
  const curveTip = (se, p) => `<b>${esc(se.name)}</b><br>${p[0]}y: ${p[1].toFixed(3)}%`;
  app().innerHTML = `
    <h2>Market &amp; auctions</h2><p class="muted" style="margin:6px 0 22px">The curve every bond is measured against, and how primary-issue demand responds to price. Valuation date ${fdate(r.valuation_date)}.</p>
    <div class="card"><h3>Yield curve</h3><p class="muted small" style="margin:4px 0 0">Par yields are the input; zero rates are bootstrapped by the engine (log-linear discount factors). Z-spread and rich/cheap use the zero curve.</p>
      ${lineChart([{ name: "Par yield (input)", label: "Par yield", color: C.coral, pts: r.curve.par, markers: true },
                   { name: "Zero rate (bootstrapped)", label: "Zero rate", color: C.blue, pts: r.curve.zero, markers: true }],
                  { xFmt: v => `${v}y`, yFmt: v => `${v.toFixed(2)}%`, xLabel: "maturity (years)", yLabel: "rate", tipFmt: curveTip, width: 1060, height: 330 })}
      <div class="legend"><span><i class="sw" style="background:${C.coral}"></i>Par yield (input)</span><span><i class="sw" style="background:${C.blue}"></i>Zero rate (bootstrapped)</span></div>
    </div>
    <div class="sec"><h2>Primary auctions</h2><p class="lead">Uniform-price clearing: bids fill from the highest price down until the issue is covered; everyone pays the cut-off.</p>
    ${r.auctions.map(a => a.error ? `<div class="card">${errBox([{ stage: a.bond_id, error: a.error }])}</div>` : `
      <div class="card" style="margin-bottom:18px">
        <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px"><h3>${esc(a.bond_id)}</h3><span class="pill">${a.fully_subscribed ? "Fully subscribed" : "Under-subscribed"}</span></div>
        <div class="grid4" style="margin:14px 0">
          <div class="kpi"><span>Cut-off price</span><b>${num(a.cutoff_price, 4)}</b></div>
          <div class="kpi"><span>Bid-to-cover</span><b>${num(a.bid_to_cover, 2)}×</b><em>${num(a.total_demand, 0)} bid for ${num(a.issue_size, 0)}</em></div>
          <div class="kpi"><span>Demand elasticity</span><b>${a.demand_elasticity == null ? "—" : num(a.demand_elasticity, 0)}</b><em>${a.demand_elasticity == null ? esc(a.elasticity_error || "") : `± ${num(a.elasticity_stderr, 0)} · R² ${num(a.fit_r_squared, 2)}`}</em></div>
          <div class="kpi"><span>Model clearing price</span><b>${num(a.model_clearing_price, 4)}</b><em>from the fitted demand curve</em></div>
        </div>
        ${a.demand ? demandChart(a.demand, a.issue_size, a.cutoff_price, { width: 1060, height: 320 }) : ""}
        <div class="legend"><span><i class="sw line" style="background:${C.blue}"></i>Cumulative demand</span><span><i class="sw line" style="background:${C.coral}"></i>Issue size</span><span><i class="sw line" style="background:${C.navy}"></i>Cut-off</span></div>
        ${a.demand_elasticity != null ? `<p class="small" style="margin:12px 0 0">Reading it: an elasticity of ${num(a.demand_elasticity, 0)} means a 0.01% lower price draws about ${num(Math.abs(a.demand_elasticity) / 100, 1)}% more demand. Bond buyers are extremely price-sensitive because a tiny price change is a meaningful yield change.</p>` : ""}
        <details class="adv" style="margin-top:12px"><summary>Allotments</summary><div class="tbl-wrap" style="margin-top:8px"><table><thead><tr><th>Bidder</th><th>Allotted</th></tr></thead><tbody>
          ${Object.entries(a.allotments).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${num(v, 2)}</td></tr>`).join("")}</tbody></table></div></details>
      </div>`).join("") || `<p class="muted">No auction books in this market data.</p>`}
    </div>`;
  wireTips(app());
};

// ---------------- how it works
Pages.how = async () => {
  app().innerHTML = `
  <h2>How it works</h2><p class="muted" style="margin:6px 0 22px">A pricing engine first, a website second: every number on this site comes from the same Python code the tests verify.</p>
  <div class="steps">
    <div class="card"><h3>Read the term sheet</h3><p class="small muted">Coupon, dates, day count, business-day rule, holiday calendar, record date, calls, puts, amortization. Anything invalid is refused with a reason.</p></div>
    <div class="card"><h3>Build every cash flow</h3><p class="small muted">Settle T+n on the holiday calendar, generate the coupon schedule backwards from maturity (stubs, month-ends), accrued interest, and one redemption scenario per call/put date.</p></div>
    <div class="card"><h3>Solve, then explain</h3><p class="small muted">A safeguarded Newton solver finds every yield at once on flat arrays; yield-to-worst is the minimum across scenarios. The results are then phrased for investors and for desks.</p></div>
  </div>
  <div class="sec grid2">
    <div class="card"><h3>The formulas</h3>
      <p class="small muted">Street-convention (ICMA) yield, per ₹100 face, with w = fraction of the current period still to run:</p>
      <div class="formula">Dirty(y) = Σ CFᵢ / (1 + y/f)^(w + i)<br>Clean = Dirty − Accrued</div>
      <p class="small muted">XIRR, the annual effective yield on actual payment dates:</p>
      <div class="formula">Σ CFᵢ / (1 + r)^(daysᵢ / 365) = Dirty</div>
      <p class="small muted">Demand elasticity from the bid book, fitted by least squares:</p>
      <div class="formula">ln Q = a + ε · ln P</div></div>
    <div class="card"><h3>What the 215 tests prove</h3><ul class="check">
      <li>Par bond prices at exactly 100 on coupon dates, for 7 day counts × 4 frequencies</li><li>Price ⇄ yield round-trip within 10⁻¹⁰</li>
      <li>Price is monotone and convex in yield</li><li>Duration &amp; convexity match finite differences</li>
      <li>Yield-to-worst ≤ YTM on every random bond</li><li>XIRR reprices the dirty price</li>
      <li>The curve reprices its own inputs</li><li>Fast vector path = scalar reference path</li>
      <li>Runs are bitwise deterministic</li><li>Auctions never over-allot</li>
      <li>Every quote ends in exactly one of priced / refused</li><li>Website rupee flows discount back to the amount invested</li></ul></div>
  </div>
  <div class="sec card"><h3>Performance</h3><p class="small muted">20,000 seeded synthetic bonds with every feature enabled (742k cash flows), single thread on a laptop.</p>
    <div class="grid4" style="margin-top:10px">
      <div class="kpi"><span>Vector kernel</span><b>16,938/s</b><em>bonds, yield + risk</em></div>
      <div class="kpi"><span>Speed-up</span><b>5.0×</b><em>vs scalar reference</em></div>
      <div class="kpi"><span>End to end</span><b>911/s</b><em>schedules, options, XIRR, Z-spread</em></div>
      <div class="kpi"><span>Max difference</span><b>2.1e-12</b><em>vector vs scalar yield</em></div>
    </div></div>
  <div class="sec card cool"><h3>Where is the engine running right now?</h3>
    <p class="small" style="margin:6px 0 0">${Engine.mode === "browser"
      ? "Inside this browser tab. The site loaded the bondpricer Python package and NumPy into Pyodide (CPython compiled to WebAssembly), so there is no server and your files never leave your device."
      : "In the local Python server started by <code>python -m bondpricer serve</code>. The hosted version runs the same package inside the browser with Pyodide."}
    The JavaScript only draws; it never computes a price. <a href="https://github.com/Meghs21/yubi-challenge-bond-pricing" target="_blank" rel="noopener">Read the source ↗</a></p></div>`;
};

// ------------------------------------------------------------------ router & boot
function route() {
  const [path, qs] = (location.hash.slice(2) || "").split("?");
  const name = Pages[path] ? path : "home";
  document.querySelectorAll("#links a").forEach(a => a.classList.toggle("on", a.dataset.r === name));
  $("#links").classList.remove("open");
  Tip.hide();
  window.scrollTo(0, 0);
  Pages[name](new URLSearchParams(qs || "")).catch(e => { app().innerHTML = errBox([{ stage: "app", error: String(e.message || e) }]); console.error(e); });
}

Engine.listeners.push((state, text) => {
  const chip = $("#engine-chip"); chip.className = `engine-chip ${state}`; chip.querySelector("span").textContent = text;
});
$("#menu").onclick = () => $("#links").classList.toggle("open");
window.addEventListener("hashchange", route);
Engine.init().catch(e => console.error(e));
route();
