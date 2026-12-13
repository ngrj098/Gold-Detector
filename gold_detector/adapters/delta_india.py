"""Delta Exchange India public REST adapter (API v2).

Docs: https://docs.delta.exchange  (India host: api.india.delta.exchange)
- GET /v2/products        paginated via meta.after, rate weight 3
- GET /v2/tickers         bulk tickers, quotes.bid_size/ask_size are in CONTRACTS
- GET /v2/l2orderbook/{s} order book, sizes in contracts
Option prices are quoted in USD per 1 unit of underlying; 1 contract =
contract_value underlying units (0.001 BTC, 0.01 ETH, 0.001 XAUT at time of writing).
"""

from __future__ import annotations

import time
from datetime import datetime

from ..config import ASSETS, CALL, DELTA_REST, PUT
from ..http import VenueError, get_json
from ..models import Book, Instrument, Level, Quote, canon, dec, pos

VENUE = "DELTA"
_TYPES = {"call_options": CALL, "put_options": PUT}


def _check(payload: dict) -> dict:
    if not isinstance(payload, dict) or payload.get("success") is not True:
        err = payload.get("error") if isinstance(payload, dict) else None
        raise VenueError(f"Delta error: {err!r}")
    return payload


def _iso_to_ms(s: str) -> int | None:
    try:
        return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000)
    except (AttributeError, ValueError):
        return None


def fetch_instruments(assets=ASSETS) -> dict[str, list[Instrument]]:
    """All live, operational vanilla option products grouped by asset."""
    wanted = set(assets)
    out: dict[str, list[Instrument]] = {a: [] for a in wanted}
    now_ms = int(time.time() * 1000)
    after = None
    for _ in range(100):  # hard page bound
        params = {"contract_types": "call_options,put_options", "page_size": 100}
        if after:
            params["after"] = after
        payload = _check(get_json(f"{DELTA_REST}/v2/products", params))
        for p in payload.get("result") or []:
            inst = _parse_product(p, wanted, now_ms)
            if inst:
                out[inst.asset].append(inst)
        after = (payload.get("meta") or {}).get("after")
        if not after:
            break
    return out


def _parse_product(p: dict, wanted: set, now_ms: int) -> Instrument | None:
    try:
        asset = (p.get("underlying_asset") or {}).get("symbol")
        otype = _TYPES.get(p.get("contract_type"))
        if asset not in wanted or otype is None:
            return None
        if p.get("state") != "live" or p.get("trading_status") != "operational":
            return None
        if p.get("notional_type") not in (None, "vanilla"):
            return None  # only verified linear vanilla payoff (spec 9.2)
        strike, cv = pos(p.get("strike_price")), pos(p.get("contract_value"))
        expiry = _iso_to_ms(p.get("settlement_time") or "")
        if strike is None or cv is None or expiry is None or expiry <= now_ms:
            return None
        specs = p.get("product_specs") or {}
        limit = dec(p.get("position_size_limit"))
        return Instrument(
            venue=VENUE, symbol=str(p["symbol"])[:64], asset=asset, option_type=otype,
            strike=canon(strike), expiry_ms=expiry, contract_value=cv,
            base_step=cv, min_qty_base=cv,
            max_qty_base=(limit * cv) if limit else None,
            tick_size=pos(p.get("tick_size")),
            quote_ccy=(p.get("quoting_asset") or {}).get("symbol", "USD"),
            settle_ccy=(p.get("settling_asset") or {}).get("symbol", "USD"),
            taker_rate=dec(p.get("taker_commission_rate")),
            premium_cap=dec(specs.get("premium_commission_rate")),
            product_id=p.get("id"),
        )
    except (KeyError, TypeError):
        return None


def fetch_quotes(asset: str, wanted: set | None = None, prev_digest: str = ""):
    """Returns (quotes_by_symbol or None if the body is unchanged since prev_digest, digest).
    Delta serves this endpoint from a server-side snapshot refreshed every few seconds, so
    unchanged bodies are common and skipping their parse saves most of the CPU."""
    payload, digest = get_json(f"{DELTA_REST}/v2/tickers", {
        "contract_types": "call_options,put_options", "underlying_asset_symbols": asset},
        skip_digest=prev_digest)
    if payload is None:
        return None, digest
    _check(payload)
    recv = int(time.time() * 1000)
    out: dict[str, Quote] = {}
    for t in payload.get("result") or []:
        sym = t.get("symbol")
        if not sym or (wanted is not None and sym not in wanted):
            continue  # only parse contracts that are matched with Bybit
        cv = pos(t.get("contract_value"))
        if cv is None:
            continue
        q = t.get("quotes") or {}
        g = t.get("greeks") or {}
        bid, ask = pos(q.get("best_bid")), pos(q.get("best_ask"))
        bsz, asz = pos(q.get("bid_size")), pos(q.get("ask_size"))
        ts = t.get("timestamp")
        valid, reason = True, ""
        if bid is not None and ask is not None and bid > ask:
            valid, reason = False, "crossed book"
        out[sym] = Quote(
            symbol=sym, bid=bid if bsz else None, ask=ask if asz else None,
            bid_qty_base=bsz * cv if bsz and bid else None,
            ask_qty_base=asz * cv if asz and ask else None,
            bid_qty_native=bsz, ask_qty_native=asz,
            mark=pos(t.get("mark_price")), index_price=pos(t.get("spot_price")),
            option_delta=dec(g.get("delta")), iv=dec(q.get("mark_iv")),
            venue_ts_ms=int(ts) // 1000 if isinstance(ts, (int, float)) else None,  # us -> ms
            recv_ms=recv, valid=valid, invalid_reason=reason,
        )
    return out, digest


def fetch_book(inst: Instrument, depth: int = 20) -> Book:
    try:
        payload = _check(get_json(f"{DELTA_REST}/v2/l2orderbook/{inst.symbol}", {"depth": depth}))
    except VenueError as exc:
        return Book(inst.symbol, error=str(exc))
    recv_ms = int(time.time() * 1000)
    r = payload.get("result") or {}
    cv = inst.contract_value

    def side(rows):
        lv = []
        for row in rows or []:
            p, s = pos(row.get("price")), pos(row.get("size"))
            if p and s:
                lv.append(Level(p, s * cv))
        return lv

    bids = sorted(side(r.get("buy")), key=lambda l: l.price, reverse=True)
    asks = sorted(side(r.get("sell")), key=lambda l: l.price)
    ts = r.get("last_updated_at")
    return Book(inst.symbol, bids, asks, int(ts) // 1000 if isinstance(ts, (int, float)) else None, recv_ms=recv_ms)
