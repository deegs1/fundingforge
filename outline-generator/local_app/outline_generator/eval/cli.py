"""outline-eval: replay saved snapshots through the pipeline and score them.

  outline-eval run [--test-set DIR] [--final] [--out DIR]   score every case, write eval_report.html
  outline-eval compare RUN_A.json RUN_B.json                show score changes between two runs
  outline-eval gold-from-docx OUTLINE.docx CASE_DIR         draft gold.json from a hand-corrected outline
  outline-eval reconcile CASE_DIR                           list disagreements between the draft gold and the snapshot

Case folder layout (test_set/<case_id>/):
  case.json          {"case_id", "funder_name", "opportunity_name", "form_kind", "portal", "source_type",
                      "held_out": false, "url", "pages": [{"page_id", "title", "file"}], "conditional": bool, "multi_page": bool}
  snapshots/*.html   answer-free page snapshots (portal and Google Forms cases)
  source.pdf | screenshots/*.png   (upload cases)
  raw_capture.json   used when Playwright is not installed
  outline.docx       Diego's corrected outline (source of the gold draft)
  gold.json          frozen answer key
"""
from __future__ import annotations

import argparse
import html
import json
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from ..config import load
from ..pipeline import process
from .. import uploads
from .gold import gold_from_docx, gold_from_record, load_gold
from .scorer import FormScore, score

PASS_BAR = {
    "overall": 0.97, "portal_form": 0.95, "upload_form": 0.90, "item_recall": 0.99, "invented_limits": 0,
    "pinpointed": 0.90, "unpinpointed_share": 0.01, "house_style": 1.0,
}
UPLOAD_TYPES = {"pdf_fillable", "pdf_flat", "screenshots"}


def build_raw(case_dir: Path, case: dict, api_key: Optional[str], model: str) -> dict:
    meta = {k: case.get(k) for k in ("funder_name", "funder_short_name", "opportunity_name", "form_kind", "account_holder_org")}
    meta["access_tier"] = case.get("access_tier", "private")
    st = case.get("source_type", "portal_dom")
    if st in ("pdf_fillable", "pdf_flat"):
        data = (case_dir / "source.pdf").read_bytes()
        return uploads.process_fillable_pdf(data, meta) if st == "pdf_fillable" else uploads.process_flat_pdf(data, meta, api_key, model)
    if st == "screenshots":
        imgs = [(p.name, p.read_bytes()) for p in sorted((case_dir / "screenshots").glob("*"))]
        return uploads.process_screenshots(imgs, meta, api_key, model)
    pages = [{"page_id": p["page_id"], "title": p.get("title"), "html": (case_dir / "snapshots" / p["file"]).read_text()} for p in case["pages"]]
    try:
        from ..replay import raw_capture_from_html

        defs = json.loads((case_dir / "definitions.json").read_text()) if (case_dir / "definitions.json").exists() else []
        raw = raw_capture_from_html(pages, meta, case.get("url"), defs)
        if case.get("parsed_definition"):
            raw["parsed_definition"] = case["parsed_definition"]
        return raw
    except ImportError:
        rc = case_dir / "raw_capture.json"
        if not rc.exists():
            raise SystemExit(f"{case_dir.name}: Playwright is not installed and there is no raw_capture.json")
        raw = json.loads(rc.read_text())
        raw["meta"] = {**raw.get("meta", {}), **meta}
        return raw


def run_case(case_dir: Path, api_key: Optional[str], model: str, out_dir: Path) -> tuple[FormScore, dict]:
    case = json.loads((case_dir / "case.json").read_text())
    gold = load_gold(case_dir)
    if gold is None:
        raise SystemExit(f"{case_dir.name}: no gold.json (run gold-from-docx and reconcile first)")
    t0 = time.time()
    raw = build_raw(case_dir, case, api_key, model)
    res = process(raw, api_key=api_key, model=model, output_folder=out_dir / case["case_id"])
    out = gold_from_record(res.record)
    flagged_items = set(res.report.get("flagged_item_ids") or [])
    flagged_sections = set(res.report.get("flagged_section_ids") or [])
    style_ok = next((c["result"] == "pass" for c in res.report["checks"] if c["name"] == "house_style"), False)
    fs = score(case["case_id"], case.get("source_type", "portal_dom"), gold, out, flagged_items, flagged_sections, style_ok)
    info = {"case": case, "seconds": round(time.time() - t0, 1), "docx": str(res.docx_path) if res.docx_path else None,
            "summary": res.summary, "snapshot_dir": str(case_dir / "snapshots")}
    return fs, info


def evaluate(scores: list[FormScore]) -> dict:
    units = sum(s.units for s in scores)
    correct = sum(s.correct for s in scores)
    errors = [e for s in scores for e in s.errors]
    pinned = sum(1 for e in errors if e.pinpointed)
    gold_items = sum(s.gold_items for s in scores)
    found = sum(s.found_items for s in scores)
    portal = [s for s in scores if s.source_type not in UPLOAD_TYPES]
    upload = [s for s in scores if s.source_type in UPLOAD_TYPES]
    m = {
        "overall": correct / units if units else 1.0,
        "portal_form_min": min((s.accuracy for s in portal), default=1.0),
        "upload_form_min": min((s.accuracy for s in upload), default=1.0),
        "upload_all_pinpointed": all(e.pinpointed for s in upload for e in s.errors),
        "item_recall": found / gold_items if gold_items else 1.0,
        "invented_limits": sum(s.invented_limits for s in scores),
        "pinpointed": pinned / len(errors) if errors else 1.0,
        "unpinpointed_share": (len(errors) - pinned) / units if units else 0.0,
        "house_style": sum(1 for s in scores if s.house_style_ok) / len(scores) if scores else 1.0,
    }
    bars = [
        ("Unit accuracy, all forms together", m["overall"] >= PASS_BAR["overall"], f"{m['overall']:.1%} (bar 97%)"),
        ("Unit accuracy, any single portal form", m["portal_form_min"] >= PASS_BAR["portal_form"], f"lowest {m['portal_form_min']:.1%} (bar 95%)"),
        ("Unit accuracy, any single PDF or screenshot form, every error pinpointed",
         m["upload_form_min"] >= PASS_BAR["upload_form"] and m["upload_all_pinpointed"], f"lowest {m['upload_form_min']:.1%} (bar 90%), all pinpointed: {m['upload_all_pinpointed']}"),
        ("Item recall", m["item_recall"] >= PASS_BAR["item_recall"], f"{m['item_recall']:.1%} (bar 99%)"),
        ("Invented limits", m["invented_limits"] == 0, f"{m['invented_limits']} (bar 0)"),
        ("Errors pinpointed by the capture report", m["pinpointed"] >= PASS_BAR["pinpointed"], f"{m['pinpointed']:.1%} (bar 90%)"),
        ("Errors not pinpointed, as a share of all units", m["unpinpointed_share"] <= PASS_BAR["unpinpointed_share"], f"{m['unpinpointed_share']:.2%} (bar 1%)"),
        ("House style checker", m["house_style"] >= PASS_BAR["house_style"], f"{m['house_style']:.0%} (bar 100%)"),
    ]
    return {"metrics": m, "bars": [{"measure": a, "pass": b, "value": c} for a, b, c in bars], "passed": all(b for _, b, _ in bars)}


def write_html(path: Path, scores: list[FormScore], infos: list[dict], ev: dict, title: str):
    e = html.escape
    bar_rows = "".join(f"<tr><td>{e(b['measure'])}</td><td class={'ok' if b['pass'] else 'bad'}>{'PASS' if b['pass'] else 'FAIL'}</td><td>{e(b['value'])}</td></tr>" for b in ev["bars"])
    form_rows = []
    for s, info in zip(scores, infos):
        errs = "".join(f"<li>{'' if er.pinpointed else '<b>NOT PINPOINTED</b> '}[{e(er.unit)}] {e(er.kind)}: {e(er.detail)}"
                       f"{' (item ' + e(er.item_id) + ')' if er.item_id else ''}</li>" for er in s.errors)
        snap = Path(info["snapshot_dir"]).resolve()
        link = f"<a href='{snap.as_uri()}'>snapshots</a>" if snap.exists() else ""
        units = ", ".join(f"{k} {v[1]:g}/{v[0]}" for k, v in s.by_unit.items())
        form_rows.append(f"<tr><td><b>{e(s.case_id)}</b><br>{e(info['case'].get('funder_name') or '')}<br>{link}</td><td>{e(s.source_type)}</td>"
                         f"<td>{s.accuracy:.1%}<br><span class=muted>{units}</span></td><td>{s.recall:.0%}</td><td><ul>{errs or '<li>none</li>'}</ul></td></tr>")
    path.write_text(f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{e(title)}</title>
<style>body{{font:14px system-ui;margin:24px}}table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #ddd;padding:6px;vertical-align:top;text-align:left}}
.ok{{color:#047857;font-weight:700}}.bad{{color:#b91c1c;font-weight:700}}.muted{{color:#6b7280;font-size:12px}}</style></head><body>
<h1>{e(title)}</h1><p>{'<span class=ok>All pass bars met.</span>' if ev['passed'] else '<span class=bad>Not all pass bars are met.</span>'}</p>
<table><tr><th>Measure</th><th>Result</th><th>Value</th></tr>{bar_rows}</table>
<h2>Forms</h2><table><tr><th>Form</th><th>Source</th><th>Score</th><th>Item recall</th><th>Errors</th></tr>{''.join(form_rows)}</table></body></html>""")


def cmd_run(args):
    cfg = load()
    test_set = Path(args.test_set or cfg.test_set_dir)
    out = Path(args.out or (cfg.home / "eval_runs" / datetime.now().strftime("%Y%m%d_%H%M%S")))
    out.mkdir(parents=True, exist_ok=True)
    cases = sorted(p for p in test_set.iterdir() if (p / "case.json").exists())
    scores, infos = [], []
    for c in cases:
        case = json.loads((c / "case.json").read_text())
        if case.get("held_out") and not args.final:
            continue
        if not (c / "gold.json").exists():
            print(f"skip {c.name}: no gold.json")
            continue
        fs, info = run_case(c, None if args.no_model else cfg.api_key(), cfg.model, out / "outlines")
        scores.append(fs)
        infos.append(info)
        print(f"{fs.case_id:40s} {fs.accuracy:6.1%}  items {fs.found_items}/{fs.gold_items}  errors {len(fs.errors)}  ({info['seconds']}s)")
    ev = evaluate(scores)
    result = {"when": datetime.now().isoformat(timespec="seconds"), "final": bool(args.final),
              "forms": {s.case_id: {"accuracy": s.accuracy, "units": s.units, "correct": s.correct, "errors": len(s.errors),
                                    "source_type": s.source_type, "recall": s.recall} for s in scores}, **ev}
    (out / "run.json").write_text(json.dumps(result, indent=1))
    write_html(out / "eval_report.html", scores, infos, ev, "Outline Generator evaluation" + (" (final, with held-out forms)" if args.final else ""))
    for b in ev["bars"]:
        print(f"  {'PASS' if b['pass'] else 'FAIL'}  {b['measure']}: {b['value']}")
    print(f"Report: {out / 'eval_report.html'}")
    print(f"Run data: {out / 'run.json'}")
    return 0 if ev["passed"] else 1


def cmd_compare(args):
    a = json.loads(Path(args.a).read_text())
    b = json.loads(Path(args.b).read_text())
    print(f"overall: {a['metrics']['overall']:.1%} -> {b['metrics']['overall']:.1%}")
    worse = 0
    for k in sorted(set(a["forms"]) | set(b["forms"])):
        x = a["forms"].get(k, {}).get("accuracy")
        y = b["forms"].get(k, {}).get("accuracy")
        mark = ""
        if x is not None and y is not None and y < x:
            mark = "  <-- WORSE"
            worse += 1
        fx = f"{x:.1%}" if x is not None else "-"
        fy = f"{y:.1%}" if y is not None else "-"
        print(f"  {k:40s} {fx:>7} -> {fy:>7}{mark}")
    return 1 if worse else 0


def cmd_gold(args):
    g = gold_from_docx(Path(args.docx))
    d = Path(args.case_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / "gold_draft.json").write_text(json.dumps(g, indent=1))
    n = sum(len(s["items"]) for s in g["sections"])
    print(f"Draft gold written to {d / 'gold_draft.json'}: {len(g['sections'])} sections, {n} items.")
    print("Next: outline-eval reconcile", d)


def reconcile(case_dir: Path, api_key: Optional[str] = None, model: str = "claude-sonnet-5-5") -> list[dict]:
    """Every place the old outline and the snapshot disagree."""
    from .scorer import align, norm, similar

    case = json.loads((case_dir / "case.json").read_text())
    draft = json.loads((case_dir / "gold_draft.json").read_text())
    raw = build_raw(case_dir, case, api_key, model)
    res = process(raw, api_key=api_key, model=model, output_folder=Path(tempfile.mkdtemp()))
    snap = gold_from_record(res.record)
    g = [dict(it, _s=s["title"]) for s in draft["sections"] for it in s["items"]]
    o = [dict(it, _s=s["title"]) for s in snap["sections"] for it in s["items"]]
    diffs = []
    for gi, oi in align(g, o):
        if gi is not None and oi is None:
            diffs.append({"id": f"d{len(diffs)+1}", "kind": "only in outline", "outline": g[gi], "snapshot": None})
        elif gi is None:
            diffs.append({"id": f"d{len(diffs)+1}", "kind": "only in snapshot", "outline": None, "snapshot": o[oi]})
        else:
            a, b = g[gi], o[oi]
            probs = []
            if norm(a["label"]) != norm(b["label"]):
                probs.append("label")
            if sorted(map(json.dumps, a["limits"])) != sorted(json.dumps({k: l[k] for k in ("unit", "min", "max")}) for l in b["limits"]):
                probs.append("limits")
            if [norm(x) for x in a["options"]] != [norm(x) for x in b["options"]]:
                probs.append("options")
            if bool(a.get("condition")) != bool(b.get("condition")):
                probs.append("condition")
            if a["_s"] != b["_s"] and not similar(a["_s"], b["_s"]):
                probs.append("section")
            if probs:
                diffs.append({"id": f"d{len(diffs)+1}", "kind": "differs: " + ", ".join(probs), "outline": a, "snapshot": b})
    (case_dir / "reconcile.json").write_text(json.dumps({"diffs": diffs, "snapshot_gold": snap}, indent=1, default=str))
    return diffs


def cmd_reconcile(args):
    d = Path(args.case_dir)
    diffs = reconcile(d)
    print(f"{len(diffs)} disagreement(s). Open the review screen to decide each: http://127.0.0.1:8765/review/{d.name}")
    for x in diffs:
        print(f"  {x['id']}: {x['kind']}: {((x['outline'] or x['snapshot']) or {}).get('label', '')[:80]}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="outline-eval")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--test-set")
    r.add_argument("--out")
    r.add_argument("--final", action="store_true", help="include the 5 held-out forms")
    r.add_argument("--no-model", action="store_true", help="skip model calls (plain-code defaults)")
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    g = sub.add_parser("gold-from-docx")
    g.add_argument("docx")
    g.add_argument("case_dir")
    rc = sub.add_parser("reconcile")
    rc.add_argument("case_dir")
    args = ap.parse_args(argv)
    return {"run": cmd_run, "compare": cmd_compare, "gold-from-docx": cmd_gold, "reconcile": cmd_reconcile}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
