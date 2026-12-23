# Contributing

The most useful contributions are to the rule sets: correcting a value, applying an amendment, replacing a
value filled from the model bye-laws with the state's own figure, or adding a city or development authority.
None of these need code.

## Correct or update a rule set

1. Open the state's file in `planner/examples/` (for example `kl_kerala.json`).
2. Change the value. Keep the format: a number, a formula, a table or cases (see [docs/RULES.md](docs/RULES.md)).
3. Update its entry in `refs` with the clause number, a short verbatim quote and `"source": "extracted"`.
4. If the value used to be a model bye-law default, remove that note from `authority`.
5. Run `python tests/run_examples.py KL` and check that it passes.
6. Open a pull request. Say which notification or amendment you used and link to it.

## Add a jurisdiction

1. Copy the nearest existing file and rename it `<code>_<place>.json` (for example `mh_pune_pmrda.json`).
2. Fill the required quantities (marked in docs/RULES.md); the rest fall back to defaults.
3. Add an entry to `planner/examples/index.json` with a typical road width.
4. Run `python tests/run_examples.py <CODE>`.

If the bylaw has a rule the 67 quantities cannot state, write it as a custom rule. If many states need the same
kind of rule, open an issue: that is how the vocabulary grows.

## Code changes

Keep jurisdiction-specific numbers out of the code. Run `python tests/run_examples.py` (all sets) before opening a
pull request; for changes to the solver or checker, also run `python tests/run_e2e.py`.

## Not wanted

Rule sets presented as official, or results presented as approved drawings.
