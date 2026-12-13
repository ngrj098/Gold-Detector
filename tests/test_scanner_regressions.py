import unittest
from dataclasses import replace
from decimal import Decimal as D
from unittest.mock import patch

from gold_detector.api import ScanParams, scan_payload
from gold_detector.config import DIR_BYBIT_LONG, DIR_DELTA_LONG, PUT
from gold_detector.engine.fees import FeeRule
from gold_detector.engine.matcher import match
from gold_detector.engine.spreads import build
from gold_detector.models import Instrument, Quote
from gold_detector.poller import Snapshot, _merge_sides

NOW = 2_000_000
FEES = {venue: FeeRule(D(0), D(0), D(0)) for venue in ("DELTA", "BYBIT")}


def pair(strike):
    def instrument(venue):
        return Instrument(venue=venue, symbol=f"{venue}-{strike}", asset="BTC",
                          option_type=PUT, strike=D(strike), expiry_ms=NOW + 3600000,
                          contract_value=D(1), base_step=D(1), min_qty_base=D(1),
                          max_qty_base=None, tick_size=D(1), quote_ccy="USD",
                          settle_ccy="USD")

    return match([instrument("DELTA")], [instrument("BYBIT")])[0]


def quote(symbol, bid, ask, ts=NOW - 100):
    return Quote(symbol=symbol, bid=D(bid) if bid is not None else None, ask=D(ask),
                 bid_qty_base=D(1) if bid is not None else None, ask_qty_base=D(1),
                 bid_qty_native=D(1) if bid is not None else None, ask_qty_native=D(1),
                 mark=None, index_price=D(1000), option_delta=None, iv=None,
                 venue_ts_ms=ts, recv_ms=ts, bid_seen_ms=ts, ask_seen_ms=ts)


class ScannerRegressionTests(unittest.TestCase):
    def setUp(self):
        self.held, self.fresh = pair(100), pair(200)
        self.dq = {p.delta.symbol: quote(p.delta.symbol, 90, 100)
                   for p in (self.held, self.fresh)}
        symbol = self.held.bybit.symbol
        old = quote(symbol, 160, 170, NOW - 4000)
        self.bq = _merge_sides({symbol: quote(symbol, None, 170)}, {symbol: old}, NOW)
        symbol = self.fresh.bybit.symbol
        self.bq[symbol] = quote(symbol, 130, 140)

    def test_used_held_side_is_aged_and_flagged(self):
        rows, stats = build([self.held], self.dq, self.bq, FEES,
                            (DIR_DELTA_LONG, DIR_BYBIT_LONG), NOW, 3)
        affected, unaffected = rows
        self.assertEqual(affected.quote_age_s, 4)
        self.assertIn("HELD_QUOTE", affected.flags)
        self.assertIn("STALE", affected.flags)
        self.assertIsNone(affected.rankable_net)
        self.assertAlmostEqual(unaffected.quote_age_s, 0.1)
        self.assertNotIn("HELD_QUOTE", unaffected.flags)
        self.assertEqual(stats["stale"], 1)

    def test_fresh_row_outranks_higher_held_spread(self):
        snap = Snapshot(1, {}, {}, {"BTC": [self.held, self.fresh]}, [],
                        {("DELTA", "BTC"): self.dq, ("BYBIT", "BTC"): self.bq}, {}, 1)
        params = ScanParams(("BTC",), "all", (PUT,), "net", D(0), D(0), D(0),
                            (DIR_DELTA_LONG,), 15, False, False, FEES)
        with patch("gold_detector.api.now_ms", return_value=NOW):
            result = scan_payload(snap, params)
            self.assertEqual(result["metrics"]["best_net"], 30)
            self.assertEqual([r["pct"] for r in result["rows"]], [30, 60])
            self.assertIn("HELD", result["rows"][1]["risk"])
            self.assertTrue(result["rows"][1]["risk_warn"])
            self.assertTrue(result["rows"][1]["held_quote"])
            self.assertFalse(result["rows"][0]["held_quote"])
            self.assertEqual(len(scan_payload(snap, replace(params, max_age=3))["rows"]), 1)
            self.assertFalse(scan_payload(snap, replace(params, min_pct=D(100)))["rows"])

    def test_held_only_does_not_supply_best_net(self):
        snap = Snapshot(1, {}, {}, {"BTC": [self.held]}, [],
                        {("DELTA", "BTC"): self.dq, ("BYBIT", "BTC"): self.bq}, {}, 1)
        params = ScanParams(("BTC",), "all", (PUT,), "net", D(0), D(0), D(0),
                            (DIR_DELTA_LONG,), 15, False, False, FEES)
        with patch("gold_detector.api.now_ms", return_value=NOW):
            self.assertIsNone(scan_payload(snap, params)["metrics"]["best_net"])


if __name__ == "__main__":
    unittest.main()
