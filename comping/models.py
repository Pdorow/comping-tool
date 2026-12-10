"""Shared data models for the comping tool.

Every module exchanges these dataclasses (or their dict form via to_dict /
from_dict). The compute package depends on nothing else in the project.

KB = docs/knowledge-base.md (the valuation method). Section numbers in
comments point there.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict, fields, is_dataclass
from datetime import date
from typing import Any, Optional

CONDITIONS = ["C1", "C2", "C3", "C4", "C5", "C6"]          # best -> worst
CONDITION_CONFIDENCE = ["photos", "inferred_strong", "inferred_weak", "none"]
FINISH_TIERS = ["rental_grade", "retail_flip", "full_gut_luxury", "original"]
SALE_TYPES = ["arms_length", "reo", "short_sale", "estate", "investor",
              "related_party", "other"]
PURPOSES = ["offer", "arv_for_lender", "as_is", "rental", "teardown_check"]
PREMISES = ["as_is", "arv"]
CANDIDATE_STATUS = ["used", "support_only", "rejected"]
ATTACHMENTS = ["detached", "zero_lot_line", "condo", "unknown"]
GRADES = ["A", "B", "C", "D"]                              # best -> worst


def _conv(tp: Any, v: Any) -> Any:
    """Convert a JSON value to the annotated dataclass field type."""
    if v is None:
        return None
    s = str(tp)
    if "date" in s and isinstance(v, str):
        return date.fromisoformat(v)
    return v


class _Base:
    def to_dict(self) -> dict:
        def enc(o: Any) -> Any:
            if isinstance(o, date):
                return o.isoformat()
            if is_dataclass(o):
                return {k: enc(v) for k, v in asdict(o).items()}
            if isinstance(o, dict):
                return {k: enc(v) for k, v in o.items()}
            if isinstance(o, (list, tuple)):
                return [enc(v) for v in o]
            return o
        return enc(self)

    @classmethod
    def from_dict(cls, d: dict):
        kw = {}
        for f in fields(cls):
            if f.name not in d:
                continue
            v = d[f.name]
            if f.name in _NESTED.get(cls.__name__, {}) and v is not None:
                sub = _NESTED[cls.__name__][f.name]
                v = [sub.from_dict(x) for x in v] if isinstance(v, list) else sub.from_dict(v)
            else:
                v = _conv(f.type, v)
            kw[f.name] = v
        return cls(**kw)


@dataclass
class Characteristics(_Base):
    """Physical facts. GLA is above-grade finished area only (KB 5.2)."""
    gla_sf: Optional[float] = None
    beds: Optional[int] = None
    baths_full: Optional[int] = None
    baths_half: Optional[int] = None
    bsmt_total_sf: Optional[float] = None
    bsmt_finished_sf: Optional[float] = None
    bsmt_walkout: Optional[bool] = None
    garage_stalls: Optional[int] = None
    garage_type: Optional[str] = None      # attached / detached / built_in / none
    lot_acres: Optional[float] = None
    year_built: Optional[int] = None
    quality: Optional[str] = None          # Q1-Q6
    attachment: Optional[str] = None       # detached / zero_lot_line / condo / unknown
    condo_twin: Optional[bool] = None      # a condo-platted twin home (support only)
    # size basis (comping.sizes): gla_sf is above-grade unless gla_basis == "total"
    # (an MLS size that includes the finished lower level); "mls" = an MLS size
    # whose basis is not settled yet (treated as above-grade)
    gla_basis: Optional[str] = None
    total_finished_sf: Optional[float] = None   # above-grade + finished lower level
    style: Optional[str] = None            # comping.style: ranch | 1.5_story | 2_story | bi_level | split_level
    style_source: Optional[str] = None


@dataclass
class Subject(_Base):
    address: str = ""
    parcel_id: Optional[str] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    subdivision: Optional[str] = None
    school_district: Optional[str] = None
    # as-is facts
    characteristics: Characteristics = field(default_factory=Characteristics)
    condition: Optional[str] = None        # C1-C6 today
    condition_confidence: str = "none"
    # ARV premise only: what the house will be after the scope (KB 11.1)
    post_rehab: Optional[Characteristics] = None
    target_condition: Optional[str] = None
    finish_tier: Optional[str] = None
    rehab_scope: Optional[dict] = None     # items, budget_usd, notes

    def valued_characteristics(self, premise: str) -> Characteristics:
        if premise == "arv" and self.post_rehab is not None:
            return self.post_rehab
        return self.characteristics

    def valued_condition(self, premise: str) -> Optional[str]:
        return self.target_condition if premise == "arv" else self.condition


@dataclass
class Comp(_Base):
    """One property-sale, described as of its sale date (KB 3.5)."""
    comp_id: str = ""                      # stable key: parcel/propstream id + closing date
    source_ids: dict = field(default_factory=dict)   # propstream_id, listing_id, retr_doc, parcel
    address: str = ""
    lat: Optional[float] = None
    lon: Optional[float] = None
    subdivision: Optional[str] = None
    school_district: Optional[str] = None
    sale_price: float = 0.0
    closing_date: Optional[date] = None
    contract_date: Optional[date] = None
    contract_date_estimated: bool = False
    sale_type: str = "arms_length"
    concessions_usd: Optional[float] = None    # None = unknown, never default 0
    concessions_verified: bool = False
    characteristics: Characteristics = field(default_factory=Characteristics)
    condition: Optional[str] = None            # C1-C6 at time of sale
    condition_confidence: str = "none"
    finish_tier: Optional[str] = None
    rating_status: str = "auto"                # auto / human_confirmed / human_changed
    distance_mi: Optional[float] = None
    same_subdivision: bool = False
    same_building: bool = False                # condo: a unit in the subject's building / plat
    from_reserve: bool = False                 # brought in by a widened search (saved area sales)
    garage_source: Optional[dict] = None       # {basis: record|listing|assumed, note}
    neighborhood: Optional[dict] = None        # rank.neighborhood_parts (set per run)
    crosses_boundary: bool = False             # arterial / rail / water / school line (KB 6.2)
    location_adj_usd: Optional[float] = None   # supported location step, comp -> subject
    location_adj_basis: Optional[str] = None
    conditions_of_sale_pct: Optional[float] = None  # only with market support (KB 7.1 #3)
    expenditures_after_usd: Optional[float] = None  # KB 7.1 #4, added to price
    deed_type: Optional[str] = None
    multi_parcel: bool = False
    fractional_interest: bool = False
    remarks: Optional[str] = None
    remarks_date: Optional[str] = None         # listing date of the remarks (do they speak for this sale?)
    listed: Optional[bool] = None              # True: a listed (MLS) sale; False: deed-only transfer; None: unknown
    condition_note: Optional[str] = None       # plain words: where the condition came from, when adjusted
    photo_paths: list = field(default_factory=list)
    unresolved_issue: Optional[str] = None     # triggers x0.5 weight (KB 10.2)
    verification_log: list = field(default_factory=list)
    bsmt_source: Optional[dict] = None         # where the finished basement figure came from


@dataclass
class Rate(_Base):
    """One adjustment rate with its support (KB 14.5)."""
    line: str = ""            # time, concessions, gla, bath_full, bath_half,
                              # bsmt_finish, garage_stall, cond:C4->C3, ...
    value: float = 0.0
    unit: str = "usd"         # usd | usd_per_sf | pct_per_month | pct | ratio
    source: str = "starter_sheet"   # starter_sheet | derived | manual
    level: str = "local"      # local | county | region | state | none
    n: Optional[int] = None
    method: Optional[str] = None
    basis: Optional[str] = None
    is_fallback: bool = False  # True caps the confidence grade (R20)


@dataclass
class RateTable(_Base):
    rates: list = field(default_factory=list)          # list[Rate]
    gla_threshold_sf: float = 0.0     # GLA differences at or below this get 0 (KB 9.1)
    time_round_to: float = 100.0      # rounding of the time adjustment, dollars

    def get(self, line: str) -> Optional[Rate]:
        for r in self.rates:
            if r.line == line:
                return r
        return None


@dataclass
class GridLine(_Base):
    line: str = ""
    amount: float = 0.0
    note: str = ""
    rate_line: Optional[str] = None   # which Rate produced it


@dataclass
class GridRow(_Base):
    comp_id: str = ""
    sale_price: float = 0.0
    cash_equivalent: float = 0.0
    time_adjusted: float = 0.0
    adjusted: float = 0.0
    lines: list = field(default_factory=list)   # list[GridLine], transactional first
    net: float = 0.0
    gross: float = 0.0
    net_pct: float = 0.0       # of sale price
    gross_pct: float = 0.0     # of sale price
    lines_adjusted: int = 0
    missing_rates: list = field(default_factory=list)   # lines that needed a rate and had none
    months: Optional[float] = None
    unadjusted: list = field(default_factory=list)  # provisional runs: differences left unadjusted
    size_basis: Optional[str] = None   # comping.sizes basis the size line compared on


@dataclass
class Reconciliation(_Base):
    weights: dict = field(default_factory=dict)        # comp_id -> weight (sums to 1)
    weight_reasons: dict = field(default_factory=dict)
    weighted_value: float = 0.0
    point: float = 0.0
    range_low: float = 0.0
    range_high: float = 0.0
    grade: str = "D"
    grade_before_caps: str = "D"
    grade_reasons: list = field(default_factory=list)


@dataclass
class MaoInputs(_Base):
    rehab_usd: float = 0.0
    selling_cost_pct: float = 0.0
    contingency_pct_of_rehab: float = 0.0
    holding_months: float = 0.0
    holding_per_month: float = 0.0
    buy_closing_usd: float = 0.0
    target_profit_pct_of_arv: float = 0.0
    assignment_fee_usd: float = 0.0
    screen_pct: float = 0.70
    selling_round_to: float = 100.0


_NESTED = {
    "Subject": {"characteristics": Characteristics, "post_rehab": Characteristics},
    "Comp": {"characteristics": Characteristics},
    "RateTable": {"rates": Rate},
    "GridRow": {"lines": GridLine},
}
