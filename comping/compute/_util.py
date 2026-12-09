"""Small numeric helpers shared by the compute modules (pure, no I/O)."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

# Line name -> the unit a Rate for that line must carry.
EXPECTED_UNITS: dict[str, tuple[str, ...]] = {
    "time": ("pct_per_month",),
    "concessions": ("ratio",),
    "gla": ("usd_per_sf",),
    "bsmt_finish": ("usd_per_sf",),
    "bath_full": ("usd",),
    "bath_half": ("usd",),
    "garage_stall": ("usd",),
    "attached": ("usd",),
    "lot": ("elasticity",),        # ln-lot elasticity: % change per ln(lot ratio)
}
CONDITION_STEP_UNITS = ("usd", "pct")


def round_half_up(x: float, step: float = 1.0) -> float:
    """Round ``x`` to the nearest multiple of ``step``, halves away from zero.

    Python's built-in round() is banker's rounding (2.5 -> 2), which is wrong for
    dollar figures. Float noise below 1e-6 is removed first so that, for example,
    335000 * 0.005 = 1675.0000000000002 still rounds as an exact half.
    ``step`` <= 0 means no rounding.
    """
    if step is None or step <= 0:
        return float(x)
    clean = Decimal(repr(round(float(x), 6)))
    q = (clean / Decimal(repr(float(step)))).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return float(q * Decimal(repr(float(step))))


def check_unit(rate, allowed: tuple[str, ...]) -> None:
    if rate.unit not in allowed:
        raise ValueError(
            f"Rate '{rate.line}' has unit '{rate.unit}'; expected one of {allowed}")


def clean(x: float) -> float:
    """Strip float noise from a dollar figure (keeps sub-cent precision)."""
    return float(round(float(x), 6))
