"""BylawPlan — bylaws + vague choices -> compliant plans, elevations, sections, 3D.
Gradio app for Hugging Face Spaces."""
from __future__ import annotations

import json
import re
import os
import shutil
import tempfile
import traceback
import zipfile

import gradio as gr
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from planner import llm
from planner.brief import Brief, UNIT_TYPES, DEFAULT_AREAS, interpret
from planner.extract import extract, rules_table
from planner.pipeline import PlanningError, render_candidate, run
from planner.rules import RuleSet, check_values, missing_fields, value_gaps, vocabulary_text

HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------- rules tab
def _rules_view(rs: RuleSet):
    miss = missing_fields(rs)
    bad = check_values(rs)
    msg = "**Complete.** Review values and clause references before generating." if not (miss or bad) else ""
    if miss:
        msg += "**Missing (required):** " + ", ".join(f"`{m}`" for m in miss)
    if bad:
        msg += "\n\n**Rules that do not evaluate:** " + "; ".join(bad)
    gaps = value_gaps(rs)
    if gaps:
        msg += "\n\nℹ️ Not defined for every case (designs there are treated as not permitted; fill in if the " \
               "bylaw does allow them): " + "; ".join(gaps)
    flagged = sorted({k for k, r in rs.refs.items() if r.source not in ("extracted", "edited")})
    if flagged:
        msg += "\n\n⚠️ Not taken from the bylaw text (default / assumption): " + ", ".join(flagged)
    opts = [o.label for o in rs.options]
    sel = [o.label for o in rs.options if o.default]
    if rs.jurisdictions:
        msg += "\n\nThis rule set distinguishes jurisdictions / zones: choose one in tab 2."
    jur = gr.update(choices=list(rs.jurisdictions), value=(rs.jurisdictions[0] if rs.jurisdictions else ""))
    return (json.dumps(rs.model_dump(), indent=1), rules_table(rs), msg,
            gr.update(choices=opts, value=sel, visible=bool(opts)), jur)


def do_extract(files, context, progress=gr.Progress()):
    if not files:
        raise gr.Error("Upload at least one bylaw PDF.")
    if not llm.provider():
        raise gr.Error("No LLM key configured. Add HF_TOKEN (or ANTHROPIC_API_KEY) as a Space secret.")
    paths = [f if isinstance(f, str) else f.name for f in files]
    try:
        rs = extract(paths, context, progress=lambda s: progress(0.5, desc=s))
    except Exception as e:
        raise gr.Error(f"Extraction failed: {e}")
    return _rules_view(rs)


def do_load_json(f):
    if not f:
        raise gr.Error("Choose a rule-set .json file.")
    with open(f if isinstance(f, str) else f.name) as fh:
        try:
            rs = RuleSet(**json.load(fh))
        except Exception as e:
            raise gr.Error(f"Not a valid rule set: {e}")
    return _rules_view(rs)


EX_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "planner", "examples")
try:
    with open(os.path.join(EX_DIR, "index.json")) as _fh:
        EXAMPLES = json.load(_fh)
except Exception:
    EXAMPLES = []
EX_BY_TITLE = {e["title"]: e for e in EXAMPLES}
PLACES = {"AN": "Andaman & Nicobar Islands", "AP": "Andhra Pradesh", "AR": "Arunachal Pradesh", "AS": "Assam",
          "BR": "Bihar", "CG": "Chhattisgarh", "CH": "Chandigarh", "DD": "Dadra & Nagar Haveli and Daman & Diu",
          "DL": "Delhi", "GA": "Goa", "GJ": "Gujarat", "HP": "Himachal Pradesh", "HR": "Haryana", "JH": "Jharkhand",
          "JK": "Jammu & Kashmir", "KA": "Karnataka", "KL": "Kerala", "LA": "Ladakh", "LD": "Lakshadweep",
          "MH": "Maharashtra", "ML": "Meghalaya", "MN": "Manipur", "MP": "Madhya Pradesh", "MZ": "Mizoram",
          "NL": "Nagaland", "OD": "Odisha", "PB": "Punjab", "PY": "Puducherry", "RJ": "Rajasthan", "SK": "Sikkim",
          "TN": "Tamil Nadu", "TR": "Tripura", "TS": "Telangana", "UK": "Uttarakhand", "UP": "Uttar Pradesh",
          "WB": "West Bengal"}


def _ex_label(e):
    place = PLACES.get(e.get("code", ""), e.get("code", ""))
    ut = " (UT)" if e.get("kind") == "Union Territory" else ""
    t = e["title"]
    if t.startswith(place):
        return place + ut + t[len(place):]
    return f"{place}{ut} — {t}"


EX_CHOICES = [(_ex_label(e), e["title"]) for e in
              sorted(EXAMPLES, key=lambda e: (e.get("kind") == "Union Territory", PLACES.get(e.get("code"), "")))]


def do_load_example(title):
    e = EX_BY_TITLE.get(title)
    if not e:
        raise gr.Error("Pick a state rule set first.")
    with open(os.path.join(EX_DIR, e["file"])) as fh:
        rs = RuleSet(**json.load(fh))
    road = e.get("road", 24.0)
    b = e.get("brief") or {}
    mix, areas = b.get("unit_mix"), b.get("unit_areas") or {}
    mix_up = [gr.update(value=round(mix.get(u, 0) * 100)) if mix else gr.update() for u in UNIT_TYPES]
    area_up = [gr.update(value=areas[u]) if u in areas else gr.update() for u in UNIT_TYPES]
    return (*_rules_view(rs), gr.update(value=f"{road:g}"), *mix_up, *area_up)


SRC_STATE, SRC_PDF, SRC_JSON = "A state's rules (no upload)", "My bylaw PDF", "A rule set I saved (.json)"
DEFAULT_EX = EXAMPLES[0]["title"] if EXAMPLES else None
def _llm_name():
    p = llm.provider()
    if p == "anthropic":
        return f"Claude ({os.environ.get('ANTHROPIC_MODEL', 'claude-sonnet-5-5')})"
    if p == "hf":
        return os.environ.get("LLM_MODEL", "meta-llama/Llama-3.3-70B-Instruct").split("/")[-1] + " via Hugging Face"
    return os.environ.get("LLM_MODEL", "gpt-4o")


LLM_NOTE = (f"Reading PDFs with **{_llm_name()}**. Every rule comes with its clause and quote for review."
            if llm.provider() else "⚠️ PDF reading is not set up on this Space (no `HF_TOKEN` or "
            "`ANTHROPIC_API_KEY` secret). Use a state's rules or a saved rule set instead.")


def on_source(choice, title):
    vis = [gr.update(visible=choice == c) for c in (SRC_STATE, SRC_PDF, SRC_JSON)]
    if choice == SRC_STATE and title:
        return (*vis, *do_load_example(title))
    return (*vis, *([gr.update()] * 14))


def rules_file(js):
    try:
        rs = RuleSet(**json.loads(js))
    except Exception:
        return gr.update(value=None)
    name = re.sub(r"[^A-Za-z0-9]+", "_", rs.name).strip("_")[:60] or "rule_set"
    path = os.path.join(tempfile.mkdtemp(), f"{name}.json")
    with open(path, "w") as fh:
        fh.write(js)
    return gr.update(value=path)


def do_validate(js):
    try:
        rs = RuleSet(**json.loads(js))
    except Exception as e:
        raise gr.Error(f"Rule JSON invalid: {e}")
    return _rules_view(rs)


def do_blank():
    return _rules_view(RuleSet(name="New rule set"))


# ---------------------------------------------------------------- brief tab
def _parse_pts(txt):
    pts = []
    for part in txt.replace("\n", ";").split(";"):
        part = part.strip()
        if part:
            x, y = part.split(",")
            pts.append([float(x), float(y)])
    if len(pts) < 3:
        raise gr.Error("Polygon needs at least 3 points: 'x,y; x,y; …' in metres.")
    return pts


def build_brief(btype, shape, pw, pd, poly, road_edges, road_widths, north, m1, m2, m3, m4, a1, a2, a3, a4,
                density, towers, floors, cfl, stilt, fhr, fhc, style, orient, juris, nopt, tpo, expl=True, ncand=16,
                etime=8, opts_sel=None, rules_js=None) -> Brief:
    plot = [[0, 0], [pw, 0], [pw, pd], [0, pd]] if shape == "Rectangle" else _parse_pts(poly)
    edges = [int(x) for x in str(road_edges).replace(" ", "").split(",") if x != ""]
    widths = [float(x) for x in str(road_widths).replace(" ", "").split(",") if x != ""]
    if len(widths) != len(edges):
        raise gr.Error("Give one road width per road edge.")
    mix = {u: v / 100 for u, v in zip(UNIT_TYPES, (m1, m2, m3, m4)) if v > 0}
    if btype != "commercial" and not mix:
        raise gr.Error("Unit mix is empty.")
    s = sum(mix.values()) or 1
    return Brief(building_type=btype, plot=plot, road_edges=edges, road_widths=widths, north_deg=north,
                 unit_mix={k: v / s for k, v in mix.items()} if mix else {"2BHK": 1.0},
                 unit_areas=dict(zip(UNIT_TYPES, (a1, a2, a3, a4))),
                 towers_pref=int(towers) or None, max_floors_pref=int(floors) or None, density=density,
                 commercial_floors=int(cfl), stilt_parking=stilt, floor_height_res=fhr, floor_height_com=fhc,
                 style=style, orient_ns=orient, jurisdiction=juris or "", options=_opts(rules_js, opts_sel),
                 num_options=int(nopt), time_per_option=float(tpo), explore=bool(expl),
                 num_candidates=int(ncand), explore_time=float(etime))


def _opts(rules_js, sel):
    if not rules_js:
        return {}
    try:
        rs = RuleSet(**json.loads(rules_js))
    except Exception:
        return {}
    sel = set(sel or [])
    return {o.name: (o.label in sel) for o in rs.options}


def plot_preview(shape, pw, pd, poly, road_edges, north):
    try:
        pts = [[0, 0], [pw, 0], [pw, pd], [0, pd]] if shape == "Rectangle" else _parse_pts(poly)
    except Exception:
        return None
    roads = {int(x) for x in str(road_edges).replace(" ", "").split(",") if x.strip().isdigit()}
    fig, ax = plt.subplots(figsize=(5, 4))
    n = len(pts)
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        ax.plot([a[0], b[0]], [a[1], b[1]], color="#c0392b" if i in roads else "#111", lw=3 if i in roads else 1.5)
        ax.text((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, f" {i}{' road' if i in roads else ''}", fontsize=9,
                color="#c0392b" if i in roads else "#333")
    import math
    cx = sum(p[0] for p in pts) / n
    cy = sum(p[1] for p in pts) / n
    L = 0.12 * max(max(p[0] for p in pts) - min(p[0] for p in pts), max(p[1] for p in pts) - min(p[1] for p in pts))
    ax.annotate("N", xy=(cx + L * math.cos(math.radians(north)), cy + L * math.sin(math.radians(north))),
                xytext=(cx, cy), arrowprops=dict(arrowstyle="->"), ha="center")
    ax.set_aspect("equal")
    ax.set_title("Plot — edge numbers (red = road)")
    fig.tight_layout()
    return fig


def do_interpret(text, *fields):
    b = build_brief(*fields)
    nb, how = interpret(text, b)
    m = [round(nb.unit_mix.get(u, 0) * 100) for u in UNIT_TYPES]
    return (nb.building_type, m[0], m[1], m[2], m[3], nb.density, nb.towers_pref or 0, nb.max_floors_pref or 0,
            nb.commercial_floors, nb.stilt_parking, nb.style, nb.orient_ns, how)


# ---------------------------------------------------------------- generate
def _zip_option(res) -> str:
    zp = os.path.join(os.path.dirname(res["dir"]), f"{res['name'].replace(' ', '_')}.zip")
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(os.listdir(res["dir"])):
            if not f.startswith("."):
                z.write(os.path.join(res["dir"], f), arcname=f"{res['name'].replace(' ', '_')}/{f}")
    return zp


def do_generate(js, opts_sel, *fields):
    try:
        rs = RuleSet(**json.loads(js))
    except Exception as e:
        raise gr.Error(f"Rule JSON invalid: {e}")
    brief = build_brief(*fields, opts_sel=opts_sel, rules_js=js)
    out = tempfile.mkdtemp(prefix="bylawplan_")
    log = []

    def say(s):
        log.append(s)

    blank = (None, None, None, gr.update(choices=[], value=None), None)
    yield ("Starting …", None, None, gr.update(choices=[], value=None), None) + blank
    import threading
    box = {}

    def work():
        try:
            box["res"] = run(brief, rs, out, say)
        except PlanningError as e:
            box["err"] = str(e)
        except Exception as e:
            box["err"] = f"{e.__class__.__name__}: {e}\n" + traceback.format_exc(limit=3)

    th = threading.Thread(target=work)
    th.start()
    while th.is_alive():
        th.join(1.5)
        yield ("\n".join(log[-12:]), None, None, gr.update(), None) + (gr.update(),) * 5
    if "err" in box:
        yield ("\n".join(log[-12:]) + "\n\n❌ " + box["err"], None, None, gr.update(choices=[], value=None), None) + blank
        return
    results = box["res"]
    for r in results:
        r["zip"] = _zip_option(r)
    rows = []
    for r in results:
        m = r["metrics"]
        rows.append([r["name"], "RELEASED" if r["released"] else "WITHHELD", m["towers"], ", ".join(m["floors"]),
                     m["units_total"], json.dumps(m["units"]), m["far"], m["coverage"], m["green"], m["basements"],
                     f"{m['checks_pass']}/{m['checks_total']}"])
    state = {r["name"]: {"png": r["files"]["png"], "glb": r["files"]["glb"], "rows": r["rows"], "zip": r["zip"],
                         "pdf": r["files"]["pdf"], "viewer": r["files"].get("viewer")} for r in results}
    names = [r["name"] for r in results]
    space = results[0].get("space") if results else None
    if space is None:
        yield ("\n".join(log[-12:]) + f"\n\n✅ {len(results)} option(s).", rows, state,
               gr.update(choices=names, value=names[0]), None) + blank
        return
    key = out
    SPACES[key] = dict(space, out=out)
    cands = space["candidates"]
    ds_rows = [[c["id"], c["tag"], c["crit"]["towers"],
                ", ".join(f"{'S' if t['stilt'] else 'G'}+{len(t['floors']) - 1}" for t in c["model"]["towers"]),
                round(c["crit"]["height"], 1), round(c["crit"]["yield"]), f"{100 * c['crit']['open']:.0f}%",
                c["crit"]["basements"], c["crit"]["units"], round(c["crit"]["mix"], 2), c["crit"]["far"],
                "★" if c["pareto"] else "", c.get("option", "")] for c in cands]
    gal = [(c["thumb"], f"{c['id']}{' · ' + c['option'] if c.get('option') else ''}") for c in cands]
    np_ = sum(c["pareto"] for c in cands)
    msg = (f"\n\n✅ {len(cands)} compliant schemes explored ({np_} Pareto-optimal); {len(results)} drawn in full "
           "as options. Pick any other scheme under 'Design space' to draw it.")
    yield ("\n".join(log[-12:]) + msg, rows, state, gr.update(choices=names, value=names[0]), None,
           space["plot"], gal, ds_rows, gr.update(choices=[c["id"] for c in cands if not c.get("option")], value=None), key)


SPACES: dict = {}


def do_draw(cid, key, state):
    if not cid or not key or key not in SPACES:
        raise gr.Error("Generate with design-space exploration first, then pick a scheme.")
    sp = SPACES[key]
    name = f"Scheme {cid}"
    state = dict(state or {})
    if name not in state:
        r = render_candidate(sp, cid, sp["out"])
        r["zip"] = _zip_option(r)
        state[name] = {"png": r["files"]["png"], "glb": r["files"]["glb"], "rows": r["rows"], "zip": r["zip"],
                       "pdf": r["files"]["pdf"], "viewer": r["files"].get("viewer")}
    return state, gr.update(choices=list(state), value=name)


def viewer_html(path) -> str:
    """The interactive CAD viewer (a self-contained page) in an iframe, plus a link to open it full screen."""
    if not path:
        return "<p>No 3D model.</p>"
    url = f"/gradio_api/file={path}"
    return (f'<div style="text-align:right;margin:0 0 4px"><a href="{url}" target="_blank" rel="noopener">'
            f'Open the 3D viewer in a new tab ↗</a></div>'
            f'<iframe src="{url}" style="width:100%;height:760px;border:1px solid #3a414c;border-radius:6px" '
            f'allow="fullscreen" allowfullscreen></iframe>')


def show_option(name, state):
    if not state or not name or name not in state:
        return None, None, None, None
    s = state[name]
    comp = [[r["status"], r["scope"], r["check"], r["required"], r["provided"], r["clause"]] for r in s["rows"]]
    comp.sort(key=lambda r: r[0] != "FAIL")
    gal = [(p, os.path.basename(p)[:-4].replace("_", " ")) for p in s["png"]]
    files = [s["zip"], s["pdf"]] + ([s["viewer"]] if s.get("viewer") else [])
    return gal, viewer_html(s.get("viewer")), comp, files


# ---------------------------------------------------------------- UI
with gr.Blocks(title="BylawPlan") as demo:
    gr.Markdown("# BylawPlan\nBylaws + design choices → compliant site plan, floor plans, unit plans, elevations, "
                "section and 3D for group housing, commercial and mixed-use projects. Layout is solved by "
                "constraint programming (CP-SAT); every scheme is re-checked rule-by-rule with clause references.")
    with gr.Tab("1 · Rules"):
        gr.Markdown("**Which bylaws should the design follow?** West Bengal's rules are loaded already, so you can go "
                    "straight to tabs 2 and 3. To use your own bylaws, choose *My bylaw PDF*.")
        src = gr.Radio([SRC_STATE, SRC_PDF, SRC_JSON], value=SRC_STATE, label="Rules from", show_label=True)
        with gr.Group(visible=True) as g_state:
            ex_dd = gr.Dropdown(EX_CHOICES, value=DEFAULT_EX, label=f"State or union territory ({len(EXAMPLES)})",
                                info="Sample rule sets read from public sources: check them against the current "
                                     "notified text before relying on a result.")
        with gr.Group(visible=False) as g_pdf:
            gr.Markdown(LLM_NOTE)
            pdfs = gr.File(label="Bylaw PDF(s): the rules plus any amendments", file_count="multiple",
                           file_types=[".pdf"])
            ctx = gr.Textbox(label="What these bylaws cover (optional)", lines=1,
                             placeholder="e.g. municipal areas of West Bengal, group housing")
            b_ext = gr.Button("Read rules from PDF", variant="primary")
        with gr.Group(visible=False) as g_json:
            jf = gr.File(label="Rule set saved from this app (.json)", file_types=[".json"])
        miss_md = gr.Markdown()
        tbl = gr.Dataframe(headers=["quantity", "value", "clause", "quote", "source"], wrap=True,
                           label="Rules in use (review)", interactive=False)
        dl_rules = gr.DownloadButton("Save this rule set (.json)", size="sm")
        with gr.Accordion("Edit rules by hand (JSON)", open=False):
            rjson = gr.Code(label="Rule set", language="json", lines=18)
            with gr.Row():
                b_val = gr.Button("Apply edits")
                b_new = gr.Button("Clear all rules", variant="stop")
        with gr.Accordion("Rule language and vocabulary", open=False):
            gr.Markdown("```\n" + __import__("planner.extract", fromlist=["GRAMMAR"]).GRAMMAR + "\n```\n\n" +
                        vocabulary_text())
    with gr.Tab("2 · Site & choices"):
        with gr.Row():
            with gr.Column():
                btype = gr.Radio(["residential", "commercial", "mixed"], value="residential", label="Building type")
                shape = gr.Radio(["Rectangle", "Polygon"], value="Rectangle", label="Plot shape")
                with gr.Row():
                    pw = gr.Number(120, label="Width (m)")
                    pd = gr.Number(90, label="Depth (m)")
                poly = gr.Textbox("0,0; 120,0; 120,90; 0,90", label="Polygon vertices x,y; … (m)")
                with gr.Row():
                    redges = gr.Textbox("0", label="Road edge numbers (comma)")
                    rwidths = gr.Textbox("24", label="Road widths m (comma)")
                north = gr.Slider(0, 359, 90, step=1, label="North direction (deg CCW from +x)")
                prev = gr.Plot(label="Plot preview")
            with gr.Column():
                gr.Markdown("**Unit mix (%)** and target carpet areas (m²)")
                with gr.Row():
                    m1 = gr.Slider(0, 100, 0, step=5, label="1BHK %")
                    m2 = gr.Slider(0, 100, 50, step=5, label="2BHK %")
                    m3 = gr.Slider(0, 100, 50, step=5, label="3BHK %")
                    m4 = gr.Slider(0, 100, 0, step=5, label="4BHK %")
                with gr.Row():
                    a1 = gr.Number(DEFAULT_AREAS["1BHK"], label="1BHK m²")
                    a2 = gr.Number(DEFAULT_AREAS["2BHK"], label="2BHK m²")
                    a3 = gr.Number(DEFAULT_AREAS["3BHK"], label="3BHK m²")
                    a4 = gr.Number(DEFAULT_AREAS["4BHK"], label="4BHK m²")
                density = gr.Radio(["max_yield", "balanced", "low_density"], value="max_yield", label="Density")
                with gr.Row():
                    towers = gr.Number(0, label="Preferred towers (0 = auto)", precision=0)
                    floors = gr.Number(0, label="Max floors (0 = auto)", precision=0)
                    cfl = gr.Number(2, label="Commercial floors (mixed)", precision=0)
                with gr.Row():
                    stilt = gr.Checkbox(True, label="Stilt parking (residential)")
                    orient = gr.Checkbox(True, label="Prefer N/S long facades")
                with gr.Row():
                    fhr = gr.Number(3.0, label="Floor height residential (m)")
                    fhc = gr.Number(3.9, label="Floor height commercial (m)")
                style = gr.Dropdown(["contemporary", "brick", "glass", "classic"], value="contemporary",
                                    label="Facade style")
                juris = gr.Dropdown(label="Jurisdiction / zone (as named in the rule set, e.g. 'Pune MC', 'R-Main')",
                                    choices=[], value="", allow_custom_value=True)
                opts = gr.CheckboxGroup(label="Rule-set options", choices=[], visible=False)
                vague = gr.Textbox(label="Vague choices (free text)", lines=3,
                                   placeholder="e.g. mostly 3BHK, not too tall, lots of greenery, shops below")
                b_int = gr.Button("Interpret free text")
                how = gr.Markdown()
    with gr.Tab("3 · Generate"):
        gr.Markdown("Bylaws and a vague brief leave many compliant designs. With exploration on, the app samples "
                    "the design space (every number of buildings, height bands, density preferences, further "
                    "variants), re-checks each scheme, marks the Pareto-optimal ones (no other scheme is better on "
                    "yield, open ground, height, basements and unit mix at once) and draws a spread of them in full.")
        with gr.Row():
            expl = gr.Checkbox(True, label="Explore the design space")
            ncand = gr.Slider(4, 40, 20, step=1, label="Schemes to generate")
            etime = gr.Slider(3, 30, 8, step=1, label="Solver time per scheme (s)")
        with gr.Row():
            nopt = gr.Slider(1, 6, 4, step=1, label="Options to draw in full")
            tpo = gr.Slider(5, 60, 20, step=5, label="Solver time per option without exploration (s)")
        b_gen = gr.Button("Generate compliant schemes", variant="primary")
        logbox = gr.Textbox(label="Progress", lines=8)
        summary = gr.Dataframe(headers=["option", "status", "towers", "floors", "units", "mix", "FAR", "coverage",
                                        "green", "basements", "checks"], wrap=True, label="Options")
        state = gr.State()
        ds_key = gr.State()
        with gr.Accordion("Design space", open=True):
            ds_plot = gr.Image(label="Trade-offs (★ Pareto-optimal, red ring = drawn as an option)", type="filepath")
            ds_gal = gr.Gallery(label="All compliant schemes (site massing, colour = height)", columns=4, height=420,
                                object_fit="contain")
            ds_tbl = gr.Dataframe(headers=["scheme", "how found", "buildings", "floors", "tallest m", "carpet m²",
                                           "open ground", "basements", "flats", "mix dev.", "FAR", "Pareto", "option"],
                                  wrap=True, label="Schemes")
            with gr.Row():
                ds_pick = gr.Dropdown(label="Draw another scheme in full", choices=[])
                b_draw = gr.Button("Draw this scheme")
        pick = gr.Dropdown(label="View option", choices=[])
        gal = gr.Gallery(label="Drawings", columns=2, height=640, object_fit="contain")
        gr.Markdown("**3D model** — orbit, pan, zoom, view cube, visual styles, layers, section cut, measure, "
                    "command line (type HELP).")
        m3d = gr.HTML()
        comp = gr.Dataframe(headers=["status", "scope", "check", "required", "provided", "clause"], wrap=True,
                            label="Compliance report (independent re-check)")
        dl = gr.File(label="Download (zip: PDF set, DXF, 3D viewer HTML, GLB, CSV, JSON)", file_count="multiple")

    fields = [btype, shape, pw, pd, poly, redges, rwidths, north, m1, m2, m3, m4, a1, a2, a3, a4, density, towers,
              floors, cfl, stilt, fhr, fhc, style, orient, juris, nopt, tpo, expl, ncand, etime]
    outs = [rjson, tbl, miss_md, opts, juris]
    b_ext.click(do_extract, [pdfs, ctx], outs)
    jf.upload(do_load_json, jf, outs)
    b_val.click(do_validate, rjson, outs)
    b_new.click(do_blank, None, outs)
    ex_outs = outs + [rwidths, m1, m2, m3, m4, a1, a2, a3, a4]
    ex_dd.change(do_load_example, ex_dd, ex_outs)
    src.change(on_source, [src, ex_dd], [g_state, g_pdf, g_json] + ex_outs)
    rjson.change(rules_file, rjson, dl_rules)
    for c in (shape, pw, pd, poly, redges, north):
        c.change(plot_preview, [shape, pw, pd, poly, redges, north], prev)
    b_int.click(do_interpret, [vague] + fields,
                [btype, m1, m2, m3, m4, density, towers, floors, cfl, stilt, style, orient, how])
    b_gen.click(do_generate, [rjson, opts] + fields,
                [logbox, summary, state, pick, dl, ds_plot, ds_gal, ds_tbl, ds_pick, ds_key])
    b_draw.click(do_draw, [ds_pick, ds_key, state], [state, pick])
    pick.change(show_option, [pick, state], [gal, m3d, comp, dl])
    if DEFAULT_EX:
        demo.load(do_load_example, ex_dd, ex_outs)
    else:
        demo.load(do_blank, None, outs)
    demo.load(plot_preview, [shape, pw, pd, poly, redges, north], prev)

if __name__ == "__main__":
    demo.queue(default_concurrency_limit=2).launch(server_name="0.0.0.0", allowed_paths=[tempfile.gettempdir()])
