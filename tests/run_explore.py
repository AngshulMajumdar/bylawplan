"""Design-space exploration checks: every explored scheme passes the full independent check, no two share a
form, Pareto flags are exact, representatives are drawn, thumbnails and the trade-off chart exist, and any
other scheme can be drawn on demand.  Run: python tests/run_explore.py"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from planner.brief import Brief
from planner.explore import CRITERIA
from planner.pipeline import render_candidate, run
from planner.rules import load_rules

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
fails = []


def ok(c, msg):
    print(("  PASS " if c else "  FAIL ") + msg)
    if not c:
        fails.append(msg)


for name, fx, kw in [("WB residential 30 m", "wb_municipal_2007.json", dict(road_widths=[30.0])),
                     ("DL group housing + EWS 24 m", "delhi_mpd2047_ubbl2016.json", dict(road_widths=[24.0]))]:
    print(f"== {name}")
    od = tempfile.mkdtemp()
    res = run(Brief(num_options=3, explore=True, num_candidates=14, explore_time=6, **kw),
              load_rules(os.path.join(FX, fx)), od, render=False)
    sp = res[0]["space"]
    C = sp["candidates"]
    ok(len(C) >= 8, f"{len(C)} schemes explored")
    ok(all(r["status"] == "PASS" for c in C for r in c["rows"]), "every explored scheme passes every check")
    forms = {(c["crit"]["towers"], tuple(sorted(len(t["floors"]) for t in c["model"]["towers"])), c["crit"]["basements"])
             for c in C}
    ok(len(forms) == len(C), "no two schemes share a form")
    ok(len({c["crit"]["towers"] for c in C}) >= 3, f"building counts explored: {sorted({c['crit']['towers'] for c in C})}")

    def dom(b, a):
        return all(s * b["crit"][k] >= s * a["crit"][k] for k, _, s in CRITERIA) and \
            any(s * b["crit"][k] > s * a["crit"][k] for k, _, s in CRITERIA)
    exact = all(c["pareto"] == (not any(dom(b, c) for b in C if b is not c)) for c in C)
    ok(exact and any(c["pareto"] for c in C), f"Pareto flags exact ({sum(c['pareto'] for c in C)} Pareto-optimal)")
    reps = [c for c in C if c.get("rep")]
    ok(len(reps) == len(res) == 3 and all(c.get("option") for c in reps), "3 representatives returned as options")
    ok(max(c["crit"]["yield"] for c in reps) == max(c["crit"]["yield"] for c in C), "highest-yield scheme is an option")
    ok(all(os.path.getsize(c["thumb"]) > 5000 for c in C) and os.path.getsize(sp["plot"]) > 20000,
       "thumbnails and trade-off chart written")
    other = next(c for c in C if not c.get("option"))
    r = render_candidate(sp, other["id"], od)
    ok(r["released"] and os.path.exists(r["files"]["pdf"]) and os.path.exists(r["files"].get("viewer", "")),
       f"scheme {other['id']} drawn on demand (PDF set + 3D viewer)")
    shutil.rmtree(od, ignore_errors=True)

print("\nALL CHECKS PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
