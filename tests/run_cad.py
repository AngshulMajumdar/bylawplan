"""CAD drawing-set checks: DXF structure (units, layers, blocks, dimensions, layouts, viewport scales),
DXF audit, and the plotted PDF (one A1 page per layout, every page carries ink).
Run: python tests/run_cad.py"""
import os
import shutil
import sys
import tempfile

import ezdxf
import pymupdf as fitz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from planner.brief import Brief
from planner.pipeline import run
from planner.rules import load_rules

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
fails = []


def ok(c, msg):
    print(("  PASS " if c else "  FAIL ") + msg)
    if not c:
        fails.append(msg)


CASES = [("WB residential 30 m", "wb_municipal_2007.json", dict(road_widths=[30.0])),
         ("WB mixed 24 m", "wb_municipal_2007.json", dict(building_type="mixed", road_widths=[24.0])),
         ("DL group housing + EWS 24 m", "delhi_mpd2047_ubbl2016.json", dict(road_widths=[24.0]))]
for name, fx, kw in CASES:
    print(f"== {name}")
    od = tempfile.mkdtemp()
    r = run(Brief(num_options=1, time_per_option=15, **kw), load_rules(os.path.join(FX, fx)), od, render=True)[0]
    f = r["files"]
    ok("cad_error" not in f, f"CAD set built ({f.get('cad_error', '')})")
    doc = ezdxf.readfile(f["dxf"][0])
    aud = doc.audit()
    ok(not aud.has_errors, f"DXF audit clean ({len(aud.errors)} errors)")
    ok(doc.header["$INSUNITS"] == 4, "units millimetres")
    for lay in ("A-WALL", "A-DOOR", "A-GLAZ", "A-ANNO-DIMS", "A-GRID", "C-PROP-SETB", "A-ANNO-TTLB"):
        ok(lay in doc.layers, f"layer {lay}")
    ok(doc.layers.get("A-ANNO-NPLT").dxf.plot == 0, "viewport layer is no-plot")
    msp = doc.modelspace()
    nd = len(msp.query("DIMENSION"))
    ok(nd > 100, f"{nd} associative dimensions")
    tags = msp.query('INSERT[name=="BP-ROOMTAG"]')
    ok(len(tags) > 20 and all(t.get_attrib_text("AREA").endswith("m²") for t in tags), f"{len(tags)} attributed room tags")
    ok(len(msp.query('INSERT[name=="BP-GRIDBUBBLE"]')) > 10, "grid bubbles")
    ok(len(msp.query('HATCH[layer=="A-WALL-PATT"]')) > 10, "wall poché")
    layouts = [n for n in doc.layout_names_in_taborder() if n != "Model"]
    ok(len(layouts) == len(f["sheets"]) and len(layouts) >= 10, f"{len(layouts)} paper-space sheets")
    std = {20, 25, 50, 75, 100, 125, 150, 200, 250, 300, 400, 500, 750, 1000, 1250, 1500, 2000, 2500, 5000}
    good = True
    for n in layouts:
        L = doc.layouts.get(n)
        ok_size = abs(L.dxf_layout.dxf.paper_width - 841) < 1 and abs(L.dxf_layout.dxf.paper_height - 594) < 1
        for vp in L.query("VIEWPORT"):
            if vp.dxf.id == 1:
                continue
            s = vp.dxf.view_height / vp.dxf.height
            good &= round(s) in std and abs(s - round(s)) < 1e-6
        good &= ok_size
    ok(good, "every sheet A1, every viewport at a standard scale")
    pdf = fitz.open(f["pdf"])
    ok(pdf.page_count == len(layouts), f"PDF has {pdf.page_count} pages")
    ok(all(abs(p.rect.width / 72 * 25.4 - 841) < 1 for p in pdf), "PDF pages A1")
    blank = [i for i, p in enumerate(pdf) if len(p.get_drawings()) < 50]
    ok(not blank, f"every PDF page has linework{(' (blank: ' + str(blank) + ')') if blank else ''}")
    ok(len(f["png"]) == len(layouts) and all(os.path.getsize(p) > 20_000 for p in f["png"]), "PNG previews")
    # 3D: interactive viewer page and the detailed GLB
    ok("viewer_error" not in f and os.path.exists(f.get("viewer", "")), f"3D viewer built ({f.get('viewer_error', '')})")
    import json as _j
    import trimesh
    html = open(f["viewer"], encoding="utf-8").read()
    sc = _j.loads(html.split('<script id="scene-data" type="application/json">')[1].split("</script>")[0].replace("<\\/", "</"))
    nfl = sum(len(t["floors"]) for t in r["model"]["towers"])
    ok(len(sc["instances"]) == nfl and all(i["t"] in sc["templates"] for i in sc["instances"]),
       f"viewer: {len(sc['instances'])} floor instances of {len(sc['templates'])} floor templates")
    ok("importmap" in html and "data:text/javascript;base64," in html, "viewer is self-contained (three.js inlined)")
    g = trimesh.load(f["glb"])
    ok(len(g.geometry) >= len(sc["templates"]) * 3, f"GLB: {len(g.geometry)} meshes, {len(g.graph.nodes_geometry)} nodes")
    shutil.rmtree(od, ignore_errors=True)

print("\nALL CHECKS PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
