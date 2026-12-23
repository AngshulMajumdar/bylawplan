"""Independent compliance checker. Recomputes every rule from the assembled
model geometry in floating point (Shapely + geodesic grid distances). It does
not read solver variables. A scheme is released only if every row passes."""
from __future__ import annotations

import heapq
import math
from typing import Dict, List

import numpy as np
from shapely.geometry import LineString, Polygon, box

from .model import has_balconies, floor_elements
from .plate import Plate
from .rules import RuleSet

TOL = 1e-6


def _row(rows, scope, check, ref, required, provided, ok):
    rows.append({"scope": scope, "check": check, "clause": ref, "required": required, "provided": provided,
                 "status": "PASS" if ok else "FAIL"})


def _geodesic_max(free: np.ndarray, sources: List[tuple], targets: List[tuple] | None, cell: float):
    """Dijkstra (8-connected) on free cells from sources; returns distances at targets or max over free."""
    ny, nx = free.shape
    INF = 1e18
    dist = np.full(free.shape, INF)
    pq = []
    for (i, j) in sources:
        if 0 <= i < ny and 0 <= j < nx:
            dist[i, j] = 0.0
            heapq.heappush(pq, (0.0, i, j))
    steps = [(-1, 0, 1), (1, 0, 1), (0, -1, 1), (0, 1, 1), (-1, -1, math.sqrt(2)), (-1, 1, math.sqrt(2)),
             (1, -1, math.sqrt(2)), (1, 1, math.sqrt(2))]
    while pq:
        d, i, j = heapq.heappop(pq)
        if d > dist[i, j]:
            continue
        for di, dj, w in steps:
            a, b = i + di, j + dj
            if 0 <= a < ny and 0 <= b < nx and free[a, b]:
                if di and dj and not (free[i + di, j] and free[i, j + dj]):
                    continue
                nd = d + w
                if nd < dist[a, b]:
                    dist[a, b] = nd
                    heapq.heappush(pq, (nd, a, b))
    if targets is None:
        v = dist[free & (dist < INF)]
        unreached = int((free & (dist >= INF)).sum())
        return (float(v.max()) * cell if v.size else INF), unreached
    return [float(dist[t]) * cell if dist[t] < INF else INF for t in targets], 0


def _mask(rects, L, Dp, cell):
    nx, ny = int(math.ceil(L / cell)), int(math.ceil(Dp / cell))
    m = np.zeros((ny, nx), bool)
    for x, y, w, h in rects:
        i0, i1 = int(round(y / cell)), int(round((y + h) / cell))
        j0, j1 = int(round(x / cell)), int(round((x + w) / cell))
        m[max(i0, 0):min(i1, ny), max(j0, 0):min(j1, nx)] = True
    return m


def _cell(pt, cell, shape):
    i = min(max(int(pt[1] / cell), 0), shape[0] - 1)
    j = min(max(int(pt[0] / cell), 0), shape[1] - 1)
    return (i, j)


def _stair_door_cells(p: Plate, free, cell, commercial: bool):
    cells = []
    for x, y, w, h in p.core["stair"] + (p.core["end_stair"] if commercial else []):
        # free cells adjacent to the stair block
        for (px, py) in [(x + w / 2, y - cell / 2), (x + w / 2, y + h + cell / 2),
                         (x - cell / 2, y + h / 2), (x + w + cell / 2, y + h / 2)]:
            c = _cell((px, py), cell, free.shape)
            if free[c]:
                cells.append(c)
    return cells


def travel_residential(p: Plate, rs: RuleSet, cell=0.25) -> float:
    circ = [r for k in ("lobby", "passage") for r in p.core[k]]
    for side in (0, 1):
        x0 = 0.0 if side == 0 else p.XL + p.wc
        x1 = p.XL if side == 0 else p.L
        if x1 - x0 > 0:
            circ.append((x0, p.D, x1 - x0, p.c))
    free = _mask(circ, p.L, p.Dp, cell)
    src = _stair_door_cells(p, free, cell, False)
    tg = []
    extra = []
    for u in p.units:
        tg.append(_cell((u.door[0], u.door[1] + (cell / 2 if u.row == "B" else -cell / 2)), cell, free.shape))
        if rs.const("travel.from") == "unit_door":
            extra.append(0.0)
        else:
            extra.append(max(u.door[0] - u.x0, u.x0 + u.module.W - u.door[0]) + u.module.D)
    d, _ = _geodesic_max(free, src, tg, cell)
    return max((a + b for a, b in zip(d, extra)), default=0.0) + cell


def _circ_mask(p: Plate, cell):
    circ = [r for k in ("lobby", "passage") for r in p.core[k]]
    for side in (0, 1):
        x0 = 0.0 if side == 0 else p.XL + p.wc
        x1 = p.XL if side == 0 else p.L
        if x1 - x0 > 0:
            circ.append((x0, p.D, x1 - x0, p.c))
    return _mask(circ, p.L, p.Dp, cell)


def _door_groups(p: Plate, free, cell, commercial):
    groups = []
    for x, y, w, h in p.core["stair"] + (p.core["end_stair"] if commercial else []):
        g = []
        for (px, py) in [(x + w / 2, y - cell / 2), (x + w / 2, y + h + cell / 2),
                         (x - cell / 2, y + h / 2), (x + w + cell / 2, y + h / 2)]:
            c = _cell((px, py), cell, free.shape)
            if free[c]:
                g.append(c)
        if g:
            groups.append(g)
    return groups


def exits_residential(p: Plate, cell=0.25):
    """(max dead-end distance to nearest exit, max distance from an exit to the nearest other exit)."""
    free = _circ_mask(p, cell)
    groups = _door_groups(p, free, cell, False)
    src = [c for g in groups for c in g]
    ends = []
    yc = p.D + p.c / 2
    if p.XL > 0:
        ends.append(_cell((cell / 2, yc), cell, free.shape))
    if p.L - p.XL - p.wc > 0:
        ends.append(_cell((p.L - cell / 2, yc), cell, free.shape))
    de = max(_geodesic_max(free, src, ends, cell)[0], default=0.0) + cell if ends else 0.0
    es = 0.0
    if len(groups) >= 2:
        for gi, g in enumerate(groups):
            others = [c for gj, h in enumerate(groups) if gj != gi for c in h]
            es = max(es, min(_geodesic_max(free, g, others, cell)[0]))
    return de, es


def exits_commercial(p: Plate, cell=0.25):
    free = np.ones((int(math.ceil(p.Dp / cell)), int(math.ceil(p.L / cell))), bool)
    solid = [r for k in ("stair", "lift", "services", "end_stair") for r in p.core[k]]
    from .plate import commercial_layout
    solid += [r for kind, r in commercial_layout(p) if kind == "toilet"]
    free &= ~_mask(solid, p.L, p.Dp, cell)
    groups = _door_groups(p, free, cell, True)
    es = 0.0
    for gi, g in enumerate(groups):
        others = [c for gj, h in enumerate(groups) if gj != gi for c in h]
        es = max(es, min(_geodesic_max(free, g, others, cell)[0]))
    return es


def travel_commercial(p: Plate, cell=0.25) -> float:
    free = np.ones((int(math.ceil(p.Dp / cell)), int(math.ceil(p.L / cell))), bool)
    solid = [r for k in ("stair", "lift", "services", "end_stair") for r in p.core[k]]
    from .plate import commercial_layout
    solid += [r for kind, r in commercial_layout(p) if kind == "toilet"]
    sm = _mask(solid, p.L, p.Dp, cell)
    free &= ~sm
    src = _stair_door_cells(p, free, cell, True)
    d, unreached = _geodesic_max(free, src, None, cell)
    return d + cell if unreached == 0 else math.inf


def check(model: dict, plates: Dict[str, Plate], rs: RuleSet) -> List[dict]:
    """Every rule re-evaluated on the final geometry (rule values from the rule set, geometry
    from the model; no solver variables are read)."""
    rows: List[dict] = []
    site = model["site"]
    plot = Polygon(site["plot"])
    A = site["area"]
    towers = model["towers"]
    bt = model["brief"]["building_type"]
    use_env = "residential" if bt == "residential" else ("commercial" if bt == "commercial" else "mixed")
    env0 = dict(model["env0"])
    fps = {t["id"]: Polygon(t["footprint"]) for t in towers}
    fh_res = model["brief"]["floor_height_res"]

    Hmax = max(t["H"] for t in towers)

    def benv(t, use=None):
        p = plates[t["plate"]]
        P = fh_res if t["stilt"] else 0.0
        return rs.building_env(env0, H=t["H"], P=P, n=t["n"], floor_area=p.area, units_floor=len(p.units),
                               use=use or use_env, Hmax=Hmax, balconies=has_balconies(p))

    tpath = {}
    for t in towers:
        e = benv(t)
        hr = bool(rs.q("high_rise", e))
        tpath[t["id"]] = float(rs.q("fire_tender_path", e) or 0.0) if hr else 0.0
    # ---- setbacks, height
    for t in towers:
        fp = fps[t["id"]]
        e = benv(t)
        inside = plot.buffer(1e-6).contains(fp)
        _row(rows, t["id"], "Inside plot", "", "within plot", "yes" if inside else "no", inside)
        f, r, s_ = rs.setbacks(e)
        req_k = {"front": f, "rear": r, "side": s_}
        for ed in site["edges"]:
            req = max(req_k[ed["kind"]], tpath[t["id"]])
            d = fp.distance(LineString([ed["a"], ed["b"]]))
            _row(rows, t["id"], f"Setback ({ed['kind']}) at H={t['H']:.1f} m", rs.ref("setback." + ed["kind"]),
                 f">= {req:.2f} m", f"{d:.2f} m", d + TOL >= req)
        cap = float(rs.q("height.max", rs.env(e, front=f)))
        _row(rows, t["id"], "Building height", rs.ref("height.max"), f"<= {cap:.2f} m", f"{t['H']:.2f} m",
             t["H"] <= cap + TOL)
    # ---- separation and own open spaces
    def envelope(t):
        f, r, s_ = rs.setbacks(benv(t))
        x0, y0 = t["x"], t["y"]
        return box(x0 - s_, y0 - f, x0 + t["w"] + s_, y0 + t["d"] + r)
    own = bool(rs.const("separation.own_open_spaces"))
    for i in range(len(towers)):
        for j in range(i + 1, len(towers)):
            a, b = towers[i], towers[j]
            P = fh_res if a["stilt"] else 0.0
            req = max(rs.separation(a["H"], b["H"], env0, use_env, P), tpath[a["id"]], tpath[b["id"]])
            d = fps[a["id"]].distance(fps[b["id"]])
            _row(rows, f"{a['id']}-{b['id']}", "Distance between buildings", rs.ref("separation"),
                 f">= {req:.2f} m", f"{d:.2f} m", d + TOL >= req)
            if own:
                ov = envelope(a).intersection(envelope(b)).area
                _row(rows, f"{a['id']}-{b['id']}", "Own open spaces do not overlap", rs.ref("separation"),
                     "0 m2 overlap", f"{ov:.2f} m2", ov <= 1e-6)
    # ---- FAR from drawn components
    a_res = a_com = a_incl = 0.0
    floor_far = {}
    lob_cap = float(rs.const("exempt.lift_lobby_max") or 0.0)
    bal_max = float(rs.const("exempt.balcony_max_depth") or 0.0)
    for t in towers:
        p = plates[t["plate"]]
        for fl in t["floors"]:
            if fl["use"] == "stilt":
                if not rs.const("exempt.stilt_parking"):
                    a_res += p.area
                continue
            if fl["use"] == "fire_check":
                fa = 0.0
                if not rs.const("exempt.fire_check"):
                    fa = p.area - (sum(w * h for _, _, w, h in p.core["stair"]) if rs.const("exempt.stairs") else 0) \
                        - (sum(w * h for _, _, w, h in p.core["lift"]) if rs.const("exempt.lifts") else 0)
                floor_far[(t["id"], fl["level"])] = fa
                if bt == "commercial":
                    a_com += fa
                else:
                    a_res += fa
                continue
            els = floor_elements(p, fl["use"], t["refuge_unit"], fl["refuge"], t.get("refuge_area", 0.0))
            ex = lobby = 0.0
            for kind, nm, (x, y, w, h), extra in els:
                if kind == "stair" and rs.const("exempt.stairs"):
                    ex += w * h
                elif kind == "lift" and rs.const("exempt.lifts"):
                    ex += w * h
                elif kind == "lobby":
                    lobby += w * h
                elif kind == "refuge" and rs.const("exempt.refuge"):
                    ex += w * h
                elif kind == "room" and extra.get("cls") == "balcony" and bal_max > 0 and min(w, h) <= bal_max + TOL:
                    ex += w * h
            ex += min(lobby, lob_cap)
            fa = p.area - ex
            floor_far[(t["id"], fl["level"])] = fa
            if fl["use"] == "commercial":
                a_com += fa
            else:
                a_res += fa
                if p.inclusive:
                    a_incl += fa
    se = rs.env(env0, Hmax=Hmax, total_floor_area=a_res + a_com, n_buildings=len(towers))
    incl = float(rs.q("inclusionary.fraction", se) or 0.0) if bt == "residential" else 0.0
    extra = bool(rs.const("inclusionary.extra_far")) and incl > 0
    if bt == "mixed":
        Fr, Fc = rs.far(rs.env(se, use="residential")), rs.far(rs.env(se, use="commercial"))
    else:
        Fr = Fc = rs.far(se)
    mult = rs.gross_multiplier(se)
    cap = 0.75 if model["brief"]["density"] == "low_density" else 1.0
    if math.isfinite(Fr) and math.isfinite(Fc):
        a_base = a_res - a_incl if extra else a_res
        usage = a_base / (Fr * mult) + a_com / (Fc * mult)
        lab = " (excluding inclusionary flats granted over and above)" if extra else ""
        _row(rows, "Site", "FAR / FSI" + lab, rs.ref("far"),
             f"res/{Fr * mult:.3f} + com/{Fc * mult:.3f} <= plot {A:.0f} m2",
             f"{a_base:.0f}/{Fr * mult:.3f} + {a_com:.0f}/{Fc * mult:.3f} = {usage:.0f} m2 (FAR {(a_res + a_com) / A:.3f})",
             usage <= A * cap + TOL)
        if extra:
            tot = a_res / (Fr * mult) + a_com / (Fc * mult)
            _row(rows, "Site", "Total FAR including inclusionary bonus", rs.ref("inclusionary.extra_far"),
                 f"<= plot x {1 + incl:.3f} = {A * (cap + incl):.0f} m2", f"{tot:.0f} m2", tot <= A * (cap + incl) + TOL)
        if incl > 0:
            need = incl * Fr * mult * A
            _row(rows, "Site", "Inclusionary (EWS/LIG) floor area", rs.ref("inclusionary.fraction"),
                 f">= {incl:.3f} x permissible FAR area = {need:.0f} m2", f"{a_incl:.0f} m2", a_incl + TOL >= need)
    else:
        _row(rows, "Site", "FAR / FSI", rs.ref("far"), "no FAR limit for this case",
             f"FAR {(a_res + a_com) / A:.3f}", True)
    cov = sum(fp.area for fp in fps.values())
    gc = rs.coverage(se)
    if gc is not None:
        _row(rows, "Site", "Ground coverage", rs.ref("coverage"), f"<= {gc * 100:.1f}% ({gc * A:.0f} m2)",
             f"{cov / A * 100:.2f}% ({cov:.0f} m2)", cov <= gc * A + TOL)
    else:
        _row(rows, "Site", "Ground coverage", rs.ref("coverage"), "no limit", f"{cov / A * 100:.2f}% ({cov:.0f} m2)",
             True)
    # ---- parking
    flats, gross, units_total = [], [], 0
    for t in towers:
        p = plates[t["plate"]]
        for fl in t["floors"]:
            if fl["use"] == "residential":
                for k, u in enumerate(p.units):
                    if fl["refuge"] and k == t["refuge_unit"]:
                        continue
                    flats.append(u.module.carpet)
                    gross.append(u.module.W * u.module.D)
    ecs_req = rs.parking_residential(flats, env0, A_far=a_res, unit_gross=gross) + rs.parking_commercial(a_com, env0)
    units_by_type: Dict[str, int] = {}
    carpet_total = 0.0
    for t in towers:
        p = plates[t["plate"]]
        for fl in t["floors"]:
            if fl["use"] == "residential":
                for k, u in enumerate(p.units):
                    if fl["refuge"] and k == t["refuge_unit"]:
                        continue
                    units_by_type[u.module.utype] = units_by_type.get(u.module.utype, 0) + 1
                    carpet_total += u.module.carpet
    bas = model["basement"]
    eb = float(rs.const("parking.ecs_area_basement"))
    per_level = int(Polygon(bas["polygon"]).area * 0.85 // eb) if bas["polygon"] else 0
    ecs_prov = bas["levels"] * per_level
    es_ = float(rs.const("parking.ecs_area_stilt"))
    for t in towers:
        if t["stilt"]:
            ecs_prov += int(plates[t["plate"]].area * 0.7 // es_)
    bas_dist = (min(Polygon(bas["polygon"]).distance(LineString([ed["a"], ed["b"]])) for ed in site["edges"])
                if bas["polygon"] else math.inf)
    agg = dict(a_res=a_res, a_com=a_com, a_incl=a_incl, cov=cov, units=len(flats), units_by_type=units_by_type,
               carpet=carpet_total, ecs_req=ecs_req, ecs_prov=ecs_prov, bas_dist=bas_dist)
    _row(rows, "Site", "Parking (car spaces)", rs.ref("parking.residential"), f">= {ecs_req:.1f}",
         f"{ecs_prov} ({bas['levels']} basement x {per_level} + stilt)", ecs_prov + TOL >= ecs_req)
    mx = int(rs.const("basement.max_levels") or 0)
    _row(rows, "Site", "Basement levels", rs.ref("basement.max_levels"), f"<= {mx}", str(bas["levels"]),
         bas["levels"] <= mx)
    if bas["levels"] and bas["polygon"]:
        from shapely.ops import unary_union
        bp = Polygon(bas["polygon"])
        if rs.const("basement.within_open_spaces"):
            tt = max(towers, key=lambda q: q["H"])
            f, r, s_ = rs.setbacks(benv(tt))
            kk = {"front": f, "rear": r, "side": s_}
            cuts = [LineString([ed["a"], ed["b"]]).buffer(kk[ed["kind"]]) for ed in site["edges"]]
            intr = bp.intersection(unary_union(cuts)).area
            _row(rows, "Site", "Basement outside exterior open spaces", rs.ref("basement.within_open_spaces"),
                 "0 m2 inside open spaces", f"{intr:.2f} m2", intr <= 1e-3)
        else:
            fb, sb = rs.basement_setbacks(se, int(bas["levels"]))
            dmin = min([bp.distance(LineString([ed["a"], ed["b"]])) for ed in site["edges"] if ed["kind"] != "front"]
                       or [math.inf])
            _row(rows, "Site", "Basement distance from boundary", rs.ref("basement.setback"),
                 f">= {sb:.2f} m ({bas['levels']} level{'s' if bas['levels'] != 1 else ''})", f"{dmin:.2f} m",
                 dmin + TOL >= sb)
            dfr = min([bp.distance(LineString([ed["a"], ed["b"]])) for ed in site["edges"] if ed["kind"] == "front"]
                      or [math.inf])
            _row(rows, "Site", "Basement distance from road-side boundary",
                 rs.ref("basement.setback_front") or rs.ref("basement.setback"), f">= {fb:.2f} m", f"{dfr:.2f} m",
                 dfr + TOL >= fb)
    g = float(rs.q("green.fraction", se) or 0.0)
    _row(rows, "Site", "Green / recreational open space", rs.ref("green.fraction"),
         f">= {g * 100:.1f}% ({g * A:.0f} m2)", f"{model['green_area'] / A * 100:.2f}% ({model['green_area']:.0f} m2)",
         model["green_area"] + TOL >= g * A)
    # ---- per tower fire / exits / lifts / refuge / heights
    juris = env0.get("juris", "")
    for t in towers:
        p = plates[t["plate"]]
        uses = {fl["use"] for fl in t["floors"]} - {"stilt", "fire_check"}
        for u_ in sorted(uses):
            e = benv(t, use=u_)
            need, sw = rs.stairs(e)
            n = p.stairs_count(u_ == "commercial")
            _row(rows, t["id"], f"Number of staircases ({u_}, H={t['H']:.1f} m)", rs.ref("stairs.count"),
                 f">= {need}", str(n), n >= need)
            _row(rows, t["id"], f"Stair flight width ({u_})", rs.ref("stairs.width"), f">= {sw:.2f} m",
                 f"{p.flight:.2f} m", p.flight + TOL >= sw)
            cw = float(rs.q("corridor.width", rs.env(env0, use=u_, H=t["H"])) or 0.0)
            if u_ == "residential":
                _row(rows, t["id"], "Corridor width", rs.ref("corridor.width"), f">= {cw:.2f} m", f"{p.c:.2f} m",
                     p.c + TOL >= cw)
            T = float(rs.q("travel.max", rs.env(env0, use=u_, H=t["H"])) or float("inf"))
            if u_ == "residential":
                tr = travel_residential(p, rs)
                _row(rows, t["id"], f"Travel distance, residential (from {rs.const('travel.from')})",
                     rs.ref("travel.max"), f"<= {T:.1f} m", f"{tr:.2f} m", tr <= T + TOL)
                de, es = exits_residential(p)
                lim = rs.q("dead_end.max", rs.env(env0, use=u_, H=t["H"]))
                if lim is not None:
                    _row(rows, t["id"], "Dead-end corridor to nearest exit", rs.ref("dead_end.max"),
                         f"<= {float(lim):.2f} m", f"{de:.2f} m", de <= float(lim) + TOL)
                lim = rs.q("exit_separation.max", rs.env(env0, use=u_, H=t["H"]))
                if lim is not None and p.n_st >= 2:
                    _row(rows, t["id"], "Distance between two exits", rs.ref("exit_separation.max"),
                         f"<= {float(lim):.2f} m", f"{es:.2f} m", es <= float(lim) + TOL)
            else:
                tc = travel_commercial(p)
                _row(rows, t["id"], "Travel distance, commercial (farthest point)", rs.ref("travel.max"),
                     f"<= {T:.1f} m", f"{tc:.2f} m", tc <= T + TOL)
                lim = rs.q("exit_separation.max", rs.env(env0, use=u_, H=t["H"]))
                if lim is not None and p.stairs_count(True) >= 2:
                    es = exits_commercial(p)
                    _row(rows, t["id"], "Distance between exits (commercial)", rs.ref("exit_separation.max"),
                         f"<= {float(lim):.2f} m", f"{es:.2f} m", es <= float(lim) + TOL)
            if rs.q("lift.required", e):
                lm = int(rs.q("lift.min", e) or 1)
                _row(rows, t["id"], f"Lifts ({u_})", rs.ref("lift.required"), f">= {lm}", str(p.lifts), p.lifts >= lm)
            if rs.q("fire_lift.required", e):
                from .massing import fire_lifts_needed
                nf = fire_lifts_needed(rs, p.area)
                _row(rows, t["id"], "Fire lifts", rs.ref("fire_lift.area_per_lift") or rs.ref("fire_lift.required"),
                     f">= {nf} (floor {p.area:.0f} m2)", f"{p.lifts} lift(s) built to fire-lift standard", p.lifts >= nf)
            rpf = rs.q("stairs.risers_per_flight_max", e)
            if rpf is not None:
                fh = model["brief"]["floor_height_com"] if u_ == "commercial" else fh_res
                k_ = p.risers_per_flight(fh)
                _row(rows, t["id"], f"Risers per flight ({u_}, storey {fh:.2f} m)", rs.ref("stairs.risers_per_flight_max"),
                     f"<= {int(rpf)}", f"{k_} (riser {fh / (2 * k_):.3f} m)", k_ <= int(rpf))
        if rs.const("stairs.on_external_face"):
            E_ = 1e-6
            ext = any(y < E_ or abs(y + h - p.Dp) < E_ or x < E_ or abs(x + w - p.L) < E_
                      for x, y, w, h in p.core["stair"])
            _row(rows, t["id"], "A staircase on the external face", rs.ref("stairs.on_external_face"), "yes",
                 "yes" if ext else "no", ext)
        upl = rs.const("lift.units_per_lift")
        n_units = sum(len(p.units) for fl in t["floors"] if fl["use"] == "residential")
        if upl and n_units:
            capu = p.lifts * int(upl)
            _row(rows, t["id"], "Lift capacity (flats)", rs.ref("lift.units_per_lift"), f"<= {capu}", str(n_units),
                 n_units <= capu)
        apl = rs.const("lift.area_per_lift")
        com_area = sum(floor_far[(t["id"], fl["level"])] for fl in t["floors"] if fl["use"] == "commercial")
        if apl and com_area:
            capa = p.lifts * float(apl)
            _row(rows, t["id"], "Lift capacity (commercial area)", rs.ref("lift.area_per_lift"), f"<= {capa:.0f} m2",
                 f"{com_area:.0f} m2", com_area <= capa + TOL)
        if rs.q("refuge.required", benv(t)):
            r_from = float(rs.const("refuge.from_height"))
            eh = rs.const("refuge.every_height")
            every = f"every {float(eh):g} m" if eh else f"every {int(rs.const('refuge.every_floors'))} floors"
            cand = [fl for fl in t["floors"] if fl["use"] == "residential"] or \
                   [fl for fl in t["floors"] if fl["use"] not in ("stilt", "fire_check")]
            idx = rs.interval_floors([fl["z"] for fl in cand], "refuge") or ([len(cand) - 1] if cand else [])
            need = [cand[k]["level"] for k in idx]
            have = [fl["level"] for fl in t["floors"] if fl["refuge"]]
            _row(rows, t["id"], f"Refuge floors (first at or above {r_from:g} m, {every})", rs.ref("refuge.required"),
                 "levels " + ", ".join(f"L{v}" for v in need), "levels " + (", ".join(f"L{v}" for v in have) or "none"),
                 set(need) <= set(have))
            ra_need = float(t.get("refuge_area", 0.0))
            for fl in t["floors"]:
                if fl["refuge"]:
                    els = floor_elements(p, fl["use"], t["refuge_unit"], True, ra_need)
                    ra = sum(w * h for kind, _, (x, y, w, h), _ in els if kind == "refuge")
                    _row(rows, t["id"], f"Refuge area, level {fl['level']}",
                         rs.ref("refuge.area") or rs.ref("refuge.area_fraction"),
                         f">= {ra_need:.1f} m2", f"{ra:.1f} m2", ra + TOL >= ra_need)
        if rs.const("fire_check.from_height") is not None:
            upper = [fl for fl in t["floors"] if fl["use"] != "stilt"]
            need = [upper[k]["level"] for k in rs.interval_floors([fl["z"] for fl in upper], "fire_check")]
            have = [fl["level"] for fl in t["floors"] if fl["use"] == "fire_check"]
            if need or have:
                _row(rows, t["id"], "Fire-check floors (whole floor open and empty)", rs.ref("fire_check.from_height"),
                     "levels " + ", ".join(f"L{v}" for v in need), "levels " + (", ".join(f"L{v}" for v in have) or "none"),
                     set(need) <= set(have))
        mh = rs.room("rooms.min_clear_height")
        for u_, fh in (("residential", model["brief"]["floor_height_res"]),
                       ("commercial", model["brief"]["floor_height_com"])):
            if u_ in uses and mh:
                clear = fh - 0.15
                _row(rows, t["id"], f"Clear floor height ({u_})", rs.ref("rooms.min_clear_height"), f">= {mh:.2f} m",
                     f"{clear:.2f} m", clear + TOL >= mh)
    seen = set()
    for t in towers:
        for u in plates[t["plate"]].units:
            mod = u.module
            key = (mod.utype, mod.variant, mod.W, mod.D)
            if key not in seen:
                seen.add(key)
                rows.extend(check_unit(mod, rs, env0))
                if incl > 0 and plates[t["plate"]].inclusive:
                    lo, hi = rs.const("inclusionary.unit_area_min"), rs.const("inclusionary.unit_area_max")
                    lo = float(lo) if lo is not None else 0.0
                    hi = float(hi) if hi is not None else math.inf
                    _row(rows, f"{mod.utype} ({mod.variant})", "Inclusionary flat size", rs.ref("inclusionary.unit_area_min"),
                         f"{lo:g}-{hi:g} m2 carpet", f"{mod.carpet:.2f} m2", lo - TOL <= mod.carpet <= hi + TOL)
    rows.extend(check_custom(model, plates, rs, env0, agg))
    model["agg"] = {k: v for k, v in agg.items() if k != "units_by_type"} | {"units_by_type": dict(agg["units_by_type"])}
    return rows


def check_custom(model: dict, plates: Dict[str, Plate], rs: RuleSet, env0: dict, agg: dict) -> List[dict]:
    """Open-form rules (custom.py), evaluated on measurements of the final model."""
    from . import custom as C
    rows: List[dict] = []
    crs = C.rules_of(rs)
    if not crs:
        return rows
    towers = model["towers"]

    def emit(r, scope, env, shown):
        app, okv = C.holds(r, env)
        if app:
            _row(rows, scope, "Custom: " + (r.label or r.id), r.clause or r.id, r.require, shown(env), okv)
    for r in crs:
        if r.scope == "site":
            emit(r, "Site", C.site_vars(model, plates, env0, agg),
                 lambda e: ", ".join(f"{k}={e[k]:.2f}" if isinstance(e[k], float) else f"{k}={e[k]}"
                                     for k in sorted(C.names(r.require)) if k in e and not callable(e[k]))[:160])
        elif r.scope == "tower":
            for t in towers:
                emit(r, t["id"], C.tower_vars(model, t, plates[t["plate"]], env0),
                     lambda e: ", ".join(f"{k}={e[k]:.2f}" if isinstance(e[k], float) else f"{k}={e[k]}"
                                         for k in sorted(C.names(r.require)) if k in e)[:160])
        elif r.scope == "pair":
            for i in range(len(towers)):
                for j in range(i + 1, len(towers)):
                    a, b = towers[i], towers[j]
                    d = Polygon(a["footprint"]).distance(Polygon(b["footprint"]))
                    emit(r, f"{a['id']}-{b['id']}", C.pair_vars(env0, a, b, d),
                         lambda e: f"Ha={e['Ha']:.1f}, Hb={e['Hb']:.1f}, dist={e['dist']:.2f}")
        elif r.scope == "unit":
            seen = set()
            for t in towers:
                for u in plates[t["plate"]].units:
                    mod = u.module
                    key = (mod.utype, mod.variant, mod.W, mod.D)
                    if key in seen:
                        continue
                    seen.add(key)
                    emit(r, f"{mod.utype} ({mod.variant})", C.unit_vars(mod, env0),
                         lambda e: ", ".join(f"{k}={e[k]:.2f}" if isinstance(e[k], float) else f"{k}={e[k]}"
                                             for k in sorted(C.names(r.require)) if k in e)[:160])
    return rows


def check_unit(mod, rs: RuleSet, env0: dict | None = None) -> List[dict]:
    rows: List[dict] = []
    scope = f"{mod.utype} ({mod.variant}, {mod.W:.1f}x{mod.D:.1f})"
    unit = box(0, 0, mod.W, mod.D)
    polys = [box(r.x, r.y, r.x + r.w, r.y + r.h) for r in mod.rooms]
    inside = all(unit.buffer(1e-6).contains(q) for q in polys)
    overlap = sum(polys[i].intersection(polys[j]).area for i in range(len(polys)) for j in range(i + 1, len(polys)))
    tiled = abs(sum(q.area for q in polys) - unit.area) < 1e-3 and overlap < 1e-6
    _row(rows, scope, "Rooms tile unit (no overlap, no gap)", "", "exact", f"overlap {overlap:.3f} m2", inside and tiled)
    fac = {"single": ["front"], "cornerL": ["front", "left"], "cornerR": ["front", "right"]}[mod.variant]
    bal = [r for r in mod.rooms if r.cls == "balcony"]
    R = lambda k: rs.room(k, A=mod.carpet, site_env=env0)  # minima for this flat's size
    ha, hw = R("rooms.habitable_area"), R("rooms.habitable_width")
    a2 = R("rooms.habitable2_area") if R("rooms.habitable2_area") is not None else ha
    w2 = R("rooms.habitable2_width") if R("rooms.habitable2_width") is not None else hw
    hab = [r for r in mod.rooms if r.cls in ("bed", "living")]
    if ha is not None:
        prim = [r for r in hab if r.area + TOL >= ha and min(r.w, r.h) + TOL >= (hw or 0)]
        _row(rows, scope, "At least one habitable room of main size", rs.ref("rooms.habitable_area"),
             f">= {ha:.2f} m2, width >= {hw or 0:.2f} m", f"{len(prim)} room(s)", bool(prim))
    mins = {"kitchen": (R("rooms.kitchen_area"), R("rooms.kitchen_width")),
            "toilet": (R("rooms.bath_area"), R("rooms.bath_width"))}
    dmax = R("rooms.max_depth_from_window")
    for r in mod.rooms:
        if r.cls in ("bed", "living") and a2 is not None:
            _row(rows, scope, f"{r.name} size", rs.ref("rooms.habitable2_area"), f">= {a2:.2f} m2, width >= {w2 or 0:.2f} m",
                 f"{r.area:.2f} m2, {min(r.w, r.h):.2f} m", r.area + TOL >= a2 and min(r.w, r.h) + TOL >= (w2 or 0))
        elif r.cls in mins and mins[r.cls][0] is not None:
            a_min, w_min = mins[r.cls]
            _row(rows, scope, f"{r.name} size", rs.ref("rooms." + ("kitchen_area" if r.cls == "kitchen" else "bath_area")),
                 f">= {a_min:.2f} m2, width >= {w_min or 0:.2f} m", f"{r.area:.2f} m2, {min(r.w, r.h):.2f} m",
                 r.area + TOL >= a_min and min(r.w, r.h) + TOL >= (w_min or 0))
        if r.cls in ("bed", "living"):
            sides = []
            if "front" in fac and r.y < TOL:
                sides.append(r.h)
            if "left" in fac and r.x < TOL:
                sides.append(r.w)
            if "right" in fac and abs(r.x + r.w - mod.W) < TOL:
                sides.append(r.w)
            via = [b for b in bal if abs(b.y + b.h - r.y) < TOL and b.y < TOL and
                   min(b.x + b.w, r.x + r.w) - max(b.x, r.x) > 0.9]
            if via:
                sides.append(r.h)
            _row(rows, scope, f"{r.name} light & ventilation", "", "on external facade (or via balcony)",
                 "facade" if sides and not via else ("via balcony" if via else "none"), bool(sides))
            if dmax and sides:
                _row(rows, scope, f"{r.name} depth from window", rs.ref("rooms.max_depth_from_window"),
                     f"<= {dmax:.2f} m", f"{min(sides):.2f} m", min(sides) <= dmax + TOL)
    return rows
