"""Write engine output to disk (CSV + JSON) and render a console summary."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .engine import EngineResult

ROUND = 8
COLUMNS = ("bond_id", "settlement_date", "quote_type", "clean_price", "dirty_price",
           "accrued_interest", "factor", "ytm_pct", "ytw_pct", "xirr_pct", "workout_type", "workout_date",
           "best_put_yield_pct", "best_put_date", "macaulay_duration", "modified_duration", "convexity",
           "dv01", "yield_elasticity", "curve_fair_clean", "rich_cheap", "z_spread_bps",
           "benchmark_spread_bps", "years_to_maturity", "next_coupon_date", "ex_coupon")


def _fmt(v):
    if isinstance(v, float):
        return f"{v:.{ROUND}f}"
    return "" if v is None else v


def write_outputs(res: EngineResult, out_dir: str | Path) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "pricing_report.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(COLUMNS)
        for r in res.rows:
            w.writerow([_fmt(r[c]) for c in COLUMNS])
    (out / "pricing_report.json").write_text(json.dumps(res.rows, indent=1), encoding="utf-8")
    (out / "errors.json").write_text(json.dumps(res.errors, indent=1), encoding="utf-8")
    (out / "auctions.json").write_text(json.dumps(res.auctions, indent=1), encoding="utf-8")
    summary = {
        "quotes_in": res.n_quotes,
        "priced": len(res.rows),
        "rejected": len(res.errors),
        "auctions": len(res.auctions),
        "curve_pillars": [{"t": float(t), "zero_cc_pct": round(float(r) * 100, 6)}
                          for t, r in zip(res.curve.times, res.curve.zero_rates)],
        "timings_ms": res.timings_ms,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary


def console_table(res: EngineResult, limit: int = 15) -> str:
    hdr = f"{'bond_id':<18}{'clean':>11}{'accrued':>9}{'ytm%':>9}{'ytw%':>9}{'modDur':>8}{'conv':>9}{'dv01':>8}{'zspd bp':>9}{'r/c':>8}"
    lines = [hdr, "-" * len(hdr)]
    for r in res.rows[:limit]:
        zs = "n/a" if r["z_spread_bps"] is None else f"{r['z_spread_bps']:.1f}"
        lines.append(f"{r['bond_id']:<18}{r['clean_price']:>11.4f}{r['accrued_interest']:>9.4f}"
                     f"{r['ytm_pct']:>9.4f}{r['ytw_pct']:>9.4f}{r['modified_duration']:>8.3f}{r['convexity']:>9.2f}"
                     f"{r['dv01']:>8.4f}{zs:>9}{r['rich_cheap']:>8.3f}")
    if len(res.rows) > limit:
        lines.append(f"... {len(res.rows) - limit} more rows in pricing_report.csv")
    return "\n".join(lines)
