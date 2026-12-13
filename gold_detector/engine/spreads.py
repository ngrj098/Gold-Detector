"""Cross-venue spread candidates (spec sections 7, 12.2).

Diff $  = short-venue bid - long-venue ask   (per 1 unit of underlying)
Diff %  = Diff / long ask * 100              (raw premium ratio, not a return on capital)
Net     = Diff - estimated taker fees on both legs (USD treated as ~USDT; see flags)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from ..config import DIR_BYBIT_LONG, DIR_DELTA_LONG
from ..models import Instrument, Quote
from .fees import FeeRule
from .matcher import EXACT, Pair


@dataclass
class Candidate:
    pair: Pair
    direction: str
    long_inst: Instrument
    short_inst: Instrument
    long_q: Quote
    short_q: Quote
    long_ask: Decimal
    short_bid: Decimal
    diff: Decimal
    diff_pct: Decimal
    fee_long: Decimal | None
    fee_short: Decimal | None
    net: Decimal | None
    top_size: Decimal | None  # common executable underlying size at top of book
    quote_age_s: float
    flags: list[str] = field(default_factory=list)

    @property
    def rankable_net(self) -> Decimal | None:
        """Headline net: same expiry, fresh quotes, and feasible top-of-book size."""
        if self.pair.match_class != EXACT or self.top_size is None:
            return None
        return None if "STALE" in self.flags or "HELD_QUOTE" in self.flags else self.net

    @property
    def opportunity_id(self) -> str:
        return f"{self.pair.pair_id}|{self.direction}"


def _age_s(q: Quote, side: str, now_ms: int) -> float:
    ts = q.venue_ts_ms or q.recv_ms
    if side in q.held_sides:
        last_seen = q.ask_seen_ms if side == "ask" else q.bid_seen_ms
        ts = min(ts, last_seen)
    return max(0.0, (now_ms - ts) / 1000)


def build(pairs: list[Pair], dq: dict[str, Quote], bq: dict[str, Quote],
          fees: dict[str, FeeRule], directions: tuple[str, ...], now_ms: int,
          max_age_s: float) -> tuple[list[Candidate], dict[str, int]]:
    stats = {"no_quote": 0, "invalid": 0, "stale": 0}
    out: list[Candidate] = []
    for p in pairs:
        if not p.is_live(now_ms):
            continue
        d, b = dq.get(p.delta.symbol), bq.get(p.bybit.symbol)
        if d is None or b is None:
            stats["no_quote"] += 1
            continue
        if not (d.valid and b.valid):
            stats["invalid"] += 1  # quarantined (crossed/malformed), T11
            continue
        pair_stale = False
        grid = p.grid
        legs = []
        if DIR_DELTA_LONG in directions:
            legs.append((DIR_DELTA_LONG, p.delta, p.bybit, d, b))
        if DIR_BYBIT_LONG in directions:
            legs.append((DIR_BYBIT_LONG, p.bybit, p.delta, b, d))
        for direction, li, si, lq, sq in legs:
            # T08/T09/T10: need a positive long ask AND short bid with size.
            if lq.ask is None or sq.bid is None:
                continue
            age = max(_age_s(lq, "ask", now_ms), _age_s(sq, "bid", now_ms))
            stale = age > max_age_s
            pair_stale |= stale
            diff = sq.bid - lq.ask
            pct = diff / lq.ask * 100
            fl = fees[li.venue].per_unit(lq.index_price, lq.ask)
            fs = fees[si.venue].per_unit(sq.index_price, sq.bid)
            net = diff - fl - fs if fl is not None and fs is not None else None
            top = grid.floor(min(lq.ask_qty_base, sq.bid_qty_base)
                             if lq.ask_qty_base and sq.bid_qty_base else None)
            flags = []
            if p.match_class != EXACT:
                flags.append("EXPIRY_MISMATCH")
            if li.settle_ccy != si.settle_ccy:
                flags.append("CURRENCY_BASIS")
            if net is None:
                flags.append("FEE_UNVERIFIED")
            if top is None:
                flags.append("SIZE_INCOMPATIBLE")
            if "ask" in lq.held_sides or "bid" in sq.held_sides:
                flags.append("HELD_QUOTE")
            if stale:
                flags.append("STALE")
            if p.option_type == "CALL":
                flags.append("SHORT_CALL_UNBOUNDED")
            out.append(Candidate(p, direction, li, si, lq, sq, lq.ask, sq.bid, diff, pct,
                                 fl, fs, net, top, age, flags))
        if pair_stale:
            stats["stale"] += 1
    return out, stats
