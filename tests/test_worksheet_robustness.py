import unittest
from dataclasses import replace
from decimal import Decimal as D
from threading import Event, Lock
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from gold_detector.adapters import bybit, delta_india
from gold_detector.api import ScanParams, scan_payload, worksheet_payload
from gold_detector.config import DIR_DELTA_LONG, PUT
from gold_detector.engine.matcher import match
from gold_detector.models import Book, Level
from gold_detector.poller import Poller, Snapshot, _State
from test_scanner_regressions import FEES, NOW, pair, quote


class WorksheetChecks(unittest.TestCase):
    def setUp(self):
        self.pair = pair(100)
        self.params = ScanParams(("BTC",), "all", (PUT,), "net", D(0), D(0), D(0),
                                 (DIR_DELTA_LONG,), 15, False, False, FEES)
        self.clock = patch("gold_detector.api.now_ms", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def snapshot(self, p, index=True, ticker_age=100):
        dl = quote(p.delta.symbol, 80, 100, NOW - ticker_age)
        bq = quote(p.bybit.symbol, 140, 150, NOW - ticker_age)
        if not index:
            dl = replace(dl, index_price=None)
        return Snapshot(1, {}, {}, {"BTC": [p]}, [],
                        {("DELTA", "BTC"): {dl.symbol: dl}, ("BYBIT", "BTC"): {bq.symbol: bq}},
                        {}, 1)

    def worksheet(self, p=None, delta_age=100, bybit_age=100, index=True,
                  target=4, mode="underlying", ticker_age=100, receive_only=False):
        p = p or self.pair

        def book(symbol, age):
            return Book(symbol, [Level(D(140), D(10))], [Level(D(100), D(10))],
                        None if receive_only else NOW - age, recv_ms=NOW - age)

        fake = SimpleNamespace(watch_pair=lambda _: (book(p.delta.symbol, delta_age),
                                                      book(p.bybit.symbol, bybit_age)))
        return worksheet_payload(fake, self.snapshot(p, index, ticker_age), self.params,
                                 f"{p.pair_id}|{DIR_DELTA_LONG}", target, mode, "strike", "-5,0,5",
                                 D(85), D(104))

    def test_fresh_books_produce_order_and_scenario(self):
        for receive_only in (False, True):
            with self.subTest(receive_only=receive_only):
                data = self.worksheet(receive_only=receive_only)
                self.assertEqual(data["orders"][0]["qty_base"], "4")
                self.assertIsNotNone(data["metrics"]["net"])
                self.assertIn("scenario", data)

    def test_stale_or_unaligned_books_withhold_estimate(self):
        for delta_age, bybit_age, reason in (
            (120_000, 120_000, "STALE_BOOK"), (100, 6500, "BOOK_TIME_SKEW"),
            (-2000, 100, "STALE_BOOK"),
        ):
            with self.subTest(reason=reason, ages=(delta_age, bybit_age)):
                data = self.worksheet(delta_age=delta_age, bybit_age=bybit_age)
                self.assertIn(reason, data["error"])
                self.assertNotIn("orders", data)

    def test_venue_caps_are_checked_in_both_sizing_modes(self):
        p = match([replace(self.pair.delta, max_qty_base=D(2))],
                  [replace(self.pair.bybit, max_qty_base=D(2))])[0]
        for mode in ("underlying", "inr"):
            with self.subTest(mode=mode):
                data = self.worksheet(p=p, mode=mode)
                self.assertIn("SIZE_ABOVE_VENUE_LIMIT", data["error"])
                self.assertNotIn("orders", data)

    def test_earliest_expiry_blocks_scanner_and_worksheet(self):
        p = match([replace(self.pair.delta, expiry_ms=NOW)], [self.pair.bybit])[0]
        self.assertEqual(scan_payload(self.snapshot(p), self.params)["rows"], [])
        self.assertIn("EXPIRED_PAIR", self.worksheet(p=p)["error"])

    def test_calendar_row_visible_but_excluded_from_headline(self):
        p = match([self.pair.delta], [replace(self.pair.bybit, expiry_ms=self.pair.bybit.expiry_ms + 1)])[0]
        payload = scan_payload(self.snapshot(p), self.params)
        self.assertIsNone(payload["metrics"]["best_net"])
        self.assertTrue(payload["rows"][0]["calendar_offset"])

    def test_unknown_or_stale_fee_inputs_withhold_net_and_scenario(self):
        for params in ({"index": False}, {"ticker_age": 20_000}):
            with self.subTest(params=params):
                data = self.worksheet(**params)
                self.assertIsNone(data["metrics"]["net"])
                self.assertNotIn("scenario", data)
                self.assertIn("Entry fees", data["scenario_error"])


class PollWorkerChecks(unittest.TestCase):
    def test_unexpected_book_error_does_not_stop_other_venue_or_retry(self):
        p = pair(100)
        worker = object.__new__(Poller)
        worker._stop, worker._lock, worker._s = Event(), Lock(), _State()
        worker._s.watch[p.pair_id] = (p.delta, p.bybit, monotonic())
        count = 0

        def after_cycle(_):
            nonlocal count
            count += 1
            if count == 1:
                self.assertIn("TypeError", worker._s.books[("DELTA", p.delta.symbol)].error)
                self.assertFalse(worker._s.books[("BYBIT", p.bybit.symbol)].error)
            if count == 2:
                worker._stop.set()

        worker._sleep = after_cycle
        with patch("gold_detector.poller._now_ms", return_value=NOW), \
             patch.object(delta_india, "fetch_book", side_effect=[TypeError("unexpected data"), Book(p.delta.symbol)]), \
             patch.object(bybit, "fetch_book", return_value=Book(p.bybit.symbol)):
            worker._book_loop()
        self.assertEqual(count, 2)
        self.assertFalse(worker._s.books[("DELTA", p.delta.symbol)].error)

    def test_catalog_retains_last_good_data_and_retries(self):
        p = pair(100)
        worker = object.__new__(Poller)
        worker.assets = ("BTC",)
        worker._stop, worker._catalog_ready, worker._lock = Event(), Event(), Lock()
        worker._last_access = monotonic()
        worker._s = _State(delta_cat={"BTC":[p.delta]}, bybit_cat={"BTC":[p.bybit]}, pairs={"BTC":[p]})
        calls = []

        def after_cycle(delay):
            calls.append(delay)
            self.assertEqual(worker._s.pairs["BTC"], [p])
            if len(calls) == 1:
                self.assertTrue(any(not s.ok for s in worker._s.cat_status))
            else:
                self.assertTrue(all(s.ok for s in worker._s.cat_status))
                worker._stop.set()

        worker._sleep = after_cycle
        with patch.object(delta_india, "fetch_instruments", side_effect=[TypeError("unexpected data"), {"BTC":[p.delta]}]), \
             patch.object(bybit, "fetch_instruments", return_value={"BTC":[p.bybit]}):
            worker._catalog_loop()
        self.assertEqual(len(calls), 2)
