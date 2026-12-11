"""Quantity normalization, common size grid and depth VWAP (spec sections 8, 11)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from math import gcd

from ..models import Instrument, Level


def _scale(*vals: Decimal) -> int:
    return max(max(-v.normalize().as_tuple().exponent, 0) for v in vals)


def decimal_lcm(a: Decimal, b: Decimal) -> Decimal:
    """LCM of two positive decimal steps, e.g. lcm(0.001, 0.01) = 0.01."""
    s = _scale(a, b)
    ia, ib = int(a.scaleb(s)), int(b.scaleb(s))
    return Decimal(ia * ib // gcd(ia, ib)).scaleb(-s)


def floor_to(q: Decimal, step: Decimal) -> Decimal:
    return (q / step).to_integral_value(rounding=ROUND_FLOOR) * step


def ceil_to(q: Decimal, step: Decimal) -> Decimal:
    return (q / step).to_integral_value(rounding=ROUND_CEILING) * step


@dataclass(frozen=True)
class Grid:
    step: Decimal
    min_qty: Decimal
    max_qty: Decimal | None

    def floor(self, q: Decimal | None) -> Decimal | None:
        """Largest feasible common size <= q, or None (SIZE_INCOMPATIBLE / no depth)."""
        if q is None:
            return None
        if self.max_qty is not None:
            q = min(q, self.max_qty)
        f = floor_to(q, self.step)
        return f if f >= self.min_qty and f > 0 else None


def common_grid(a: Instrument, b: Instrument) -> Grid:
    step = decimal_lcm(a.base_step, b.base_step)
    mn = ceil_to(max(a.min_qty_base, b.min_qty_base), step)
    maxes = [m for m in (a.max_qty_base, b.max_qty_base) if m is not None]
    return Grid(step, mn, min(maxes) if maxes else None)


def native_qty(inst: Instrument, base_qty: Decimal) -> Decimal:
    """Underlying units -> venue order quantity (Delta contracts, Bybit base coin)."""
    return base_qty / inst.contract_value


def fx_weighted_qty(base_qty_long: Decimal, fx_long: Decimal, fx_short: Decimal,
                    short_step: Decimal) -> tuple[Decimal, Decimal]:
    """Short-leg size that matches the long leg's INR exposure, floored to the
    short venue's step. Returns (qty, residual_vs_target). Spec T07."""
    target = base_qty_long * fx_long / fx_short
    q = floor_to(target, short_step)
    return q, target - q


@dataclass(frozen=True)
class Fill:
    requested: Decimal
    filled: Decimal
    vwap: Decimal | None
    notional: Decimal
    consumed: tuple[Level, ...]  # (price, qty taken) per level, for per-level fees

    @property
    def insufficient(self) -> bool:
        return self.filled < self.requested

    @property
    def worst_price(self) -> Decimal | None:
        return self.consumed[-1].price if self.consumed else None


def walk(levels: list[Level], qty: Decimal) -> Fill:
    """Consume best-first levels up to qty. If depth is short the result is a
    partial fill flagged insufficient, never a full-size estimate (T23)."""
    remaining, notional, used = qty, Decimal(0), []
    for lv in levels:
        if remaining <= 0:
            break
        take = min(remaining, lv.qty_base)
        notional += take * lv.price
        remaining -= take
        used.append(Level(lv.price, take))
    filled = qty - remaining
    return Fill(qty, filled, notional / filled if filled > 0 else None, notional, tuple(used))
