"""Plot geometry: local frame, edge typing, buildable regions per height band,
rasterisation and maximal-rectangle cover used by the massing solver."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Dict, List, Tuple

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union

from .brief import Brief


@dataclass
class Edge:
    a: Tuple[float, float]
    b: Tuple[float, float]
    kind: str  # front | rear | side
    road: float = 0.0

    @property
    def line(self) -> LineString:
        return LineString([self.a, self.b])


class Site:
    def __init__(self, brief: Brief):
        pts = [tuple(map(float, p)) for p in brief.plot]
        poly = Polygon(pts)
        if not poly.is_valid or poly.area <= 0:
            raise ValueError("Plot polygon is invalid (self-intersecting or zero area).")
        ccw = poly.exterior.is_ccw
        n = len(pts)
        roads = {int(i) % n: float(w) for i, w in zip(brief.road_edges, brief.road_widths)}
        if not roads:
            raise ValueError("At least one plot edge must abut a road.")
        if not ccw:  # reverse, remapping edge indices
            pts = pts[::-1]
            roads = {(n - 2 - i) % n: w for i, w in roads.items()}
        prim = max(roads, key=lambda i: roads[i])
        a, b = np.array(pts[prim]), np.array(pts[(prim + 1) % n])
        ang = math.atan2(*(b - a)[::-1])
        c, s = math.cos(-ang), math.sin(-ang)
        rot = lambda p: (c * p[0] - s * p[1], s * p[0] + c * p[1])
        rp = [rot(p) for p in pts]
        mx, my = min(p[0] for p in rp), min(p[1] for p in rp)
        self._ang, self._off = ang, (mx, my)
        lp = [(round(x - mx, 6), round(y - my, 6)) for x, y in rp]
        self.poly = Polygon(lp)
        self.area = self.poly.area
        self.road = max(roads.values())
        nd = math.radians(brief.north_deg) - ang
        self.north = (math.cos(nd), math.sin(nd))
        self.edges: List[Edge] = []
        for i in range(n):
            p0, p1 = lp[i], lp[(i + 1) % n]
            if i in roads:
                self.edges.append(Edge(p0, p1, "front", roads[i]))
                continue
            dx, dy = p1[0] - p0[0], p1[1] - p0[1]
            L = math.hypot(dx, dy) or 1.0
            nx, ny = dy / L, -dx / L  # outward normal for CCW polygon
            self.edges.append(Edge(p0, p1, "rear" if ny > 0.7 else "side"))
        minx, miny, maxx, maxy = self.poly.bounds
        self.bounds = (minx, miny, maxx, maxy)

    # ---------------------------------------------------------------- regions
    def region(self, dist: Dict[str, float]) -> Polygon:
        cuts = []
        for e in self.edges:
            d = dist.get(e.kind, 0.0)
            if d > 0:
                r = d / math.cos(math.pi / 32) + 0.01  # chord-safe radius (quad_segs=8)
                cuts.append(e.line.buffer(r, quad_segs=8))
        reg = self.poly.difference(unary_union(cuts)) if cuts else self.poly
        return reg

    def buildable(self, band) -> Polygon:
        return self.region({"front": band.front, "rear": band.rear, "side": band.side})

    def basement_region(self, setback: float, front: Optional[float] = None) -> Polygon:
        return self.region({"front": setback if front is None else front, "rear": setback, "side": setback})


class DistanceField:
    """Distances from cell centres to the plot edges of each kind; any setback triple then gives the
    buildable mask in O(cells). A cell is kept only if every point of it satisfies the setbacks
    (centre distance >= setback + half diagonal), so results are conservative."""

    def __init__(self, site: "Site", cell: float = 0.5):
        self.cell = cell
        minx, miny, maxx, maxy = site.bounds
        self.x0 = math.floor(minx / cell) * cell
        self.y0 = math.floor(miny / cell) * cell
        self.nx = int(math.ceil((maxx - self.x0) / cell))
        self.ny = int(math.ceil((maxy - self.y0) / cell))
        xs = self.x0 + (np.arange(self.nx) + 0.5) * cell
        ys = self.y0 + (np.arange(self.ny) + 0.5) * cell
        X, Y = np.meshgrid(xs, ys)
        hd = cell * math.sqrt(2) / 2
        self.hd = hd
        P = np.stack([X.ravel(), Y.ravel()], 1)
        d = {k: np.full(len(P), np.inf) for k in ("front", "rear", "side")}
        dall = np.full(len(P), np.inf)
        for e in site.edges:
            a, b = np.array(e.a), np.array(e.b)
            ab = b - a
            t = np.clip(((P - a) @ ab) / max(ab @ ab, 1e-12), 0, 1)
            dist = np.linalg.norm(P - (a + t[:, None] * ab), axis=1)
            d[e.kind] = np.minimum(d[e.kind], dist)
            dall = np.minimum(dall, dist)
        shapely.prepare(site.poly)
        inside = shapely.contains_xy(site.poly, P[:, 0], P[:, 1]) & (dall >= hd)
        self.inside = inside.reshape(self.ny, self.nx)
        self.d = {k: v.reshape(self.ny, self.nx) for k, v in d.items()}

    def mask(self, front: float, rear: float, side: float):
        return (self.inside & (self.d["front"] >= front + self.hd) & (self.d["rear"] >= rear + self.hd)
                & (self.d["side"] >= side + self.hd))

    def cover(self, front, rear, side, min_dim=6.0, max_rects=10):
        return rect_cover_mask(self.mask(front, rear, side), self.x0, self.y0, self.cell, min_dim, max_rects)


def rect_cover(region, cell: float = 0.5, min_dim: float = 6.0, max_rects: int = 10) -> List[Tuple[float, float, float, float]]:
    """Greedy cover of a region by maximal axis-aligned rectangles of fully-inside cells."""
    if region.is_empty:
        return []
    minx, miny, maxx, maxy = region.bounds
    x0 = math.floor(minx / cell) * cell
    y0 = math.floor(miny / cell) * cell
    nx = int(math.ceil((maxx - x0) / cell))
    ny = int(math.ceil((maxy - y0) / cell))
    if nx <= 0 or ny <= 0:
        return []
    xs = x0 + np.arange(nx) * cell
    ys = y0 + np.arange(ny) * cell
    X, Y = np.meshgrid(xs, ys)
    boxes = shapely.box(X.ravel(), Y.ravel(), X.ravel() + cell, Y.ravel() + cell)
    shapely.prepare(region)
    M = shapely.contains(region, boxes).reshape(ny, nx)
    return rect_cover_mask(M, x0, y0, cell, min_dim, max_rects)


def rect_cover_mask(M, x0, y0, cell, min_dim=6.0, max_rects=10):
    ny, nx = M.shape
    if not M.any():
        return []
    md = int(math.ceil(min_dim / cell))
    # enumerate maximal rectangles via histogram method
    cands = set()
    h = np.zeros(nx, dtype=int)
    for r in range(ny):
        h = np.where(M[r], h + 1, 0)
        stack: List[Tuple[int, int]] = []  # (start, height)
        for c in range(nx + 1):
            cur = h[c] if c < nx else 0
            start = c
            while stack and stack[-1][1] > cur:
                s0, hh = stack.pop()
                if hh >= md and (c - s0) >= md:
                    cands.add((s0, r - hh + 1, c, r + 1))  # x0,y0,x1,y1 in cells (exclusive)
                start = s0
            if cur > 0 and (not stack or stack[-1][1] < cur):
                stack.append((start, cur))
    if not cands:
        return []
    C = np.array(sorted(cands))
    unc = M.copy()
    rects = []
    total = M.sum()
    for _ in range(max_rects):
        P = np.zeros((ny + 1, nx + 1), dtype=np.int64)
        P[1:, 1:] = unc.cumsum(0).cumsum(1)
        gain = P[C[:, 3], C[:, 2]] - P[C[:, 1], C[:, 2]] - P[C[:, 3], C[:, 0]] + P[C[:, 1], C[:, 0]]
        j = int(np.argmax(gain))
        if gain[j] <= 0.03 * total and rects:
            break
        cx0, cy0, cx1, cy1 = C[j]
        unc[cy0:cy1, cx0:cx1] = False
        rects.append((x0 + cx0 * cell, y0 + cy0 * cell, x0 + cx1 * cell, y0 + cy1 * cell))
    return rects
