"""Assemble one building model (site coordinates) from a massing solution.
All drawings, the 3D model and the checker read only this model."""
from __future__ import annotations

import math
from typing import Dict, List

from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from .brief import Brief
from .plate import Plate, commercial_layout
from .rules import RuleSet
from .site import Site


def to_site(t: dict, plate: Plate, rect):
    """Plate rect (x,y,w,h) -> site rect."""
    px, py, pw, ph = rect
    if t["rot"] == 0:
        return (t["x"] + px, t["y"] + py, pw, ph)
    return (t["x"] + py, t["y"] + plate.L - px - pw, ph, pw)


def to_site_pt(t: dict, plate: Plate, pt):
    x, y = pt
    if t["rot"] == 0:
        return (t["x"] + x, t["y"] + y)
    return (t["x"] + y, t["y"] + plate.L - x)


def tower_env(rs: RuleSet, env0: dict, brief: Brief, p: Plate, H: float, n: int, stilt: bool, use: str,
              Hmax: float | None = None):
    P = brief.floor_height_res if stilt else 0.0
    return rs.building_env(env0, H=H, P=P, n=n, floor_area=p.area, units_floor=len(p.units), use=use, Hmax=Hmax,
                           balconies=has_balconies(p))


def has_balconies(p: Plate) -> bool:
    return bool(p.units) and all(any(r.cls == "balcony" for r in u.module.rooms) for u in p.units)


def refuge_area(rs: RuleSet, env, p: Plate) -> float:
    v = rs.q("refuge.area", env) if rs.has("refuge.area") else None
    return float(v) if v is not None else float(rs.const("refuge.area_fraction")) * p.area


def assemble(site: Site, rs: RuleSet, brief: Brief, plates: Dict[str, Plate], sol: dict, name: str) -> dict:
    from .massing import site_env
    towers = []
    env0 = site_env(site, brief, rs)
    use_env = "residential" if brief.building_type == "residential" else (
        "commercial" if brief.building_type == "commercial" else "mixed")
    for idx, t in enumerate(sorted(sol["towers"], key=lambda q: (q["x"], q["y"]))):
        p = plates[t["plate"]]
        t = dict(t)
        t["w"], t["d"] = (p.L, p.Dp) if t["rot"] == 0 else (p.Dp, p.L)
        fp = box(t["x"], t["y"], t["x"] + t["w"], t["y"] + t["d"])
        floors = []
        z = 0.0
        lvl = 0
        if t["stilt"]:
            floors.append({"level": 0, "use": "stilt", "z": 0.0, "h": brief.floor_height_res, "refuge": False})
            z += brief.floor_height_res
            lvl = 1
        for f in range(t["floors"]):
            use = "commercial" if f < t["com_floors"] else "residential"
            h = brief.floor_height_com if use == "commercial" else brief.floor_height_res
            floors.append({"level": lvl, "use": use, "z": round(z, 3), "h": h, "refuge": False})
            z += h
            lvl += 1
        H = round(z, 3)
        env = tower_env(rs, env0, brief, p, H, t["floors"], t["stilt"], use_env)
        hr = bool(rs.q("high_rise", env))
        tp = float(rs.q("fire_tender_path", env) or 0.0) if hr else 0.0
        # whole empty fire-check floors
        upper = [fl for fl in floors if fl["use"] != "stilt"]
        for k in rs.interval_floors([fl["z"] for fl in upper], "fire_check"):
            upper[k]["use"] = "fire_check"
        # refuge floors
        r_from = float(rs.const("refuge.from_height"))
        if rs.q("refuge.required", env):
            cand = [fl for fl in floors if fl["use"] == "residential"] or \
                   [fl for fl in floors if fl["use"] not in ("stilt", "fire_check")]
            ridx = rs.interval_floors([fl["z"] for fl in cand], "refuge")
            if not ridx and cand:  # no floor level reaches the threshold: topmost floor carries the refuge
                ridx = [len(cand) - 1]
            for k in ridx:
                cand[k]["refuge"] = True
        # refuge unit: inner unit of row A nearest the core
        refuge_unit = None
        if p.units:
            inner = sorted(range(len(p.units)),
                           key=lambda k: (p.units[k].row != "A",
                                          abs(p.units[k].x0 + p.units[k].module.W / 2 - (p.XL + p.wc / 2))))
            refuge_unit = inner[0]
        towers.append({
            "id": f"T{idx + 1}", "plate": p.pid, "rot": t["rot"], "x": t["x"], "y": t["y"],
            "w": t["w"], "d": t["d"], "L": p.L, "Dp": p.Dp,
            "footprint": list(fp.exterior.coords), "H": H, "floors": floors,
            "res_floors": sum(1 for f in floors if f["use"] == "residential"),
            "com_floors": sum(1 for f in floors if f["use"] == "commercial"),
            "stilt": t["stilt"], "refuge_unit": refuge_unit,
            "high_rise": hr, "tender": tp, "n": t["floors"], "refuge_area": refuge_area(rs, env, p),
            "fire_check": sum(1 for f in floors if f["use"] == "fire_check"),
        })
    # hardscape: fire-tender ring / service drive + connection to the primary road edge
    plot = site.poly
    rings = []
    for t in towers:
        fp = Polygon(t["footprint"])
        rw = max(t["tender"], 3.6)
        ring = fp.buffer(rw, join_style="mitre").difference(fp)
        rings.append(ring)
        cx = t["x"] + t["w"] / 2
        rings.append(box(cx - rw / 2, 0.0, cx + rw / 2, t["y"]))
    hard = unary_union(rings).intersection(plot) if rings else Polygon()
    fps = unary_union([Polygon(t["footprint"]) for t in towers])
    green = plot.difference(hard).difference(fps)
    use = "residential" if brief.building_type == "residential" else "commercial"
    if rs.const("basement.within_open_spaces") and towers:
        tt = max(towers, key=lambda q: q["H"])
        f, r, s_ = rs.setbacks(tower_env(rs, env0, brief, plates[tt["plate"]], tt["H"], tt["n"],
                                         tt["stilt"], use_env))
        bas = site.region({"front": f, "rear": r, "side": s_})
    else:
        hm = max((t["H"] for t in towers), default=0.0)
        fb, ob = rs.basement_setbacks(rs.env(env0, Hmax=hm, total_floor_area=0.0, n_buildings=len(towers)),
                                      int(sol["basements"]))
        bas = site.basement_region(ob, fb)
    if not bas.is_empty and bas.geom_type != "Polygon":
        bas = max(bas.geoms, key=lambda g: g.area)
    bas_ecs = int(bas.area * 0.85 // float(rs.const("parking.ecs_area_basement"))) if not bas.is_empty else 0
    model = {
        "name": name,
        "brief": brief.model_dump(),
        "rules_name": rs.name,
        "env0": env0,
        "site": {
            "plot": list(plot.exterior.coords), "area": site.area, "road": site.road,
            "edges": [{"a": e.a, "b": e.b, "kind": e.kind, "road": e.road} for e in site.edges],
            "north": site.north, "bounds": site.bounds,
        },
        "towers": towers,
        "basement": {"levels": sol["basements"], "polygon": list(bas.exterior.coords) if not bas.is_empty and
                     bas.geom_type == "Polygon" else [], "ecs_per_level": max(bas_ecs, 0),
                     "area": bas.area if not bas.is_empty else 0.0},
        "hardscape": _polys(hard),
        "green": _polys(green),
        "green_area": green.area,
    }
    return model


def _polys(g) -> List[List]:
    if g.is_empty:
        return []
    geoms = [g] if g.geom_type == "Polygon" else [x for x in getattr(g, "geoms", []) if x.geom_type == "Polygon"]
    return [list(x.exterior.coords) for x in geoms]


def floor_elements(p: Plate, use: str, refuge_unit=None, refuge=False, refuge_area: float = 0.0):
    """Drawing/check elements of one floor in plate coords.
    Returns list of (kind, name, rect, extra)."""
    els = []
    core = p.core
    for k in ("stair", "lift", "lobby", "passage", "services"):
        for i, r in enumerate(core[k]):
            nm = {"stair": f"Stair {i + 1}", "lift": ("Fire lift" if i == 0 else f"Lift {i + 1}"),
                  "lobby": "Lift lobby", "passage": "Fire passage", "services": "Services/Shaft"}[k]
            els.append((k, nm, r, {}))
    if use == "commercial":
        for i, r in enumerate(core["end_stair"]):
            els.append(("stair", f"Stair E{i + 1}", r, {}))
        for kind, r in commercial_layout(p):
            if kind == "bay" and refuge and r[0] == 0.0 and refuge_area:
                es = core["end_stair"]
                hgt = p.D if es else p.Dp  # keep clear of the end stair
                wr = min(r[2] - 1.0, math.ceil(refuge_area / hgt * 10) / 10 + 0.3)
                els.append(("refuge", "Refuge area", (0.0, 0.0, wr, hgt), {}))
            els.append((kind, "Toilets" if kind == "toilet" else "Open office / retail", r, {}))
        return els
    if use == "stilt":
        els.append(("stilt", "Stilt parking", (0, 0, p.L, p.Dp), {}))
        return els
    if use == "fire_check":
        for side in (0, 1):
            x0 = 0.0 if side == 0 else p.XL + p.wc
            x1 = p.XL if side == 0 else p.L
            if x1 - x0 > 0:
                els.append(("fire_check", "Fire-check floor (open, kept empty)", (x0, 0.0, x1 - x0, p.Dp), {}))
        return els
    # residential
    for side in (0, 1):
        x0 = 0.0 if side == 0 else p.XL + p.wc
        x1 = p.XL if side == 0 else p.L
        if x1 - x0 > 0:
            els.append(("corridor", "Corridor", (x0, p.D, x1 - x0, p.c), {}))
    for k, u in enumerate(p.units):
        if refuge and k == refuge_unit:
            els.append(("refuge", "Refuge area", u.rect(p.Dp), {}))
            continue
        els.append(("unit", f"{u.module.utype}", u.rect(p.Dp), {"k": k, "door": u.door, "row": u.row,
                                                               "carpet": u.module.carpet}))
        for nm, cls, x, y, w, h in u.rooms(p.Dp):
            els.append(("room", nm, (x, y, w, h), {"cls": cls, "unit": k}))
    return els
