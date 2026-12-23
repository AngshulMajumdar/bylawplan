"""Held-out round 3: the remaining states (engine code FROZEN before any of these rules were read).

Freeze: engine hash b49983e0b42e recorded 20 Dec 2026 17:43 IST, before the first search for these bylaws.
For each state, every design rule read from the source is listed in an inventory and written as rule DATA
only (fixed quantities, options, custom rules) or recorded as a workaround / not expressible. Schemes are
then generated and re-checked by the independent checker.

How written:  Q = fixed quantity (incl. options)   C = custom rule   W = workaround (approximation)
              X = not expressible                   N = no design effect for this test plot / not geometry
Provenance:   O = read from the official text (gazette / govt site / statute database)
              S = secondary source (summary site), corroborated where noted
Quantities not found in the sources read (fire, stairs, some parking) use NBC-style defaults, flagged in
each rule set's 'authority' text and NOT counted in the inventory.
Run: python tests/run_holdout3.py [frozen-hash]"""
import glob
import hashlib
import os
import sys
import tempfile
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from planner.brief import Brief
from planner.pipeline import PlanningError, run
from planner.rules import RuleSet, check_values, missing_fields

FROZEN = "b49983e0b42e6e5d77e76f12b00d30e3486fdff7100e64cd877b976af7a37037"


def code_hash():
    h = hashlib.sha256()
    for f in sorted(glob.glob(os.path.join(ROOT, "planner", "*.py"))) + [os.path.join(ROOT, "app.py")]:
        h.update(open(f, "rb").read())
    return h.hexdigest()


h0 = code_hash()
print("engine code hash", h0)
AFTER = "--after-fix" in sys.argv
if not AFTER and (h0 != FROZEN or (len(sys.argv) > 1 and len(sys.argv[1]) > 5 and not h0.startswith(sys.argv[1]))):
    print("ENGINE CHANGED SINCE FREEZE: the held-out score needs the frozen engine; use --after-fix for regression")
    sys.exit(2)

# NBC-style defaults for quantities the sources read did not give (flagged, not scored)
DEFAULTS = {
    "high_rise": "H >= 15", "fire_tender_path": 6.0,
    "stairs.count": "2 if H > 15 else 1", "stairs.width": 1.25, "travel.max": 30.0, "corridor.width": 1.5,
    "lift.required": "H > 15", "fire_lift.required": "H > 15",
    "refuge.required": "H > 24", "refuge.from_height": 24.0, "refuge.every_height": 15.0, "refuge.area_fraction": 0.04,
    "rooms.min_clear_height": 2.75, "parking.commercial": "A_com / 100 * 2.0",
    "parking.ecs_area_basement": 32.0, "parking.ecs_area_stilt": 28.0, "basement.max_levels": 3,
    "separation.own_open_spaces": False, "coverage": None, "green.fraction": 0.0,
}


def ruleset(name, authority, rules, custom=(), options=(), jurisdictions=()):
    r = dict(DEFAULTS)
    r.update(rules)
    return RuleSet(name=name, authority=authority, rules=r, custom=list(custom), options=list(options),
                   jurisdictions=list(jurisdictions))


STATES = []

# ============================================================================ Telangana
T = ("step(H, [[21, 7], [24, 8], [27, 9], [30, 10], [35, 11], [40, 12], [45, 13], [50, 14], [55, 16], "
     "[70, 17], [120, 18]], 20)")
STATES.append(dict(
    id="TS", name="Telangana — Building Rules 2012 (GO 168) + GO 50/2019 high-rise table + GO 95/2026",
    inv=[("TS1", "O", "no FAR prescribed (setbacks and height govern)", "Q"),
         ("TS2", "S", "high-rise all-round setback by height, 7 m (<=21) .. 20 m (>120), GO 50/2019 Table IV", "Q"),
         ("TS3", "S", "GO 95/2026: high-rise from 21 m (was 18 m)", "Q"),
         ("TS4", "S", "GO 95/2026: up to 10% setback relaxation through TDR, minimum 7 m", "Q"),
         ("TS5", "O", "minimum road by height: 12.2 m up to 24 m, 18 m to 30 m, 24 m to 45 m, 30 m above", "Q"),
         ("TS6", "O", "space between blocks >= side setback of the taller block", "Q"),
         ("TS7", "O", "organised open space 10% of site over and above setbacks (high-rise)", "Q"),
         ("TS8", "O", "parking 30% of built-up area (apartments, HMDA/GHMC) + 10% visitors", "W"),
         ("TS9", "O", "cellar 3 m from boundary (sites > 2000 m2) + 0.5 m per additional cellar", "Q+C"),
         ("TS10", "O", "minimum plot for high-rise 2000 m2", "C")],
    rs=ruleset("Telangana Building Rules 2012 as amended (held-out round 3)",
               "GO 168 (2012), GO 50 (2019), GO 95 (21.03.2026). Fire/stair quantities: NBC defaults (flagged).",
               {"setback.front": f"max(7.0, 0.9 * {T}) if opt_tdr and H >= 21 else {T}",
                "setback.rear": f"max(7.0, 0.9 * {T}) if opt_tdr and H >= 21 else {T}",
                "setback.side": f"max(7.0, 0.9 * {T}) if opt_tdr and H >= 21 else {T}",
                "height.max": "inf if road >= 30 else (45 if road >= 24 else (30 if road >= 18 else (24 if road >= 12.2 else 15)))",
                "far": "inf", "coverage": None, "separation": "side(Ha)", "high_rise": "H >= 21",
                "green.fraction": 0.10,
                "parking.residential": "0.30 * 1.25 * A_total * 1.10 / 32.0",
                "basement.setback": 3.0},
               custom=[{"id": "TS9", "scope": "site", "require": "basement_dist >= 3.0 + 0.5 * (basement_levels - 1)",
                        "when": "basement_levels > 0", "label": "cellar setback +0.5 m per extra cellar", "clause": "GO 168 r.13"},
                       {"id": "TS10", "scope": "site", "require": "Hmax < 21 or plot_area >= 2000",
                        "label": "high-rise needs plot >= 2000 m2", "clause": "GO 168 r.9.2"}],
               options=[{"name": "tdr", "label": "Use TDR for 10% setback relaxation (GO 95/2026)", "default": False}]),
    runs=[("residential, 30 m road", dict(road_widths=[30.0])),
          ("residential, 30 m road, TDR setback relaxation", dict(road_widths=[30.0], options={"tdr": True}))]))

# ============================================================================ Gujarat
SH = "step(H, [[16.5, 3.0], [25, 3.0 if plot_area <= 750 else 4.0], [45, 6.0]], 8.0)"
RF = "step(road, [[9, 2.5], [12, 3.0], [15, 3.0], [18, 4.5], [30, 6.0], [45, 7.5]], 9.0)"
STATES.append(dict(
    id="GJ", name="Gujarat — CGDCR 2017, Category D1 (AMC/AUDA), Residential zone R1",
    inv=[("GJ1", "O", "FSI base 1.8, chargeable +0.9 (max 2.7); TOZ max 4.0", "Q"),
         ("GJ2", "O", "max height by road (10/16.5/30/45 m; 70 m on 36 m roads or within 200 m in high density)", "Q"),
         ("GJ3", "O", "road-side margin by road width; the greater of it and the height margin applies", "Q"),
         ("GJ4", "O", "side/rear margin by height 3/4/6/8 m (3 m up to 25 m if plot <= 750)", "Q"),
         ("GJ5", "O", "margin between buildings by taller height 4.5/6/9/12 m", "Q"),
         ("GJ6", "O", "common plot 10% for units >= 2000 m2", "Q"),
         ("GJ7", "O", "common plot minimum 200 m2 and no side under 10 m", "C"),
         ("GJ8", "O", "parking 20% of utilised FSI + visitors 10%", "W"),
         ("GJ9", "O", "basement 3 m from side/rear boundaries", "Q"),
         ("GJ10", "O", "no basement in the road-side margin", "X"),
         ("GJ11", "O", "above 45 m: fire escape staircase", "Q"),
         ("GJ12", "O", "above 45 m: building set back 3 m at 45 m and every further 10 m (stepped)", "X"),
         ("GJ13", "O", "fire tender access >= 6 m wide to 1/3 (or 1/2) of perimeter above 15 m", "W")],
    rs=ruleset("Gujarat CGDCR 2017 D1 R1 (held-out round 3)",
               "Part II Planning Regulations, Tables 6.5, 6.23-6.26, 6.45, 6.50. Stairs/refuge otherwise NBC defaults.",
               {"far": "4.0 if opt_toz else (2.7 if opt_chargeable else 1.8)",
                "height.max": {"table": {"by": "road", "bounds": "[)", "rows": [[None, 9, 10], [9, 12, 16.5], [12, 18, 30],
                                                                                [18, 36, "70 if opt_hd200 else 45"], [36, None, 70]]}},
                "setback.front": f"max({RF}, {SH})", "setback.rear": SH, "setback.side": SH,
                "separation": "step(Ha, [[16.5, 4.5], [25, 6.0], [45, 9.0]], 12.0)",
                "green.fraction": "0.10 if plot_area >= 2000 else 0.0",
                "parking.residential": "0.20 * 1.10 * 1.25 * A_total / 32.0",
                "basement.setback": 3.0, "high_rise": "H > 25",
                "stairs.count": "3 if H > 45 else (2 if H > 15 else 1)"},
               custom=[{"id": "GJ7", "scope": "site", "require": "green_largest >= 200 and green_largest_width >= 10",
                        "when": "plot_area >= 2000", "label": "common plot >= 200 m2, sides >= 10 m", "clause": "6.17.5"}],
               options=[{"name": "chargeable", "label": "Buy chargeable FSI (to 2.7)", "default": True},
                        {"name": "toz", "label": "Plot in transit-oriented zone (FSI 4.0)", "default": False},
                        {"name": "hd200", "label": "Within 200 m of 18 m+ road in high-density zone (70 m)", "default": False}]),
    runs=[("residential, 24 m road, chargeable FSI", dict(road_widths=[24.0])),
          ("residential, 36 m road, TOZ FSI 4.0", dict(road_widths=[36.0], options={"toz": True}))]))

# ============================================================================ Rajasthan
STATES.append(dict(
    id="RJ", name="Rajasthan — Building Regulations 2020 / UDH order F.18(13)/UDH/Jaipur/2016 (JDA)",
    inv=[("RJ1", "O", "setback min 6 m or H/4, whichever higher", "Q"),
         ("RJ2", "S", "height on 18 m+ roads: 1.5 x (road width + front setback); G+3 (15 m) on 12-18 m roads", "Q"),
         ("RJ3", "S", "group housing standard FAR 2.0; more with betterment levy (no cap within height)", "Q"),
         ("RJ4", "S", "distance between blocks: 1/4 of the taller block (min 6 m)", "Q"),
         ("RJ5", "O", "multistorey only on plots >= 1000 m2; flats need 12 m (40 ft) road", "C"),
         ("RJ6", "S", "4.5 m clear path for fire tender in front and side setbacks", "Q"),
         ("RJ7", "O", "only visitors' parking on ground; rest in basement / stilt / podium", "N")],
    rs=ruleset("Rajasthan Building Regulations 2020 (held-out round 3)",
               "JDA/UDH order 2016 + secondary summaries. Parking quantity not found: 1 ECS per flat assumed (flagged).",
               {"setback.front": "max(6.0, H / 4) if H > 15 else 3.0", "setback.rear": "max(6.0, H / 4) if H > 15 else 3.0",
                "setback.side": "max(6.0, H / 4) if H > 15 else 3.0",
                "height.max": "1.5 * (road + front) if road >= 18 else (15.0 if road >= 12 else 12.5)",
                "far": "inf if opt_bar else 2.0", "separation": "max(6.0, Ha / 4)", "fire_tender_path": 4.5,
                "parking.unit": 1.0, "parking.residential": "sum_unit"},
               custom=[{"id": "RJ5", "scope": "site", "require": "plot_area >= 1000 and road >= 12",
                        "label": "multistorey flats: plot >= 1000 m2, road >= 12 m", "clause": "UDH order 5.8"}],
               options=[{"name": "bar", "label": "Pay betterment levy for FAR above 2.0", "default": True}]),
    runs=[("residential, 24 m road, betterment levy", dict(road_widths=[24.0]))]))

# ============================================================================ Kerala
INC = "0.5 * ceil(max(0.0, H - 10) / 3)"
STATES.append(dict(
    id="KL", name="Kerala — Kerala Municipality Building Rules 2019",
    inv=[("KL1", "O", "A1 residential: coverage 65%, FAR 3.0 (4.0 with additional fee)", "Q"),
         ("KL2", "O", "yards up to 10 m: front 3, rear 2, side 1.2 m", "Q"),
         ("KL3", "O", "above 10 m: +0.5 m per 3 m or part, until the yard reaches 16 m", "Q"),
         ("KL4", "O", "distance between blocks 3 m (>10 m) + same increment", "Q"),
         ("KL5", "O", "parking per DU by built-up area: <=75: 1 per 3 DU; <=185: 1; <=300: 1.5; >300: 2", "W"),
         ("KL6", "O", "high-rise: more than 4 floors or 15 m (Chapter XIX applies)", "Q")],
    rs=ruleset("Kerala KMBR 2019 (held-out round 3)", "KMBR 2019 rules 26, 31, 34; ready reckoner. Height: none found.",
               {"setback.front": f"min(16.0, 3.0 + {INC})", "setback.rear": f"min(16.0, 2.0 + {INC})",
                "setback.side": f"min(16.0, 1.2 + {INC})", "height.max": "inf",
                "far": "4.0 if opt_fee else 3.0", "coverage": 0.65,
                "separation": "3.0 + 0.5 * ceil(max(0.0, Ha - 10) / 3)", "high_rise": "H > 15 or n > 4",
                "parking.unit": {"table": {"by": "A * 1.25", "rows": [[None, 75, 1 / 3], [75, 185, 1.0], [185, 300, 1.5],
                                                                       [300, None, 2.0]]}},
                "parking.residential": "sum_unit"},
               options=[{"name": "fee", "label": "Pay additional fee for FAR 4.0", "default": True}]),
    runs=[("residential, 18 m road, FAR 4.0 with fee", dict(road_widths=[18.0]))]))

# ============================================================================ Madhya Pradesh
STATES.append(dict(
    id="MP", name="Madhya Pradesh — Bhumi Vikas Rules 2012 (updated 06.03.2025), Rule 42 Tables 4-5",
    inv=[("MP1", "S", "FAR by HEIGHT band: 1.5 (<=18 m), 1.75, 2.0, 2.25 (<=45 m), 2.5 (<=60 m); "
                      "corroborated: MPHC order cites FAR 2.25 under Rule 42(2)", "Q"),
         ("MP2", "S", "front MOS by height 7.5/9/12/15/18 m; side & rear 6/6/7.5/7.5/9 m", "Q"),
         ("MP3", "S", "each height band needs a minimum road (12/18/24/30/36 m) and plot (1000..3000 m2)", "Q"),
         ("MP4", "S", "coverage 30% for buildings above 30 m", "Q")],
    rs=ruleset("MP Bhumi Vikas Rules 2012 (held-out round 3)",
               "Rule 42 tables via secondary source. Separation and parking not found: side(Ha), 1 ECS/flat (flagged).",
               {"far": "step(Hmax, [[12.5, 1.25], [18, 1.5], [24, 1.75], [30, 2.0], [45, 2.25]], 2.5)",
                "coverage": "0.30 if Hmax > 30 else 1.0",
                "height.max": ("min(60 if road >= 36 else (45 if road >= 30 else (30 if road >= 24 else (24 if road >= 18 else "
                               "(18 if road >= 12 else 12.5)))), 60 if plot_area >= 3000 else (45 if plot_area >= 2500 else "
                               "(30 if plot_area >= 2000 else (24 if plot_area >= 1500 else (18 if plot_area >= 1000 else 12.5)))))"),
                "setback.front": "step(H, [[12.5, 4.5], [18, 7.5], [24, 9.0], [30, 12.0], [45, 15.0]], 18.0)",
                "setback.rear": "step(H, [[12.5, 3.0], [24, 6.0], [45, 7.5]], 9.0)",
                "setback.side": "step(H, [[12.5, 3.0], [24, 6.0], [45, 7.5]], 9.0)",
                "separation": "side(Ha)", "high_rise": "H > 30", "parking.unit": 1.0, "parking.residential": "sum_unit"}),
    runs=[("residential, 36 m road", dict(road_widths=[36.0])),
          ("residential, 24 m road", dict(road_widths=[24.0]))]))

# ============================================================================ Punjab
STATES.append(dict(
    id="PB", name="Punjab — Urban Planning and Development Building Rules 2018 (Table 6 group housing)",
    inv=[("PB1", "O", "minimum approach road 18 m", "C"),
         ("PB2", "O", "coverage 30%", "Q"),
         ("PB3", "O", "FAR by road: 2.0 (18 m), 2.5 (24 m), 3.0 (30 m), unlimited (45 m+); above 2.0 chargeable", "Q"),
         ("PB4", "O", "no height limit (airport, setbacks, fire govern)", "Q"),
         ("PB5", "O", "parking per DU: <=90: 1, <=120: 1.5, <=300: 2, >300: 3; +10% guest", "Q"),
         ("PB6", "O", "green >= 25% of site; 15% organised park/playground, min width 15 m", "Q+C"),
         ("PB7", "O", "setbacks: front & rear H/4 (min 2 m), side H/5 (min 1.5 m) [rule 26 as quoted]", "Q")],
    rs=ruleset("Punjab PUDA Building Rules 2018 (held-out round 3)",
               "Table 6 and rule 26 as quoted on indiankanoon. Separation not found: side(Ha) (flagged).",
               {"far": "(inf if road >= 45 else (3.0 if road >= 30 else (2.5 if road >= 24 else 2.0))) if opt_buy else 2.0",
                "coverage": 0.30, "height.max": "inf",
                "setback.front": "max(2.0, H / 4)", "setback.rear": "max(2.0, H / 4)", "setback.side": "max(1.5, H / 5)",
                "separation": "side(Ha)", "green.fraction": 0.25,
                "parking.unit": {"table": {"by": "A", "rows": [[None, 90, 1.0], [90, 120, 1.5], [120, 300, 2.0], [300, None, 3.0]]}},
                "parking.residential": "sum_unit * 1.10"},
               custom=[{"id": "PB1", "scope": "site", "require": "road >= 18", "label": "approach road >= 18 m", "clause": "T6 II"},
                       {"id": "PB6", "scope": "site", "require": "green_largest >= 0.15 * plot_area and green_largest_width >= 15",
                        "label": "organised park 15% of site, width >= 15 m", "clause": "T6 note"}],
               options=[{"name": "buy", "label": "Buy FAR above 1:2 (pro rata charges)", "default": True}]),
    runs=[("residential, 30 m road", dict(road_widths=[30.0]))]))

# ============================================================================ Jharkhand
STATES.append(dict(
    id="JH", name="Jharkhand — Building Byelaws 2016 (housing schemes, high-rise Table 14)",
    inv=[("JH1", "O", "housing scheme: plot >= 3000 m2", "C"),
         ("JH2", "O", "coverage 35%, FAR 3.0", "Q"),
         ("JH3", "O", "height <= 1.5 x road width + road widening + front setback", "Q"),
         ("JH4", "O", "high-rise open spaces by height; above 30 m +1 m front, +0.75 m side/rear per 3.35 m", "Q"),
         ("JH5", "O", "distance between blocks 6 m", "Q"),
         ("JH6", "O", "projects > 5 acres: 15% of built-up area for EWS (or 35% of units)", "Q"),
         ("JH7", "O", "parking: 1 per apartment up to 140 m2 built-up, +0.5 above", "W"),
         ("JH8", "O", "no high-rise (> 16.4 m) on plots under 1000 m2; > 13.3 m needs a 6.1 m road", "C")],
    rs=ruleset("Jharkhand Building Byelaws 2016 (held-out round 3)",
               "Byelaws 35-41, 61 (indiankanoon). Non-high-rise setbacks for large plots approximated (flagged).",
               {"far": 3.0, "coverage": 0.35, "height.max": "1.5 * road + front",
                "setback.front": "step(H, [[16.4, 6.0], [19.25, 6.5], [23.10, 7.5], [30, 8.0]], 8.0 + ceil((H - 30) / 3.35))",
                "setback.rear": "step(H, [[16.4, 5.0], [23.10, 4.5], [30, 5.0]], 5.0 + 0.75 * ceil((H - 30) / 3.35))",
                "setback.side": "step(H, [[16.4, 5.0], [23.10, 4.5], [30, 5.0]], 5.0 + 0.75 * ceil((H - 30) / 3.35))",
                "separation": 6.0, "high_rise": "H > 16.4",
                "inclusionary.fraction": "0.15 if plot_area > 20234 and use == 'residential' else 0.0",
                "inclusionary.extra_far": False, "inclusionary.unit_area_min": 21.0, "inclusionary.unit_area_max": 30.0,
                "parking.unit": "1.0 if A * 1.25 <= 140 else 1.5", "parking.residential": "sum_unit"},
               custom=[{"id": "JH1", "scope": "site", "require": "plot_area >= 3000", "label": "housing scheme plot >= 3000 m2",
                        "clause": "61.1"},
                       {"id": "JH8", "scope": "site", "require": "(Hmax <= 16.4 or plot_area >= 1000) and (Hmax <= 13.3 or road >= 6.1)",
                        "label": "high-rise plot and road minimums", "clause": "35(3),(4)"}]),
    runs=[("residential, 24 m road (2.7 acre: no EWS)", dict(road_widths=[24.0])),
          ("residential, 24 m road, 6 acre plot (EWS 15%)", dict(road_widths=[24.0],
                                                                 plot=[[0, 0], [180, 0], [180, 135], [0, 135]]))]))

# ============================================================================ Jammu & Kashmir
STATES.append(dict(
    id="JK", name="Jammu & Kashmir — Unified Building Bye-Laws 2021 (group housing R3)",
    inv=[("JK1", "O", "group housing: plot >= 4000 m2, road >= 12 m", "C"),
         ("JK2", "O", "coverage 30%; FAR 1.75 (4000-8000 m2), 2.25 (> 8000 m2)", "Q"),
         ("JK3", "O", "height: as fire equipment allows (no number)", "Q"),
         ("JK4", "O", "front 5 m; rear & sides H/3 or 7.5 m, whichever more", "Q"),
         ("JK5", "O", "tower to tower 6 m up to 40 m, 9 m above", "Q"),
         ("JK6", "O", "parking per unit: <=50: 0.25; <100: 0.5; <=120: 1; <=180: 1.5; >180: 2", "Q"),
         ("JK7", "O", "ECS area: stilt 23, basement 28 m2", "Q"),
         ("JK8", "O", "basements within the building envelope", "Q"),
         ("JK9", "O", "EWS per 2020 housing policy, excluded from FAR (no % in the bye-laws)", "N")],
    rs=ruleset("J&K UBBL 2021 (held-out round 3)", "Tables 5-2, 5-3B and parking table (huddobps.jk.gov.in).",
               {"far": "2.25 if plot_area > 8000 else 1.75", "coverage": 0.30, "height.max": "inf",
                "setback.front": 5.0, "setback.rear": "max(7.5, H / 3)", "setback.side": "max(7.5, H / 3)",
                "separation": "9.0 if Ha > 40 else 6.0",
                "parking.unit": {"table": {"by": "A", "rows": [[None, 50, 0.25], [50, 100, 0.5], [100, 120, 1.0],
                                                               [120, 180, 1.5], [180, None, 2.0]]}},
                "parking.residential": "sum_unit", "parking.ecs_area_basement": 28.0, "parking.ecs_area_stilt": 23.0,
                "basement.within_open_spaces": True, "basement.setback": None},
               custom=[{"id": "JK1", "scope": "site", "require": "plot_area >= 4000 and road >= 12",
                        "label": "group housing plot >= 4000 m2, road >= 12 m", "clause": "T 5-3B"}]),
    runs=[("residential, 18 m road", dict(road_widths=[18.0]))]))

# ============================================================================ Himachal Pradesh
STATES.append(dict(
    id="HP", name="Himachal Pradesh — TCP Rules 2014, Appendix 7 (apartments)",
    inv=[("HP1", "O", "side/rear: 1/3 of block height on plains, 1/4 in hills, min 3 m", "Q"),
         ("HP2", "O", "distance from road: 15 m (NH/SH), 10 m (ODR), 5 m (other roads)", "Q"),
         ("HP3", "O", "between blocks: 1/3 of the AVERAGE height of the blocks, min 6 m", "Q"),
         ("HP4", "O", "FAR 1.75", "Q"),
         ("HP5", "O", "height 30 m plains / 25 m hills", "Q"),
         ("HP6", "O", "lift mandatory above 4 storeys + parking floor", "Q"),
         ("HP7", "O", "parking: 1 car (18 m2) per 100 m2 floor area", "W"),
         ("HP8", "O", "parks / open spaces 10-15%", "Q"),
         ("HP9", "O", "apartments only up to 45 degree slopes", "X"),
         ("HP10", "O", "floor height 3.0-3.5 m", "N")],
    rs=ruleset("HP TCP Rules 2014 App. 7 (held-out round 3)", "tcp.hp.gov.in regulations page.",
               {"setback.front": "15.0 if opt_highway else 5.0",
                "setback.rear": "max(3.0, H / 3 if juris == 'plains' else H / 4)",
                "setback.side": "max(3.0, H / 3 if juris == 'plains' else H / 4)",
                "separation": "max(6.0, (Ha + Hb) / 6)", "far": 1.75,
                "height.max": "30.0 if juris == 'plains' else 25.0", "lift.required": "n > 4",
                "parking.residential": "A_total * 1.25 / 100", "green.fraction": 0.10},
               options=[{"name": "highway", "label": "Plot on a national/state highway", "default": False}],
               jurisdictions=["plains", "hills"]),
    runs=[("residential, plains, 12 m road", dict(road_widths=[12.0], jurisdiction="plains")),
          ("residential, hills, 12 m road", dict(road_widths=[12.0], jurisdiction="hills"))]))

# ============================================================================ Goa
GSB = "step(H, [[7.6, 3.0], [9, 3.5], [11.5, 4.0], [15, 5.0], [18, 5.5], [21, 6.0], [24, 6.5], [28, 7.4], [36, 8.0]], " \
      "min(15.0, 8.0 + ceil((H - 36) / 4)))"
STATES.append(dict(
    id="GA", name="Goa — Land Development and Building Construction Regulations 2010 (to 2018)",
    inv=[("GA1", "O", "S1: FAR 1.0, height 15 m; S2: FAR 0.8, height 11.5 m; coverage 40%", "Q"),
         ("GA2", "O", "front setback 3 m (Table III)", "Q"),
         ("GA3", "O", "side & rear by height 3..8 m; above 36 m +1 m per 4 m, max 15 m (Table IV)", "Q"),
         ("GA4", "O", "between buildings with openings: half the MEAN height of the two, min 3 m", "Q"),
         ("GA5", "O", "minimum road 6 m", "C")],
    rs=ruleset("Goa GLDBCR 2010 (held-out round 3)", "Table VIII, III, IV, 4.8. Parking not found: 1 ECS/flat (flagged).",
               {"far": "1.0 if juris == 'S1' else 0.8", "coverage": 0.40,
                "height.max": "15.0 if juris == 'S1' else 11.5",
                "setback.front": 3.0, "setback.rear": GSB, "setback.side": GSB,
                "separation": "max(3.0, (Ha + Hb) / 4)", "parking.unit": 1.0, "parking.residential": "sum_unit"},
               custom=[{"id": "GA5", "scope": "site", "require": "road >= 6", "label": "road >= 6 m", "clause": "T VIII"}],
               jurisdictions=["S1", "S2"]),
    runs=[("multi-dwelling, S1, 10 m road", dict(road_widths=[10.0], jurisdiction="S1"))]))

# ============================================================================ Assam
AINC = "0.3 * ceil(max(0.0, H - 11.5) / 1.5)"
STATES.append(dict(
    id="AS", name="Assam — Notified Urban Areas (other than Guwahati) Building Rules 2014",
    inv=[("AS1", "O", "apartment above 11.5 m: FAR 2.0, coverage 40%, road >= 8 m", "Q+C"),
         ("AS2", "O", "multistorey apartment setbacks: front 4.5, rear 4.5, side 2.4 m (Table 11)", "Q"),
         ("AS3", "O", "side & rear +0.3 m per 1.5 m extra height, max 4.5 m side, 6.0 m rear (r.54(iv))", "Q")],
    rs=ruleset("Assam Building Rules 2014 (held-out round 3)",
               "Rules 54, 66, 74. Height limit, separation, parking not found: none / side(Ha) / 1 ECS per flat (flagged).",
               {"far": "2.0 if Hmax > 11.5 else 1.75", "coverage": 0.40, "height.max": "inf",
                "setback.front": 4.5, "setback.rear": f"min(6.0, 4.5 + {AINC})", "setback.side": f"min(4.5, 2.4 + {AINC})",
                "separation": "side(Ha)", "parking.unit": 1.0, "parking.residential": "sum_unit"},
               custom=[{"id": "AS1", "scope": "site", "require": "Hmax <= 11.5 or road >= 8", "label": "apartment > 11.5 m: road >= 8 m",
                        "clause": "74(3)"}]),
    runs=[("residential, 12 m road", dict(road_widths=[12.0]))]))

# ============================================================================ Odisha
STATES.append(dict(
    id="OD", name="Odisha — ODA (Planning and Building Standards) Rules 2020",
    inv=[("OD1", "O", "FAR base 2.0; maximum by road 3/4/5/6/7 with premium (Table 7)", "Q"),
         ("OD2", "O", "setbacks all sides by height 2/3/4.5/6/9 m (Table 6)", "Q"),
         ("OD3", "O", "coverage 50% (15-18 m), 40% (above 18 m)", "Q"),
         ("OD4", "O", "between buildings: setback of the tallest, min 3 m", "Q"),
         ("OD5", "O", "high-rise: 7.5 m unbuilt hard strip around for fire engines", "Q"),
         ("OD6", "O", "parking 30% of built-up area (EWS/LIG 10%, MIG 25%), 10% visitors", "W"),
         ("OD7", "O", "basement under the whole plot leaving 3 m", "Q"),
         ("OD8", "O", "density cap 250 DU/acre (4000-10000 m2), 200 DU/acre above", "C")],
    rs=ruleset("Odisha ODA P&BS Rules 2020 (held-out round 3)", "Tables 6, 7, 9 and notes (urban.odisha.gov.in).",
               {"far": ("(step(road, [[6, 1.5], [9, 2.0], [12, 3.0], [18, 4.0], [30, 5.0], [60, 6.0]], 7.0) if opt_premium "
                        "else min(2.0, step(road, [[6, 1.5]], 2.0)))"),
                "setback.front": "step(H, [[12, 2.0], [15, 3.0], [18, 4.5], [40, 6.0]], 9.0)",
                "setback.rear": "step(H, [[12, 2.0], [15, 3.0], [18, 4.5], [40, 6.0]], 9.0)",
                "setback.side": "step(H, [[12, 2.0], [15, 3.0], [18, 4.5], [40, 6.0]], 9.0)",
                "height.max": "inf", "coverage": "1.0 if Hmax < 15 else (0.5 if Hmax <= 18 else 0.4)",
                "separation": "max(3.0, side(Ha))", "fire_tender_path": 7.5, "high_rise": "H >= 15",
                "parking.residential": "0.30 * 1.25 * A_total / 32.0", "basement.setback": 3.0},
               custom=[{"id": "OD8", "scope": "site", "require": "units <= (200 if plot_area > 10000 else 250) * plot_area / 4046.86",
                        "label": "dwelling density cap", "clause": "affordable overlay"}],
               options=[{"name": "premium", "label": "Buy premium FAR", "default": True}]),
    runs=[("residential, 30 m road, premium FAR", dict(road_widths=[30.0]))]))

# ============================================================================ Bihar (2026, cabinet-approved Nov 2026)
STATES.append(dict(
    id="BR", name="Bihar — Building Byelaws 2026 (draft of 05.06.2026; cabinet-approved Nov 2026)",
    inv=[("BR1", "S", "uniform base FAR 3 + purchasable premium (press, cabinet decision)", "Q"),
         ("BR2", "O", "high-rise setbacks: front 6/6/7.5/7.5, side & rear 3.66/4/4.5/6 m by height (Table 16)", "Q"),
         ("BR3", "O", "high-rise: 15 m without stilt, 17.5 m with stilt", "Q"),
         ("BR4", "O", "no height limit (FAR, setbacks, road govern)", "Q"),
         ("BR5", "O", "parking: 1 ECS per unit up to 100 m2 (+ larger rows garbled) + 10% visitors", "Q"),
         ("BR6", "O", "ECS area 23 open / 28 covered / 32 basement", "Q"),
         ("BR7", "O", "basement: greater of 2 m or half the basement depth from the boundary", "C"),
         ("BR8", "O", "group housing minimum road 9 m", "C")],
    rs=ruleset("Bihar Building Byelaws 2026 (held-out round 3)",
               "Draft byelaws (state.bihar.gov.in) + PTI report of cabinet approval. Units > 100 m2: 1.5 ECS assumed.",
               {"far": "4.0 if opt_premium else 3.0", "height.max": "inf",
                "setback.front": "step(H, [[15, 3.0], [21, 6.0]], 7.5)",
                "setback.rear": "step(H, [[15, 3.0], [18, 3.66], [21, 4.0], [24, 4.5]], 6.0)",
                "setback.side": "step(H, [[15, 3.0], [18, 3.66], [21, 4.0], [24, 4.5]], 6.0)",
                "separation": "side(Ha)", "high_rise": "(H >= 17.5) if P > 0 else (H >= 15)",
                "parking.unit": "1.0 if A <= 100 else 1.5", "parking.residential": "sum_unit * 1.10",
                "parking.ecs_area_stilt": 28.0, "basement.setback": 2.0},
               custom=[{"id": "BR7", "scope": "site", "require": "basement_dist >= max(2.0, basement_levels * 3.3 / 2)",
                        "when": "basement_levels > 0", "label": "basement setback >= max(2 m, depth/2)", "clause": "basement"},
                       {"id": "BR8", "scope": "site", "require": "road >= 9", "label": "group housing road >= 9 m", "clause": "T12"}],
               options=[{"name": "premium", "label": "Buy premium FAR", "default": True}]),
    runs=[("residential, 18 m road, premium FAR", dict(road_widths=[18.0]))]))

# ------------------------------------------------------------------ data-only workarounds after a failure
import copy


def variant(base_id, new_id, note, changes, runs):
    S = next(x for x in STATES if x["id"] == base_id)
    rs = copy.deepcopy(S["rs"])
    rs.rules.update(changes)
    STATES.append(dict(id=new_id, name=f"{S['name']} — WORKAROUND: {note}", inv=[], rs=rs, runs=runs))


# TS9 as read failed (26 schemes rejected): the cellar distance must grow with the number of cellars, but the
# basement setback quantity cannot see the number of cellars. Workaround: worst case (3 cellars) as the setback.
variant("TS", "TS-W", "cellar setback fixed at the 3-cellar value 4.0 m", {"basement.setback": 4.0},
        [("residential, 30 m road", dict(road_widths=[30.0])),
         ("residential, 30 m road, TDR setback relaxation", dict(road_widths=[30.0], options={"tdr": True}))])
next(x for x in STATES if x["id"] == "TS")["runs"] = [("residential, 30 m road", dict(road_widths=[30.0]))]
# BR7 has the same shape (basement distance grows with depth): run as read, then the worst-case workaround
variant("BR", "BR-W", "basement setback fixed at the 3-level value 4.95 m", {"basement.setback": 4.95},
        [("residential, 18 m road, premium FAR", dict(road_widths=[18.0]))])

# ------------------------------------------------------------------ after the post-scoring engine fixes
# The same rules written with the vocabulary added after round 3 was scored (NOT part of the frozen score):
# basement distance by number of levels, road-side basement margin, parking from the FAR area or a flat's
# built-up area.
AFTER_FIX = {
    "TS": {"basement.setback": "3.0 + 0.5 * max(0, basement_levels - 1)",
           "parking.residential": "0.30 * A_far * 1.10 / 32.0"},
    "GJ": {"basement.setback_front": "max(3.0, step(road, [[9, 2.5], [12, 3.0], [15, 3.0], [18, 4.5], [30, 6.0], [45, 7.5]], 9.0))",
           "parking.residential": "0.20 * 1.10 * A_far / 32.0"},
    "KL": {"parking.unit": {"table": {"by": "B", "rows": [[None, 75, 1 / 3], [75, 185, 1.0], [185, 300, 1.5], [300, None, 2.0]]}}},
    "JH": {"parking.unit": "1.0 if B <= 140 else 1.5"},
    "HP": {"parking.residential": "A_far / 100"},
    "OD": {"parking.residential": "0.30 * A_far / 32.0"},
    "BR": {"basement.setback": "max(2.0, basement_levels * 3.3 / 2)"},
}
if "--after-fix" in sys.argv:
    sys.argv.remove("--after-fix")
    STATES[:] = [S for S in STATES if not S["id"].endswith("-W")]
    for S in STATES:
        S["rs"].rules.update(AFTER_FIX.get(S["id"], {}))
    FROZEN = h0  # engine changed on purpose: this pass is the regression, not the held-out score

# ============================================================================ run
results = []


def attempt(sid, title, rs, kw):
    errs = missing_fields(rs) + check_values(rs)
    if errs:
        results.append((sid, title, "RULES INVALID", "; ".join(errs)[:240]))
        print(f"[RULES INVALID] {sid} {title}: {errs}")
        return
    t = time.time()
    try:
        res = run(Brief(**dict(dict(num_options=1, time_per_option=15), **kw)), rs, tempfile.mkdtemp(), render=False)
    except PlanningError as e:
        results.append((sid, title, "NO SCHEME", str(e)[:240]))
        print(f"[NO SCHEME] {sid} {title}\n   {str(e)[:300]}")
        return
    except Exception as e:  # an engine crash is a result too
        import traceback
        traceback.print_exc()
        results.append((sid, title, "ENGINE ERROR", f"{type(e).__name__}: {e}"[:240]))
        print(f"[ENGINE ERROR] {sid} {title}: {type(e).__name__}: {e}")
        return
    r = res[0]
    m = r["metrics"]
    st = "HANDLED" if r["released"] else "CHECKS FAIL"
    fails = [f"{x['scope']}: {x['check']} ({x['required']} / {x['provided']})" for x in r["rows"] if x["status"] != "PASS"]
    results.append((sid, title, st, f"{m['floors']} H={m['heights']} {m['units']} FAR {m['far']}" +
                    (f" | FAIL: {fails[:3]}" if fails else "")))
    print(f"[{st}] {sid} {title}  ({time.time() - t:.0f}s)\n   {m['floors']} H={m['heights']} units={m['units']} "
          f"{m['far']}  {m['checks_pass']}/{m['checks_total']} checks")
    for f in fails[:6]:
        print("     FAIL", f)
    for x in r["rows"]:
        if x["check"].startswith("Custom"):
            print(f"     {x['status']} {x['check']} | {x['provided']}")


only = [a for a in sys.argv[1:] if not a.startswith("-") and len(a) <= 5]
if only == ["--skip-ts"]:
    only = [S["id"] for S in STATES if S["id"] != "TS"]
for S in STATES:
    if only and S["id"] not in only:
        continue
    print(f"\n== {S['id']}: {S['name']}")
    for i in S["inv"]:
        print(f"  {i[0]:5s} {i[3]:4s} [{i[1]}] {i[2]}")
    for title, kw in S["runs"]:
        attempt(S["id"], title, S["rs"], kw)

print("\n==== SUMMARY  (engine unchanged:", code_hash() == h0, ")")
for r in results:
    print(f"  {r[0]:3s} {r[2]:13s} {r[1]} | {r[3][:200]}")
tot = {}
for S in STATES:
    for i in S["inv"]:
        tot[i[3]] = tot.get(i[3], 0) + 1
print("  inventory by how written:", tot, " rules:", sum(len(S["inv"]) for S in STATES), " states:", len(STATES))
