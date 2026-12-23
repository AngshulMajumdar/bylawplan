# Writing a rule set

A rule set is one JSON file. The engine reads it; nothing about any state is in the code. This page is
everything you need to write or correct one. The 36 sets in [`planner/examples/`](../planner/examples/) are
worked examples: start from the closest one.

## File layout

```json
{
  "name": "West Bengal Municipal (Building) Rules, 2007",
  "authority": "Municipal areas of West Bengal. Source: udma.wb.gov.in",
  "options": [{"name": "premium", "label": "Buy premium FAR", "default": false}],
  "jurisdictions": ["core", "outer"],
  "rules": {
    "setback.front": {"table": {"by": "H", "rows": [[null, 14.5, 1.5], [14.5, 24, 5.0], [24, null, 8.0]]}},
    "far": "2.5 + (0.5 if opt_premium else 0)",
    "height.max": "1.5 * (road + front)"
  },
  "refs": {
    "setback.front": {"clause": "Rule 50(1), Table 4", "quote": "...", "source": "extracted"}
  },
  "custom": []
}
```

| Field | What it holds |
|---|---|
| `name`, `authority` | Title, area of application and source. Say here which values were filled from the Model Building Bye-Laws 2016 or NBC 2016. |
| `options` | Choices the applicant makes (premium FAR, TDR, ...). Each is the variable `opt_<name>` (true/false) in expressions. |
| `jurisdictions` | Optional zone tags, available as `juris` (e.g. `juris == 'core'`). |
| `rules` | Quantity key → value. Keys are fixed (tables below); values are yours. |
| `refs` | Quantity key → clause, verbatim quote and source (`extracted`, `edited`, `default`, `assumption`). Shown in the compliance report. |
| `custom` | Rules the fixed quantities cannot express (see the end of this page). |

Then add one entry to [`planner/examples/index.json`](../planner/examples/index.json):

```json
{"file": "wb_west_bengal.json", "title": "West Bengal Municipal (Building) Rules, 2007",
  "road": 24.0, "options": {}, "code": "WB", "kind": "State"}
```

`road` is the road width the app starts with; `brief` (optional) sets a unit mix that the rules need.

## Values

Every quantity takes one of four forms, and they nest.

| Form | Example |
|---|---|
| Number | `3.5` |
| Expression | `"max(6, H / 5)"` |
| Table | `{"table": {"by": "road", "rows": [[0, 12, 1.75], [12, 18, 2.25], [18, null, 2.5]], "bounds": "(]"}}` |
| Cases | `{"cases": [{"if": "use == 'commercial'", "value": 2.0}, {"if": "H > 24", "value": "H / 5"}], "else": 3}` |

- **Tables.** Rows are `[lo, hi, value]`, read as `lo < x <= hi` (`"(]"`, the default) or `lo <= x < hi`
  (`"[)"`). `null` means open-ended. A row value can itself be an expression, table or cases.
- **Expressions.** A safe subset of Python: arithmetic, comparisons, `and`/`or`/`not`, `a if c else b`, and
  `min max abs ceil floor round clamp(x, lo, hi) step(x, rows) slab(x, rows) interp(x, points)`.
  `step` picks the first row with `x <= upto`; `slab` sums cumulative slabs (for parking per 100 m² and the like);
  `interp` interpolates linearly between points. An unknown name is an error, so a rule can never silently
  read a variable that does not exist.
- **`null` in a required quantity** means "not permitted" in that case (e.g. no FAR given for roads under 9 m).
- Units are metres and square metres throughout.

## Variables available to each quantity

The scope column in the tables below says which variables a quantity's value may use.

| Scope | Variables |
|---|---|
| Building | H (height, m), Hmax (height of the tallest building on the plot, m), P (height of parking floors at the bottom, m), n (floors above parking), road (abutting road width, m), plot_area (m2), use ('residential'|'commercial'|'mixed'), floor_area (gross area of one floor, m2), units_floor, balconies (true if every flat on the floor has a balcony), juris (jurisdiction tag), opt_<option> |
| Building (+ front) | H (height, m), Hmax (height of the tallest building on the plot, m), P (height of parking floors at the bottom, m), n (floors above parking), road (abutting road width, m), plot_area (m2), use ('residential'|'commercial'|'mixed'), floor_area (gross area of one floor, m2), units_floor, balconies (true if every flat on the floor has a balcony), juris (jurisdiction tag), opt_<option>, front |
| Site | road, plot_area, use, Hmax (tallest building, m), total_floor_area, n_buildings, juris, opt_<option> |
| Pair | Ha >= Hb (heights of the two buildings, m), road, plot_area, use, juris, and functions front(h), rear(h), side(h) = required setbacks at height h |
| Use | use ('residential'|'commercial'), H, juris |
| Flat | A (carpet area of one flat, m2), road, use, juris |
| Flat (parking) | A (carpet area of one flat, m2), road, use, juris, B (built-up area of the flat: carpet plus its walls and balconies, m2) |
| Parking totals | sum_unit (sum of per-flat values), A_total (total flat carpet area, m2), A_far (residential floor area counted in FAR, m2), units (number of flats), unit_max (largest flat, m2), juris |
| Basement | road, plot_area, use, Hmax (tallest building, m), total_floor_area, n_buildings, juris, opt_<option>, basement_levels (number of basement levels) |
| Commercial | A_com (commercial floor area, m2), juris |
| Constant | a constant |

## Quantities

67 keys. *Req.* marks the ones every rule set must give; the others fall back to the default shown (blank =
no limit or not applicable).

### setback

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `setback.front` | yes |  | Building | front open space (towards the abutting road), m |
| `setback.rear` | yes |  | Building | rear open space, m |
| `setback.side` | yes |  | Building | side open space, m (larger of the two sides if they differ) |

### height

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `height.max` | yes |  | Building (+ front) | maximum building height, m (may use 'front' = required front setback; use inf if none) |

### far

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `far` | yes |  | Site | permissible FAR/FSI for the plot (include optional premium/TDR via opt_ variables) |
| `far.gross_multiplier` |  | 1.0 | Site | factor on FAR for ancillary area counted in FSI (e.g. 1.6); 1 if none |

### coverage

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `coverage` |  |  | Site | maximum ground coverage as a fraction; null = no limit |

### separation

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `separation` | yes |  | Pair | minimum distance between two buildings on the plot, m |
| `separation.own_open_spaces` |  | false | Constant | true if each building must keep its own open spaces (they cannot overlap) |

### high_rise

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `high_rise` | yes |  | Building | boolean: is this a high-rise / special building (fire provisions apply) |

### fire_tender_path

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `fire_tender_path` |  | 0.0 | Building | clear motorable width to keep around a high-rise building, m |

### stairs

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `stairs.count` | yes |  | Building | minimum number of staircases |
| `stairs.width` | yes |  | Building | minimum clear width of each staircase flight, m |
| `stairs.on_external_face` |  | false | Constant | true if at least one staircase must be on an external wall |
| `stairs.risers_per_flight_max` |  |  | Building | maximum number of risers in one flight; null = not regulated |
| `stairs.riser_max` |  | 0.175 | Use | maximum riser, m |
| `stairs.tread_min` |  | 0.25 | Use | minimum tread, m |

### travel

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `travel.max` | yes |  | Use | maximum travel distance to an exit, m |
| `travel.from` |  | "unit_door" | Constant | 'unit_door' or 'farthest_point' (where residential travel distance starts) |

### dead_end

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `dead_end.max` |  |  | Use | maximum dead-end corridor length to an exit, m; null = no limit |

### exit_separation

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `exit_separation.max` |  |  | Use | maximum distance between two exits on a floor, m; null = no limit |

### corridor

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `corridor.width` | yes |  | Use | minimum common corridor width, m |

### lift

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `lift.required` | yes |  | Building | boolean: lift mandatory |
| `lift.min` |  | 1 | Building | minimum number of lifts when required |
| `lift.units_per_lift` |  |  | Constant | flats served per lift (null = not regulated) |
| `lift.area_per_lift` |  |  | Constant | commercial floor area served per lift, m2 (null = not regulated) |

### fire_lift

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `fire_lift.required` |  | false | Building | boolean: fire lift required |
| `fire_lift.area_per_lift` |  |  | Constant | floor area per fire lift, m2 (null = one fire lift) |

### refuge

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `refuge.required` |  | false | Building | boolean: refuge areas required |
| `refuge.from_height` |  | 24.0 | Constant | height of the first refuge floor: the first floor at or above this level, m |
| `refuge.every_floors` |  | 7 | Constant | interval of refuge floors, in floors |
| `refuge.every_height` |  |  | Constant | interval of refuge floors in metres (first floor at or above each further level); overrides every_floors |
| `refuge.area_fraction` |  | 0.04 | Constant | refuge area as fraction of floor area |
| `refuge.area` |  |  | Building | minimum refuge area per refuge floor, m2 (may use floor_area); null = area_fraction x floor area |

### fire_check

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `fire_check.from_height` |  |  | Constant | a whole empty fire-check floor at the first floor at or above this level, m; null = none |
| `fire_check.every_height` |  |  | Constant | further fire-check floors every this many metres, m |

### parking

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `parking.unit` |  | 0.0 | Flat (parking) | car spaces per flat as a function of its area A (summed into sum_unit) |
| `parking.residential` | yes |  | Parking totals | total residential car spaces (use sum_unit, A_total, units ...) |
| `parking.commercial` | yes |  | Commercial | commercial car spaces as a function of A_com |
| `parking.ecs_area_basement` |  | 30.0 | Constant | area per car in basements incl. circulation, m2 |
| `parking.ecs_area_stilt` |  | 25.0 | Constant | area per car on stilt floor incl. circulation, m2 |

### inclusionary

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `inclusionary.fraction` |  | 0.0 | Site | floor area of small (EWS/LIG) flats required, as a fraction of the permissible FAR area; 0 = none |
| `inclusionary.extra_far` |  | false | Constant | true if the inclusionary floor area is granted over and above the permissible FAR |
| `inclusionary.unit_area_min` |  |  | Constant | minimum carpet area of an inclusionary flat, m2 |
| `inclusionary.unit_area_max` |  |  | Constant | maximum carpet area of an inclusionary flat, m2 |

### green

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `green.fraction` |  | 0.0 | Site | minimum landscaped / recreational open space as fraction of plot |

### basement

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `basement.setback` |  |  | Basement | basement distance from plot boundary, m (null if within_open_spaces) |
| `basement.setback_front` |  |  | Basement | basement distance from the road-side boundary, m (null = basement.setback) |
| `basement.within_open_spaces` |  | false | Constant | true if basement may not extend into the building's open spaces |
| `basement.max_levels` |  | 2 | Constant | maximum basement levels |

### rooms

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `rooms.habitable_area` |  |  | Flat | minimum area of the main habitable room, m2 (null = not regulated) |
| `rooms.habitable_width` |  |  | Flat | minimum width of the main habitable room, m |
| `rooms.habitable2_area` |  |  | Flat | minimum area of other habitable rooms, m2 |
| `rooms.habitable2_width` |  |  | Flat | minimum width of other habitable rooms, m |
| `rooms.kitchen_area` |  |  | Flat | minimum kitchen area, m2 |
| `rooms.kitchen_width` |  |  | Flat | minimum kitchen width, m |
| `rooms.bath_area` |  |  | Flat | minimum combined bath+WC area, m2 |
| `rooms.bath_width` |  |  | Flat | minimum combined bath+WC width, m |
| `rooms.max_depth_from_window` |  |  | Flat | max depth of a habitable room from its window, m |
| `rooms.min_clear_height` | yes |  | Constant | minimum clear floor-to-ceiling height of habitable rooms, m |

### exempt

| Key | Req. | Default | Scope | Meaning |
|---|---|---|---|---|
| `exempt.stairs` |  | false | Constant | stairs and landings excluded from FAR |
| `exempt.lifts` |  | false | Constant | lift shafts excluded from FAR |
| `exempt.lift_lobby_max` |  | 0.0 | Constant | lift lobby area per floor excluded from FAR, m2 |
| `exempt.balcony_max_depth` |  | 0.0 | Constant | balconies up to this depth excluded from FAR, m |
| `exempt.refuge` |  | false | Constant | refuge areas excluded from FAR |
| `exempt.stilt_parking` |  | true | Constant | stilt parking excluded from FAR |
| `exempt.fire_check` |  | false | Constant | fire-check floors excluded from FAR |

## Custom rules

When a bylaw says something the quantities above cannot, write it as a custom rule over values measured on
the finished design. Example:

```json
{"id": "density", "scope": "site", "when": "use == 'residential'",
  "require": "units * 4.5 <= 300 * plot_area / 4046.86",
  "label": "Density <= 300 persons per acre", "clause": "Rule 12(3)"}
```

`require` must be a true/false expression that uses at least one variable. The solver applies it while
generating where it can, and otherwise excludes any scheme that breaks it; every custom rule is re-checked on the
final drawings.

Custom rules (any condition the fixed quantities cannot state): {"id", "scope": site|tower|pair|unit, "require": expression, "when": optional expression, "label", "clause"}. Variables by scope (plus road, plot_area, plot_width, plot_depth, use, juris, opt_<option>):

- tower: H (height, m); n (floors above parking); P (parking floor height at the bottom, m); use (residential | commercial | mixed); floor_area (gross area of one floor, m2); units_floor (flats per floor); flats (flats in the tower); res_floors (floors with flats); com_floors (commercial floors); lifts (lifts); stairs (staircases); flight (stair flight width, m); corridor (corridor width, m); length (longer side, m); width (shorter side, m); footprint_area (m2); balconies (every flat has a balcony); inclusive (tower of inclusionary (EWS/LIG) flats); fire_check_floors (count); refuge_floors (count); dist_front (distance to the road edge(s), m); dist_rear (distance to rear edge(s), m); dist_side (distance to side edges, m); dist_side_max (larger of the two side distances, m); dist_nearest (distance to the nearest other building, m); Hmax (tallest building on plot, m)

- pair: Ha (taller height, m); Hb (lower height, m); dist (distance between the two, m); La (taller building's longer side, m); Lb (lower building's longer side, m)

- unit: A (carpet area, m2); utype ('1RK' '1BHK' '2BHK' ...); beds (bedrooms); rooms (rooms (excl. balcony)); toilets (count); hab_min (smallest habitable room, m2); hab_max (largest habitable room, m2); kitchen_area (m2); balcony_area (m2); balcony_depth (m); width (flat frontage, m); depth (flat depth, m); inclusive (inclusionary flat)

- site: Hmax (tallest, m); Hmin (lowest, m); n_towers (buildings); far_area (FAR area, m2); far_res (m2); far_com (m2); far_incl (inclusionary FAR area, m2); far (FAR achieved); coverage (ground coverage fraction); footprint_area (m2); green_area (m2); green_fraction (of plot); green_largest (largest contiguous green piece, m2); green_largest_width (short side of the largest piece's bounding rectangle, m); hardscape_area (m2); units (flats); units_<type> (flats of a type, e.g. units_2BHK); units_incl (inclusionary flats); carpet_total (m2); ecs_required (car spaces); ecs_provided (car spaces); basement_levels (count); basement_area (m2 per level); basement_dist (basement distance to the plot boundary, m)

## Checking your file

```bash
python tests/run_examples.py WB      # loads the set, plans a scheme and re-checks every rule
```

Or open the app, choose **Rules from → A rule set I saved (.json)**, upload the file and press Generate.
