"""Holiday calendars and business-day adjustment conventions.

Calendars are *rule based* (weekend set + fixed-date annual holidays) and can be
extended at runtime with explicit holiday dates supplied in market data, so no
year-specific holiday table is baked into the code.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from enum import Enum
from typing import Iterable

_MAX_SCAN = 370  # a calendar that has no business day within a year is broken


class BusinessDayConvention(str, Enum):
    UNADJUSTED = "UNADJUSTED"
    FOLLOWING = "FOLLOWING"
    MODIFIED_FOLLOWING = "MODIFIED_FOLLOWING"
    PRECEDING = "PRECEDING"
    MODIFIED_PRECEDING = "MODIFIED_PRECEDING"

    @classmethod
    def parse(cls, raw: str) -> "BusinessDayConvention":
        key = re.sub(r"[^A-Z]", "", str(raw).upper())
        try:
            return _BDC_ALIASES[key]
        except KeyError:
            raise ValueError(f"unknown business-day convention: {raw!r}") from None


_BDC_ALIASES = {
    "U": BusinessDayConvention.UNADJUSTED,
    "NONE": BusinessDayConvention.UNADJUSTED,
    "UNADJUSTED": BusinessDayConvention.UNADJUSTED,
    "F": BusinessDayConvention.FOLLOWING,
    "FOLLOWING": BusinessDayConvention.FOLLOWING,
    "MF": BusinessDayConvention.MODIFIED_FOLLOWING,
    "MODFOLLOWING": BusinessDayConvention.MODIFIED_FOLLOWING,
    "MODIFIEDFOLLOWING": BusinessDayConvention.MODIFIED_FOLLOWING,
    "P": BusinessDayConvention.PRECEDING,
    "PRECEDING": BusinessDayConvention.PRECEDING,
    "MP": BusinessDayConvention.MODIFIED_PRECEDING,
    "MODIFIEDPRECEDING": BusinessDayConvention.MODIFIED_PRECEDING,
}


class HolidayCalendar:
    def __init__(self, name: str, *, weekend: Iterable[int] = (5, 6),
                 fixed_annual: Iterable[tuple[int, int]] = (),
                 explicit: Iterable[date] = ()) -> None:
        self.name = name
        self.weekend = frozenset(weekend)
        if len(self.weekend) >= 7:
            raise ValueError("calendar must have at least one working weekday")
        self.fixed_annual = frozenset(fixed_annual)
        self.explicit = frozenset(explicit)

    def with_holidays(self, extra: Iterable[date]) -> "HolidayCalendar":
        return HolidayCalendar(self.name, weekend=self.weekend,
                               fixed_annual=self.fixed_annual,
                               explicit=self.explicit | frozenset(extra))

    def is_business_day(self, d: date) -> bool:
        return not (d.weekday() in self.weekend
                    or (d.month, d.day) in self.fixed_annual
                    or d in self.explicit)

    def _roll(self, d: date, step: int) -> date:
        for _ in range(_MAX_SCAN):
            if self.is_business_day(d):
                return d
            d += timedelta(days=step)
        raise ValueError(f"calendar {self.name} has no business day near {d}")

    def adjust(self, d: date, bdc: BusinessDayConvention) -> date:
        if bdc is BusinessDayConvention.UNADJUSTED or self.is_business_day(d):
            return d
        if bdc is BusinessDayConvention.FOLLOWING:
            return self._roll(d, 1)
        if bdc is BusinessDayConvention.PRECEDING:
            return self._roll(d, -1)
        if bdc is BusinessDayConvention.MODIFIED_FOLLOWING:
            out = self._roll(d, 1)
            return out if out.month == d.month else self._roll(d, -1)
        if bdc is BusinessDayConvention.MODIFIED_PRECEDING:
            out = self._roll(d, -1)
            return out if out.month == d.month else self._roll(d, 1)
        raise ValueError(f"unsupported convention {bdc}")  # pragma: no cover

    def add_business_days(self, d: date, n: int) -> date:
        """T+n settlement. n == 0 rolls a holiday forward to the next business day."""
        if n < 0:
            raise ValueError("negative settlement lag")
        d = self._roll(d, 1)
        for _ in range(n):
            d = self._roll(d + timedelta(days=1), 1)
        return d


_BUILTIN = {
    # Weekends only.
    "WEEKENDS": dict(weekend=(5, 6)),
    # No holidays at all (useful for tests / 24x7 synthetic markets).
    "NONE": dict(weekend=()),
    # Weekends + India's fixed-date national holidays. Floating holidays are
    # supplied per-year through market data ("holidays": {"IN": [...]}).
    "IN": dict(weekend=(5, 6), fixed_annual=((1, 26), (8, 15), (10, 2), (12, 25))),
}


def get_calendar(name: str, extra_holidays: Iterable[date] = ()) -> HolidayCalendar:
    key = str(name).strip().upper()
    if key not in _BUILTIN:
        raise ValueError(f"unknown calendar {name!r}; known: {sorted(_BUILTIN)}")
    return HolidayCalendar(key, **_BUILTIN[key]).with_holidays(extra_holidays)


def known_calendars() -> list[str]:
    return sorted(_BUILTIN)
