"""Framework-free request handling: validated parameters in, JSON-ready dicts out.

All accounting uses Decimal; values are converted to float only for display.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from .config import ASSETS, CALL, CATALOG_TTL_S, DIR_BYBIT_LONG, DIR_DELTA_LONG, IST
from .engine import scenarios
from .engine.fees import FeeRule
from .engine.matcher import EXACT, Pair
from .engine.quantities import floor_to, fx_weighted_qty, native_qty, walk
from .engine.spreads import Candidate, build
from .models import Book
from .poller import Poller, Snapshot

D = Decimal
MAX_ROWS = 2000
MAX_BOOK_SKEW_MS = 5000
MAX_CLOCK_LEAD_MS = 1000
DIRECTIONS = {
    "both": (DIR_DELTA_LONG, DIR_BYBIT_LONG),
    "delta_long": (DIR_DELTA_LONG,),
    "bybit_long": (DIR_BYBIT_LONG,),
}


@dataclass(frozen=True)
class ScanParams:
    assets: tuple[str, ...]
    expiry: str  # "all" or YYYY-MM-DD (IST)
    types: tuple[str, ...]
    sort: str  # diff | pct | net | expiry
    min_diff: Decimal
    min_pct: Decimal
    min_price: Decimal
    directions: tuple[str, ...]
    max_age: float
    show_stale: bool
    hide_calls: bool
    fees: dict


def now_ms() -> int:
    return int(time.time() * 1000)


def f(x):
    return float(x) if x is not None else None


def fee_rules(d_rate: float, d_cap: float, b_rate: float, b_cap: float, gst: float) -> dict:
    """Sidebar inputs are percentages; convert to fractions."""
    g = D(str(gst)) / 100
    return {"DELTA": FeeRule(D(str(d_rate)) / 100, D(str(d_cap)) / 100, g),
            "BYBIT": FeeRule(D(str(b_rate)) / 100, D(str(b_cap)) / 100, g)}


def fmt_ts(ms: int) -> dict:
    utc = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    return {"utc": f"{utc:%d-%m-%Y %H:%M} UTC", "ist": f"{utc.astimezone(IST):%d-%m-%Y %H:%M} IST",
            "countdown": countdown(ms)}


def countdown(ms: int) -> str:
    s = (ms - now_ms()) // 1000
    if s <= 0:
        return "expired"
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    return f"{d}d {h}h {rem // 60}m" if d else f"{h}h {rem // 60}m {rem % 60}s"


# ---------------------------------------------------------------- scanner
def current_pairs(snap: Snapshot, p: ScanParams, t: int) -> list[Pair]:
    return [pr for a in p.assets for pr in snap.pairs.get(a, [])
            if pr.is_live(t) and pr.option_type in p.types
            and (p.expiry == "all" or pr.expiry_date_ist.isoformat() == p.expiry)]


def _sort_key(sort: str):
    def key(c: Candidate):
        if sort == "pct":
            k = -c.diff_pct
        elif sort == "net":
            net = c.rankable_net
            k = -net if net is not None else D("Infinity")
        elif sort == "expiry":
            k = min(c.pair.delta.expiry_ms, c.pair.bybit.expiry_ms)
        else:
            k = -c.diff
        return (k, c.opportunity_id)  # deterministic tie-break, rows do not jump
    return key


def scan(snap: Snapshot, p: ScanParams):
    t = now_ms()
    pairs = current_pairs(snap, p, t)
    dq, bq = snap.venue_quotes("DELTA", p.assets), snap.venue_quotes("BYBIT", p.assets)
    cands, stats = build(pairs, dq, bq, p.fees, p.directions, t, p.max_age)
    positive = [c for c in cands if c.diff > 0]
    shown = [c for c in positive
             if c.diff >= p.min_diff and c.diff_pct >= p.min_pct and c.long_ask >= p.min_price
             and (p.show_stale or "STALE" not in c.flags)
             and not (p.hide_calls and c.pair.option_type == CALL)]
    shown.sort(key=_sort_key(p.sort))
    return pairs, cands, positive, shown, stats


_RISK_LABELS = {"CURRENCY_BASIS": "USD/USDT", "STALE": "STALE", "SIZE_INCOMPATIBLE": "no size",
                "FEE_UNVERIFIED": "fee ?", "SHORT_CALL_UNBOUNDED": "short call", "HELD_QUOTE": "HELD QUOTE"}


def risk_text(c: Candidate) -> str:
    parts = ["Exact expiry" if c.pair.match_class == EXACT
             else f"Calendar {c.pair.offset_s / 3600:+.1f}h"]
    parts += [_RISK_LABELS[fl] for fl in c.flags if fl in _RISK_LABELS]
    return " · ".join(parts)


def row(c: Candidate) -> dict:
    dqt, bqt = (c.long_q, c.short_q) if c.direction == DIR_DELTA_LONG else (c.short_q, c.long_q)
    risk = risk_text(c)
    return {
        "id": c.opportunity_id, "asset": c.pair.asset, "expiry": c.pair.expiry_date_ist.strftime("%d-%m-%Y"),
        "strike": f(c.pair.strike), "cp": "Call" if c.pair.option_type == CALL else "Put",
        "d_bid": f(dqt.bid), "d_ask": f(dqt.ask), "b_bid": f(bqt.bid), "b_ask": f(bqt.ask),
        "buy_on": "Delta" if c.direction == DIR_DELTA_LONG else "Bybit",
        "diff": f(c.diff), "pct": f(c.diff_pct), "net": f(c.net), "risk": risk,
        "risk_warn": "Calendar" in risk or "STALE" in risk or "HELD_QUOTE" in c.flags,
        "size": f(c.top_size), "age": round(c.quote_age_s, 1),
        "held_quote": "HELD_QUOTE" in c.flags,
        "calendar_offset": c.pair.match_class != EXACT,
        "label": ws_label(c.pair, c.direction),
    }


def status_items(snap: Snapshot, assets, max_age: float, t: int) -> list[dict]:
    cat = {(s.venue, s.asset): s for s in snap.cat_status}
    items = []
    for a in assets:
        for venue, name in (("DELTA", "Delta"), ("BYBIT", "Bybit")):
            c = cat.get((venue, a))
            q = snap.quote_status.get((venue, a))
            age = (t - q.fetched_ms) / 1000 if q else None
            if c and c.ok and q and q.ok and age is not None and age <= max_age:
                cls, text = "ok", f"{name} {a}: {c.count:,} contracts"
                tip = (f"{name} {a}: {c.count:,} live option products in the catalog (refreshed every "
                       f"{CATALOG_TTL_S // 60} min). Ticker feed OK, last poll {age:.1f}s ago, "
                       f"{q.count:,} matched tickers parsed.")
            elif c and c.ok and (q is None or q.ok):
                cls, text = "warn", f"{name} {a}: {c.count:,} contracts (waiting for quotes)"
                tip = f"{name} {a}: catalog loaded; ticker feed is slow or not polled yet."
            else:
                err = (q.error if q and not q.ok else (c.error if c else "no data"))
                cls, text = "bad", f"{name} {a}: {err}"
                tip = (f"{name} {a} feed problem: {err}. Its rows are excluded or flagged STALE "
                       "until the feed recovers (automatic retry with backoff).")
            items.append({"cls": cls, "text": text, "tip": tip})
    return items


def scan_payload(snap: Snapshot, p: ScanParams) -> dict:
    t = now_ms()
    pairs, cands, positive, shown, stats = scan(snap, p)
    nets = [net for c in shown if (net := c.rankable_net) is not None]
    dearer = {(DIR_DELTA_LONG,): "Bybit dearer than Delta",
              (DIR_BYBIT_LONG,): "Delta dearer than Bybit"}.get(p.directions, "Positive cross spreads")
    blocked = sorted({s.venue.title() for s in list(snap.cat_status) + list(snap.quote_status.values())
                      if s.asset in p.assets and not s.ok and "403" in s.error})
    warn = ""
    if stats["stale"] or stats["invalid"]:
        warn = (f'{stats["stale"]} pair(s) with stale quotes, {stats["invalid"]} quarantined '
                "(crossed/malformed book).")
    expiries = sorted({pr.expiry_date_ist.isoformat() for a in p.assets
                       for pr in snap.pairs.get(a, []) if pr.is_live(t)})
    return {
        "t": t,
        "updated": datetime.fromtimestamp(t / 1000, tz=IST).strftime("%I:%M:%S %p IST"),
        "metrics": {"matched": len(pairs), "positive": len(positive), "shown": len(shown),
                    "best_net": f(max(nets)) if nets else None, "dearer_label": dearer},
        "status": status_items(snap, p.assets, p.max_age, t),
        "blocked": blocked,
        "warn": warn,
        "no_pairs": not pairs,
        "expiries": expiries,
        "rows": [row(c) for c in shown[:MAX_ROWS]],
        "truncated": len(shown) > MAX_ROWS,
    }


# ---------------------------------------------------------------- worksheet
def ws_label(pair: Pair, direction: str) -> str:
    buy = "Delta" if direction == DIR_DELTA_LONG else "Bybit"
    return (f"{pair.asset} {pair.expiry_date_ist:%d-%m-%Y} {pair.strike:,} "
            f"{'C' if pair.option_type == CALL else 'P'} · buy {buy}")


def find_pair(snap: Snapshot, pair_id: str) -> Pair | None:
    for a in ASSETS:
        for pr in snap.pairs.get(a, []):
            if pr.pair_id == pair_id:
                return pr
    return None


def parse_shocks(text: str) -> list[Decimal] | None:
    try:
        vals = [D(x.strip()) for x in text.split(",") if x.strip()][:25]
    except InvalidOperation:
        return None
    if any(not v.is_finite() or abs(v) > 1000 for v in vals):
        return None
    return vals


def _book_time(book: Book, t: int) -> int | None:
    """Use the older venue/receive time when both exist; reject implausible clocks."""
    times = [v for v in (book.ts_ms, book.recv_ms) if v is not None]
    if not times or any(v <= 0 or v > t + MAX_CLOCK_LEAD_MS for v in times):
        return None
    return min(times)


def worksheet_payload(poller: Poller, snap: Snapshot, p: ScanParams, opp_id: str,
                      target: float | None, mode: str, center_on: str, shocks_txt: str,
                      fx_delta: Decimal, fx_bybit: Decimal) -> dict:
    pair_id, _, direction = opp_id.rpartition("|")
    pair = find_pair(snap, pair_id)
    if pair is None or direction not in (DIR_DELTA_LONG, DIR_BYBIT_LONG):
        return {"ok": False, "error": "This contract pair is no longer listed on both venues."}

    t = now_ms()
    if not pair.is_live(t):
        return {"ok": False, "error": "EXPIRED_PAIR: at least one contract has reached expiry."}

    long_i, short_i = (pair.delta, pair.bybit) if direction == DIR_DELTA_LONG else (pair.bybit, pair.delta)
    out: dict = {
        "ok": True, "label": ws_label(pair, direction), "asset": pair.asset,
        "title": f"{pair.asset} {pair.strike:,} {'Call' if pair.option_type == CALL else 'Put'}",
        "long": {"venue": long_i.venue.title(), "symbol": long_i.symbol},
        "short": {"venue": short_i.venue.title(), "symbol": short_i.symbol},
        "delta_expiry": fmt_ts(pair.delta.expiry_ms), "bybit_expiry": fmt_ts(pair.bybit.expiry_ms),
        "warnings": [], "info": None, "error": None, "notes": [],
        "grid": {"step": f(pair.grid.step), "min": f(pair.grid.min_qty)},
    }
    if pair.match_class != EXACT:
        first = "Bybit" if pair.bybit.expiry_ms < pair.delta.expiry_ms else "Delta"
        out["warnings"].append(
            f"CALENDAR_OFFSET: {first} settles {abs(pair.offset_s) / 3600:.1f} h earlier. If the short "
            "leg settles first in the money you pay it in full, and the later long can still expire "
            "worthless. If the long settles first, the short is left uncovered. This is not arbitrage.")
    if short_i.option_type == CALL:
        out["warnings"].append("Short call: loss is open-ended if the legs do not offset (no same-venue wing).")

    dq, bq = snap.venue_quotes("DELTA", (pair.asset,)), snap.venue_quotes("BYBIT", (pair.asset,))
    found, _ = build([pair], dq, bq, p.fees, (direction,), t, p.max_age)
    if not found:
        out["info"] = ("This pair has no executable quote in this direction right now (missing ask/bid "
                       "or quarantined book). It will reappear when quotes return.")
        return out
    c = found[0]
    grid = pair.grid
    out["default_target"] = f(c.top_size or grid.min_qty)
    tgt = D(str(target)) if target is not None else (c.top_size or grid.min_qty)

    if mode == "underlying":
        q_delta = q_bybit = floor_to(tgt, grid.step)
        residual = D(0)
    else:
        q_delta = floor_to(tgt, pair.delta.base_step)
        q_bybit, residual = fx_weighted_qty(q_delta, fx_delta, fx_bybit, pair.bybit.base_step)
    if q_delta < pair.delta.min_qty_base or q_bybit < pair.bybit.min_qty_base or q_bybit <= 0:
        out["error"] = "SIZE_INCOMPATIBLE: no feasible size on both venues' order grids for this target."
        return out
    for inst, qty in ((pair.delta, q_delta), (pair.bybit, q_bybit)):
        if inst.max_qty_base is not None and qty > inst.max_qty_base:
            out["error"] = (f"SIZE_ABOVE_VENUE_LIMIT: {inst.venue.title()} allows up to "
                            f"{inst.max_qty_base} {pair.asset} under the listed limit. Reduce the target.")
            return out
    if residual:
        out["notes"].append(f"Bybit leg floored to {q_bybit} {pair.asset}; residual {residual:.6f} "
                            f"{pair.asset} unhedged in INR terms.")

    d_book, b_book = poller.watch_pair(pair)
    if d_book is None or b_book is None:
        out["info"] = "Loading order books… (polled every second while this worksheet is open)"
        return out
    if d_book.error or b_book.error:
        out["error"] = f"Order book unavailable: {d_book.error or b_book.error}"
        return out

    book_t = now_ms()
    if not pair.is_live(book_t):
        out["error"] = "EXPIRED_PAIR: at least one contract has reached expiry."
        return out
    d_time, b_time = _book_time(d_book, book_t), _book_time(b_book, book_t)
    max_age_ms = p.max_age * 1000
    if d_time is None or b_time is None or book_t - min(d_time, b_time) > max_age_ms:
        out["error"] = "STALE_BOOK: fresh, timestamped order books are required from both venues."
        return out
    if abs(d_time - b_time) > min(MAX_BOOK_SKEW_MS, max_age_ms):
        out["error"] = "BOOK_TIME_SKEW: the two snapshots are too far apart for a combined estimate."
        return out

    is_dl = long_i.venue == "DELTA"
    long_book, short_book = (d_book, b_book) if is_dl else (b_book, d_book)
    q_long, q_short = (q_delta, q_bybit) if is_dl else (q_bybit, q_delta)
    fx_long, fx_short = (fx_delta, fx_bybit) if is_dl else (fx_bybit, fx_delta)
    lf, sf = walk(long_book.asks, q_long), walk(short_book.bids, q_short)
    if lf.insufficient or sf.insufficient:
        out["error"] = (f"INSUFFICIENT_DEPTH: visible depth supports only {lf.filled} {pair.asset} on the "
                        f"buy leg and {sf.filled} {pair.asset} on the sell leg. No full-size estimate shown.")
        return out

    gross = scenarios.gross_credit_inr(q_long, lf.vwap, fx_long, q_short, sf.vwap, fx_short)
    ticker_stale = any(
        book_t - (q.venue_ts_ms or q.recv_ms) > max_age_ms
        or (q.venue_ts_ms or q.recv_ms) > book_t + MAX_CLOCK_LEAD_MS
        for q in (c.long_q, c.short_q)
    )
    fee_l = None if ticker_stale else p.fees[long_i.venue].for_fills(c.long_q.index_price, lf.consumed)
    fee_s = None if ticker_stale else p.fees[short_i.venue].for_fills(c.short_q.index_price, sf.consumed)
    fees_inr = (fee_l * fx_long + fee_s * fx_short) if fee_l is not None and fee_s is not None else None
    net = gross - fees_inr if fees_inr is not None else None
    paid = q_long * lf.vwap * fx_long
    out["metrics"] = {"gross": f(gross), "fees": f(fees_inr), "net": f(net),
                      "ratio": f(net / paid * 100) if net is not None and paid else None}

    def order(side, inst, q, fill, unit):
        return {"venue": inst.venue.title(), "side": side, "symbol": inst.symbol,
                "qty_native": f"{native_qty(inst, q).normalize():,f}", "unit": unit,
                "qty_base": str(q), "asset": pair.asset, "limit": f"{fill.worst_price:,}",
                "limit_op": "≤" if side == "BUY" else "≥", "vwap": f"{fill.vwap:,.4f}",
                "ccy": inst.quote_ccy}
    out["orders"] = [order("BUY", long_i, q_long, lf, "contracts" if is_dl else pair.asset),
                     order("SELL", short_i, q_short, sf, pair.asset if is_dl else "contracts")]

    if fees_inr is None:
        out["scenario_error"] = "Entry fees are unavailable or use stale ticker data. Net and scenarios are withheld."
        return out

    shocks = parse_shocks(shocks_txt)
    if shocks is None:
        out["scenario_error"] = "Shocks must be comma-separated numbers between -1000 and 1000."
        return out
    center = pair.strike if center_on == "strike" else (c.long_q.index_price or pair.strike)
    lv = scenarios.levels(center, shocks)
    values = [[f(scenarios.settlement_pnl_inr(pair.option_type, pair.strike, gross, q_long, s_long,
                                              fx_long, q_short, s_short, fx_short, fees_inr)["total"])
               for s_long in lv] for s_short in lv]
    out["scenario"] = {
        "row_label": f"{short_i.venue.title()} settles", "col_label": f"{long_i.venue.title()} settles",
        "levels": [f(x) for x in lv], "values": values,
        "min": min(min(r) for r in values) if values else None,
    }
    return out


# ---------------------------------------------------------------- health
def health_payload(snap: Snapshot, p: ScanParams) -> dict:
    t = now_ms()
    feeds = [{"venue": s.venue, "asset": s.asset, "feed": s.kind, "state": s.state, "ok": s.ok,
              "rows": s.count, "age": round((t - s.fetched_ms) / 1000, 1), "error": s.error}
             for s in list(snap.cat_status) + list(snap.quote_status.values())]
    pairs, cands, positive, shown, stats = scan(snap, p)
    api_rates = sorted({(i.taker_rate, i.premium_cap) for a in ASSETS for i in snap.delta_cat.get(a, [])
                        if i.taker_rate is not None}, key=str)
    mismatch = any(r != p.fees["DELTA"].rate or c_ != p.fees["DELTA"].cap for r, c_ in api_rates)
    return {
        "feeds": feeds,
        "summary": {"pairs": len(pairs), "candidates": len(cands), "no_quote": stats["no_quote"],
                    "stale": stats["stale"], "invalid": stats["invalid"],
                    "catalog_version": snap.catalog_version, "quote_version": snap.quote_version},
        "delta_api_fees": [f"{r} / {c_}" for r, c_ in api_rates],
        "fee_mismatch": mismatch,
    }
