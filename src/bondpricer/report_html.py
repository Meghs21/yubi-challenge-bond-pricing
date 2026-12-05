"""Self-contained HTML report with two audiences.

* **Investor view** - how a retail bond investor thinks: "I put in Rs 10,000;
  what lands in my account, when, and what is my return?"  Plain-English
  notes explain calls, puts, amortization and record dates.
* **Advisor view** - what a wealth manager / desk needs: YTM vs yield-to-worst
  and workout, XIRR, duration, DV01, Z-spread, rich/cheap vs the curve, auction
  clearing and demand elasticity, and every rejected input with its reason.

One HTML file, no external requests (fonts fall back to system sans-serif),
no JavaScript dependencies. Every string from input data is HTML-escaped.
Visual language follows Yubi's public site (Inter, navy #121926, coral #F86147,
orange-to-blue accent gradient, soft peach/lavender cards); no logos are used.
"""
from __future__ import annotations

import math
from datetime import date
from html import escape

from .engine import EngineResult

NAVY, CORAL, BLUE, SLATE, LINE = "#121926", "#F86147", "#2B7EF7", "#576272", "#E3E8EF"
FREQ_WORDS = {1: "once a year", 2: "every six months", 4: "every quarter", 12: "every month"}


# ------------------------------------------------------------------ formatting
def inr(x: float, decimals: int = 0) -> str:
    """Indian digit grouping: 1234567.8 -> Rs 12,34,568."""
    neg = x < 0
    s = f"{abs(x):.{decimals}f}"
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return ("-" if neg else "") + "₹" + whole + (f".{frac}" if frac else "")


def nice_date(iso: str | date) -> str:
    d = date.fromisoformat(iso) if isinstance(iso, str) else iso
    return d.strftime("%d %b %Y").lstrip("0")


def pct(x: float | None, d: int = 2) -> str:
    return "—" if x is None or not math.isfinite(x) else f"{x:.{d}f}%"


def num(x: float | None, d: int = 2) -> str:
    return "—" if x is None or not math.isfinite(x) else f"{x:,.{d}f}"


# ------------------------------------------------------------------ investor maths
def investor_plan(res: EngineResult, bond_id: str, invest: float) -> dict:
    """Scale per-100-face cashflows to an investment amount at the dirty price."""
    row = next(r for r in res.rows if r["bond_id"] == bond_id)
    cfs = res.cashflows[bond_id]
    units = invest / row["dirty_price"]            # multiples of 100 face bought
    pays = []
    for d, a, p in zip(cfs.payment_dates, cfs.amounts, cfs.principals or (0.0,) * len(cfs.amounts)):
        pays.append({"date": d, "interest": (a - p) * units, "principal": p * units, "total": a * units})
    total = sum(p["total"] for p in pays)
    return {"row": row, "payments": pays, "total": total, "gain": total - invest,
            "interest": sum(p["interest"] for p in pays), "face": units * 100.0}


def investor_notes(res: EngineResult, bond_id: str) -> list[str]:
    row = next(r for r in res.rows if r["bond_id"] == bond_id)
    b = res.bonds[bond_id]
    notes = []
    when = FREQ_WORDS.get(b.frequency, f"{b.frequency} times a year")
    basis = ("calculated on the actual number of days in each period"
             if b.coupon_basis == "actual" else "a fixed amount each time")
    if b.coupon_rate > 0:
        notes.append(f"Pays {b.coupon_rate * 100:.2f}% interest {when} — {basis}.")
    else:
        notes.append("Pays no interest along the way: you buy below face value and receive the full amount at maturity.")
    clean = row["clean_price"]
    if clean > 100.5:
        notes.append(f"Priced above face value (₹{clean:.2f} per ₹100), so your return is lower than the coupon rate.")
    elif clean < 99.5:
        notes.append(f"Priced below face value (₹{clean:.2f} per ₹100), so your return is higher than the coupon rate.")
    if row["workout_type"] == "call":
        notes.append(f"The issuer can repay early on {nice_date(row['workout_date'])}. At today's price that is the "
                     f"worst case for you: your return would be {pct(row['ytw_pct'])} a year instead of "
                     f"{pct(row['ytm_pct'])}. Plan for {pct(row['ytw_pct'])}.")
    elif b.call_schedule:
        future = [d for d, _ in b.call_schedule if d.isoformat() > row["settlement_date"]]
        if future:
            notes.append(f"The issuer may repay early from {nice_date(future[0])}, but at today's price that would "
                         f"not lower your return.")
    if row["best_put_yield_pct"] is not None:
        notes.append(f"You can ask for your money back on {nice_date(row['best_put_date'])}; "
                     f"doing so would earn {pct(row['best_put_yield_pct'])} a year.")
    if b.amortization:
        parts = ", ".join(f"{p:g}% on {nice_date(d)}" for d, p in b.amortization
                          if d.isoformat() > row["settlement_date"])
        if parts:
            notes.append(f"Part of your principal comes back early ({parts}), so later interest is paid on a smaller amount.")
    if row["ex_coupon"]:
        notes.append("The record date for the next interest payment has passed, so that payment goes to the "
                     "seller; the price already accounts for it.")
    return notes


# ------------------------------------------------------------------ charts (inline SVG)
def cashflow_chart(plan: dict, width: int = 560, height: int = 190) -> str:
    pays = plan["payments"]
    if not pays:
        return ""
    left, right, top, bottom = 56, 12, 14, 28
    pw, ph = width - left - right, height - top - bottom
    vmax = max(p["total"] for p in pays) or 1.0
    n = len(pays)
    slot = pw / n
    bw = max(2.0, min(26.0, slot - 2.0))
    y = lambda v: top + ph - v / vmax * ph  # noqa: E731
    out = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Payment schedule chart" class="chart">']
    for frac in (0.5, 1.0):
        gy = y(vmax * frac)
        out.append(f'<line x1="{left}" x2="{width - right}" y1="{gy:.1f}" y2="{gy:.1f}" class="grid"/>'
                   f'<text x="{left - 6}" y="{gy + 4:.1f}" class="axis" text-anchor="end">{escape(inr(vmax * frac))}</text>')
    out.append(f'<line x1="{left}" x2="{width - right}" y1="{top + ph}" y2="{top + ph}" class="base"/>')
    for i, p in enumerate(pays):
        x = left + i * slot + (slot - bw) / 2
        yi = y(p["interest"])
        h_int = top + ph - yi
        h_pr = p["principal"] / vmax * ph
        tip = (f'{nice_date(p["date"])} · interest {inr(p["interest"], 2)} · principal {inr(p["principal"], 2)}'
               f' · total {inr(p["total"], 2)}')
        out.append('<g class="col">')
        if h_int > 0:
            out.append(f'<rect x="{x:.1f}" y="{yi:.1f}" width="{bw:.1f}" height="{h_int:.1f}" rx="{min(4, bw / 2):.1f}" fill="{BLUE}"/>')
        if h_pr > 0:
            yp = yi - h_pr
            out.append(f'<rect x="{x:.1f}" y="{yp:.1f}" width="{bw:.1f}" height="{max(h_pr - 2, 1):.1f}" rx="{min(4, bw / 2):.1f}" fill="{CORAL}"/>')
        out.append(f'<rect x="{left + i * slot:.1f}" y="{top}" width="{slot:.1f}" height="{ph}" fill="transparent">'
                   f'<title>{escape(tip)}</title></rect></g>')
    for i in sorted({0, n - 1}):
        cx = left + i * slot + slot / 2
        anchor = "start" if i == 0 and n > 1 else "end" if i == n - 1 and n > 1 else "middle"
        out.append(f'<text x="{cx:.1f}" y="{height - 8}" class="axis" text-anchor="{anchor}">'
                   f'{escape(nice_date(pays[i]["date"]))}</text>')
    out.append("</svg>")
    return "".join(out)


def curve_chart(res: EngineResult, width: int = 560, height: int = 220) -> str:
    curve = res.curve
    par = [(i.tenor_years, i.par_yield * 100) for i in curve.instruments]
    zero = [(float(t), float(r) * 100) for t, r in zip(curve.times, curve.zero_rates)]
    if not par:
        return ""
    left, right, top, bottom = 44, 96, 14, 30
    pw, ph = width - left - right, height - top - bottom
    xs = [t for t, _ in par + zero]
    ys = [v for _, v in par + zero]
    x0, x1 = 0.0, max(xs)
    y0, y1 = math.floor(min(ys) * 2) / 2 - 0.25, math.ceil(max(ys) * 2) / 2 + 0.25
    X = lambda t: left + (t - x0) / (x1 - x0) * pw  # noqa: E731
    Y = lambda v: top + ph - (v - y0) / (y1 - y0) * ph  # noqa: E731
    out = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Yield curve chart" class="chart">']
    step = 0.5 if y1 - y0 <= 3 else 1.0
    v = math.ceil(y0 / step) * step
    while v <= y1:
        out.append(f'<line x1="{left}" x2="{left + pw}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" class="grid"/>'
                   f'<text x="{left - 6}" y="{Y(v) + 4:.1f}" class="axis" text-anchor="end">{v:.1f}%</text>')
        v += step
    for t in (0, 5, 10, 20, 30, 40):
        if t <= x1:
            out.append(f'<text x="{X(t):.1f}" y="{height - 10}" class="axis" text-anchor="middle">{t}y</text>')
    # end-of-line labels, nudged apart so they never overlap
    ly = {"par": Y(par[-1][1]) + 4, "zero": Y(zero[-1][1]) + 4}
    if abs(ly["par"] - ly["zero"]) < 15:
        mid = (ly["par"] + ly["zero"]) / 2
        hi, lo = ("par", "zero") if ly["par"] <= ly["zero"] else ("zero", "par")
        ly[hi], ly[lo] = mid - 7.5, mid + 7.5
    for key, pts, color, label in (("par", par, CORAL, "Par yield (input)"),
                                   ("zero", zero, BLUE, "Zero rate (bootstrapped)")):
        path = " ".join(f"{'M' if i == 0 else 'L'}{X(t):.1f},{Y(v):.1f}" for i, (t, v) in enumerate(pts))
        out.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="2"/>')
        for t, v in pts:
            out.append(f'<circle cx="{X(t):.1f}" cy="{Y(v):.1f}" r="4" fill="{color}" stroke="#fff" stroke-width="2">'
                       f'<title>{escape(label)} · {t:g}y · {v:.3f}%</title></circle>')
        lt, lv = pts[-1]
        out.append(f'<text x="{X(lt) + 8:.1f}" y="{ly[key]:.1f}" class="lbl">{escape(label.split(" (")[0])}</text>')
    out.append("</svg>")
    return "".join(out)


# ------------------------------------------------------------------ page
CSS = f"""
*{{box-sizing:border-box}}body{{margin:0;font-family:Inter,"Segoe UI",system-ui,-apple-system,sans-serif;
color:{NAVY};background:#F8FAFC;line-height:1.5}}
.wrap{{max-width:1120px;margin:0 auto;padding:28px 20px 60px}}
.top{{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap}}
h1{{font-size:34px;line-height:1.15;margin:0;font-weight:700}}
.grad{{background:linear-gradient(90deg,#FE5104,#2B7EF7);-webkit-background-clip:text;background-clip:text;color:transparent}}
.sub{{color:{SLATE};margin:6px 0 0}} .tag{{font-size:12px;color:{SLATE};border:1px solid {LINE};border-radius:6px;padding:4px 8px;background:#fff}}
.tabs{{display:flex;gap:8px;margin:24px 0 18px}} input[name=tab]{{position:absolute;opacity:0;pointer-events:none}}
.tabs label{{padding:9px 16px;border-radius:6px;font-weight:500;font-size:15px;cursor:pointer;border:1px solid {LINE};background:#fff}}
#t-inv:checked~.tabs label[for=t-inv],#t-adv:checked~.tabs label[for=t-adv]{{background:{NAVY};color:#fff;border-color:{NAVY}}}
.view{{display:none}} #t-inv:checked~#v-inv,#t-adv:checked~#v-adv{{display:block}}
.grid2{{display:grid;grid-template-columns:repeat(auto-fill,minmax(500px,1fr));gap:18px}}
.card{{background:#fff;border:1px solid {LINE};border-radius:12px;padding:20px}}
.card.warm{{background:linear-gradient(145deg,#FFDACE 0%,#FBFBDD 100%);border:none}}
.card.cool{{background:linear-gradient(145deg,#FCF9DC 0%,#DDE4F7 100%);border:none}}
.bond{{font-weight:600;font-size:17px}} .muted{{color:{SLATE};font-size:13px}}
.hero{{display:flex;gap:28px;margin:12px 0 6px;flex-wrap:wrap}} .hero b{{display:block;font-size:26px;line-height:1.2}}
.hero span{{font-size:12px;color:{SLATE};text-transform:uppercase;letter-spacing:.04em}}
.story{{font-size:15px;margin:8px 0}} ul.notes{{margin:10px 0 0;padding-left:18px}} ul.notes li{{margin:4px 0;font-size:14px}}
.legend{{display:flex;gap:14px;font-size:12px;color:{SLATE};margin-top:6px}} .sw{{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:5px;vertical-align:-1px}}
.chart{{width:100%;max-width:720px;height:auto;margin-top:10px;display:block}} .chart .grid{{stroke:{LINE};stroke-width:1}} .chart .base{{stroke:#9AA4B2;stroke-width:1}}
.chart .axis{{font-size:11px;fill:{SLATE}}} .chart .lbl{{font-size:12px;fill:{NAVY}}} .chart .col:hover rect[fill]{{opacity:.8}}
details{{margin-top:10px}} summary{{cursor:pointer;color:{SLATE};font-size:13px}}
table{{width:100%;border-collapse:collapse;font-size:13px}} th,td{{padding:8px 10px;border-bottom:1px solid {LINE};text-align:right;white-space:nowrap}}
th{{color:{SLATE};font-weight:500;background:#F8FAFC;position:sticky;top:0}} td:first-child,th:first-child{{text-align:left}}
.scroll{{overflow-x:auto}} .pill{{font-size:11px;border-radius:999px;padding:2px 8px;border:1px solid {LINE};color:{SLATE}}}
.kpis{{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-bottom:18px}} .kpis .card b{{font-size:24px;display:block}}
h2{{font-size:20px;margin:28px 0 12px}} .foot{{margin-top:36px;font-size:12px;color:{SLATE}}}
@media(max-width:640px){{.grid2{{grid-template-columns:1fr}}.kpis{{grid-template-columns:1fr 1fr}}h1{{font-size:26px}}}}
"""


def _investor_card(res: EngineResult, bond_id: str, invest: float, warm: bool) -> str:
    plan = investor_plan(res, bond_id, invest)
    row = plan["row"]
    pays = plan["payments"]
    last = pays[-1]["date"] if pays else None
    xirr_v = row["xirr_pct"]
    headline_yield = row["ytw_pct"] if row["workout_type"] == "call" else xirr_v
    headline_label = "Worst-case return p.a." if row["workout_type"] == "call" else "Your return p.a. (XIRR)"
    notes = "".join(f"<li>{escape(n)}</li>" for n in investor_notes(res, bond_id))
    rows_html = "".join(
        f"<tr><td>{escape(nice_date(p['date']))}</td><td>{escape(inr(p['interest'], 2))}</td>"
        f"<td>{escape(inr(p['principal'], 2))}</td><td>{escape(inr(p['total'], 2))}</td></tr>" for p in pays)
    return f"""
<div class="card {'warm' if warm else 'cool'}">
  <div class="bond">{escape(bond_id)}</div>
  <div class="muted">Matures {escape(nice_date(res.bonds[bond_id].maturity_date))} · settles {escape(nice_date(row['settlement_date']))}</div>
  <div class="hero">
    <div><span>{headline_label}</span><b>{escape(pct(headline_yield))}</b></div>
    <div><span>You invest</span><b>{escape(inr(invest))}</b></div>
    <div><span>You receive</span><b>{escape(inr(plan['total']))}</b></div>
  </div>
  <p class="story">{'If the bond is not called early: i' if row['workout_type'] == 'call' else 'I'}nvest {escape(inr(invest))} today and receive {len(pays)} payment{'s' if len(pays) != 1 else ''}
  totalling <b>{escape(inr(plan['total']))}</b> — {escape(inr(plan['interest']))} of interest —
  {('with the last on <b>' + escape(nice_date(last)) + '</b>') if last else ''}.</p>
  <ul class="notes">{notes}</ul>
  {cashflow_chart(plan)}
  <div class="legend"><span><i class="sw" style="background:{BLUE}"></i>Interest</span>
  <span><i class="sw" style="background:{CORAL}"></i>Principal back</span></div>
  <details><summary>Payment calendar ({len(pays)} payments)</summary>
  <div class="scroll"><table><tr><th>Date</th><th>Interest</th><th>Principal</th><th>Total</th></tr>{rows_html}</table></div></details>
</div>"""


def _advisor(res: EngineResult) -> str:
    rows = res.rows
    callable_n = sum(1 for r in rows if res.bonds[r["bond_id"]].call_schedule)
    to_call = sum(1 for r in rows if r["workout_type"] == "call")
    kpis = f"""<div class="kpis">
<div class="card warm"><span class="muted">Bonds priced</span><b>{len(rows)}</b></div>
<div class="card cool"><span class="muted">Inputs rejected</span><b>{len(res.errors)}</b></div>
<div class="card warm"><span class="muted">Callable / working out to call</span><b>{callable_n} / {to_call}</b></div>
<div class="card cool"><span class="muted">Valuation date</span><b>{escape(nice_date(res.valuation_date)) if res.valuation_date else '—'}</b></div></div>"""
    trs = []
    for r in rows:
        rc = r["rich_cheap"]
        rc_txt = f"▲ rich {rc:.2f}" if rc > 0.005 else f"▼ cheap {abs(rc):.2f}" if rc < -0.005 else "fair"
        wo = "maturity" if r["workout_type"] == "maturity" else f"call {nice_date(r['workout_date'])}"
        put = "" if r["best_put_yield_pct"] is None else f" · put {pct(r['best_put_yield_pct'])}"
        trs.append(
            f"<tr><td>{escape(r['bond_id'])}</td><td>{num(r['clean_price'], 4)}</td><td>{num(r['accrued_interest'], 4)}</td>"
            f"<td>{pct(r['ytm_pct'], 3)}</td><td>{pct(r['ytw_pct'], 3)} <span class='pill'>{escape(wo)}</span>{escape(put)}</td>"
            f"<td>{pct(r['xirr_pct'], 3)}</td><td>{num(r['modified_duration'], 3)}</td><td>{num(r['dv01'], 4)}</td>"
            f"<td>{num(r['z_spread_bps'], 1)}</td><td>{escape(rc_txt)}</td><td>{num(r['factor'] * 100, 1)}%</td></tr>")
    table = ("<div class='card scroll'><table><tr><th>Bond</th><th>Clean</th><th>Accrued</th><th>YTM</th>"
             "<th>Yield to worst · workout</th><th>XIRR</th><th>Mod. dur</th><th>DV01</th><th>Z-spread bp</th>"
             "<th>vs curve</th><th>Outstanding</th></tr>" + "".join(trs) + "</table></div>")
    auctions = []
    for a in res.auctions:
        if "error" in a:
            auctions.append(f"<div class='card'><div class='bond'>{escape(a['bond_id'])}</div><p class='muted'>"
                            f"Book rejected: {escape(a['error'])}</p></div>")
            continue
        el = a.get("demand_elasticity")
        el_txt = (f"{el:.1f} ± {a['elasticity_stderr']:.1f} (R² {a['fit_r_squared']:.2f})" if el is not None
                  else escape(a.get("elasticity_error", "n/a")))
        model_px = a.get("model_clearing_price")
        auctions.append(f"""<div class="card"><div class="bond">{escape(a['bond_id'])} · primary auction</div>
<div class="hero"><div><span>Cut-off price</span><b>{num(a['cutoff_price'], 4)}</b></div>
<div><span>Bid-to-cover</span><b>{num(a['bid_to_cover'], 2)}×</b></div>
<div><span>Demand elasticity</span><b>{el_txt}</b></div></div>
<p class="muted">Issue size {num(a['issue_size'], 0)} · demand {num(a['total_demand'], 0)} · allotted {num(a['total_allotted'], 2)}
to {sum(1 for v in a['allotments'].values() if v > 0)} bidders · model clearing price {num(model_px, 4)}.
An elasticity of {num(el, 0) if el is not None else '—'} means a 1% lower price draws roughly {num(abs(el), 0) if el is not None else '—'}% more demand.</p></div>""")
    errs = "".join(f"<tr><td>{escape(e['bond_id'])}</td><td>{escape(e['stage'])}</td><td style='text-align:left;white-space:normal'>{escape(e['error'])}</td></tr>"
                   for e in res.errors)
    return f"""{kpis}
<h2>Portfolio analytics</h2>{table}
<h2>Market curve</h2><div class="card">{curve_chart(res)}
<div class="legend"><span><i class="sw" style="background:{CORAL}"></i>Par yield (input)</span>
<span><i class="sw" style="background:{BLUE}"></i>Zero rate (bootstrapped)</span></div></div>
<h2>Primary issuance &amp; demand</h2><div class="grid2">{''.join(auctions) or '<p class="muted">No auction books supplied.</p>'}</div>
<h2>What we refused to price, and why</h2>
<div class="card scroll"><table><tr><th>Bond</th><th>Stage</th><th style="text-align:left">Reason</th></tr>{errs}</table></div>"""


def render_html(res: EngineResult, invest: float = 10_000.0) -> str:
    cards = "".join(_investor_card(res, r["bond_id"], invest, i % 2 == 0) for i, r in enumerate(res.rows))
    val = escape(nice_date(res.valuation_date)) if res.valuation_date else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Bond pricing report · {val}</title><style>{CSS}</style></head>
<body><div class="wrap">
<div class="top"><div><h1>Fixed returns,<br><span class="grad">priced precisely.</span></h1>
<p class="sub">Every number below is computed by the engine from term sheets and market data as of {val}.</p></div>
<span class="tag">Candidate demo · Yubi Engineering Challenge · not a Yubi product</span></div>
<input type="radio" name="tab" id="t-inv" checked><input type="radio" name="tab" id="t-adv">
<div class="tabs"><label for="t-inv">For investors</label><label for="t-adv">For advisors &amp; desks</label></div>
<section class="view" id="v-inv"><div class="grid2">{cards}</div></section>
<section class="view" id="v-adv">{_advisor(res)}</section>
<p class="foot">Illustration per {escape(inr(invest))} invested at today's dirty price (fractional face value for clarity).
Returns are before tax and assume the issuer pays as scheduled. Yields: YTM/YTW on ICMA street convention; XIRR on actual
payment dates, ACT/365.</p>
</div></body></html>"""


def write_html(res: EngineResult, path, invest: float = 10_000.0) -> None:
    from pathlib import Path
    Path(path).write_text(render_html(res, invest), encoding="utf-8")
