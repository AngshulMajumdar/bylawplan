"""Every sample rule set in planner/examples must load complete, evaluate, and give at least one scheme that passes
the independent check, with the app's default site and the example's road width.
Run: python tests/run_examples.py [CODE ...]      (no codes = all)"""
import json
import os
import sys
import tempfile
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from planner.brief import Brief  # noqa: E402
from planner.pipeline import PlanningError, run  # noqa: E402
from planner.rules import check_values, load_rules, missing_fields  # noqa: E402

EX = os.path.join(ROOT, "planner", "examples")
want = set(a.upper() for a in sys.argv[1:])
fails = []
for e in json.load(open(os.path.join(EX, "index.json"))):
    if want and e["code"] not in want:
        continue
    rs = load_rules(os.path.join(EX, e["file"]))
    t0 = time.time()
    bad = check_values(rs) + [f"missing {m}" for m in missing_fields(rs)]
    if bad:
        fails.append(f"{e['code']}: {bad}")
        print(f"FAIL {e['code']}: {bad}")
        continue
    try:
        res = run(Brief(road_widths=[e["road"]], num_options=1, jurisdiction=(rs.jurisdictions[0] if rs.jurisdictions else ""),
                        **e.get("brief", {})),
                  rs, tempfile.mkdtemp(), render=False)
        r = res[0]
        ok = r["released"] and all(row["status"] == "PASS" for row in r["rows"])
        m = r["model"]
        far = next((row["required"] + " / " + row["provided"] for row in r["rows"] if row["check"].startswith("FAR")), "")
        print(f"{'PASS' if ok else 'FAIL'} {e['code']:3s} {len(m['towers'])} bldg, "
              f"G+{max(len(t['floors']) for t in m['towers']) - 1}, {sum(len(t['floors']) for t in m['towers'])} floors, "
              f"{len(r['rows'])} checks, FAR {far}  ({time.time() - t0:.0f} s)  {e['title'][:60]}")
        if not ok:
            fails.append(f"{e['code']}: " + "; ".join(row["check"] for row in r["rows"] if row["status"] != "PASS"))
    except PlanningError as ex:
        fails.append(f"{e['code']}: NO SCHEME: {str(ex)[:300]}")
        print(f"FAIL {e['code']}: NO SCHEME: {str(ex)[:300]}")
print("\nALL EXAMPLES PASS" if not fails else f"\n{len(fails)} FAILED:\n" + "\n".join(fails))
sys.exit(1 if fails else 0)
