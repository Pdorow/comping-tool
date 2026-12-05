"""Maximum allowable offer (KB 11.4). Pure, no I/O."""
from __future__ import annotations

from comping.models import MaoInputs

from ._util import clean, round_half_up


def mao(arv: float, inp: MaoInputs) -> dict:
    """70% screen and detailed flip / wholesale MAO, with every component.

    Percentages in MaoInputs are fractions (0.07 = 7%). Selling costs are rounded
    half-up to ``selling_round_to`` (0 = no rounding); nothing else is rounded.
    """
    if arv is None or arv <= 0:
        raise ValueError("ARV must be positive")
    arv = float(arv)
    rehab = float(inp.rehab_usd)
    screen = clean(arv * inp.screen_pct - rehab)
    selling = round_half_up(arv * inp.selling_cost_pct, inp.selling_round_to)
    contingency = clean(rehab * inp.contingency_pct_of_rehab)
    holding = clean(inp.holding_months * inp.holding_per_month)
    buy_closing = float(inp.buy_closing_usd)
    profit = clean(arv * inp.target_profit_pct_of_arv)
    flip = clean(arv - selling - rehab - contingency - holding - buy_closing - profit)
    wholesale = clean(flip - inp.assignment_fee_usd)
    return {
        "arv": arv,
        "seventy_pct_screen": screen,
        "screen_pct": inp.screen_pct,
        "selling": selling,
        "rehab": rehab,
        "contingency": contingency,
        "holding": holding,
        "buy_closing": buy_closing,
        "target_profit": profit,
        "flip": flip,
        "assignment_fee": float(inp.assignment_fee_usd),
        "wholesale": wholesale,
    }
