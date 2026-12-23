"""Design-space exploration.

The bylaws and a vague brief do not determine a building: the feasible set F = {x : C(x)} of compliant
schemes is large. Instead of one optimum, BylawPlan samples F, keeps only schemes that pass the full
independent check, and shows the trade-offs.

Sampling (a design of experiments over the brief's free choices, each solve a CP-SAT optimum under a focus):
  * the brief as given;
  * every feasible number of buildings k (sum a_i = k);
  * each density preference (max yield / balanced / low density) — the vague part of the brief;
  * height bands: tallest building capped at 50 % and 75 % of the unconstrained optimum, and held above
    125 %, the classic "taller and freer ground vs lower and more coverage" trade-off;
  * then free samples until the budget is used.
Every solve must differ from all earlier schemes by at least d (= 6) in the design signature (which slots
are used, plate per slot, floor count per slot, position bins), so each sample is a new design, not a
re-labelling.

Criteria (all from the assembled, checked model):
  yield      saleable carpet area, m2                 (maximise)
  open       open ground = 1 - footprint / plot        (maximise)
  height     tallest building, m                       (minimise)
  basements  basement levels                           (minimise)
  mix        unit-mix deviation sum_t |share_t - target_t|   (minimise)
A scheme is Pareto-optimal if no other compliant scheme is at least as good on every criterion and
better on one. Representatives: farthest-point sampling in the normalised criteria space, Pareto
schemes first, starting from the highest yield, so the options shown span the trade-offs."""
from __future__ import annotations

import math
import re
from typing import Callable, Dict, List, Optional

from shapely.geometry import Polygon
from shapely.ops import unary_union

CRITERIA = [("yield", "Saleable carpet (m²)", +1), ("open", "Open ground", +1), ("height", "Tallest (m)", -1),
            ("basements", "Basements", -1), ("mix", "Unit-mix deviation", -1)]


def plan(M, brief) -> List[dict]:
    """Ordered focuses to try (the first few define the space; the rest are free samples)."""
    out = [{"tag": "brief as given"}]
    for k in range(1, M.N + 1):
        out.append({"n_towers": k, "tag": f"{k} building{'s' if k > 1 else ''}"})
    for d in ("max_yield", "balanced", "low_density"):
        if d != brief.density:
            out.append({"density": d, "tag": d.replace("_", " ")})
    return out


def criteria(model: dict, plates, rows, brief) -> Dict[str, float]:
    A = model["site"]["area"]
    carpet, units = 0.0, {}
    for t in model["towers"]:
        p = plates[t["plate"]]
        for fl in t["floors"]:
            if fl["use"] == "residential":
                for k, u in enumerate(p.units):
                    if fl["refuge"] and k == t["refuge_unit"]:
                        continue
                    carpet += u.module.carpet
                    units[u.module.utype] = units.get(u.module.utype, 0) + 1
            elif fl["use"] == "commercial":
                carpet += p.metrics.get("far_com", 0.0)
    fp = unary_union([Polygon(t["footprint"]) for t in model["towers"]]).area if model["towers"] else 0.0
    tot = sum(v for k, v in units.items() if k != "1RK") or 1
    mix = sum(abs(units.get(t, 0) / tot - w) for t, w in (brief.unit_mix or {}).items() if t != "1RK") if units else 0.0
    far_row = next((r for r in rows if r["check"].startswith("FAR")), None)
    mfar = re.search(r"FAR ([\d.]+)\)", far_row["provided"]) if far_row else None
    return {"yield": round(carpet, 1), "open": round(1 - fp / A, 4), "height": max((t["H"] for t in model["towers"]), default=0.0),
            "basements": model["basement"]["levels"], "mix": round(mix, 4),
            "far": float(mfar.group(1)) if mfar else None, "towers": len(model["towers"]),
            "units": sum(units.values()), "units_by_type": units}


def pareto(cands: List[dict]) -> None:
    for a in cands:
        a["pareto"] = not any(
            all(s * b["crit"][k] >= s * a["crit"][k] - 1e-9 for k, _, s in CRITERIA) and
            any(s * b["crit"][k] > s * a["crit"][k] + 1e-9 for k, _, s in CRITERIA) for b in cands if b is not a)


def representatives(cands: List[dict], K: int) -> List[dict]:
    if not cands:
        return []
    lo = {k: min(c["crit"][k] for c in cands) for k, _, _ in CRITERIA}
    hi = {k: max(c["crit"][k] for c in cands) for k, _, _ in CRITERIA}

    wt = {"yield": 1.0, "open": 1.0, "height": 1.0, "basements": 0.4, "mix": 0.4}  # secondary criteria count less

    def vec(c):
        return [wt[k] * (c["crit"][k] - lo[k]) / ((hi[k] - lo[k]) or 1.0) for k, _, _ in CRITERIA] + \
            [0.15 * c["crit"]["towers"]]

    def dist(a, b):
        return math.sqrt(sum((x - y) ** 2 for x, y in zip(vec(a), vec(b))))
    # efficient set: Pareto-optimal and within 20 % of the best yield (a 1-building scheme with a third of the
    # permissible area is Pareto-optimal on open ground but not a serious option); the rest fill up if needed
    ymax = max(c["crit"]["yield"] for c in cands)
    for c in cands:
        c["efficient"] = c["pareto"] and c["crit"]["yield"] >= 0.8 * ymax
    pool = sorted(cands, key=lambda c: (not c["efficient"], not c["pareto"], -c["crit"]["yield"]))
    chosen = [pool[0]]
    while len(chosen) < min(K, len(pool)):
        rest = [c for c in pool if c not in chosen]
        # Pareto schemes first, then the farthest from those already chosen
        best = max(rest, key=lambda c: (c["efficient"], c["pareto"], min(dist(c, q) for q in chosen)))
        chosen.append(best)
    return chosen


def explore(M, brief, accept, checked: dict, assemble_check, budget: int, time_limit: float,
            say: Callable[[str], None]) -> List[dict]:
    """Returns compliant candidates: {sol, model, rows, crit, focus, tag}. Schemes that repeat another's form
    (same number of buildings, same floor counts, same basements; only positions differ) are not kept."""
    cands, seen = [], set()

    def take(sol, tag):
        form = (len(sol["towers"]), tuple(sorted(t["floors"] for t in sol["towers"])), sol["basements"])
        if form in seen:
            return None
        seen.add(form)
        model, rows = checked.get(id(sol)) or assemble_check(sol)
        c = {"sol": sol, "model": model, "rows": rows, "focus": sol.get("focus", {}), "tag": tag}
        cands.append(c)
        return c

    def attempt(focus, tag, ham=6):
        if len(cands) >= budget:
            return None
        say(f"Exploring the design space: {tag} ({len(cands)} schemes so far) …")
        sol = M.explore_solve(focus, time_limit, accept, min_ham=ham)
        return take(sol, tag) if sol else None

    # 1. the brief as given, then every number of buildings
    attempt({}, "brief as given")
    per_k = {}
    for k in range(1, M.N + 1):
        c = attempt({"n_towers": k}, f"{k} building{'s' if k > 1 else ''}")
        if c:
            per_k[k] = c
    # 2. the vague part of the brief: density preference
    for d in ("max_yield", "balanced", "low_density"):
        if d != brief.density:
            attempt({"density": d}, d.replace("_", " "))
    # 3. height bands for each feasible number of buildings, best-yield typologies first
    order = sorted(per_k, key=lambda k: -sum(t["floors"] for t in per_k[k]["sol"]["towers"]))
    for k in order:
        fmax = max(t["floors"] for t in per_k[k]["sol"]["towers"])
        lo, hi = int(round(0.6 * fmax)), int(round(1.35 * fmax))
        if M.nmin <= lo < fmax:
            attempt({"n_towers": k, "max_floors": lo}, f"{k} bldg, tallest <= {lo} floors")
        if fmax < hi <= M.nmax:
            attempt({"n_towers": k, "min_floors": hi}, f"{k} bldg, tallest >= {hi} floors")
    # 4. further variants under the brief's own preferences, required to differ more
    misses = 0
    while len(cands) < budget and misses < 3:
        if not attempt({}, "variant", ham=10):
            misses += 1
    return cands


# ---------------------------------------------------------------------------- pictures
def thumbnail(model: dict, path: str, label: str):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Polygon as MP
    fig, ax = plt.subplots(figsize=(3.2, 2.6), dpi=110)
    plot = model["site"]["plot"]
    ax.add_patch(MP(plot, closed=True, fc="#eef0ea", ec="#c0392b", lw=1.0, ls="--"))
    for g in model.get("green", []):
        ax.add_patch(MP(g, closed=True, fc="#b9d3a2", ec="none"))
    hmax = max((t["H"] for t in model["towers"]), default=1.0)
    cmap = plt.get_cmap("viridis_r")
    for t in model["towers"]:
        ax.add_patch(MP(t["footprint"], closed=True, fc=cmap(0.15 + 0.75 * t["H"] / max(60.0, hmax)), ec="#222", lw=0.8))
        cx = sum(p[0] for p in t["footprint"][:-1]) / (len(t["footprint"]) - 1)
        cy = sum(p[1] for p in t["footprint"][:-1]) / (len(t["footprint"]) - 1)
        nfl = len(t["floors"]) - 1
        ax.text(cx, cy, f"{'S' if t['stilt'] else 'G'}+{nfl}", ha="center", va="center", fontsize=7, color="white",
                fontweight="bold")
    xs, ys = [p[0] for p in plot], [p[1] for p in plot]
    ax.set_xlim(min(xs) - 3, max(xs) + 3)
    ax.set_ylim(min(ys) - 3, max(ys) + 3)
    ax.set_aspect("equal")
    ax.axis("off")
    ax.set_title(label, fontsize=8)
    fig.tight_layout(pad=0.2)
    fig.savefig(path)
    plt.close(fig)
    return path


def tradeoff_plot(cands: List[dict], reps: List[dict], path: str):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axs = plt.subplots(1, 2, figsize=(11, 4.4), dpi=110)
    cols = {1: "#4e79a7", 2: "#f28e2b", 3: "#59a14f", 4: "#e15759", 5: "#76b7b2", 6: "#edc948", 7: "#b07aa1", 8: "#9c755f"}
    pairs = (("height", "yield", "Tallest building (m)", "Saleable carpet (m²)"),
             ("open", "yield", "Open ground (share of plot)", "Saleable carpet (m²)"))
    for ax, (kx, ky, lx, ly) in zip(axs, pairs):
        for c in cands:
            n = c["crit"]["towers"]
            ax.scatter(c["crit"][kx], c["crit"][ky], s=70 if c["pareto"] else 34, c=cols.get(n, "#888"),
                       edgecolors="#111" if c["pareto"] else "none", linewidths=1.2, zorder=3)
            ax.annotate(c["id"], (c["crit"][kx], c["crit"][ky]), textcoords="offset points", xytext=(4, 4), fontsize=7)
        for r in reps:
            ax.scatter(r["crit"][kx], r["crit"][ky], s=240, facecolors="none", edgecolors="#c0392b", linewidths=1.6, zorder=4)
        ax.set_xlabel(lx)
        ax.set_ylabel(ly)
        ax.grid(alpha=0.3)
    hs = [plt.Line2D([], [], marker="o", ls="", color=cols[n], label=f"{n} building{'s' if n > 1 else ''}")
          for n in sorted({c["crit"]["towers"] for c in cands})]
    hs += [plt.Line2D([], [], marker="o", ls="", mfc="#ccc", mec="#111", label="Pareto-optimal"),
           plt.Line2D([], [], marker="o", ls="", mfc="none", mec="#c0392b", ms=11, label="drawn as an option")]
    fig.legend(handles=hs, loc="lower center", ncol=min(6, len(hs)), fontsize=8, frameon=False)
    fig.suptitle(f"Design space: {len(cands)} compliant schemes", fontsize=11)
    fig.tight_layout(rect=(0, 0.11, 1, 0.95))
    fig.savefig(path)
    plt.close(fig)
    return path
