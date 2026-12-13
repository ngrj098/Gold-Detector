"""Background market-data poller shared by every browser session.

One daemon thread per (venue, asset) ticker feed polls about once a second, so a
slow feed never delays the others and the UI never waits on the network: each
1-second UI refresh only reads the latest in-memory snapshot. Catalogs refresh
every CATALOG_TTL_S; order books are polled only for pairs a worksheet is
watching, and only matched contracts are parsed. Polling pauses when nobody has
requested data for IDLE_TIMEOUT_S.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, replace

from .adapters import bybit, delta_india
from .config import ASSETS, CATALOG_TTL_S
from .engine.matcher import Pair, match
from .http import VenueError
from .models import Book, Instrument, Quote, SourceStatus

QUOTE_INTERVAL_S = 1.0
BOOK_INTERVAL_S = 1.0
IDLE_TIMEOUT_S = 90
WATCH_TTL_S = 10
# A venue snapshot sometimes omits one side of a quote for a poll or two. Keep the
# last real bid/ask for up to this long so the table does not blink to "—".
SIDE_HOLD_MS = 5000
_VENUES = {"DELTA": delta_india, "BYBIT": bybit}


def _merge_sides(new: dict[str, Quote], old: dict[str, Quote], now: int) -> dict[str, Quote]:
    out: dict[str, Quote] = {}
    for sym, q in new.items():
        p = old.get(sym)
        bid, bq_base, bq_nat, bid_seen = q.bid, q.bid_qty_base, q.bid_qty_native, now
        ask, aq_base, aq_nat, ask_seen = q.ask, q.ask_qty_base, q.ask_qty_native, now
        held = []
        if bid is None:
            bid_seen = p.bid_seen_ms if p else 0
            if p is not None and p.bid is not None and now - p.bid_seen_ms <= SIDE_HOLD_MS:
                bid, bq_base, bq_nat = p.bid, p.bid_qty_base, p.bid_qty_native
                held.append("bid")
        if ask is None:
            ask_seen = p.ask_seen_ms if p else 0
            if p is not None and p.ask is not None and now - p.ask_seen_ms <= SIDE_HOLD_MS:
                ask, aq_base, aq_nat = p.ask, p.ask_qty_base, p.ask_qty_native
                held.append("ask")
        valid, reason = q.valid, q.invalid_reason
        if held and bid is not None and ask is not None and bid > ask:
            # A held side must never create a crossed book: drop the held value instead.
            if "bid" in held:
                bid, bq_base, bq_nat = None, None, None
                held.remove("bid")
            else:
                ask, aq_base, aq_nat = None, None, None
                held.remove("ask")
        out[sym] = replace(q, bid=bid, bid_qty_base=bq_base, bid_qty_native=bq_nat,
                           ask=ask, ask_qty_base=aq_base, ask_qty_native=aq_nat,
                           valid=valid, invalid_reason=reason, held_sides=tuple(held),
                           bid_seen_ms=bid_seen, ask_seen_ms=ask_seen)
    return out


def _expire_held(quotes: dict[str, Quote], now: int) -> dict[str, Quote]:
    """Drop held sides older than SIDE_HOLD_MS when the venue body did not change."""
    out = dict(quotes)
    for sym, q in quotes.items():
        if not q.held_sides:
            continue
        held, kw = list(q.held_sides), {}
        if "bid" in held and now - q.bid_seen_ms > SIDE_HOLD_MS:
            kw.update(bid=None, bid_qty_base=None, bid_qty_native=None)
            held.remove("bid")
        if "ask" in held and now - q.ask_seen_ms > SIDE_HOLD_MS:
            kw.update(ask=None, ask_qty_base=None, ask_qty_native=None)
            held.remove("ask")
        if kw:
            out[sym] = replace(q, held_sides=tuple(held), **kw)
    return out


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class Snapshot:
    catalog_version: int
    delta_cat: dict[str, list[Instrument]]
    bybit_cat: dict[str, list[Instrument]]
    pairs: dict[str, list[Pair]]
    cat_status: list[SourceStatus]
    quotes: dict[tuple[str, str], dict[str, Quote]]
    quote_status: dict[tuple[str, str], SourceStatus]
    quote_version: int

    def venue_quotes(self, venue: str, assets) -> dict[str, Quote]:
        out: dict[str, Quote] = {}
        for a in assets:
            out.update(self.quotes.get((venue, a), {}))
        return out


@dataclass
class _State:
    catalog_version: int = 0
    delta_cat: dict = field(default_factory=dict)
    bybit_cat: dict = field(default_factory=dict)
    pairs: dict = field(default_factory=dict)
    cat_status: list = field(default_factory=list)
    quotes: dict = field(default_factory=dict)
    quote_status: dict = field(default_factory=dict)
    quote_version: int = 0
    books: dict = field(default_factory=dict)  # (venue, symbol) -> Book
    watch: dict = field(default_factory=dict)  # pair_id -> (Instrument, Instrument, last_seen)
    wanted: dict = field(default_factory=dict)  # (venue, asset) -> matched symbols to parse


class Poller:
    def __init__(self, assets=ASSETS):
        self.assets = tuple(assets)
        self._lock = threading.Lock()
        self._s = _State()
        self._last_access = time.monotonic()
        self._catalog_ready = threading.Event()
        self._stop = threading.Event()
        self._threads = [threading.Thread(target=self._catalog_loop, name="gd-catalog", daemon=True),
                         threading.Thread(target=self._book_loop, name="gd-books", daemon=True)]
        for venue in _VENUES:
            for a in self.assets:
                self._threads.append(threading.Thread(target=self._quote_loop, args=(venue, a),
                                                      name=f"gd-{venue}-{a}", daemon=True))
        for t in self._threads:
            t.start()

    # ------------------------------------------------------------ public API
    def touch(self) -> None:
        self._last_access = time.monotonic()

    def wait_ready(self, timeout: float) -> bool:
        self.touch()
        return self._catalog_ready.wait(timeout)

    def snapshot(self) -> Snapshot:
        self.touch()
        with self._lock:
            s = self._s
            return Snapshot(s.catalog_version, s.delta_cat, s.bybit_cat, s.pairs, list(s.cat_status),
                            dict(s.quotes), dict(s.quote_status), s.quote_version)

    def watch_pair(self, pair: Pair) -> tuple[Book | None, Book | None]:
        """Ask for this pair's books to be polled; returns the latest books if any."""
        self.touch()
        with self._lock:
            self._s.watch[pair.pair_id] = (pair.delta, pair.bybit, time.monotonic())
            return (self._s.books.get(("DELTA", pair.delta.symbol)),
                    self._s.books.get(("BYBIT", pair.bybit.symbol)))

    def stop(self) -> None:
        self._stop.set()

    # ------------------------------------------------------------ loops
    def _idle(self) -> bool:
        return time.monotonic() - self._last_access > IDLE_TIMEOUT_S

    def _sleep(self, seconds: float) -> None:
        self._stop.wait(max(seconds, 0.05))

    def _catalog_loop(self) -> None:
        while not self._stop.is_set():
            if self._idle() and self._catalog_ready.is_set():
                self._sleep(1)
                continue
            started = time.monotonic()
            d_out, b_out, statuses = {}, {}, []
            try:
                d_out = delta_india.fetch_instruments(self.assets)
                statuses += [SourceStatus("DELTA", a, "catalog", True, len(d_out.get(a, [])),
                                          fetched_ms=_now_ms()) for a in self.assets]
            except VenueError as exc:
                statuses += [SourceStatus("DELTA", a, "catalog", False, error=str(exc), state=exc.state,
                                          fetched_ms=_now_ms()) for a in self.assets]
            except Exception as exc:
                statuses += [SourceStatus("DELTA", a, "catalog", False,
                                          error=f"internal: {type(exc).__name__}",
                                          state="DEGRADED_REST", fetched_ms=_now_ms()) for a in self.assets]
            for a in self.assets:
                try:
                    b_out[a] = bybit.fetch_instruments((a,))[a]
                    statuses.append(SourceStatus("BYBIT", a, "catalog", True, len(b_out[a]), fetched_ms=_now_ms()))
                except VenueError as exc:
                    statuses.append(SourceStatus("BYBIT", a, "catalog", False, error=str(exc),
                                                 state=exc.state, fetched_ms=_now_ms()))
                except Exception as exc:
                    statuses.append(SourceStatus("BYBIT", a, "catalog", False,
                                                 error=f"internal: {type(exc).__name__}",
                                                 state="DEGRADED_REST", fetched_ms=_now_ms()))
            # Build outside the lock and publish one coherent snapshot per refresh.
            with self._lock:
                old_delta, old_bybit, old_pairs = self._s.delta_cat, self._s.bybit_cat, self._s.pairs
            d_cat, b_cat, pairs, wanted = {}, {}, {}, {}
            for a in self.assets:
                d_cat[a] = d_out.get(a, old_delta.get(a, []))
                b_cat[a] = b_out.get(a, old_bybit.get(a, []))
                try:
                    pairs[a] = match(d_cat[a], b_cat[a])
                except Exception as exc:
                    d_cat[a], b_cat[a], pairs[a] = (old_delta.get(a, []), old_bybit.get(a, []),
                                                   old_pairs.get(a, []))
                    statuses = [replace(st, ok=False, count=0, state="DEGRADED_REST",
                                        error=f"matching error: {type(exc).__name__}")
                                if st.asset == a and st.ok else st for st in statuses]
                wanted[("DELTA", a)] = {pr.delta.symbol for pr in pairs[a]}
                wanted[("BYBIT", a)] = {pr.bybit.symbol for pr in pairs[a]}
            with self._lock:
                s = self._s
                s.delta_cat, s.bybit_cat, s.pairs, s.wanted = d_cat, b_cat, pairs, wanted
                s.cat_status = statuses
                s.catalog_version += 1
            self._catalog_ready.set()
            ok = all(st.ok for st in statuses)
            self._sleep((CATALOG_TTL_S if ok else 15) - (time.monotonic() - started))

    def _quote_loop(self, venue: str, asset: str) -> None:
        mod = _VENUES[venue]
        backoff = 0.0
        digest, wanted_version = "", -1
        while not self._stop.is_set():
            if self._idle():
                self._sleep(0.5)
                continue
            started = time.monotonic()
            with self._lock:
                wanted = self._s.wanted.get((venue, asset))
                version = self._s.catalog_version
            if version != wanted_version:
                digest, wanted_version = "", version  # new catalog: force a full re-parse
            try:
                quotes, digest = mod.fetch_quotes(asset, wanted, digest)
                with self._lock:
                    if quotes is not None:  # None = body unchanged, keep current quotes
                        old = self._s.quotes.get((venue, asset), {})
                        self._s.quotes[(venue, asset)] = _merge_sides(quotes, old, _now_ms())
                        self._s.quote_version += 1
                    else:
                        cur = self._s.quotes.get((venue, asset))
                        if cur and any(q.held_sides for q in cur.values()):
                            self._s.quotes[(venue, asset)] = _expire_held(cur, _now_ms())
                    n = len(self._s.quotes.get((venue, asset), {}))
                    self._s.quote_status[(venue, asset)] = SourceStatus(
                        venue, asset, "quotes", True, n, fetched_ms=_now_ms())
                backoff = 0.0
            except VenueError as exc:
                digest = ""
                backoff = min(max(backoff * 2, 2.0), 30.0)  # exponential, capped
                with self._lock:
                    self._s.quote_status[(venue, asset)] = SourceStatus(
                        venue, asset, "quotes", False, error=str(exc), state=exc.state, fetched_ms=_now_ms())
            except Exception as exc:  # never let a parser bug kill the feed thread
                digest = ""
                backoff = min(max(backoff * 2, 2.0), 30.0)
                with self._lock:
                    self._s.quote_status[(venue, asset)] = SourceStatus(
                        venue, asset, "quotes", False, error=f"internal: {type(exc).__name__}",
                        state="DEGRADED_REST", fetched_ms=_now_ms())
            self._sleep(max(QUOTE_INTERVAL_S, backoff) - (time.monotonic() - started))

    def _book_loop(self) -> None:
        while not self._stop.is_set():
            started = time.monotonic()
            with self._lock:
                now, t = time.monotonic(), _now_ms()
                self._s.watch = {k: v for k, v in self._s.watch.items()
                                 if now - v[2] < WATCH_TTL_S and t < min(v[0].expiry_ms, v[1].expiry_ms)}
                watched = {(i.venue, i.symbol): i for d, b, _ in self._s.watch.values() for i in (d, b)}
                self._s.books = {k: v for k, v in self._s.books.items() if k in watched}
            for key, inst in watched.items():
                if self._stop.is_set():
                    break
                if _now_ms() >= inst.expiry_ms:
                    continue
                try:
                    book = _VENUES[inst.venue].fetch_book(inst)
                except Exception as exc:
                    book = Book(inst.symbol, error=f"{inst.venue.title()} book parser: {type(exc).__name__}")
                with self._lock:
                    self._s.books[key] = book
            self._sleep(BOOK_INTERVAL_S - (time.monotonic() - started))
