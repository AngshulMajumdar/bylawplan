"""3D building model for the interactive CAD viewer (and the GLB download).

The model is derived from the same plan geometry as the CAD drawings (cad.draw_plan): wall poché polygons
with door and window openings cut, cores, columns. Each distinct floor (plate x use x refuge x storey height)
becomes one template mesh, instanced at every level of every tower that uses it. Coordinates: metres, z up,
site coordinates (x east-ish along the plot's first edge, as in the site plan)."""
from __future__ import annotations

import base64
import json
import math
import os
from typing import Dict, List, Tuple

import mapbox_earcut as earcut
import numpy as np
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from . import cad
from .model import to_site_pt
from .plate import Plate

SLAB = 0.15
MATERIALS = {  # name: colour, opacity, roughness, layer
    "wall": ("#e9e4da", 1.0, 0.9, "Walls"),
    "core": ("#b9b5ad", 1.0, 0.95, "Cores"),
    "slab": ("#cfcac0", 1.0, 0.9, "Slabs"),
    "column": ("#a9a59d", 1.0, 0.9, "Columns"),
    "glass": ("#7fb3d5", 0.38, 0.05, "Glazing"),
    "rail": ("#9fc7df", 0.45, 0.1, "Glazing"),
    "frame": ("#4a4f55", 1.0, 0.6, "Glazing"),
    "roof": ("#bdb7aa", 1.0, 0.95, "Roof"),
    "refuge": ("#e8b45c", 1.0, 0.8, "Walls"),
    "ground": ("#c9c3b4", 1.0, 1.0, "Site"),
    "paving": ("#d8d3c7", 1.0, 1.0, "Paving"),
    "green": ("#86a96a", 1.0, 1.0, "Landscape"),
    "road": ("#55585c", 1.0, 1.0, "Roads"),
    "basement": ("#8b8f96", 0.30, 0.9, "Basement"),
    "trunk": ("#7a5a3a", 1.0, 1.0, "Trees"),
    "crown": ("#5f8f4a", 1.0, 1.0, "Trees"),
}


# ---------------------------------------------------------------------------- mesh building
class Mesh:
    """Triangle soup per material (non-indexed, so flat normals come for free)."""

    def __init__(self):
        self.tri: Dict[str, List[float]] = {}

    def add_tris(self, mat: str, pts: np.ndarray):
        self.tri.setdefault(mat, []).extend(np.asarray(pts, dtype=np.float32).ravel().tolist())

    def extrude(self, mat: str, g, z0: float, z1: float, caps: bool = True):
        if g is None or g.is_empty or z1 - z0 < 1e-6:
            return
        for poly in cad.polys(g):
            if poly.area < 1e-5:
                continue
            poly = poly.buffer(0)
            for q in cad.polys(poly):
                self._prism(mat, q, z0, z1, caps)

    def _prism(self, mat, poly: Polygon, z0, z1, caps):
        rings = [np.asarray(poly.exterior.coords)[:-1]] + [np.asarray(r.coords)[:-1] for r in poly.interiors]
        rings = [r for r in rings if len(r) >= 3]
        if not rings:
            return
        if caps:
            verts = np.vstack(rings)
            ends = np.cumsum([len(r) for r in rings]).astype(np.uint32)
            idx = earcut.triangulate_float64(verts.astype(np.float64), ends).reshape(-1, 3)
            if len(idx):
                top = np.column_stack([verts, np.full(len(verts), z1)])
                bot = np.column_stack([verts, np.full(len(verts), z0)])
                ccw = poly.exterior.is_ccw
                t_idx = idx if ccw else idx[:, ::-1]
                self.add_tris(mat, top[t_idx])
                self.add_tris(mat, bot[t_idx[:, ::-1]])
        for k, r in enumerate(rings):
            ccw = LineString(np.vstack([r, r[:1]])).is_ccw if False else _ccw(r)
            outward = ccw if k == 0 else not ccw  # exterior ccw -> edges' right side is outside
            a = r
            b = np.roll(r, -1, axis=0)
            if not outward:
                a, b = b, a
            q = np.stack([np.column_stack([a, np.full(len(a), z0)]), np.column_stack([b, np.full(len(a), z0)]),
                          np.column_stack([b, np.full(len(a), z1)]), np.column_stack([a, np.full(len(a), z1)])],
                         axis=1)
            tris = np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]], axis=1).reshape(-1, 3, 3)
            self.add_tris(mat, tris)

    def box(self, mat, x0, y0, x1, y1, z0, z1):
        self.extrude(mat, box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), z0, z1)

    def pack(self) -> Dict[str, str]:
        return {m: base64.b64encode(np.asarray(v, dtype=np.float32).tobytes()).decode() for m, v in self.tri.items() if v}


def _ccw(r) -> bool:
    x, y = r[:, 0], r[:, 1]
    return float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y)) > 0


class _Null:
    """Stands in for cad.Draw: plan geometry is computed, nothing is written."""

    s = 100

    class _Ref:
        class _D:
            pass

        def __init__(self):
            self.dxf = self._D()

    def __getattr__(self, name):
        return lambda *a, **k: _Null._Ref()


# ---------------------------------------------------------------------------- one floor
def floor_template(p: Plate, use: str, refuge: bool, refuge_unit, refuge_area: float, h: float) -> Mesh:
    pb = cad.draw_plan(_Null(), p, use, refuge_unit, refuge, refuge_area, furniture=False, grid=True)
    M = Mesh()
    zt = h  # walls run from the slab top to the next slab's underside (this floor's top)
    M.extrude("slab", box(0, 0, p.L, p.Dp), 0.0, SLAB)
    W = pb.W
    rcc = getattr(pb, "rcc", Polygon())
    Wc = W.intersection(rcc) if not rcc.is_empty else Polygon()
    Wb = W.difference(rcc) if not rcc.is_empty else W
    M.extrude("refuge" if (refuge and use == "residential" and False) else "wall", Wb, SLAB, zt)
    M.extrude("core", Wc, SLAB, zt)
    M.extrude("column", getattr(pb, "columns", Polygon()), SLAB, zt)
    sill, head = (0.9, 2.1) if use == "residential" else (0.15, max(2.4, h - 0.75))

    def opening(o, a, b, c, t, z_lo, z_hi, glass: bool, frame=True):
        """wall below z_lo and above z_hi across the opening; glass pane between."""
        if o == "h":
            x0, x1, y0, y1 = a, b, c - t / 2, c + t / 2
        else:
            x0, x1, y0, y1 = c - t / 2, c + t / 2, a, b
        if z_lo > 1e-3:
            M.box("wall", x0, y0, x1, y1, SLAB, SLAB + z_lo)
        if SLAB + z_hi < zt - 1e-3:
            M.box("wall", x0, y0, x1, y1, SLAB + z_hi, zt)
        if glass:
            g = 0.012
            if o == "h":
                M.box("glass", x0, c - g, x1, c + g, SLAB + z_lo, SLAB + z_hi)
                if frame:
                    for xx in (x0, x1, (x0 + x1) / 2):
                        M.box("frame", xx - 0.03, c - 0.04, xx + 0.03, c + 0.04, SLAB + z_lo, SLAB + z_hi)
                    M.box("frame", x0, c - 0.04, x1, c + 0.04, SLAB + z_lo, SLAB + z_lo + 0.05)
            else:
                M.box("glass", c - g, y0, c + g, y1, SLAB + z_lo, SLAB + z_hi)
                if frame:
                    for yy in (y0, y1, (y0 + y1) / 2):
                        M.box("frame", c - 0.04, yy - 0.03, c + 0.04, yy + 0.03, SLAB + z_lo, SLAB + z_hi)
                    M.box("frame", c - 0.04, y0, c + 0.04, y1, SLAB + z_lo, SLAB + z_lo + 0.05)

    for wd in pb.windows:
        mid = (wd["a"] + wd["b"]) / 2
        t = pb.thickness(mid if wd["o"] == "h" else wd["c"], wd["c"] if wd["o"] == "h" else mid, wd["o"])
        opening(wd["o"], wd["a"], wd["b"], wd["c"], t, sill, head, True)
    for d in pb.doors + pb.lift_doors:
        t = pb.thickness(d["x"], d["y"], d["o"])
        c, m = (d["y"], d["x"]) if d["o"] == "h" else (d["x"], d["y"])
        opening(d["o"], m - d["w"] / 2, m + d["w"] / 2, c, t, 0.0, 2.1, False)
    for d in pb.sliders:
        t = pb.thickness(d["x"], d["y"], d["o"])
        c, m = (d["y"], d["x"]) if d["o"] == "h" else (d["x"], d["y"])
        opening(d["o"], m - d["w"] / 2, m + d["w"] / 2, c, t, 0.0, 2.25, True)
    # balconies: glass railing on the open edge, thin slab edge upstand
    E = 1e-6
    for sp in pb.spaces:
        if sp["cls"] == "balcony":
            x, y, w, hh = sp["rect"]
            fy = 0.0 if abs(y) < E else p.Dp
            yi = fy + (0.05 if fy == 0.0 else -0.05)
            M.box("rail", x + 0.05, min(fy, yi), x + w - 0.05, max(fy, yi), SLAB, SLAB + 1.05)
            M.box("frame", x + 0.05, min(fy, yi), x + w - 0.05, max(fy, yi), SLAB + 1.0, SLAB + 1.07)
    # stairs: flights as stepped solids (gives the core its read in section cuts)
    for sp in pb.spaces:
        if sp["cls"] == "stair" and sp["rect"]:
            _stair3d(M, sp["rect"], zt)
    return M


def _stair3d(M: Mesh, r, h):
    x, y, w, d = r
    g = 0.1
    x, y, w, d = x + g, y + g, w - 2 * g, d - 2 * g
    vertical = d >= w
    L, S = (d, w) if vertical else (w, d)
    fw = (S - 0.1) / 2
    land = min(max(fw, 1.0), L * 0.3)
    n = max(3, int((L - 2 * land) / 0.3))
    run = n * 0.3
    s0 = (L - run) / 2
    rise = (h - SLAB) / (2 * n + 2)

    def B(u0, u1, v0, v1, z0, z1):
        if vertical:
            M.box("core", x + v0, y + u0, x + v1, y + u1, z0, z1)
        else:
            M.box("core", x + u0, y + v0, x + u1, y + v1, z0, z1)
    for i in range(n):  # flight 1 up along u, flight 2 back down the other half
        B(s0 + i * 0.3, s0 + (i + 1) * 0.3, 0, fw, SLAB, SLAB + (i + 1) * rise)
        B(s0 + run - (i + 1) * 0.3, s0 + run - i * 0.3, fw + 0.1, S, SLAB, SLAB + (n + 1 + i + 1) * rise)
    B(s0 + run, L, 0, S, SLAB + (n + 1) * rise - 0.15, SLAB + (n + 1) * rise)  # mid landing


# ---------------------------------------------------------------------------- scene
def _affine(t, p) -> List[float]:
    o = to_site_pt(t, p, (0.0, 0.0))
    ex = to_site_pt(t, p, (1.0, 0.0))
    ey = to_site_pt(t, p, (0.0, 1.0))
    return [ex[0] - o[0], ex[1] - o[1], ey[0] - o[0], ey[1] - o[1], o[0], o[1]]  # [a b c d tx ty]


def build_scene(model: dict, plates: Dict[str, Plate], rows: List[dict] = None, met: dict = None) -> dict:
    templates: Dict[str, Mesh] = {}
    instances = []
    towers_meta = []
    roofs: Dict[str, Mesh] = {}
    for t in model["towers"]:
        roof = roofs.setdefault(t["id"], Mesh())
        p = plates[t["plate"]]
        A = _affine(t, p)
        units = {}
        for fl in t["floors"]:
            key = f"{p.pid}|{fl['use']}|{int(bool(fl['refuge']))}|{fl['h']:.2f}"
            if key not in templates:
                templates[key] = floor_template(p, fl["use"], fl["refuge"], t["refuge_unit"], t.get("refuge_area", 0.0),
                                                fl["h"])
            instances.append({"t": key, "m": A, "z": round(fl["z"], 3), "tower": t["id"], "level": fl["level"],
                              "use": fl["use"], "refuge": bool(fl["refuge"]), "h": fl["h"]})
            if fl["use"] == "residential":
                for k, u in enumerate(p.units):
                    if fl["refuge"] and k == t["refuge_unit"]:
                        continue
                    units[u.module.utype] = units.get(u.module.utype, 0) + 1
        H = t["H"]
        fp = Polygon(t["footprint"])
        roof.extrude("roof", fp, H, H + SLAB)
        roof.extrude("wall", fp.difference(fp.buffer(-0.15, join_style=2)), H + SLAB, H + 1.1)
        cr = [cad.rect_poly(r) for r in p.core["stair"] + p.core["lift"] + p.core["lobby"]]
        if cr:
            bx = unary_union(cr).envelope
            mm = Polygon([to_site_pt(t, p, c) for c in list(bx.exterior.coords)[:-1]])
            roof.extrude("core", mm, H + SLAB, H + 3.2)
            roof.extrude("roof", mm.buffer(0.3, join_style=2), H + 3.2, H + 3.35)
        towers_meta.append({"id": t["id"], "plate": p.pid, "H": round(H, 2), "floors": len(t["floors"]),
                            "label": f"{'S' if t['stilt'] else 'G'}+{len(t['floors']) - 1}", "units": units,
                            "flats": sum(units.values()), "L": round(p.L, 2), "D": round(p.Dp, 2),
                            "footprint": round(fp.area, 1), "stilt": t["stilt"], "rot": t["rot"],
                            "refuge_levels": [fl["level"] for fl in t["floors"] if fl["refuge"]],
                            "bbox": list(fp.bounds)})
    site = model["site"]
    plot = Polygon(site["plot"])
    S = Mesh()
    S.extrude("ground", plot, -0.12, 0.0)
    for g in model.get("hardscape", []):
        S.extrude("paving", Polygon(g).intersection(plot), 0.0, 0.03)
    for g in model.get("green", []):
        S.extrude("green", Polygon(g).intersection(plot), 0.0, 0.06)
    roads = []
    for e in site["edges"]:
        if e["kind"] != "front":
            continue
        (ax, ay), (bx, by) = e["a"], e["b"]
        Ln = math.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / Ln, (by - ay) / Ln
        nx, ny = uy, -ux
        c = plot.centroid
        if (ax + nx - c.x) ** 2 + (ay + ny - c.y) ** 2 < (ax - c.x) ** 2 + (ay - c.y) ** 2:
            nx, ny = -nx, -ny
        w, ext = e["road"], 25.0
        A0, B0 = (ax - ux * ext, ay - uy * ext), (bx + ux * ext, by + uy * ext)
        rd = Polygon([A0, B0, (B0[0] + nx * w, B0[1] + ny * w), (A0[0] + nx * w, A0[1] + ny * w)])
        S.extrude("road", rd, -0.15, -0.02)
        roads.append({"width": w, "a": A0, "b": B0, "n": [nx, ny]})
    bas = model["basement"]
    B = Mesh()
    if bas["levels"] and bas["polygon"]:
        bp = Polygon(bas["polygon"])
        for k in range(bas["levels"]):
            B.extrude("basement", bp, -(k + 1) * 3.3, -(k + 1) * 3.3 + 0.2)
        B.extrude("basement", bp.difference(bp.buffer(-0.3, join_style=2)), -bas["levels"] * 3.3, -0.12)
    trees = []
    for g in model.get("green", []):
        gp = Polygon(g).intersection(plot).buffer(-1.5)
        if gp.is_empty:
            continue
        x0, y0, x1, y1 = gp.bounds
        step = 7.0
        k = 0
        yy = y0
        while yy <= y1:
            xx = x0 + (step / 2 if k % 2 else 0)
            while xx <= x1:
                if gp.contains(Point(xx, yy)):
                    trees.append([round(xx, 2), round(yy, 2), round(0.8 + 0.4 * ((xx * 7 + yy * 3) % 1), 2)])
                xx += step
            yy += step * 0.866
            k += 1
    # setback / plot lines (drawn as CAD overlays)
    lines = {"plot": [list(c) for c in site["plot"]]}
    hs = [t["H"] for t in model["towers"]]
    summary = {"name": model["name"], "rules": model["rules_name"], "plot_area": round(site["area"], 1),
               "towers": len(model["towers"]), "basements": bas["levels"],
               "heights": hs, "far": (met or {}).get("far", ""), "coverage": (met or {}).get("coverage", ""),
               "checks": f"{(met or {}).get('checks_pass', '?')}/{(met or {}).get('checks_total', '?')}",
               "units": (met or {}).get("units", {})}
    x0, y0, x1, y1 = plot.bounds
    return {"version": 1, "materials": {k: {"color": v[0], "opacity": v[1], "rough": v[2], "layer": v[3]}
                                        for k, v in MATERIALS.items()},
            "templates": {k: m.pack() for k, m in templates.items()}, "instances": instances,
            "static": dict({"Site": S.pack(), "Basement": B.pack()}, **{f"Roof|{k}": m.pack() for k, m in roofs.items()}),
            "trees": trees, "lines": lines, "roads": roads, "towers": towers_meta, "summary": summary,
            "extent": [x0, y0, x1, y1, max(hs or [10]) + 4], "north": site.get("north", [0, 1])}


# ---------------------------------------------------------------------------- outputs
_STATIC = os.path.join(os.path.dirname(__file__), "static")


CDN = "https://cdn.jsdelivr.net/npm/three@0.170.0/"


def write_viewer(scene: dict, path: str, title: str = "BylawPlan 3D", cdn: bool = False):
    """Self-contained HTML (three.js inlined as data-URL modules): works offline, in the Space and as a file.
    cdn=True loads three.js r170 from jsDelivr instead (for hosts whose content policy blocks data: scripts)."""
    def mod(name):
        with open(os.path.join(_STATIC, name), "rb") as fh:
            return "data:text/javascript;base64," + base64.b64encode(fh.read()).decode()
    html = open(os.path.join(_STATIC, "viewer3d.html"), encoding="utf-8").read()
    if cdn:
        imap = json.dumps({"imports": {"three": CDN + "build/three.module.min.js",
                                       "three/addons/controls/OrbitControls.js": CDN + "examples/jsm/controls/OrbitControls.js"}})
    else:
        imap = json.dumps({"imports": {"three": mod("three.module.min.js"),
                                       "three/addons/controls/OrbitControls.js": mod("OrbitControls.js")}})
    html = html.replace("__IMPORTMAP__", imap).replace("__TITLE__", title)
    html = html.replace("__SCENE__", json.dumps(scene, separators=(",", ":")).replace("</", "<\\/"))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return path


def write_glb(scene: dict, path: str):
    """Same geometry as the viewer, as glTF (floor templates shared between levels)."""
    import trimesh
    sc = trimesh.Scene()
    mats = {k: trimesh.visual.material.PBRMaterial(
        name=k, baseColorFactor=[int(v["color"][i:i + 2], 16) for i in (1, 3, 5)] + [int(255 * v["opacity"])],
        roughnessFactor=v["rough"], metallicFactor=0.0, alphaMode="BLEND" if v["opacity"] < 1 else "OPAQUE")
        for k, v in scene["materials"].items()}

    def meshes(packed):
        out = {}
        for m, b64 in packed.items():
            v = np.frombuffer(base64.b64decode(b64), dtype=np.float32).reshape(-1, 3)
            f = np.arange(len(v)).reshape(-1, 3)
            tm = trimesh.Trimesh(vertices=v, faces=f, process=False)
            tm.visual = trimesh.visual.TextureVisuals(material=mats[m])
            out[m] = tm
        return out
    tmpl = {k: meshes(v) for k, v in scene["templates"].items()}
    zup = trimesh.transformations.rotation_matrix(-math.pi / 2, [1, 0, 0])
    for i, ins in enumerate(scene["instances"]):
        a, b, c, d, tx, ty = ins["m"]
        T = np.array([[a, c, 0, tx], [b, d, 0, ty], [0, 0, 1, ins["z"]], [0, 0, 0, 1]], dtype=float)
        for m, tm in tmpl[ins["t"]].items():
            sc.add_geometry(tm, geom_name=f"{ins['t']}|{m}", node_name=f"{ins['tower']}_L{ins['level']}_{m}_{i}",
                            transform=zup @ T)
    for grp, packed in scene["static"].items():
        for m, tm in meshes(packed).items():
            sc.add_geometry(tm, geom_name=f"{grp}|{m}", node_name=f"{grp}_{m}", transform=zup)
    sc.export(path)
    return path
