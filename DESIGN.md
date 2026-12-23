# BylawPlan — mathematical design

Inputs: a bylaw document (PDF), a plot, and vague design choices.
Output: K diverse, provably compliant schemes, each with site plan, floor plans,
unit plans, elevations, section, 3D model, area statement and a clause-referenced
compliance report.

The planning is combinatorial search (CP-SAT). The LLM is used only to turn text
(bylaw PDF, vague brief) into typed data. It never places geometry.

---------------------------------------------------------------------------------
## 0. Rules are data: a fixed vocabulary, values in a small rule language

The planner understands a fixed vocabulary of quantities (setback.front/rear/side, height.max,
far, far.gross_multiplier, coverage, separation, separation.own_open_spaces, high_rise,
fire_tender_path, stairs.count/width/risers_per_flight_max, travel.max, dead_end.max,
exit_separation.max, corridor.width, lift.*, fire_lift.*, refuge.* (by floors or by height,
area as a formula), fire_check.* (whole empty floors), inclusionary.* (mandatory small flats,
inside or over and above FAR), parking.unit/residential/commercial, green.fraction, basement.*,
rooms.* (may depend on flat size A), exempt.* — see planner/rules.py). The VALUE of each quantity is

  number | expression | {"table": {"by": var, "rows": [[lo, hi, value], ...]}} | {"cases": [...]}

over named variables: H, P (parking floors height), n, road, plot_area, plot_width/depth, use,
floor_area, units_floor, balconies, juris (jurisdiction / zone tag; a rule set may list its valid
tags), opt_<option> (optional paid FSI etc.), Hmax (tallest building on the plot; building rules
such as setbacks may use it too), Ha/Hb with functions front(h), rear(h), side(h) (separation), A
(flat area, parking per flat), sum_unit / A_total / units / unit_max (parking totals), A_com.

Bylaw changes are edits to data. The code never encodes a particular authority's numbers.
Test cases (tests/fixtures): West Bengal 2007 (tables by height and use, road-width height table,
joint open space + own open spaces, exit spacing / dead ends), Maharashtra UDCPR 2020 (front by road,
side = max(table, H/5) with parking excluded and a 12 m cap, separation = margin of the taller
building capped 16 m, basic + premium + TDR FSI with ancillary 60/80%, no coverage limit, no room
minima, per-flat parking with visitor % and city factor), Tamil Nadu CDBR 2019 (setback
7 m + 1 m per 6 m above 30 m capped 20 m, FSI depends on high-rise status and road, coverage only
for high-rise, per-flat parking with visitors above 6 flats), Delhi MPD-2047 + UBBL 2016 (setbacks
by plot size, 15% EWS floor area over and above FAR in 25-30 m2 flats, room minima by flat size,
refuge floors at 24 m then every 15 m sized from occupant load and waived for flats with balconies,
fire-check floors above 70 m then every 60 m, one fire lift per 1200 m2, risers per flight, metro /
MLP parking deductions as options), Bengaluru RMP-2015 + BMP bye-laws 2003 (setbacks of every
building set by the TALLEST building on the plot, separation = half the tallest height, FAR = lower
of plot-size row and road-width row, zones as jurisdiction tags, premium FAR and TDR as multiples of
permissible FAR, high-rise defined by floor count).

Setbacks that depend on Hmax couple the towers: the tower's containment rectangle is then selected
by the pair (own floor count n, tallest floor count m) through literals z_n ∧ hz_m.
Fire-check floors: e(n) whole floors per floor count; the residential (or commercial) floors that
carry flats are r_eff = r − e(n), used for flats, parking and lift capacity (and FAR if exempt).
Inclusionary: separate small-flat plates (unit type 1RK, carpet within the rule's range);
Σ area(inclusionary) ≥ f(hz)·FAR(hz)·A; if granted over and above, the base FAR equation omits them
and a second equation caps the total at (1 + f)·FAR·A.

Custom rules (planner/custom.py): the vocabulary will never anticipate every new kind of rule, so
a rule set may also carry open-form rules {id, scope: site|tower|pair|unit, require, when} written
over quantities MEASURED on the model (heights, distances to each edge kind and to other buildings,
lengths, flats by type, FAR by category, coverage, green pieces, parking counts, basement offset,
room sizes ...). Enforcement, most exact first:
  * unit rules and tower rules over pre-placement quantities: applied while generating (flats /
    plate x floor-count pairs that break them are never offered);
  * pair rules over heights and distance: minimum distance per pair of floor counts (bisection);
  * affine site rules over aggregates (flats by type, FAR areas, footprint, towers, Hmax): compiled
    into CP-SAT; if the drawn model misses one by g (e.g. refuge floors remove flats), the rule is
    tightened by g and the solver re-runs (cutting plane);
  * anything else: generate -> assemble -> re-check every rule -> exclude the scheme (no-good) ->
    re-solve, up to a limit. Every rule is re-checked on the final drawings in all cases.
Held-out tests: tests/run_changes.py (round 1: real amendments + Haryana),
tests/run_holdout2.py (round 2: Uttar Pradesh 2025 group housing) and tests/run_holdout3.py (round 3:
13 states, 98 rules), each read after the code was frozen and scored before any engine change.

Added after round 3 (each gap appeared in two or more states):
  * basement.setback / basement.setback_front may use basement_levels: the massing model carries one
    footprint (and car spaces per level) per level count and picks the count with a one-hot variable;
  * basement.setback_front: separate road-side basement margin (e.g. no basement under the road margin);
  * parking.residential may use A_far (residential floor area counted in FAR): "parking = x% of built-up";
  * parking.unit may use B (a flat's built-up area: carpet + its walls and balconies) next to A (carpet).

Units: metres, m2. Solver integer unit u = 0.1 m.

---------------------------------------------------------------------------------
## 1. Site geometry

Plot P with edges e, type τ(e) ∈ {front, rear, side} (front = road-abutting).
Buildable region for band k:

    B_k = { p ∈ P : d(p, e) ≥ s_τ(e)(k)  ∀e } = P \ ∪_e buffer(e, s_τ(e)(k))

(round caps, radius inflated for chord error, so B_k is conservative).
B_k is rasterised at 0.5 m (cell kept only if fully inside) and covered by a
greedy maximal-rectangle cover C_k = {Q_k1..Q_km}. Containment of a tower in
B_k is relaxed to containment in some Q_kc (conservative ⇒ never non-compliant).

---------------------------------------------------------------------------------
## 2. Level C — unit layout (CP-SAT, grid 0.3 m)

Unit type u, rooms r ∈ R_u, unit rectangle W×D, façade y = 0, corridor y = D.
Vars x_r, y_r, w_r, h_r ∈ Z.

    0 ≤ x_r, x_r + w_r ≤ W,   0 ≤ y_r, y_r + h_r ≤ D
    NoOverlap2D({r}),   Σ_r w_r h_r = W·D              (exact tiling)
    w_r h_r ≥ a_min(r),  w_r ≥ b_min(r),  h_r ≥ b_min(r),  aspect ≤ 2.5
    balcony: y = 0, h = depth_b; living adjacent to balcony
    habitable r ≠ living:  y_r = 0                     (light & ventilation)
    adjacency (r,s) with shared wall ≥ door width δ, as a 4-way disjunction:
        [x_r+w_r = x_s ∧ overlap_y ≥ δ] ∨ [x_s+w_s = x_r ∧ …] ∨ [y-contacts …]
    each bedroom adj. living ∨ passage; common toilet adj. living ∨ passage;
    attached toilet adj. its bedroom; kitchen adj. living
    entry room (living ∨ passage) touches y = D with width ≥ δ
    min  |W·D − A_target(u)| + λ·(aspect penalties)

Solved for each depth D in a small set {D_1..D_q}, giving modules (u, W_u, D).

---------------------------------------------------------------------------------
## 3. Level B — floor plate (enumeration, fire rules by construction)

Plate = two rows of slots on a corridor of width c (double-loaded),
slots ∈ {unit modules, stair blocks, lift core}. Length L = max row length,
depth Dp = 2D + c.  Stair block size from floor height, riser/tread, stair width.
Number of stairs n_st ≥ n_min(H, occupant load); stairs are inserted until

    max_units [ d_in(unit) + d_corr(door, nearest stair) ] ≤ T_max

d_in = Manhattan distance from the farthest point of the unit to its door.
Lift core sized for ℓ ∈ {1,2,3,4,6} lifts; capacity units_floor·n ≤ ℓ·U_lift.
Commercial floors reuse the same outline with open bays (same structure ⇒
mixed-use stacking is consistent). Output: a Pareto library of plates p with
(L_p, Dp_p, far_area_p, carpet_p, units_p by type, ℓ_p, n_st_p).

---------------------------------------------------------------------------------
## 4. Level A — site massing (CP-SAT, unit 0.1 m)

Every rule is evaluated exactly for each candidate floor count n of a tower (H = H(n)), so any
formula is supported: setbacks give a buildable mask per n (distance field, conservative by half a
cell diagonal) covered by rectangles; separation is a lookup S[n_i][n_j] (CP-SAT element constraint);
own open spaces are lookups side(n_i) etc.; FAR and coverage are selected by the floor count of the
tallest tower (one-hot); stairs / lifts are checked per (plate, n). The linear model below is the
original band formulation; it is now indexed by n instead of height bands.

Tower slots i = 1..N. Booleans a_i (active), s_ip (plate p, incl. 90° rotation),
z_ik (band), y_ikc (cover rectangle). Ints x_i, y_i, n_i (floors), m_i (commercial floors).

    Σ_p s_ip = a_i,  Σ_k z_ik = a_i,  Σ_c y_ikc = z_ik
    w_i = Σ_p s_ip w_p,  d_i = Σ_p s_ip d_p                      (linear)
    y_ikc ⇒ Q_kc.x0 ≤ x_i,  x_i + w_i ≤ Q_kc.x1,  (same in y)    (setbacks)
    H_i = (n_i + stilt)·f
    z_ik ⇒ h_{k-1} < H_i ≤ min(h_k, H_max(k))                    (band, height)
    n_ip ≤ n_max s_ip, Σ_p n_ip = n_i                            (linearises n·area)
    i<j active ⇒ one of 4 separations with gap ≥ sep_ij,
        sep_ij ≥ sep(h_k)·z_ik, sep_ij ≥ sep(h_k)·z_jk, ≥ fire path if high-rise
    Σ_i Σ_p s_ip A_p ≤ GC·|P|                                     (coverage)
    Σ_i Σ_p [ far_p·(n_ip − m_ip)/FAR_res + far_p·m_ip/FAR_com ] ≤ |P|   (FAR, mixed)
    units_p·n_ip ≤ ℓ_p U_lift                                     (lifts)
    ECS_req(units, commercial area) ≤ ECS_basement·b + ECS_stilt  (parking, b ≤ b_max)
    |P| − Σ footprints ≥ OS·|P|                                    (open space)
    a_i ≥ a_{i+1}                                                  (symmetry)

Objective (brief-weighted):
    max  w_far·FAR_area + w_os·open − w_cnt·|N_act − N_pref| − w_h·Σ n_i·[low-rise]
         − w_mix·‖units − mix·total‖₁ − w_or·[long façade facing E/W]

Rule families are gated by assumption literals; if infeasible, the unsat core names
the clauses that make the plot unbuildable (useful for drafting bylaws).

Diversity: signature S(x) = {a_i, s_ip, z_ik, zone_iq}. After solution x^(j):
    Σ_{ℓ∈S: x^(j)_ℓ=1} (1−ℓ) + Σ_{ℓ∈S: x^(j)_ℓ=0} ℓ ≥ D_ham,   obj ≥ (1−ε)·obj*

---------------------------------------------------------------------------------
## 5. Independent checker

Recomputes every rule from the final geometry in floating point (Shapely),
without reading solver variables: setbacks from actual height, separations,
coverage, FAR with exemptions from actual drawn components, height, parking,
open space, stairs, corridor and stair widths, exact travel distances, lifts,
fire lift, refuge areas, room areas/widths, façade access, tiling validity.
Each row: check, clause, required, provided, PASS/FAIL. A scheme is released
only if all rows pass.

---------------------------------------------------------------------------------
## 6. Drawings (derived from one building model ⇒ mutually consistent)

Site plan, basement, typical floor plans (per plate × use × refuge), flat plans,
4 elevations, section, GLB 3D model, area statement.

CAD set (`planner/cad.py`), one DXF per scheme:
- Model space at 1:1 in mm ($INSUNITS=4). Each drawing occupies its own region.
- Walls: W = F − ∪ inset(space, t/2) ∪ (perimeter band, thickness 230), minus balconies and open
  floors, minus openings. Brick poché ANSI31; RCC (stair, lift, shaft walls) solid. Doors swing into
  the non-hub room (hub = living/passage); flat entries swing in; fire doors swing into the stair.
- Grid: lines at unit and core edges (numbers) and at the slab rows 0, D, D+c, Dp (letters).
  300×600 columns sit where the grid meets walls; they are indicative only.
- Elevations: towers are drawn near to far. Each primitive is clipped to silhouette − ∪(nearer
  silhouettes), which removes hidden lines exactly for these prismatic masses.
- Section through the tallest building across its depth: cut slabs and walls, windows, basement
  retaining walls and raft, parapet, mumty beyond, a floor-to-floor dimension chain and levels.
- Paper space: A1 layouts, a title-block block with attributes, and one locked viewport per sheet.
  The scale is the largest standard scale (1:50 … 1:5000) that fits. Annotation (text, tags,
  dimension styles BP-<scale>) is sized so it plots at 2–2.5 mm.
- Plot: the DXF is read back and rendered with ezdxf's drawing add-on, giving a monochrome vector
  PDF with layer lineweights. PNG previews are rasterised from the PDF.

3D model (`planner/model3d.py`): for each distinct floor (plate x use x refuge x storey height) the CAD
plan builder gives the wall poché with openings cut. Walls are extruded slab-top to slab-underside; over
each window the wall is rebuilt below the sill and above the head with a glass pane and frame between
(residential 0.9-2.1 m, commercial full height less spandrel); doors and lift doors get a lintel; balconies
get a glass rail; stair flights are stepped solids. Triangulation by earcut, flat-shaded triangle soup.
Floors are instanced by a 2D affine (rotation + placement from the site plan) and a level. The viewer
(three.js, inlined as data-URL modules) uses Z-up cameras, OrbitControls, per-style material sets,
EdgesGeometry for edge styles, renderer clipping planes for sections, and a second renderer for the view
cube. The GLB shares one mesh per floor template between all its levels.


## Design-space exploration (planner/explore.py)

The constraints C(x) (bylaws) and soft preferences (brief) leave a large feasible set F = {x : C(x)}.
Sampling: CP-SAT optimum of the brief's objective under a sequence of foci — brief as given; sum a_i = k for
every k; each density preference; for each feasible k, tallest floor count <= 0.6 f_k* and >= 1.35 f_k*;
then free variants. Each solve adds Hamming(sig(x), sig(x_j)) >= d for every earlier scheme x_j
(d = 6, 10 for free variants; sig = active slots, plate per slot, floor count per slot, position bins).
A scheme whose form (building count, sorted floor counts, basements) repeats an earlier one is dropped.
Every scheme passes the independent checker before it is kept.

Criteria: yield (saleable carpet, max), open ground 1 - footprint/plot (max), tallest height (min),
basement levels (min), unit-mix deviation sum_t |s_t - w_t| (min). Pareto: not dominated by any other kept
scheme. Options drawn in full: farthest-point sampling in the criteria space normalised to [0,1]
(weights 1,1,1,0.4,0.4, plus 0.15 per building), starting from the highest yield, over the efficient set
(Pareto-optimal and yield >= 0.8 max), then the rest.