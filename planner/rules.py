"""Rule set = bylaws as data. A fixed vocabulary of quantities the planner understands; the
value of each quantity is a rule value (number / expression / table / cases, see values.py)
over named variables. New or amended bylaws change only the data, never this code."""
from __future__ import annotations

import json
import math
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from .values import Env, evaluate, validate


class NotPermitted(ValueError):
    """A required rule gives no value in this case: the bylaw does not permit it."""


class Ref(BaseModel):
    clause: str = ""
    quote: str = ""
    source: str = "extracted"  # extracted | edited | default | assumption


class Option(BaseModel):
    name: str  # usable in expressions as opt_<name>
    label: str
    default: bool = True


BUILDING_VARS = "H (height, m), Hmax (height of the tallest building on the plot, m), P (height of parking floors at the bottom, m), n (floors above parking), road (abutting road width, m), plot_area (m2), use ('residential'|'commercial'|'mixed'), floor_area (gross area of one floor, m2), units_floor, balconies (true if every flat on the floor has a balcony), juris (jurisdiction tag), opt_<option>"
PAIR_VARS = "Ha >= Hb (heights of the two buildings, m), road, plot_area, use, juris, and functions front(h), rear(h), side(h) = required setbacks at height h"
SITE_VARS = "road, plot_area, use, Hmax (tallest building, m), total_floor_area, n_buildings, juris, opt_<option>"
UNIT_VARS = "A (carpet area of one flat, m2), road, use, juris"
UNITPARK_VARS = UNIT_VARS + ", B (built-up area of the flat: carpet plus its walls and balconies, m2)"
PARK_VARS = ("sum_unit (sum of per-flat values), A_total (total flat carpet area, m2), A_far (residential floor area "
             "counted in FAR, m2), units (number of flats), unit_max (largest flat, m2), juris")
BASEMENT_VARS = SITE_VARS + ", basement_levels (number of basement levels)"
COM_VARS = "A_com (commercial floor area, m2), juris"
USE_VARS = "use ('residential'|'commercial'), H, juris"

# key: (scope, required, default, description)
QUANT: Dict[str, Tuple[str, bool, Any, str]] = {
    "setback.front": ("building", True, None, "front open space (towards the abutting road), m"),
    "setback.rear": ("building", True, None, "rear open space, m"),
    "setback.side": ("building", True, None, "side open space, m (larger of the two sides if they differ)"),
    "height.max": ("building+front", True, None, "maximum building height, m (may use 'front' = required front setback; use inf if none)"),
    "far": ("site", True, None, "permissible FAR/FSI for the plot (include optional premium/TDR via opt_ variables)"),
    "far.gross_multiplier": ("site", False, 1.0, "factor on FAR for ancillary area counted in FSI (e.g. 1.6); 1 if none"),
    "coverage": ("site", False, None, "maximum ground coverage as a fraction; null = no limit"),
    "separation": ("pair", True, None, "minimum distance between two buildings on the plot, m"),
    "separation.own_open_spaces": ("const", False, False, "true if each building must keep its own open spaces (they cannot overlap)"),
    "high_rise": ("building", True, None, "boolean: is this a high-rise / special building (fire provisions apply)"),
    "fire_tender_path": ("building", False, 0.0, "clear motorable width to keep around a high-rise building, m"),
    "stairs.count": ("building", True, None, "minimum number of staircases"),
    "stairs.width": ("building", True, None, "minimum clear width of each staircase flight, m"),
    "stairs.on_external_face": ("const", False, False, "true if at least one staircase must be on an external wall"),
    "stairs.risers_per_flight_max": ("building", False, None, "maximum number of risers in one flight; null = not regulated"),
    "stairs.riser_max": ("use", False, 0.175, "maximum riser, m"),
    "stairs.tread_min": ("use", False, 0.25, "minimum tread, m"),
    "travel.max": ("use", True, None, "maximum travel distance to an exit, m"),
    "travel.from": ("const", False, "unit_door", "'unit_door' or 'farthest_point' (where residential travel distance starts)"),
    "dead_end.max": ("use", False, None, "maximum dead-end corridor length to an exit, m; null = no limit"),
    "exit_separation.max": ("use", False, None, "maximum distance between two exits on a floor, m; null = no limit"),
    "corridor.width": ("use", True, None, "minimum common corridor width, m"),
    "lift.required": ("building", True, None, "boolean: lift mandatory"),
    "lift.min": ("building", False, 1, "minimum number of lifts when required"),
    "lift.units_per_lift": ("const", False, None, "flats served per lift (null = not regulated)"),
    "lift.area_per_lift": ("const", False, None, "commercial floor area served per lift, m2 (null = not regulated)"),
    "fire_lift.required": ("building", False, False, "boolean: fire lift required"),
    "fire_lift.area_per_lift": ("const", False, None, "floor area per fire lift, m2 (null = one fire lift)"),
    "refuge.required": ("building", False, False, "boolean: refuge areas required"),
    "refuge.from_height": ("const", False, 24.0, "height of the first refuge floor: the first floor at or above this level, m"),
    "refuge.every_floors": ("const", False, 7, "interval of refuge floors, in floors"),
    "refuge.every_height": ("const", False, None, "interval of refuge floors in metres (first floor at or above each further level); overrides every_floors"),
    "refuge.area_fraction": ("const", False, 0.04, "refuge area as fraction of floor area"),
    "refuge.area": ("building", False, None, "minimum refuge area per refuge floor, m2 (may use floor_area); null = area_fraction x floor area"),
    "fire_check.from_height": ("const", False, None, "a whole empty fire-check floor at the first floor at or above this level, m; null = none"),
    "fire_check.every_height": ("const", False, None, "further fire-check floors every this many metres, m"),
    "parking.unit": ("unitpark", False, 0.0, "car spaces per flat as a function of its area A (summed into sum_unit)"),
    "parking.residential": ("parking", True, None, "total residential car spaces (use sum_unit, A_total, units ...)"),
    "parking.commercial": ("commercial", True, None, "commercial car spaces as a function of A_com"),
    "parking.ecs_area_basement": ("const", False, 30.0, "area per car in basements incl. circulation, m2"),
    "parking.ecs_area_stilt": ("const", False, 25.0, "area per car on stilt floor incl. circulation, m2"),
    "inclusionary.fraction": ("site", False, 0.0, "floor area of small (EWS/LIG) flats required, as a fraction of the permissible FAR area; 0 = none"),
    "inclusionary.extra_far": ("const", False, False, "true if the inclusionary floor area is granted over and above the permissible FAR"),
    "inclusionary.unit_area_min": ("const", False, None, "minimum carpet area of an inclusionary flat, m2"),
    "inclusionary.unit_area_max": ("const", False, None, "maximum carpet area of an inclusionary flat, m2"),
    "green.fraction": ("site", False, 0.0, "minimum landscaped / recreational open space as fraction of plot"),
    "basement.setback": ("basement", False, None, "basement distance from plot boundary, m (null if within_open_spaces)"),
    "basement.setback_front": ("basement", False, None, "basement distance from the road-side boundary, m (null = basement.setback)"),
    "basement.within_open_spaces": ("const", False, False, "true if basement may not extend into the building's open spaces"),
    "basement.max_levels": ("const", False, 2, "maximum basement levels"),
    "rooms.habitable_area": ("unit", False, None, "minimum area of the main habitable room, m2 (null = not regulated)"),
    "rooms.habitable_width": ("unit", False, None, "minimum width of the main habitable room, m"),
    "rooms.habitable2_area": ("unit", False, None, "minimum area of other habitable rooms, m2"),
    "rooms.habitable2_width": ("unit", False, None, "minimum width of other habitable rooms, m"),
    "rooms.kitchen_area": ("unit", False, None, "minimum kitchen area, m2"),
    "rooms.kitchen_width": ("unit", False, None, "minimum kitchen width, m"),
    "rooms.bath_area": ("unit", False, None, "minimum combined bath+WC area, m2"),
    "rooms.bath_width": ("unit", False, None, "minimum combined bath+WC width, m"),
    "rooms.max_depth_from_window": ("unit", False, None, "max depth of a habitable room from its window, m"),
    "rooms.min_clear_height": ("const", True, None, "minimum clear floor-to-ceiling height of habitable rooms, m"),
    "exempt.stairs": ("const", False, False, "stairs and landings excluded from FAR"),
    "exempt.lifts": ("const", False, False, "lift shafts excluded from FAR"),
    "exempt.lift_lobby_max": ("const", False, 0.0, "lift lobby area per floor excluded from FAR, m2"),
    "exempt.balcony_max_depth": ("const", False, 0.0, "balconies up to this depth excluded from FAR, m"),
    "exempt.refuge": ("const", False, False, "refuge areas excluded from FAR"),
    "exempt.stilt_parking": ("const", False, True, "stilt parking excluded from FAR"),
    "exempt.fire_check": ("const", False, False, "fire-check floors excluded from FAR"),
}

LITERAL = {"travel.from"}  # enum-valued keys taken literally, not as expressions

# Design defaults used only to shape layouts when a bylaw sets no minimum (not compliance rules).
DESIGN_DEFAULTS = {"rooms.habitable_area": 9.5, "rooms.habitable_width": 2.7, "rooms.habitable2_area": 8.0,
                   "rooms.habitable2_width": 2.4, "rooms.kitchen_area": 5.0, "rooms.kitchen_width": 1.8,
                   "rooms.bath_area": 2.6, "rooms.bath_width": 1.2}


class RuleSet(BaseModel):
    name: str = "Unnamed rule set"
    authority: str = ""
    options: List[Option] = Field(default_factory=list)
    jurisdictions: List[str] = Field(default_factory=list)  # valid 'juris' tags, if the rules distinguish areas/zones
    custom: List[Dict[str, Any]] = Field(default_factory=list)  # open-form rules, see custom.py
    rules: Dict[str, Any] = Field(default_factory=dict)
    refs: Dict[str, Ref] = Field(default_factory=dict)

    # ------------------------------------------------------------------ core
    def has(self, key: str) -> bool:
        return key in self.rules and self.rules[key] is not None

    def raw(self, key: str):
        if key in self.rules:
            return self.rules[key]
        return QUANT[key][2]

    def q(self, key: str, env: Env):
        v = self.raw(key)
        if key in LITERAL:
            return v
        return evaluate(v, env) if v is not None else None

    def ref(self, key: str) -> str:
        r = self.refs.get(key) or self.refs.get(key.split(".")[0])
        if not r:
            return ""
        s = r.clause or ""
        if r.source in ("default", "assumption"):
            s = (s + " " if s else "") + f"[{r.source}]"
        return s

    # ------------------------------------------------------------------ envs
    @staticmethod
    def env(base: Optional[dict] = None, **kw) -> Env:
        e = Env(base or {})
        e.update(kw)
        return e

    def building_env(self, site_env: dict, H: float, P: float = 0.0, n: int = 0, floor_area: float = 0.0,
                     units_floor: int = 0, use: Optional[str] = None, Hmax: Optional[float] = None,
                     balconies: bool = False) -> Env:
        e = self.env(site_env, H=H, P=P, n=n, floor_area=floor_area, units_floor=units_floor, balconies=balconies)
        e["Hmax"] = max(H, Hmax if Hmax is not None else e.get("Hmax", H))
        if use:
            e["use"] = use
        return e

    # ------------------------------------------------------------------ building-level
    def num(self, key: str, e: Env) -> float:
        """A required number; null (or no table row) means the bylaw does not permit this case."""
        v = self.q(key, e)
        if v is None:
            raise NotPermitted(f"{key} gives no value here (not permitted)")
        return float(v)

    def setbacks(self, e: Env) -> Tuple[float, float, float]:
        return (self.num("setback.front", e), self.num("setback.rear", e), self.num("setback.side", e))

    def height_ok(self, e: Env) -> bool:
        try:
            f = self.num("setback.front", e)
            cap = self.num("height.max", self.env(e, front=f))
        except NotPermitted:
            return False
        return e["H"] <= cap + 1e-9

    def stairs(self, e: Env) -> Tuple[int, float]:
        return int(math.ceil(self.num("stairs.count", e) - 1e-9)), self.num("stairs.width", e)

    def separation(self, Ha: float, Hb: float, site_env: dict, use: str, P: float = 0.0) -> float:
        hi, lo = max(Ha, Hb), min(Ha, Hb)

        def sb(kind):
            return lambda h: float(self.q("setback." + kind, self.building_env(site_env, H=h, P=P, use=use)))
        e = self.env(site_env, Ha=hi, Hb=lo, use=use, front=sb("front"), rear=sb("rear"), side=sb("side"))
        return float(self.q("separation", e))

    # ------------------------------------------------------------------ site-level
    def far(self, e: Env) -> float:
        v = self.q("far", e)
        return 0.0 if v is None else float(v)  # no FAR for this road / use = nothing may be built

    def gross_multiplier(self, e: Env) -> float:
        return float(self.q("far.gross_multiplier", e) or 1.0)

    def coverage(self, e: Env) -> Optional[float]:
        v = self.q("coverage", e)
        return None if v is None else float(v)

    def parking_residential(self, unit_areas: List[float], site_env: dict, A_far: Optional[float] = None,
                            unit_gross: Optional[List[float]] = None) -> float:
        """unit_areas: carpet areas; unit_gross: built-up areas of the same flats; A_far: residential FAR area."""
        if not unit_areas:
            return 0.0
        gross = unit_gross if unit_gross is not None else [1.2 * a for a in unit_areas]
        per = [float(self.q("parking.unit", self.env(site_env, A=a, B=g))) for a, g in zip(unit_areas, gross)]
        e = self.env(site_env, sum_unit=sum(per), A_total=sum(unit_areas), units=len(unit_areas),
                     unit_max=max(unit_areas), A_far=A_far if A_far is not None else 1.35 * sum(unit_areas))
        return float(self.q("parking.residential", e))

    def basement_setbacks(self, site_env: dict, levels: int) -> Tuple[float, float]:
        """(road-side, other sides) basement distance from the boundary for a number of levels."""
        e = self.env(site_env, basement_levels=levels)
        o = float(self.q("basement.setback", e) or 0.0)
        f = self.q("basement.setback_front", e)
        return (o if f is None else float(f)), o

    def parking_commercial(self, A_com: float, site_env: dict) -> float:
        if A_com <= 0:
            return 0.0
        return float(self.q("parking.commercial", self.env(site_env, A_com=A_com)))

    def room(self, key: str, design: bool = False, A: float = 60.0, site_env: Optional[dict] = None) -> Optional[float]:
        """Room minimum for a flat of carpet area A (rules may depend on A); design default if unregulated."""
        v = self.raw(key)
        r = None if v is None else evaluate(v, self.env(site_env or {"juris": "", "use": "residential"}, A=A))
        if r is None and design:
            return DESIGN_DEFAULTS.get(key)
        return None if r is None else float(r)

    def interval_floors(self, zs: List[float], key: str) -> List[int]:
        """Indices of floors (levels zs, ascending) carrying refuge / fire-check floors:
        the first floor at or above <key>.from_height, then by every_height (m) or every_floors."""
        start = self.const(key + ".from_height")
        if start is None or not zs:
            return []
        start = float(start)
        every_h = self.const(key + ".every_height") if key + ".every_height" in QUANT else None
        every_n = self.const(key + ".every_floors") if key + ".every_floors" in QUANT else None
        out, i0 = [], next((i for i, z in enumerate(zs) if z >= start - 1e-9), None)
        if i0 is None:
            return []
        out.append(i0)
        if every_h:
            k = 1
            while True:
                lvl = start + k * float(every_h)
                i = next((i for i, z in enumerate(zs) if z >= lvl - 1e-9), None)
                if i is None:
                    break
                if i not in out:
                    out.append(i)
                k += 1
        elif every_n:
            out += list(range(i0 + int(every_n), len(zs), int(every_n)))
        return out

    def const(self, key: str):
        return self.q(key, Env())

    def use_q(self, key: str, use: str, H: float = 0.0, juris: str = ""):
        return self.q(key, Env(use=use, H=H, juris=juris))


def missing_fields(rs: RuleSet) -> List[str]:
    return [k for k, (sc, req, d, _) in QUANT.items() if req and not rs.has(k)]


def check_values(rs: RuleSet) -> List[str]:
    """Try every rule on a representative environment; report rules that do not evaluate."""
    site = dict(road=18.0, plot_area=10000.0, use="residential", Hmax=30.0, total_floor_area=20000.0,
                n_buildings=2, juris="", plot_width=100.0, plot_depth=100.0)
    for o in rs.options:
        site["opt_" + o.name] = o.default
    errs = []
    from .custom import validate_custom
    errs += validate_custom(rs, site)
    for j in (rs.jurisdictions or [""]):
        for e_ in _check_values_env(rs, dict(site, juris=j)):
            if e_ not in errs:
                errs.append(e_ if not rs.jurisdictions else f"{e_} (jurisdiction {j})")
    return errs


def _check_values_env(rs: RuleSet, site: dict) -> List[str]:
    errs = []
    b = rs.building_env(site, H=30.0, P=3.0, n=10, floor_area=600.0, units_floor=4)
    for k, (sc, req, d, _) in QUANT.items():
        if not rs.has(k) or k in LITERAL:
            continue
        v = rs.rules[k]
        if sc in ("building",):
            msg = validate(v, b)
        elif sc == "building+front":
            msg = validate(v, rs.env(b, front=6.0))
        elif sc == "site":
            msg = validate(v, rs.env(site))
        elif sc == "pair":
            try:
                rs.separation(40.0, 20.0, site, "residential", 3.0)
                msg = ""
            except Exception as ex:
                msg = str(ex)
        elif sc == "use":
            msg = validate(v, Env(use="residential", H=30.0, juris=site["juris"]))
        elif sc == "unit":
            msg = validate(v, rs.env(site, A=80.0)) or validate(v, rs.env(site, A=28.0))
        elif sc == "unitpark":
            msg = validate(v, rs.env(site, A=80.0, B=100.0)) or validate(v, rs.env(site, A=28.0, B=36.0))
        elif sc == "basement":
            msg = validate(v, rs.env(site, basement_levels=2)) or validate(v, rs.env(site, basement_levels=0))
        elif sc == "parking":
            msg = validate(v, rs.env(site, sum_unit=10.0, A_total=800.0, A_far=1100.0, units=10, unit_max=90.0))
        elif sc == "commercial":
            msg = validate(v, rs.env(site, A_com=1000.0))
        else:
            msg = validate(v, Env())
        if msg:
            errs.append(f"{k}: {msg}")
    return errs


def value_gaps(rs: RuleSet) -> List[str]:
    """Required quantities that give no value (null / no table row) somewhere in the working range. Not an
    error: the engine reads such a gap as 'not permitted' there (e.g. FAR table that starts at 12 m roads)."""
    site = dict(road=18.0, plot_area=10000.0, use="residential", Hmax=30.0, total_floor_area=20000.0,
                n_buildings=2, juris="", plot_width=100.0, plot_depth=100.0)
    for o in rs.options:
        site["opt_" + o.name] = o.default
    out = []
    for k, (sc, req, d, _) in QUANT.items():
        if req and rs.has(k) and k not in LITERAL and sc in ("building", "building+front", "site"):
            m = _null_gap(rs, k, sc, rs.rules[k], site)
            if m:
                out.append(f"{k}: {m}")
    return out


def _null_gap(rs: RuleSet, k: str, sc: str, v, site: dict) -> str:
    """A required quantity must give a value over the whole working range, not only at the probe point
    (e.g. cases that cover only H > 24 with "else": null)."""
    for road in (9.0, 12.0, 18.0, 24.0, 36.0):
        for H in (9.0, 15.0, 21.0, 30.0, 45.0, 70.0, 100.0):
            s2 = dict(site, road=road, Hmax=H)
            e = rs.building_env(s2, H=H, P=3.0, n=max(1, int(H // 3)), floor_area=600.0, units_floor=4)
            if sc == "building+front":
                e = rs.env(e, front=6.0)
            elif sc == "site":
                e = rs.env(s2)
            try:
                if evaluate(v, e) is None:
                    return f"no value at road {road:g} m, height {H:g} m (treated as not permitted there)"
            except Exception:  # noqa
                return ""
            if sc == "site" and k != "far" and "H" not in json.dumps(v):
                break
    return ""


def load_rules(path: str) -> RuleSet:
    with open(path) as fh:
        return RuleSet(**json.load(fh))


def vocabulary_text() -> str:
    """Human/LLM readable description of the rule vocabulary."""
    scopes = {"building": BUILDING_VARS, "building+front": BUILDING_VARS + ", front", "site": SITE_VARS,
              "pair": PAIR_VARS, "use": USE_VARS, "unit": UNIT_VARS, "unitpark": UNITPARK_VARS, "parking": PARK_VARS,
              "basement": BASEMENT_VARS, "commercial": COM_VARS,
              "const": "constant"}
    lines = []
    for k, (sc, req, d, desc) in QUANT.items():
        lines.append(f"- {k}{' (required)' if req else ''}: {desc}. Variables: {scopes[sc]}.")
    from .custom import vocabulary_text as cv
    return "\n".join(lines) + "\n\n" + cv()
