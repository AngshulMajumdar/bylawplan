"""End-to-end: brief + rules -> plates -> massing options -> models -> check -> outputs."""
from __future__ import annotations

import json
import os
import shutil
import time
from typing import Callable, Dict, List, Optional

from .brief import Brief
from .checker import check
from .massing import Massing
from .model import assemble
from .plate import Plate, inclusionary_library, library
from .rules import RuleSet, check_values, missing_fields
from .site import Site


class PlanningError(RuntimeError):
    pass


def metrics(model: dict, plates: Dict[str, Plate], rs: RuleSet, rows: List[dict]) -> dict:
    A = model["site"]["area"]
    units: Dict[str, int] = {}
    carpet = 0.0
    for t in model["towers"]:
        p = plates[t["plate"]]
        for fl in t["floors"]:
            if fl["use"] == "residential":
                for k, u in enumerate(p.units):
                    if fl["refuge"] and k == t["refuge_unit"]:
                        continue
                    units[u.module.utype] = units.get(u.module.utype, 0) + 1
                    carpet += u.module.carpet
    far_row = next(r for r in rows if r["check"].startswith("FAR"))
    return {
        "towers": len(model["towers"]),
        "heights": [t["H"] for t in model["towers"]],
        "floors": [f"{'S+' if t['stilt'] else 'G+'}{len([f for f in t['floors'] if f['use'] != 'stilt']) - (0 if t['stilt'] else 1)}"
                   for t in model["towers"]],
        "units": units, "units_total": sum(units.values()), "carpet_m2": round(carpet, 1),
        "far": far_row["provided"], "coverage": next(r for r in rows if r["check"] == "Ground coverage")["provided"],
        "green": next(r for r in rows if r["check"].startswith("Green"))["provided"],
        "basements": model["basement"]["levels"],
        "checks_pass": sum(r["status"] == "PASS" for r in rows), "checks_total": len(rows),
    }


def run(brief: Brief, rs: RuleSet, outdir: str, progress: Optional[Callable[[str], None]] = None,
        render: bool = True) -> List[dict]:
    miss = missing_fields(rs)
    if miss:
        raise PlanningError("Rule set incomplete, fill: " + ", ".join(miss))
    bad = check_values(rs)
    if bad:
        raise PlanningError("Rules that do not evaluate: " + "; ".join(bad))
    if rs.jurisdictions and brief.jurisdiction not in rs.jurisdictions:
        raise PlanningError("This rule set distinguishes jurisdictions / zones; choose one of: " + ", ".join(rs.jurisdictions))
    say = progress or (lambda s: None)
    t0 = time.time()
    site = Site(brief)
    say("Generating unit layouts and floor plates …")
    from .massing import site_env
    env0 = site_env(site, brief, rs)
    P = brief.floor_height_res if (brief.stilt_parking and brief.building_type == "residential") else 0.0
    hmax, H = 0.0, 3.0
    while H <= 250:
        e = rs.building_env(env0, H=H, P=P, n=int(H // 3), floor_area=600.0)
        try:
            if rs.height_ok(e):
                hmax = H
        except Exception:
            pass
        H += 1.5
    if brief.max_floors_pref:
        hmax = min(hmax, P + brief.max_floors_pref * max(brief.floor_height_res, brief.floor_height_com))
    lib = library(brief, rs, say, hmax=min(hmax, 120.0), env0=env0)
    if not lib:
        raise PlanningError("No floor plate satisfies the fire travel-distance / stair rules with these units.")
    fr_incl = max(float(rs.q("inclusionary.fraction", rs.env(env0, Hmax=h_, total_floor_area=0.0, n_buildings=1)) or 0.0)
                  for h_ in (15.0, 30.0, 60.0, max(hmax, 15.0)))
    if fr_incl > 0 and brief.building_type == "residential":
        say("Inclusionary (EWS/LIG) flats required — generating small-flat plates …")
        lib += inclusionary_library(brief, rs, env0, say, hmax=min(hmax, 120.0))
    from . import custom as C
    unit_rules = [r for r in C.rules_of(rs) if r.scope == "unit"]
    if unit_rules:  # flats that break a custom flat rule are never offered
        def plate_ok(p):
            return all(C.holds(r, C.unit_vars(u.module, env0))[1] for r in unit_rules for u in p.units)
        kept = [p for p in lib if plate_ok(p)]
        if not kept:
            raise PlanningError("No flat layout satisfies the custom flat rule(s): " +
                                ", ".join(r.label or r.id for r in unit_rules))
        lib = kept
    plates = {p.pid: p for p in lib}
    M = Massing(site, rs, brief, lib)
    if not M.ns:
        raise PlanningError("No building height is possible: setbacks leave no buildable area or the height "
                            "limit allows no floor (check height.max and setbacks for this plot and road).")
    checked: Dict[int, tuple] = {}
    last_fail: List[str] = []

    def accept(sol):  # re-check every rule (incl. custom rules) on the assembled model
        model = assemble(site, rs, brief, plates, sol, "candidate")
        rows = check(model, plates, rs)
        bad = [f"{r['scope']}: {r['check']}" for r in rows if r["status"] != "PASS"]
        if bad:
            last_fail[:] = bad
            # compiled linear rules that the drawn model misses by some amount: tighten them by that amount
            sv = C.site_vars(model, plates, env0, model["agg"])
            for r, (coefs, c0, op) in M.c_site_lin:
                g = c0 + sum(c * float(sv[v]) for v, c in coefs.items())
                if (op == "<=" and g > 1e-9) or (op == ">=" and g < -1e-9):
                    M.lin_margin[r.id] += abs(g) * 1.1 + 1e-3
            return False
        checked[id(sol)] = (model, rows)
        return True
    space = None
    if brief.explore:
        from . import explore as X

        def assemble_check(sol):
            model = assemble(site, rs, brief, plates, sol, "candidate")
            return model, check(model, plates, rs)
        cands = X.explore(M, brief, accept, checked, assemble_check, max(brief.num_candidates, brief.num_options),
                          brief.explore_time, say)
        for i, c in enumerate(cands):
            c["id"] = f"S{i + 1}"
            c["crit"] = X.criteria(c["model"], plates, c["rows"], brief)
        X.pareto(cands)
        reps = X.representatives(cands, brief.num_options)
        for r in reps:
            r["rep"] = True
        sols = [r["sol"] for r in reps]
        space = {"candidates": cands, "plates": plates, "site": site, "rs": rs, "brief": brief}
    else:
        sols = M.solve(brief.num_options, brief.time_per_option, say, accept=accept)
    if not sols and M.rejected:
        raise PlanningError(f"{M.rejected} schemes were generated but each broke a rule checked on the model "
                            f"(last: {'; '.join(last_fail[:4])}). Rules verified after solving are met by search, "
                            "which can miss a scheme that exists; relax the rule or add time.")
    if not sols:
        say("Infeasible — diagnosing …")
        core = M.diagnose()
        raise PlanningError("No compliant scheme exists for this plot under these rules. Conflicting rule "
                            "families (unsat core): " + (", ".join(core) or "not isolated within time limit"))
    os.makedirs(outdir, exist_ok=True)
    results = []
    for i, sol in enumerate(sols):
        name = f"Option {chr(65 + i)}"
        say(f"Assembling and checking {name} …")
        model, rows = checked.get(id(sol)) or (None, None)
        if model is None:
            model = assemble(site, rs, brief, plates, sol, name)
            rows = check(model, plates, rs)
        model["name"] = name
        met = metrics(model, plates, rs, rows)
        odir = os.path.join(outdir, f"option_{chr(97 + i)}")
        os.makedirs(odir, exist_ok=True)
        with open(os.path.join(odir, "model.json"), "w") as fh:
            json.dump(model, fh, indent=1, default=float)
        with open(os.path.join(odir, "compliance.json"), "w") as fh:
            json.dump(rows, fh, indent=1)
        if space is not None:
            c = next(c for c in space["candidates"] if c["sol"] is sol)
            c["option"] = name
            model["name"] = f"{name} ({c['id']})"
        res = {"name": name, "model": model, "rows": rows, "metrics": met, "dir": odir,
               "plates": {t["plate"]: plates[t["plate"]] for t in model["towers"]},
               "released": all(r["status"] == "PASS" for r in rows)}
        if render:
            from .render import render_option
            say(f"Drawing {name} …")
            res["files"] = render_option(model, plates, rs, rows, met, odir)
        results.append(res)
    if space is not None:
        from . import explore as X
        sdir = os.path.join(outdir, "design_space")
        os.makedirs(sdir, exist_ok=True)
        for c in space["candidates"]:
            fl = "/".join(f"{'S' if t['stilt'] else 'G'}+{len(t['floors']) - 1}" for t in c["model"]["towers"])
            c["thumb"] = X.thumbnail(c["model"], os.path.join(sdir, f"{c['id']}.png"),
                                     f"{c['id']}{' · ' + c['option'] if c.get('option') else ''}  {fl}"
                                     f"{'  ★' if c['pareto'] else ''}")
        space["plot"] = X.tradeoff_plot(space["candidates"], [c for c in space["candidates"] if c.get("rep")],
                                        os.path.join(sdir, "tradeoffs.png"))
        for r in results:
            r["space"] = space
    say(f"Done in {time.time() - t0:.0f} s.")
    return results


def render_candidate(space: dict, cid: str, outdir: str, progress=None) -> dict:
    """Full drawings and 3D for any explored scheme (not only the representatives)."""
    c = next(c for c in space["candidates"] if c["id"] == cid)
    plates, rs = space["plates"], space["rs"]
    model, rows = c["model"], c["rows"]
    model["name"] = f"Scheme {cid}"
    met = metrics(model, plates, rs, rows)
    odir = os.path.join(outdir, f"scheme_{cid.lower()}")
    os.makedirs(odir, exist_ok=True)
    with open(os.path.join(odir, "model.json"), "w") as fh:
        json.dump(model, fh, indent=1, default=float)
    from .render import render_option
    if progress:
        progress(f"Drawing scheme {cid} …")
    files = render_option(model, plates, rs, rows, met, odir)
    return {"name": f"Scheme {cid}", "model": model, "rows": rows, "metrics": met, "dir": odir, "files": files,
            "plates": {t["plate"]: plates[t["plate"]] for t in model["towers"]},
            "released": all(r["status"] == "PASS" for r in rows)}
