"""INR worksheet and two-settlement scenario surface (spec sections 7, 9).

Pi = credit_inr + q_long*g(S_long)*fx_long - q_short*g(S_short)*fx_short - fees_inr

Each venue settles on its own index at its own time, so the grid is a joint
surface of two settlement levels, not one price. It is illustrative only: it
does not imply probabilities, is not VaR, and excludes liquidation/margin risk.
"""

from __future__ import annotations

from decimal import Decimal

from ..config import CALL


def intrinsic(option_type: str, s: Decimal, k: Decimal) -> Decimal:
    return max(s - k, Decimal(0)) if option_type == CALL else max(k - s, Decimal(0))


def gross_credit_inr(q_long: Decimal, long_px: Decimal, fx_long: Decimal,
                     q_short: Decimal, short_px: Decimal, fx_short: Decimal) -> Decimal:
    """Premium received on the short leg minus premium paid on the long leg (T21)."""
    return q_short * short_px * fx_short - q_long * long_px * fx_long


def settlement_pnl_inr(option_type: str, strike: Decimal, credit_inr: Decimal,
                       q_long: Decimal, s_long: Decimal, fx_long: Decimal,
                       q_short: Decimal, s_short: Decimal, fx_short: Decimal,
                       fees_inr: Decimal = Decimal(0)) -> dict[str, Decimal]:
    long_leg = q_long * intrinsic(option_type, s_long, strike) * fx_long
    short_leg = -q_short * intrinsic(option_type, s_short, strike) * fx_short
    return {"long_leg": long_leg, "short_leg": short_leg,
            "total": credit_inr + long_leg + short_leg - fees_inr}


def levels(center: Decimal, shocks_pct: list[Decimal]) -> list[Decimal]:
    vals = {(center * (1 + s / 100)).quantize(Decimal("0.01")) for s in shocks_pct}
    vals.add(center.quantize(Decimal("0.01")))
    return sorted(v for v in vals if v >= 0)
