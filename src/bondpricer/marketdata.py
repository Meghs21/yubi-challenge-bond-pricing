"""Input loading and validation.

Loaders never raise on a single bad record: each bad row/quote becomes an
error record ``{"bond_id", "stage", "error"}`` so one malformed input cannot
take down a whole batch.  Structurally broken files (unparseable JSON, missing
valuation date or curve) do raise - there is nothing meaningful to price.
"""
from __future__ import annotations

import csv
import io
import json
import math
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Mapping

from .curve import ParInstrument
from .elasticity import Bid
from .instruments import FixedRateBond, TermSheetError


@dataclass(frozen=True)
class Quote:
    bond_id: str
    clean_price: float | None = None
    yield_: float | None = None        # decimal

    def __post_init__(self) -> None:
        if (self.clean_price is None) == (self.yield_ is None):
            raise ValueError("quote must have exactly one of clean_price / yield_pct")
        if self.clean_price is not None and not (math.isfinite(self.clean_price) and self.clean_price > 0):
            raise ValueError(f"clean price must be positive and finite, got {self.clean_price}")
        if self.yield_ is not None and not (math.isfinite(self.yield_) and -0.5 < self.yield_ < 5.0):
            raise ValueError(f"yield out of supported range (-50%, 500%): {self.yield_}")


@dataclass(frozen=True)
class AuctionBook:
    bond_id: str
    issue_size: float
    bids: tuple[Bid, ...]


@dataclass(frozen=True)
class MarketData:
    valuation_date: date
    curve_instruments: tuple[ParInstrument, ...]
    quotes: tuple[Quote, ...]
    holidays: dict[str, tuple[date, ...]] = field(default_factory=dict)
    auctions: tuple[AuctionBook, ...] = ()


def _err(bond_id: Any, stage: str, msg: str) -> dict:
    return {"bond_id": str(bond_id), "stage": stage, "error": msg}


def parse_bond_rows(rows: Iterable[Mapping[str, Any]]) -> tuple[list[FixedRateBond], list[dict]]:
    bonds, errors = [], []
    for lineno, row in enumerate(rows, start=2):
        try:
            bonds.append(FixedRateBond.from_mapping(row))
        except TermSheetError as exc:
            errors.append(_err(row.get("bond_id") or f"<line {lineno}>", "term_sheet", str(exc)))
    return bonds, errors


def parse_bonds_csv(text: str) -> tuple[list[FixedRateBond], list[dict]]:
    """Term sheets from CSV text (uploads, the web API). Same rules as ``load_bonds``."""
    return parse_bond_rows(csv.DictReader(io.StringIO(text)))


def load_bonds(path: str | Path) -> tuple[list[FixedRateBond], list[dict]]:
    with open(path, newline="", encoding="utf-8") as fh:
        return parse_bond_rows(csv.DictReader(fh))


def parse_market(raw: dict) -> tuple[MarketData, list[dict]]:
    errors: list[dict] = []
    try:
        val = date.fromisoformat(raw["valuation_date"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("market data needs a valid ISO 'valuation_date'") from None

    curve = []
    for c in raw.get("curve") or []:
        curve.append(ParInstrument(float(c["tenor_years"]), float(c["par_yield_pct"]) / 100.0,
                                   int(c.get("frequency", 2))))
    if not curve:
        raise ValueError("market data needs a non-empty 'curve'")

    quotes = []
    for q in raw.get("quotes") or []:
        bid = q.get("bond_id", "<missing>")
        try:
            cp = q.get("clean_price")
            yp = q.get("yield_pct")
            quotes.append(Quote(str(bid),
                                None if cp is None else float(cp),
                                None if yp is None else float(yp) / 100.0))
        except (TypeError, ValueError) as exc:
            errors.append(_err(bid, "quote", str(exc)))

    holidays = {}
    for cal, days in (raw.get("holidays") or {}).items():
        holidays[str(cal).upper()] = tuple(date.fromisoformat(d) for d in days)

    auctions = []
    for a in raw.get("auctions") or []:
        bid = a.get("bond_id", "<missing>")
        try:
            auctions.append(AuctionBook(
                str(bid), float(a["issue_size"]),
                tuple(Bid(str(b["bidder"]), float(b["price"]), float(b["quantity"])) for b in a["bids"])))
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(_err(bid, "auction", f"malformed auction book: {exc}"))

    return MarketData(val, tuple(curve), tuple(quotes), holidays, tuple(auctions)), errors


def load_market(path: str | Path) -> tuple[MarketData, list[dict]]:
    with open(path, encoding="utf-8") as fh:
        return parse_market(json.load(fh))
