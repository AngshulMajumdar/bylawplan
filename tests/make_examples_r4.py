"""Round 4: rule sets for the remaining states and union territories, written as data only (no engine change).

Each rule set records where its numbers come from in `authority`:
  - values read from the jurisdiction's own bye-laws (official PDF or a public copy) are used as read;
  - quantities the sources read did not give are filled from the Model Building Bye-Laws 2016 (MoHUA/TCPO) and
    NBC 2016 Part 4 and listed as such, so a reviewer can see exactly what to check.
Writes planner/examples/<code>_*.json and updates planner/examples/index.json.
(Historical record: the files were later renamed <code>_<state>.json; index.json holds the current names.)
Run: python tests/make_examples_r4.py
"""
import json
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from planner.rules import RuleSet, check_values, missing_fields  # noqa: E402

EX = os.path.join(ROOT, "planner", "examples")

# ---------------------------------------------------------------- shared defaults (MBBL 2016 / NBC 2016 Part 4)
NBC_OPEN = {"table": {"by": "H", "bounds": "(]", "rows": [
    [None, 10, 3.0], [10, 15, 5.0], [15, 18, 6.0], [18, 21, 7.0], [21, 24, 8.0], [24, 27, 9.0], [27, 30, 10.0],
    [30, 35, 11.0], [35, 40, 12.0], [40, 45, 13.0], [45, 50, 14.0], [50, None, 16.0]]}}
NBC_SEP = ("step(max(Ha, Hb), [[10, 3.0], [15, 5.0], [18, 6.0], [21, 7.0], [24, 8.0], [27, 9.0], [30, 10.0], "
           "[35, 11.0], [40, 12.0], [45, 13.0], [50, 14.0]], 16.0)")
BASE = {
    "setback.front": NBC_OPEN, "setback.rear": NBC_OPEN, "setback.side": NBC_OPEN,
    "separation": NBC_SEP, "separation.own_open_spaces": False,
    "high_rise": "H >= 15", "fire_tender_path": "6.0",
    "stairs.count": "2 if H > 15 else 1", "stairs.width": 1.25,
    "travel.max": "22.5 if use == 'residential' else 30.0", "corridor.width": 1.5,
    "lift.required": "H > 15", "fire_lift.required": "H > 15",
    "refuge.required": "H > 24", "refuge.from_height": 24.0, "refuge.every_height": 15.0, "refuge.area_fraction": 0.04,
    "parking.residential": "ceil(A_far / 100 * 2.0)",          # MBBL Table 3.1: group housing 2 ECS / 100 m2
    "parking.commercial": "ceil(A_com / 100 * 2.0)",
    "parking.ecs_area_basement": 32.0, "parking.ecs_area_stilt": 28.0,
    "basement.max_levels": 2,
    "rooms.habitable_area": 9.5, "rooms.habitable_width": 2.4, "rooms.habitable2_area": 7.5,
    "rooms.habitable2_width": 2.1, "rooms.kitchen_area": 5.0, "rooms.kitchen_width": 1.8,
    "rooms.bath_area": 2.8, "rooms.bath_width": 1.2, "rooms.min_clear_height": 2.75,
}
MBBL_NOTE = ("Filled from MBBL 2016 / NBC 2016 (not read from this jurisdiction's text): ")


def rs(code, kind, name, authority, rules, road, defaulted, options=None, jurisdictions=None, custom=None):
    r = dict(BASE)
    r.update(rules)
    for k in [k for k, v in r.items() if v is None]:
        r.pop(k)
    if defaulted:
        authority += " " + MBBL_NOTE + ", ".join(defaulted) + "."
    return code, kind, road, RuleSet(name=name, authority=authority, rules=r, options=options or [],
                                     jurisdictions=jurisdictions or [], custom=custom or [])


def by_road(rows, bounds="[)"):
    return {"table": {"by": "road", "bounds": bounds, "rows": rows}}


def by_plot(rows, bounds="(]"):
    return {"table": {"by": "plot_area", "bounds": bounds, "rows": rows}}


SETS = []

# ---------------------------------------------------------------- Andhra Pradesh
AP_HR = ("step(H, [[21, 7.0], [24, 8.0], [27, 9.0], [30, 10.0], [35, 11.0], [40, 12.0], [45, 13.0], [50, 14.0]], 16.0)")
SETS.append(rs(
    "AP", "State", "Andhra Pradesh Building Rules 2017 (high-rise table as in APBR 2012 r.7)",
    "APBR 2012/2017: Table III row 11 (plots > 2500 m2: front by road 3/4/5/6/7.5 m, other sides 5/6/7 m for "
    "7/15/18 m) and high-rise Table (18 m+: all-round 7..16 m by height; road 12.2 m up to 24 m, 18 m up to 30 m, "
    "24 m above 30 m, 30 m above 45 m). No FAR or coverage limit (coverage follows setbacks). High-rise >= 18 m. "
    "Tot lot 5% for plots > 750 m2.",
    {"setback.front": f"max(step(road, [[12, 3.0], [18, 4.0], [24, 5.0], [30, 6.0]], 7.5), {AP_HR} if H >= 18 else 0)",
     "setback.rear": f"({AP_HR}) if H >= 18 else step(H, [[7, 5.0], [15, 6.0]], 7.0)",
     "setback.side": f"({AP_HR}) if H >= 18 else step(H, [[7, 5.0], [15, 6.0]], 7.0)",
     "height.max": by_road([[None, 12, 15.0], [12, 18, 24.0], [18, 24, 30.0], [24, 30, 45.0], [30, None, "inf"]]),
     "far": "inf", "high_rise": "H >= 18",
     "separation": "step(max(Ha, Hb), [[18, 6.0], [21, 7.0], [24, 8.0], [27, 9.0], [30, 10.0], [35, 11.0], "
                   "[40, 12.0], [45, 13.0], [50, 14.0]], 16.0)",
     "stairs.count": "2 if H >= 18 else 1",
     "green.fraction": "0.05 if plot_area > 750 else 0.0",
     "parking.residential": "ceil(A_far * 0.30 / 30.0)"},
    24.0, ["stairs, corridors, travel distance, lifts, refuge, rooms; parking taken as 30% of built-up area"]))

# ---------------------------------------------------------------- Arunachal Pradesh
SETS.append(rs(
    "AR", "State", "Arunachal Pradesh Building Bye-Laws 2019 — group housing (MBBL hill-town values)",
    "AP Building Bye-Laws 2019 replace the 2010 bye-laws and follow MBBL 2016; their group-housing table was not "
    "readable in the sources found, so MBBL 2016 hill-town group housing is used: coverage 35%, FAR 1.5, height 15 m.",
    {"coverage": 0.35, "far": 1.5, "height.max": 15.0},
    12.0, ["coverage, FAR, height, open spaces, separation, fire and egress, parking"]))

# ---------------------------------------------------------------- Chhattisgarh
SETS.append(rs(
    "CG", "State", "Chhattisgarh Bhumi Vikas Niyam 1984 (as amended) — group housing",
    "CG adopted the MP Bhumi Vikas Niyam 1984: r.60 Table 6 group housing at 625 persons/ha: coverage 35%, FAR 2.0; "
    "height by street width (up to 8 m: 1.5 x width; 8-12 m: 12 m; above 12 m: not more than the street width). "
    "2025-26 drafts not applied.",
    {"coverage": 0.35, "far": 2.0,
     "height.max": by_road([[None, 8, "1.5 * road"], [8, 12, 12.0], [12, None, "road"]], "(]")},
    18.0, ["open spaces around buildings (r.42A table not read), separation, fire and egress, parking"]))

# ---------------------------------------------------------------- Haryana
SETS.append(rs(
    "HR", "State", "Haryana Building Code 2017 — group housing",
    "HBC 2017 code 6.3(3)(i)(b): group housing coverage 35%, FAR 1.75 (+ purchasable), height unrestricted, up to "
    "four basement levels; TOD intense zone (min 2000 m2): coverage 40%, FAR 3.5. Parking 1.5 ECS per dwelling unit "
    "(code 7.1). ECS: basement 32, stilt 28 m2. Open spaces per fire norms (NBC).",
    {"coverage": "0.40 if opt_tod else 0.35", "far": "3.5 if opt_tod else 1.75", "height.max": "inf",
     "basement.max_levels": 4, "parking.residential": "ceil(units * 1.5)"},
    24.0, ["open spaces and separation (NBC table, as HBC defers to fire norms), egress, rooms"],
    options=[{"name": "tod", "label": "TOD intense zone (FAR 3.5, coverage 40%)", "default": False}]))

# ---------------------------------------------------------------- Manipur
MN_ROWS = lambda col: by_plot([[None, 750, col[0]], [750, 1000, col[1]], [1000, 1500, col[2]],  # noqa: E731
                               [1500, 2000, col[3]], [2000, None, col[4]]])
SETS.append(rs(
    "MN", "State", "Model Manipur Unified Building Bye-laws 2024 — residential (cl. 54)",
    "MMUBBL 2024 cl.54 residential table (largest band 2001-2500 m2 applied to larger plots): FAR 2.5, height 25 m "
    "(G+7), front 8.0, rear 4.5, sides 4.5/4.0 m; smaller bands as tabled. High-rise > 15 m (cl.51). Stair 1.0 m for "
    "dwellings (Table 56.1). Parking 1 car per 60 m2 floor space (s.75). Open air space between buildings of one "
    "owner = half the tallest height (cl.41).",
    {"far": MN_ROWS([2.0, 2.0, 2.5, 2.5, 2.5]),
     "height.max": MN_ROWS([13.0, 16.0, 19.0, 22.0, 25.0]),
     "setback.front": MN_ROWS([4.0, 5.0, 6.0, 7.0, 8.0]),
     "setback.rear": MN_ROWS([3.0, 4.5, 4.5, 4.5, 4.5]),
     "setback.side": MN_ROWS([2.4, 4.2, 4.5, 4.5, 4.5]),
     "separation": "0.5 * max(Ha, Hb)", "high_rise": "H > 15", "stairs.width": 1.0,
     "parking.residential": "ceil(A_far / 60)"},
    18.0, ["coverage (none stated), corridors, travel distance, lifts, refuge, rooms"]))

# ---------------------------------------------------------------- Meghalaya
SQFT = 0.092903
ML_FRONT = ("step(road, [[3.5, {a}], [7, {b}], [14, {c}], [21, {d}]], {e})")
SETS.append(rs(
    "ML", "State", "Meghalaya Building Bye-Laws 2021 (as amended 2024-25) — apartments",
    "MBBL-Meghalaya 2021 Table D-2 apartments: FAR 2, coverage 50%, 6 floors; 2024 amendment: 21 m. Table D-3 "
    "setbacks by plot (sq ft) and road (footpath / single / double / four / six lane): above 50,000 sq ft front "
    "6/6/6/6/9, rear 6, sides 6. Table D-1: apartments 1 space per 100 m2. B9: stairs 1.2 m (apartments), corridor "
    "1.2 m, travel 22.5 m, high-rise > 15 m with two staircases.",
    {"far": 2.0, "coverage": 0.5, "height.max": 21.0,
     "setback.front": by_plot([
         [None, 2000 * SQFT, ML_FRONT.format(a=2.4, b=3.0, c=3.0, d=4.5, e=4.5)],
         [2000 * SQFT, 7500 * SQFT, ML_FRONT.format(a=3.0, b=3.0, c=3.0, d=6.0, e=9.0)],
         [7500 * SQFT, 20000 * SQFT, ML_FRONT.format(a=3.0, b=4.0, c=4.0, d=6.0, e=9.0)],
         [20000 * SQFT, 35000 * SQFT, ML_FRONT.format(a=3.0, b=4.5, c=5.0, d=6.0, e=9.0)],
         [35000 * SQFT, 50000 * SQFT, ML_FRONT.format(a=3.0, b=6.0, c=6.0, d=6.0, e=9.0)],
         [50000 * SQFT, None, ML_FRONT.format(a=6.0, b=6.0, c=6.0, d=6.0, e=9.0)]]),
     "setback.rear": by_plot([[None, 2000 * SQFT, 1.8], [2000 * SQFT, 5000 * SQFT, 2.1], [5000 * SQFT, 7500 * SQFT, 2.4],
                              [7500 * SQFT, 35000 * SQFT, 3.0], [35000 * SQFT, None, 6.0]]),
     "setback.side": by_plot([[None, 2000 * SQFT, 1.2], [2000 * SQFT, 5000 * SQFT, 1.8], [5000 * SQFT, 7500 * SQFT, 2.1],
                              [7500 * SQFT, 20000 * SQFT, 3.0], [20000 * SQFT, 35000 * SQFT, 4.5],
                              [35000 * SQFT, 50000 * SQFT, 5.0], [50000 * SQFT, None, 6.0]]),
     "high_rise": "H > 15", "stairs.width": 1.2, "corridor.width": 1.2,
     "travel.max": 22.5, "parking.residential": "ceil(A_far / 100)"},
    12.0, ["separation (NBC table), lifts, refuge, rooms"]))

# ---------------------------------------------------------------- Mizoram
SETS.append(rs(
    "MZ", "State", "Aizawl Municipal Building Regulations 2012 (as amended) — residential",
    "AMC Building Regulations 2012: FAR 3.0 (Residential A) / 2.5 (Residential B) (reg 39(1)); coverage 50% above "
    "1000 m2 (reg 39(3)); height 19 m (reg 39(2)); setbacks above 130 m2: front 2.0, sides and rear 1.2 m (reg 22); "
    "stairs 1.0 m (reg 29(2)), a fire escape from G+3 (reg 29(3)); travel 22 m (reg 28); parking 1 space per 100 m2 "
    "(reg 25, partly legible).",
    {"far": "2.5 if opt_resb else 3.0", "coverage": by_plot([[None, 1000, 0.6], [1000, None, 0.5]]),
     "height.max": 19.0, "setback.front": 2.0, "setback.rear": 1.2, "setback.side": 1.2,
     "high_rise": "H > 15", "stairs.count": "2 if n >= 4 else 1", "stairs.width": 1.0, "travel.max": 22.0,
     "parking.residential": "ceil(A_far / 100)"},
    9.0, ["separation (NBC table), corridors, lifts, refuge, rooms"],
    options=[{"name": "resb", "label": "Residential B zone (FAR 2.5)", "default": False}]))

# ---------------------------------------------------------------- Nagaland
SETS.append(rs(
    "NL", "State", "Nagaland Building Bye-Laws 2012 — residential (MBBL hill values for bulk)",
    "Nagaland BBL 2012 bye-law 17: plots over 1000 m2 front 3.0 m, back 5.0 m; bye-law 22: height by structural "
    "design (no fixed limit), lift from 12 m or 4 floors; stairs 0.9 m (18(c)). Coverage and FAR were not in the "
    "sources found: MBBL hill-town group housing (35%, 1.5) used.",
    {"setback.front": "max(3.0, step(H, [[10, 3.0], [15, 5.0], [18, 6.0], [21, 7.0], [24, 8.0]], 9.0) "
                      "if H > 15 else 3.0)",
     "setback.rear": "max(5.0, step(H, [[18, 6.0], [21, 7.0], [24, 8.0]], 9.0)) if H > 15 else 5.0",
     "setback.side": "step(H, [[18, 6.0], [21, 7.0], [24, 8.0]], 9.0) if H > 15 else 3.0",
     "height.max": "inf", "coverage": 0.35, "far": 1.5,
     "lift.required": "H >= 12 or n >= 4", "stairs.width": 0.9},
    9.0, ["coverage, FAR, side open space, high-rise open spaces, separation, fire and egress, parking"]))

# ---------------------------------------------------------------- Sikkim
SETS.append(rs(
    "SK", "State", "Sikkim Building Construction Regulations 1991 (as amended 2001-2022)",
    "SBCR 1991 reg 18(1)(a): coverage 40% above 10,000 sq ft; reg 18(2): 10 ft (3.05 m) from road edge, 5 ft "
    "(1.52 m) side and rear; reg 18(1)(b): 6 ft gully between buildings; reg 17 (2001): floors by stability zone, "
    "taken as 5 storeys (15 m) in the stable zone. No FAR (coverage x floors).",
    {"coverage": by_plot([[None, 5400 * SQFT, 0.7], [5400 * SQFT, 10000 * SQFT, 0.5], [10000 * SQFT, None, 0.4]]),
     "far": "inf", "height.max": 15.0, "setback.front": 3.05, "setback.rear": 1.52, "setback.side": 1.52,
     "separation": 1.83, "high_rise": "H > 15"},
    6.0, ["fire and egress, lifts, parking, rooms"]))

# ---------------------------------------------------------------- Tripura
TR_TALL = "H > 14.5"
SETS.append(rs(
    "TR", "State", "Tripura Building Rules 2017 (as amended up to 5th amendment, 2025)",
    "TBR 2017: r.46 coverage 60% above 200 m2; r.47 height by access width (up to 14.5 m on roads up to 15 m; tall "
    "buildings only on roads of 15 m and more, r.50); r.48 open spaces up to 14.5 m (front 1.8, rear 1.0-2.5, side "
    "1.0-1.2); r.50 above 14.5 m: front 20% of H max 6 m, rear 5 m (to 18 m) else 20% of H min 5, side 3.5 m (to "
    "18 m) else 20% of H min 5.5; FAR 2.5 (road 14.5-20) / 2.75 (> 20); 2 stairs above 14 m, width 1.25 m above "
    "14.5 m (1.05 m 11-14 m); exits 22.5 m; r.49 parking 1 car per 100 m2 above the first 70 m2.",
    {"coverage": 0.6,
     "height.max": by_road([[None, 2.4, 8.0], [2.4, 5.0, 10.0], [5.0, 8.0, 12.5], [8.0, 15.0, 14.5],
                            [15.0, None, "inf"]], "(]"),
     "far": by_road([[None, 14.5, "inf"], [14.5, 20, 2.5], [20, None, 2.75]], "(]"),
     "setback.front": f"max(1.8, min(0.2 * H, 6.0)) if {TR_TALL} else 1.8",
     "setback.rear": f"(5.0 if H <= 18 else max(5.0, 0.2 * H)) if {TR_TALL} else "
                     "step(H, [[8, 1.0], [10, 1.2], [12.5, 2.0]], 2.5)",
     "setback.side": f"(3.5 if H <= 18 else max(5.5, 0.2 * H)) if {TR_TALL} else (1.0 if H <= 8 else 1.2)",
     "high_rise": TR_TALL, "stairs.count": "2 if H > 14 else 1",
     "stairs.width": "1.25 if H > 14.5 else 1.05", "travel.max": 22.5, "exit_separation.max": 22.5,
     "parking.residential": "ceil(max(0.0, A_far - 70.0) / 100)"},
    18.0, ["separation (NBC table), corridors, lifts, refuge, rooms"]))

# ---------------------------------------------------------------- Uttarakhand
SETS.append(rs(
    "UK", "State", "Uttarakhand Building Construction and Development Bye-laws 2011 (amended 2017/2022) — flatted",
    "Uttarakhand bye-laws 2011 (2015/2022 tables): plain areas, flatted multiple units (min 1000 m2): FAR 1.8, "
    "coverage 35%, height by road 12 m (9 m road), 16 m (10 m), 20 m (11 m), 24 m (12 m), up to 30 m on wider roads; "
    "hill areas: FAR 1.4, coverage 40%, height 12 m (15 m cap). Table scan partly illegible.",
    {"far": "1.4 if opt_hill else 1.8", "coverage": "0.40 if opt_hill else 0.35",
     "height.max": "min(12.0, step(road, [[4.5, 6.0], [7.5, 9.0]], 12.0)) if opt_hill else "
                   "(0.0 if road < 9 else step(road, [[9, 12.0], [10, 16.0], [11, 20.0], [12, 24.0]], 30.0))"},
    18.0, ["open spaces, separation, fire and egress, parking"],
    options=[{"name": "hill", "label": "Hill area", "default": False}]))

# ---------------------------------------------------------------- Union territories
SETS.append(rs(
    "AN", "Union Territory", "Port Blair Municipal Council Building Bye-Laws 1999 (Andaman & Nicobar)",
    "PBMC BBL 1999 cl.12: coverage 50% above 200 m2, FAR 1.5, height 10 m unless specially permitted (cl.12.1), "
    "front 1 m, rear 3 m, sides 1 m (plots > 200 m2), detached buildings only (cl.11.3); stairs 1.0 m, stairs "
    "within 18 m (cl.10).",
    {"coverage": 0.5, "far": 1.5, "height.max": 10.0, "setback.front": 1.0, "setback.rear": 3.0,
     "setback.side": 1.0, "stairs.width": 1.0, "travel.max": 18.0},
    9.0, ["separation (NBC table), corridors, lifts, parking (Appendix H not read), rooms"]))
SETS.append(rs(
    "CH", "Union Territory", "Chandigarh Building Rules (Urban) 2017 — group housing",
    "CBR 2017 s.4.2 group housing: coverage 40%, height 14.25 m within the sectoral grid, 22.63 m for integrated "
    "housing outside it; s.8.2 FAR 2.0; high-rise > 15 m with 6 m clear all round (s.12.2); interior open space "
    "3/5/6/7/8 m for 10/15/18/21/24 m; parking 1.5 / 2 / 3 ECS per flat (to 111.48 / 278.7 m2 / above) + 10% "
    "visitors; stairs 1.5 m; corridors 1.8 m (double loaded).",
    {"coverage": 0.4, "far": 2.0, "height.max": "14.25 if opt_grid else 22.63",
     "setback.front": "max(6.0, step(H, [[10, 3.0], [15, 5.0], [18, 6.0], [21, 7.0]], 8.0)) if H > 15 else "
                      "step(H, [[10, 3.0]], 5.0)",
     "setback.rear": "max(6.0, step(H, [[10, 3.0], [15, 5.0], [18, 6.0], [21, 7.0]], 8.0)) if H > 15 else "
                     "step(H, [[10, 3.0]], 5.0)",
     "setback.side": "max(6.0, step(H, [[10, 3.0], [15, 5.0], [18, 6.0], [21, 7.0]], 8.0)) if H > 15 else "
                     "step(H, [[10, 3.0]], 5.0)",
     "separation": "step(max(Ha, Hb), [[10, 3.0], [15, 5.0], [18, 6.0], [21, 7.0]], 8.0)",
     "high_rise": "H > 15", "stairs.width": 1.5, "corridor.width": 1.8,
     "parking.unit": {"table": {"by": "B", "bounds": "(]", "rows": [[None, 111.48, 1.5], [111.48, 278.7, 2.0],
                                                                    [278.7, None, 3.0]]}},
     "parking.residential": "ceil(sum_unit * 1.10)"},
    18.0, ["travel distance, lifts, refuge, rooms"],
    options=[{"name": "grid", "label": "Inside the sectoral grid (14.25 m)", "default": False}]))
SETS.append(rs(
    "DD", "Union Territory", "Dadra & Nagar Haveli and Daman & Diu GDR 2023 — group housing (MBBL values)",
    "General Development Rules 2023 (DNH and Daman PDAs) define high-rise above 15 m (17.5 m with stilt) and "
    "apartments; their FSI and margin tables were not in the parts read, so MBBL 2016 group housing is used: "
    "coverage 35%, FAR 1.75, height 26 m (plots above 4000 m2, 15 m below).",
    {"coverage": 0.35, "far": 1.75, "height.max": "26.0 if plot_area > 4000 else 15.0"},
    18.0, ["coverage, FAR, height, open spaces, separation, egress, parking"]))
SETS.append(rs(
    "LA", "Union Territory", "Ladakh Unified Building Bye-Laws 2025 — group housing (MBBL hill values)",
    "Ladakh Building Bye-Laws 2025 (based on MBBL 2016) govern FAR, setbacks, coverage and height; their tables "
    "were not in the sources found, so MBBL 2016 hill-town group housing is used: coverage 35%, FAR 1.5, height 15 m.",
    {"coverage": 0.35, "far": 1.5, "height.max": 15.0},
    12.0, ["coverage, FAR, height, open spaces, separation, egress, parking"]))
SETS.append(rs(
    "LD", "Union Territory", "Lakshadweep — group housing (MBBL 2016 values)",
    "No notified urban building bye-laws for Lakshadweep were found (the Building Development Board Regulation "
    "1997 was repealed in 2022), so MBBL 2016 group housing is used: coverage 35%, FAR 1.75, height 15 m (plots up "
    "to 4000 m2) / 26 m.",
    {"coverage": 0.35, "far": 1.75, "height.max": "26.0 if plot_area > 4000 else 15.0"},
    9.0, ["all values"]))
SETS.append(rs(
    "PY", "Union Territory", "Puducherry Building Bye-laws and Zoning Regulations 2012 (2020 amendment)",
    "PBBZR 2012 as amended 2020: road 6-15 m: coverage 60%, FAR 3.0, height 20 m, 3 m all round; road above 15 m "
    "with plot above 1000 m2: coverage 45%, FAR 4.0, height 40 m, 7 m all round. Multi-storeyed: above 5 storeys "
    "or 15 m.",
    {"coverage": "0.45 if road > 15 and plot_area > 1000 else 0.60",
     "far": "4.0 if road > 15 and plot_area > 1000 else 3.0",
     "height.max": "40.0 if road > 15 and plot_area > 1000 else 20.0",
     "setback.front": "7.0 if road > 15 and plot_area > 1000 else 3.0",
     "setback.rear": "7.0 if road > 15 and plot_area > 1000 else 3.0",
     "setback.side": "7.0 if road > 15 and plot_area > 1000 else 3.0",
     "high_rise": "H > 15 or n > 5"},
    18.0, ["separation (NBC table), fire and egress, parking, rooms"]))


def slug(s):
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:40]


def main():
    idx = json.load(open(os.path.join(EX, "index.json")))
    keep = [e for e in idx if not e.get("round") == 4]
    old = {"wb_": ("WB", "State"), "delhi_": ("DL", "Union Territory"), "karnataka_": ("KA", "State"),
           "maharashtra_": ("MH", "State"), "tamilnadu_": ("TN", "State"), "jk_": ("JK", "Union Territory")}
    for e in keep:
        for pre, (c, k) in old.items():
            if e["file"].startswith(pre):
                e["code"], e["kind"] = c, k
        if "code" not in e:
            e["code"], e["kind"] = e["file"][:2].upper(), "State"
        e["title"] = re.sub(r"\s*\(held-out round \d\)", "", e["title"])
        fp = os.path.join(EX, e["file"])
        d = json.load(open(fp))
        d["name"] = re.sub(r"\s*\(held-out round \d\)", "", d["name"])
        json.dump(d, open(fp, "w"), indent=1)
    out = []
    # Uttar Pradesh from round 2 (already data)
    src = open(os.path.join(ROOT, "tests", "run_holdout2.py")).read()
    g = {"__file__": os.path.join(ROOT, "tests", "run_holdout2.py"), "__name__": "x"}
    exec(compile(src.split("results = []")[0], "h2", "exec"), g)
    up = g["UP"]
    up.name = up.name.replace(" (held-out round 2)", "")
    SETS.insert(0, ("UP", "State", 24.0, up))
    for item in SETS:
        code, kind, road, r = item if len(item) == 4 and isinstance(item[3], RuleSet) else item
        errs, miss = check_values(r), missing_fields(r)
        assert not errs and not miss, (code, errs, miss)
        fn = f"{code.lower()}_{slug(r.name)}.json"
        with open(os.path.join(EX, fn), "w") as fh:
            json.dump(json.loads(r.model_dump_json()), fh, indent=1)
        ent = dict(file=fn, title=r.name, road=road, options={}, code=code, kind=kind, round=4)
        if code == "UP":  # its EWS/LIG clauses need 1BHK flats of 35-45 m2 in the mix
            ent["brief"] = {"unit_mix": {"1BHK": 0.15, "2BHK": 0.45, "3BHK": 0.40},
                            "unit_areas": {"1BHK": 40.0, "2BHK": 70.0, "3BHK": 100.0}}
        out.append(ent)
        print(f"{code:3s} {kind:16s} road {road:4.0f}  {r.name}")
    json.dump(keep + out, open(os.path.join(EX, "index.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
