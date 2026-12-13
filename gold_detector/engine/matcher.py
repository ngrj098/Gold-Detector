"""Pair Delta and Bybit instruments (spec section 6).

Match key: underlying + call/put + strike + IST expiry DATE. The exact settlement
instants are kept separately, so a same-date pair whose instants differ is a
CALENDAR_OFFSET (e.g. Bybit 08:00 UTC vs Delta 12:00 UTC), never exact arbitrage.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from datetime import date, datetime

from ..config import IST
from ..models import Instrument
from .quantities import Grid, common_grid

EXACT = "EXACT_CANDIDATE"
CALENDAR = "CALENDAR_OFFSET"


def ist_date(ms: int) -> date:
    return datetime.fromtimestamp(ms / 1000, tz=IST).date()


@dataclass(frozen=True)
class Pair:
    asset: str
    option_type: str
    strike: object  # Decimal
    expiry_date_ist: date
    delta: Instrument
    bybit: Instrument
    grid: Grid  # common executable size grid, precomputed once per catalog

    @cached_property
    def offset_s(self) -> int:
        """Delta expiry minus Bybit expiry, seconds (positive = Bybit settles first)."""
        return (self.delta.expiry_ms - self.bybit.expiry_ms) // 1000

    @cached_property
    def match_class(self) -> str:
        return EXACT if self.delta.expiry_ms == self.bybit.expiry_ms else CALENDAR

    def is_live(self, now_ms: int) -> bool:
        return now_ms < min(self.delta.expiry_ms, self.bybit.expiry_ms)

    @cached_property
    def pair_id(self) -> str:
        return f"{self.delta.symbol}|{self.bybit.symbol}"


def _key(i: Instrument):
    return (i.asset, i.option_type, i.strike, ist_date(i.expiry_ms))


def match(delta: list[Instrument], bybit: list[Instrument]) -> list[Pair]:
    by_key: dict = {}
    for b in bybit:
        k = _key(b)
        cur = by_key.get(k)
        # If a venue lists the same economic contract twice (e.g. USDC and USDT
        # settled), prefer USDT, then the earliest-listed symbol for determinism.
        if cur is None or (b.settle_ccy == "USDT", -len(b.symbol)) > (cur.settle_ccy == "USDT", -len(cur.symbol)):
            by_key[k] = b
    pairs, seen = [], set()
    for d in sorted(delta, key=lambda x: x.symbol):
        k = _key(d)
        if k in seen:
            continue  # ambiguous duplicate on Delta: keep first, deterministic
        b = by_key.get(k)
        if b is not None:
            seen.add(k)
            pairs.append(Pair(d.asset, d.option_type, d.strike, k[3], d, b, common_grid(d, b)))
    return pairs
