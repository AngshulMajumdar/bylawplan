"""Level B: floor plates. A plate is a cluster block: left wing | core | right wing,
each wing two rows of units on a double-loaded corridor, the core spanning the
full depth (stairs at both ends, lifts on the lobby, fire passage). Fire rules
(stair count, widths, travel distance) are enforced by construction and
recomputed by the checker. Commercial floors reuse the same outline."""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .brief import Brief
from .rules import RuleSet
from .unit_solver import UnitModule, solve_unit

LIFT_W, LIFT_D = 2.1, 2.3
INCL_TYPE = "1RK"


@dataclass
class UnitPlace:
    module: UnitModule
    x0: float
    row: str  # A (top, facade at y=Dp) | B (bottom, facade at y=0)
    door: Tuple[float, float]

    def rooms(self, Dp: float):
        out = []
        for r in self.module.rooms:
            if self.row == "B":
                out.append((r.name, r.cls, self.x0 + r.x, r.y, r.w, r.h))
            else:
                out.append((r.name, r.cls, self.x0 + r.x, Dp - (r.y + r.h), r.w, r.h))
        return out

    def rect(self, Dp: float):
        y = 0.0 if self.row == "B" else Dp - self.module.D
        return (self.x0, y, self.module.W, self.module.D)


@dataclass
class Plate:
    pid: str
    kind: str  # residential | commercial
    L: float
    Dp: float
    D: float
    c: float
    XL: float  # core x start
    wc: float
    w_sb: float
    l_sb: float
    lifts: int
    n_st: int
    end_stairs: bool = False
    stair_b_corr: bool = False  # second core stair opens directly on the corridor (else via fire passage)
    riser_max: float = 0.175  # riser limit the stair was designed for
    units: List[UnitPlace] = field(default_factory=list)
    core: Dict[str, List[Tuple[float, float, float, float]]] = field(default_factory=dict)
    metrics: Dict[str, float] = field(default_factory=dict)

    @property
    def area(self) -> float:
        return self.L * self.Dp

    def stair_doors(self, end: bool = True):
        """(x, y, kind) kind = core | end."""
        xp = self.XL + self.w_sb / 2
        doors = [(xp, self.Dp - self.l_sb, "core")]
        if self.n_st >= 2:
            doors.append((xp, self.D if self.stair_b_corr else self.l_sb, "core"))
        if self.end_stairs and end:
            yc = self.D + self.c / 2
            doors += [(self.l_sb, yc, "end"), (self.L - self.l_sb, yc, "end")]
        return doors

    @property
    def flight(self) -> float:
        return (self.w_sb - 0.25) / 2

    def stairs_count(self, commercial: bool) -> int:
        return self.n_st + (2 if (self.end_stairs and commercial) else 0)

    def risers_per_flight(self, f2f: float) -> int:
        """Two flights per storey (dog-leg)."""
        return math.ceil(math.ceil(f2f / self.riser_max - 1e-9) / 2)

    @property
    def inclusive(self) -> bool:
        """All flats on this plate are inclusionary (small) flats."""
        return bool(self.units) and all(u.module.utype == INCL_TYPE for u in self.units)

    def units_by_type(self) -> Dict[str, int]:
        d: Dict[str, int] = {}
        for u in self.units:
            d[u.module.utype] = d.get(u.module.utype, 0) + 1
        return d


def stair_dims(width: float, f2f: float, riser_max: float, tread: float) -> Tuple[float, float]:
    r = math.ceil(f2f / riser_max - 1e-9)
    per = math.ceil(r / 2)
    going = (per - 1) * tread
    return 2 * width + 0.25, going + 2 * width + 0.3


def _core(p: Plate):
    """Core geometry in plate coords."""
    XL, wc, Dp, D, c = p.XL, p.wc, p.Dp, p.D, p.c
    col1 = (XL, XL + p.w_sb)
    col2 = (XL + p.w_sb, XL + wc)
    core = {"stair": [], "lift": [], "lobby": [], "passage": [], "services": []}
    core["stair"].append((col1[0], Dp - p.l_sb, p.w_sb, p.l_sb))  # on the external face
    if p.n_st >= 2 and p.stair_b_corr:
        core["stair"].append((col1[0], D - p.l_sb, p.w_sb, p.l_sb))
        if D - p.l_sb > 1e-6:
            core["services"].append((col1[0], 0.0, p.w_sb, D - p.l_sb))
    elif p.n_st >= 2:
        core["stair"].append((col1[0], 0.0, p.w_sb, p.l_sb))
        core["passage"].append((col1[0], p.l_sb, p.w_sb, D - p.l_sb))
    else:
        core["services"].append((col1[0], 0.0, p.w_sb, D))
    core["passage"].append((col1[0], D + c, p.w_sb, Dp - p.l_sb - (D + c)))
    core["lobby"].append((XL, D, wc, c))
    nb = math.ceil(p.lifts / 2)
    bw = col2[1] - col2[0]
    for i in range(p.lifts):
        bank = i % 2
        j = i // 2
        x = col2[0] + j * LIFT_W
        y = D - LIFT_D if bank == 0 else D + c
        core["lift"].append((x, y, LIFT_W, LIFT_D))
    # services: remainder of column 2
    core["services"].append((col2[0], 0.0, bw, D - LIFT_D))
    core["services"].append((col2[0], D + c + LIFT_D, bw, Dp - (D + c + LIFT_D)))
    if nb * LIFT_W < bw - 1e-6:
        core["services"].append((col2[0] + nb * LIFT_W, D - LIFT_D, bw - nb * LIFT_W, LIFT_D))
        core["services"].append((col2[0] + nb * LIFT_W, D + c, bw - nb * LIFT_W, LIFT_D))
    if p.lifts % 2 == 1:  # odd: one slot in bank 1 empty
        core["services"].append((col2[0] + (nb - 1) * LIFT_W, D + c, LIFT_W, LIFT_D))
    core["end_stair"] = []
    if p.end_stairs:  # serve commercial floors only (terminate below residential floors)
        yc = D + c / 2
        core["end_stair"].append((0.0, yc - p.w_sb / 2, p.l_sb, p.w_sb))
        core["end_stair"].append((p.L - p.l_sb, yc - p.w_sb / 2, p.l_sb, p.w_sb))
    return core


def _travel_unit(p: Plate, u: UnitPlace, from_door: bool = True) -> float:
    dx = max(u.door[0] - u.x0, u.x0 + u.module.W - u.door[0])
    d_in = 0.0 if from_door else dx + u.module.D
    yc = p.D + p.c / 2
    xp = p.XL + p.w_sb / 2
    return d_in + p.c / 2 + min(abs(u.door[0] - xp) + abs(yc - sy) for sx, sy, k in p.stair_doors(end=False))


def dead_end_residential(p: Plate) -> float:
    """Distance from each corridor dead end to the nearest exit (stair door), Manhattan along the route."""
    yc = p.D + p.c / 2
    xp = p.XL + p.w_sb / 2
    best = 0.0
    for x_end, has in ((0.0, p.XL > 0), (p.L, p.L - p.XL - p.wc > 0)):
        if not has:
            continue
        best = max(best, min(abs(x_end - xp) + abs(yc - sy) for _, sy, k in p.stair_doors(end=False)))
    return best


def exit_separation(p: Plate, commercial: bool) -> float:
    """Max over exits of the route distance to the nearest other exit (0 if a single exit)."""
    doors = p.stair_doors(end=commercial)
    if len(doors) < 2:
        return 0.0
    yc = p.D + p.c / 2
    xp = p.XL + p.w_sb / 2

    def route(a, b):
        (xa, ya, ka), (xb, yb, kb) = a, b
        if ka == kb == "core":
            return abs(ya - yb)
        if ka == "end" and kb == "end":
            return abs(xa - xb) + 2 * abs(ya - yc)
        if ka == "end":
            a, b = b, a
        (xa, ya, _), (xb, yb, _) = a, b  # a core, b end
        return abs(ya - yc) + abs(xp - xb) + abs(yb - yc)
    return max(min(route(a, b) for b in doors if b is not a) for a in doors)


def travel_commercial(p: Plate) -> float:
    """Max over open-plan wing corners of the Manhattan route to the nearest stair door."""
    yc = p.D + p.c / 2
    xp = p.XL + p.w_sb / 2
    best = 0.0
    for wing_x, edge in ((0.0, p.XL), (p.L, p.XL + p.wc)):
        if abs(wing_x - edge) < 1e-6:
            continue
        for y in (0.0, p.Dp):
            ds = []
            for sx, sy, k in p.stair_doors():
                if k == "core":
                    ds.append(abs(wing_x - edge) + abs(y - yc) + abs(edge - xp) + abs(yc - sy))
                else:
                    ds.append(abs(wing_x - sx) + abs(y - sy))
            best = max(best, min(ds))
    return best


def commercial_layout(p: Plate):
    """Open bays + toilets for commercial floors (same outline)."""
    els = []
    tw, td = 3.6, 4.2
    if p.XL > 0:
        els.append(("toilet", (p.XL - tw, p.D + p.c, tw, td)))
        els.append(("bay", (0.0, 0.0, p.XL, p.Dp)))
    R0 = p.XL + p.wc
    if p.L - R0 > 0:
        els.append(("toilet", (R0, p.D + p.c, tw, td)))
        els.append(("bay", (R0, 0.0, p.L - R0, p.Dp)))
    return els


def _far_exempt(p: Plate, rs: RuleSet, balcony_area: float, commercial: bool = False) -> float:
    ex = 0.0
    if rs.const("exempt.stairs"):
        ex += sum(w * h for _, _, w, h in p.core["stair"])
        if commercial:
            ex += sum(w * h for _, _, w, h in p.core["end_stair"])
    if rs.const("exempt.lifts"):
        ex += sum(w * h for _, _, w, h in p.core["lift"])
    ex += min(float(rs.const("exempt.lift_lobby_max") or 0.0), sum(w * h for _, _, w, h in p.core["lobby"]))
    ex += balcony_area
    return ex


def build_plate(pid: str, left: List[UnitModule], right: List[UnitModule], D: float, c: float,
                w_sb: float, l_sb: float, lifts: int, n_st: int, rs: RuleSet, kind="residential",
                wings: Tuple[float, float] = (0, 0), end_stairs: bool = False, stair_b_corr: bool = False) -> Plate:
    nb = math.ceil(lifts / 2)
    wc = round(w_sb + max(nb * LIFT_W, 2.1), 3)
    if kind == "residential":
        XL = round(sum(m.W for m in left), 3)
        XR = round(sum(m.W for m in right), 3)
    else:
        XL, XR = wings
    Dp = round(2 * D + c, 3)
    L = round(XL + wc + XR, 3)
    p = Plate(pid, kind, L, Dp, D, c, XL, wc, w_sb, l_sb, lifts, n_st, end_stairs, stair_b_corr)
    p.core = _core(p)
    if kind == "residential":
        x = 0.0
        for m in left:  # outer -> inner
            for row in ("B", "A"):
                dy = D if row == "B" else D + c
                p.units.append(UnitPlace(m, x, row, (round(x + m.entry[0], 3), dy)))
            x += m.W
        x = XL + wc
        for m in reversed(right):  # inner -> outer stored outer last
            for row in ("B", "A"):
                dy = D if row == "B" else D + c
                p.units.append(UnitPlace(m, x, row, (round(x + m.entry[0], 3), dy)))
            x += m.W
    # metrics
    bd = max(0.0, float(rs.const("exempt.balcony_max_depth") or 0.0))
    bal = 0.0
    carpet = 0.0
    ecs = 0.0
    for u in p.units:
        for r in u.module.rooms:
            if r.cls == "balcony" and r.h <= bd + 1e-6:
                bal += r.area
        carpet += u.module.carpet
    p.metrics = {
        "far_res": round(p.area - _far_exempt(p, rs, bal), 2),
        "far_com": round(p.area - _far_exempt(p, rs, 0.0, True), 2),
        "carpet_res": round(carpet, 2),
        "units": len(p.units),
        "ecs_floor": round(ecs, 3),
        "travel_res": round(max((_travel_unit(p, u, rs.const("travel.from") == "unit_door") for u in p.units),
                                default=0.0), 2),
        "travel_com": round(travel_commercial(p), 2),
        "dead_end_res": round(dead_end_residential(p), 2) if p.units else 0.0,
        "exit_sep_res": round(exit_separation(p, False), 2),
        "exit_sep_com": round(exit_separation(p, True), 2),
        "efficiency": round(carpet / p.area, 3) if p.units else 0.0,
    }
    return p


def unit_modules(brief: Brief, rs: RuleSet, D: float, progress=None, env0: Optional[dict] = None,
                 types: Optional[Dict[str, float]] = None, carpet_range=None) -> Dict[str, Dict[str, UnitModule]]:
    bm = float(rs.const("exempt.balcony_max_depth") or 0.0)
    bd = bm if bm > 0 else 1.2
    out: Dict[str, Dict[str, UnitModule]] = {}
    types = types or {ut: brief.unit_areas.get(ut, 70.0) for ut in brief.unit_mix}
    from .custom import rules_of
    unit_rules = [r for r in rules_of(rs) if r.scope == "unit"]
    for ut, a in types.items():
        for v in ("single", "cornerL"):
            if progress:
                progress(f"Unit layout {ut} ({v}, depth {D:.1f} m)")
            m = solve_unit(ut, D, v, a, rs, bd, env=env0, carpet_range=carpet_range)
            if m and unit_rules:  # custom flat rules: build only from complying flats
                from .custom import holds, unit_vars
                if not all(holds(r, unit_vars(m, env0 or {}))[1] for r in unit_rules):
                    m = None
            if m:
                out.setdefault(ut, {})[v] = m
        if "cornerL" in out.get(ut, {}):
            out[ut]["cornerR"] = out[ut]["cornerL"].mirrored()
    return out


def _ok(p: Plate, rs: RuleSet, bt: str, juris: str = "") -> bool:
    m = p.metrics

    def lim(key, use):
        v = rs.q(key, rs.env(use=use, H=0.0, juris=juris))
        return math.inf if v is None else float(v)
    if p.units:
        if m["travel_res"] > lim("travel.max", "residential") + 1e-9:
            return False
        if m["dead_end_res"] > lim("dead_end.max", "residential") + 1e-9:
            return False
        if p.n_st >= 2 and m["exit_sep_res"] > lim("exit_separation.max", "residential") + 1e-9:
            return False
    if bt != "residential":
        if m["travel_com"] > lim("travel.max", "commercial") + 1e-9:
            return False
        if p.stairs_count(True) >= 2 and m["exit_sep_com"] > lim("exit_separation.max", "commercial") + 1e-9:
            return False
    return True


def stair_requirements(rs: RuleSet, uses: List[str], env0: dict, hmax: float, P: float) -> Tuple[List[float], float, float, float]:
    """Flight widths worth building for, corridor width, riser max, tread min over the heights the site allows."""
    widths, corr = set(), 0.0
    H = 3.0
    while H <= hmax + 1e-6:
        for u in uses:
            for fa in (300.0, 600.0, 900.0, 1500.0):
                e = rs.building_env(env0, H=H, P=P, n=int(H // 3), floor_area=fa, units_floor=4, use=u)
                widths.add(round(float(rs.q("stairs.width", e)), 3))
            corr = max(corr, float(rs.q("corridor.width", rs.env(env0, use=u, H=H)) or 0.0))
        H += 3.0
    riser = min(float(rs.q("stairs.riser_max", rs.env(env0, use=u, H=hmax))) for u in uses)
    tread = max(float(rs.q("stairs.tread_min", rs.env(env0, use=u, H=hmax))) for u in uses)
    ws = sorted(widths)
    return ([ws[0], ws[-1]] if len(ws) > 1 else ws), corr, riser, tread


def library(brief: Brief, rs: RuleSet, progress=None, max_bases: int = 6, hmax: float = 60.0,
            env0: Optional[dict] = None) -> List[Plate]:
    bt = brief.building_type
    env0 = env0 or {"juris": brief.jurisdiction, "road": 18.0, "plot_area": 10000.0}
    f2f = max(brief.floor_height_res, brief.floor_height_com if bt != "residential" else 0)
    uses = ["residential"] if bt == "residential" else (["commercial"] if bt == "commercial" else ["residential", "commercial"])
    P = brief.floor_height_res if (brief.stilt_parking and bt == "residential") else 0.0
    widths, c, riser, tread = stair_requirements(rs, uses, env0, hmax, P)
    stairs = [stair_dims(w, f2f, riser, tread) for w in widths]
    w_sb, l_sb = stairs[-1]
    juris = brief.jurisdiction
    plates: List[Plate] = []
    core_variants = [(1, 1, False), (2, 2, False), (2, 2, True), (3, 2, True), (4, 2, True), (3, 2, False)]
    if bt == "commercial":
        n = 0
        for_riser = riser
        for Dp in (18.0, 21.0, 24.0):
            D = (Dp - c) / 2
            for wing in (9.0, 15.0, 21.0, 27.0, 33.0):
                for lifts, n_st, sbc in core_variants:
                    for es in (False, True):
                        if es and (wing < 12 or n_st < 2):
                            continue
                        p = build_plate(f"C{n}", [], [], D, c, w_sb, l_sb, lifts, n_st, rs, "commercial",
                                        (wing, wing), es, sbc)
                        if _ok(p, rs, bt, juris):
                            p.riser_max = for_riser
                            plates.append(p)
                            n += 1
                            break
        if len(plates) > 24:
            plates.sort(key=lambda q: q.area)
            step = len(plates) / 24
            plates = [plates[int(i * step)] for i in range(24)]
        return plates
    types = list(brief.unit_mix)
    bases = []
    small = min((brief.unit_areas.get(t, 70.0) for t in types), default=70.0) < 55.0
    depths = ((6.0, 7.2, 8.4) if small else ()) + (9.6, 11.1, 12.6, 14.1)  # small flats need shallow plates
    for D in depths:
        mods = unit_modules(brief, rs, D, progress, env0)
        corner_ok = sorted([t for t in types if t in mods and "cornerL" in mods[t]], reverse=True)
        single_ok = sorted([t for t in types if t in mods and "single" in mods[t]], reverse=True)
        if not corner_ok:
            continue
        seqs = []
        for t0 in corner_ok:  # outer position is a corner flat; inner positions single-facade flats
            seqs.append((t0,))
            for k in (1, 2):
                for combo in itertools.combinations_with_replacement(single_ok, k):
                    seqs.append((t0,) + combo)
        for sl, sr in itertools.product(seqs, seqs):
            if len(sr) > len(sl):
                continue
            left = [mods[t]["cornerL" if i == 0 else "single"] for i, t in enumerate(sl)]
            right = [mods[t]["cornerR" if i == 0 else "single"] for i, t in enumerate(sr)]
            found = None
            for sbc in (True, False):
                for es in (False, True):
                    p = build_plate("tmp", left, right, D, c, w_sb, l_sb, 2, 2, rs, end_stairs=es, stair_b_corr=sbc)
                    if _ok(p, rs, bt, juris):
                        found = (p, es, sbc)
                        break
                if found:
                    break
            if not found:
                continue
            p, es, sbc = found
            cnt = p.units_by_type()
            tot = sum(cnt.values())
            mixdev = sum(abs(cnt.get(t, 0) / tot - brief.unit_mix.get(t, 0)) for t in set(cnt) | set(brief.unit_mix))
            bases.append((p.metrics["efficiency"] - 0.25 * mixdev, tot, D, left, right, es))
    best: Dict[Tuple[int, float], tuple] = {}
    for b in bases:
        k = (b[1], b[2])
        if k not in best or b[0] > best[k][0]:
            best[k] = b
    chosen = sorted(best.values(), key=lambda b: -b[0])[:max_bases]
    n = 0
    for _, _, D, left, right, es in chosen:
        for lifts, n_st, sbc in core_variants:
            for (wsb, lsb) in stairs:
                p = build_plate(f"P{n}", left, right, D, c, wsb, lsb, lifts, n_st, rs, end_stairs=es,
                                stair_b_corr=sbc)
                if _ok(p, rs, bt, juris):
                    p.riser_max = riser
                    plates.append(p)
                    n += 1
    return plates


def inclusionary_library(brief: Brief, rs: RuleSet, env0: dict, progress=None, hmax: float = 60.0,
                         max_plates: int = 10) -> List[Plate]:
    """Plates of inclusionary (EWS/LIG) flats only, sized within the rule's carpet range.
    Returns [] when the rule set requires none."""
    if brief.building_type != "residential":
        return []
    lo, hi = rs.const("inclusionary.unit_area_min"), rs.const("inclusionary.unit_area_max")
    lo = float(lo) if lo is not None else 25.0
    hi = float(hi) if hi is not None else max(lo + 5.0, 35.0)
    tgt = round((lo + hi) / 2, 1)
    P = brief.floor_height_res if brief.stilt_parking else 0.0
    widths, c, riser, tread = stair_requirements(rs, ["residential"], env0, hmax, P)
    stairs = [stair_dims(w, brief.floor_height_res, riser, tread) for w in widths]
    plates: List[Plate] = []
    n = 0
    for D in (5.4, 6.0, 6.6, 7.2):
        mods = unit_modules(brief, rs, D, progress, env0, {INCL_TYPE: tgt}, (lo, hi)).get(INCL_TYPE, {})
        if "single" not in mods or "cornerL" not in mods:
            continue
        for k in (2, 3, 4):
            left = [mods["cornerL"]] + [mods["single"]] * (k - 1)
            right = [mods["cornerR"]] + [mods["single"]] * (k - 1)
            for lifts, n_st, sbc in [(1, 1, False), (2, 2, True), (2, 2, False), (3, 2, True)]:
                for (wsb, lsb) in stairs:  # one plate per stair width the heights on this site need
                    for es in (False, True):
                        p = build_plate(f"E{n}", left, right, D, c, wsb, lsb, lifts, n_st, rs, end_stairs=es,
                                        stair_b_corr=sbc)
                        if _ok(p, rs, "residential", brief.jurisdiction):
                            p.riser_max = riser
                            plates.append(p)
                            n += 1
                            break
    plates.sort(key=lambda q: -q.metrics["efficiency"])
    # keep a spread of sizes
    seen, out = set(), []
    for p in plates:
        key = (len(p.units), p.lifts, p.n_st, round(p.flight, 2))
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out[:max_plates]
