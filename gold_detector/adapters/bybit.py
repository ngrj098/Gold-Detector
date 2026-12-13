"""Bybit V5 public REST adapter, category=option.

Docs: https://bybit-exchange.github.io/docs/v5/intro
- GET /v5/market/instruments-info  cursor pagination (result.nextPageCursor)
- GET /v5/market/tickers           bid1Size/ask1Size are in base coin
- GET /v5/market/orderbook         b/a = [[price, size], ...], size in base coin
Every response must have retCode == 0.
"""

from __future__ import annotations

import time

from ..config import ASSETS, BYBIT_REST, CALL, PUT
from ..http import VenueError, get_json
from ..models import Book, Instrument, Level, Quote, canon, dec, pos

VENUE = "BYBIT"
_TYPES = {"Call": CALL, "Put": PUT}


def _check(payload: dict) -> dict:
    if not isinstance(payload, dict) or payload.get("retCode") != 0:
        msg = payload.get("retMsg") if isinstance(payload, dict) else None
        raise VenueError(f"Bybit error: {msg!r}")
    return payload


def fetch_instruments(assets=ASSETS) -> dict[str, list[Instrument]]:
    out: dict[str, list[Instrument]] = {}
    for asset in assets:
        out[asset] = _fetch_asset_instruments(asset)
    return out


def _fetch_asset_instruments(asset: str) -> list[Instrument]:
    now_ms = int(time.time() * 1000)
    insts: list[Instrument] = []
    cursor = None
    for _ in range(50):
        params = {"category": "option", "baseCoin": asset, "limit": 500}
        if cursor:
            params["cursor"] = cursor
        res = _check(get_json(f"{BYBIT_REST}/v5/market/instruments-info", params))["result"] or {}
        for it in res.get("list") or []:
            inst = _parse_instrument(it, asset, now_ms)
            if inst:
                insts.append(inst)
        cursor = res.get("nextPageCursor")
        if not cursor:
            break
    return insts


def _parse_instrument(it: dict, asset: str, now_ms: int) -> Instrument | None:
    try:
        if it.get("status") != "Trading" or it.get("baseCoin") != asset:
            return None
        otype = _TYPES.get(it.get("optionsType"))
        parts = str(it["symbol"]).split("-")  # e.g. BTC-24SEP27-35000-P-USDT
        strike = pos(parts[2]) if len(parts) >= 4 else None
        expiry = int(it.get("deliveryTime"))
        lot = it.get("lotSizeFilter") or {}
        step, mn = pos(lot.get("qtyStep")), pos(lot.get("minOrderQty"))
        if otype is None or strike is None or step is None or expiry <= now_ms:
            return None
        return Instrument(
            venue=VENUE, symbol=str(it["symbol"])[:64], asset=asset, option_type=otype,
            strike=canon(strike), expiry_ms=expiry, contract_value=dec(1),
            base_step=step, min_qty_base=mn or step, max_qty_base=pos(lot.get("maxOrderQty")),
            tick_size=pos((it.get("priceFilter") or {}).get("tickSize")),
            quote_ccy=it.get("quoteCoin") or "USDT", settle_ccy=it.get("settleCoin") or "USDT",
        )
    except (KeyError, TypeError, ValueError):
        return None


def fetch_quotes(asset: str, wanted: set | None = None, prev_digest: str = ""):
    """Returns (quotes_by_symbol or None if unchanged since prev_digest, digest)."""
    payload, digest = get_json(f"{BYBIT_REST}/v5/market/tickers",
                               {"category": "option", "baseCoin": asset}, skip_digest=prev_digest)
    if payload is None:
        return None, digest
    _check(payload)
    recv = int(time.time() * 1000)
    venue_ts = payload.get("time") if isinstance(payload.get("time"), int) else None
    out: dict[str, Quote] = {}
    for t in (payload.get("result") or {}).get("list") or []:
        sym = t.get("symbol")
        if not sym or (wanted is not None and sym not in wanted):
            continue  # only parse contracts that are matched with Delta
        bid, ask = pos(t.get("bid1Price")), pos(t.get("ask1Price"))
        bsz, asz = pos(t.get("bid1Size")), pos(t.get("ask1Size"))
        valid, reason = True, ""
        if bid is not None and ask is not None and bid > ask:
            valid, reason = False, "crossed book"
        out[sym] = Quote(
            symbol=sym, bid=bid if bsz else None, ask=ask if asz else None,
            bid_qty_base=bsz if bid else None, ask_qty_base=asz if ask else None,
            bid_qty_native=bsz, ask_qty_native=asz,
            mark=pos(t.get("markPrice")), index_price=pos(t.get("indexPrice")),
            option_delta=dec(t.get("delta")), iv=dec(t.get("markIv")),
            venue_ts_ms=venue_ts, recv_ms=recv, valid=valid, invalid_reason=reason,
        )
    return out, digest


def fetch_book(inst: Instrument, depth: int = 25) -> Book:
    try:
        res = _check(get_json(f"{BYBIT_REST}/v5/market/orderbook",
                              {"category": "option", "symbol": inst.symbol, "limit": depth}))["result"]
    except VenueError as exc:
        return Book(inst.symbol, error=str(exc))

    recv_ms = int(time.time() * 1000)
    def side(rows):
        lv = []
        for row in rows or []:
            if isinstance(row, list) and len(row) >= 2:
                p, s = pos(row[0]), pos(row[1])
                if p and s:
                    lv.append(Level(p, s))
        return lv

    bids = sorted(side(res.get("b")), key=lambda l: l.price, reverse=True)
    asks = sorted(side(res.get("a")), key=lambda l: l.price)
    return Book(inst.symbol, bids, asks, res.get("ts") if isinstance(res.get("ts"), int) else None, recv_ms=recv_ms)
