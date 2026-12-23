# BylawPlan

**Indian building bylaws in, compliant apartment designs out.**

![BylawPlan](docs/media/cover.png)

Give BylawPlan a state's building bylaws and a loose brief ("group housing, mostly 2BHK, 24 m road"). It returns
designs that pass every rule: site plan, floor and flat plans, four elevations, a section, a layered DXF and PDF
drawing set, a 3D model you can turn around, and a clause-by-clause compliance report. The problem has many right
answers, so it explores them and shows the best trade-offs.

**[Try the app on Hugging Face](https://huggingface.co/spaces/Angshul/bylawplan)** ·
**[Live demo: a 3D model and drawing set](https://angshulmajumdar.github.io/bylawplan/)** ·
**[Write a rule set](docs/RULES.md)**

<img src="docs/media/rise_and_orbit.gif" width="300" align="right" alt="A generated Delhi scheme rising floor by floor and turning in 3D">

- **28 states and 8 union territories** ship as rule sets, one JSON file each.
- **No rule is in the code.** Bylaws are data over a fixed vocabulary of 67 quantities (setbacks, FAR, height,
  separation, fire stairs and travel distance, lifts, refuge floors, parking, room sizes, basements, inclusionary
  flats ...). A new state or an amendment is a new file.
- **Designs are solved, not drawn by an AI.** Massing, floor plates and flat layouts are constraint problems
  (OR-Tools CP-SAT). Every scheme is then re-checked rule by rule from the final geometry by an independent checker
  (Shapely); only schemes that pass everything are released.
- **Many valid answers.** The app explores every number of buildings and height band, marks the Pareto-optimal
  schemes (yield, open ground, height, basements, unit mix) and draws a spread of them in full.
- **Reading a bylaw PDF is optional.** An LLM can extract a rule set from an uploaded PDF, with clause references
  and quotes; anything it gets wrong is caught by validation and shown as "set by hand".

<br clear="right">

## Quick start

```bash
git clone https://github.com/AngshulMajumdar/bylawplan.git
cd bylawplan
pip install -r requirements.txt gradio
python app.py                     # opens at http://127.0.0.1:7860
```

The app opens with West Bengal loaded. Pick any state under **Rules from → A state's rules**, set the plot and
road, and press **Generate**. No API key is needed for the built-in rule sets.

To extract rules from your own bylaw PDF, set one of:

- `HF_TOKEN`: a Hugging Face token with the "Make calls to Inference Providers" permission (model via `LLM_MODEL`,
  default Llama-3.3-70B-Instruct), or
- `ANTHROPIC_API_KEY` (model via `ANTHROPIC_MODEL`).

From Python, without the UI:

```python
from planner.brief import Brief
from planner.pipeline import run
from planner.rules import load_rules

rules = load_rules("planner/examples/dl_delhi.json")
schemes = run(Brief(road_widths=[24.0], num_options=2), rules, "out/")
best = schemes[0]
print(best["released"], len(best["model"]["towers"]), "buildings,", len(best["rows"]), "checks")
```

## Rule sets

[`planner/examples/`](planner/examples/) holds one file per state and union territory, listed in
[`index.json`](planner/examples/index.json). Each file names its source and its clauses. A file looks like this:

```json
"setback.front": {"table": {"by": "H", "rows": [[null, 14.5, 1.5], [14.5, 24, 5.0], [24, null, 8.0]]}},
"far": "2.5 + (0.5 if opt_premium else 0)",
"height.max": "1.5 * (road + front)"
```

Values are numbers, formulas, tables or cases over named variables (building height `H`, road width `road`,
`plot_area`, `use` ...). Anything the vocabulary cannot state can be written as a custom rule over quantities measured
on the design. The full reference is in **[docs/RULES.md](docs/RULES.md)**.

> **Not for permit submission.** The rule sets are a research encoding of public sources, not the notified text.
> Where a source did not give a quantity, it is filled from the Model Building Bye-Laws 2016 or NBC 2016, and the
> file's `authority` says so (for example Arunachal Pradesh, Nagaland, Ladakh, Lakshadweep and DNH&DD bulk norms).
> Check a rule set against the current notification before relying on a result. Output is a feasibility scheme to be
> developed and certified by a registered architect.

Corrections and new jurisdictions are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).

## How it works

1. **Rules.** Load a rule set, or extract one from a bylaw PDF. Values are validated; a required quantity with no
   value in a case means "not permitted" there.
2. **Massing (CP-SAT).** Towers, floor plate, position, rotation, floors and basements under every site rule:
   setbacks by height, FAR, coverage, height limits, separation, green and parking.
3. **Floor plates.** Cluster blocks around a core, with stair count, widths and travel distance satisfied by
   construction.
4. **Flats (CP-SAT).** Rooms tile each flat under room minima, light, ventilation and circulation.
5. **Independent check.** Every rule is recomputed from the final geometry, with geodesic travel distances.
6. **Outputs.** Plans, elevations, section and 3D all come from one building model, so they agree: DXF (R2018,
   AIA/NCS layers, A1 layouts), vector PDF, GLB, and a self-contained three.js viewer with view cube, sections,
   floor peeling, measuring and an AutoCAD-style command line.

[DESIGN.md](DESIGN.md) has the full formulation.

## Tests

```bash
python tests/run_examples.py          # every state/UT rule set: plan a scheme, re-check every rule
python tests/run_examples.py KL UP    # just these
python tests/run_e2e.py               # five hand-encoded fixtures across road widths (slow)
python tests/run_holdout3.py          # 13 states read after the code was frozen
python tests/run_explore.py           # design-space exploration
```

The held-out tests check the central claim: new bylaws were encoded as data only, with the engine frozen, and then
scored.

## Repository

```
app.py                 Gradio app (also the Hugging Face Space)
planner/               engine: rules, values, extraction, massing, plates, flats, checker, CAD, 3D
planner/examples/      36 rule sets + index.json
planner/static/        3D viewer (three.js r170, bundled with its licence)
tests/                 regression and held-out tests, fixtures
docs/                  rule-set reference, GitHub Pages demo
```

## Limits

Rectilinear towers (cluster block with a central core); mixed use means commercial lower floors in each tower;
scanned PDFs need OCR before extraction.

## Licence

Code: [MIT](LICENSE). Rule sets in `planner/examples/` and `tests/fixtures/`: [CC BY 4.0](DATA_LICENSE.md).
three.js is MIT, see `planner/static/THREE_LICENSE.txt`.

Built by Angshul Majumdar. The code was written by Claude (Anthropic) under his direction, with domain guidance
from a town planner.
