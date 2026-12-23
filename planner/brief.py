"""Design brief: plot + design choices. Vague free text is mapped to these
fields by the LLM (or by keyword heuristics when no key is set)."""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from . import llm

UNIT_TYPES = ["1BHK", "2BHK", "3BHK", "4BHK"]
DEFAULT_AREAS = {"1BHK": 45.0, "2BHK": 70.0, "3BHK": 100.0, "4BHK": 140.0}


class Brief(BaseModel):
    building_type: str = "residential"  # residential | commercial | mixed
    plot: List[List[float]] = Field(default_factory=lambda: [[0, 0], [120, 0], [120, 90], [0, 90]])
    road_edges: List[int] = Field(default_factory=lambda: [0])
    road_widths: List[float] = Field(default_factory=lambda: [18.0])
    north_deg: float = 90.0  # direction of north, degrees CCW from +x of the plot coordinates
    unit_mix: Dict[str, float] = Field(default_factory=lambda: {"2BHK": 0.5, "3BHK": 0.5})
    unit_areas: Dict[str, float] = Field(default_factory=lambda: dict(DEFAULT_AREAS))
    towers_pref: Optional[int] = None
    max_floors_pref: Optional[int] = None
    density: str = "max_yield"  # max_yield | balanced | low_density
    commercial_floors: int = 2  # for mixed use: lower floors of each tower
    stilt_parking: bool = True
    floor_height_res: float = 3.0
    floor_height_com: float = 3.9
    style: str = "contemporary"  # contemporary | brick | glass | classic
    orient_ns: bool = True  # prefer long facades facing north/south
    jurisdiction: str = ""  # tag the rule set may test as 'juris' (e.g. city / authority class)
    options: Dict[str, bool] = Field(default_factory=dict)  # rule-set options (e.g. buy premium FSI)
    num_options: int = 4
    time_per_option: float = 20.0
    explore: bool = False          # sample the design space (many compliant schemes) instead of K near-optima
    num_candidates: int = 20       # schemes to generate when exploring
    explore_time: float = 8.0      # solver seconds per explored scheme
    notes: str = ""


SYSTEM = (
    "You map an architect's or client's vague design wishes to a JSON object of design parameters. "
    "Only set fields the text implies; omit others. Fields: building_type (residential|commercial|mixed), "
    "unit_mix (object over 1BHK,2BHK,3BHK,4BHK with fractions summing to 1), unit_areas (carpet m2 per type), "
    "towers_pref (int), max_floors_pref (int), density (max_yield|balanced|low_density), commercial_floors (int), "
    "stilt_parking (bool), style (contemporary|brick|glass|classic), orient_ns (bool). Reply with JSON only."
)


def _heuristic(text: str) -> dict:
    t = text.lower()
    out: dict = {}
    if any(w in t for w in ["mixed", "shops below", "retail below", "podium"]):
        out["building_type"] = "mixed"
    elif any(w in t for w in ["office", "commercial", "mall", "it park"]):
        out["building_type"] = "commercial"
    mix = {}
    for u in UNIT_TYPES:
        m = re.search(rf"(\d+)\s*%\s*{u[0]}\s*bhk", t)
        if m:
            mix[u] = float(m.group(1)) / 100
    if not mix:
        hits = [u for u in UNIT_TYPES if f"{u[0]}bhk" in t.replace(" ", "")]
        if hits:
            mix = {u: 1.0 / len(hits) for u in hits}
    if mix:
        s = sum(mix.values())
        out["unit_mix"] = {k: v / s for k, v in mix.items()}
    if any(w in t for w in ["green", "open", "not too tall", "low rise", "low-rise", "less dense", "spacious"]):
        out["density"] = "low_density" if re.search(r"\blow[- ]?(rise|density)\b|\bnot too tall\b", t) else "balanced"
    if any(w in t for w in ["maximum far", "max far", "maximise", "maximize", "yield", "profit"]):
        out["density"] = "max_yield"
    m = re.search(r"(\d+)\s*towers?", t)
    if m:
        out["towers_pref"] = int(m.group(1))
    m = re.search(r"(\d+)\s*(?:floors|storeys|stories)", t)
    if m:
        out["max_floors_pref"] = int(m.group(1))
    for s in ["brick", "glass", "classic"]:
        if s in t:
            out["style"] = s
    if "no stilt" in t:
        out["stilt_parking"] = False
    return out


def interpret(text: str, brief: Brief) -> tuple[Brief, str]:
    """Return updated brief and a note on how the text was interpreted."""
    if not text.strip():
        return brief, "No free-text choices given."
    try:
        upd = llm.parse_json(llm.complete(SYSTEM, text, max_tokens=800))
        how = f"Interpreted by LLM ({llm.provider()})."
    except Exception as e:
        upd = _heuristic(text)
        how = f"Interpreted by keyword rules (LLM unavailable: {e.__class__.__name__})."
    d = brief.model_dump()
    for k, v in upd.items():
        if k in d and v is not None:
            d[k] = v
    if "unit_mix" in upd:
        mix = {k: float(v) for k, v in d["unit_mix"].items() if k in UNIT_TYPES and float(v) > 0}
        s = sum(mix.values()) or 1.0
        d["unit_mix"] = {k: v / s for k, v in mix.items()}
    return Brief(**d), how + " Applied: " + (", ".join(f"{k}={v}" for k, v in upd.items()) or "nothing")
