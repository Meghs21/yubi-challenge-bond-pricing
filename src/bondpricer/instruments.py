"""Term sheets. All monetary values are per 100 face."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Mapping

from .bizdays import BusinessDayConvention
from .daycount import DayCount
from .schedule import VALID_FREQUENCIES, is_coupon_date


class TermSheetError(ValueError):
    pass


_TRUE = {"1", "true", "yes", "y", "t"}
_FALSE = {"0", "false", "no", "n", "f", ""}


def _parse_bool(raw) -> bool:
    s = str(raw).strip().lower()
    if s in _TRUE:
        return True
    if s in _FALSE:
        return False
    raise TermSheetError(f"not a boolean: {raw!r}")


def _parse_date(raw) -> date:
    try:
        return date.fromisoformat(str(raw).strip())
    except ValueError:
        raise TermSheetError(f"bad ISO date: {raw!r}") from None


def _finite(name: str, x) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        raise TermSheetError(f"{name} is not a number: {x!r}") from None
    if not math.isfinite(v):
        raise TermSheetError(f"{name} must be finite, got {x!r}")
    return v


def _int(name: str, x) -> int:
    v = _finite(name, x)
    if v != int(v):
        raise TermSheetError(f"{name} must be an integer, got {x!r}")
    return int(v)


Events = tuple[tuple[date, float], ...]


def _parse_events(name: str, raw) -> Events:
    """Parse "2028-06-30=25;2029-06-30=25" into ((date, value), ...)."""
    s = "" if raw is None else str(raw).strip()
    if not s:
        return ()
    out = []
    for part in s.split(";"):
        if "=" not in part:
            raise TermSheetError(f"{name}: expected DATE=VALUE, got {part!r}")
        d, v = part.split("=", 1)
        out.append((_parse_date(d), _finite(name, v)))
    return tuple(out)


@dataclass(frozen=True, slots=True)
class FixedRateBond:
    bond_id: str
    issue_date: date
    maturity_date: date
    coupon_rate: float                 # decimal: 0.0718 == 7.18%
    frequency: int                     # coupons per year
    day_count: DayCount
    bdc: BusinessDayConvention = BusinessDayConvention.MODIFIED_FOLLOWING
    calendar: str = "WEEKENDS"
    eom: bool = True
    redemption: float = 100.0
    settlement_days: int = 1
    ex_coupon_days: int = 0            # calendar days before coupon date the bond trades ex
    # "fixed": every regular coupon is exactly 100*c/f (government / Eurobond style).
    # "actual": coupon = 100*c*year_fraction(period) under the bond's day count
    #           (Indian corporate style: amounts vary with the days in each period).
    coupon_basis: str = "fixed"
    # Partial redemptions at par: ((coupon date, % of ORIGINAL face), ...).
    # Coupons accrue on the outstanding notional; the rest redeems at maturity.
    amortization: Events = ()
    # Bermudan options on listed coupon dates: ((date, price per 100 OUTSTANDING), ...).
    # Calls belong to the issuer, puts to the investor.
    call_schedule: Events = ()
    put_schedule: Events = ()

    def __post_init__(self) -> None:
        if not self.bond_id or not str(self.bond_id).strip():
            raise TermSheetError("bond_id is empty")
        if self.maturity_date <= self.issue_date:
            raise TermSheetError(f"{self.bond_id}: maturity {self.maturity_date} not after issue {self.issue_date}")
        if not (math.isfinite(self.coupon_rate) and 0.0 <= self.coupon_rate <= 1.0):
            raise TermSheetError(f"{self.bond_id}: coupon rate must be in [0, 100%], got {self.coupon_rate}")
        if self.frequency not in VALID_FREQUENCIES:
            raise TermSheetError(f"{self.bond_id}: frequency must be one of {VALID_FREQUENCIES}")
        if not (math.isfinite(self.redemption) and self.redemption > 0):
            raise TermSheetError(f"{self.bond_id}: redemption must be positive")
        if not (0 <= self.settlement_days <= 30):
            raise TermSheetError(f"{self.bond_id}: settlement_days must be in [0, 30]")
        if not (0 <= self.ex_coupon_days < 365 // self.frequency):
            raise TermSheetError(f"{self.bond_id}: ex_coupon_days must be shorter than a coupon period")
        if self.coupon_basis not in ("fixed", "actual"):
            raise TermSheetError(f"{self.bond_id}: coupon_basis must be 'fixed' or 'actual'")
        self._check_events("amortization", self.amortization, 0.0, 100.0)
        if sum(p for _, p in self.amortization) >= 100.0 - 1e-9:
            raise TermSheetError(f"{self.bond_id}: amortization must leave principal to redeem at maturity")
        self._check_events("call_schedule", self.call_schedule, 0.0, 1000.0)
        self._check_events("put_schedule", self.put_schedule, 0.0, 1000.0)

    def _check_events(self, name: str, events: Events, lo: float, hi: float) -> None:
        prev = None
        for d, v in events:
            if not (math.isfinite(v) and lo < v < hi):
                raise TermSheetError(f"{self.bond_id}: {name} value {v} outside ({lo}, {hi})")
            if prev is not None and d <= prev:
                raise TermSheetError(f"{self.bond_id}: {name} dates must be strictly increasing")
            if not (self.issue_date < d < self.maturity_date) or                     not is_coupon_date(d, self.maturity_date, self.frequency, self.eom):
                raise TermSheetError(f"{self.bond_id}: {name} date {d} is not a coupon date before maturity")
            prev = d

    def outstanding(self, d: date) -> float:
        """Outstanding principal per 100 original face after all redemptions on or before ``d``."""
        return 100.0 - sum(p for ad, p in self.amortization if ad <= d)

    @property
    def coupon_per_period(self) -> float:
        return 100.0 * self.coupon_rate / self.frequency

    @classmethod
    def from_mapping(cls, row: Mapping[str, str]) -> "FixedRateBond":
        """Build from a CSV row. ``coupon_pct`` is in percent (7.18 == 7.18%)."""
        try:
            return cls(
                bond_id=str(row["bond_id"]).strip(),
                issue_date=_parse_date(row["issue_date"]),
                maturity_date=_parse_date(row["maturity_date"]),
                coupon_rate=_finite("coupon_pct", row["coupon_pct"]) / 100.0,
                frequency=_int("frequency", row["frequency"]),
                day_count=DayCount.parse(row["day_count"]),
                bdc=BusinessDayConvention.parse(row.get("bdc") or "MODIFIED_FOLLOWING"),
                calendar=str(row.get("calendar") or "WEEKENDS").strip().upper(),
                eom=_parse_bool(row.get("eom", "true")),
                redemption=_finite("redemption", row.get("redemption") or 100.0),
                settlement_days=_int("settlement_days", row.get("settlement_days") or 1),
                ex_coupon_days=_int("ex_coupon_days", row.get("ex_coupon_days") or 0),
                coupon_basis=str(row.get("coupon_basis") or "fixed").strip().lower(),
                amortization=_parse_events("amortization", row.get("amortization")),
                call_schedule=_parse_events("call_schedule", row.get("call_schedule")),
                put_schedule=_parse_events("put_schedule", row.get("put_schedule")),
            )
        except KeyError as exc:
            raise TermSheetError(f"missing column {exc.args[0]!r}") from None
        except TermSheetError:
            raise
        except ValueError as exc:  # enum parse errors
            raise TermSheetError(str(exc)) from None
