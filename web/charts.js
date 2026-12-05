/* Small SVG chart kit: thin marks, recessive grid, legend + direct labels, hover tooltips. */
const C = { navy: "#121926", coral: "#F86147", blue: "#2B7EF7", slate: "#576272", line: "#E3E8EF" };

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

const Tip = {
  el: null,
  show(html, x, y) {
    this.el = this.el || document.getElementById("tip");
    this.el.innerHTML = html; this.el.hidden = false;
    const w = this.el.offsetWidth, h = this.el.offsetHeight;
    this.el.style.left = Math.min(window.innerWidth - w - 8, x + 14) + "px";
    this.el.style.top = Math.max(8, y - h - 10) + "px";
  },
  hide() { if (this.el) this.el.hidden = true; },
};

/* attach tooltip behaviour to every [data-tip] inside a container */
function wireTips(root) {
  root.querySelectorAll("[data-tip]").forEach(el => {
    el.addEventListener("mousemove", e => Tip.show(el.getAttribute("data-tip"), e.clientX, e.clientY));
    el.addEventListener("mouseleave", () => Tip.hide());
  });
}

function niceTicks(lo, hi, n = 4) {
  const span = hi - lo || 1, raw = span / n, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw);
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}

/* stacked interest/principal bars per payment date */
function paymentChart(payments, fmtMoney, fmtDate, { width = 620, height = 210 } = {}) {
  if (!payments.length) return "";
  const L = 62, R = 10, T = 12, B = 26, pw = width - L - R, ph = height - T - B;
  const vmax = Math.max(...payments.map(p => p.total)) || 1;
  const n = payments.length, slot = pw / n, bw = Math.max(2, Math.min(28, slot - 2));
  const Y = v => T + ph - (v / vmax) * ph;
  let s = `<svg class="chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="Payment schedule">`;
  for (const v of niceTicks(0, vmax, 3).filter(v => v > 0)) {
    s += `<line class="grid" x1="${L}" x2="${width - R}" y1="${Y(v)}" y2="${Y(v)}"/>` +
         `<text class="axis" x="${L - 8}" y="${Y(v) + 4}" text-anchor="end">${esc(fmtMoney(v))}</text>`;
  }
  s += `<line class="base" x1="${L}" x2="${width - R}" y1="${T + ph}" y2="${T + ph}"/>`;
  const rx = Math.min(4, bw / 2);
  payments.forEach((p, i) => {
    const x = L + i * slot + (slot - bw) / 2;
    const hi = (p.interest / vmax) * ph, hp = (p.principal / vmax) * ph;
    if (hi > 0.3) s += `<rect x="${x}" y="${T + ph - hi}" width="${bw}" height="${hi}" rx="${rx}" fill="${C.blue}"/>`;
    if (hp > 0.3) s += `<rect x="${x}" y="${T + ph - hi - hp}" width="${bw}" height="${Math.max(1, hp - 2)}" rx="${rx}" fill="${C.coral}"/>`;
    const tip = `<b>${esc(fmtDate(p.date))}</b><br>Interest ${esc(fmtMoney(p.interest, 2))}<br>Principal ${esc(fmtMoney(p.principal, 2))}<br><b>Total ${esc(fmtMoney(p.total, 2))}</b>`;
    s += `<rect class="hit" x="${L + i * slot}" y="${T}" width="${slot}" height="${ph}" data-tip="${esc(tip)}"/>`;
  });
  const idx = n > 1 ? [0, n - 1] : [0];
  idx.forEach(i => {
    const anchor = n === 1 ? "middle" : i === 0 ? "start" : "end";
    const x = i === 0 ? L + (n === 1 ? slot / 2 : 0) : width - R;
    s += `<text class="axis" x="${x}" y="${height - 6}" text-anchor="${anchor}">${esc(fmtDate(payments[i].date))}</text>`;
  });
  return s + "</svg>";
}

/* multi-series line chart. series: [{name, color, pts:[[x,y]], dash?, markers?, label?}] */
function lineChart(series, { width = 640, height = 280, xFmt = v => v, yFmt = v => v, xLabel = "", yLabel = "",
                             marker = null, endLabels = true, tipFmt = null } = {}) {
  const L = 54, R = endLabels ? 110 : 14, T = 14, B = 34, pw = width - L - R, ph = height - T - B;
  const xs = series.flatMap(s => s.pts.map(p => p[0])), ys = series.flatMap(s => s.pts.map(p => p[1]));
  if (marker) { xs.push(marker[0]); ys.push(marker[1]); }
  let x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  const pad = (y1 - y0) * 0.08 || 0.5; y0 -= pad; y1 += pad;
  if (x1 === x0) x1 = x0 + 1;
  const X = v => L + ((v - x0) / (x1 - x0)) * pw, Y = v => T + ph - ((v - y0) / (y1 - y0)) * ph;
  let s = `<svg class="chart" viewBox="0 0 ${width} ${height}" role="img">`;
  for (const v of niceTicks(y0, y1, 4)) s += `<line class="grid" x1="${L}" x2="${L + pw}" y1="${Y(v)}" y2="${Y(v)}"/><text class="axis" x="${L - 8}" y="${Y(v) + 4}" text-anchor="end">${esc(yFmt(v))}</text>`;
  for (const v of niceTicks(x0, x1, 6)) s += `<text class="axis" x="${X(v)}" y="${T + ph + 18}" text-anchor="middle">${esc(xFmt(v))}</text>`;
  s += `<line class="base" x1="${L}" x2="${L + pw}" y1="${T + ph}" y2="${T + ph}"/>`;
  if (xLabel) s += `<text class="axis" x="${L + pw}" y="${height - 2}" text-anchor="end">${esc(xLabel)}</text>`;
  if (yLabel) s += `<text class="axis" x="${L}" y="${T - 2}" text-anchor="start">${esc(yLabel)}</text>`;
  const labels = [];
  for (const se of series) {
    const d = se.pts.map((p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join(" ");
    s += `<path d="${d}" fill="none" stroke="${se.color}" stroke-width="2" ${se.dash ? `stroke-dasharray="${se.dash}"` : ""} stroke-linejoin="round"/>`;
    if (se.markers) for (const p of se.pts) {
      const tip = tipFmt ? tipFmt(se, p) : `<b>${esc(se.name)}</b><br>${esc(xFmt(p[0]))}: ${esc(yFmt(p[1]))}`;
      s += `<circle cx="${X(p[0])}" cy="${Y(p[1])}" r="4" fill="${se.color}" stroke="#fff" stroke-width="2"/>` +
           `<circle class="hit" cx="${X(p[0])}" cy="${Y(p[1])}" r="11" data-tip="${esc(tip)}"/>`;
    }
    const last = se.pts[se.pts.length - 1];
    if (endLabels && last) labels.push({ y: Y(last[1]) + 4, x: X(last[0]) + 8, text: se.label || se.name });
  }
  labels.sort((a, b) => a.y - b.y);
  for (let i = 1; i < labels.length; i++) if (labels[i].y - labels[i - 1].y < 15) labels[i].y = labels[i - 1].y + 15;
  for (const l of labels) s += `<text class="lbl" x="${l.x}" y="${l.y}">${esc(l.text)}</text>`;
  if (marker) {
    s += `<line x1="${X(marker[0])}" x2="${X(marker[0])}" y1="${T}" y2="${T + ph}" stroke="${C.navy}" stroke-width="1" stroke-dasharray="3 3"/>` +
         `<circle cx="${X(marker[0])}" cy="${Y(marker[1])}" r="6" fill="${C.navy}" stroke="#fff" stroke-width="2"/>`;
  }
  return s + "</svg>";
}

/* cumulative bid-book demand (step) with issue-size and cut-off guides */
function demandChart(demand, issueSize, cutoff, { width = 640, height = 280 } = {}) {
  const L = 64, R = 14, T = 14, B = 34, pw = width - L - R, ph = height - T - B;
  const qs = demand.map(d => d[1]), ps = demand.map(d => d[0]);
  const q1 = Math.max(...qs, issueSize) * 1.05, p0 = Math.min(...ps) - 0.05, p1 = Math.max(...ps) + 0.05;
  const X = q => L + (q / q1) * pw, Y = p => T + ph - ((p - p0) / (p1 - p0)) * ph;
  let s = `<svg class="chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="Demand curve">`;
  for (const v of niceTicks(p0, p1, 4)) s += `<line class="grid" x1="${L}" x2="${L + pw}" y1="${Y(v)}" y2="${Y(v)}"/><text class="axis" x="${L - 8}" y="${Y(v) + 4}" text-anchor="end">${v.toFixed(2)}</text>`;
  for (const v of niceTicks(0, q1, 5)) s += `<text class="axis" x="${X(v)}" y="${T + ph + 18}" text-anchor="middle">${v.toLocaleString("en-IN")}</text>`;
  s += `<line class="base" x1="${L}" x2="${L + pw}" y1="${T + ph}" y2="${T + ph}"/>`;
  let d = `M${X(0)},${Y(demand[0][0])}`;
  demand.forEach(([p, q], i) => { d += ` L${X(q)},${Y(p)}`; if (i + 1 < demand.length) d += ` L${X(q)},${Y(demand[i + 1][0])}`; });
  s += `<path d="${d}" fill="none" stroke="${C.blue}" stroke-width="2"/>`;
  demand.forEach(([p, q]) => {
    s += `<circle cx="${X(q)}" cy="${Y(p)}" r="4" fill="${C.blue}" stroke="#fff" stroke-width="2"/><circle class="hit" cx="${X(q)}" cy="${Y(p)}" r="11" data-tip="${esc(`<b>At ${p.toFixed(2)}</b><br>bidders want ${q.toLocaleString("en-IN")} in total`)}"/>`;
  });
  s += `<line x1="${X(issueSize)}" x2="${X(issueSize)}" y1="${T}" y2="${T + ph}" stroke="${C.coral}" stroke-width="2" stroke-dasharray="5 4"/>` +
       `<text class="lbl" x="${X(issueSize) + 6}" y="${T + 12}">Issue size ${issueSize.toLocaleString("en-IN")}</text>`;
  if (cutoff != null) s += `<line x1="${L}" x2="${L + pw}" y1="${Y(cutoff)}" y2="${Y(cutoff)}" stroke="${C.navy}" stroke-width="1" stroke-dasharray="3 3"/>` +
       `<text class="lbl" x="${L + pw}" y="${Y(cutoff) - 6}" text-anchor="end">Cut-off ${cutoff.toFixed(4)}</text>`;
  s += `<text class="axis" x="${L + pw}" y="${height - 2}" text-anchor="end">cumulative quantity bid</text><text class="axis" x="${L}" y="${T - 2}">price</text>`;
  return s + "</svg>";
}
