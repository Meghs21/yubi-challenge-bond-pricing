"""Command-line entry point: ``python -m bondpricer <command>``."""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

from . import bench
from .engine import price_book
from .marketdata import load_bonds, load_market
from .report import console_table, write_outputs
from .report_html import write_html
from .synth import FIELDS, generate


def cmd_price(args) -> int:
    bonds, bond_errors = load_bonds(args.bonds)
    market, mkt_errors = load_market(args.market)
    res = price_book(bonds, market, vectorized=not args.scalar, upstream_errors=bond_errors + mkt_errors)
    summary = write_outputs(res, args.out)
    write_html(res, Path(args.out) / "report.html")
    print(console_table(res))
    print(f"\npriced {summary['priced']} | rejected {summary['rejected']} | auctions {summary['auctions']}"
          f" | outputs -> {args.out} (open report.html for the investor & advisor views)")
    for a in res.auctions:
        if "error" in a:
            print(f"  auction {a['bond_id']}: ERROR {a['error']}")
            continue
        el = a.get("demand_elasticity")
        print(f"  auction {a['bond_id']}: cut-off {a['cutoff_price']:.4f}, bid/cover {a['bid_to_cover']:.2f}, "
              f"demand elasticity {el:.2f} (R^2 {a['fit_r_squared']:.3f})" if el is not None else
              f"  auction {a['bond_id']}: cut-off {a['cutoff_price']}, elasticity n/a")
    return 0


def write_dataset(out_dir: Path, rows: list[dict], market: dict) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "bonds.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    (out_dir / "market.json").write_text(json.dumps(market, indent=1), encoding="utf-8")


def cmd_generate(args) -> int:
    rows, market = generate(args.n, seed=args.seed, adversarial_fraction=args.adversarial)
    write_dataset(Path(args.out), rows, market)
    print(f"wrote {len(rows)} term sheets / {len(market['quotes'])} quotes to {args.out}")
    return 0


def cmd_bench(args) -> int:
    result = bench.run(n=args.n, seed=args.seed)
    print(json.dumps(result, indent=1))
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(result, indent=1), encoding="utf-8")
    return 0


def cmd_demo(args) -> int:
    t0 = time.perf_counter()
    out = Path(args.out)
    print("=" * 78 + "\n[1/3] Sample portfolio (data/sample)\n" + "=" * 78)
    cmd_price(argparse.Namespace(bonds=args.data / "bonds.csv", market=args.data / "market.json",
                                 out=out / "sample", scalar=False))

    print("\n" + "=" * 78 + "\n[2/3] Out-of-sample adversarial portfolio (seed 2026, 15% malformed)\n" + "=" * 78)
    rows, market = generate(2000, seed=2026, adversarial_fraction=0.15)
    write_dataset(out / "adversarial_input", rows, market)
    bonds, be = load_bonds(out / "adversarial_input" / "bonds.csv")
    mkt, me = load_market(out / "adversarial_input" / "market.json")
    res = price_book(bonds, mkt, upstream_errors=be + me)
    write_outputs(res, out / "adversarial")
    stages: dict[str, int] = {}
    for e in res.errors:
        stages[e["stage"]] = stages.get(e["stage"], 0) + 1
    print(f"priced {len(res.rows)} | rejected {len(res.errors)} by stage {stages} | no crash")

    print("\n" + "=" * 78 + f"\n[3/3] Benchmark ({args.bench_n} bonds)\n" + "=" * 78)
    cmd_bench(argparse.Namespace(n=args.bench_n, seed=11, out=str(out / "benchmark.json")))
    print(f"\ndemo finished in {time.perf_counter() - t0:.1f}s -> {out}")
    return 0


def cmd_serve(args) -> int:
    from .server import serve
    serve(args.host, args.port)
    return 0


def cmd_site(args) -> int:
    from .server import build_site
    out = build_site(args.out)
    print(f"static site -> {out} (serve the folder with any static host; the engine runs in the browser)")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="bondpricer", description="Deterministic bond pricing engine")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("price", help="price a portfolio")
    sp.add_argument("--bonds", type=Path, required=True)
    sp.add_argument("--market", type=Path, required=True)
    sp.add_argument("--out", type=Path, default=Path("out"))
    sp.add_argument("--scalar", action="store_true", help="use the scalar reference path")
    sp.set_defaults(fn=cmd_price)

    sg = sub.add_parser("generate", help="write a seeded synthetic dataset")
    sg.add_argument("--n", type=int, default=1000)
    sg.add_argument("--seed", type=int, default=7)
    sg.add_argument("--adversarial", type=float, default=0.0)
    sg.add_argument("--out", type=Path, default=Path("data/synthetic"))
    sg.set_defaults(fn=cmd_generate)

    sb = sub.add_parser("bench", help="throughput / latency benchmark")
    sb.add_argument("--n", type=int, default=20000)
    sb.add_argument("--seed", type=int, default=11)
    sb.add_argument("--out", type=str, default="")
    sb.set_defaults(fn=cmd_bench)

    sd = sub.add_parser("demo", help="sample run + adversarial run + benchmark")
    sd.add_argument("--data", type=Path, default=Path("data/sample"))
    sd.add_argument("--out", type=Path, default=Path("out"))
    sd.add_argument("--bench-n", type=int, default=20000)
    sd.set_defaults(fn=cmd_demo)

    sw = sub.add_parser("serve", help="run the web app (calculator, portfolio, market) locally")
    sw.add_argument("--host", default="127.0.0.1")
    sw.add_argument("--port", type=int, default=8000)
    sw.set_defaults(fn=cmd_serve)

    ss = sub.add_parser("site", help="build the static website (engine runs in-browser) into a folder")
    ss.add_argument("--out", type=Path, default=Path("_site"))
    ss.set_defaults(fn=cmd_site)

    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
