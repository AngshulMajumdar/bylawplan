"""Level A: site massing by CP-SAT (integer unit 0.1 m, area unit 0.01 m2).

Rules are evaluated exactly for every candidate floor count n of a tower, so any rule value
(table, formula, cases) is supported without code changes. Per tower: plate (with rotation),
floor count (one-hot), position. Site constraints: setbacks, separation (element lookup on
both towers' floor counts), own open spaces, coverage and FAR as functions of the tallest
building, parking, green, stairs / lifts per plate and height. K diverse options by no-goods."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from ortools.sat.python import cp_model

from .brief import Brief
from .plate import Plate
from .rules import NotPermitted, RuleSet
from .site import DistanceField, Site

U = 10  # ints per metre
A_U = 100  # area ints per m2
FAMILIES = ["setbacks", "separation", "coverage", "far", "height", "parking", "open_space", "fire_lifts",
            "inclusionary", "custom"]
BIG = 10 ** 9
DESIGN_LIFT_UNITS = 60  # flats per lift when the bylaw does not regulate lifts (design default)
DESIGN_LIFT_AREA = 1500.0


def ci(v: float) -> int:
    return int(math.ceil(v * U - 1e-6))


def fi(v: float) -> int:
    return int(math.floor(v * U + 1e-6))


@dataclass
class Entry:
    plate: Plate
    rot: int
    w: int
    d: int


def fire_lifts_needed(rs: RuleSet, floor_area: float) -> int:
    apl = rs.const("fire_lift.area_per_lift")
    return max(1, int(math.ceil(floor_area / float(apl) - 1e-9))) if apl else 1


def site_env(site: Site, brief: Brief, rs: RuleSet, use: Optional[str] = None) -> dict:
    x0, y0, x1, y1 = site.bounds
    e = dict(road=site.road, plot_area=site.area, plot_width=x1 - x0, plot_depth=y1 - y0,
             use=use or brief.building_type, juris=brief.jurisdiction)
    for o in rs.options:
        e["opt_" + o.name] = bool(brief.options.get(o.name, o.default))
    return e


class Massing:
    def __init__(self, site: Site, rs: RuleSet, brief: Brief, plates: List[Plate]):
        self.site, self.rs, self.brief = site, rs, brief
        self.bt = brief.building_type
        self.env0 = site_env(site, brief, rs)
        self.entries: List[Entry] = []
        for p in plates:
            self.entries.append(Entry(p, 0, ci(p.L), ci(p.Dp)))
            if abs(p.L - p.Dp) > 0.5:
                self.entries.append(Entry(p, 1, ci(p.Dp), ci(p.L)))
        self.f_res, self.f_com = brief.floor_height_res, brief.floor_height_com
        self.stilt = 1 if (brief.stilt_parking and self.bt == "residential") else 0
        self.cf = brief.commercial_floors if self.bt == "mixed" else 0
        self.P = self.stilt * self.f_res
        typ_area = sorted(p.area for p in plates)[len(plates) // 2] if plates else 600.0
        cap_n = brief.max_floors_pref or 40  # design cap when the rules set no height limit
        self.df = DistanceField(site, 0.5)
        min_dim = min(min(e.w, e.d) for e in self.entries) / U if self.entries else 6.0
        # ---- per floor count tables
        self.ns: List[int] = []
        self.H: Dict[int, float] = {}
        self.os: Dict[int, Tuple[float, float, float]] = {}
        self.hr: Dict[int, bool] = {}
        self.cover_of: Dict[int, int] = {}
        self.covers: List[List[Tuple[int, int, int, int]]] = []
        cover_key: Dict[Tuple[int, int, int], int] = {}
        lo_n = self.cf + 1
        for n in range(lo_n, cap_n + 1):
            H = self.height(n)
            e = rs.building_env(self.env0, H=H, P=self.P, n=n, floor_area=typ_area)
            if not rs.height_ok(e):
                continue
            try:
                f, r, s = rs.setbacks(e)
            except NotPermitted:
                continue
            hr = bool(rs.q("high_rise", e))
            tp = float(rs.q("fire_tender_path", e) or 0.0) if hr else 0.0
            f, r, s = max(f, tp), max(r, tp), max(s, tp)
            key = (ci(f), ci(r), ci(s))
            if key not in cover_key:
                rects = self.df.cover(key[0] / U, key[1] / U, key[2] / U, min_dim=min_dim)
                cover_key[key] = len(self.covers)
                self.covers.append([(ci(x0), ci(y0), fi(x1), fi(y1)) for x0, y0, x1, y1 in rects])
            if not self.covers[cover_key[key]]:
                continue
            self.ns.append(n)
            self.H[n], self.os[n], self.hr[n] = H, (f, r, s), hr
            self.cover_of[n] = cover_key[key]
        self.nmax = max(self.ns) if self.ns else 0
        # setbacks that depend on the tallest building on the plot (Hmax): cover per (n, tallest m)
        self.coupled = False
        self.cover_pair: Dict[Tuple[int, int], int] = {}
        for n in self.ns:
            for m_ in self.ns:
                if m_ < n:
                    continue
                e = rs.building_env(self.env0, H=self.H[n], P=self.P, n=n, floor_area=typ_area, Hmax=self.H[m_])
                try:
                    f, r, s_ = rs.setbacks(e)
                except NotPermitted:
                    f, r, s_ = 1e4, 1e4, 1e4  # not permitted with a building this tall on the plot
                tp = float(rs.q("fire_tender_path", e) or 0.0) if self.hr[n] else 0.0
                key = (ci(max(f, tp)), ci(max(r, tp)), ci(max(s_, tp)))
                if m_ > n and key != tuple(ci(v) for v in self.os[n]):
                    self.coupled = True
                if key not in cover_key:
                    rects = self.df.cover(key[0] / U, key[1] / U, key[2] / U, min_dim=min_dim)
                    cover_key[key] = len(self.covers)
                    self.covers.append([(ci(x0), ci(y0), fi(x1), fi(y1)) for x0, y0, x1, y1 in rects])
                self.cover_pair[(n, m_)] = cover_key[key]
        # custom rules: static tower rules applied while generating, pair rules over heights/distance as a
        # minimum distance table, the rest verified after solving (see pipeline)
        from . import custom as C
        self.C = C
        crs = C.rules_of(rs)
        self.c_tower = [r for r in crs if r.scope == "tower" and C.is_static(r, self.env0)]
        self.c_pair = [r for r in crs if r.scope == "pair" and C.is_static(r, self.env0)
                       and not (C.names(r.require) | C.names(r.when)) & {"La", "Lb"}]
        self.c_site_lin = [(r, lin) for r in crs if r.scope == "site" for lin in [C.linearize(r, self.env0)] if lin]
        self.nogoods: List[tuple] = []
        self.focus: Dict[str, object] = {}  # design-space exploration: fixed tower count, height cap, density
        self.explored: List[List[int]] = []  # signatures of schemes already found by explore_solve
        self.rejected = 0
        self.lin_margin: Dict[str, float] = {r.id: 0.0 for r, _ in self.c_site_lin}
        # whole empty fire-check floors (count per floor count n)
        self.fc = {n: len(rs.interval_floors(self.levels(n), "fire_check")) for n in self.ns}
        # site-level rule values as functions of the tallest building
        self.far_n, self.cov_n = {}, {}
        for n in self.ns:
            se = dict(self.env0, Hmax=self.H[n], total_floor_area=0.0, n_buildings=1)
            if self.bt == "mixed":
                fr = rs.far(rs.env(se, use="residential"))
                fc = rs.far(rs.env(se, use="commercial"))
            else:
                fr = fc = rs.far(rs.env(se))
            mult = rs.gross_multiplier(rs.env(se))
            self.far_n[n] = (fr * mult, fc * mult)
            self.cov_n[n] = rs.coverage(rs.env(se))
        # inclusionary (EWS/LIG) floor area as a fraction of the permissible FAR area
        self.incl_n = {n: float(rs.q("inclusionary.fraction", rs.env(dict(self.env0, Hmax=self.H[n], total_floor_area=0.0,
                                                                            n_buildings=1))) or 0.0)
                       for n in self.ns}
        self.incl_extra = bool(rs.const("inclusionary.extra_far"))
        far_hi = max((max(v) for v in self.far_n.values() if math.isfinite(max(v))), default=10.0)
        self.green = 0.0
        for n in self.ns:
            se = dict(self.env0, Hmax=self.H[n], total_floor_area=far_hi * site.area, n_buildings=2)
            self.green = max(self.green, float(rs.q("green.fraction", rs.env(se)) or 0.0))
        # basement
        if rs.const("basement.within_open_spaces") and self.ns:
            f, r, s = self.os[self.nmax]
            bas = site.region({"front": f, "rear": r, "side": s})
        else:
            bas = None
        eb = float(rs.const("parking.ecs_area_basement"))
        self.bas_levels_max = int(rs.const("basement.max_levels") or 0)
        # basement footprint (and car spaces per level) for each number of levels: the distance from the boundary
        # may grow with the number of levels (e.g. +0.5 m per extra cellar, or half the basement depth)
        self.bas_ecs_l = {0: 0}
        benv = rs.env(self.env0, Hmax=self.H[self.nmax] if self.ns else 0.0, total_floor_area=0.0, n_buildings=1)
        for L in range(1, self.bas_levels_max + 1):
            if bas is not None:
                reg = bas
            else:
                fb, ob = rs.basement_setbacks(benv, L)
                reg = site.basement_region(ob, fb)
            self.bas_ecs_l[L] = int(reg.area * 0.85 // eb) if not reg.is_empty else 0
        self.bas_region = bas
        self.bas_ecs = self.bas_ecs_l.get(1, 0)
        # parking rates (upper bound over project sizes; the checker verifies exactly)
        self.park_rate = {}
        for e_ in self.entries:
            p = e_.plate
            if p.pid in self.park_rate:
                continue
            flats = [u.module.carpet for u in p.units]
            gross = [u.module.W * u.module.D for u in p.units]
            r_ = 0.0
            if flats:
                for k in (1, 3, 10, 30, 100, 300):
                    r_ = max(r_, rs.parking_residential(flats * k, self.env0, A_far=p.area * k, unit_gross=gross * k) / k)
            c_ = 0.0
            for A in (100.0, 500.0, 2000.0, 10000.0, 50000.0):
                c_ = max(c_, rs.parking_commercial(A, self.env0) / A)
            self.park_rate[p.pid] = (r_, c_ * p.metrics["far_com"])
        min_area = min((e.w * e.d) / (U * U) for e in self.entries) if self.entries else 400
        cov_any = [c for c in self.cov_n.values() if c is not None]
        gc = max(cov_any) if cov_any else 0.6
        self.N = max(1, min(8, int(gc * site.area // min_area)))
        if brief.towers_pref:
            self.N = max(1, min(8, max(brief.towers_pref, min(self.N, brief.towers_pref + 2))))
        frac = {"max_yield": 0.45, "balanced": 0.35, "low_density": 0.2}.get(brief.density, 0.3)
        self.nmin = max(lo_n, int(math.ceil(frac * min(self.nmax, 15)))) if self.ns else lo_n
        self.ns_use = [n for n in self.ns if n >= self.nmin] or self.ns

    def pair_min_dist(self, h1: float, h2: float) -> float:
        """Smallest distance satisfying the static custom pair rules (assumed monotone in distance)."""
        if not self.c_pair:
            return 0.0
        a, b = {"H": h1, "w": 0.0, "d": 0.0}, {"H": h2, "w": 0.0, "d": 0.0}

        def ok(d):
            return all(self.C.holds(r, self.C.pair_vars(self.env0, a, b, d))[1] for r in self.c_pair)
        if ok(0.0):
            return 0.0
        lo, hi = 0.0, 400.0
        if not ok(hi):
            return 10 ** 4  # never satisfiable: forbids the pair of floor counts
        while hi - lo > 0.05:
            mid = (lo + hi) / 2
            lo, hi = (lo, mid) if ok(mid) else (mid, hi)
        return hi

    def signature(self, s) -> tuple:
        V, E = self.V, self.entries
        act = []
        for i in range(self.N):
            if s.Value(V["a"][i]):
                j = next(j for j in range(len(E)) if s.Value(V["s"][i][j]))
                act.append((i, j, s.Value(V["n"][i])))
        return tuple(act), s.Value(self.nb)

    def levels(self, n: int) -> List[float]:
        """Floor levels (m) of the n floors above the stilt."""
        z = self.stilt * self.f_res
        out = []
        for f in range(n):
            out.append(round(z, 3))
            com = self.bt == "commercial" or (self.bt == "mixed" and f < self.cf)
            z += self.f_com if com else self.f_res
        return out

    def height(self, n: int) -> float:
        if self.bt == "commercial":
            return round(n * self.f_com, 3)
        if self.bt == "mixed":
            return round(self.cf * self.f_com + (n - self.cf) * self.f_res, 3)
        return round(self.stilt * self.f_res + n * self.f_res, 3)

    # ------------------------------------------------------------------ model
    def build(self, diagnose: bool = False):
        rs, bt, site = self.rs, self.bt, self.site
        m = cp_model.CpModel()
        fam = {f: m.NewBoolVar(f"fam_{f}") for f in FAMILIES} if diagnose else {}

        def G(ct, f, *lits):
            enf = list(lits) + ([fam[f]] if diagnose else [])
            if enf:
                ct.OnlyEnforceIf(enf)
            return ct

        E, N, NS = self.entries, self.N, self.ns_use
        nmax = self.nmax
        bx0, by0, bx1, by1 = site.bounds
        Xmax, Ymax = ci(bx1) + 10, ci(by1) + 10
        V = {k: [] for k in ("a", "s", "z", "x", "y", "w", "d", "n", "nj", "mj", "H", "bins", "r", "re", "me")}
        sig = []
        hz = {k: m.NewBoolVar(f"hz{k}") for k in NS}  # one-hot floor count of the tallest building
        m.Add(sum(hz.values()) == 1)
        users = ["residential", "commercial"] if bt == "mixed" else [bt if bt != "mixed" else "commercial"]
        for i in range(N):
            a = m.NewBoolVar(f"a{i}")
            s = [m.NewBoolVar(f"s{i}_{j}") for j in range(len(E))]
            z = {n: m.NewBoolVar(f"z{i}_{n}") for n in NS}
            m.Add(sum(s) == a)
            m.Add(sum(z.values()) == a)
            x = m.NewIntVar(0, Xmax, f"x{i}")
            y = m.NewIntVar(0, Ymax, f"y{i}")
            m.Add(x <= Xmax * a)
            m.Add(y <= Ymax * a)
            w = m.NewIntVar(0, Xmax, f"w{i}")
            d = m.NewIntVar(0, Ymax, f"d{i}")
            m.Add(w == sum(E[j].w * s[j] for j in range(len(E))))
            m.Add(d == sum(E[j].d * s[j] for j in range(len(E))))
            n = m.NewIntVar(0, nmax, f"n{i}")
            m.Add(n == sum(k * z[k] for k in NS))
            H = m.NewIntVar(0, ci(max(self.H.values())) + 10, f"H{i}")
            m.Add(H == sum(ci(self.H[k]) * z[k] for k in NS))
            nj = [m.NewIntVar(0, nmax, f"n{i}_{j}") for j in range(len(E))]
            mj = [m.NewIntVar(0, nmax, f"m{i}_{j}") for j in range(len(E))]
            rj = []
            for j in range(len(E)):
                m.Add(nj[j] <= nmax * s[j])
                m.Add(mj[j] <= nj[j])
                if bt == "commercial":
                    m.Add(mj[j] == nj[j])
                elif bt != "mixed":
                    m.Add(mj[j] == 0)
                r_ = m.NewIntVar(0, nmax, f"r{i}_{j}")
                m.Add(r_ == nj[j] - mj[j])
                rj.append(r_)
            m.Add(sum(nj) == n)
            if bt == "mixed":
                m.Add(sum(mj) == self.cf * a)
            # floors that carry flats / offices (fire-check floors removed)
            fcmax = max(self.fc[k] for k in NS)
            re_, me_ = list(rj), list(mj)
            if fcmax:
                ef = m.NewIntVar(0, fcmax, f"ef{i}")
                m.Add(ef == sum(self.fc[k] * z[k] for k in NS))
                ecj = [m.NewIntVar(0, fcmax, "") for _ in range(len(E))]
                for j in range(len(E)):
                    m.Add(ecj[j] <= fcmax * s[j])
                m.Add(sum(ecj) == ef)
                tgt = mj if bt == "commercial" else rj
                eff = []
                for j in range(len(E)):
                    v_ = m.NewIntVar(0, nmax, "")
                    m.Add(v_ == tgt[j] - ecj[j])
                    eff.append(v_)
                if bt == "commercial":
                    me_ = eff
                else:
                    re_ = eff
            # containment by cover group of the chosen floor count (and of the tallest building if the
            # setbacks depend on it)
            glits: Dict[int, list] = {}
            if self.coupled:
                for k in NS:
                    for k2 in NS:
                        if k2 < k:
                            continue
                        pl = m.NewBoolVar("")
                        m.AddBoolAnd([z[k], hz[k2]]).OnlyEnforceIf(pl)
                        m.AddBoolOr([z[k].Not(), hz[k2].Not(), pl])
                        gid = self.cover_pair[(k, k2)]
                        if not self.covers[gid]:
                            G(m.Add(pl == 0), "setbacks")
                        glits.setdefault(gid, []).append(pl)
            else:
                for k in NS:
                    glits.setdefault(self.cover_of[k], []).append(z[k])
            for gid, lits in glits.items():
                g = m.NewBoolVar(f"g{i}_{gid}")
                m.Add(g == sum(lits))
                rects = self.covers[gid]
                yc = [m.NewBoolVar(f"y{i}_{gid}_{c}") for c in range(len(rects))]
                m.Add(sum(yc) == g)
                for c, (X0, Y0, X1, Y1) in enumerate(rects):
                    G(m.Add(x >= X0), "setbacks", yc[c])
                    G(m.Add(x + w <= X1), "setbacks", yc[c])
                    G(m.Add(y >= Y0), "setbacks", yc[c])
                    G(m.Add(y + d <= Y1), "setbacks", yc[c])
            # stairs / lifts per plate and floor count
            for j, e in enumerate(E):
                p = e.plate
                for k in NS:
                    ok = True
                    for u in users:
                        env = rs.building_env(self.env0, H=self.H[k], P=self.P, n=k, floor_area=p.area,
                                              units_floor=len(p.units), use=u)
                        try:
                            cnt, width = rs.stairs(env)
                        except NotPermitted:
                            ok = False
                            break
                        if p.stairs_count(u == "commercial") < cnt or p.flight + 1e-6 < width:
                            ok = False
                        if rs.q("lift.required", env) and p.lifts < int(rs.q("lift.min", env) or 1):
                            ok = False
                        if rs.q("fire_lift.required", env) and p.lifts < fire_lifts_needed(rs, p.area):
                            ok = False
                        rpf = rs.q("stairs.risers_per_flight_max", env)
                        fh = self.f_com if u == "commercial" else self.f_res
                        if rpf is not None and p.risers_per_flight(fh) > int(rpf):
                            ok = False
                    if not ok:
                        G(m.AddBoolOr([s[j].Not(), z[k].Not()]), "fire_lifts")
                    elif self.c_tower:
                        fc_ = self.fc[k]
                        com = k - fc_ if bt == "commercial" else (self.cf if bt == "mixed" else 0)
                        res_ = 0 if bt == "commercial" else k - com - fc_
                        tv = self.C.tower_static_vars(self.env0, p, k, self.H[k], self.P, bt, res_, com, fc_)
                        if not all(self.C.holds(r, tv)[1] for r in self.c_tower):
                            G(m.AddBoolOr([s[j].Not(), z[k].Not()]), "custom")
                upl = rs.const("lift.units_per_lift") or DESIGN_LIFT_UNITS  # design default if unregulated
                if p.units and upl:
                    G(m.Add(len(p.units) * re_[j] <= p.lifts * int(upl)), "fire_lifts")
                apl = rs.const("lift.area_per_lift") or DESIGN_LIFT_AREA
                if bt != "residential" and apl:
                    G(m.Add(int(math.ceil(p.metrics["far_com"])) * me_[j] <= int(p.lifts * apl)), "fire_lifts")
            # position bins (diversity)
            W3, H3 = ci(bx1 - bx0) * 2 // 3, ci(by1 - by0) * 2 // 3
            bins = []
            for axis, tot in ((2 * x + w, W3), (2 * y + d, H3)):
                bb = [m.NewBoolVar("") for _ in range(3)]
                m.Add(sum(bb) == a)
                m.Add(axis <= tot).OnlyEnforceIf(bb[0])
                m.Add(axis >= tot + 1).OnlyEnforceIf(bb[1])
                m.Add(axis <= 2 * tot).OnlyEnforceIf(bb[1])
                m.Add(axis >= 2 * tot + 1).OnlyEnforceIf(bb[2])
                bins += bb
            for k_, v_ in (("a", a), ("s", s), ("z", z), ("x", x), ("y", y), ("w", w), ("d", d), ("n", n),
                           ("nj", nj), ("mj", mj), ("H", H), ("bins", bins), ("r", rj), ("re", re_), ("me", me_)):
                V[k_].append(v_)
            sig += [a] + s + list(z.values()) + bins
        # typology counts (diversity)
        groups_t: Dict[tuple, List[int]] = {}
        for j, e in enumerate(E):
            key = (round(e.plate.L, 2), round(e.plate.Dp, 2), tuple(sorted(e.plate.units_by_type().items())), e.rot)
            groups_t.setdefault(key, []).append(j)
        self.cnt = []
        for js in groups_t.values():
            c = m.NewIntVar(0, N, "")
            m.Add(c == sum(V["s"][i][j] for i in range(N) for j in js))
            self.cnt.append(c)
        for i in range(N - 1):
            m.Add(V["a"][i] >= V["a"][i + 1])
            m.Add(2 * V["x"][i] + V["w"][i] <= 2 * V["x"][i + 1] + V["w"][i + 1] + 4 * Xmax * (1 - V["a"][i + 1]))
        m.Add(V["a"][0] == 1)
        # separation: element lookup on both floor counts; own open spaces directional
        M1 = nmax + 1
        S = [0] * (M1 * M1)
        use_env = "commercial" if bt != "residential" else "residential"
        for k1 in NS:
            for k2 in NS:
                tp = 0.0
                for k in (k1, k2):
                    if self.hr[k]:
                        e = rs.building_env(self.env0, H=self.H[k], P=self.P, n=k)
                        tp = max(tp, float(rs.q("fire_tender_path", e) or 0.0))
                S[k1 * M1 + k2] = ci(max(rs.separation(self.H[k1], self.H[k2], self.env0, use_env, self.P), tp,
                                         self.pair_min_dist(self.H[k1], self.H[k2])))
        own = bool(rs.const("separation.own_open_spaces"))
        tabs = [[0] * M1 for _ in range(3)]
        for k in NS:
            for t in range(3):
                tabs[t][k] = ci(self.os[k][t])
        OS = {}
        for i in range(N):
            fr_, re_, sd_ = (m.NewIntVar(0, 10 ** 5, "") for _ in range(3))
            m.AddElement(V["n"][i], tabs[0], fr_)
            m.AddElement(V["n"][i], tabs[1], re_)
            m.AddElement(V["n"][i], tabs[2], sd_)
            OS[i] = (fr_, re_, sd_)
        for i in range(N):
            for j in range(i + 1, N):
                idx = m.NewIntVar(0, M1 * M1 - 1, "")
                m.Add(idx == V["n"][i] * M1 + V["n"][j])
                sep = m.NewIntVar(0, 10 ** 6, f"sep{i}_{j}")
                m.AddElement(idx, S, sep)
                o = [m.NewBoolVar("") for _ in range(4)]
                xi, yi, wi, di = V["x"][i], V["y"][i], V["w"][i], V["d"][i]
                xj, yj, wj, dj = V["x"][j], V["y"][j], V["w"][j], V["d"][j]
                G(m.Add(xi + wi + sep <= xj), "separation", o[0])
                G(m.Add(xj + wj + sep <= xi), "separation", o[1])
                G(m.Add(yi + di + sep <= yj), "separation", o[2])
                G(m.Add(yj + dj + sep <= yi), "separation", o[3])
                if own:
                    (fi_, ri_, si_), (fj_, rj_, sj_) = OS[i], OS[j]
                    G(m.Add(xi + wi + si_ + sj_ <= xj), "separation", o[0])
                    G(m.Add(xj + wj + sj_ + si_ <= xi), "separation", o[1])
                    G(m.Add(yi + di + ri_ + fj_ <= yj), "separation", o[2])
                    G(m.Add(yj + dj + rj_ + fi_ <= yi), "separation", o[3])
                both = m.NewBoolVar("")
                m.AddMultiplicationEquality(both, [V["a"][i], V["a"][j]])
                m.AddBoolOr(o).OnlyEnforceIf(both)
        # tallest building selects FAR and coverage
        nm = m.NewIntVar(0, nmax, "nmaxvar")
        m.AddMaxEquality(nm, V["n"])
        for k in NS:
            m.Add(nm == k).OnlyEnforceIf(hz[k])
        Ai = int(site.area * A_U)
        fp = sum(E[j].w * E[j].d * V["s"][i][j] for i in range(N) for j in range(len(E)))
        for k in NS:
            c = self.cov_n[k]
            if c is not None:
                G(m.Add(fp <= int(c * Ai)), "coverage", hz[k])
        tpm = max([float(rs.q("fire_tender_path", rs.building_env(self.env0, H=self.H[k], P=self.P, n=k)) or 0.0)
                   for k in NS if self.hr[k]] + [3.0])
        tpi = ci(tpm)
        ext = sum((E[j].w + 2 * tpi) * (E[j].d + 2 * tpi) * V["s"][i][j] for i in range(N) for j in range(len(E)))
        G(m.Add(ext <= int((1 - self.green - 0.03) * Ai)), "open_space")
        far_terms_r, far_terms_c, far_area, incl_terms = [], [], [], []
        fc_exempt = bool(rs.const("exempt.fire_check"))
        for i in range(N):
            for j, e in enumerate(E):
                p = e.plate
                rv = V["re"][i][j] if fc_exempt else V["r"][i][j]
                mv = V["me"][i][j] if fc_exempt else V["mj"][i][j]
                if bt != "commercial":
                    (incl_terms if p.inclusive else far_terms_r).append((p.metrics["far_res"], rv))
                    far_area.append(int(round(p.metrics["far_res"])) * rv)
                if bt != "residential":
                    far_terms_c.append((p.metrics["far_com"], mv))
                    far_area.append(int(round(p.metrics["far_com"])) * mv)
                if self.stilt and not rs.const("exempt.stilt_parking"):
                    far_terms_r.append((p.area, V["s"][i][j]))
        dens_cap = 0.75 if self.brief.density == "low_density" else 1.0
        incl_area = sum(int(math.floor(a_ * 100)) * v for a_, v in incl_terms) if incl_terms else 0
        for k in NS:
            Fr, Fc = self.far_n[k]
            fr_k = self.incl_n[k]
            if fr_k > 0 and bt == "residential" and math.isfinite(Fr):
                # required small-flat floor area (exact; counted only on inclusionary plates)
                G(m.Add(incl_area >= int(math.ceil(fr_k * Fr * site.area * 100))), "inclusionary", hz[k])
            if not (math.isfinite(Fr) and math.isfinite(Fc)):
                continue
            extra = self.incl_extra and fr_k > 0
            base = far_terms_r if extra else far_terms_r + incl_terms
            # sum res/Fr + com/Fc <= A  (x Fr*Fc*100, coefficients rounded up)
            lhs = [int(math.ceil(a_ * Fc * 100)) * v for a_, v in base] + \
                  [int(math.ceil(a_ * Fr * 100)) * v for a_, v in far_terms_c]
            G(m.Add(sum(lhs) <= int(math.floor(site.area * Fr * Fc * 100 * dens_cap))), "far", hz[k])
            if extra:  # total including the inclusionary bonus
                lhs2 = lhs + [int(math.ceil(a_ * Fc * 100)) * v for a_, v in incl_terms]
                G(m.Add(sum(lhs2) <= int(math.floor(site.area * Fr * Fc * 100 * (dens_cap + fr_k)))), "far", hz[k])
        if not any(e.plate.inclusive for e in E) and any(v > 0 for v in self.incl_n.values()) and bt == "residential":
            G(m.Add(V["a"][0] == 0), "inclusionary")  # required but no small-flat plate could be made
        far_total = m.NewIntVar(0, 10 ** 9, "far_total")
        m.Add(far_total == sum(far_area))
        # parking (x100)
        req = []
        for i in range(N):
            for j, e in enumerate(E):
                rr, cc = self.park_rate[e.plate.pid]
                if rr:
                    req.append(int(math.ceil(rr * 100)) * V["re"][i][j])
                if cc and bt != "residential":
                    req.append(int(math.ceil(cc * 100)) * V["me"][i][j])
        nb = m.NewIntVar(0, self.bas_levels_max, "basements")
        bl = [m.NewBoolVar(f"bl{L}") for L in range(self.bas_levels_max + 1)]
        m.AddExactlyOne(bl)
        m.Add(nb == sum(L * bl[L] for L in range(self.bas_levels_max + 1)))
        prov = [100 * L * self.bas_ecs_l[L] * bl[L] for L in range(1, self.bas_levels_max + 1)]
        if self.stilt:
            ea = float(rs.const("parking.ecs_area_stilt"))
            for i in range(N):
                for j, e in enumerate(E):
                    prov.append(100 * int(e.plate.area * 0.7 // ea) * V["s"][i][j])
        G(m.Add(sum(prov) >= sum(req)), "parking")
        # objective
        dens = self.focus.get("density") or self.brief.density
        alpha = {"max_yield": 0.05, "balanced": 0.4, "low_density": 1.0}.get(dens, 0.2)
        beta = {"max_yield": 0, "balanced": 8, "low_density": 30}.get(dens, 5)
        nact = sum(V["a"])
        fp_m2 = m.NewIntVar(0, 10 ** 9, "fp_m2")
        m.Add(fp_m2 * A_U <= fp + A_U)
        m.Add(fp_m2 * A_U >= fp)
        terms = [far_total * 10, -int(alpha * 10) * fp_m2, -beta * 10 * sum(V["n"]), -3000 * nb, -6000 * nact]
        if incl_terms:  # small flats beyond the requirement displace saleable area: mild preference against
            terms.append(-sum(int(round(a_ * 3)) * v for a_, v in incl_terms))
        cxp, cyp = site.poly.centroid.x, site.poly.centroid.y
        for axis, cc, vs, ds in (("x", cxp, V["x"], V["w"]), ("y", cyp, V["y"], V["d"])):
            dv = m.NewIntVar(0, 10 ** 8, "")
            m.AddAbsEquality(dv, sum(2 * vs[i] + ds[i] for i in range(N)) - int(2 * cc * U) * nact)
            terms.append(-2 * dv)
        if self.brief.towers_pref:
            dev = m.NewIntVar(0, 10, "")
            m.AddAbsEquality(dev, nact - self.brief.towers_pref)
            terms.append(-4000 * dev)
        if bt != "commercial":
            from .plate import INCL_TYPE
            types = sorted({t for e in E for t in e.plate.units_by_type()} - {INCL_TYPE})
            tot_u = m.NewIntVar(0, 10 ** 6, "")
            per = {}
            for t in types:
                v = m.NewIntVar(0, 10 ** 6, "")
                m.Add(v == sum(e.plate.units_by_type().get(t, 0) * V["re"][i][j]
                               for i in range(N) for j, e in enumerate(E)))
                per[t] = v
            m.Add(tot_u == sum(per.values()))
            for t in set(types) | (set(self.brief.unit_mix) - {INCL_TYPE}):
                tgt = int(round(self.brief.unit_mix.get(t, 0) * 100))
                dv = m.NewIntVar(0, 10 ** 9, "")
                m.AddAbsEquality(dv, 100 * per.get(t, 0) - tgt * tot_u)
                terms.append(-3 * dv)
        if self.brief.orient_ns:
            nx, ny = site.north
            for i in range(N):
                for j, e in enumerate(E):
                    bad = abs(nx) if e.w >= e.d else abs(ny)
                    terms.append(-int(2000 * bad) * V["s"][i][j])
        # linear custom site rules compiled into the model (others are verified after solving)
        if self.c_site_lin:
            from .plate import INCL_TYPE
            A = site.area
            agg = {"units": (sum(len(e.plate.units) * V["re"][i][j] for i in range(N) for j, e in enumerate(E)), 1.0),
                   "far_area": (far_total, 1.0), "footprint_area": (fp, float(A_U)), "n_towers": (sum(V["a"]), 1.0),
                   "Hmax": (sum(ci(self.H[k]) * hz[k] for k in NS), float(U))}
            for ut in ("1RK", "1BHK", "2BHK", "3BHK", "4BHK"):
                agg["units_" + ut] = (sum(e.plate.units_by_type().get(ut, 0) * V["re"][i][j]
                                          for i in range(N) for j, e in enumerate(E)), 1.0)
            fres = sum(int(round(e.plate.metrics["far_res"])) * V["re"][i][j] for i in range(N) for j, e in enumerate(E))
            fcom = sum(int(round(e.plate.metrics["far_com"])) * V["me"][i][j] for i in range(N) for j, e in enumerate(E))
            finc = sum(int(round(e.plate.metrics["far_res"])) * V["re"][i][j] for i in range(N) for j, e in enumerate(E)
                       if e.plate.inclusive)
            agg.update(far_res=(fres, 1.0), far_com=(fcom, 1.0), far_incl=(finc if not isinstance(finc, int) else 0, 1.0),
                       coverage=(fp, float(A_U) * A), far=(far_total, A))
            F = 10000
            for r, (coefs, c0, op) in self.c_site_lin:
                terms_ = [int(round(c * F / agg[v][1])) * agg[v][0] for v, c in coefs.items() if c]
                lhs = sum(terms_) + int(round((c0 + (self.lin_margin.get(r.id, 0.0) if op == "<=" else
                                                     -self.lin_margin.get(r.id, 0.0))) * F))
                if isinstance(lhs, int):  # rule independent of the design
                    if (lhs > 0 if op == "<=" else lhs < 0):
                        G(m.Add(V["a"][0] == 0), "custom")
                    continue
                if op == "<=":
                    G(m.Add(lhs <= 0), "custom")
                else:
                    G(m.Add(lhs >= 0), "custom")
        # schemes rejected by the full re-check (custom rules verified on the model): exclude each
        for act, nbv in self.nogoods:
            lits = []
            used = {i for i, _, _ in act}
            for i, j, k in act:
                if k in V["z"][i]:
                    lits += [V["s"][i][j].Not(), V["z"][i][k].Not()]
            lits += [V["a"][i] for i in range(N) if i not in used]
            bne = m.NewBoolVar("")
            m.Add(nb != nbv).OnlyEnforceIf(bne)
            lits.append(bne)
            m.AddBoolOr(lits)
        fo = self.focus
        if fo.get("n_towers"):
            m.Add(sum(V["a"]) == int(fo["n_towers"]))
        if fo.get("max_floors") is not None:
            for k in NS:
                if k > int(fo["max_floors"]):
                    m.Add(hz[k] == 0)
        if fo.get("min_floors") is not None:
            for k in NS:
                if k < int(fo["min_floors"]):
                    m.Add(hz[k] == 0)
        self.obj_expr = sum(terms)
        m.Maximize(self.obj_expr)
        self.m, self.V, self.sig, self.nb, self.far_total, self.fam = m, V, sig, nb, far_total, fam
        self.hz = hz
        return m

    # ------------------------------------------------------------------ solve
    def _add_diversity(self, strict: bool = True):
        self.build()
        if self.best is not None:
            self.m.Add(self.obj_expr >= int(self.best - abs(self.best) * 0.2))
        for prev, sigv in self.history:
            if strict:
                ds = []
                for c, v in zip(self.cnt, prev):
                    dv = self.m.NewIntVar(0, self.N, "")
                    self.m.AddAbsEquality(dv, c - v)
                    ds.append(dv)
                self.m.Add(sum(ds) >= 2)
            else:
                ham = [(1 - lit) if v else lit for lit, v in zip(self.sig, sigv)]
                self.m.Add(sum(ham) >= 6)

    def explore_solve(self, focus: dict, time_limit: float, accept=None, min_ham: int = 6, tries: int = 3):
        """One scheme of the design space under a focus (tower count, height band, density), different from
        every scheme found before (Hamming distance >= min_ham on the design signature: active slots, plate
        choices, floor counts, position bins). Returns the scheme, or None if the focus has no new scheme."""
        if not self.ns:
            return None
        self.focus = dict(focus)
        for _ in range(tries):
            self.build()
            for sigv in self.explored:
                ham = [(1 - lit) if v else lit for lit, v in zip(self.sig, sigv)]
                self.m.Add(sum(ham) >= min_ham)
            s = cp_model.CpSolver()
            s.parameters.max_time_in_seconds = time_limit
            s.parameters.num_workers = 2
            st = s.Solve(self.m)
            if st == cp_model.UNKNOWN:
                s.parameters.max_time_in_seconds = 2 * time_limit
                st = s.Solve(self.m)
            if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                self.focus = {}
                return None
            sol = self._read(s)
            sol["focus"] = dict(focus)
            sigv = [s.Value(l) for l in self.sig]
            if accept is not None and not accept(sol):
                self.rejected += 1
                self.nogoods.append(self.signature(s))
                continue
            self.explored.append(sigv)
            self.focus = {}
            return sol
        self.focus = {}
        return None

    def _hint_vars(self):
        return [self.m.GetIntVarFromProtoIndex(i) for i in range(len(self.m.Proto().variables))]

    def solve(self, K: int, time_limit: float, progress=None, accept=None, max_rejects: int = 25) -> List[dict]:
        """K diverse schemes. accept(sol) -> bool re-checks a scheme on the assembled model; a rejected
        scheme is excluded (no-good) and the solver runs again (up to max_rejects times)."""
        self.history, self.best = [], None
        self.rejected = 0
        if not self.ns:
            return []
        self.build()
        sols, strict, o = [], True, 0
        extended = False
        while o < K:
            if progress:
                progress(f"Massing option {o + 1}/{K} …")
            s = cp_model.CpSolver()
            s.parameters.max_time_in_seconds = time_limit
            s.parameters.num_workers = 2
            st = s.Solve(self.m)
            if st == cp_model.UNKNOWN and not sols:  # out of time before any scheme: not proof of infeasibility
                s.parameters.max_time_in_seconds = 3 * time_limit
                st = s.Solve(self.m)
            elif st == cp_model.FEASIBLE and not sols and not extended:  # stopped far from the bound: search on once
                v, bd = s.ObjectiveValue(), s.BestObjectiveBound()
                extended = True
                if bd - v > 0.25 * max(1.0, abs(bd)):
                    self.m.ClearHints()
                    for var in self._hint_vars():
                        self.m.AddHint(var, s.Value(var))
                    s2 = cp_model.CpSolver()
                    s2.parameters.max_time_in_seconds = 2 * time_limit
                    s2.parameters.num_workers = 2
                    st2 = s2.Solve(self.m)
                    if st2 in (cp_model.OPTIMAL, cp_model.FEASIBLE) and s2.ObjectiveValue() >= v:
                        s, st = s2, st2
            if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                if strict and self.history:
                    strict = False
                    self._add_diversity(strict=False)
                    continue
                break
            sol = self._read(s)
            if accept is not None and not accept(sol):
                self.rejected += 1
                self.nogoods.append(self.signature(s))
                if self.rejected > max_rejects:
                    break
                if progress:
                    progress(f"Scheme rejected by the re-check ({self.rejected}); excluding it and solving again …")
                self._add_diversity(strict)
                continue
            o += 1
            sols.append(sol)
            if self.best is None:
                self.best = s.ObjectiveValue()
            self.history.append(([s.Value(c) for c in self.cnt], [s.Value(l) for l in self.sig]))
            self._add_diversity(strict)
        return sols

    def diagnose(self, time_limit: float = 10.0) -> List[str]:
        if not self.ns:
            return ["height", "setbacks"]
        m = self.build(diagnose=True)

        def infeasible(fams):
            m.ClearAssumptions()
            m.AddAssumptions([self.fam[f] for f in fams])
            s = cp_model.CpSolver()
            s.parameters.max_time_in_seconds = time_limit
            s.parameters.num_workers = 2
            return s.Solve(m) == cp_model.INFEASIBLE

        core = list(FAMILIES)
        if not infeasible(core):
            return []
        for f in list(core):
            trial = [g for g in core if g != f]
            if infeasible(trial):
                core = trial
        return core

    def _read(self, s) -> dict:
        V, E = self.V, self.entries
        towers = []
        for i in range(self.N):
            if not s.Value(V["a"][i]):
                continue
            j = next(j for j in range(len(E)) if s.Value(V["s"][i][j]))
            e = E[j]
            n = s.Value(V["n"][i])
            towers.append({"plate": e.plate.pid, "rot": e.rot, "x": s.Value(V["x"][i]) / U,
                           "y": s.Value(V["y"][i]) / U, "w": e.w / U, "d": e.d / U, "floors": n,
                           "com_floors": sum(s.Value(v) for v in V["mj"][i]), "stilt": bool(self.stilt),
                           "H": self.H[n]})
        return {"towers": towers, "basements": s.Value(self.nb), "far_area": s.Value(self.far_total),
                "objective": s.ObjectiveValue(), "bas_ecs_per_level": self.bas_ecs_l.get(s.Value(self.nb), 0)}
