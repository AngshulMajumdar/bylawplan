"""Level C: unit (apartment) layout by CP-SAT on a 0.3 m grid.
Rooms tile the unit rectangle exactly; bylaw minima, light/ventilation
(habitable rooms on a facade) and the circulation graph are hard constraints."""
from __future__ import annotations

import hashlib
import math
import os
import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from ortools.sat.python import cp_model

from .rules import RuleSet

Q = 0.3  # grid (m)
DOOR = 3  # cells (0.9 m)


@dataclass
class Room:
    name: str
    cls: str  # living | bed | kitchen | toilet | passage | balcony | utility
    x: float
    y: float
    w: float
    h: float

    @property
    def area(self) -> float:
        return self.w * self.h

    def to_dict(self):
        return self.__dict__.copy()


@dataclass
class UnitModule:
    utype: str
    variant: str  # single | cornerL | cornerR
    W: float
    D: float
    rooms: List[Room]
    entry: Tuple[float, float]  # door centre on corridor wall (y = D)
    carpet: float
    adjacency: List[Tuple[str, str]] = field(default_factory=list)

    def mirrored(self) -> "UnitModule":
        rooms = [Room(r.name, r.cls, round(self.W - r.x - r.w, 4), r.y, r.w, r.h) for r in self.rooms]
        v = {"cornerL": "cornerR", "cornerR": "cornerL"}.get(self.variant, self.variant)
        return UnitModule(self.utype, v, self.W, self.D, rooms, (self.W - self.entry[0], self.entry[1]),
                          self.carpet, list(self.adjacency))


def n_beds(utype: str) -> int:
    return 0 if utype == "1RK" else int(utype[0])


def program(utype: str) -> List[Tuple[str, str, float]]:
    """(name, class, area weight). '1RK' = one multipurpose room + kitchen + toilet (EWS/LIG flat)."""
    if utype == "1RK":
        return [("Room", "living", 0.62), ("Kitchen", "kitchen", 0.16), ("Toilet 1", "toilet", 0.12)]
    nb = int(utype[0])
    rooms = [("Living/Dining", "living", 0.30), ("Kitchen", "kitchen", 0.08)]
    for i in range(nb):
        rooms.append((f"Bed {i + 1}", "bed", 0.17 if i == 0 else 0.13))
    rooms.append(("Toilet 1", "toilet", 0.045))  # attached to Bed 1
    if nb >= 2:
        rooms.append(("Toilet 2", "toilet", 0.04))  # common
        rooms.append(("Passage", "passage", 0.06))
    if nb >= 3:
        rooms.append(("Toilet 3", "toilet", 0.04))  # attached to Bed 2
        rooms.append(("Utility", "utility", 0.025))
    if nb >= 4:
        rooms.append(("Toilet 4", "toilet", 0.035))  # attached to Bed 3
    return rooms


_CACHE: Dict[str, Optional[UnitModule]] = {}
_DISK = os.path.join(os.environ.get("BYLAWPLAN_CACHE", os.path.join(os.path.dirname(__file__), "..", "cache")),
                     "units.json")


def _load_disk():
    try:
        with open(_DISK) as fh:
            raw = json.load(fh)
        for k, v in raw.items():
            _CACHE[k] = None if v is None else UnitModule(
                v["utype"], v["variant"], v["W"], v["D"], [Room(**r) for r in v["rooms"]], tuple(v["entry"]),
                v["carpet"], [tuple(a) for a in v["adjacency"]])
    except Exception:
        pass


def _save_disk():
    try:
        os.makedirs(os.path.dirname(_DISK), exist_ok=True)
        out = {}
        for k, m in _CACHE.items():
            out[k] = None if m is None else {"utype": m.utype, "variant": m.variant, "W": m.W, "D": m.D,
                                             "rooms": [r.to_dict() for r in m.rooms], "entry": list(m.entry),
                                             "carpet": m.carpet, "adjacency": [list(a) for a in m.adjacency]}
        with open(_DISK, "w") as fh:
            json.dump(out, fh)
    except Exception:
        pass


_load_disk()


def solve_unit(utype: str, D: float, variant: str, target: float, rs: RuleSet,
               balcony_depth: float, time_limit: float = 8.0, env: Optional[dict] = None,
               carpet_range: Optional[Tuple[float, float]] = None) -> Optional[UnitModule]:
    rooms = {k: rs.raw(k) for k in sorted(rs.rules) if k.startswith("rooms.")}
    envk = {k: (env or {}).get(k) for k in ("road", "plot_area", "juris", "use")}
    key = hashlib.md5(json.dumps([utype, D, variant, target, rooms, balcony_depth, envk, carpet_range, 8],
                                 default=str).encode()).hexdigest()
    if key in _CACHE:
        return _CACHE[key]
    res = _solve(utype, D, variant, target, rs, balcony_depth, time_limit, env, carpet_range)
    _CACHE[key] = res
    _save_disk()
    return res


def _c(v: float) -> int:
    return int(round(v / Q))


def _cup(v: float) -> int:
    import math
    return int(math.ceil(v / Q - 1e-6))


def _solve(utype, D, variant, target, rs: RuleSet, bd, time_limit, env=None, carpet_range=None) -> Optional[UnitModule]:
    R_ = lambda k: rs.room(k, design=True, A=target, site_env=env)  # bylaw minimum (for this flat size), else design default
    hab_a, hab_w = R_("rooms.habitable_area"), R_("rooms.habitable_width")
    hab2_a, hab2_w = R_("rooms.habitable2_area"), R_("rooms.habitable2_width")
    prog = program(utype)
    Dc = _c(D)
    bdc = max(1, int(math.floor(bd / Q + 1e-6))) if bd > 0 else 0  # round down: stay within an exempt depth
    Wmin = max(_cup(target * 0.8 / D), 8 if utype != "1RK" else 5)
    Wmax = _cup(target * 1.45 / D) + 6
    m = cp_model.CpModel()
    W = m.NewIntVar(Wmin, Wmax, "W")
    single_room = utype == "1RK"
    mins = {
        "living": (hab_a, hab_w) if single_room else (max(hab_a, 12.0), max(hab_w, 3.0)),
        "bed": (hab_a, hab_w),
        "kitchen": (R_("rooms.kitchen_area"), R_("rooms.kitchen_width")),
        "toilet": (R_("rooms.bath_area"), R_("rooms.bath_width")),
        "passage": (0.0, 1.05),
        "utility": (2.0, 1.2),
    }
    R = {}
    names = []
    soft_excess = []
    for name, cls, wt in prog:
        a_min, b_min = mins[cls]
        if cls == "bed" and name != "Bed 1":
            a_min, b_min = hab2_a, hab2_w or b_min
        bmin = _cup(b_min)
        x = m.NewIntVar(0, Wmax, f"x_{name}")
        y = m.NewIntVar(0, Dc, f"y_{name}")
        w = m.NewIntVar(bmin, Wmax, f"w_{name}")
        h = m.NewIntVar(bmin, Dc, f"h_{name}")
        a = m.NewIntVar(0, Wmax * Dc, f"a_{name}")
        m.AddMultiplicationEquality(a, [w, h])
        m.Add(a >= int(math.ceil(a_min / (Q * Q) - 1e-6)))
        m.Add(x + w <= W)
        m.Add(y + h <= Dc)
        asp = {"bed": 17, "living": 22, "kitchen": 25, "toilet": 25, "utility": 30}.get(cls)
        if asp:
            m.Add(w * 10 <= asp * h)
            m.Add(h * 10 <= asp * w)
        if cls == "toilet":
            m.Add(a <= int(6.0 / (Q * Q)))
        if cls in ("kitchen", "utility"):  # soft cap: surplus depth goes to living rooms where geometry allows
            cap = int((max(12.0, 2.2 * (a_min or 5.0)) if cls == "kitchen" else 6.0) / (Q * Q))
            ex_ = m.NewIntVar(0, Wmax * Dc, f"excess_{name}")
            m.Add(ex_ >= a - cap)
            soft_excess.append(ex_)

        if cls == "passage":
            thin_w = m.NewBoolVar(f"thinw_{name}")
            m.Add(w <= _c(1.5)).OnlyEnforceIf(thin_w)
            m.Add(h <= _c(1.5)).OnlyEnforceIf(thin_w.Not())
        R[name] = dict(x=x, y=y, w=w, h=h, a=a, cls=cls, wt=wt)
        names.append(name)
    LIV = "Room" if single_room else "Living/Dining"
    if bdc > 0:
        L = R[LIV]
        bx = m.NewIntVar(0, Wmax, "x_bal")
        bw = m.NewIntVar(_cup(hab_w), Wmax, "w_bal")
        ba = m.NewIntVar(0, Wmax * bdc, "a_bal")
        m.Add(ba == bw * bdc)
        m.Add(bx == L["x"])
        m.Add(bw == L["w"])
        m.Add(L["y"] == bdc)
        R["Balcony"] = dict(x=bx, y=m.NewConstant(0), w=bw, h=m.NewConstant(bdc), a=ba, cls="balcony", wt=0)
    keys = list(R)
    xi, yi = [], []
    for k in keys:
        ex = m.NewIntVar(0, Wmax, f"ex_{k}")
        ey = m.NewIntVar(0, Dc, f"ey_{k}")
        m.Add(ex == R[k]["x"] + R[k]["w"])
        m.Add(ey == R[k]["y"] + R[k]["h"])
        xi.append(m.NewIntervalVar(R[k]["x"], R[k]["w"], ex, f"ix_{k}"))
        yi.append(m.NewIntervalVar(R[k]["y"], R[k]["h"], ey, f"iy_{k}"))
    m.AddNoOverlap2D(xi, yi)
    m.Add(sum(R[k]["a"] for k in keys) == W * Dc)

    facades = {"single": ["front"], "cornerL": ["front", "left"], "cornerR": ["front", "right"]}[variant]

    dmx = rs.room("rooms.max_depth_from_window", A=target, site_env=env)
    dmax = _c(dmx) if dmx else None

    def on_facade(k, allowed, depth=False):
        """Literals 'room k lit from this facade'; with depth=True the room depth from it is capped."""
        lits = []
        r = R[k]
        if "front" in allowed:
            b = m.NewBoolVar(f"ff_{k}")
            m.Add(r["y"] == 0).OnlyEnforceIf(b)
            if depth and dmax:
                m.Add(r["h"] <= dmax).OnlyEnforceIf(b)
            lits.append(b)
        if "left" in allowed:
            b = m.NewBoolVar(f"fl_{k}")
            m.Add(r["x"] == 0).OnlyEnforceIf(b)
            if depth and dmax:
                m.Add(r["w"] <= dmax).OnlyEnforceIf(b)
            lits.append(b)
        if "right" in allowed:
            b = m.NewBoolVar(f"fr_{k}")
            m.Add(r["x"] + r["w"] == W).OnlyEnforceIf(b)
            if depth and dmax:
                m.Add(r["w"] <= dmax).OnlyEnforceIf(b)
            lits.append(b)
        return lits

    for k in names:
        if R[k]["cls"] == "bed":
            m.AddBoolOr(on_facade(k, facades, depth=True))
    if bdc == 0:
        m.AddBoolOr(on_facade(LIV, facades, depth=True))
    elif dmax:
        m.Add(R[LIV]["h"] <= dmax)  # lit through the balcony
    kit_fac = on_facade("Kitchen", facades)
    kit_ok = m.NewBoolVar("kit_ok")
    m.AddBoolOr(kit_fac).OnlyEnforceIf(kit_ok)

    adj_lits = {}

    def adj(p, q):
        if (p, q) in adj_lits:
            return adj_lits[(p, q)]
        a, b = R[p], R[q]
        d = [m.NewBoolVar(f"d{i}_{p}_{q}") for i in range(4)]
        m.Add(a["x"] + a["w"] == b["x"]).OnlyEnforceIf(d[0])
        m.Add(b["x"] + b["w"] == a["x"]).OnlyEnforceIf(d[1])
        for di in d[:2]:
            m.Add(a["y"] + a["h"] >= b["y"] + DOOR).OnlyEnforceIf(di)
            m.Add(b["y"] + b["h"] >= a["y"] + DOOR).OnlyEnforceIf(di)
        m.Add(a["y"] + a["h"] == b["y"]).OnlyEnforceIf(d[2])
        m.Add(b["y"] + b["h"] == a["y"]).OnlyEnforceIf(d[3])
        for di in d[2:]:
            m.Add(a["x"] + a["w"] >= b["x"] + DOOR).OnlyEnforceIf(di)
            m.Add(b["x"] + b["w"] >= a["x"] + DOOR).OnlyEnforceIf(di)
        lit = m.NewBoolVar(f"adj_{p}_{q}")
        m.AddBoolOr(d).OnlyEnforceIf(lit)
        adj_lits[(p, q)] = lit
        return lit

    hub = (["Room"] if single_room else ["Living/Dining"]) + (["Passage"] if "Passage" in R else [])
    req = []
    m.AddBoolOr([adj("Kitchen", hub[0])])
    req.append(("Kitchen", hub[0]))
    if "Passage" in R:
        m.AddBoolOr([adj("Passage", "Living/Dining")])
        req.append(("Passage", "Living/Dining"))
    nb = n_beds(utype)
    attached = {"Toilet 1": "Room" if single_room else "Bed 1", "Toilet 3": "Bed 2", "Toilet 4": "Bed 3"}
    for i in range(nb):
        b = f"Bed {i + 1}"
        m.AddBoolOr([adj(b, h) for h in hub])
        req.append((b, "|".join(hub)))
    for t, b in attached.items():
        if t in R:
            m.AddBoolOr([adj(t, b)])
            req.append((t, b))
    if "Toilet 2" in R:
        m.AddBoolOr([adj("Toilet 2", h) for h in hub])
        req.append(("Toilet 2", "|".join(hub)))
    if "Utility" in R:
        m.AddBoolOr([adj("Utility", "Kitchen")])
        req.append(("Utility", "Kitchen"))
    # entry from corridor (y = D)
    ent = []
    for h in hub:
        e = m.NewBoolVar(f"entry_{h}")
        m.Add(R[h]["y"] + R[h]["h"] == Dc).OnlyEnforceIf(e)
        m.Add(R[h]["w"] >= DOOR + 1).OnlyEnforceIf(e)
        ent.append(e)
    m.AddBoolOr(ent)

    # objective
    A_t = int(round(target / (Q * Q)))
    terms = []
    for k in names:
        tgt = int(round(R[k]["wt"] * A_t))
        dev = m.NewIntVar(0, Wmax * Dc, f"dev_{k}")
        m.AddAbsEquality(dev, R[k]["a"] - tgt)
        terms.append(dev)
    bal_a = R["Balcony"]["a"] if "Balcony" in R else 0
    if carpet_range:
        m.Add(W * Dc - bal_a >= int(math.ceil(carpet_range[0] / (Q * Q) - 1e-6)))
        m.Add(W * Dc - bal_a <= int(math.floor(carpet_range[1] / (Q * Q) + 1e-6)))
    tot = m.NewIntVar(0, 4 * Wmax * Dc, "totdev")
    m.AddAbsEquality(tot, W * Dc - bal_a - A_t)
    m.Minimize(3 * tot + sum(terms) + 25 * kit_ok.Not() + 8 * sum(soft_excess))

    s = cp_model.CpSolver()
    s.parameters.max_time_in_seconds = time_limit
    s.parameters.num_workers = 2
    st = s.Solve(m)
    if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None
    rooms = []
    for k in keys:
        r = R[k]
        rooms.append(Room(k, r["cls"], s.Value(r["x"]) * Q, s.Value(r["y"]) * Q, s.Value(r["w"]) * Q, s.Value(r["h"]) * Q))
    Wm = s.Value(W) * Q
    entry = None
    for h, e in zip(hub, ent):
        if s.Value(e):
            rr = next(r for r in rooms if r.name == h)
            entry = (round(rr.x + rr.w / 2, 3), D)
            break
    carpet = sum(r.area for r in rooms if r.cls != "balcony")
    return UnitModule(utype, variant, round(Wm, 3), D, rooms, entry, round(carpet, 2), req)
