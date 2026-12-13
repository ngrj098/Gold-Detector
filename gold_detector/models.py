"""Normalized, venue-neutral data models. All money/size values are Decimal."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any


def dec(value: Any) -> Decimal | None:
    """Parse an exchange value into a finite Decimal, or None if missing/invalid."""
    if value is None or value == "":
        return None
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def pos(value: Any) -> Decimal | None:
    """Like dec() but only strictly positive values survive (zero price = no quote)."""
    d = dec(value)
    return d if d is not None and d > 0 else None


def canon(d: Decimal) -> Decimal:
    """Canonical strike form shared by both venues: no trailing zeros, no exponent
    (Decimal('31000.00') and Decimal('31000') both -> 31000, not 3.1E+4)."""
    n = d.normalize()
    return n.quantize(Decimal(1)) if n.as_tuple().exponent > 0 else n


@dataclass(frozen=True)
class Instrument:
    venue: str  # "DELTA" | "BYBIT"
    symbol: str
    asset: str  # BTC / ETH / XAUT
    option_type: str  # CALL / PUT
    strike: Decimal
    expiry_ms: int  # exact settlement instant, UTC epoch ms
    contract_value: Decimal  # underlying units per 1 native quantity unit
    base_step: Decimal  # smallest order increment in underlying units
    min_qty_base: Decimal
    max_qty_base: Decimal | None
    tick_size: Decimal | None
    quote_ccy: str
    settle_ccy: str
    taker_rate: Decimal | None = None  # as reported by the venue API, if any
    premium_cap: Decimal | None = None
    product_id: int | None = None


@dataclass(frozen=True)
class Quote:
    symbol: str
    bid: Decimal | None
    ask: Decimal | None
    bid_qty_base: Decimal | None
    ask_qty_base: Decimal | None
    bid_qty_native: Decimal | None
    ask_qty_native: Decimal | None
    mark: Decimal | None
    index_price: Decimal | None
    option_delta: Decimal | None
    iv: Decimal | None
    venue_ts_ms: int | None  # venue's own timestamp for this quote
    recv_ms: int  # local receive time
    valid: bool = True
    invalid_reason: str = ""
    held_sides: tuple = ()  # sides carried over from an earlier poll ("bid"/"ask")
    bid_seen_ms: int = 0  # local time each side was last actually present
    ask_seen_ms: int = 0


@dataclass
class SourceStatus:
    venue: str
    asset: str
    kind: str  # "catalog" | "quotes"
    ok: bool
    count: int = 0
    error: str = ""
    state: str = "LIVE_REST"  # LIVE_REST | DEGRADED_REST | RATE_LIMITED | DISCONNECTED
    fetched_ms: int = 0


@dataclass(frozen=True)
class Level:
    price: Decimal
    qty_base: Decimal


@dataclass
class Book:
    symbol: str
    bids: list[Level] = field(default_factory=list)  # best (highest) first
    asks: list[Level] = field(default_factory=list)  # best (lowest) first
    ts_ms: int | None = None
    error: str = ""
    recv_ms: int | None = None
