"""CAD drawing set (AutoCAD conventions).

One DXF (R2018, millimetres, $INSUNITS=4) per scheme:
  * model space at true 1:1 in mm: site plan, basement, every distinct floor plan, flat plans, four
    elevations (hidden lines removed), section through the tallest building;
  * AIA/NCS layers with colours, ISO-style linetypes (paper mm) and lineweights;
  * double-line walls cut for doors and windows, wall poché (brick hatch, RCC solid), door swings,
    sliding doors, windows, railings, dog-leg stairs, lifts, fixtures and furniture as blocks, room tags
    as attributed blocks, structural grid with bubbles and indicative columns;
  * associative DIMENSION entities in per-scale dimension styles (BP-50 ... BP-1000);
  * one A1 paper-space layout per sheet: border + attributed title block + locked, scaled viewport.
The same DXF is plotted to a multi-page vector PDF (and PNG previews) through ezdxf's drawing add-on."""
from __future__ import annotations

import datetime
import math
import os
from typing import Dict, List, Optional, Tuple

import ezdxf
from ezdxf import units as ezunits
from ezdxf.enums import TextEntityAlignment as TA
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.ops import nearest_points, unary_union

from .model import floor_elements, to_site_pt
from .plate import Plate

MM = 1000.0
PAPER = (841.0, 594.0)  # A1 landscape
VP_BOX = (25.0, 22.0, 712.0, 578.0)  # viewport area on the sheet (x0, y0, x1, y1), paper mm
SCALES = [20, 25, 50, 75, 100, 125, 150, 200, 250, 300, 400, 500, 750, 1000, 1250, 1500, 2000, 2500, 5000]

# name, ACI colour, linetype, lineweight (1/100 mm), plot
LAYERS = [
    ("A-WALL", 7, "Continuous", 50, True), ("A-WALL-PATT", 8, "Continuous", 9, True),
    ("A-WALL-CORE", 7, "Continuous", 50, True), ("A-DOOR", 3, "Continuous", 18, True),
    ("A-GLAZ", 4, "Continuous", 18, True), ("A-FLOR-STRS", 2, "Continuous", 18, True),
    ("A-FLOR-LIFT", 2, "Continuous", 18, True), ("A-FLOR-RAIL", 6, "Continuous", 18, True),
    ("A-FLOR-FIXT", 8, "Continuous", 13, True), ("A-FURN", 9, "Continuous", 9, True),
    ("A-AREA-IDEN", 7, "Continuous", 18, True), ("A-AREA-PATT", 254, "Continuous", 5, True),
    ("A-ANNO-DIMS", 1, "Continuous", 13, True), ("A-ANNO-TEXT", 7, "Continuous", 18, True),
    ("A-ANNO-SYMB", 7, "Continuous", 25, True), ("A-ANNO-TTLB", 7, "Continuous", 35, True),
    ("A-ANNO-NPLT", 6, "Continuous", 9, False), ("A-GRID", 8, "BP-CENTER", 13, True),
    ("A-GRID-IDEN", 7, "Continuous", 18, True), ("S-COLS", 7, "Continuous", 35, True),
    ("C-PROP", 1, "BP-PHANTOM", 50, True), ("C-PROP-SETB", 1, "BP-DASHED", 25, True),
    ("C-ROAD", 8, "Continuous", 25, True), ("C-ROAD-CNTR", 8, "BP-CENTER", 13, True),
    ("L-PLNT", 3, "Continuous", 13, True), ("C-PAVE", 8, "Continuous", 9, True),
    ("A-BASE", 5, "BP-HIDDEN", 25, True), ("A-BLDG", 7, "Continuous", 50, True),
    ("A-ELEV-OTLN", 7, "Continuous", 50, True), ("A-ELEV-FNSH", 8, "Continuous", 13, True),
    ("A-ELEV-GLAZ", 4, "Continuous", 13, True), ("A-ELEV-GRND", 7, "Continuous", 70, True),
    ("A-SECT-MCUT", 7, "Continuous", 70, True), ("A-SECT-BEYD", 8, "Continuous", 18, True),
    ("A-PKNG", 8, "Continuous", 13, True),
]
LINETYPES = {  # paper mm (PSLTSCALE=1)
    "BP-DASHED": [6.0, 4.0, -2.0], "BP-HIDDEN": [4.0, 2.5, -1.5],
    "BP-CENTER": [32.0, 24.0, -3.0, 2.0, -3.0], "BP-PHANTOM": [37.0, 24.0, -3.0, 2.0, -3.0, 2.0, -3.0],
}
T_EXT, T_INT, T_RCC = 0.23, 0.115, 0.20


def pick_scale(w_mm: float, h_mm: float) -> int:
    vw, vh = (VP_BOX[2] - VP_BOX[0]) * 0.96, (VP_BOX[3] - VP_BOX[1] - 14) * 0.95
    for s in SCALES:
        if w_mm / s <= vw and h_mm / s <= vh:
            return s
    return SCALES[-1]


# ====================================================================== document
class CadDoc:
    def __init__(self):
        doc = ezdxf.new("R2018", setup=True, units=ezunits.MM)
        hd = doc.header
        hd["$INSUNITS"], hd["$MEASUREMENT"], hd["$LUNITS"], hd["$LUPREC"] = 4, 1, 2, 0
        hd["$LWDISPLAY"], hd["$PSLTSCALE"], hd["$LTSCALE"] = 1, 1, 1.0
        for nm, pat in LINETYPES.items():
            doc.linetypes.add(nm, pattern=pat)
        for nm, col, lt, lw, plot in LAYERS:
            lay = doc.layers.add(nm, color=col, linetype=lt, lineweight=lw)
            if not plot:
                lay.dxf.plot = 0
        doc.styles.add("BP-TEXT", font="arial.ttf")
        doc.styles.add("BP-TITLE", font="arialbd.ttf")
        self.doc, self.msp = doc, doc.modelspace()
        self.dimstyles: set = set()
        self._blocks()
        self.next_x = 0.0  # model-space allocation (each drawing gets its own region)

    # ------------------------------------------------------------ styles and blocks
    def dimstyle(self, s: int) -> str:
        nm = f"BP-{s}"
        if nm not in self.dimstyles:
            ds = self.doc.dimstyles.new(nm)
            for k, v in dict(dimscale=float(s), dimtxt=2.0, dimtsz=1.2, dimasz=1.2, dimexo=1.5, dimexe=1.25,
                             dimgap=0.8, dimtad=1, dimdec=0, dimlfac=1.0, dimtih=0, dimtoh=0, dimclrd=1,
                             dimclre=1, dimclrt=7, dimtxsty="BP-TEXT", dimdle=0.0, dimatfit=3, dimtmove=2,
                             dimlwd=13, dimlwe=13).items():
                setattr(ds.dxf, k, v)
            self.dimstyles.add(nm)
        return nm

    def _blocks(self):
        d = self.doc
        b = d.blocks.new("BP-ROOMTAG")  # paper mm at 1:1, inserted at drawing scale
        for tag, y, h in (("NAME", 1.6, 2.5), ("AREA", -1.4, 2.0), ("DIMS", -4.0, 1.6)):
            b.add_attdef(tag, (0, y), dxfattribs={"height": h, "style": "BP-TEXT", "layer": "A-AREA-IDEN"}) \
                .set_placement((0, y), align=TA.MIDDLE_CENTER)
        b = d.blocks.new("BP-GRIDBUBBLE")
        b.add_circle((0, 0), 4.5, dxfattribs={"layer": "A-GRID-IDEN"})
        b.add_attdef("ID", (0, 0), dxfattribs={"height": 4.0, "style": "BP-TEXT", "layer": "A-GRID-IDEN"}) \
            .set_placement((0, 0), align=TA.MIDDLE_CENTER)
        b = d.blocks.new("BP-LEVEL")  # datum symbol, text to the left
        b.add_lwpolyline([(0, 0), (-2.0, 2.4), (2.0, 2.4)], close=True, dxfattribs={"layer": "A-ANNO-SYMB"})
        b.add_line((-2.0, 2.4), (-22.0, 2.4), dxfattribs={"layer": "A-ANNO-SYMB"})
        b.add_attdef("LEVEL", (-21.0, 3.4), dxfattribs={"height": 2.2, "style": "BP-TEXT", "layer": "A-ANNO-TEXT"}) \
            .set_placement((-21.0, 3.4), align=TA.BOTTOM_LEFT)
        b.add_attdef("NAME", (-21.0, 1.2), dxfattribs={"height": 1.6, "style": "BP-TEXT", "layer": "A-ANNO-TEXT"}) \
            .set_placement((-21.0, 1.2), align=TA.TOP_LEFT)
        b = d.blocks.new("BP-NORTH")
        b.add_circle((0, 0), 9.0, dxfattribs={"layer": "A-ANNO-SYMB"})
        b.add_lwpolyline([(0, 8.5), (3.5, -6), (0, -3), (-3.5, -6)], close=True, dxfattribs={"layer": "A-ANNO-SYMB"})
        b.add_hatch(color=7, dxfattribs={"layer": "A-ANNO-SYMB"}).paths.add_polyline_path(
            [(0, 8.5), (0, -3), (-3.5, -6)], is_closed=True)
        b.add_text("N", height=4.0, dxfattribs={"style": "BP-TEXT", "layer": "A-ANNO-TEXT"}) \
            .set_placement((0, 12.0), align=TA.MIDDLE_CENTER)
        b = d.blocks.new("BP-SECTMARK")
        b.add_circle((0, 0), 5.0, dxfattribs={"layer": "A-ANNO-SYMB"})
        b.add_lwpolyline([(-5, 0), (0, 7.5), (5, 0)], close=False, dxfattribs={"layer": "A-ANNO-SYMB"})
        b.add_hatch(color=7, dxfattribs={"layer": "A-ANNO-SYMB"}).paths.add_polyline_path(
            [(-5, 0), (0, 7.5), (5, 0)], is_closed=True)
        b.add_attdef("ID", (0, -0.5), dxfattribs={"height": 4.0, "style": "BP-TEXT", "layer": "A-ANNO-TEXT"}) \
            .set_placement((0, -1.0), align=TA.MIDDLE_CENTER)
        # fixtures (model mm, true size)
        b = d.blocks.new("BP-WC")  # 400 x 650, back at y=0
        b.add_lwpolyline([(-200, 0), (200, 0), (200, 170), (-200, 170)], close=True, dxfattribs={"layer": "A-FLOR-FIXT"})
        b.add_ellipse((0, 400), major_axis=(0, 240), ratio=0.7, dxfattribs={"layer": "A-FLOR-FIXT"})
        b = d.blocks.new("BP-BASIN")  # 500 x 420
        b.add_lwpolyline([(-250, 0), (250, 0), (250, 420), (-250, 420)], close=True, dxfattribs={"layer": "A-FLOR-FIXT"})
        b.add_ellipse((0, 220), major_axis=(180, 0), ratio=0.7, dxfattribs={"layer": "A-FLOR-FIXT"})
        b = d.blocks.new("BP-SHOWER")  # 900 x 900 tray
        b.add_lwpolyline([(-450, 0), (450, 0), (450, 900), (-450, 900)], close=True, dxfattribs={"layer": "A-FLOR-FIXT"})
        b.add_line((-450, 0), (450, 900), dxfattribs={"layer": "A-FLOR-FIXT"})
        b.add_line((450, 0), (-450, 900), dxfattribs={"layer": "A-FLOR-FIXT"})
        b.add_circle((0, 450), 40, dxfattribs={"layer": "A-FLOR-FIXT"})
        b = d.blocks.new("BP-SINK")  # 800 x 500
        b.add_lwpolyline([(-400, 40), (400, 40), (400, 520), (-400, 520)], close=True, dxfattribs={"layer": "A-FLOR-FIXT"})
        b.add_lwpolyline([(-340, 90), (40, 90), (40, 470), (-340, 470)], close=True, dxfattribs={"layer": "A-FLOR-FIXT"})
        b.add_circle((-150, 280), 30, dxfattribs={"layer": "A-FLOR-FIXT"})
        b = d.blocks.new("BP-HOB")  # 600 x 500
        b.add_lwpolyline([(-300, 40), (300, 40), (300, 540), (-300, 540)], close=True, dxfattribs={"layer": "A-FLOR-FIXT"})
        for cx, cy, r in ((-140, 180, 90), (140, 180, 70), (-140, 400, 70), (140, 400, 90)):
            b.add_circle((cx, cy), r, dxfattribs={"layer": "A-FLOR-FIXT"})
        for nm, bw in (("BP-BED2", 1800), ("BP-BED1", 1500)):
            b = d.blocks.new(nm)  # head at y=0
            b.add_lwpolyline([(-bw / 2, 0), (bw / 2, 0), (bw / 2, 2000), (-bw / 2, 2000)], close=True,
                             dxfattribs={"layer": "A-FURN"})
            b.add_line((-bw / 2, 700), (bw / 2, 700), dxfattribs={"layer": "A-FURN"})
            for sx in (-1, 1):
                b.add_lwpolyline([(sx * 100, 120), (sx * (bw / 2 - 100), 120), (sx * (bw / 2 - 100), 520),
                                  (sx * 100, 520)], close=True, dxfattribs={"layer": "A-FURN"})
        b = d.blocks.new("BP-SOFA")  # 2100 x 850, back at y=0
        b.add_lwpolyline([(-1050, 0), (1050, 0), (1050, 850), (-1050, 850)], close=True, dxfattribs={"layer": "A-FURN"})
        b.add_lwpolyline([(-850, 200), (850, 200), (850, 850), (-850, 850)], close=False, dxfattribs={"layer": "A-FURN"})
        for x in (-283, 283):
            b.add_line((x, 200), (x, 850), dxfattribs={"layer": "A-FURN"})
        b = d.blocks.new("BP-CAR")  # 1800 x 4500 outline
        b.add_lwpolyline([(-900, 300), (900, 300), (900, 4300), (-900, 4300)], close=True, dxfattribs={"layer": "A-PKNG"})
        b.add_lwpolyline([(-750, 1300), (750, 1300), (750, 2600), (-750, 2600)], close=True, dxfattribs={"layer": "A-PKNG"})
        # A1 sheet border + title block (paper mm)
        b = d.blocks.new("BP-A1")
        W, H = PAPER
        L = "A-ANNO-TTLB"
        b.add_lwpolyline([(0, 0), (W, 0), (W, H), (0, H)], close=True, dxfattribs={"layer": L, "lineweight": 13})
        b.add_lwpolyline([(20, 10), (W - 10, 10), (W - 10, H - 10), (20, H - 10)], close=True,
                         dxfattribs={"layer": L, "lineweight": 70})
        x0, x1 = 721.0, W - 10
        b.add_line((x0, 10), (x0, H - 10), dxfattribs={"layer": L, "lineweight": 50})
        rows = [10, 52, 74, 96, 150, 230, 330, 470, H - 10]
        for y in rows[1:-1]:
            b.add_line((x0, y), (x1, y), dxfattribs={"layer": L, "lineweight": 25})

        def att(tag, y, h, x=None, bold=False, align=TA.TOP_LEFT, default=""):
            a = b.add_attdef(tag, ((x or x0 + 4), y), text=default,
                             dxfattribs={"height": h, "style": "BP-TITLE" if bold else "BP-TEXT", "layer": "A-ANNO-TEXT"})
            a.set_placement(((x or x0 + 4), y), align=align)

        def lab(s, y, h=1.8):
            b.add_text(s, height=h, dxfattribs={"style": "BP-TEXT", "layer": "A-ANNO-TEXT"}) \
                .set_placement((x0 + 4, y), align=TA.TOP_LEFT)
        lab("SHEET NO.", 50)
        att("SHEETNO", 44, 11.0, bold=True)
        b.add_line((x0 + 72, 10), (x0 + 72, 52), dxfattribs={"layer": L, "lineweight": 25})
        b.add_text("REV.", height=1.8, dxfattribs={"style": "BP-TEXT", "layer": "A-ANNO-TEXT"}) \
            .set_placement((x0 + 76, 50), align=TA.TOP_LEFT)
        att("REV", 44, 8.0, x=x0 + 80, bold=True)
        lab("SCALE (A1)", 72)
        att("SCALE", 66.5, 4.0)
        b.add_line((x0 + 50, 52), (x0 + 50, 74), dxfattribs={"layer": L, "lineweight": 25})
        b.add_text("DATE", height=1.8, dxfattribs={"style": "BP-TEXT", "layer": "A-ANNO-TEXT"}) \
            .set_placement((x0 + 54, 72), align=TA.TOP_LEFT)
        att("DATE", 66.5, 3.2, x=x0 + 54)
        lab("DRAWN / CHECKED", 94)
        att("DRAWN", 88.5, 2.6)
        lab("DRAWING TITLE", 148)
        att("TITLE1", 141, 4.2, bold=True)
        att("TITLE2", 133, 3.0)
        att("TITLE3", 126, 3.0)
        lab("PROJECT", 228)
        att("PROJECT", 221, 3.6, bold=True)
        att("SITE", 213, 2.6)
        att("SCHEME", 206, 2.6)
        att("RULES", 199, 2.2)
        att("RULES2", 194, 2.2)
        att("CHECKS", 186, 2.6)
        lab("NOTES", 328)
        notes = ["1. All dimensions in millimetres; levels in metres.", "2. Do not scale. Use written dimensions.",
                 "3. Generated scheme design: verify against the", "    current bylaws, site survey and fire NOC.",
                 "4. Structural grid and column sizes indicative;", "    to the structural engineer's design.",
                 "5. Areas: carpet = internal room areas excl.", "    balconies; FAR areas per the rule set.",
                 "6. Layers follow AIA/NCS naming (A-, C-, L-, S-)."]
        for i, s in enumerate(notes):
            lab(s, 320 - i * 5.2, 2.0)
        lab("STATUS", 468)
        att("STATUS", 460, 3.4, bold=True)
        att("STATUS2", 453, 2.4)
        b.add_text("bylawplan", height=7.0, dxfattribs={"style": "BP-TITLE", "layer": "A-ANNO-TEXT"}) \
            .set_placement((x0 + 4, H - 16), align=TA.TOP_LEFT)
        b.add_text("constraint-solved scheme design", height=2.4, dxfattribs={"style": "BP-TEXT", "layer": "A-ANNO-TEXT"}) \
            .set_placement((x0 + 4, H - 27), align=TA.TOP_LEFT)
        att("LEGEND1", H - 40, 2.2)
        att("LEGEND2", H - 45, 2.2)

    def region(self, w_m: float, h_m: float) -> Tuple[float, float]:
        """Model-space origin (mm) for a new drawing of size w x h metres (drawings laid out in a row)."""
        ox = self.next_x
        self.next_x += (w_m + 60.0) * MM
        return ox, 0.0


# ====================================================================== drawing helper
class Draw:
    """Writes one drawing into model space: metres in, mm out, annotation sized for scale s."""

    def __init__(self, cad: CadDoc, ox: float, oy: float, s: int, rot: float = 0.0):
        self.cad, self.msp, self.ox, self.oy, self.s = cad, cad.msp, ox, oy, s
        self.bb = [math.inf, math.inf, -math.inf, -math.inf]

    def P(self, x, y):
        X, Y = self.ox + x * MM, self.oy + y * MM
        b = self.bb
        b[0], b[1], b[2], b[3] = min(b[0], X), min(b[1], Y), max(b[2], X), max(b[3], Y)
        return (X, Y)

    def line(self, a, b, layer, **kw):
        self.msp.add_line(self.P(*a), self.P(*b), dxfattribs={"layer": layer, **kw})

    def pline(self, pts, layer, closed=True, **kw):
        pts = list(pts)
        if len(pts) >= 2:
            self.msp.add_lwpolyline([self.P(*p) for p in pts], close=closed, dxfattribs={"layer": layer, **kw})

    def rect(self, x, y, w, h, layer, **kw):
        self.pline([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], layer, **kw)

    def circle(self, c, r, layer):
        self.msp.add_circle(self.P(*c), r * MM, dxfattribs={"layer": layer})

    def arc(self, c, r, a0, a1, layer):
        self.msp.add_arc(self.P(*c), r * MM, a0, a1, dxfattribs={"layer": layer})

    def geom(self, g, layer, **kw):
        """Outline of any shapely geometry."""
        if g is None or g.is_empty:
            return
        if g.geom_type in ("Polygon",):
            self.pline(list(g.exterior.coords)[:-1], layer, **kw)
            for r in g.interiors:
                self.pline(list(r.coords)[:-1], layer, **kw)
        elif g.geom_type in ("LineString", "LinearRing"):
            self.pline(list(g.coords), layer, closed=False, **kw)
        elif hasattr(g, "geoms"):
            for q in g.geoms:
                self.geom(q, layer, **kw)

    def hatch(self, g, layer, pattern="SOLID", pscale=1.0, color=None, angle=0.0):
        polys = [g] if g.geom_type == "Polygon" else [q for q in getattr(g, "geoms", []) if q.geom_type == "Polygon"]
        for q in polys:
            if q.is_empty or q.area < 1e-6:
                continue
            h = self.msp.add_hatch(color=color if color is not None else 256, dxfattribs={"layer": layer})
            if pattern != "SOLID":
                h.set_pattern_fill(pattern, scale=pscale * self.s / 100.0, angle=angle)
            h.paths.add_polyline_path([self.P(*p) for p in list(q.exterior.coords)[:-1]], is_closed=True, flags=1)
            for r in q.interiors:
                h.paths.add_polyline_path([self.P(*p) for p in list(r.coords)[:-1]], is_closed=True, flags=16)

    def text(self, x, y, s, h=2.5, align="MC", layer="A-ANNO-TEXT", rot=0.0, bold=False):
        al = {"MC": TA.MIDDLE_CENTER, "ML": TA.MIDDLE_LEFT, "MR": TA.MIDDLE_RIGHT, "BL": TA.BOTTOM_LEFT,
              "BC": TA.BOTTOM_CENTER, "TL": TA.TOP_LEFT, "TC": TA.TOP_CENTER}[align]
        lines = str(s).split("\n")
        hh = h * self.s
        for i, ln in enumerate(lines):
            dy = (len(lines) - 1) / 2 * 1.5 - i * 1.5
            pt = self.P(x, y + dy * hh / MM)
            self.msp.add_text(ln, height=hh, rotation=rot,
                              dxfattribs={"layer": layer, "style": "BP-TITLE" if bold else "BP-TEXT"}) \
                .set_placement(pt, align=al)

    def insert(self, name, x, y, scale=None, rot=0.0, attribs=None, layer="A-ANNO-SYMB"):
        sc = self.s if scale is None else scale
        ref = self.msp.add_blockref(name, self.P(x, y), dxfattribs={"xscale": sc, "yscale": sc, "rotation": rot,
                                                                     "layer": layer})
        if attribs:
            ref.add_auto_attribs(attribs)
        return ref

    def fixture(self, name, x, y, rot=0.0):
        """True-size block (mm) at metres position."""
        return self.insert(name, x, y, scale=1.0, rot=rot, layer="A-FLOR-FIXT")

    def dim(self, p1, p2, base, angle=None):
        """Linear dimension (angle 0 = horizontal, 90 = vertical) or aligned if angle is None."""
        if angle is None and (p2[0] < p1[0] - 1e-6 or (abs(p2[0] - p1[0]) <= 1e-6 and p2[1] < p1[1])):
            p1, p2 = p2, p1  # left-to-right / bottom-to-top keeps the dimension text upright
        a, b, c = self.P(*p1), self.P(*p2), self.P(*base)
        ds = self.cad.dimstyle(self.s)
        if angle is None:
            dist = math.hypot(c[0] - a[0], c[1] - a[1])
            # distance from base point to the measured line, signed
            vx, vy = b[0] - a[0], b[1] - a[1]
            L = math.hypot(vx, vy) or 1.0
            off = ((c[0] - a[0]) * (-vy) + (c[1] - a[1]) * vx) / L
            d = self.msp.add_aligned_dim(p1=a, p2=b, distance=off, dimstyle=ds, dxfattribs={"layer": "A-ANNO-DIMS"})
        else:
            d = self.msp.add_linear_dim(base=c, p1=a, p2=b, angle=angle, dimstyle=ds,
                                        dxfattribs={"layer": "A-ANNO-DIMS"})
        d.render()

    def chain(self, xs, y, horizontal=True, at=0.0):
        """Chain of dimensions between consecutive coordinates."""
        xs = sorted(set(round(v, 4) for v in xs))
        for a, b in zip(xs, xs[1:]):
            if b - a < 0.05:
                continue
            if horizontal:
                self.dim((a, at), (b, at), (a, y), 0)
            else:
                self.dim((at, a), (at, b), (y, a), 90)

    def level(self, x, z, name=""):
        self.insert("BP-LEVEL", x, z, attribs={"LEVEL": f"{'+' if z >= 0 else ''}{z:.3f}", "NAME": name})

    def bbox(self):
        return tuple(self.bb)


def rect_poly(r):
    x, y, w, h = r
    return box(x, y, x + w, y + h)


def polys(g):
    if g is None or g.is_empty:
        return []
    return [g] if g.geom_type == "Polygon" else [q for q in getattr(g, "geoms", []) if q.geom_type == "Polygon"]


def _shared_edge(a, b, minlen=0.75):
    """Shared edge of two rects: ('h'|'v', centre x, centre y, length)."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    E = 1e-6
    for xx in (ax + aw, ax):
        if abs(xx - bx) < E or abs(xx - (bx + bw)) < E:
            lo, hi = max(ay, by), min(ay + ah, by + bh)
            if hi - lo >= minlen - E:
                return ("v", xx, (lo + hi) / 2, hi - lo)
    for yy in (ay + ah, ay):
        if abs(yy - by) < E or abs(yy - (by + bh)) < E:
            lo, hi = max(ax, bx), min(ax + aw, bx + bw)
            if hi - lo >= minlen - E:
                return ("h", (lo + hi) / 2, yy, hi - lo)
    return None


# ====================================================================== plan geometry
class PlanBuilder:
    """Walls, openings and symbols of one floor (plate coordinates, metres)."""

    def __init__(self, footprint: Polygon):
        self.F = footprint
        self.spaces: List[dict] = []  # {poly, cls, name, rect, inset}
        self.doors: List[dict] = []
        self.windows: List[dict] = []
        self.sliders: List[dict] = []
        self.lift_doors: List[dict] = []
        self.open_perimeter: List[Polygon] = []  # parts of the perimeter left open (balconies, stilts)
        self.no_ext_wall = False

    def space(self, rect, cls, name, inset=T_INT / 2):
        self.spaces.append({"poly": rect_poly(rect), "cls": cls, "name": name, "rect": rect, "inset": inset})

    def build_walls(self, ext=T_EXT):
        insets = []
        for sp in self.spaces:
            q = sp["poly"].buffer(-sp["inset"], join_style=2) if sp["inset"] > 0 else sp["poly"]
            if not q.is_empty:
                insets.append(q)
        W = self.F.difference(unary_union(insets)) if insets else Polygon()
        if not self.no_ext_wall:
            band = self.F.difference(self.F.buffer(-ext, join_style=2))
            if self.open_perimeter:
                band = band.difference(unary_union(self.open_perimeter))
            W = W.union(band)
        self.W_solid = W.buffer(0)
        return self.W_solid

    def thickness(self, x, y, orient):
        if orient == "h":
            seg = LineString([(x, y - 0.5), (x, y + 0.5)])
        else:
            seg = LineString([(x - 0.5, y), (x + 0.5, y)])
        g = seg.intersection(self.W_solid)
        return max(g.length, 0.1) if not g.is_empty else 0.115

    def cut_openings(self):
        cuts = []
        for d in self.doors + self.sliders + self.lift_doors:
            w = d["w"]
            if d["o"] == "h":
                cuts.append(box(d["x"] - w / 2, d["y"] - 0.35, d["x"] + w / 2, d["y"] + 0.35))
            else:
                cuts.append(box(d["x"] - 0.35, d["y"] - w / 2, d["x"] + 0.35, d["y"] + w / 2))
        for wd in self.windows:
            a, b = wd["a"], wd["b"]
            if wd["o"] == "h":
                cuts.append(box(a, wd["c"] - 0.35, b, wd["c"] + 0.35))
            else:
                cuts.append(box(wd["c"] - 0.35, a, wd["c"] + 0.35, b))
        self.W = self.W_solid.difference(unary_union(cuts)) if cuts else self.W_solid
        return self.W


def _door_symbol(dr: Draw, pb: PlanBuilder, d: dict):
    """Leaf + 90 deg swing arc into the side d['side'] (+1/-1 along the wall normal)."""
    w, sg = d["w"], d["side"]
    t = pb.thickness(d["x"], d["y"], d["o"])
    if d["o"] == "h":
        face = d["y"] + sg * t / 2
        hx = d["x"] - w / 2
        dr.line((hx, face), (hx, face + sg * w), "A-DOOR")
        a0, a1 = (0, 90) if sg > 0 else (270, 360)
        dr.arc((hx, face), w, a0, a1, "A-DOOR")
        dr.line((hx, d["y"] - t / 2), (hx, d["y"] + t / 2), "A-DOOR")
        dr.line((hx + w, d["y"] - t / 2), (hx + w, d["y"] + t / 2), "A-DOOR")
    else:
        face = d["x"] + sg * t / 2
        hy = d["y"] - w / 2
        dr.line((face, hy), (face + sg * w, hy), "A-DOOR")
        a0, a1 = (0, 90) if sg > 0 else (90, 180)
        dr.arc((face, hy), w, a0, a1, "A-DOOR")
        dr.line((d["x"] - t / 2, hy), (d["x"] + t / 2, hy), "A-DOOR")
        dr.line((d["x"] - t / 2, hy + w), (d["x"] + t / 2, hy + w), "A-DOOR")


def _window_symbol(dr: Draw, pb: PlanBuilder, wd: dict):
    a, b, c = wd["a"], wd["b"], wd["c"]
    mid = (a + b) / 2
    t = pb.thickness(mid if wd["o"] == "h" else c, c if wd["o"] == "h" else mid, wd["o"])
    lay = "A-GLAZ"
    for off in (-t / 2, t / 2):
        p0, p1 = ((a, c + off), (b, c + off)) if wd["o"] == "h" else ((c + off, a), (c + off, b))
        dr.line(p0, p1, lay)
    for off in (-0.03, 0.03):  # glazing
        p0, p1 = ((a, c + off), (b, c + off)) if wd["o"] == "h" else ((c + off, a), (c + off, b))
        dr.line(p0, p1, lay)
    for e in (a, b):
        p0, p1 = ((e, c - t / 2), (e, c + t / 2)) if wd["o"] == "h" else ((c - t / 2, e), (c + t / 2, e))
        dr.line(p0, p1, lay)


def _slider_symbol(dr: Draw, pb: PlanBuilder, d: dict):
    w = d["w"]
    t = pb.thickness(d["x"], d["y"], d["o"])
    for k, off in ((0, -0.04), (1, 0.04)):
        if d["o"] == "h":
            x0 = d["x"] - w / 2 + k * (w / 2 - 0.05)
            dr.line((x0, d["y"] + off), (x0 + w / 2 + 0.05, d["y"] + off), "A-GLAZ")
        else:
            y0 = d["y"] - w / 2 + k * (w / 2 - 0.05)
            dr.line((d["x"] + off, y0), (d["x"] + off, y0 + w / 2 + 0.05), "A-GLAZ")
    for e in (-w / 2, w / 2):
        if d["o"] == "h":
            dr.line((d["x"] + e, d["y"] - t / 2), (d["x"] + e, d["y"] + t / 2), "A-GLAZ")
        else:
            dr.line((d["x"] - t / 2, d["y"] + e), (d["x"] + t / 2, d["y"] + e), "A-GLAZ")


def _stair_symbol(dr: Draw, r, rise_label="UP"):
    """Dog-leg stair inside rect r (walls already drawn around it)."""
    x, y, w, h = r
    g = 0.1  # inner wall-face allowance
    x, y, w, h = x + g, y + g, w - 2 * g, h - 2 * g
    vertical = h >= w
    L, S = (h, w) if vertical else (w, h)
    fw = (S - 0.1) / 2  # flight width (0.1 m gap between flights)
    land = min(max(fw, 1.0), L * 0.3)
    n = max(3, int((L - 2 * land) / 0.3))
    run = n * 0.3
    s0 = (L - run) / 2

    def P(u, v):  # u along length, v across
        return (x + v, y + u) if vertical else (x + u, y + v)
    dr.pline([P(s0, fw), P(s0 + run, fw), P(s0 + run, fw + 0.1), P(s0, fw + 0.1)], "A-FLOR-STRS")
    for i in range(n + 1):
        u = s0 + i * 0.3
        dr.line(P(u, 0), P(u, fw), "A-FLOR-STRS")
        dr.line(P(u, fw + 0.1), P(u, S), "A-FLOR-STRS")
    # walking line with arrow on flight 1
    vm = fw / 2
    dr.pline([P(s0 - land * 0.5, vm), P(s0 + run, vm)], "A-FLOR-STRS", closed=False)
    tip = P(s0 + run, vm)
    a1, a2 = P(s0 + run - 0.25, vm - 0.12), P(s0 + run - 0.25, vm + 0.12)
    dr.pline([a1, tip, a2], "A-FLOR-STRS", closed=False)
    dr.circle(P(s0 - land * 0.5, vm), 0.05, "A-FLOR-STRS")
    # break line across flight 1 at mid run
    um = s0 + run * 0.55
    dr.pline([P(um - 0.15, 0), P(um, fw * 0.45), P(um + 0.05, fw * 0.55), P(um + 0.2, fw)], "A-FLOR-STRS",
             closed=False)
    tx, ty = P(s0 + run * 0.25, vm)
    dr.text(tx, ty, rise_label, 1.8, rot=90 if vertical else 0)


def _lift_symbol(dr: Draw, r, label):
    x, y, w, h = r
    i = 0.18
    dr.rect(x + i, y + i, w - 2 * i, h - 2 * i, "A-FLOR-LIFT")
    dr.line((x + i, y + i), (x + w - i, y + h - i), "A-FLOR-LIFT")
    dr.line((x + w - i, y + i), (x + i, y + h - i), "A-FLOR-LIFT")
    dr.text(x + w / 2, y + h / 2, label, 2.0)


def _place_against(room: Polygon, size, keepout, prefer="far"):
    """Find a position for a fixture of size (w, d) with its back against a wall of the room.
    Returns (cx, cy, rot) of the back-centre in metres or None."""
    minx, miny, maxx, maxy = room.bounds
    w, d = size
    cands = []
    # back on bottom wall (facing +y), top wall (facing -y), left (facing +x), right (facing -x)
    for frac in (0.5, 0.2, 0.8, 0.35, 0.65):
        cx = minx + (maxx - minx) * frac
        cy = miny + (maxy - miny) * frac
        cands += [((cx, miny), 0, box(cx - w / 2, miny, cx + w / 2, miny + d)),
                  ((cx, maxy), 180, box(cx - w / 2, maxy - d, cx + w / 2, maxy)),
                  ((minx, cy), 270, box(minx, cy - w / 2, minx + d, cy + w / 2)),
                  ((maxx, cy), 90, box(maxx - d, cy - w / 2, maxx, cy + w / 2))]
    for (pt, rot, fp) in cands:
        if room.buffer(1e-6).contains(fp) and not fp.intersects(keepout):
            return pt[0], pt[1], rot
    return None


def _kitchen(dr: Draw, inner: Polygon, keep):
    """L-free single counter (600 deep) on the longest free wall, sink and hob at its ends."""
    minx, miny, maxx, maxy = inner.bounds
    cands = [(box(minx, miny, maxx, miny + 0.6), "h", 0), (box(minx, maxy - 0.6, maxx, maxy), "h", 180),
             (box(minx, miny, minx + 0.6, maxy), "v", 270), (box(maxx - 0.6, miny, maxx, maxy), "v", 90)]
    best = None
    for ctr, o, rot in cands:
        free = ctr.difference(keep)
        for q in polys(free):
            bx0, by0, bx1, by1 = q.bounds
            ln = (bx1 - bx0) if o == "h" else (by1 - by0)
            dp = (by1 - by0) if o == "h" else (bx1 - bx0)
            if dp > 0.59 and ln >= 1.4 and (best is None or ln > best[0]):
                best = (ln, box(bx0, by0, bx1, by1), o, rot)
    if best is None:
        return
    ln, q, o, rot = best
    bx0, by0, bx1, by1 = q.bounds
    dr.geom(q, "A-FLOR-FIXT")
    wall = {0: by0, 180: by1, 270: bx0, 90: bx1}[rot]
    if o == "h":
        dr.fixture("BP-SINK", bx0 + 0.45, wall, rot)
        if ln >= 1.9:
            dr.fixture("BP-HOB", bx1 - 0.4, wall, rot)
    else:
        dr.fixture("BP-SINK", wall, by0 + 0.45, rot)
        if ln >= 1.9:
            dr.fixture("BP-HOB", wall, by1 - 0.4, rot)


def draw_plan(dr: Draw, p: Plate, use: str, refuge_unit=None, refuge=False, refuge_area=0.0,
              furniture=True, grid=True, section_x: Optional[float] = None):
    """Floor plan of a plate (plate coordinates)."""
    els = floor_elements(p, use, refuge_unit, refuge, refuge_area)
    F = box(0, 0, p.L, p.Dp)
    pb = PlanBuilder(F)
    rooms_by_unit: Dict[int, Dict[str, tuple]] = {}
    cls_of: Dict[Tuple[int, str], str] = {}
    open_plan = use in ("stilt", "fire_check")
    circ = []
    for kind, nm, r, ex in els:
        if kind in ("stair",):
            pb.space(r, "stair", nm, T_RCC / 2)
        elif kind == "lift":
            pb.space(r, "lift", nm, T_RCC / 2)
        elif kind == "services":
            pb.space(r, "services", nm, T_RCC / 2)
        elif kind in ("lobby", "corridor", "passage"):
            circ.append(rect_poly(r))
        elif kind == "room":
            k = ex["unit"]
            rooms_by_unit.setdefault(k, {})[nm] = r
            cls_of[(k, nm)] = ex["cls"]
            if ex["cls"] == "balcony":
                pb.space(r, "balcony", nm, T_INT / 2)
                pb.open_perimeter.append(rect_poly(r).buffer(0.01))
            else:
                pb.space(r, ex["cls"], nm)
        elif kind == "refuge":
            pb.space(r, "refuge", "Refuge area")
        elif kind == "toilet":
            pb.space(r, "toilet", "Toilets")
        elif kind == "bay":
            pb.space(r, "bay", "Open office / retail", 0.0)
        elif kind in ("stilt", "fire_check"):
            pb.space(r, kind, nm, 0.0)
    cut = [sp["poly"] for sp in pb.spaces if sp["cls"] in ("toilet", "refuge")]
    if cut:  # open bays wrap round toilet blocks and refuge areas
        cu_ = unary_union(cut)
        for sp in pb.spaces:
            if sp["cls"] == "bay":
                sp["poly"] = sp["poly"].difference(cu_)
    if circ:
        cu = unary_union(circ)
        for q in polys(cu):
            pb.spaces.append({"poly": q, "cls": "circulation", "name": "Corridor", "rect": None, "inset": T_INT / 2})
    if open_plan:
        pb.no_ext_wall = True
    if use == "commercial":
        pb.no_ext_wall = False
    W0 = pb.build_walls(ext=T_EXT if use != "commercial" else 0.15)

    # ---------------------------------------------------------------- openings
    E = 1e-6
    for k, rs in rooms_by_unit.items():
        u = p.units[k]
        # internal doors along the module's adjacency
        done = set()
        for a, bs in u.module.adjacency:
            for b in bs.split("|"):
                if a in rs and b in rs and (b, a) not in done:
                    se = _shared_edge(rs[a], rs[b], 0.85)
                    if se:
                        o, cx, cy, ln = se
                        ca, cb = cls_of[(k, a)], cls_of[(k, b)]
                        if "balcony" in (ca, cb):
                            continue
                        hub = a if ca in ("living", "passage") else b
                        other = b if hub == a else a
                        w = 0.75 if cls_of[(k, other)] in ("toilet", "utility") else 0.9
                        orc = rs[other]
                        if o == "h":
                            side = 1 if orc[1] + orc[3] / 2 > cy else -1
                        else:
                            side = 1 if orc[0] + orc[2] / 2 > cx else -1
                        # push door off the middle towards one end (leaves wall for furniture)
                        shift = max(0.0, ln / 2 - w / 2 - 0.15)
                        if o == "h":
                            cx = cx - shift
                        else:
                            cy = cy - shift
                        pb.doors.append({"x": cx, "y": cy, "o": o, "w": w, "side": side})
                        done.add((a, b))
                        break
        # balcony slider
        for nm, r in rs.items():
            if cls_of[(k, nm)] == "balcony":
                for nm2, r2 in rs.items():
                    if cls_of[(k, nm2)] in ("living", "bed"):
                        se = _shared_edge(r, r2, 1.2)
                        if se:
                            o, cx, cy, ln = se
                            pb.sliders.append({"x": cx, "y": cy, "o": o, "w": min(1.8, ln - 0.3)})
                            break
        # entry door on the corridor wall
        dx, dy = u.door
        pb.doors.append({"x": dx, "y": dy, "o": "h", "w": 1.0, "side": (-1 if u.row == "B" else 1)})
        # windows on facades (front/back and corner side facades)
        has_bal = any(c == "balcony" for (kk, _), c in cls_of.items() if kk == k)
        for nm, (x, y, w, h) in rs.items():
            cls = cls_of[(k, nm)]
            if cls not in ("bed", "living", "kitchen", "toilet", "utility"):
                continue
            if cls == "living" and has_bal:
                continue
            ww = 0.6 if cls in ("toilet", "utility") else min(1.8, max(0.9, 0.55 * w))
            for fy in (0.0, p.Dp):
                if abs(y - fy) < E or abs(y + h - fy) < E:
                    if ww <= w - 0.4:
                        pb.windows.append({"a": x + w / 2 - ww / 2, "b": x + w / 2 + ww / 2, "c": fy, "o": "h"})
            for fx in (0.0, p.L):
                if (abs(x - fx) < E or abs(x + w - fx) < E) and cls in ("bed", "living", "kitchen"):
                    hh = min(1.8, max(0.9, 0.55 * h))
                    if hh <= h - 0.4:
                        pb.windows.append({"a": y + h / 2 - hh / 2, "b": y + h / 2 + hh / 2, "c": fx, "o": "v"})
    # core doors: stairs (fire doors, swing into the stair) and lifts
    circ_rects = [r for kind, nm, r, ex in els if kind in ("lobby", "corridor", "passage")]
    for kind, nm, r, ex in els:
        if kind in ("stair", "lift"):
            for cr in circ_rects:
                se = _shared_edge(r, cr, 1.0)
                if se:
                    o, cx, cy, ln = se
                    if kind == "lift":
                        pb.lift_doors.append({"x": cx, "y": cy, "o": o, "w": 1.0})
                    else:
                        side = (1 if r[1] + r[3] / 2 > cy else -1) if o == "h" else (1 if r[0] + r[2] / 2 > cx else -1)
                        pb.doors.append({"x": cx, "y": cy, "o": o, "w": 1.0, "side": side})
                    break
        if kind == "services":
            for cr in circ_rects:
                se = _shared_edge(r, cr, 0.9)
                if se:
                    o, cx, cy, ln = se
                    side = (1 if r[1] + r[3] / 2 > cy else -1) if o == "h" else (1 if r[0] + r[2] / 2 > cx else -1)
                    pb.doors.append({"x": cx, "y": cy, "o": o, "w": 0.75, "side": side})
                    break
    for kind, nm, r, ex in els:
        if kind == "refuge":
            for cr in circ_rects:
                se = _shared_edge(r, cr, 1.2)
                if se:
                    o, cx, cy, ln = se
                    side = (1 if r[1] + r[3] / 2 > cy else -1) if o == "h" else (1 if r[0] + r[2] / 2 > cx else -1)
                    pb.doors.append({"x": cx, "y": cy, "o": o, "w": 1.2, "side": side})
                    break
    if use == "commercial":
        for kind, nm, r, ex in els:
            if kind == "bay":
                x, y, w, h = r
                for fy in (0.0, p.Dp):
                    if abs(y - fy) < E or abs(y + h - fy) < E:
                        pb.windows.append({"a": x + 0.4, "b": x + w - 0.4, "c": fy, "o": "h"})
            if kind == "toilet":
                for cr in circ_rects:
                    se = _shared_edge(r, cr, 0.9)
                    if se:
                        o, cx, cy, ln = se
                        side = (1 if r[1] + r[3] / 2 > cy else -1) if o == "h" else (1 if r[0] + r[2] / 2 > cx else -1)
                        pb.doors.append({"x": cx, "y": cy, "o": o, "w": 0.9, "side": side})
                        break
                else:  # no corridor edge: enter from the open bay, on the side away from the core
                    x, y, w, h = r
                    far = x if x + w / 2 < p.XL + p.wc / 2 else x + w
                    pb.doors.append({"x": far, "y": y + h / 2, "o": "v", "w": 0.9,
                                     "side": 1 if far == x else -1})
    W = pb.cut_openings()

    # ---------------------------------------------------------------- poché and outlines
    pb.columns = Polygon()
    rcc_zone = unary_union([sp["poly"].buffer(T_RCC / 2 + 0.01) for sp in pb.spaces
                            if sp["cls"] in ("stair", "lift", "services")]) if pb.spaces else Polygon()
    pb.rcc = rcc_zone
    Wr = W.intersection(rcc_zone)
    Wb = W.difference(rcc_zone)
    dr.hatch(Wb, "A-WALL-PATT", "ANSI31", pscale=40.0, color=8)
    dr.hatch(Wr, "A-WALL-PATT", "SOLID", color=8)
    dr.geom(Wb, "A-WALL")
    dr.geom(Wr, "A-WALL-CORE")
    for d in pb.doors:
        _door_symbol(dr, pb, d)
    for wd in pb.windows:
        _window_symbol(dr, pb, wd)
    for d in pb.sliders:
        _slider_symbol(dr, pb, d)
    for d in pb.lift_doors:
        x, y, w = d["x"], d["y"], d["w"]
        if d["o"] == "h":
            dr.line((x - w / 2, y), (x + w / 2, y), "A-FLOR-LIFT")
        else:
            dr.line((x, y - w / 2), (x, y + w / 2), "A-FLOR-LIFT")
    # balcony railings on the facade
    for sp in pb.spaces:
        if sp["cls"] == "balcony":
            x, y, w, h = sp["rect"]
            fy = 0.0 if abs(y) < E else p.Dp
            yy = fy + (0.06 if fy == 0.0 else -0.06)
            dr.line((x + 0.06, yy), (x + w - 0.06, yy), "A-FLOR-RAIL")
            dr.line((x + 0.06, fy), (x + w - 0.06, fy), "A-FLOR-RAIL")
    # ---------------------------------------------------------------- core symbols
    for kind, nm, r, ex in els:
        if kind == "stair":
            _stair_symbol(dr, r)
        elif kind == "lift":
            _lift_symbol(dr, r, "FIRE LIFT" if nm == "Fire lift" else "LIFT")
        elif kind == "services":
            x, y, w, h = r
            dr.hatch(rect_poly(r).buffer(-T_RCC / 2 - 0.02, join_style=2), "A-AREA-PATT", "ANSI37", pscale=60.0, color=8)
            if w * h > 2.0:
                dr.text(x + w / 2, y + h / 2, "SHAFT", 1.6)
    # ---------------------------------------------------------------- fixtures, furniture, tags
    door_zones = []
    for d in pb.doors:
        door_zones.append(Point(d["x"], d["y"]).buffer(d["w"] + 0.15))
    for d in pb.sliders:
        door_zones.append(Point(d["x"], d["y"]).buffer(d["w"] / 2 + 0.3))
    keep = unary_union(door_zones) if door_zones else Polygon()
    kzone = unary_union([Point(d["x"], d["y"]).buffer(d["w"] * 0.95) for d in pb.doors]) if pb.doors else Polygon()
    win_zone = unary_union([LineString([(w["a"], w["c"]), (w["b"], w["c"])] if w["o"] == "h" else
                                       [(w["c"], w["a"]), (w["c"], w["b"])]).buffer(0.35) for w in pb.windows]) \
        if pb.windows else Polygon()
    for sp in pb.spaces:
        if sp["rect"] is None:
            continue
        cls, (x, y, w, h) = sp["cls"], sp["rect"]
        inner = rect_poly(sp["rect"]).buffer(-sp["inset"] - (T_EXT - sp["inset"] if _on_perimeter(sp["rect"], p) else 0),
                                             join_style=2)
        inner = rect_poly(sp["rect"]).buffer(-0.12, join_style=2) if inner.is_empty else inner
        if furniture and cls == "toilet" and use == "residential":
            pos = _place_against(inner, (0.42, 0.68), keep)
            if pos:
                dr.fixture("BP-WC", pos[0], pos[1], pos[2])
                wcz = Point(pos[0], pos[1]).buffer(0.55)
                pos2 = _place_against(inner, (0.5, 0.42), keep.union(wcz))
                if pos2:
                    dr.fixture("BP-BASIN", pos2[0], pos2[1], pos2[2])
                    if inner.area > 3.2:
                        pos3 = _place_against(inner, (0.9, 0.9), keep.union(wcz).union(Point(pos2[0], pos2[1]).buffer(0.5)))
                        if pos3:
                            dr.fixture("BP-SHOWER", pos3[0], pos3[1], pos3[2])
        elif furniture and cls == "kitchen":
            _kitchen(dr, inner, kzone)
        elif furniture and cls == "bed":
            blk, bw = ("BP-BED2", 1.8) if sp["name"] == "Bed 1" else ("BP-BED1", 1.5)
            pos = _place_against(inner, (bw, 2.0), keep.union(win_zone))
            if pos is None and blk == "BP-BED2":
                blk, bw = "BP-BED1", 1.5
                pos = _place_against(inner, (bw, 2.0), keep.union(win_zone))
            if pos:
                dr.fixture(blk, pos[0], pos[1], pos[2]).dxf.layer = "A-FURN"
        elif furniture and cls == "living":
            pos = _place_against(inner, (2.1, 0.85), keep.union(win_zone))
            if pos:
                dr.fixture("BP-SOFA", pos[0], pos[1], pos[2]).dxf.layer = "A-FURN"
        # room tag
        if cls in ("bed", "living", "kitchen", "toilet", "utility", "passage", "balcony", "refuge", "bay"):
            name = {"Living/Dining": "LIVING / DINING", "Toilet 1": "TOILET", "Toilet 2": "TOILET",
                    "Toilet 3": "TOILET", "Toilet 4": "TOILET"}.get(sp["name"], sp["name"].upper())
            if cls == "bay":
                name = "OPEN OFFICE / RETAIL"
            area = w * h
            small = min(w, h) < 2.0
            cx, cy = x + w / 2, y + h / 2
            if cls == "bay":
                from shapely.ops import polylabel
                big = max(polys(sp["poly"]) or [rect_poly(sp["rect"])], key=lambda g: g.area)
                area = sp["poly"].area
                c = polylabel(big, 0.2)
                cx, cy = c.x, c.y
            if cls == "bed" or cls == "living":
                cy += 0.35 * (1 if furniture else 0)
            dr.insert("BP-ROOMTAG", cx, cy, scale=dr.s * (0.7 if small else 1.0),
                      attribs={"NAME": name, "AREA": f"{area:.2f} m²",
                               "DIMS": "" if small or cls == "bay" else f"{w * MM:.0f} x {h * MM:.0f}"},
                      layer="A-AREA-IDEN")
    for sp in pb.spaces:
        if sp["cls"] == "circulation":
            c = sp["poly"].representative_point()
            dr.text(c.x, c.y, "CORRIDOR / LOBBY", 1.8)
        if sp["cls"] in ("stilt", "fire_check"):
            x, y, w, h = sp["rect"]
            lab = "STILT PARKING" if sp["cls"] == "stilt" else "FIRE-CHECK FLOOR\n(open, kept empty)"
            dr.text(x + w / 2, y + h / 2, lab, 2.5)
            if sp["cls"] == "stilt":
                nx_ = int((w - 0.6) // 2.5)
                for i in range(nx_):
                    xx = x + 0.3 + i * 2.5
                    if not box(xx, y + 0.3, xx + 2.5, y + 5.3).intersects(rcc_zone):
                        dr.rect(xx, y + 0.3, 2.5, 5.0, "A-PKNG")
                        dr.insert("BP-CAR", xx + 1.25, y + 0.3, scale=1.0, layer="A-PKNG")
    # flat labels outside the facade
    for k, u in enumerate(p.units):
        if use != "residential":
            break
        x, y, w, h = u.rect(p.Dp)
        lab = "REFUGE AREA" if (refuge and k == refuge_unit) else \
            f"FLAT {u.row}{k + 1:02d}  {u.module.utype}  CARPET {u.module.carpet:.2f} m²"
        ty = -1.3 if u.row == "B" else p.Dp + 1.3
        dr.text(x + w / 2, ty, lab, 2.0)
    # ---------------------------------------------------------------- grid, columns, dimensions
    if grid:
        xs = {0.0, p.L}
        for u in p.units:
            x, y, w, h = u.rect(p.Dp)
            xs.update({round(x, 3), round(x + w, 3)})
        xs.update({round(p.XL, 3), round(p.XL + p.wc, 3)})
        xs = sorted(xs)
        merged = []
        for v in xs:
            if not merged or v - merged[-1] > 1.2:
                merged.append(v)
            else:
                merged[-1] = max(merged[-1], v) if v == p.L else merged[-1]
        ys = sorted({0.0, round(p.D, 3), round(p.D + p.c, 3), round(p.Dp, 3)})
        ext = 4.2
        for i, gx in enumerate(merged):
            dr.line((gx, -ext + 0.6), (gx, p.Dp + ext - 0.6), "A-GRID")
            for yy in (-ext, p.Dp + ext):
                dr.insert("BP-GRIDBUBBLE", gx, yy, attribs={"ID": str(i + 1)}, layer="A-GRID-IDEN")
        letters = "ABCDEFGHJKLMNP"
        for j, gy in enumerate(ys):
            dr.line((-ext + 0.6, gy), (p.L + ext - 0.6, gy), "A-GRID")
            for xx in (-ext, p.L + ext):
                dr.insert("BP-GRIDBUBBLE", xx, gy, attribs={"ID": letters[j]}, layer="A-GRID-IDEN")
        cols = []
        for gx in merged:
            for gy in ys:
                pt = Point(gx, gy)
                if open_plan or W0.buffer(0.05).contains(pt):
                    cw, cd = (0.3, 0.6)
                    cx = min(max(gx, cw / 2), p.L - cw / 2)
                    cy = min(max(gy, cd / 2), p.Dp - cd / 2)
                    cols.append(box(cx - cw / 2, cy - cd / 2, cx + cw / 2, cy + cd / 2))
        cu = unary_union(cols) if cols else Polygon()
        pb.columns = cu
        dr.hatch(cu, "S-COLS", "SOLID", color=7)
        dr.geom(cu, "S-COLS")
        # dimensions: grid chain + overall, both directions
        dr.chain(merged, p.Dp + 2.3, True, at=p.Dp)
        dr.dim((0, p.Dp), (p.L, p.Dp), (0, p.Dp + 3.3), 0)
        dr.chain(ys, -2.3, False, at=0.0)
        dr.dim((0, 0), (0, p.Dp), (-3.3, 0), 90)
    if section_x is not None:
        for yy, rot in ((-6.2, 90), (p.Dp + 6.2, 90)):
            dr.insert("BP-SECTMARK", section_x, yy, rot=rot, attribs={"ID": "A"})
        dr.line((section_x, -5.6), (section_x, -4.6), "A-ANNO-SYMB")
        dr.line((section_x, p.Dp + 4.6), (section_x, p.Dp + 5.6), "A-ANNO-SYMB")
    return pb


def _on_perimeter(r, p) -> bool:
    x, y, w, h = r
    E = 1e-6
    return x < E or y < E or abs(x + w - p.L) < E or abs(y + h - p.Dp) < E


# ====================================================================== flat plans (1:50)
def draw_unit(dr: Draw, p: Plate, u, ox: float = 0.0):
    """Single flat drawn standalone (facade at the bottom), full dimensions."""
    rooms = [(nm, cls, x - u.x0 + ox, y, w, h) for nm, cls, x, y, w, h in u.rooms(p.Dp)]
    W, D = u.module.W, u.module.D
    F = box(ox, 0, ox + W, D)
    pb = PlanBuilder(F)
    rs = {}
    cls_of = {}
    for nm, cls, x, y, w, h in rooms:
        rs[nm] = (x, y, w, h)
        cls_of[nm] = cls
        pb.space((x, y, w, h), cls, nm)
        if cls == "balcony":
            pb.open_perimeter.append(rect_poly((x, y, w, h)).buffer(0.01))
    pb.no_ext_wall = True
    W0 = pb.build_walls()
    # perimeter: facade (y=0) external 230, corner facade side 230, party/corridor walls 115 (half of shared)
    band = F.difference(F.buffer(-T_INT, join_style=2))
    fac = box(ox, 0, ox + W, T_EXT)
    if u.module.variant == "cornerL":
        fac = fac.union(box(ox, 0, ox + T_EXT, D))
    if u.module.variant == "cornerR":
        fac = fac.union(box(ox + W - T_EXT, 0, ox + W, D))
    perim = band.union(fac)
    if pb.open_perimeter:
        perim = perim.difference(unary_union(pb.open_perimeter))
    pb.W_solid = W0.union(perim).buffer(0)
    E = 1e-6
    for a, bs in u.module.adjacency:
        for b in bs.split("|"):
            if a in rs and b in rs:
                se = _shared_edge(rs[a], rs[b], 0.85)
                if se and "balcony" not in (cls_of[a], cls_of[b]):
                    o, cx, cy, ln = se
                    hub = a if cls_of[a] in ("living", "passage") else b
                    other = b if hub == a else a
                    w = 0.75 if cls_of[other] in ("toilet", "utility") else 0.9
                    orc = rs[other]
                    side = (1 if orc[1] + orc[3] / 2 > cy else -1) if o == "h" else (1 if orc[0] + orc[2] / 2 > cx else -1)
                    shift = max(0.0, ln / 2 - w / 2 - 0.15)
                    if o == "h":
                        cx -= shift
                    else:
                        cy -= shift
                    pb.doors.append({"x": cx, "y": cy, "o": o, "w": w, "side": side})
                    break
    for nm, r in rs.items():
        if cls_of[nm] == "balcony":
            for nm2, r2 in rs.items():
                if cls_of[nm2] in ("living", "bed"):
                    se = _shared_edge(r, r2, 1.2)
                    if se:
                        o, cx, cy, ln = se
                        pb.sliders.append({"x": cx, "y": cy, "o": o, "w": min(1.8, ln - 0.3)})
                        break
    dx = u.door[0] - u.x0 + ox
    pb.doors.append({"x": dx, "y": D, "o": "h", "w": 1.0, "side": -1})
    has_bal = "balcony" in cls_of.values()
    for nm, (x, y, w, h) in rs.items():
        cls = cls_of[nm]
        if cls not in ("bed", "living", "kitchen", "toilet", "utility") or (cls == "living" and has_bal):
            continue
        ww = 0.6 if cls in ("toilet", "utility") else min(1.8, max(0.9, 0.55 * w))
        if abs(y) < E and ww <= w - 0.4:
            pb.windows.append({"a": x + w / 2 - ww / 2, "b": x + w / 2 + ww / 2, "c": 0.0, "o": "h"})
        for fx, ok in ((ox, u.module.variant == "cornerL"), (ox + W, u.module.variant == "cornerR")):
            if ok and (abs(x - fx) < E or abs(x + w - fx) < E) and cls in ("bed", "living", "kitchen"):
                hh = min(1.8, max(0.9, 0.55 * h))
                if hh <= h - 0.4:
                    pb.windows.append({"a": y + h / 2 - hh / 2, "b": y + h / 2 + hh / 2, "c": fx, "o": "v"})
    Wc = pb.cut_openings()
    dr.hatch(Wc, "A-WALL-PATT", "ANSI31", pscale=40.0, color=8)
    dr.geom(Wc, "A-WALL")
    for d in pb.doors:
        _door_symbol(dr, pb, d)
    for wd in pb.windows:
        _window_symbol(dr, pb, wd)
    for d in pb.sliders:
        _slider_symbol(dr, pb, d)
    keep = unary_union([Point(d["x"], d["y"]).buffer(d["w"] + 0.15) for d in pb.doors] +
                       [Point(d["x"], d["y"]).buffer(d["w"] / 2 + 0.3) for d in pb.sliders])
    win_zone = unary_union([LineString([(w["a"], w["c"]), (w["b"], w["c"])] if w["o"] == "h" else
                                       [(w["c"], w["a"]), (w["c"], w["b"])]).buffer(0.35) for w in pb.windows]) \
        if pb.windows else Polygon()
    for nm, cls, x, y, w, h in rooms:
        inner = rect_poly((x, y, w, h)).buffer(-0.115, join_style=2)
        if cls == "balcony":
            dr.line((x + 0.06, 0.06), (x + w - 0.06, 0.06), "A-FLOR-RAIL")
            dr.line((x + 0.06, 0.0), (x + w - 0.06, 0.0), "A-FLOR-RAIL")
        if cls == "toilet":
            pos = _place_against(inner, (0.42, 0.68), keep)
            if pos:
                dr.fixture("BP-WC", *pos)
                z = Point(pos[0], pos[1]).buffer(0.55)
                pos2 = _place_against(inner, (0.5, 0.42), keep.union(z))
                if pos2:
                    dr.fixture("BP-BASIN", *pos2)
        if cls == "kitchen":
            _kitchen(dr, inner, unary_union([Point(d["x"], d["y"]).buffer(d["w"] * 0.95) for d in pb.doors]))
        if cls == "bed":
            blk, bw = ("BP-BED2", 1.8) if nm == "Bed 1" else ("BP-BED1", 1.5)
            pos = _place_against(inner, (bw, 2.0), keep.union(win_zone)) or \
                _place_against(inner, (1.5, 2.0), keep.union(win_zone))
            if pos:
                dr.fixture(blk if pos else "BP-BED1", *pos).dxf.layer = "A-FURN"
        if cls == "living":
            pos = _place_against(inner, (2.1, 0.85), keep.union(win_zone))
            if pos:
                dr.fixture("BP-SOFA", *pos).dxf.layer = "A-FURN"
        name = {"Living/Dining": "LIVING / DINING"}.get(nm, nm.upper())
        small = min(w, h) < 2.0
        dr.insert("BP-ROOMTAG", x + w / 2, y + h / 2 + (0.3 if cls in ("bed", "living") else 0),
                  scale=dr.s * (0.8 if small else 1.0),
                  attribs={"NAME": name, "AREA": f"{w * h:.2f} m²", "DIMS": f"{w * MM:.0f} x {h * MM:.0f}"},
                  layer="A-AREA-IDEN")
    # dimensions: room chains on facade and corridor sides, depth chains, overall
    front = sorted({ox, ox + W} | {r[0] for r in rs.values() if r[1] < E} | {r[0] + r[2] for r in rs.values() if r[1] < E})
    back = sorted({ox, ox + W} | {r[0] for r in rs.values() if abs(r[1] + r[3] - D) < E} |
                  {r[0] + r[2] for r in rs.values() if abs(r[1] + r[3] - D) < E})
    left = sorted({0.0, D} | {r[1] for r in rs.values() if abs(r[0] - ox) < E} |
                  {r[1] + r[3] for r in rs.values() if abs(r[0] - ox) < E})
    dr.chain(front, -1.2, True, at=0.0)
    dr.dim((ox, 0), (ox + W, 0), (ox, -2.0), 0)
    dr.chain(back, D + 1.2, True, at=D)
    dr.chain(left, ox - 1.2, False, at=ox)
    dr.dim((ox, 0), (ox, D), (ox - 2.0, 0), 90)
    dr.text(ox + W / 2, -3.2, f"{u.module.utype} ({u.module.variant})   CARPET {u.module.carpet:.2f} m²", 3.0, bold=True)
    dr.text(ox + W / 2, -3.9, "carpet = internal room areas, balcony excluded", 1.8)


# ====================================================================== elevations (hidden lines removed)
def draw_elevation(dr: Draw, model: dict, plates: Dict[str, Plate], view: str):
    from .render import SIDE_MAP, VIEWS, _side_features, _side_line
    site_side, v, hvec = VIEWS[view]
    items = []
    for t in model["towers"]:
        p = plates[t["plate"]]
        inv = {sv: pv for pv, sv in SIDE_MAP[t["rot"]].items()}
        pside = inv[site_side]
        a, b = _side_line(p, pside)
        sa, sb = to_site_pt(t, p, a), to_site_pt(t, p, b)
        ua, ub = sa[0] * hvec[0] + sa[1] * hvec[1], sb[0] * hvec[0] + sb[1] * hvec[1]
        depth = sa[0] * v[0] + sa[1] * v[1]
        items.append((depth, t, p, pside, min(ua, ub), max(ua, ub)))
    items.sort(key=lambda q: q[0])  # nearest first
    umin = min(q[4] for q in items)
    umax = max(q[5] for q in items)
    dr.ox -= (umin - 12.0) * MM  # drawing starts 12 m right of the region origin, whichever way the view faces
    occl = Polygon()
    for depth, t, p, pside, u0, u1 in items:
        H = t["H"]
        side_len = p.L if pside in ("S", "N") else p.Dp

        def U(s, t=t, p=p, pside=pside, side_len=side_len):
            pa, pb_ = _side_line(p, pside)
            f = s / side_len
            q = (pa[0] + (pb_[0] - pa[0]) * f, pa[1] + (pb_[1] - pa[1]) * f)
            sp = to_site_pt(t, p, q)
            return sp[0] * hvec[0] + sp[1] * hvec[1]
        if pside in ("S", "N"):
            m0, m1 = sorted((U(p.XL), U(p.XL + p.wc)))
        else:
            m0, m1 = (u0 + u1) / 2 - p.wc / 2, (u0 + u1) / 2 + p.wc / 2
        sil = box(u0, 0, u1, H + 1.0).union(box(m0, H, m1, H + 3.2))
        vis = sil.difference(occl)
        prims = []  # (geometry, layer)
        prims.append((sil.boundary, "A-ELEV-OTLN"))
        prims.append((LineString([(u0, H), (u1, H)]), "A-ELEV-FNSH"))
        for fl in t["floors"]:
            z, h = fl["z"], fl["h"]
            if fl["level"] > 0:
                prims.append((LineString([(u0, z), (u1, z)]), "A-ELEV-FNSH"))
            for a, b, kind in _side_features(p, pside, fl["use"], fl["refuge"], t["refuge_unit"]):
                e0, e1 = sorted((U(a), U(b)))
                if kind == "window":
                    prims.append((box(e0, z + 0.9, e1, z + 2.1).boundary, "A-ELEV-GLAZ"))
                    prims.append((LineString([((e0 + e1) / 2, z + 0.9), ((e0 + e1) / 2, z + 2.1)]), "A-ELEV-GLAZ"))
                    prims.append((LineString([(e0 - 0.05, z + 0.85), (e1 + 0.05, z + 0.85)]), "A-ELEV-FNSH"))
                elif kind == "vent":
                    prims.append((box(e0, z + 1.8, e1, z + 2.25).boundary, "A-ELEV-GLAZ"))
                elif kind == "stairglass":
                    prims.append((box(e0, z + 0.4, e1, z + h - 0.4).boundary, "A-ELEV-GLAZ"))
                elif kind == "balcony":
                    prims.append((box(e0, z, e1, z + 1.05).boundary, "A-ELEV-OTLN"))
                    for k in range(1, int((e1 - e0) / 0.15)):
                        xx = e0 + k * 0.15
                        prims.append((LineString([(xx, z + 0.1), (xx, z + 1.0)]), "A-ELEV-FNSH"))
                    prims.append((box(e0 + 0.2, z + 1.05, e1 - 0.2, z + h - 0.35).boundary, "A-ELEV-GLAZ"))
                elif kind == "glaze":
                    prims.append((box(e0, z + 0.3, e1, z + h - 0.5).boundary, "A-ELEV-GLAZ"))
                    nmul = max(1, int((e1 - e0) / 1.5))
                    for k in range(1, nmul):
                        xx = e0 + k * (e1 - e0) / nmul
                        prims.append((LineString([(xx, z + 0.3), (xx, z + h - 0.5)]), "A-ELEV-GLAZ"))
                elif kind == "open":
                    ncol = max(2, int((u1 - u0) / 6) + 1)
                    for k in range(ncol):
                        xx = u0 + k * (u1 - u0 - 0.45) / (ncol - 1)
                        prims.append((box(xx, z, xx + 0.45, z + h - 0.2).boundary, "A-ELEV-OTLN"))
                elif kind == "refuge":
                    prims.append((LineString([(e0, z + 1.1), (e1, z + 1.1)]), "A-ELEV-OTLN"))
        for g, lay in prims:
            c = g.intersection(vis.buffer(1e-6))
            dr.geom(c, lay)
        top = box(u0, H - 3.0, u1, H + 3.2).intersection(sil)
        vis_top = top.intersection(vis)
        occl = occl.union(sil)
        if vis_top.area < 0.3 * top.area:
            continue
        cxl = vis_top.centroid.x
        dr.text(cxl, H + 3.2 + 3.0, f"{t['id']}   {'S' if t['stilt'] else 'G'}+{len(t['floors']) - 1}   "
                f"H {H:.2f} m", 2.5, bold=True)
    # ground and earth
    dr.hatch(box(umin - 8, -0.8, umax + 8, 0), "A-ELEV-GRND", "EARTH", pscale=35.0, color=8)
    dr.line((umin - 8, 0), (umax + 8, 0), "A-ELEV-GRND")
    tallest = max(model["towers"], key=lambda q: q["H"])
    for fl in tallest["floors"]:
        dr.level(umin - 2.5, fl["z"], f"L{fl['level']}")
    dr.level(umin - 2.5, tallest["H"], "TERRACE")
    dr.dim((umax + 2.0, 0), (umax + 2.0, tallest["H"]), (umax + 5.0, 0), 90)


# ====================================================================== section
def draw_section(dr: Draw, model: dict, plates: Dict[str, Plate]):
    t = max(model["towers"], key=lambda q: q["H"])
    p = plates[t["plate"]]
    D = p.Dp
    bl = model["basement"]["levels"]
    bh = 3.3
    x0b, x1b = -12.0, D + 12.0
    # basement: slabs, retaining walls, raft
    for k in range(bl):
        zb = -(k + 1) * bh
        dr.hatch(box(x0b, zb - 0.2, x1b, zb), "A-SECT-MCUT", "SOLID", color=8)
        dr.rect(x0b, zb - 0.2, x1b - x0b, 0.2, "A-SECT-MCUT")
        dr.text(x0b + 1.0, zb + bh / 2, f"BASEMENT {k + 1}   PARKING", 2.2, "ML")
        dr.level(x0b - 2.5, zb, f"B{k + 1}")
    if bl:
        for xx in (x0b - 0.3, x1b):
            dr.hatch(box(xx, -bl * bh - 0.6, xx + 0.3, 0), "A-SECT-MCUT", "SOLID", color=8)
            dr.rect(xx, -bl * bh - 0.6, 0.3, bl * bh + 0.6, "A-SECT-MCUT")
        dr.hatch(box(x0b - 0.3, -bl * bh - 0.8, x1b + 0.3, -bl * bh - 0.2), "A-SECT-MCUT", "AR-CONC", pscale=8.0, color=8)
        dr.rect(x0b - 0.3, -bl * bh - 0.8, x1b - x0b + 0.6, 0.6, "A-SECT-MCUT")
    # ground + earth (outside the basement)
    gl0, gl1 = x0b - 8.0, x1b + 8.0
    depth = bl * bh + 1.0 if bl else 1.2
    earth = box(gl0, -depth, gl1, 0)
    if bl:
        earth = earth.difference(box(x0b - 0.3, -depth, x1b + 0.3, 0))
    dr.hatch(earth, "A-ELEV-GRND", "EARTH", pscale=35.0, color=8)
    dr.line((gl0, 0), (x0b - 0.3 if bl else 0.0, 0), "A-ELEV-GRND")
    dr.line((x1b + 0.3 if bl else D, 0), (gl1, 0), "A-ELEV-GRND")
    floors = t["floors"]
    for fl in floors:
        z, h = fl["z"], fl["h"]
        dr.hatch(box(0, z - 0.15, D, z), "A-SECT-MCUT", "SOLID", color=8)
        dr.rect(0, z - 0.15, D, 0.15, "A-SECT-MCUT")
        top = z + h - 0.15
        for wx, tw in ((0.0, T_EXT), (D - T_EXT, T_EXT)):
            if fl["use"] in ("stilt", "fire_check"):
                dr.rect(wx, z, tw, h - 0.15, "A-SECT-BEYD")  # columns beyond
                continue
            if fl["use"] == "commercial":
                dr.hatch(box(wx, top - 0.6, wx + tw, top), "A-SECT-MCUT", "SOLID", color=8)
                dr.rect(wx, top - 0.6, tw, 0.6, "A-SECT-MCUT")
                for gx in (wx + 0.08, wx + tw - 0.08):
                    dr.line((gx, z + 0.3), (gx, top - 0.6), "A-GLAZ")
                continue
            for (z0, z1) in ((z, z + 0.9), (z + 2.1, top)):
                dr.hatch(box(wx, z0, wx + tw, z1), "A-SECT-MCUT", "ANSI31", pscale=30.0, color=8)
                dr.rect(wx, z0, tw, z1 - z0, "A-SECT-MCUT")
            for gx in (wx + tw / 2 - 0.03, wx + tw / 2 + 0.03):
                dr.line((gx, z + 0.9), (gx, z + 2.1), "A-GLAZ")
        if fl["use"] == "residential":
            for wx in (p.D, p.D + p.c - T_INT):
                dr.hatch(box(wx, z, wx + T_INT, z + 0.0 + 2.1), "A-SECT-MCUT", "ANSI31", pscale=30.0, color=8)
                dr.rect(wx, z, T_INT, 2.1, "A-SECT-MCUT")
                dr.hatch(box(wx, z + 2.1, wx + T_INT, top), "A-SECT-MCUT", "ANSI31", pscale=30.0, color=8)
                dr.rect(wx, z + 2.1, T_INT, top - z - 2.1, "A-SECT-MCUT")
        lab = {"stilt": "STILT PARKING", "commercial": "COMMERCIAL", "residential": "RESIDENTIAL",
               "fire_check": "FIRE-CHECK FLOOR (OPEN)"}[fl["use"]]
        if fl["refuge"]:
            lab += " + REFUGE"
        dr.text(D + 9.5, z + h / 2, f"L{fl['level']}  {lab}", 2.0, "ML")
        dr.level(-2.5 if not bl else x0b - 2.5, z, f"L{fl['level']}")
    H = t["H"]
    dr.hatch(box(0, H - 0.15, D, H), "A-SECT-MCUT", "SOLID", color=8)
    dr.rect(0, H - 0.15, D, 0.15, "A-SECT-MCUT")
    for wx in (0.0, D - T_INT):
        dr.hatch(box(wx, H, wx + T_INT, H + 1.1), "A-SECT-MCUT", "ANSI31", pscale=30.0, color=8)
        dr.rect(wx, H, T_INT, 1.1, "A-SECT-MCUT")
    dr.rect(p.D - 1.0, H, p.c + 2.0, 3.2, "A-SECT-BEYD")
    dr.text(p.D + p.c / 2, H + 1.6, "MUMTY\n(BEYOND)", 1.6)
    dr.level(-2.5 if not bl else x0b - 2.5, H, "TERRACE")
    zs = [fl["z"] for fl in floors] + [H]
    dr.chain(zs, D + 3.0, False, at=D)
    dr.dim((D, 0), (D, H), (D + 6.0, 0), 90)
    dr.chain([0.0, p.D, p.D + p.c, D], -depth - 2.0 if bl else -2.2, True, at=0.0)


# ====================================================================== site plan
def draw_site(dr: Draw, model: dict, plates: Dict[str, Plate], rs):
    from .brief import Brief
    from .model import tower_env
    s = model["site"]
    plot = Polygon(s["plot"])
    for g in model["hardscape"]:
        dr.hatch(Polygon(g), "C-PAVE", "AR-CONC", pscale=6.0, color=8)
        dr.geom(Polygon(g), "C-PAVE")
    for g in model["green"]:
        dr.hatch(Polygon(g), "L-PLNT", "GRASS", pscale=20.0, color=3)
        dr.geom(Polygon(g), "L-PLNT")
    dr.pline(s["plot"][:-1], "C-PROP")
    # roads
    for e in s["edges"]:
        if e["kind"] == "front":
            (ax, ay), (bx, by) = e["a"], e["b"]
            L = math.hypot(bx - ax, by - ay)
            nx, ny = (by - ay) / L, -(bx - ax) / L
            w = e["road"]
            ext = 10.0
            ux, uy = (bx - ax) / L, (by - ay) / L
            A0 = (ax - ux * ext, ay - uy * ext)
            B0 = (bx + ux * ext, by + uy * ext)
            dr.line(A0, B0, "C-ROAD")
            dr.line((A0[0] + nx * w, A0[1] + ny * w), (B0[0] + nx * w, B0[1] + ny * w), "C-ROAD")
            dr.line((A0[0] + nx * w / 2, A0[1] + ny * w / 2), (B0[0] + nx * w / 2, B0[1] + ny * w / 2), "C-ROAD-CNTR")
            mx, my = (ax + bx) / 2 + nx * w * 0.72, (ay + by) / 2 + ny * w * 0.72
            dr.text(mx, my, f"{w:.2f} m WIDE ROAD", 3.0, rot=math.degrees(math.atan2(uy, ux)) % 180, bold=True)
            dr.dim((mx + ux * 18, my + uy * 18 - ny * w * 0.72), (mx + ux * 18 + nx * w, my + uy * 18 + ny * w - ny * w * 0.72),
                   (mx + ux * 20, my + uy * 20))
    if model["basement"]["levels"] and model["basement"]["polygon"]:
        dr.pline(model["basement"]["polygon"][:-1], "A-BASE")
        bpg = Polygon(model["basement"]["polygon"])
        bx0 = (bpg.bounds[2], bpg.bounds[1])
        dr.text(bx0[0] - 1.0, bx0[1] + 1.2, f"BASEMENT LINE ({model['basement']['levels']} LEVEL"
                f"{'S' if model['basement']['levels'] > 1 else ''})", 1.8, "MR", layer="A-ANNO-TEXT")
    br = Brief(**model["brief"])
    use_env = "residential" if br.building_type == "residential" else (
        "commercial" if br.building_type == "commercial" else "mixed")
    hmx = max(x["H"] for x in model["towers"])
    drawn = set()
    for t in model["towers"]:
        f, r, s_ = rs.setbacks(tower_env(rs, model["env0"], br, plates[t["plate"]], t["H"], t["n"], t["stilt"], use_env,
                                         Hmax=hmx))
        key = (round(f, 2), round(r, 2), round(s_, 2), round(t["tender"], 2))
        if key in drawn:
            continue
        drawn.add(key)
        kk = {"front": f, "rear": r, "side": s_}
        cuts = [LineString([e["a"], e["b"]]).buffer(max(kk[e["kind"]], t["tender"]), cap_style=2) for e in s["edges"]]
        reg = plot.difference(unary_union(cuts))
        for g in polys(reg):
            dr.geom(g, "C-PROP-SETB")
            c = list(g.exterior.coords)[0]
            dr.text(c[0] + 0.6, c[1] + 0.8, f"SETBACK LINE FOR H = {t['H']:.2f} m", 1.6, "BL", layer="C-PROP-SETB")
    # buildings
    for t in model["towers"]:
        fp = Polygon(t["footprint"])
        dr.hatch(fp, "A-BLDG", "ANSI31", pscale=150.0, color=8)
        dr.geom(fp, "A-BLDG")
        p = plates[t["plate"]]
        cores = []
        for r in p.core["stair"] + p.core["lift"]:
            x, y, w, h = r
            q = [to_site_pt(t, p, q) for q in [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]]
            dr.pline(q, "A-WALL-CORE")
            cores.append(Polygon(q))
        from shapely.ops import polylabel
        free = fp.difference(unary_union(cores).buffer(1.5)) if cores else fp
        big = max(polys(free) or [fp], key=lambda g: g.area)
        c = polylabel(big, 0.2)
        dr.text(c.x, c.y, f"{t['id']}\n{'S' if t['stilt'] else 'G'}+{len(t['floors']) - 1}\nH {t['H']:.2f} m", 3.0, bold=True)
    # plot dimensions (outside each edge)
    cen = plot.centroid
    for e in s["edges"]:
        (ax, ay), (bx, by) = e["a"], e["b"]
        L = math.hypot(bx - ax, by - ay)
        nx, ny = (by - ay) / L, -(bx - ax) / L
        if (ax + nx - cen.x) ** 2 + (ay + ny - cen.y) ** 2 < (ax - cen.x) ** 2 + (ay - cen.y) ** 2:
            nx, ny = -nx, -ny
        off = 4.0 if e["kind"] != "front" else -3.0
        dr.dim((ax, ay), (bx, by), (ax + nx * off, ay + ny * off))
    # setback / separation dimensions measured on the drawn buildings
    for t in model["towers"]:
        fp = Polygon(t["footprint"])
        for e in s["edges"]:
            ln = LineString([e["a"], e["b"]])
            a, b = nearest_points(fp, ln)
            if a.distance(b) > 0.3:
                dr.dim((a.x, a.y), (b.x, b.y), ((a.x + b.x) / 2 + 0.01, (a.y + b.y) / 2 + 0.01))
    tw = model["towers"]
    for i in range(len(tw)):
        for j in range(i + 1, len(tw)):
            A, B = Polygon(tw[i]["footprint"]), Polygon(tw[j]["footprint"])
            a, b = nearest_points(A, B)
            if a.distance(b) < 80:
                dr.dim((a.x, a.y), (b.x, b.y), ((a.x + b.x) / 2 + 0.01, (a.y + b.y) / 2 + 0.01))
    x0, y0, x1, y1 = s["bounds"]
    nv = s["north"]
    dr.insert("BP-NORTH", x1 + 10.0, y1 - 8.0, rot=math.degrees(math.atan2(nv[1], nv[0])) - 90)


def draw_basement(dr: Draw, model: dict, plates: Dict[str, Plate]):
    s = model["site"]
    dr.pline(s["plot"][:-1], "C-PROP")
    bp = Polygon(model["basement"]["polygon"])
    dr.hatch(bp.difference(bp.buffer(-0.3, join_style=2)), "A-WALL-PATT", "SOLID", color=8)
    dr.geom(bp, "A-WALL")
    dr.geom(bp.buffer(-0.3, join_style=2), "A-WALL")
    for t in model["towers"]:
        p = plates[t["plate"]]
        dr.geom(Polygon(t["footprint"]), "A-BASE")
        for r in p.core["stair"] + p.core["lift"]:
            x, y, w, h = r
            q = Polygon([to_site_pt(t, p, c) for c in [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]])
            dr.hatch(q.difference(q.buffer(-0.2, join_style=2)), "A-WALL-PATT", "SOLID", color=8)
            dr.geom(q, "A-WALL-CORE")
    c = bp.representative_point()
    bas = model["basement"]
    dr.text(c.x, c.y, f"BASEMENT PARKING  ({bas['levels']} LEVEL{'S' if bas['levels'] > 1 else ''})\n"
            f"{bas['area']:.0f} m² PER LEVEL   {bas.get('ecs_per_level', 0) * bas['levels']:.0f} ECS (AREA METHOD PER RULE SET)", 3.0)
    dr.text(c.x, c.y - 6.0, "Stall, ramp and column layout to be developed; ECS by area per bylaw", 2.0)


# ====================================================================== sheets and plotting
class SheetSet:
    def __init__(self, cad: CadDoc, meta: dict):
        self.cad, self.meta, self.sheets = cad, meta, []

    def add(self, number: str, title: str, subtitle: str, bb, scale: int):
        d = self.cad.doc
        lay = d.layouts.new(f"{number} {title[:24]}".replace("/", "-"))
        lay.page_setup(size=PAPER, margins=(0, 0, 0, 0), units="mm")
        m = self.meta
        lay.add_blockref("BP-A1", (0, 0), dxfattribs={"layer": "A-ANNO-TTLB"}).add_auto_attribs({
            "SHEETNO": number, "REV": "P1", "SCALE": f"1:{scale}" if scale else "NTS", "DATE": m["date"],
            "DRAWN": "bylawplan (generated) / —", "TITLE1": title.upper(), "TITLE2": subtitle,
            "TITLE3": m.get("option", ""), "PROJECT": m["project"], "SITE": m["site"], "SCHEME": m["scheme"],
            "RULES": m["rules"][:60], "RULES2": m["rules"][60:120], "CHECKS": m["checks"],
            "STATUS": "SCHEME DESIGN", "STATUS2": "Not for construction / submission until verified",
            "LEGEND1": "Layers: AIA/NCS.  Lineweights by layer.", "LEGEND2": "Units: mm.  Paper: A1 (841 x 594)."})
        tb = lay.query("INSERT").first
        for a in tb.attribs:  # keep every field inside the 110 mm title strip
            n = len(a.dxf.text)
            if n and n * 0.6 * a.dxf.height > 100.0:
                a.dxf.height = max(1.4, 100.0 / (0.6 * n))
        if bb is not None and scale:
            x0, y0, x1, y1 = VP_BOX
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2 + 6
            vw, vh = x1 - x0, y1 - y0 - 14
            mx, my = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
            vp = lay.add_viewport(center=(cx, cy), size=(vw, vh), view_center_point=(mx, my), view_height=vh * scale,
                                  dxfattribs={"layer": "A-ANNO-NPLT"})
            vp.dxf.flags = vp.dxf.flags | 16384  # display locked
            lay.add_text(f"{title.upper()}", height=5.0, dxfattribs={"style": "BP-TITLE", "layer": "A-ANNO-TEXT"}) \
                .set_placement((x0 + 14, y0 + 2), align=TA.BOTTOM_LEFT)
            lay.add_text(f"SCALE 1:{scale}", height=3.0, dxfattribs={"style": "BP-TEXT", "layer": "A-ANNO-TEXT"}) \
                .set_placement((x0 + 14, y0 - 3), align=TA.BOTTOM_LEFT)
            lay.add_circle((x0 + 6, y0 + 2), 5.5, dxfattribs={"layer": "A-ANNO-SYMB"})
            lay.add_text(number.split("-")[-1], height=3.0, dxfattribs={"style": "BP-TEXT", "layer": "A-ANNO-TEXT"}) \
                .set_placement((x0 + 6, y0 + 2), align=TA.MIDDLE_CENTER)
            lay.add_line((x0 + 14, y0 + 0.5), (x0 + 200, y0 + 0.5), dxfattribs={"layer": "A-ANNO-SYMB", "lineweight": 50})
        self.sheets.append((number, title, scale, lay))
        return lay


def _paper_table(lay, x, y, rows, widths, h=2.6, title=None):
    if title:
        lay.add_text(title, height=4.0, dxfattribs={"style": "BP-TITLE", "layer": "A-ANNO-TEXT"}) \
            .set_placement((x, y + 4), align=TA.BOTTOM_LEFT)
    rh = h * 2.1
    tot = sum(widths)
    for i, row in enumerate(rows):
        yy = y - i * rh
        lay.add_line((x, yy), (x + tot, yy), dxfattribs={"layer": "A-ANNO-TTLB", "lineweight": 18 if i else 35})
        xx = x
        for c, w in zip(row, widths):
            lay.add_text(str(c)[:int(w / (h * 0.62))], height=h,
                         dxfattribs={"style": "BP-TITLE" if i == 0 else "BP-TEXT", "layer": "A-ANNO-TEXT"}) \
                .set_placement((xx + 1.5, yy - rh / 2), align=TA.MIDDLE_LEFT)
            xx += w
    yb = y - len(rows) * rh
    lay.add_line((x, yb), (x + tot, yb), dxfattribs={"layer": "A-ANNO-TTLB", "lineweight": 35})
    xx = x
    for w in [0] + widths:
        xx += w
        lay.add_line((xx, y), (xx, yb), dxfattribs={"layer": "A-ANNO-TTLB", "lineweight": 18})
    return yb


def build_cad_set(model: dict, plates: Dict[str, Plate], rs, rows: List[dict], met: dict, odir: str,
                  project: str = "Group housing scheme") -> dict:
    cad = CadDoc()
    s = model["site"]
    road = max([e["road"] for e in s["edges"] if e["kind"] == "front"] + [0])
    meta = {"date": datetime.date.today().strftime("%d.%m.%Y"), "project": project,
            "site": f"Plot {s['area']:.0f} m²  |  road {road:.1f} m  |  {model['brief'].get('jurisdiction') or ''}",
            "scheme": f"{model['name']}: {met['towers']} building(s) {', '.join(met['floors'])}  |  {met['units_total']} flats",
            "rules": model["rules_name"], "checks": f"Compliance: {met['checks_pass']}/{met['checks_total']} checks pass",
            "option": model["name"]}
    S = SheetSet(cad, meta)
    plan_sheets = []

    # ---- site plan
    x0, y0, x1, y1 = s["bounds"]
    ox, oy = cad.region(x1 - x0 + 60, y1 - y0 + 60)
    sc = pick_scale((x1 - x0 + 50) * MM, (y1 - y0 + 50) * MM)
    dr = Draw(cad, ox - x0 * MM, oy - y0 * MM, sc)
    draw_site(dr, model, plates, rs)
    plan_sheets.append(("A-100", "Site plan", "Setbacks, separations and plot dimensions as built in the model", dr.bbox(), sc))
    # ---- basement
    if model["basement"]["levels"] and model["basement"]["polygon"]:
        ox, oy = cad.region(x1 - x0 + 60, y1 - y0 + 60)
        dr = Draw(cad, ox - x0 * MM, oy - y0 * MM, sc)
        draw_basement(dr, model, plates)
        plan_sheets.append(("A-101", "Basement plan", "Typical basement level", dr.bbox(), sc))
    # ---- floor plans
    done = []
    tallest = max(model["towers"], key=lambda q: q["H"])
    n = 0
    for t in model["towers"]:
        p = plates[t["plate"]]
        for fl in t["floors"]:
            key = (p.pid, fl["use"], fl["refuge"])
            if key in done:
                continue
            done.append(key)
            nm = {"stilt": "Stilt floor plan", "commercial": "Typical commercial floor plan",
                  "residential": "Typical floor plan", "fire_check": "Fire-check floor plan"}[fl["use"]]
            if fl["refuge"]:
                nm = f"Refuge floor plan (L{fl['level']})"
            users = ", ".join(x["id"] for x in model["towers"] if x["plate"] == p.pid)
            levels = [f2["level"] for x in model["towers"] if x["plate"] == p.pid for f2 in x["floors"]
                      if f2["use"] == fl["use"] and f2["refuge"] == fl["refuge"]]
            sc_ = pick_scale((p.L + 10.5) * MM, (p.Dp + 14.5) * MM)
            ox, oy = cad.region(p.L + 20, p.Dp + 20)
            dr = Draw(cad, ox, oy, sc_)
            secx = None
            if t is tallest and fl["use"] == "residential" and not fl["refuge"] and p.units:
                u0 = min((u for u in p.units if u.row == "B"), key=lambda u: u.x0, default=p.units[0])
                secx = u0.x0 + u0.module.W / 2
            draw_plan(dr, p, fl["use"], t["refuge_unit"], fl["refuge"], t.get("refuge_area", 0.0), section_x=secx)
            lv = f"levels L{min(levels)}–L{max(levels)}" if len(set(levels)) > 1 else f"level L{levels[0]}"
            plan_sheets.append((f"A-2{n:02d}", nm, f"Plate {p.pid} ({users}), {lv}. Plate shown unrotated; see site plan",
                                dr.bbox(), sc_))
            n += 1
    # ---- flat plans (1:50, several per sheet)
    n = 0
    for pid in sorted({t["plate"] for t in model["towers"]}):
        p = plates[pid]
        seen = []
        group = []
        for u in p.units:
            key = (u.module.utype, u.module.variant)
            if u.row != "B" or key in seen:
                continue
            seen.append(key)
            group.append(u)
        for i in range(0, len(group), 3):
            chunk = group[i:i + 3]
            totw = sum(u.module.W for u in chunk) + 6.0 * (len(chunk) - 1) + 8
            maxd = max(u.module.D for u in chunk) + 10
            sc_ = pick_scale(totw * MM, maxd * MM)
            ox, oy = cad.region(totw + 10, maxd + 10)
            dr = Draw(cad, ox, oy, sc_)
            xx = 0.0
            for u in chunk:
                draw_unit(dr, p, u, xx)
                xx += u.module.W + 6.0
            plan_sheets.append((f"A-3{n:02d}", f"Flat plans, plate {pid}", ", ".join(f"{u.module.utype} ({u.module.variant})"
                                                                                     for u in chunk), dr.bbox(), sc_))
            n += 1
    # ---- elevations and section
    from .render import VIEWS
    for i, view in enumerate(VIEWS):
        H = max(t["H"] for t in model["towers"]) + 12
        Wd = math.hypot(x1 - x0, y1 - y0) + 30
        sc_ = pick_scale(Wd * MM, H * MM)
        ox, oy = cad.region(Wd + 20, H + 10)
        dr = Draw(cad, ox, oy + 5 * MM, sc_)
        draw_elevation(dr, model, plates, view)
        plan_sheets.append((f"A-40{i}", view, "Hidden lines removed; levels in metres", dr.bbox(), sc_))
    t = tallest
    p = plates[t["plate"]]
    sc_ = pick_scale((p.Dp + 50) * MM, (t["H"] + model["basement"]["levels"] * 3.3 + 14) * MM)
    ox, oy = cad.region(p.Dp + 60, t["H"] + 30)
    dr = Draw(cad, ox + 25 * MM, oy + 15 * MM, sc_)
    draw_section(dr, model, plates)
    plan_sheets.append(("A-500", f"Section A-A through {t['id']}", "Across the building depth (see section mark on plan)",
                        dr.bbox(), sc_))

    # ---- cover sheet (drawing list, area statement, compliance summary)
    cover = S.add("A-000", "Cover, drawing list and statements", meta["scheme"], None, 0)
    lst = [["SHEET", "TITLE", "SCALE"]] + [["A-000", "Cover, drawing list and statements", "—"]] + \
          [[a, b, f"1:{e}"] for a, b, c, d, e in plan_sheets]
    yb = _paper_table(cover, 30, 560, lst, [24, 150, 22], title="DRAWING LIST")
    area = [["ITEM", "VALUE"], ["Plot area", f"{s['area']:.1f} m²"], ["Buildings", ", ".join(met["floors"])],
            ["Heights (m)", ", ".join(f"{h:.2f}" for h in met.get("heights", []))],
            ["Flats", ", ".join(f"{k}: {v}" for k, v in met.get("units", {}).items())],
            ["FAR", str(met.get("far", ""))[:70]], ["Ground coverage", str(met.get("coverage", ""))],
            ["Basements", str(met.get("basements", ""))]]
    _paper_table(cover, 30, yb - 18, area, [50, 160], title="AREA STATEMENT")
    keys = ("FAR", "Ground coverage", "Building height", "Parking", "Setback", "Distance between", "Green",
            "Inclusionary", "Custom")
    comp = [["SCOPE", "CHECK", "REQUIRED", "PROVIDED", "STATUS"]]
    for r in rows:
        if any(r["check"].startswith(k) for k in keys) and len(comp) < 34:
            comp.append([r["scope"], r["check"][:44], str(r["required"])[:34], str(r["provided"])[:34], r["status"]])
    _paper_table(cover, 260, 560, comp, [18, 120, 98, 98, 16], h=2.2,
                 title=f"COMPLIANCE SUMMARY ({met['checks_pass']}/{met['checks_total']} PASS; full list in compliance.csv)")
    for args in plan_sheets:
        S.add(*args)

    try:
        cad.doc.layouts.delete("Layout1")  # ezdxf's default empty sheet
    except Exception:
        pass
    dxf_path = os.path.join(odir, "drawings.dxf")
    cad.doc.saveas(dxf_path)
    pdf_path, pngs = plot_sheets(dxf_path, [(a, b, c, lay.name) for a, b, c, lay in S.sheets], odir)
    return {"dxf": dxf_path, "pdf": pdf_path, "png": pngs, "sheets": [(a, b, c) for a, b, c, _ in S.sheets]}


def plot_sheets(dxf_path: str, sheets, odir: str, dpi: int = 90):
    """Plot every sheet of a saved DXF (reading the file back gives each layout its main viewport,
    which the plot needs) to one vector PDF plus a PNG per sheet."""
    import pymupdf as fitz
    from ezdxf.addons.drawing import Frontend, RenderContext, config, layout
    from ezdxf.addons.drawing import pymupdf as pmb
    cfg = config.Configuration(color_policy=config.ColorPolicy.MONOCHROME_LIGHT_BG,
                               lineweight_policy=config.LineweightPolicy.ABSOLUTE,
                               background_policy=config.BackgroundPolicy.WHITE)
    doc = ezdxf.readfile(dxf_path)
    out = fitz.open()
    pngs = []
    page = layout.Page(PAPER[0], PAPER[1], layout.Units.mm)
    st = layout.Settings(fit_page=False, scale=1.0)
    for number, title, scale, lname in sheets:
        lay = doc.layouts.get(lname)
        be = pmb.PyMuPdfBackend()
        Frontend(RenderContext(doc), be, config=cfg).draw_layout(lay)
        one = fitz.open("pdf", be.get_pdf_bytes(page, settings=st))
        out.insert_pdf(one)
        png = os.path.join(odir, f"{number}.png")
        one[0].get_pixmap(dpi=dpi).save(png)  # raster from the vector page (the backend's own raster clips viewports at some dpi)
        pngs.append(png)
    pdf_path = os.path.join(odir, "drawings.pdf")
    out.save(pdf_path)
    return pdf_path, pngs
