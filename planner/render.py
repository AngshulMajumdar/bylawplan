"""Drawings from the building model. Every drawing is built once as a list of
primitives (metres) and emitted to both matplotlib (PNG/PDF) and ezdxf (DXF),
so the PDF set and the CAD files are identical in content."""
from __future__ import annotations

import csv
import math
import os
from typing import Dict, List, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import Arc, Polygon as MPoly
from shapely.geometry import Polygon

from .model import floor_elements, to_site_pt
from .plate import Plate
from .rules import RuleSet

STYLE = {
    "PLOT": dict(c="#111111", lw=2.2), "SETBACK": dict(c="#c0392b", lw=0.9, ls=(0, (6, 3))),
    "TOWER": dict(c="#111111", lw=1.4), "BASEMENT": dict(c="#2c5aa0", lw=0.9, ls=(0, (8, 2, 2, 2))),
    "WALL_EXT": dict(c="#111111", lw=2.4), "WALL_INT": dict(c="#222222", lw=0.9), "UNIT": dict(c="#111111", lw=1.6),
    "DOOR": dict(c="#444444", lw=0.6), "WINDOW": dict(c="#1f6f8b", lw=0.7), "STAIR": dict(c="#555555", lw=0.5),
    "LIFT": dict(c="#555555", lw=0.6), "TEXT": dict(c="#111111", lw=0.5), "DIM": dict(c="#555555", lw=0.5),
    "ELEV": dict(c="#222222", lw=0.8), "FLOOR": dict(c="#777777", lw=0.4), "GROUND": dict(c="#111111", lw=2.0),
    "RAIL": dict(c="#333333", lw=0.6), "ROAD": dict(c="#888888", lw=0.8),
}
DXF_COLOR = {"PLOT": 7, "SETBACK": 1, "TOWER": 7, "BASEMENT": 5, "WALL_EXT": 7, "WALL_INT": 8, "UNIT": 7,
             "DOOR": 8, "WINDOW": 4, "STAIR": 8, "LIFT": 8, "TEXT": 7, "DIM": 8, "ELEV": 7, "FLOOR": 8,
             "GROUND": 7, "RAIL": 8, "ROAD": 9, "FILL": 9}
FACADE = {"contemporary": "#f3f0ea", "brick": "#c07a5c", "glass": "#a9c9d8", "classic": "#eee0c4"}
FILLS = {"tower": "#d6d6d6", "hard": "#e8e4dc", "green": "#cfe6bf", "corr": "#f1f1f1", "core": "#dedede",
         "glass": "#b9d6e4", "refuge": "#f6e7b0", "bay": "#fbfbfb", "balcony": "#eef3f6", "road": "#efefef",
         "stilt": "#f4f4f4", "basement": "#e7edf7"}


class Sheet:
    def __init__(self, title: str):
        self.title = title
        self.p: List[tuple] = []

    def poly(self, pts, layer, closed=True):
        self.p.append(("poly", [tuple(map(float, q)) for q in pts], closed, layer))

    def rect(self, x, y, w, h, layer):
        self.poly([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], layer)

    def line(self, a, b, layer):
        self.poly([a, b], layer, closed=False)

    def fill(self, pts, color):
        self.p.append(("fill", [tuple(map(float, q)) for q in pts], color))

    def frect(self, x, y, w, h, color):
        self.fill([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], color)

    def text(self, x, y, s, size=0.5, align="center", layer="TEXT", rot=0.0):
        self.p.append(("text", float(x), float(y), str(s), size, align, layer, rot))

    def arc(self, cx, cy, r, a0, a1, layer="DOOR"):
        self.p.append(("arc", cx, cy, r, a0, a1, layer))

    def bounds(self):
        xs, ys = [], []
        for e in self.p:
            if e[0] in ("poly", "fill"):
                xs += [q[0] for q in e[1]]
                ys += [q[1] for q in e[1]]
            elif e[0] == "text":
                xs.append(e[1]); ys.append(e[2])
        return min(xs), min(ys), max(xs), max(ys)


# ------------------------------------------------------------------ emitters
def to_mpl(sh: Sheet, subtitle: str = ""):
    x0, y0, x1, y1 = sh.bounds()
    pad = 0.06 * max(x1 - x0, y1 - y0) + 1.0
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    fw, fh = 16.54, 11.69
    fig = plt.figure(figsize=(fw, fh))
    ax = fig.add_axes([0.03, 0.10, 0.94, 0.86])
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    ax.set_aspect("equal")
    ax.axis("off")
    fig.canvas.draw()
    bb = ax.get_window_extent()
    ppm = min(bb.width / (x1 - x0), bb.height / (y1 - y0)) * 72 / fig.dpi  # points per metre
    z = 1.0
    for e in sh.p:  # painter's order: later primitives cover earlier ones
        z += 0.001
        if e[0] == "fill":
            ax.add_patch(MPoly(e[1], closed=True, fc=e[2], ec="none", zorder=z))
        elif e[0] == "poly":
            st = STYLE[e[3]]
            pts = e[1] + ([e[1][0]] if e[2] else [])
            ax.plot([q[0] for q in pts], [q[1] for q in pts], color=st["c"], lw=st["lw"],
                    ls=st.get("ls", "-"), zorder=z, solid_capstyle="butt")
        elif e[0] == "arc":
            _, cx, cy, r, a0, a1, layer = e
            ax.add_patch(Arc((cx, cy), 2 * r, 2 * r, theta1=a0, theta2=a1, color=STYLE[layer]["c"],
                             lw=STYLE[layer]["lw"], zorder=z))
        elif e[0] == "text":
            _, x, y, s_, size, align, layer, rot = e
            ax.text(x, y, s_, fontsize=max(3.5, size * ppm), ha=align, va="center", rotation=rot,
                    color=STYLE[layer]["c"], zorder=1000, family="DejaVu Sans")
    fig.text(0.03, 0.055, sh.title, fontsize=15, weight="bold")
    fig.text(0.03, 0.03, subtitle, fontsize=9, color="#444")
    fig.text(0.97, 0.055, "BylawPlan — generated scheme for feasibility; to be developed and certified by a "
                          "registered architect", fontsize=7.5, ha="right", color="#666")
    fig.add_artist(plt.Line2D([0.03, 0.97], [0.085, 0.085], color="#111", lw=1.0))
    return fig


def to_dxf(sh: Sheet, path: str):
    import ezdxf
    doc = ezdxf.new("R2010", setup=True)
    msp = doc.modelspace()
    for name, col in DXF_COLOR.items():
        if name not in doc.layers:
            doc.layers.add(name, color=col)
    for e in sh.p:
        if e[0] == "poly":
            msp.add_lwpolyline(e[1], close=e[2], dxfattribs={"layer": e[3]})
        elif e[0] == "fill":
            h = msp.add_hatch(color=8, dxfattribs={"layer": "FILL"})
            h.paths.add_polyline_path(e[1], is_closed=True)
            h.set_solid_fill(color=254)
        elif e[0] == "arc":
            _, cx, cy, r, a0, a1, layer = e
            msp.add_arc((cx, cy), r, a0, a1, dxfattribs={"layer": layer})
        elif e[0] == "text":
            _, x, y, s, size, align, layer, rot = e
            for k, line in enumerate(s.split("\n")):
                t = msp.add_text(line, height=size * 0.8, rotation=rot, dxfattribs={"layer": layer})
                al = {"center": ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER,
                      "left": ezdxf.enums.TextEntityAlignment.MIDDLE_LEFT,
                      "right": ezdxf.enums.TextEntityAlignment.MIDDLE_RIGHT}[align]
                t.set_placement((x, y - k * size * 1.2), align=al)
    doc.saveas(path)


# ------------------------------------------------------------------ helpers
def dim_h(sh, x0, x1, y, label=None, off=0.0):
    sh.line((x0, y), (x1, y), "DIM")
    for x in (x0, x1):
        sh.line((x, y - 0.4), (x, y + 0.4), "DIM")
    sh.text((x0 + x1) / 2, y + 0.6, label or f"{x1 - x0:.2f}", 0.55)


def dim_v(sh, x, y0, y1, label=None):
    sh.line((x, y0), (x, y1), "DIM")
    for y in (y0, y1):
        sh.line((x - 0.4, y), (x + 0.4, y), "DIM")
    sh.text(x - 0.7, (y0 + y1) / 2, label or f"{y1 - y0:.2f}", 0.55, rot=90)


def north_arrow(sh, x, y, nvec, size=4.0):
    nx, ny = nvec
    px, py = -ny, nx
    tip = (x + nx * size, y + ny * size)
    l = (x - px * size * 0.35, y - py * size * 0.35)
    r = (x + px * size * 0.35, y + py * size * 0.35)
    sh.poly([tip, l, (x, y), r], "TEXT")
    sh.fill([tip, (x, y), r], "#111111")
    sh.text(tip[0] + nx * 1.2, tip[1] + ny * 1.2, "N", 1.2)


def scale_bar(sh, x, y, length=20.0):
    for i in range(4):
        seg = length / 4
        if i % 2 == 0:
            sh.frect(x + i * seg, y, seg, 0.6, "#111111")
        sh.rect(x + i * seg, y, seg, 0.6, "DIM")
    sh.text(x, y - 0.9, "0", 0.7)
    sh.text(x + length, y - 0.9, f"{length:.0f} m", 0.7)


# ------------------------------------------------------------------ site plan
def site_plan(model: dict, plates: Dict[str, Plate], rs: RuleSet) -> Sheet:
    sh = Sheet(f"{model['name']} — Site plan")
    s = model["site"]
    for g in model["green"]:
        sh.fill(g, FILLS["green"])
    for g in model["hardscape"]:
        sh.fill(g, FILLS["hard"])
    sh.poly(s["plot"][:-1], "PLOT")
    # roads
    for e in s["edges"]:
        if e["kind"] == "front":
            (ax, ay), (bx, by) = e["a"], e["b"]
            L = math.hypot(bx - ax, by - ay)
            nx, ny = (by - ay) / L, -(bx - ax) / L
            w = e["road"]
            pts = [(ax, ay), (bx, by), (bx + nx * w, by + ny * w), (ax + nx * w, ay + ny * w)]
            sh.fill(pts, FILLS["road"])
            sh.line(pts[2], pts[3], "ROAD")
            sh.text((ax + bx) / 2 + nx * w / 2, (ay + by) / 2 + ny * w / 2, f"ROAD {w:.1f} m WIDE", 1.4)
    if model["basement"]["levels"] and model["basement"]["polygon"]:
        sh.poly(model["basement"]["polygon"][:-1], "BASEMENT")
        bx = model["basement"]["polygon"][0]
        sh.text(bx[0] + 1, bx[1] + 1.2, f"Basement line ({model['basement']['levels']} level"
                f"{'s' if model['basement']['levels'] > 1 else ''})", 0.8, "left")
    from .site import Site  # noqa
    from shapely.geometry import LineString
    from shapely.ops import unary_union
    plot = Polygon(s["plot"])
    drawn = set()
    from .model import tower_env
    from .brief import Brief
    br = Brief(**model["brief"])
    use_env = "residential" if br.building_type == "residential" else (
        "commercial" if br.building_type == "commercial" else "mixed")
    for t in model["towers"]:
        hmx = max(x["H"] for x in model["towers"])
        f, r, s_ = rs.setbacks(tower_env(rs, model["env0"], br, plates[t["plate"]], t["H"], t["n"], t["stilt"], use_env,
                                         Hmax=hmx))
        key = (round(f, 2), round(r, 2), round(s_, 2), round(t["tender"], 2))
        if key in drawn:
            continue
        drawn.add(key)
        kk = {"front": f, "rear": r, "side": s_}
        cuts = [LineString([e["a"], e["b"]]).buffer(max(kk[e["kind"]], t["tender"])) for e in s["edges"]]
        reg = plot.difference(unary_union(cuts))
        for g in ([reg] if reg.geom_type == "Polygon" else list(getattr(reg, "geoms", []))):
            if g.geom_type == "Polygon" and not g.is_empty:
                sh.poly(list(g.exterior.coords)[:-1], "SETBACK")
                c = list(g.exterior.coords)[0]
                sh.text(c[0] + 0.5, c[1] + 0.8, f"setback line for H = {t['H']:.1f} m", 0.7, "left", "SETBACK")
    for t in model["towers"]:
        fp = t["footprint"][:-1]
        sh.fill(fp, FILLS["tower"])
        sh.poly(fp, "TOWER")
        p = plates[t["plate"]]
        for r in p.core["stair"] + p.core["lift"]:
            x, y, w, h = r
            pts = [to_site_pt(t, p, q) for q in [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]]
            sh.poly(pts, "WALL_INT")
        cx, cy = t["x"] + t["w"] / 2, t["y"] + t["d"] / 2
        lab = f"{t['id']}\n{'S' if t['stilt'] else 'G'}+{len(t['floors']) - 1}\nH {t['H']:.1f} m"
        sh.text(cx, cy + 1.6, lab, 1.5)
    x0, y0, x1, y1 = s["bounds"]
    north_arrow(sh, x1 + 6, y1 - 6, s["north"])
    yb = y0 - max([e["road"] for e in s["edges"] if e["kind"] == "front"] + [0]) - 5
    scale_bar(sh, x0, yb)
    sh.text(x0 + 26, yb + 0.3, "Legend: grey = buildings, beige = fire-tender path / drives, green = landscape, "
            "red dashed = setback line, blue = basement", 0.8, "left")
    return sh


# ------------------------------------------------------------------ floor plans
def _door(sh, x, y, along_x: bool, swing: int, w=0.9):
    """Door centred at (x, y) on a wall; along_x = wall runs along x."""
    if along_x:
        sh.line((x - w / 2, y), (x + w / 2, y), "DOOR")
        sh.arc(x - w / 2, y, w, 0 if swing > 0 else -90, 90 if swing > 0 else 0)
    else:
        sh.line((x, y - w / 2), (x, y + w / 2), "DOOR")
        sh.arc(x, y - w / 2, w, 90 if swing < 0 else 0, 180 if swing < 0 else 90)


def _shared(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    E = 1e-6
    if abs(ax + aw - bx) < E or abs(bx + bw - ax) < E:
        xx = ax + aw if abs(ax + aw - bx) < E else ax
        lo, hi = max(ay, by), min(ay + ah, by + bh)
        if hi - lo >= 0.9 - E:
            return ("v", xx, (lo + hi) / 2)
    if abs(ay + ah - by) < E or abs(by + bh - ay) < E:
        yy = ay + ah if abs(ay + ah - by) < E else ay
        lo, hi = max(ax, bx), min(ax + aw, bx + bw)
        if hi - lo >= 0.9 - E:
            return ("h", (lo + hi) / 2, yy)
    return None


def unit_detail(sh, p: Plate, u, ox=0.0, oy=0.0, labels=True, full=True):
    rooms = u.rooms(p.Dp)
    rects = {nm: (x + ox, y + oy, w, h) for nm, cls, x, y, w, h in rooms}
    clsmap = {nm: cls for nm, cls, *_ in rooms}
    Dp = p.Dp
    fac_y = 0.0 if u.row == "B" else Dp
    for nm, cls, x, y, w, h in rooms:
        x += ox; y += oy
        if cls == "balcony":
            sh.frect(x, y, w, h, FILLS["balcony"])
        sh.rect(x, y, w, h, "WALL_INT")
        if labels:
            sh.text(x + w / 2, y + h / 2 + 0.25, nm.replace("Living/Dining", "Living/\nDining") if w < 3.2 else nm,
                    0.42 if w > 2.4 else 0.32)
            sh.text(x + w / 2, y + h / 2 - 0.45, f"{w:.2f}x{h:.2f}" if full else f"{w * h:.1f} m²", 0.3)
        # windows on facade
        if cls in ("bed", "living", "kitchen", "toilet", "utility"):
            ww = min(1.8, 0.55 * w) if cls not in ("toilet", "utility") else 0.6
            for yy in (oy + fac_y,):
                if abs(y - yy) < 1e-6 or abs(y + h - yy) < 1e-6:
                    if cls == "living" and any(c == "balcony" for c in clsmap.values()):
                        continue
                    yw = yy
                    for d in (-0.08, 0.0, 0.08):
                        sh.line((x + w / 2 - ww / 2, yw + d), (x + w / 2 + ww / 2, yw + d), "WINDOW")
            # corner facades
            for xx, ok in ((ox + 0.0, u.module.variant == "cornerL" and u.x0 < 1e-6),
                           (ox + p.L, u.module.variant == "cornerR" and abs(u.x0 + u.module.W - p.L) < 1e-6)):
                if ok and (abs(x - xx) < 1e-6 or abs(x + w - xx) < 1e-6) and cls in ("bed", "living", "kitchen"):
                    hh = min(1.8, 0.55 * h)
                    for d in (-0.08, 0.0, 0.08):
                        sh.line((xx + d, y + h / 2 - hh / 2), (xx + d, y + h / 2 + hh / 2), "WINDOW")
        if cls == "balcony":
            sh.line((x, fac_y + oy), (x + w, fac_y + oy), "RAIL")
    # internal doors
    for a, bs in u.module.adjacency:
        for b in bs.split("|"):
            if a in rects and b in rects:
                sd = _shared(rects[a], rects[b])
                if sd:
                    kind, px, py = sd
                    sh.frect(px - 0.45, py - 0.06, 0.9, 0.12, "#ffffff") if kind == "h" else \
                        sh.frect(px - 0.06, py - 0.45, 0.12, 0.9, "#ffffff")
                    _door(sh, px, py, kind == "h", 1 if kind == "h" else -1)
                    break
    # living -> balcony opening
    if "Balcony" in rects and "Living/Dining" in rects:
        sd = _shared(rects["Balcony"], rects["Living/Dining"])
        if sd:
            _, px, py = sd
            sh.line((px - 0.9, py), (px + 0.9, py), "WINDOW")
    # entry door on corridor wall
    dx, dy = u.door
    _door(sh, dx + ox, dy + oy, True, 1 if u.row == "B" else -1, 1.0)
    x, y, w, h = u.rect(Dp)
    sh.rect(x + ox, y + oy, w, h, "UNIT")


def _stair(sh, x, y, w, h):
    sh.rect(x, y, w, h, "WALL_INT")
    vertical = h >= w
    n = 9
    if vertical:
        mid = x + w / 2
        sh.line((mid, y + w * 0.45), (mid, y + h - w * 0.45), "STAIR")
        for i in range(n + 1):
            yy = y + w * 0.45 + i * (h - 0.9 * w) / n
            sh.line((x, yy), (x + w, yy), "STAIR")
    else:
        mid = y + h / 2
        sh.line((x + h * 0.45, mid), (x + w - h * 0.45, mid), "STAIR")
        for i in range(n + 1):
            xx = x + h * 0.45 + i * (w - 0.9 * h) / n
            sh.line((xx, y), (xx, y + h), "STAIR")


def floor_plan(p: Plate, use: str, title: str, refuge_unit=None, refuge=False, rs: RuleSet | None = None,
               refuge_area: float = 0.0) -> Sheet:
    sh = Sheet(title)
    els = floor_elements(p, use, refuge_unit, refuge, refuge_area)
    for kind, nm, (x, y, w, h), ex in els:
        if kind in ("corridor", "lobby", "passage"):
            sh.frect(x, y, w, h, FILLS["corr"])
        elif kind in ("services",):
            sh.frect(x, y, w, h, FILLS["core"])
        elif kind == "refuge":
            sh.frect(x, y, w, h, FILLS["refuge"])
        elif kind in ("stilt", "fire_check"):
            sh.frect(x, y, w, h, FILLS["stilt"])
    for kind, nm, (x, y, w, h), ex in els:
        if kind == "stair":
            _stair(sh, x, y, w, h)
            sh.text(x + w / 2, y + h / 2, "UP", 0.4)
        elif kind == "lift":
            sh.rect(x, y, w, h, "LIFT")
            sh.line((x, y), (x + w, y + h), "LIFT")
            sh.line((x + w, y), (x, y + h), "LIFT")
            sh.text(x + w / 2, y + h / 2 + 0.6, "FL" if nm == "Fire lift" else "L", 0.4)
        elif kind in ("services", "lobby", "passage", "corridor"):
            sh.rect(x, y, w, h, "WALL_INT")
            if w * h > 4 and kind != "corridor":
                sh.text(x + w / 2, y + h / 2, {"services": "Shaft/\nServices", "lobby": "Lobby",
                                               "passage": "Fire\npassage"}[kind], 0.32)
            elif kind == "corridor":
                sh.text(x + w / 2, y + h / 2, f"CORRIDOR {h:.2f} m", 0.4)
        elif kind == "toilet":
            sh.rect(x, y, w, h, "WALL_INT")
            sh.text(x + w / 2, y + h / 2, "Toilets", 0.45)
        elif kind == "bay":
            sh.text(x + w / 2, y + h * 0.3, "OPEN OFFICE / RETAIL", 0.8)
            sh.text(x + w / 2, y + h * 0.3 - 1.2, f"{w * h:.0f} m² gross", 0.5)
            for xx in [x + i * 6.0 for i in range(1, int(w // 6.0) + 1)]:  # column grid
                for yy in (p.D, p.D + p.c):
                    sh.frect(xx - 0.25, yy - 0.25, 0.5, 0.5, "#555555")
            gl = 0.1
            for yy in (0.0, p.Dp):
                for d in (-gl, 0, gl):
                    sh.line((x + 0.3, yy + d), (x + w - 0.3, yy + d), "WINDOW")
        elif kind == "refuge":
            sh.rect(x, y, w, h, "WALL_INT")
            sh.text(x + w / 2, y + h / 2, f"REFUGE\n{w * h:.1f} m²", 0.5)
        elif kind == "fire_check":
            sh.text(x + w / 2, y + h / 2, "FIRE-CHECK FLOOR\n(open, kept empty)", min(0.6, w / 10))
        elif kind == "stilt":
            sh.text(x + p.L * 0.25, y + p.D / 2, "STILT PARKING", 0.9)
            for i in range(int(p.XL // 2.5)):
                sh.rect(0.3 + i * 2.5, 0.3, 2.4, 5.0, "DIM")
    if use == "residential":
        for k, u in enumerate(p.units):
            if refuge and k == refuge_unit:
                x, y, w, h = u.rect(p.Dp)
                sh.rect(x, y, w, h, "UNIT")
                sh.text(x + w / 2, y + h / 2, f"REFUGE AREA\n{w * h:.1f} m²", 0.6)
                continue
            unit_detail(sh, p, u, full=False)
            x, y, w, h = u.rect(p.Dp)
            ty = -0.9 if u.row == "B" else p.Dp + 0.9
            sh.text(x + w / 2, ty, f"{u.module.utype}  {u.module.carpet:.1f} m²", 0.5)
    sh.rect(0, 0, p.L, p.Dp, "WALL_EXT")
    dim_h(sh, 0, p.L, -2.8)
    dim_v(sh, -2.0, 0, p.Dp)
    if p.XL > 0:
        dim_h(sh, 0, p.XL, p.Dp + 2.4)
    dim_h(sh, p.XL, p.XL + p.wc, p.Dp + 2.4)
    if p.L - p.XL - p.wc > 0:
        dim_h(sh, p.XL + p.wc, p.L, p.Dp + 2.4)
    return sh


def unit_sheet(p: Plate, title: str) -> Sheet:
    sh = Sheet(title)
    seen = []
    ox = 0.0
    for u in p.units:
        key = (u.module.utype, u.module.variant)
        if u.row != "B" or key in seen:
            continue
        seen.append(key)
        dx = ox - u.x0
        unit_detail(sh, p, u, ox=dx, oy=0.0, full=True)
        sh.text(ox + u.module.W / 2, -1.8, f"{u.module.utype} ({u.module.variant})  carpet {u.module.carpet:.1f} m²", 0.55)
        dim_h(sh, ox, ox + u.module.W, u.module.D + 1.2)
        ox += u.module.W + 5.0
    return sh


# ------------------------------------------------------------------ elevations / section
def _side_features(p: Plate, side: str, use: str, refuge: bool, refuge_unit):
    """Features on a plate side: list of (a, b, kind) along the side (plate coords)."""
    feats = []
    E = 1e-6
    if use == "commercial":
        for kind, nm, (x, y, w, h), _ in floor_elements(p, "commercial"):
            if kind == "bay":
                if side in ("S", "N"):
                    feats.append((x + 0.3, x + w - 0.3, "glaze"))
                elif (side == "W" and x < E) or (side == "E" and abs(x + w - p.L) < E):
                    feats.append((0.6, p.Dp - 0.6, "glaze"))
        return feats
    if use in ("stilt", "fire_check"):
        return [(0.0, p.L if side in ("S", "N") else p.Dp, "open")]
    for k, u in enumerate(p.units):
        if refuge and k == refuge_unit:
            x, y, w, h = u.rect(p.Dp)
            if (side == "S" and u.row == "B") or (side == "N" and u.row == "A"):
                feats.append((x, x + w, "refuge"))
            continue
        for nm, cls, x, y, w, h in u.rooms(p.Dp):
            on = {"S": y < E, "N": abs(y + h - p.Dp) < E, "W": x < E, "E": abs(x + w - p.L) < E}[side]
            if not on:
                continue
            a, b = (x, x + w) if side in ("S", "N") else (y, y + h)
            if cls == "balcony":
                feats.append((a, b, "balcony"))
            elif cls in ("bed", "living", "kitchen"):
                ww = min(1.8, 0.55 * (b - a))
                feats.append(((a + b) / 2 - ww / 2, (a + b) / 2 + ww / 2, "window"))
            elif cls in ("toilet", "utility"):
                feats.append(((a + b) / 2 - 0.3, (a + b) / 2 + 0.3, "vent"))
    for x, y, w, h in p.core["stair"]:
        on = {"S": y < E, "N": abs(y + h - p.Dp) < E, "W": x < E, "E": abs(x + w - p.L) < E}[side]
        if on:
            a, b = (x, x + w) if side in ("S", "N") else (y, y + h)
            feats.append(((a + b) / 2 - 0.3, (a + b) / 2 + 0.3, "stairglass"))
    return feats


SIDE_MAP = {0: {"S": "S", "N": "N", "W": "W", "E": "E"}, 1: {"S": "W", "N": "E", "W": "N", "E": "S"}}
VIEWS = {  # name: (site side facing viewer, view dir v, right-hand h)
    "Front elevation (road side)": ("S", (0, 1), (1, 0)),
    "Rear elevation": ("N", (0, -1), (-1, 0)),
    "Left side elevation": ("W", (1, 0), (0, -1)),
    "Right side elevation": ("E", (-1, 0), (0, 1)),
}


def _side_line(p: Plate, side: str):
    return {"S": ((0, 0), (p.L, 0)), "N": ((0, p.Dp), (p.L, p.Dp)),
            "W": ((0, 0), (0, p.Dp)), "E": ((p.L, 0), (p.L, p.Dp))}[side]


def elevation(model: dict, plates: Dict[str, Plate], view: str) -> Sheet:
    site_side, v, hvec = VIEWS[view]
    sh = Sheet(f"{model['name']} — {view}")
    col = FACADE.get(model["brief"]["style"], FACADE["contemporary"])
    items = []
    for t in model["towers"]:
        p = plates[t["plate"]]
        inv = {sv: pv for pv, sv in SIDE_MAP[t["rot"]].items()}
        pside = inv[site_side]
        a, b = _side_line(p, pside)
        sa, sb = to_site_pt(t, p, a), to_site_pt(t, p, b)
        ua, ub = sa[0] * hvec[0] + sa[1] * hvec[1], sb[0] * hvec[0] + sb[1] * hvec[1]
        depth = sa[0] * v[0] + sa[1] * v[1]
        items.append((depth, t, p, pside, ua, ub, sa, sb))
    items.sort(key=lambda q: -q[0])  # far first
    lab_rank = {id(q[1]): r for r, q in enumerate(sorted(items, key=lambda q: q[1]["id"]))}
    umin = min(min(q[4], q[5]) for q in items)
    umax = max(max(q[4], q[5]) for q in items)
    for depth, t, p, pside, ua, ub, sa, sb in items:
        u0, u1 = min(ua, ub), max(ua, ub)
        H = t["H"]
        sh.frect(u0, 0, u1 - u0, H + 1.0, col)
        sh.rect(u0, 0, u1 - u0, H + 1.0, "ELEV")
        sh.line((u0, H), (u1, H), "ELEV")
        # core mumty
        cx0, cx1 = (p.XL, p.XL + p.wc) if pside in ("S", "N") else (0.0, 0.0)
        side_len = p.L if pside in ("S", "N") else p.Dp

        def U(s):  # plate coordinate along side -> elevation u
            pa, pb = _side_line(p, pside)
            f = s / side_len
            q = (pa[0] + (pb[0] - pa[0]) * f, pa[1] + (pb[1] - pa[1]) * f)
            sp = to_site_pt(t, p, q)
            return sp[0] * hvec[0] + sp[1] * hvec[1]
        if pside in ("S", "N"):
            m0, m1 = sorted((U(cx0), U(cx1)))
        else:
            m0, m1 = (u0 + u1) / 2 - p.wc / 2, (u0 + u1) / 2 + p.wc / 2
        sh.frect(m0, H, m1 - m0, 3.2, col)
        sh.rect(m0, H, m1 - m0, 3.2, "ELEV")
        for fl in t["floors"]:
            z, h = fl["z"], fl["h"]
            if fl["level"] > 0:
                sh.line((u0, z), (u1, z), "FLOOR")
            for a, b, kind in _side_features(p, pside, fl["use"], fl["refuge"], t["refuge_unit"]):
                e0, e1 = sorted((U(a), U(b)))
                if kind == "window":
                    sh.frect(e0, z + 0.9, e1 - e0, 1.2, FILLS["glass"])
                    sh.rect(e0, z + 0.9, e1 - e0, 1.2, "ELEV")
                    sh.line(((e0 + e1) / 2, z + 0.9), ((e0 + e1) / 2, z + 2.1), "FLOOR")
                elif kind == "vent":
                    sh.rect(e0, z + 1.8, e1 - e0, 0.45, "ELEV")
                elif kind == "stairglass":
                    sh.frect(e0, z + 0.4, e1 - e0, h - 0.8, FILLS["glass"])
                    sh.rect(e0, z + 0.4, e1 - e0, h - 0.8, "ELEV")
                elif kind == "balcony":
                    sh.frect(e0, z + 0.9, e1 - e0, 1.3, FILLS["glass"])
                    sh.frect(e0, z, e1 - e0, 1.05, "#ffffff")
                    sh.rect(e0, z, e1 - e0, 1.05, "RAIL")
                    for k in range(1, int((e1 - e0) / 0.6)):
                        sh.line((e0 + k * 0.6, z + 0.1), (e0 + k * 0.6, z + 1.0), "RAIL")
                    sh.rect(e0, z + 0.9, e1 - e0, 1.3, "ELEV")
                elif kind == "glaze":
                    sh.frect(e0, z + 0.3, e1 - e0, h - 0.8, FILLS["glass"])
                    sh.rect(e0, z + 0.3, e1 - e0, h - 0.8, "ELEV")
                    nmul = max(1, int((e1 - e0) / 1.5))
                    for k in range(1, nmul):
                        xx = e0 + k * (e1 - e0) / nmul
                        sh.line((xx, z + 0.3), (xx, z + h - 0.5), "FLOOR")
                elif kind == "open":
                    sh.frect(u0 + 0.01, z, u1 - u0 - 0.02, h - 0.2, "#ffffff")
                    ncol = max(2, int((u1 - u0) / 6) + 1)
                    for k in range(ncol):
                        xx = u0 + k * (u1 - u0 - 0.5) / (ncol - 1)
                        sh.frect(xx, z, 0.5, h - 0.2, "#9a9a9a")
                elif kind == "refuge":
                    sh.frect(e0, z, e1 - e0, h, "#ffffff")
                    sh.rect(e0, z + 1.0, e1 - e0, 0.01, "RAIL")
                    sh.text((e0 + e1) / 2, z + h / 2, "REFUGE", 0.6)
        sh.text((u0 + u1) / 2, H + 4.8 + 2.2 * lab_rank[id(t)], f"{t['id']}  H {H:.2f} m", 1.1)
    sh.line((umin - 6, 0), (umax + 6, 0), "GROUND")
    tallest = max(model["towers"], key=lambda t: t["H"])
    for fl in tallest["floors"] + [{"z": tallest["H"], "level": "Roof"}]:
        sh.line((umin - 4.5, fl["z"]), (umin - 3.5, fl["z"]), "DIM")
        sh.text(umin - 5.0, fl["z"], f"+{fl['z']:.2f}", 0.55, "right")
    dim_v(sh, umax + 4, 0, tallest["H"], f"{tallest['H']:.2f} m")
    return sh


def section(model: dict, plates: Dict[str, Plate], rs: RuleSet) -> Sheet:
    t = max(model["towers"], key=lambda q: q["H"])
    p = plates[t["plate"]]
    sh = Sheet(f"{model['name']} — Section A-A through {t['id']} (across depth)")
    D = p.Dp
    bl = model["basement"]["levels"]
    bh = 3.3
    # basement
    s = model["site"]
    x0b, x1b = -12.0, D + 12.0
    for k in range(bl):
        zb = -(k + 1) * bh
        sh.frect(x0b, zb, x1b - x0b, bh, FILLS["basement"])
        sh.rect(x0b, zb, x1b - x0b, bh, "ELEV")
        sh.text(x0b + 3, zb + bh / 2, f"BASEMENT {k + 1}  parking", 0.6, "left")
    for fl in t["floors"]:
        z, h = fl["z"], fl["h"]
        sh.frect(0, z, D, 0.15, "#666666")
        sh.rect(0, z, D, h, "ELEV")
        # corridor walls
        sh.line((p.D, z + 0.15), (p.D, z + h), "WALL_INT")
        sh.line((p.D + p.c, z + 0.15), (p.D + p.c, z + h), "WALL_INT")
        lab = {"stilt": "STILT (parking)", "commercial": "COMMERCIAL", "residential": "RESIDENTIAL",
               "fire_check": "FIRE-CHECK FLOOR (open)"}[fl["use"]]
        if fl["refuge"]:
            lab += " + REFUGE"
        sh.text(D + 1.0, z + h / 2, f"L{fl['level']}  {lab}", 0.5, "left")
        sh.text(-1.0, z, f"+{z:.2f}", 0.5, "right")
        if fl["use"] != "stilt":
            sh.frect(-0.05, z + 0.9, 0.1, 1.2, FILLS["glass"])
            sh.frect(D - 0.05, z + 0.9, 0.1, 1.2, FILLS["glass"])
    sh.frect(0, t["H"], D, 0.15, "#666666")
    sh.rect(-0.1, t["H"], D + 0.2, 1.0, "ELEV")
    sh.text(-1.0, t["H"], f"+{t['H']:.2f}", 0.5, "right")
    sh.line((x0b - 4, 0), (x1b + 4, 0), "GROUND")
    dim_v(sh, x1b + 2, 0, t["H"], f"H {t['H']:.2f} m")
    dim_h(sh, 0, D, -bl * bh - 2.0 if bl else -2.0, f"{D:.2f}")
    return sh


# ------------------------------------------------------------------ 3D
def glb(model: dict, plates: Dict[str, Plate], path: str):
    import numpy as np
    import trimesh
    scene = trimesh.Scene()

    def hexrgba(h, a=255):
        h = h.lstrip("#")
        return [int(h[i:i + 2], 16) for i in (0, 2, 4)] + [a]
    col = hexrgba(FACADE.get(model["brief"]["style"], FACADE["contemporary"]))
    plot = Polygon(model["site"]["plot"])
    ground = trimesh.creation.extrude_polygon(plot, 0.2)
    ground.apply_translation([0, 0, -0.2])
    ground.visual.face_colors = hexrgba("#d9d4c7")
    scene.add_geometry(ground)
    for g in model["green"]:
        try:
            m = trimesh.creation.extrude_polygon(Polygon(g), 0.05)
            m.visual.face_colors = hexrgba(FILLS["green"])
            scene.add_geometry(m)
        except Exception:
            pass
    for t in model["towers"]:
        p = plates[t["plate"]]
        for fl in t["floors"]:
            z, h = fl["z"], fl["h"]
            if fl["use"] in ("stilt", "fire_check"):
                core = [to_site_pt(t, p, q) for q in [(p.XL, 0), (p.XL + p.wc, 0), (p.XL + p.wc, p.Dp), (p.XL, p.Dp)]]
                m = trimesh.creation.extrude_polygon(Polygon(core), h)
                m.apply_translation([0, 0, z])
                m.visual.face_colors = col
                scene.add_geometry(m)
                continue
            body = trimesh.creation.box(extents=[t["w"] - 0.1, t["d"] - 0.1, h - 0.25])
            body.apply_translation([t["x"] + t["w"] / 2, t["y"] + t["d"] / 2, z + (h - 0.25) / 2 + 0.25])
            glazed = fl["use"] == "commercial"
            body.visual.face_colors = hexrgba(FILLS["glass"]) if glazed else col
            scene.add_geometry(body)
            slab = trimesh.creation.box(extents=[t["w"] + 0.2, t["d"] + 0.2, 0.25])
            slab.apply_translation([t["x"] + t["w"] / 2, t["y"] + t["d"] / 2, z + 0.125])
            slab.visual.face_colors = hexrgba("#9e9e9e")
            scene.add_geometry(slab)
            if not glazed:  # window bands on all four sides
                for side in ("S", "N", "W", "E"):
                    for a, b, kind in _side_features(p, side, fl["use"], fl["refuge"], t["refuge_unit"]):
                        if kind not in ("window", "balcony", "stairglass"):
                            continue
                        pa, pb = _side_line(p, side)
                        L = p.L if side in ("S", "N") else p.Dp
                        qa = (pa[0] + (pb[0] - pa[0]) * a / L, pa[1] + (pb[1] - pa[1]) * a / L)
                        qb = (pa[0] + (pb[0] - pa[0]) * b / L, pa[1] + (pb[1] - pa[1]) * b / L)
                        sa, sb = np.array(to_site_pt(t, p, qa)), np.array(to_site_pt(t, p, qb))
                        mid = (sa + sb) / 2
                        ln = np.linalg.norm(sb - sa)
                        if ln < 0.2:
                            continue
                        hh = 1.2 if kind == "window" else (h - 0.8 if kind == "stairglass" else 2.0)
                        z0 = z + (0.9 if kind == "window" else 0.4)
                        dvec = (sb - sa) / ln
                        out = np.array([dvec[1], -dvec[0]])
                        cen = np.array([t["x"] + t["w"] / 2, t["y"] + t["d"] / 2])
                        if np.dot(mid - cen, out) < 0:
                            out = -out
                        bx = trimesh.creation.box(extents=[ln, 0.12, hh])
                        ang = math.atan2(dvec[1], dvec[0])
                        bx.apply_transform(trimesh.transformations.rotation_matrix(ang, [0, 0, 1]))
                        bx.apply_translation([mid[0] + out[0] * 0.02, mid[1] + out[1] * 0.02, z0 + hh / 2])
                        bx.visual.face_colors = hexrgba("#4f7f99" if kind != "balcony" else "#7fa7bb")
                        scene.add_geometry(bx)
        roof = trimesh.creation.box(extents=[p.wc, p.Dp if t["rot"] == 0 else p.wc, 3.2])
        cx, cy = to_site_pt(t, p, (p.XL + p.wc / 2, p.Dp / 2))
        if t["rot"] == 1:
            roof = trimesh.creation.box(extents=[p.Dp, p.wc, 3.2])
        roof.apply_translation([cx, cy, t["H"] + 1.6])
        roof.visual.face_colors = col
        scene.add_geometry(roof)
    scene.apply_transform(trimesh.transformations.rotation_matrix(-math.pi / 2, [1, 0, 0]))  # z-up -> y-up (glTF)
    scene.export(path)


# ------------------------------------------------------------------ option output
def render_option(model: dict, plates: Dict[str, Plate], rs: RuleSet, rows: List[dict], met: dict, odir: str) -> dict:
    files = {"png": [], "dxf": []}
    sub = (f"Rules: {model['rules_name']} | {met['towers']} tower(s) {', '.join(met['floors'])} | "
           f"units {met['units_total']} | {met['far']} | checks {met['checks_pass']}/{met['checks_total']} pass")
    sheets: List[Tuple[str, Sheet]] = [("01_site_plan", site_plan(model, plates, rs))]
    done = set()
    for t in model["towers"]:
        p = plates[t["plate"]]
        for fl in t["floors"]:
            key = (p.pid, fl["use"], fl["refuge"])
            if key in done:
                continue
            done.add(key)
            nm = {"stilt": "Stilt floor", "commercial": "Typical commercial floor",
                  "residential": "Typical residential floor", "fire_check": "Fire-check floor"}[fl["use"]]
            if fl["refuge"]:
                nm = f"Refuge floor (L{fl['level']})"
            towers_using = ", ".join(x["id"] for x in model["towers"] if x["plate"] == p.pid)
            sheets.append((f"02_plan_{p.pid}_{fl['use']}{'_refuge' if fl['refuge'] else ''}",
                           floor_plan(p, fl["use"], f"{model['name']} — {nm}, plate {p.pid} ({towers_using})",
                                      t["refuge_unit"], fl["refuge"], rs, t.get("refuge_area", 0.0))))
    for pid in sorted({t["plate"] for t in model["towers"]}):
        if plates[pid].units:
            sheets.append((f"03_units_{pid}", unit_sheet(plates[pid], f"{model['name']} — Unit plans, plate {pid}")))
    for i, view in enumerate(VIEWS):
        sheets.append((f"04_elev_{i + 1}", elevation(model, plates, view)))
    sheets.append(("05_section", section(model, plates, rs)))
    try:  # CAD drawing set: one DXF (mm, layers, blocks, dimensions, A1 layouts) and its plotted PDF
        from .cad import build_cad_set
        cs = build_cad_set(model, plates, rs, rows, met, odir)
        files.update(png=cs["png"], dxf=[cs["dxf"]], pdf=cs["pdf"], sheets=cs["sheets"])
    except Exception as e:  # never lose the drawings: fall back to the quick sheet renderer
        import traceback
        traceback.print_exc()
        files["cad_error"] = f"{type(e).__name__}: {e}"
        pdf_path = os.path.join(odir, "drawings.pdf")
        with PdfPages(pdf_path) as pdf:
            for fname, sh in sheets:
                fig = to_mpl(sh, sub)
                png = os.path.join(odir, fname + ".png")
                fig.savefig(png, dpi=110)
                pdf.savefig(fig)
                plt.close(fig)
                files["png"].append(png)
                dxf = os.path.join(odir, fname + ".dxf")
                to_dxf(sh, dxf)
                files["dxf"].append(dxf)
        files["pdf"] = pdf_path
    g = os.path.join(odir, "model.glb")
    try:  # detailed model from the plan geometry: interactive CAD viewer + glTF with shared floor meshes
        from .model3d import build_scene, write_glb, write_viewer
        scene3d = build_scene(model, plates, rows, met)
        files["viewer"] = write_viewer(scene3d, os.path.join(odir, "model3d.html"),
                                       f"{model['name']} · 3D · {model['rules_name'][:60]}")
        write_glb(scene3d, g)
    except Exception as e:  # never lose the 3D output: fall back to the massing model
        import traceback
        traceback.print_exc()
        files["viewer_error"] = f"{type(e).__name__}: {e}"
        glb(model, plates, g)
    files["glb"] = g
    # area statement + compliance CSV
    cp = os.path.join(odir, "compliance.csv")
    with open(cp, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["scope", "check", "clause", "required", "provided", "status"])
        w.writeheader()
        w.writerows(rows)
    files["compliance_csv"] = cp
    ap = os.path.join(odir, "area_statement.csv")
    with open(ap, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Item", "Value"])
        w.writerow(["Plot area (m2)", f"{model['site']['area']:.1f}"])
        for k, v in met.items():
            w.writerow([k, v])
        for t in model["towers"]:
            w.writerow([f"{t['id']} plate/floors/height", f"{t['plate']} / {len(t['floors'])} levels / {t['H']:.2f} m"])
    files["area_csv"] = ap
    return files
