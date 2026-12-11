"""Trading-fee estimates (spec section 10).

Per 1 unit of underlying:  fee = min(rate * index_price, cap * premium) * (1 + GST)
Defaults are taker (immediate execution) and must be verified for the user's tier.
Delivery/settlement fees are scenario-specific and are NOT included in entry fees.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class FeeRule:
    rate: Decimal  # fraction of index price
    cap: Decimal  # fraction of option premium
    gst: Decimal  # e.g. 0.18

    def per_unit(self, index_price: Decimal | None, premium: Decimal | None) -> Decimal | None:
        if index_price is None or premium is None:
            return None  # unknown fee -> net is unknown, never treated as zero (T19)
        base = min(self.rate * index_price, self.cap * premium)
        return base * (1 + self.gst)

    def for_fills(self, index_price: Decimal | None, fills) -> Decimal | None:
        """Total fee for consumed book levels: sum of q_j * per_unit(I, P_j)."""
        total = Decimal(0)
        for lv in fills:
            f = self.per_unit(index_price, lv.price)
            if f is None:
                return None
            total += f * lv.qty_base
        return total


D = Decimal
PRESETS: dict[str, dict[str, FeeRule]] = {
    # Delta India support article: 0.01% taker, 3.5% premium cap (the products API
    # reports the same taker_commission_rate / premium_commission_rate). Bybit
    # non-VIP options: 0.03% of index, capped at 7% of premium. 18% GST both.
    "Documented taker + 18% GST": {
        "DELTA": FeeRule(D("0.0001"), D("0.035"), D("0.18")),
        "BYBIT": FeeRule(D("0.0003"), D("0.07"), D("0.18")),
    },
    # Back-solved from the reference screenshot's Net column (no GST).
    "Screenshot-compatible": {
        "DELTA": FeeRule(D("0.0003"), D("0.10"), D("0")),
        "BYBIT": FeeRule(D("0.0003"), D("0.07"), D("0")),
    },
    "No fees (raw)": {
        "DELTA": FeeRule(D("0"), D("0"), D("0")),
        "BYBIT": FeeRule(D("0"), D("0"), D("0")),
    },
}
