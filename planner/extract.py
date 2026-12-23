"""Bylaw PDF(s) -> RuleSet in the rule language (rules.py / values.py).

Pages relevant to each family of quantities are retrieved by keyword score and the LLM
writes rule values (number / expression / table / cases) with clause references and a
verbatim quote. Values not found stay absent and are flagged; nothing is invented."""
from __future__ import annotations

import json
import re
from typing import Callable, Dict, List, Optional

from pypdf import PdfReader

from . import llm
from .rules import QUANT, Option, Ref, RuleSet, check_values, vocabulary_text

FAMILIES: Dict[str, dict] = {
    "setbacks": {"keys": ["setback.front", "setback.rear", "setback.side"],
                 "kw": ["setback", "open space", "marginal distance", "margin", "front", "rear", "side", "height of building"]},
    "height": {"keys": ["height.max", "high_rise"],
               "kw": ["height", "maximum height", "road width", "high rise", "special building", "times the width"]},
    "far": {"keys": ["far", "far.gross_multiplier"],
            "kw": ["floor area ratio", "f.a.r", "floor space index", "fsi", "premium", "tdr", "ancillary"]},
    "coverage": {"keys": ["coverage"], "kw": ["ground coverage", "plot coverage", "covered area", "coverage"]},
    "separation": {"keys": ["separation", "separation.own_open_spaces"],
                   "kw": ["distance between", "two buildings", "between blocks", "joint open space", "spacing"]},
    "fire": {"keys": ["fire_tender_path", "stairs.count", "stairs.width", "stairs.on_external_face", "stairs.riser_max",
                      "stairs.tread_min", "travel.max", "travel.from", "dead_end.max", "exit_separation.max",
                      "corridor.width", "fire_lift.required", "refuge.required", "refuge.from_height",
                      "refuge.every_floors", "refuge.area_fraction"],
             "kw": ["staircase", "stairway", "travel distance", "exit", "fire", "refuge", "corridor", "dead end", "riser", "tread"]},
    "lifts": {"keys": ["lift.required", "lift.min", "lift.units_per_lift", "lift.area_per_lift"], "kw": ["lift", "elevator"]},
    "parking": {"keys": ["parking.unit", "parking.residential", "parking.commercial", "parking.ecs_area_basement",
                         "parking.ecs_area_stilt"],
                "kw": ["parking", "car space", "e.c.s", "ecs", "tenement", "dwelling unit", "visitor"]},
    "rooms": {"keys": ["rooms.habitable_area", "rooms.habitable_width", "rooms.habitable2_area", "rooms.habitable2_width",
                       "rooms.kitchen_area", "rooms.kitchen_width", "rooms.bath_area", "rooms.bath_width",
                       "rooms.max_depth_from_window", "rooms.min_clear_height"],
              "kw": ["habitable room", "kitchen", "bath", "water closet", "minimum size", "height of room", "lighting"]},
    "exemptions": {"keys": ["exempt.stairs", "exempt.lifts", "exempt.lift_lobby_max", "exempt.balcony_max_depth",
                            "exempt.refuge", "exempt.stilt_parking"],
                   "kw": ["shall not be counted", "exempt", "excluded", "not be included", "free of fsi", "free of far", "balcony"]},
    "open_space": {"keys": ["green.fraction"], "kw": ["recreational open space", "osr", "green", "landscape", "tree cover", "park"]},
    "basement": {"keys": ["basement.setback", "basement.within_open_spaces", "basement.max_levels"], "kw": ["basement", "cellar"]},
}

GRAMMAR = """A rule VALUE is one of:
- a number, e.g. 3.5; true/false for yes/no rules; null if the bylaw sets no limit
- an expression string over the listed variables, e.g. "max(6, H/5)", "1.5*(road+front)",
  "0.5 if A <= 100 else A/100", "min(20, 7 + ceil(max(0, H-30)/6))". Functions: min, max, abs, ceil,
  floor, round, clamp(x,lo,hi), step(x, [[upto, value], ...], default), slab(total, [[upto, per], ...]),
  interp(x, [[x0,y0], ...]); strings in single quotes, e.g. use == 'residential'; inf for no limit.
- a table: {"table": {"by": "road", "rows": [[lo, hi, value], ...], "bounds": "(]"}}  rows read
  lo < x <= hi for "(]" or lo <= x < hi for "[)"; null lo/hi = unbounded; a row value may be any VALUE.
- cases: {"cases": [{"if": "<expression>", "value": VALUE}, ...], "else": VALUE}
Use the bylaw's own breakpoints and boundary wording ("above X up to Y" = "(]"; "X and above but below Y" = "[)").
Different rules for residential / commercial / mixed use -> cases on use. Rules that differ by jurisdiction
(city, authority class) -> cases on juris with the bylaw's names. Optional paid extras (premium FSI, TDR)
-> declare an option and use opt_<name> (true/false) in the expression."""

SYSTEM = ("You convert building bylaws into machine-readable rules. Use ONLY the supplied text. Never invent a "
          "value: omit a quantity the text does not regulate. Convert units to metres and square metres "
          "(1 ft = 0.3048 m). For each quantity you set, give the clause/rule number and a verbatim quote of at most "
          "200 characters. Reply with one JSON object and nothing else.")


_SHIFT_RUN = re.compile(r"[\x03-\x08\x0b-\x1f\x21-\x5d]{4,}")


def repair_text(t: str) -> str:
    """Undo a PDF font-encoding fault where glyphs are shifted by 29 code points
    ('1RUPDOO\\\x033HUPLVVLEOH' -> 'Normally Permissible'). A run is decoded only if it contains the
    shifted space (\x03) or looks like a shifted capitalised word (digit/symbol then >= 5 capitals)."""
    def fix(m):
        seg = m.group(0)
        shifted = "\x03" in seg or (len(seg) >= 6 and re.fullmatch(r"[\x21-\x40][A-Z\\\[\]]{5,}", seg))
        if not shifted:
            return seg
        return "".join(chr(ord(c) + 29) if ord(c) + 29 <= 126 else c for c in seg)
    return _SHIFT_RUN.sub(fix, t)


def pdf_pages(path: str) -> List[str]:
    reader = PdfReader(path)
    return [repair_text(p.extract_text() or "") for p in reader.pages]


def _score(page: str, kws: List[str]) -> int:
    low = page.lower()
    return sum(low.count(k) for k in kws)


def _select(pages: List[str], kws: List[str], budget: int = 26000) -> str:
    ranked = sorted(range(len(pages)), key=lambda i: -_score(pages[i], kws))
    out, used = [], 0
    for i in ranked:
        if _score(pages[i], kws) == 0:
            break
        t = re.sub(r"[ \t]+", " ", pages[i]).strip()
        if used + len(t) > budget:
            continue
        out.append((i, t))
        used += len(t)
    out.sort()
    return "\n\n".join(f"[page {i + 1}]\n{t}" for i, t in out)


def _vocab(keys: List[str]) -> str:
    full = vocabulary_text().splitlines()
    return "\n".join(l for l in full if any(l.startswith(f"- {k}:") or l.startswith(f"- {k} (") for k in keys))


_JSON_LIT = re.compile(r"\b(null|true|false)\b")


def _fix_expr(e: str) -> str:
    """JSON literals written inside an expression -> the evaluator's names (outside quoted strings)."""
    parts = e.split("'")
    for i in range(0, len(parts), 2):
        parts[i] = _JSON_LIT.sub(lambda m: {"null": "None", "true": "True", "false": "False"}[m.group(1)], parts[i])
    return "'".join(parts)


def normalize(v):
    """Repair common shape slips in LLM-written rule values without changing their meaning:
    {"cases": [..., {"else": X}]} -> "else": X; {"if": c, "then": X} -> "value"; JSON literals in expressions;
    numeric strings -> numbers."""
    if isinstance(v, str):
        t = v.strip()
        try:
            return float(t) if re.fullmatch(r"-?\d+(\.\d+)?", t) else _fix_expr(t)
        except Exception:
            return t
    if isinstance(v, list):
        return [normalize(x) for x in v]
    if not isinstance(v, dict):
        return v
    if "cases" in v and isinstance(v["cases"], list):
        cases, els, has_else = [], v.get("else"), "else" in v
        for c in v["cases"]:
            if isinstance(c, dict) and "if" not in c and "else" in c:
                els, has_else = c["else"], True
                continue
            if isinstance(c, dict) and c.get("if") in (None, "", "else", "otherwise", "True", True) and "value" in c:
                els, has_else = c["value"], True
                continue
            if isinstance(c, dict):
                c = dict(c)
                if "value" not in c and "then" in c:
                    c["value"] = c.pop("then")
                c = {"if": normalize(c.get("if")), "value": normalize(c.get("value"))}
            cases.append(c)
        out = {"cases": cases}
        if has_else:
            out["else"] = normalize(els)
        return out
    if "table" in v and isinstance(v["table"], dict):
        t = dict(v["table"])
        t["rows"] = [[normalize(x) for x in row] if isinstance(row, list) else row for row in t.get("rows") or []]
        return {"table": t}
    return {k: normalize(x) for k, x in v.items()}


def _errors_for(rules: dict, keys, options, custom=None) -> Dict[str, str]:
    """Rule -> error message, for the given quantities (and custom rules) only."""
    rs = RuleSet(name="probe", rules={k: rules[k] for k in keys if k in rules}, options=list(options),
                 custom=list(custom or []))
    out = {}
    for e in check_values(rs):
        m = re.match(r"custom rule ([^:]+):", e)
        key = ("custom:" + m.group(1)) if m else next((k for k in sorted(keys, key=len, reverse=True)
                                                        if e.startswith(k)), "?")
        out.setdefault(key, e)
    return out


def _repair(kind: str, payload: dict, errors: Dict[str, str], extra: str) -> dict:
    user = (f"{GRAMMAR}\n\n{extra}\n\nThese {kind} do not evaluate in the rule language:\n"
            + "\n".join(f"- {k}: {e}" for k, e in errors.items())
            + f"\n\nCURRENT JSON:\n{json.dumps(payload)}\n\nReturn the same JSON object with only those entries "
              "corrected (same keys and meaning; drop an entry if it cannot be stated in the language).")
    return llm.parse_json(llm.complete(SYSTEM, user, max_tokens=4000))


def extract(pdf_paths: List[str], context: str = "", progress: Optional[Callable[[str], None]] = None) -> RuleSet:
    pages: List[str] = []
    for p in pdf_paths:
        pages += pdf_pages(p)
    if sum(len(p) for p in pages) < 200:
        raise ValueError("PDF has no extractable text (scanned?). Upload a text PDF or OCR it first.")
    rules: dict = {}
    refs: Dict[str, Ref] = {}
    options: Dict[str, Option] = {}
    for fam, spec in FAMILIES.items():
        if progress:
            progress(f"Extracting {fam} …")
        text = _select(pages, spec["kw"])
        if not text:
            continue
        user = (f"CONTEXT: {context or 'group housing / commercial buildings'}\n\n{GRAMMAR}\n\n"
                f"QUANTITIES TO FILL (only these):\n{_vocab(spec['keys'])}\n\n"
                'RETURN: {"rules": {"<quantity>": VALUE, ...}, "options": [{"name": "...", "label": "...", '
                '"default": true}], "refs": {"<quantity>": {"clause": "...", "quote": "..."}}}\n\n'
                f"BYLAW TEXT:\n{text}")
        out, err = None, None
        for _try in range(2):  # a truncated or malformed reply is asked for once more
            try:
                out = llm.parse_json(llm.complete(SYSTEM, user, max_tokens=6000))
                break
            except llm.LLMUnavailable:
                raise
            except Exception as e:
                err = e
        if out is None:
            for k in spec["keys"]:
                refs[k] = Ref(clause="", quote=f"extraction failed: {err}", source="extracted")
            continue
        for o in out.get("options") or []:
            try:
                options[o["name"]] = Option(**o)
            except Exception:
                pass
        got_refs = out.get("refs") or {}
        # null with no clause quoted = "the text does not say": leave the quantity to its default / missing
        got = {k: normalize(v) for k, v in (out.get("rules") or {}).items()
               if k in spec["keys"] and not (v is None and not (got_refs.get(k) or {}).get("quote"))}
        errs = _errors_for(got, got, options.values())
        if errs:  # one repair round with the evaluator's messages, then drop what still fails
            try:
                fixed = _repair("rules", {"rules": {k: got[k] for k in errs if k in got}}, errs,
                                f"QUANTITIES:\n{_vocab(list(errs))}")
                for k, v in (fixed.get("rules") or {}).items():
                    if k in errs:
                        got[k] = normalize(v)
            except llm.LLMUnavailable:
                raise
            except Exception:
                pass
            dropped = _errors_for(got, got, options.values())
            for k in dropped:
                got.pop(k, None)
        else:
            dropped = {}
        rules.update(got)
        for k, r in (out.get("refs") or {}).items():
            if isinstance(r, dict):
                refs[k] = Ref(clause=str(r.get("clause", "")), quote=str(r.get("quote", ""))[:300], source="extracted")
        for k, e in dropped.items():
            clause = refs[k].clause if k in refs else ""
            refs[k] = Ref(clause=clause, quote=f"not usable as extracted ({e[:160]}); set it by hand", source="extracted")
    # last pass: regulations the fixed quantities cannot state -> custom rules over measured quantities
    custom: List[dict] = []
    text = _select(pages, ["density", "dwelling units per", "persons per", "length of", "open space", "tot lot",
                           "play", "distance", "shall not exceed", "at least", "minimum", "maximum", "not less than"])
    if text:
        if progress:
            progress("Extracting other regulations as custom rules …")
        from .custom import vocabulary_text as cvocab
        user = (f"CONTEXT: {context or 'group housing / commercial buildings'}\n\nALREADY CAPTURED: "
                f"{', '.join(sorted(rules)) or 'nothing'}\n\n{GRAMMAR}\n\n{cvocab()}\n\n"
                "Write every OTHER numeric planning or building regulation in the text that constrains the design "
                "of the buildings, flats or site and is not already captured, as a custom rule. Skip fees, "
                "procedures and anything not checkable on drawings. Never restate an ALREADY CAPTURED quantity. "
                "'require' is the condition a compliant design meets (e.g. \"green_largest >= 500\"); the "
                "situation in which it applies goes in 'when' (e.g. \"H > 15\").\n"
                'RETURN: {"custom": [{"id": "...", "scope": "site|tower|pair|unit", "require": "...", '
                '"when": null, "label": "...", "clause": "...", "quote": "..."}]}\n\n'
                f"BYLAW TEXT:\n{text}")
        try:
            out = llm.parse_json(llm.complete(SYSTEM, user, max_tokens=6000))
            for c in out.get("custom") or []:
                if isinstance(c, dict) and c.get("id") and c.get("require") and c.get("scope"):
                    c = {k: c.get(k) for k in ("id", "scope", "require", "when", "label", "clause")}
                    c["label"], c["clause"] = str(c.get("label") or ""), str(c.get("clause") or "")
                    c["scope"] = str(c["scope"]).strip().lower()
                    c["require"] = normalize(str(c["require"]))
                    c["when"] = normalize(str(c["when"])) if c.get("when") not in (None, "", "null") else None
                    c["id"] = re.sub(r"\W+", "_", str(c["id"]))
                    custom.append(c)
            # a custom rule citing a clause already turned into a fixed quantity restates it (often wrongly,
            # e.g. "H > 14.5" from the lift clause): the quantity stays, the restatement is dropped
            def _cl(x):
                return re.sub(r"[^a-z0-9()]", "", str(x or "").lower().replace("rule", "r").replace("clause", ""))
            used = {_cl(r.clause) for k, r in refs.items() if k in rules and r.clause}
            used.discard("")
            custom = [c for c in custom if _cl(c.get("clause")) not in used]
            errs = _errors_for({}, [], options.values(), custom)
            if errs:
                try:
                    bad = [c for c in custom if "custom:" + c["id"] in errs]
                    fixed = _repair("custom rules", {"custom": bad}, errs, cvocab())
                    by_id = {c.get("id"): c for c in fixed.get("custom") or [] if isinstance(c, dict)}
                    for c in custom:
                        f = by_id.get(c["id"])
                        if f and f.get("require"):
                            c["require"] = normalize(str(f["require"]))
                            c["when"] = normalize(str(f["when"])) if f.get("when") not in (None, "", "null") else None
                except llm.LLMUnavailable:
                    raise
                except Exception:
                    pass
                still = _errors_for({}, [], options.values(), custom)
                dropped = [c for c in custom if "custom:" + c["id"] in still]
                custom = [c for c in custom if "custom:" + c["id"] not in still]
                for c in dropped:
                    refs["custom:" + c["id"]] = Ref(clause=str(c.get("clause") or ""), quote=(
                        f"dropped: {c.get('label') or c['require']} — {still['custom:' + c['id']][:140]}"),
                        source="extracted")
        except llm.LLMUnavailable:
            raise
        except Exception:
            pass
    rs = RuleSet(name="Extracted rule set", authority=context, options=list(options.values()), rules=rules, refs=refs,
                 custom=custom)
    return rs


_VAR = {"H": "height", "road": "road width", "plot_area": "plot area", "Hmax": "tallest building",
        "units": "flats", "n": "floors"}


def pretty(v) -> str:
    """Rule value in plain words, for the review table (the JSON stays editable below it)."""
    if v is None:
        return "no value (not permitted)"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (int, float)):
        return f"{v:g}"
    if isinstance(v, str):
        return "no limit" if v.strip() == "inf" else v.replace("==", "=").replace(" and ", " & ")
    if isinstance(v, dict) and "table" in v:
        t = v["table"]; by = _VAR.get(t.get("by"), t.get("by"))
        b = t.get("bounds", "[)")
        parts = []
        for row in t.get("rows") or []:
            lo, hi, val = (row + [None, None, None])[:3]
            if lo is None:
                rng = f"{'≤' if b[1] == ']' else '<'} {hi:g}" if hi is not None else "any"
            elif hi is None:
                rng = f"{'>' if b[0] == '(' else '≥'} {lo:g}"
            else:
                rng = f"{lo:g}–{hi:g}"
            parts.append(f"{rng}: {pretty(val)}")
        return f"by {by}: " + "; ".join(parts)
    if isinstance(v, dict) and "cases" in v:
        parts = [f"if {pretty(c.get('if'))} → {pretty(c.get('value'))}" for c in v["cases"] if isinstance(c, dict)]
        if "else" in v:
            parts.append(f"otherwise → {pretty(v['else'])}")
        return " | ".join(parts)
    return json.dumps(v)


def rules_table(rs: RuleSet) -> List[List[str]]:
    """Review table: quantity, value, clause, quote, source."""
    rows = []
    for c in rs.custom:
        rows.append([f"custom:{c.get('id')} ({c.get('scope')})", str(c.get("require")) +
                     (f"  when {c.get('when')}" if c.get("when") else ""), c.get("clause") or "", c.get("label") or "",
                     "custom"])
    for k, r in rs.refs.items():
        if k.startswith("custom:") and r.quote.startswith("dropped:"):
            rows.append([k + " (dropped)", r.quote[9:], r.clause, "not added: rewrite as a custom rule by hand", "extracted"])
    for k, (sc, req, d, desc) in QUANT.items():
        r = rs.refs.get(k) or rs.refs.get(k.split(".")[0])
        if k in rs.rules:
            val = pretty(rs.rules[k])[:600]
            src = r.source if r else "edited"
        else:
            val = ("MISSING (required)" if req else f"(default) {json.dumps(d)}")
            src = "missing" if req else "default"
        rows.append([k, val, r.clause if r else "", r.quote if r else "", src])
    errs = check_values(rs)
    for e in errs:
        rows.append(["ERROR", e, "", "", ""])
    return rows
