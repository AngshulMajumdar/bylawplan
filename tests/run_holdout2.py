"""Held-out round 2 (after custom rules were added; engine code FROZEN before these rules were read).

Source: Model Building Construction and Development Byelaws for Development Authorities of Uttar Pradesh,
2025 (invest.up.gov.in copy), group housing: 3.2.4.2, 3.2.4.9 (+ notes), 3.3.3, 3.3.4.1, 3.3.4.3, 4.2.x,
4.3.x. Every numeric design rule in those clauses is listed; each is written as rule DATA only (fixed
quantities or custom rules) or recorded as not expressible. Then schemes are generated and re-checked.
Also re-tries the two Haryana rules that round 1 could not express.
Run: python tests/run_holdout2.py <frozen-hash>"""
import copy
import hashlib
import glob
import os
import sys
import tempfile
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from planner.brief import Brief
from planner.pipeline import PlanningError, run
from planner.rules import RuleSet, check_values, load_rules, missing_fields


def code_hash():
    h = hashlib.sha256()
    for f in sorted(glob.glob(os.path.join(ROOT, "planner", "*.py"))) + [os.path.join(ROOT, "app.py")]:
        h.update(open(f, "rb").read())
    return h.hexdigest()


h0 = code_hash()
print("engine code hash", h0)
if len(sys.argv) > 1 and sys.argv[1] != h0:
    print("ENGINE CHANGED SINCE FREEZE: test invalid")
    sys.exit(2)

# ------------------------------------------------------------------ the rule inventory (as read)
# (id, clause, rule, how written)  how: Q = fixed quantity, C = custom rule, W = workaround, X = not expressible,
# N = no design effect / not applicable to what the app builds
INV = [
    ("U1", "3.2.4.2/3.2.4.9", "setbacks 5 m up to 15 m; by height bands 5..12 m above", "Q"),
    ("U2", "3.2.4.9 n.3", "margin between blocks = setback of higher block or 6 m, whichever higher", "Q"),
    ("U3", "3.2.4.9 n.3", "block length max 200 m", "C"),
    ("U4", "3.2.4.9 n.4", "edge setback by the height of the higher block ALONG THAT EDGE", "W"),
    ("U5", "3.2.4.9 n.2", "alternative: smaller ground setbacks with setbacks on upper floors", "X"),
    ("U6", "4.2.8", "FAR by road width: base + purchasable + premium purchasable; built-up / non-built-up", "Q"),
    ("U7", "4.2.8", "coverage: whatever remains after setbacks and open space", "Q"),
    ("U8", "4.2.4", "height unrestricted", "Q"),
    ("U9", "4.2.6", "parks/open areas 10% (zonal plan) or 15% of net plot area, plots >= 3000 m2", "Q"),
    ("U10", "4.2.8 n.3", "commercial at most 5% of availed FAR", "C"),
    ("U11", "4.2.8 n.3", "commercial in a residential building: ground floor only", "C"),
    ("U12", "4.2.8 n.7", "balconies up to 2 m free of FAR", "Q"),
    ("U13", "4.2.8 n.7", "balcony > 2 m not allowed where buildings are < 9 m apart (up to 6 m)", "C"),
    ("U14", "4.2.8 n.8 / 4.3.1", "10% of units EWS (carpet 30-35) and 10% LIG (carpet 35-45)", "C+W"),
    ("U15", "4.3.5(iii)", "EWS/LIG floor area free of FAR", "W"),
    ("U16", "4.3.7(ii)", "EWS/LIG buildings in built-up areas max 17.5 m", "C"),
    ("U17", "3.3.4.3", "parking per DU by floor area; EWS 2 m2/DU, LIG 4 m2/DU; +10% visitors", "Q"),
    ("U18", "3.3.4.1", "ECS: basement 32, covered 28, open 23 m2", "Q"),
    ("U19", "3.3.3(ii)", "basement after leaving 6 m from the plot boundary (plots >= 1500 m2)", "Q"),
    ("U20", "3.3.4.7(ii)", "6 m motorable around the building for fire fighting", "Q"),
    ("U21", "4.2.2/4.2.3", "min plot 1000 (built-up) / 1500 m2; min road 9 / 12 m", "C"),
    ("U22", "4.2.8 n.4", "up to 10 m2 lift lobby free of FAR", "Q"),
    ("U23", "4.2.8 n.4", "services etc. capped at 5% of availed FAR", "X"),
    ("U24", "4.3.8(iii)/(iv)", "separate parking block: 10% ancillary; distance = setback of higher block or 6 m", "N"),
    ("U25", "4.3.10/4.3.11", "EWS/LIG cost ceilings, shelter fee", "N"),
]

bands = {"table": {"by": "H", "bounds": "[)", "rows": [[None, 15.0001, 5.0], [15.0001, 17.5, 5.0], [17.5, 21, 6.0],
                                                     [21, 27, 7.0], [27, 33, 8.0], [33, 39, 9.0], [39, 45, 10.0],
                                                     [45, 51, 11.0], [51, None, 12.0]]}}
UP = RuleSet(
    name="Uttar Pradesh Model Building Byelaws 2025 — group housing (held-out round 2)",
    authority="UP Development Authorities. juris: 'built-up' | 'non-built-up'",
    jurisdictions=["non-built-up", "built-up"],
    options=[{"name": "purchasable", "label": "Buy purchasable FAR", "default": True},
             {"name": "premium", "label": "Buy premium purchasable FAR", "default": False},
             {"name": "zdp", "label": "Plot is part of a zonal development plan", "default": True}],
    rules={
        "setback.front": bands, "setback.rear": bands, "setback.side": bands,             # U1 (Hmax = edge, U4 W)
        "height.max": "inf",                                                                 # U8
        "far": ("(2.5 + (1.25 if road >= 12 else 0) * opt_purchasable + (1.25 if 12 <= road < 24 else "
                "(3.75 if road >= 24 else 0)) * opt_premium) if juris == 'non-built-up' else "
                "(1.5 + (0.3 if road < 12 else (0.75 if road < 24 else 1.5)) * opt_purchasable + "
                "(0.3 if road < 12 else (0.75 if road < 24 else 2.25)) * opt_premium)"),       # U6 (>=45 m UR not used)
        "coverage": None,                                                                    # U7
        "separation": "max(side(Ha), 6.0)",                                                  # U2
        "separation.own_open_spaces": False,
        "high_rise": "H > 15", "fire_tender_path": 6.0,                                      # U20
        "green.fraction": "(0.10 if opt_zdp else 0.15) if plot_area >= 3000 else 0.0",      # U9 (net plot ~ plot)
        "parking.unit": {"table": {"by": "A", "rows": [[None, 35, 2.0 / 23], [35, 45, 4.0 / 23], [45, 50, 2.0 / 23],
                                                       [50, 100, 1.0], [100, 150, 1.25], [150, None, 1.5]]}},
        "parking.residential": "sum_unit * 1.10",                                            # U17
        "parking.commercial": "A_com / 100 * 2.0",
        "parking.ecs_area_basement": 32.0, "parking.ecs_area_stilt": 28.0,                  # U18
        "basement.setback": "6.0 if plot_area >= 1500 else 0.0", "basement.max_levels": 3,  # U19
        "exempt.balcony_max_depth": 2.0, "exempt.lift_lobby_max": 10.0,                     # U12, U22
        # inclusionary trigger for EWS flats (U14/U15 workaround): free of FAR, 30-35 m2 carpet
        "inclusionary.fraction": "0.06 if use == 'residential' else 0.0",
        "inclusionary.extra_far": True, "inclusionary.unit_area_min": 30.0, "inclusionary.unit_area_max": 34.9,
        # not in the clauses read: NBC-style defaults (flagged)
        "stairs.count": "2 if H > 15 else 1", "stairs.width": 1.5, "travel.max": "22.5 if use == 'residential' else 30.0",
        "corridor.width": 1.5, "lift.required": "H > 15", "rooms.min_clear_height": 2.75,
        "refuge.required": "H > 24", "fire_lift.required": "H > 15",
    },
    custom=[
        {"id": "U3", "scope": "tower", "require": "length <= 200", "label": "block length <= 200 m", "clause": "3.2.4.9 n.3"},
        {"id": "U10", "scope": "site", "require": "far_com <= 0.05 * far_area", "label": "commercial <= 5% of FAR",
         "clause": "4.2.8 n.3"},
        {"id": "U11", "scope": "tower", "require": "com_floors <= 1", "when": "use != 'commercial'",
         "label": "commercial on ground floor only", "clause": "4.2.8 n.3"},
        {"id": "U13", "scope": "unit", "require": "balcony_depth <= 2.0", "label": "balcony <= 2 m (buildings may be < 9 m apart)",
         "clause": "4.2.8 n.7"},
        {"id": "U14a", "scope": "site", "require": "units_1RK >= 0.10 * units", "when": "use == 'residential'",
         "label": "EWS >= 10% of units", "clause": "4.2.8 n.8"},
        {"id": "U14b", "scope": "site", "require": "units_1BHK >= 0.10 * units", "when": "use == 'residential'",
         "label": "LIG >= 10% of units", "clause": "4.2.8 n.8"},
        {"id": "U14c", "scope": "unit", "require": "A >= 35 and A < 45", "when": "utype == '1BHK'",
         "label": "LIG carpet 35-45 m2", "clause": "4.3.3"},
        {"id": "U16", "scope": "tower", "require": "H <= 17.5", "when": "inclusive and juris == 'built-up'",
         "label": "EWS/LIG building <= 17.5 m in built-up area", "clause": "4.3.7(ii)"},
        {"id": "U21", "scope": "site", "require": "plot_area >= (1000 if juris == 'built-up' else 1500) and "
                                                  "road >= (9 if juris == 'built-up' else 12)",
         "label": "minimum plot and road", "clause": "4.2.2/4.2.3"},
    ],
)

results = []


def attempt(cid, title, rs, brief, expect_fail=None):
    errs = missing_fields(rs) + check_values(rs)
    if errs:
        results.append((cid, "RULES INVALID", "; ".join(errs)[:300]))
        print(cid, "RULES INVALID", errs)
        return None
    t = time.time()
    try:
        res = run(brief, rs, tempfile.mkdtemp(), render=False)
    except PlanningError as e:
        st = "CORRECTLY REFUSED" if expect_fail and expect_fail in str(e) else "NO SCHEME"
        results.append((cid, st, str(e)[:260]))
        print(f"[{st}] {cid} {title}\n   {str(e)[:260]}")
        return None
    r = res[0]
    m = r["metrics"]
    st = "HANDLED" if r["released"] and not expect_fail else ("WRONG: should have failed" if expect_fail else "CHECKS FAIL")
    cust = [x for x in r["rows"] if x["check"].startswith("Custom")]
    results.append((cid, st, f"{m['floors']} H={m['heights']} {m['units']} {m['far']}"))
    print(f"[{st}] {cid} {title}  ({time.time() - t:.0f}s)\n   {m['floors']} H={m['heights']} units={m['units']} "
          f"{m['far']}  {m['checks_pass']}/{m['checks_total']} checks")
    for x in cust:
        print(f"     {x['status']} {x['scope']}: {x['check']} | {x['provided']}")
    return r


print("\n== UP inventory:", len(INV), "rules")
for i in INV:
    print(f"  {i[0]:4s} {i[3]:4s} {i[1]:18s} {i[2]}")

up_brief = dict(road_widths=[24.0], jurisdiction="non-built-up", unit_mix={"1BHK": 0.15, "2BHK": 0.45, "3BHK": 0.40},
                unit_areas={"1BHK": 40.0, "2BHK": 70.0, "3BHK": 100.0}, num_options=1, time_per_option=20)
attempt("R2-1", "UP group housing, non-built-up, 24 m road, purchasable FAR", UP, Brief(**up_brief))
attempt("R2-2", "UP mixed use with 2 commercial floors (rule U11 allows ground floor only)", UP,
        Brief(**dict(up_brief, building_type="mixed", commercial_floors=2, unit_mix={"2BHK": 0.5, "3BHK": 0.5})),
        expect_fail="custom")
attempt("R2-3", "UP mixed use with 1 commercial floor", UP,
        Brief(**dict(up_brief, building_type="mixed", commercial_floors=1, unit_mix={"2BHK": 0.5, "3BHK": 0.5})))

# ------------------------------------------------------------------ Haryana rules round 1 could not express
sys.argv = [sys.argv[0]]
src = open(os.path.join(ROOT, "tests", "run_changes.py")).read()
DL = load_rules(os.path.join(ROOT, "tests", "fixtures", "delhi_mpd2047_ubbl2016.json"))
exec(src.split("# ------------------------------------------------------------------------------------------- C6")[1]
     .split('attempt("C6"')[0])
hr.custom = [{"id": "C6b", "scope": "site", "require": "basement_levels == 0 or basement_dist >= 1.8",
              "label": "1.8 m open area beside the basement", "clause": "HBC 7.16(5)(i)(a)"}]
attempt("R2-4", "Haryana basement 1.8 m open area (not expressible in round 1)", hr,
        Brief(road_widths=[24.0], num_options=1, time_per_option=15))
results.append(("R2-5", "NOT EXPRESSIBLE", "Haryana 7.1(2) 5% of parking area for EWS flats: allocation, not geometry"))

print("\n==== SUMMARY  (engine unchanged:", code_hash() == h0, ")")
for r in results:
    print(" ", r[0], r[1], "|", r[2][:150])
cnt = {}
for i in INV:
    cnt[i[3]] = cnt.get(i[3], 0) + 1
print("  UP inventory by how written:", cnt)
