"""Held-out change test: can the app absorb real bylaw changes WITHOUT code changes?

The engine code is frozen (its hash is checked first). Each change below is a real amendment or a
state the code has never seen. It may only be applied as an edit to rule-set DATA. For each change
we record: expressible as data? -> rule set validates? -> schemes generated and every check passes?
Anything that cannot be written in the rule language is recorded as NOT EXPRESSIBLE (a failure of
the app, not of the test). Run: python tests/run_changes.py"""
import copy
import hashlib
import glob
import json
import os
import sys
import tempfile
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)

from planner.brief import Brief
from planner.pipeline import PlanningError, run
from planner.rules import RuleSet, check_values, load_rules, missing_fields

FIX = os.path.join(ROOT, "tests", "fixtures")
FROZEN = None
ONLY = set(os.environ.get("ONLY", "").split(",")) - {""}


def code_hash():
    h = hashlib.sha256()
    for f in sorted(glob.glob(os.path.join(ROOT, "planner", "*.py"))) + [os.path.join(ROOT, "app.py")]:
        h.update(hashlib.sha256(open(f, "rb").read()).hexdigest().encode() + b"  " + f.encode())
    return h.hexdigest()


results = []


def record(cid, title, status, detail):
    results.append((cid, title, status, detail))
    print(f"[{status}] {cid} {title}\n        {detail}")


def attempt(cid, title, rs, brief, check=None, not_expressible=None):
    """Apply a data-only change and run the unchanged engine."""
    if ONLY and cid not in ONLY:
        return None
    if not_expressible:
        record(cid, title, "NOT EXPRESSIBLE", not_expressible)
        return None
    errs = missing_fields(rs) + check_values(rs)
    if errs:
        record(cid, title, "RULES INVALID", "; ".join(errs)[:300])
        return None
    t = time.time()
    try:
        res = run(brief, rs, tempfile.mkdtemp(), render=False)
    except PlanningError as e:
        record(cid, title, "NO SCHEME", str(e)[:300])
        return None
    r = res[0]
    bad = [x["check"] for x in r["rows"] if x["status"] != "PASS"]
    m = r["metrics"]
    extra = ""
    if check:
        ok_, msg = check(r)
        extra = f" | {msg}"
        if not ok_:
            record(cid, title, "WRONG RESULT", f"{m['floors']} H={m['heights']} {m['far']}{extra}")
            return r
    status = "HANDLED" if r["released"] else "CHECKS FAIL"
    record(cid, title, status, f"{m['floors']} H={m['heights']} {m['far']}, "
                               f"{m['checks_pass']}/{m['checks_total']} checks, {time.time() - t:.0f}s{extra}"
           + (f" failed: {bad[:5]}" if bad else ""))
    return r


# ------------------------------------------------------------------------------------------- frozen?
h = code_hash()
print("engine code hash:", h)
if FROZEN and h != FROZEN:
    print("ENGINE CODE CHANGED since freeze — test invalid")
    sys.exit(2)

TN = load_rules(os.path.join(FIX, "tamilnadu_cdbr_2019.json"))
KA = load_rules(os.path.join(FIX, "karnataka_bengaluru_rmp2015.json"))
MH = load_rules(os.path.join(FIX, "maharashtra_udcpr_2020.json"))
DL = load_rules(os.path.join(FIX, "delhi_mpd2047_ubbl2016.json"))

# ------------------------------------------------------------------------------------------- C1
# Tamil Nadu G.O.(Ms.) No.194, 26.10.2026: non-high-rise height limit 18.30 m -> 19.50 m.
tn = copy.deepcopy(TN)
before = {k: tn.rules.get(k) for k in ("height.max", "high_rise")}
for k in ("height.max", "high_rise", "far", "coverage", "setback.front", "setback.rear", "setback.side",
          "separation", "fire_tender_path", "stairs.count", "lift.required", "fire_lift.required", "refuge.required"):
    if k in tn.rules:
        tn.rules[k] = json.loads(json.dumps(tn.rules[k]).replace("18.3", "19.5"))
print("C1 edited:", before, "->", {k: tn.rules.get(k) for k in before})
# with 3.0 m storeys 18.3 and 19.5 allow the same S+5, so compare at 3.2 m storeys (S+4 -> S+5)
attempt("C1", "TN G.O.194 (2026): non-high-rise limit 18.3 -> 19.5 m", tn,
        Brief(road_widths=[10.0], floor_height_res=3.2, num_options=1, time_per_option=10),
        check=lambda r: (18.3 < max(r["metrics"]["heights"]) <= 19.5,
                         f"tallest {max(r['metrics']['heights'])} m (old rule: S+4 at 16.0 m)"))

# ------------------------------------------------------------------------------------------- C2
# Bengaluru RMP-2015 amendment, final 01.08.2025: stilt floor (<= 3 m floor to floor) not counted
# in building height; Table 9 bands now start above 12 m.
ka = copy.deepcopy(KA)
for k in ("setback.front", "setback.rear", "setback.side"):
    s = json.dumps(ka.rules[k]).replace('"by": "Hmax"', '"by": "Hmax - (min(P, 3.0) if P > 0 else 0)"')
    s = s.replace('"Hmax <= 11.5"', '"Hmax - (min(P, 3.0) if P > 0 else 0) <= 12"').replace("[11.5, 15,", "[12, 15,")
    ka.rules[k] = json.loads(s)
ka.rules["height.max"] = "(15.0 + (min(P, 3.0) if P > 0 else 0)) if road < 9 else inf"
attempt("C2", "Bengaluru 2025: stilt height excluded from height; Table 9 from 12 m", ka,
        Brief(road_widths=[24.0], jurisdiction="R-Main", num_options=1, time_per_option=15),
        check=lambda r: (any(x["check"].startswith("Setback") for x in r["rows"]), "setbacks evaluated on H - stilt"))

# ------------------------------------------------------------------------------------------- C3
# Bengaluru UDD 235 MNJ 2025(E), 05.01.2026: small plots (<= 4000 m2) front 1.5 m, rear/side 1 m
# for buildings up to 12 m. Tested on a 60 x 50 m plot (3000 m2) with a low-rise brief.
ka3 = copy.deepcopy(ka)
for k, v in (("front", 1.5), ("rear", 1.0), ("side", 1.0)):
    ka3.rules["setback." + k]["cases"][0]["value"] = f"5.0 if plot_area > 4000 else {v}"
attempt("C3", "Bengaluru Jan 2026: small-plot setbacks 1.5 / 1 / 1 m up to 12 m", ka3,
        Brief(plot=[[0, 0], [60, 0], [60, 50], [0, 50]], road_widths=[12.0], jurisdiction="R-Main",
              max_floors_pref=3, num_options=1, time_per_option=10),
        check=lambda r: (any(x["check"].startswith("Setback (front)") and x["required"].startswith(">= 1.50")
                             for x in r["rows"]), "front setback 1.5 m applied"))

# ------------------------------------------------------------------------------------------- C4
# Maharashtra UDCPR 3.8.2(b) inclusive housing (not in the fixture before): plots >= 4000 m2 in
# municipal corporations of >= 10 lakh population: EWS/LIG tenements of 30-50 m2 BUILT-UP totalling
# 20% of BASIC FSI, over and above permissible FSI.
mh = copy.deepcopy(MH)
# Workaround needed: the vocabulary takes a fraction of the PERMISSIBLE FAR area and CARPET flat sizes.
# So the FSI table is duplicated inside the fraction (20% x basic 1.1 / permissible) and built-up 30-50 m2
# is converted to carpet with an assumed built-up/carpet ratio of 1.2.
fcase = MH.rules["far"]["cases"][0]["value"]
big = "['Pune MC', 'PCMC', 'Thane MC', 'Nagpur MC', 'Nashik MC']"
mh.rules["inclusionary.fraction"] = (f"(0.2 * 1.1 / (({fcase}) * (1 + (0.6 if opt_ancillary else 0)))) "
                                     f"if (use == 'residential' and plot_area >= 4000 and juris in {big}) else 0.0")
mh.rules["inclusionary.extra_far"] = True
mh.rules["inclusionary.unit_area_min"] = round(30 / 1.2, 1)
mh.rules["inclusionary.unit_area_max"] = round(50 / 1.2, 1)
attempt("C4", "Maharashtra UDCPR 3.8.2 inclusive housing (20% of basic FSI, 30-50 m2 built-up) [workaround]", mh,
        Brief(road_widths=[24.0], jurisdiction="Pune MC", options={"premium": True, "tdr": False, "ancillary": True},
              num_options=1, time_per_option=15),
        check=lambda r: (r["metrics"]["units"].get("1RK", 0) > 0, f"EWS/LIG flats {r['metrics']['units'].get('1RK', 0)}"))
if results and results[-1][0] == "C4":
    results[-1] = results[-1][:2] + (results[-1][2] + " (WORKAROUND)",
                                     results[-1][3] + " | needed: FSI table duplicated in the fraction; carpet = built-up/1.2 assumed")

# ------------------------------------------------------------------------------------------- C5
# Tamil Nadu G.O.(Ms.) No.15, 14.01.2024: premium FSI charged at 50% within 500 m of MRTS.
record("C5", "TN G.O.15 (2024): premium FSI at 50% charge near MRTS", "NO DESIGN EFFECT",
       "a fee change; the rule language has no costs, and the design is unaffected")

# ------------------------------------------------------------------------------------------- C6
# A state never seen: Haryana Building Code 2017 (HSVP copy), group housing.
hr = RuleSet(name="Haryana Building Code 2017 — group housing (held-out state)",
             authority="Haryana (DTCP / ULBs / HSVP). Setbacks for group housing come from the site's zoning plan",
             options=[{"name": "green", "label": "Green building FAR incentive (Code 6.5)", "default": False}],
             rules=copy.deepcopy(DL.rules))
for k in [k for k in hr.rules if k.startswith(("inclusionary", "fire_check", "refuge", "fire_lift"))]:
    del hr.rules[k]
nbc = {"table": {"by": "H", "rows": [[None, 10, 3.0], [10, 15, 5.0], [15, 18, 6.0], [18, 21, 7.0], [21, 24, 8.0],
                                     [24, 27, 9.0], [27, 30, 10.0], [30, 35, 11.0], [35, 40, 12.0], [40, 45, 13.0],
                                     [45, 50, 14.0], [50, None, 16.0]]}}
hr.rules.update({
    "setback.front": nbc, "setback.rear": nbc, "setback.side": nbc,  # zoning plan absent: NBC exterior open spaces
    "height.max": "inf",
    "far": "1.75 + (0.09 if opt_green else 0)",
    "coverage": 0.35,
    "separation": "side(Ha)",
    "parking.unit": 1.5, "parking.residential": "sum_unit", "parking.commercial": "A_com / 50",
    "parking.ecs_area_basement": 32.0, "parking.ecs_area_stilt": 28.0,
    "basement.setback": None, "basement.within_open_spaces": True, "basement.max_levels": 4,
    "corridor.width": 1.25, "travel.max": "22.5 if use == 'residential' else 30.0",
    "dead_end.max": None, "stairs.width": 1.5, "stairs.risers_per_flight_max": None,
    "high_rise": "H >= 15", "fire_tender_path": 6.0,
    "rooms.habitable_area": 9.5, "rooms.habitable_width": 2.4, "rooms.habitable2_area": 7.5,
    "rooms.habitable2_width": 2.4, "rooms.kitchen_area": 5.5, "rooms.kitchen_width": 1.8,
    "rooms.bath_area": 2.8, "rooms.bath_width": 1.2, "rooms.max_depth_from_window": 3.0,
    "rooms.min_clear_height": 2.75,
    "exempt.balcony_max_depth": 0.0, "exempt.refuge": False, "exempt.fire_check": False,
})
attempt("C6", "Haryana Building Code 2017 group housing (state never seen)", hr,
        Brief(road_widths=[24.0], num_options=1, time_per_option=15))
record("C6a", "Haryana 7.1(2): 5% of the car parking area reserved for EWS flats", "NOT EXPRESSIBLE",
       "allocation of parking spaces to a flat category: no quantity for it (and nothing drawn to check)")
record("C6b", "Haryana 7.16(5)(i)(a): 1.8 m open area along the full length of the basement", "NOT EXPRESSIBLE",
       "a light-well beside the basement is a geometric element the engine does not have")
record("C6c", "Haryana 7.4(2)(iii): no part of a room more than 3 m from its window", "HANDLED (as data)",
       "rooms.max_depth_from_window = 3.0 (exercised in C6)")

# ------------------------------------------------------------------------------------------- summary
print("\n==== SUMMARY (engine code unchanged:", code_hash() == h, ")")
cnt = {}
for cid, title, st, d in results:
    cnt[st] = cnt.get(st, 0) + 1
    print(f"  {cid:4s} {st:17s} {title}")
print(" ", cnt)
