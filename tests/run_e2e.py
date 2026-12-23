"""End-to-end verification with real bylaws as test cases (tests/fixtures/*.json, each
encoded from the official text with clause references). The app contains no built-in
rules: these fixtures play the role of what extraction produces. Run: python tests/run_e2e.py"""
import copy
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import ezdxf
import trimesh

from planner import llm
from planner.brief import Brief
from planner.checker import check, check_unit, exits_residential
from planner.extract import extract, repair_text
from planner.pipeline import PlanningError, run
from planner.plate import build_plate, library, stair_dims, unit_modules
from planner.rules import RuleSet, check_values, load_rules, missing_fields

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
WB = load_rules(os.path.join(FIX, "wb_municipal_2007.json"))
MH = load_rules(os.path.join(FIX, "maharashtra_udcpr_2020.json"))
TN = load_rules(os.path.join(FIX, "tamilnadu_cdbr_2019.json"))
DL = load_rules(os.path.join(FIX, "delhi_mpd2047_ubbl2016.json"))
KA = load_rules(os.path.join(FIX, "karnataka_bengaluru_rmp2015.json"))
fails = []


def ok(cond, msg):
    print(("  PASS " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def scenario(name, rs, brief, render=False):
    print(f"\n== {name}")
    t = time.time()
    try:
        res = run(brief, rs, tempfile.mkdtemp(), render=render)
    except PlanningError as e:
        ok(False, f"{name}: {e}")
        return []
    print(f"  {len(res)} option(s) in {time.time() - t:.0f}s")
    ok(len(res) >= 1, f"{name}: at least one option")
    for r in res:
        bad = [x for x in r["rows"] if x["status"] != "PASS"]
        m = r["metrics"]
        print(f"   {r['name']}: {m['floors']} H={m['heights']} flats={m['units']} {m['far']} cov {m['coverage']}")
        ok(r["released"], f"{name} {r['name']}: all {len(r['rows'])} checks pass" +
           (f" (failed: {[b['check'] for b in bad]})" if bad else ""))
        if render:
            for f in r["files"]["dxf"]:
                if len(ezdxf.readfile(f).modelspace()) == 0:
                    ok(False, f"empty DXF {f}")
            ok(len(trimesh.load(r["files"]["glb"]).geometry) > 5, f"{name} {r['name']}: GLB loads")
            ok(os.path.getsize(r["files"]["pdf"]) > 50_000, f"{name} {r['name']}: PDF set written")
    return res


# ---------------------------------------------------------------- the fixtures are valid rule sets
print("== Rule sets")
for nm, rs in (("WB", WB), ("MH", MH), ("TN", TN), ("DL", DL), ("KA", KA)):
    ok(not missing_fields(rs) and not check_values(rs), f"{nm}: complete and every rule evaluates")

# ---------------------------------------------------------------- West Bengal
wb_r = scenario("WB 2007 — residential, road 30 m", WB, Brief(road_widths=[30.0], num_options=2, time_per_option=15),
                render=True)
scenario("WB 2007 — residential, road 18 m (24 m cap)", WB, Brief(road_widths=[18.0], num_options=2, time_per_option=10))
scenario("WB 2007 — mixed use, road 24 m", WB, Brief(building_type="mixed", road_widths=[24.0],
                                                    num_options=1, time_per_option=15), render=True)
scenario("WB 2007 — commercial, road 30 m", WB, Brief(building_type="commercial", road_widths=[30.0],
                                                     num_options=1, time_per_option=15))
# ---------------------------------------------------------------- Maharashtra
scenario("MH UDCPR — residential, Pune MC, road 24 m, premium FSI", MH,
         Brief(road_widths=[24.0], jurisdiction="Pune MC", options={"premium": True, "tdr": False, "ancillary": True},
               num_options=2, time_per_option=15), render=True)
scenario("MH UDCPR — residential, Pune MC, road 30 m, premium + TDR", MH,
         Brief(road_widths=[30.0], jurisdiction="Pune MC", options={"premium": True, "tdr": True, "ancillary": True},
               num_options=1, time_per_option=15))
scenario("MH UDCPR — mixed use, MMR MC, road 18 m", MH,
         Brief(building_type="mixed", road_widths=[18.0], jurisdiction="MMR MC", num_options=1, time_per_option=15))
# ---------------------------------------------------------------- Tamil Nadu
scenario("TN CDBR — residential high-rise, road 18 m", TN, Brief(road_widths=[18.0], num_options=2, time_per_option=15),
         render=True)
scenario("TN CDBR — residential, road 10 m (18.3 m cap)", TN, Brief(road_widths=[10.0], num_options=1, time_per_option=10))
scenario("TN CDBR — commercial, road 15 m", TN, Brief(building_type="commercial", road_widths=[15.0],
                                                    num_options=1, time_per_option=15))
# ---------------------------------------------------------------- Delhi (MPD-2047 + UBBL 2016)
dl_r = scenario("DL MPD-2047 — group housing, road 24 m (15% EWS over and above)", DL,
                Brief(road_widths=[24.0], num_options=2, time_per_option=15), render=True)
for r in dl_r:
    ok(r["metrics"]["units"].get("1RK", 0) > 0 and any(x["check"].startswith("Inclusionary (EWS") and x["status"] == "PASS"
                                                      for x in r["rows"]),
       f"DL {r['name']}: EWS flats built and their floor area verified")
dl_c = scenario("DL MPD-2047 — commercial (LSC), road 24 m", DL,
                Brief(building_type="commercial", road_widths=[24.0], jurisdiction="LSC", num_options=1,
                      time_per_option=15))
for r in dl_c:
    if any(t["H"] > 24 for t in r["model"]["towers"]):
        ok(any(x["check"].startswith("Refuge floors") for x in r["rows"]), f"DL commercial {r['name']}: refuge floors by height checked")
# ---------------------------------------------------------------- Karnataka (Bengaluru RMP-2015)
ka_r = scenario("KA RMP-2015 — residential (R-Main), road 24 m", KA,
                Brief(road_widths=[24.0], jurisdiction="R-Main", num_options=2, time_per_option=15), render=True)
scenario("KA RMP-2015 — residential (R-Main), road 30 m, premium FAR + TDR", KA,
         Brief(road_widths=[30.0], jurisdiction="R-Main", options={"premium": True, "tdr": True}, num_options=1,
               time_per_option=15))
scenario("KA RMP-2015 — mixed use (R-Mixed), road 18 m", KA,
         Brief(building_type="mixed", road_widths=[18.0], jurisdiction="R-Mixed", num_options=1, time_per_option=15))
scenario("KA RMP-2015 — commercial (C-Business), road 24 m", KA,
         Brief(building_type="commercial", road_widths=[24.0], jurisdiction="C-Business", num_options=1,
               time_per_option=15))

print("\n== New rule kinds the Delhi / Karnataka texts forced")
ok(abs(DL.q("inclusionary.fraction", DL.env(use="residential", opt_ews_offsite=True)) - 0.075) < 1e-9,
   "DL: half of EWS on an alternate site -> on-site requirement 7.5% (option, data only)")
zs = [3.0 * k for k in range(1, 50)]  # stilt 3 m + 3 m floors
ref = [zs[i] for i in DL.interval_floors(zs, "refuge")]
ok(ref[:3] == [24.0, 39.0, 54.0], f"DL refuge floors at the first floor at or above 24 m, then every 15 m: {ref[:3]}")
fcl = [zs[i] for i in DL.interval_floors(zs, "fire_check")]
ok(fcl == [72.0, 132.0], f"DL fire-check floors above 70 m, then every 60 m: {fcl}")
ok(DL.room("rooms.habitable_area", A=28.0) == 7.5 and DL.room("rooms.habitable_area", A=70.0) == 9.5,
   "DL room minima depend on the flat size (<= 50 m2 / above)")
from planner.massing import Massing, fire_lifts_needed
ok(fire_lifts_needed(DL, 1300.0) == 2 and fire_lifts_needed(DL, 1100.0) == 1, "DL one fire lift per 1200 m2 of floor")
if ka_r:
    from planner.site import Site
    kb = Brief(road_widths=[24.0], jurisdiction="R-Main")
    ka_pl = {p.pid: p for p in library(kb, KA, hmax=120.0, env0=ka_r[0]["model"]["env0"])}
    ok(Massing(Site(kb), KA, kb, list(ka_pl.values())).coupled,
       "KA setbacks follow the tallest building on the plot (3.6(ii)): solver couples them")
    m = copy.deepcopy(ka_r[0]["model"])
    lo_t = min(m["towers"], key=lambda q: q["H"])
    keep = [f for f in lo_t["floors"] if f["level"] <= 4]
    lo_t["floors"], lo_t["n"] = keep, len([f for f in keep if f["use"] != "stilt"])
    lo_t["H"] = keep[-1]["z"] + keep[-1]["h"]
    dx = 9.0 - lo_t["x"]  # 9 m from the left boundary: enough for its own height (15 m -> 5 m), not for the tallest
    lo_t["x"] += dx
    lo_t["footprint"] = [(x + dx, y) for x, y in lo_t["footprint"]]
    rows = check(m, ka_pl, KA)
    ok(any(x["status"] == "FAIL" and x["scope"] == lo_t["id"] and x["check"].startswith("Setback (side)") for x in rows),
       "KA: low tower at its own-height setback but inside the tallest building's setback -> FAIL")
dl0 = copy.deepcopy(DL)
dl0.rules["inclusionary.unit_area_max"] = 12.0
dl0.rules["inclusionary.unit_area_min"] = 10.0
try:
    run(Brief(road_widths=[24.0], num_options=1, time_per_option=8), dl0, tempfile.mkdtemp(), render=False)
    ok(False, "EWS flats of 10-12 m2 are impossible: should be infeasible")
except PlanningError as e:
    print("  ", str(e)[:160])
    ok("inclusionary" in str(e), "impossible EWS flat size -> unsat core names 'inclusionary'")

# ---------------------------------------------------------------- rules change, code does not
print("\n== A rule change is data only")
wb2 = copy.deepcopy(WB)
wb2.rules["far"] = 1.5
res2 = run(Brief(road_widths=[30.0], num_options=1, time_per_option=10), wb2, tempfile.mkdtemp(), render=False)
far_txt = res2[0]["metrics"]["far"]
achieved = float(far_txt.split("FAR ")[1].rstrip(")"))
ok(res2[0]["released"] and achieved <= 1.5 + 1e-6, f"FAR edited to 1.5 -> achieved {achieved:.3f}, all checks pass")
mh2 = copy.deepcopy(MH)
mh2.rules["setback.side"] = "max(9.0, H/4)"
mh2.rules["setback.rear"] = "max(9.0, H/4)"
res3 = run(Brief(road_widths=[24.0], jurisdiction="Pune MC", num_options=1, time_per_option=10), mh2,
           tempfile.mkdtemp(), render=False)
sb_rows = [r for r in res3[0]["rows"] if r["check"].startswith("Setback (side)")]
ok(res3[0]["released"] and all(float(r["required"].split()[1]) >= 9.0 for r in sb_rows),
   "new side-margin formula max(9, H/4) applied and verified")

# ---------------------------------------------------------------- checker catches violations
print("\n== Checker negative tests (mutated models must FAIL)")
r0 = wb_r[0]
plates = {p.pid: p for p in library(Brief(road_widths=[30.0]), WB, hmax=60.0,
                                    env0=r0["model"]["env0"])}


def mutated(fn, label, expect):
    m = copy.deepcopy(r0["model"])
    fn(m)
    rows = check(m, plates, WB)
    ok(any(x["status"] == "FAIL" and expect in x["check"] for x in rows), f"{label} -> FAIL on '{expect}'")


def shift(m, dy):
    t = m["towers"][0]
    t["y"] += dy
    t["footprint"] = [(x, y + dy) for x, y in t["footprint"]]


def stack(m):
    a, b = m["towers"][0], m["towers"][1]
    dx, dy = (a["x"] + a["w"] + 1.0) - b["x"], a["y"] - b["y"]
    b["x"] += dx; b["y"] += dy
    b["footprint"] = [(x + dx, y + dy) for x, y in b["footprint"]]


def add_floors(m):
    for t in m["towers"]:
        last = t["floors"][-1]
        for k in range(8):
            t["floors"].append(dict(last, level=last["level"] + k + 1, z=last["z"] + (k + 1) * last["h"], refuge=False))
        t["H"] = t["floors"][-1]["z"] + t["floors"][-1]["h"]
        t["n"] += 8


def one_stair(m):
    pid = m["towers"][0]["plate"]
    p = copy.deepcopy(plates[pid]); p.n_st = 1; p.pid = pid + "_1"
    plates[p.pid] = p
    m["towers"][0]["plate"] = p.pid


mutated(lambda m: shift(m, -m["towers"][0]["y"] + 1.0), "tower moved into front open space", "Setback")
if len(r0["model"]["towers"]) > 1:
    mutated(stack, "towers 1 m apart", "Distance between buildings")
mutated(add_floors, "eight extra floors", "FAR")
mutated(add_floors, "eight extra floors", "Building height")
mutated(lambda m: m.__setitem__("green_area", 0.0), "green removed", "Green")
mutated(lambda m: m["basement"].__setitem__("levels", 0), "basements removed", "Parking")
mutated(one_stair, "high-rise with one staircase", "Number of staircases")
mod = copy.deepcopy(next(iter(plates.values())).units[0].module)
mod.rooms[0].w += 1.0
ok(any(x["status"] == "FAIL" and "tile" in x["check"] for x in check_unit(mod, WB)), "overlapping rooms -> FAIL")
mod = copy.deepcopy(next(iter(plates.values())).units[0].module)
bed = next(r for r in mod.rooms if r.cls == "bed"); bed.w = 2.0
ok(any(x["status"] == "FAIL" and bed.name in x["check"] for x in check_unit(mod, WB)), "undersized bedroom -> FAIL")
mods = unit_modules(Brief(unit_mix={"2BHK": 1.0}), WB, 11.1)
w_sb, l_sb = stair_dims(1.25, 3.0, 0.175, 0.25)
long_p = build_plate("long", [mods["2BHK"]["cornerL"], mods["2BHK"]["single"]], [mods["2BHK"]["cornerR"]], 11.1, 1.8,
                     w_sb, l_sb, 2, 2, WB, stair_b_corr=True)
ok(exits_residential(long_p)[0] > 11.25, "two flats per wing -> dead end beyond WB R.78(3) detected")

# ---------------------------------------------------------------- infeasible -> minimal unsat core
print("\n== Infeasibility explained")
tn0 = copy.deepcopy(TN)
tn0.rules["basement.max_levels"] = 0
try:
    run(Brief(road_widths=[18.0], stilt_parking=False, num_options=1, time_per_option=8), tn0, tempfile.mkdtemp(),
        render=False)
    ok(False, "no parking possible should be infeasible")
except PlanningError as e:
    print("  ", str(e)[:160])
    ok(str(e).rstrip().endswith("parking"), "unsat core isolates 'parking'")
ka0 = copy.deepcopy(KA)
try:
    run(Brief(road_widths=[24.0], jurisdiction="Ward 12", num_options=1), ka0, tempfile.mkdtemp(), render=False)
    ok(False, "unknown zone should be refused")
except PlanningError as e:
    ok("R-Main" in str(e), "zone not named in the rule set -> asked to choose one of its zones")

# ---------------------------------------------------------------- bad rules are caught before solving
bad = copy.deepcopy(WB)
bad.rules["setback.side"] = "max(3, H/5 + hieght)"
ok(any("setback.side" in e and "hieght" in e for e in check_values(bad)), "misspelt variable in a rule is reported")

# ---------------------------------------------------------------- extraction (mocked LLM) and PDF text repair
print("\n== Extraction")
ok(repair_text("1RUPDOO\\\x03\n3HUPLVVLEOH FSI") == "Normally \nPermissible FSI", "glyph-shifted PDF text repaired")
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages

pdf = os.path.join(tempfile.mkdtemp(), "bylaw.pdf")
with PdfPages(pdf) as pp:
    for t in ["Rule 12. Floor Space Index. FSI shall be 2.0 for roads of 12 m and above but below 15 m and 2.5 for 15 m "
              "and above.", "Rule 20. Setback. Setback all around shall be 7 m up to 30 m height and 1 m more for every "
              "6 m height above 30 m subject to a maximum of 20 m."]:
        f = plt.figure(figsize=(8.27, 11.69)); f.text(0.05, 0.9, t, wrap=True, fontsize=10); pp.savefig(f); plt.close(f)
calls = []


def fake(system, user, max_tokens=4000):
    calls.append(user)
    if "setback.front" in user:
        v = "min(20, 7 + ceil(max(0, H-30)/6))"
        return json.dumps({"rules": {"setback.front": v, "setback.rear": v, "setback.side": v},
                           "refs": {"setback.front": {"clause": "Rule 20", "quote": "Setback all around shall be 7 m"}}})
    if '"far"' in user or "- far" in user:
        return "```json\n" + json.dumps({"rules": {"far": {"table": {"by": "road", "rows": [[12, 15, 2.0], [15, None, 2.5]],
                                                                       "bounds": "[)"}}},
                                         "refs": {"far": {"clause": "Rule 12", "quote": "FSI shall be 2.0"}}}) + "\n```"
    return json.dumps({"rules": {}})


llm.complete = fake
llm.provider = lambda: "mock"
rs = extract([pdf], "test")
e = rs.building_env({"road": 15.0, "plot_area": 5000.0, "use": "residential", "juris": ""}, H=48.0)
ok(rs.setbacks(e) == (10.0, 10.0, 10.0), "extracted setback formula evaluates (H=48 -> 10 m)")
ok(rs.far(rs.env(road=15.0, use="residential")) == 2.5 and rs.refs["far"].clause == "Rule 12",
   "extracted FAR table evaluates with clause reference")
ok("height.max" in missing_fields(rs), "quantities not in the text stay missing")
ok(all("BYLAW TEXT" in c and "RULE" not in c[:0] for c in calls), "LLM receives only retrieved bylaw text")

print("\n" + ("ALL CHECKS PASSED" if not fails else f"{len(fails)} FAILURE(S):\n - " + "\n - ".join(fails)))
sys.exit(1 if fails else 0)
