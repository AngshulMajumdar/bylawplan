"""Custom rules: the open part of the rule language.

The fixed vocabulary (rules.QUANT) covers what the planner knows how to design for. Bylaws keep
inventing new kinds of rule, so a rule set may also carry CUSTOM rules: any condition written as an
expression over quantities MEASURED on the building model. Nothing about a particular authority is
coded here; this module only measures the model and exposes the measurements as variables.

  {"id": "density", "scope": "site", "require": "units * 4.5 <= 300 * plot_area / 4046.86",
   "when": "use == 'residential'", "label": "Density <= 300 persons/acre", "clause": "..."}

Scopes and their variables are listed in SCOPE_VARS. How a custom rule is enforced:
  * unit rules, and tower rules that use only quantities known before placement (STATIC), are
    applied exactly while generating (plates / floor counts that break them are never offered);
  * pair rules over heights and distance become a minimum distance per pair of floor counts;
  * everything else (site totals, positions) is enforced by search: a scheme is generated, the
    whole model is re-checked, and a scheme that breaks any rule is excluded and the solver runs
    again. Every rule is always re-checked on the final drawings."""
from __future__ import annotations

import ast
import math
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel
from shapely.geometry import LineString, Polygon

from .values import Env, eval_expr


class CustomRule(BaseModel):
    id: str
    scope: str  # site | tower | pair | unit
    require: str
    when: Optional[str] = None
    label: str = ""
    clause: str = ""


SITE_BASE = ["road", "plot_area", "plot_width", "plot_depth", "use", "juris", "opt_<option>"]
SCOPE_VARS: Dict[str, Dict[str, str]] = {
    "tower": {
        "H": "height, m", "n": "floors above parking", "P": "parking floor height at the bottom, m",
        "use": "residential | commercial | mixed", "floor_area": "gross area of one floor, m2",
        "units_floor": "flats per floor", "flats": "flats in the tower", "res_floors": "floors with flats",
        "com_floors": "commercial floors", "lifts": "lifts", "stairs": "staircases",
        "flight": "stair flight width, m", "corridor": "corridor width, m", "length": "longer side, m",
        "width": "shorter side, m", "footprint_area": "m2", "balconies": "every flat has a balcony",
        "inclusive": "tower of inclusionary (EWS/LIG) flats", "fire_check_floors": "count",
        "refuge_floors": "count",
        # positional (known only after placement)
        "dist_front": "distance to the road edge(s), m", "dist_rear": "distance to rear edge(s), m",
        "dist_side": "distance to side edges, m", "dist_side_max": "larger of the two side distances, m",
        "dist_nearest": "distance to the nearest other building, m", "Hmax": "tallest building on plot, m",
    },
    "pair": {"Ha": "taller height, m", "Hb": "lower height, m", "dist": "distance between the two, m",
             "La": "taller building's longer side, m", "Lb": "lower building's longer side, m"},
    "unit": {"A": "carpet area, m2", "utype": "'1RK' '1BHK' '2BHK' ...", "beds": "bedrooms",
             "rooms": "rooms (excl. balcony)", "toilets": "count", "hab_min": "smallest habitable room, m2",
             "hab_max": "largest habitable room, m2", "kitchen_area": "m2", "balcony_area": "m2",
             "balcony_depth": "m", "width": "flat frontage, m", "depth": "flat depth, m",
             "inclusive": "inclusionary flat"},
    "site": {"Hmax": "tallest, m", "Hmin": "lowest, m", "n_towers": "buildings", "far_area": "FAR area, m2",
             "far_res": "m2", "far_com": "m2", "far_incl": "inclusionary FAR area, m2", "far": "FAR achieved",
             "coverage": "ground coverage fraction", "footprint_area": "m2", "green_area": "m2",
             "green_fraction": "of plot", "green_largest": "largest contiguous green piece, m2",
             "green_largest_width": "short side of the largest piece's bounding rectangle, m",
             "hardscape_area": "m2", "units": "flats", "units_<type>": "flats of a type, e.g. units_2BHK",
             "units_incl": "inclusionary flats", "carpet_total": "m2", "ecs_required": "car spaces",
             "ecs_provided": "car spaces", "basement_levels": "count", "basement_area": "m2 per level",
             "basement_dist": "basement distance to the plot boundary, m"},
}
TOWER_STATIC = {"H", "n", "P", "use", "floor_area", "units_floor", "flats", "res_floors", "com_floors", "lifts",
                "stairs", "flight", "corridor", "length", "width", "footprint_area", "balconies", "inclusive",
                "fire_check_floors"}
PAIR_STATIC = {"Ha", "Hb", "dist", "La", "Lb"}


def rules_of(rs) -> List[CustomRule]:
    return [CustomRule(**c) for c in (getattr(rs, "custom", None) or [])]


def names(expr: Optional[str]) -> set:
    if not expr:
        return set()
    return {n.id for n in ast.walk(ast.parse(expr, mode="eval")) if isinstance(n, ast.Name)}


def site_names(env0: dict) -> set:
    return set(env0) | {"True", "False", "inf"}


def is_static(r: CustomRule, env0: dict) -> bool:
    used = names(r.require) | names(r.when)
    allowed = site_names(env0) | (TOWER_STATIC if r.scope == "tower" else PAIR_STATIC if r.scope == "pair" else set())
    if r.scope == "unit":
        allowed |= set(SCOPE_VARS["unit"])
    return used <= allowed


def holds(r: CustomRule, env: dict) -> Tuple[bool, bool]:
    """(applies, satisfied)."""
    e = Env(env)
    if r.when and not eval_expr(r.when, e):
        return False, True
    return True, bool(eval_expr(r.require, e))


# ------------------------------------------------------------------ measurements
def unit_vars(mod, env0: dict) -> dict:
    from .unit_solver import n_beds
    hab = [r.area for r in mod.rooms if r.cls in ("bed", "living")]
    bal = [r for r in mod.rooms if r.cls == "balcony"]
    kit = [r.area for r in mod.rooms if r.cls == "kitchen"]
    return dict(env0, A=mod.carpet, utype=mod.utype, beds=n_beds(mod.utype),
                rooms=sum(1 for r in mod.rooms if r.cls != "balcony"),
                toilets=sum(1 for r in mod.rooms if r.cls == "toilet"), hab_min=min(hab) if hab else 0.0,
                hab_max=max(hab) if hab else 0.0, kitchen_area=sum(kit), balcony_area=sum(r.area for r in bal),
                balcony_depth=max((min(r.w, r.h) for r in bal), default=0.0), width=mod.W, depth=mod.D,
                inclusive=mod.utype == "1RK")


def tower_static_vars(env0: dict, p, n: int, H: float, P: float, use: str, res_floors: int, com_floors: int,
                      fire_check: int = 0, high_rise: bool = False) -> dict:
    from .model import has_balconies
    return dict(env0, H=H, n=n, P=P, use=use, floor_area=p.area, units_floor=len(p.units),
                flats=len(p.units) * res_floors, res_floors=res_floors, com_floors=com_floors, lifts=p.lifts,
                stairs=p.stairs_count(use == "commercial"), flight=p.flight, corridor=p.c,
                length=max(p.L, p.Dp), width=min(p.L, p.Dp), footprint_area=p.area,
                balconies=has_balconies(p), inclusive=p.inclusive, fire_check_floors=fire_check)


def tower_vars(model: dict, t: dict, p, env0: dict) -> dict:
    fp = Polygon(t["footprint"])
    use = "commercial" if t["res_floors"] == 0 and t["com_floors"] else (
        "mixed" if t["com_floors"] and t["res_floors"] else "residential")
    P = model["brief"]["floor_height_res"] if t["stilt"] else 0.0
    v = tower_static_vars(env0, p, t["n"], t["H"], P, use, t["res_floors"], t["com_floors"], t.get("fire_check", 0))
    dists = {"front": [], "rear": [], "side": []}
    for ed in model["site"]["edges"]:
        dists[ed["kind"]].append(fp.distance(LineString([ed["a"], ed["b"]])))
    others = [Polygon(o["footprint"]).distance(fp) for o in model["towers"] if o["id"] != t["id"]]
    v.update(dist_front=min(dists["front"], default=math.inf), dist_rear=min(dists["rear"], default=math.inf),
             dist_side=min(dists["side"], default=math.inf), dist_side_max=max(dists["side"], default=math.inf),
             dist_nearest=min(others, default=math.inf), Hmax=max(o["H"] for o in model["towers"]),
             refuge_floors=sum(1 for f in t["floors"] if f["refuge"]))
    return v


def pair_vars(env0: dict, a: dict, b: dict, dist: float) -> dict:
    hi, lo = (a, b) if a["H"] >= b["H"] else (b, a)
    return dict(env0, Ha=hi["H"], Hb=lo["H"], dist=dist, La=max(hi["w"], hi["d"]), Lb=max(lo["w"], lo["d"]))


def site_vars(model: dict, plates: dict, env0: dict, agg: dict) -> dict:
    A = model["site"]["area"]
    towers = model["towers"]
    greens = [Polygon(g) for g in model["green"]]
    big = max(greens, key=lambda g: g.area) if greens else None
    gw = 0.0
    if big is not None and not big.is_empty:
        r = big.minimum_rotated_rectangle
        xs = list(r.exterior.coords)
        gw = min(math.dist(xs[0], xs[1]), math.dist(xs[1], xs[2]))
    v = dict(env0, Hmax=max(t["H"] for t in towers), Hmin=min(t["H"] for t in towers), n_towers=len(towers),
             far_area=agg["a_res"] + agg["a_com"], far_res=agg["a_res"], far_com=agg["a_com"], far_incl=agg["a_incl"],
             far=(agg["a_res"] + agg["a_com"]) / A, coverage=agg["cov"] / A, footprint_area=agg["cov"],
             green_area=model["green_area"], green_fraction=model["green_area"] / A,
             green_largest=big.area if big is not None else 0.0, green_largest_width=gw,
             hardscape_area=sum(Polygon(h).area for h in model["hardscape"]), units=agg["units"],
             units_incl=agg["units_by_type"].get("1RK", 0), carpet_total=agg["carpet"],
             ecs_required=agg["ecs_req"], ecs_provided=agg["ecs_prov"],
             basement_levels=model["basement"]["levels"], basement_area=model["basement"]["area"],
             basement_dist=agg["bas_dist"])
    for ut in ("1RK", "1BHK", "2BHK", "3BHK", "4BHK"):
        v["units_" + ut] = agg["units_by_type"].get(ut, 0)
    return v


# ------------------------------------------------------------------ validation (before solving)
def sample_env(scope: str, env0: dict) -> dict:
    s = dict(env0)
    if scope == "tower":
        s.update({k: 10.0 for k in SCOPE_VARS["tower"]})
        s.update(use=env0.get("use", "residential"), balconies=True, inclusive=False, n=10, P=3.0, H=33.0)
    elif scope == "pair":
        s.update(Ha=40.0, Hb=20.0, dist=15.0, La=30.0, Lb=30.0)
    elif scope == "unit":
        s.update({k: 10.0 for k in SCOPE_VARS["unit"]})
        s.update(utype="2BHK", inclusive=False, beds=2)
    elif scope == "site":
        s.update({k: 10.0 for k in SCOPE_VARS["site"] if "<" not in k})
        s.update({"units_" + u: 10 for u in ("1RK", "1BHK", "2BHK", "3BHK", "4BHK")})
    return s


def validate_custom(rs, env0: dict) -> List[str]:
    errs = []
    for c in (getattr(rs, "custom", None) or []):
        try:
            r = CustomRule(**c)
        except Exception as e:
            errs.append(f"custom rule {c.get('id', '?')}: {e}")
            continue
        if r.scope not in SCOPE_VARS:
            errs.append(f"custom rule {r.id}: scope must be one of {list(SCOPE_VARS)}")
            continue
        try:
            env = sample_env(r.scope, env0)
            holds(r, env)
            val = eval_expr(r.require, Env(env))
            if not isinstance(val, bool):
                errs.append(f"custom rule {r.id}: 'require' must be a condition (a comparison such as "
                            f"\"dist_front >= 6\"), not a value: {r.require}")
            elif not (names(r.require) - {"True", "False", "inf"}):
                errs.append(f"custom rule {r.id}: 'require' uses no measured quantity: {r.require}")
        except Exception as e:
            errs.append(f"custom rule {r.id}: {e.__class__.__name__}: {e}")
    return errs


def vocabulary_text() -> str:
    out = ["Custom rules (any condition the fixed quantities cannot state): "
           '{"id", "scope": site|tower|pair|unit, "require": expression, "when": optional expression, '
           '"label", "clause"}. Variables by scope (plus ' + ", ".join(SITE_BASE) + "):"]
    for sc, vs in SCOPE_VARS.items():
        out.append(f"- {sc}: " + "; ".join(f"{k} ({d})" for k, d in vs.items()))
    return "\n".join(out)


# ------------------------------------------------------------------ linear site rules -> solver constraints
LIN_SITE = ["units", "units_1RK", "units_1BHK", "units_2BHK", "units_3BHK", "units_4BHK", "far_area", "far_res",
            "far_com", "far_incl", "footprint_area", "coverage", "far", "n_towers", "Hmax"]
_OPS = {ast.LtE: "<=", ast.Lt: "<=", ast.GtE: ">=", ast.Gt: ">="}


def linearize(r: CustomRule, env0: dict):
    """If a site rule is 'affine(aggregates) <op> affine(aggregates)' (op <=, <, >=, >) with a 'when' that uses
    only site inputs, return (coefs {var: c}, const, op) for g = lhs - rhs; else None."""
    if r.scope != "site":
        return None
    try:
        if r.when and not (names(r.when) <= site_names(env0)):
            return None
        tree = ast.parse(r.require, mode="eval").body
        if not (isinstance(tree, ast.Compare) and len(tree.ops) == 1 and type(tree.ops[0]) in _OPS):
            return None
        used = names(r.require) - site_names(env0)
        if not used <= set(LIN_SITE):
            return None
        L = ast.Expression(tree.left)
        R = ast.Expression(tree.comparators[0])
        ast.fix_missing_locations(L), ast.fix_missing_locations(R)
        from .values import _eval_node

        def g(x):
            e = Env(env0)
            e.update(x)
            return float(_eval_node(L, e)) - float(_eval_node(R, e))
        vs = sorted(used)
        zero = {v: 0.0 for v in vs}
        c0 = g(zero)
        coefs = {}
        for v in vs:
            coefs[v] = g(dict(zero, **{v: 1.0})) - c0
        import random
        rnd = random.Random(7)
        for _ in range(4):  # affine check
            x = {v: rnd.uniform(0, 5000) for v in vs}
            if abs(g(x) - (c0 + sum(coefs[v] * x[v] for v in vs))) > 1e-6 * (1 + abs(g(x))):
                return None
        if r.when:
            from .values import eval_expr as ee
            if not ee(r.when, Env(env0)):
                return {}, -1.0, "<="  # does not apply: trivially true
        return coefs, c0, _OPS[type(tree.ops[0])]
    except Exception:
        return None
