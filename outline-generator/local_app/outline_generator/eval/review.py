"""Review screen: Diego decides each outline-versus-snapshot disagreement (keep outline, take snapshot, or edit).

Decisions are applied to gold_draft.json and the result is frozen as gold.json.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

e = html.escape


def _show(it) -> str:
    if not it:
        return "<i>(not present)</i>"
    bits = [f"<b>{e(it['label'])}</b>", f"type {e(it['type'])}"]
    if it.get("limits"):
        bits.append("limits " + e(", ".join(f"{l.get('min') or ''}{' to ' if l.get('min') and l.get('max') else ''}{l.get('max') or ''} {l['unit']}" for l in it["limits"])))
    if it.get("options"):
        bits.append("options: " + e(" | ".join(it["options"])))
    if it.get("condition"):
        bits.append("conditional on " + e(str(it["condition"].get("trigger"))) + " = " + e(", ".join(it["condition"].get("values") or [])))
    bits.append("section " + e(it.get("_s", "")))
    return "<br>".join(bits)


def apply_decisions(case_dir: Path, decisions: dict[str, dict]) -> dict:
    draft = json.loads((case_dir / "gold_draft.json").read_text())
    rec = json.loads((case_dir / "reconcile.json").read_text())
    by_label = {}
    for s in draft["sections"]:
        for it in s["items"]:
            by_label[it["label"]] = (s, it)
    for d in rec["diffs"]:
        dec = decisions.get(d["id"], {"choice": "outline"})
        choice = dec["choice"]
        o, sn = d["outline"], d["snapshot"]
        if choice == "outline":
            continue
        if choice == "edit" and dec.get("json"):
            new = json.loads(dec["json"])
        elif choice == "snapshot":
            new = sn
        else:
            continue
        if o and o["label"] in by_label:
            s, it = by_label[o["label"]]
            if new is None:
                s["items"].remove(it)
            else:
                it.clear()
                it.update({k: v for k, v in new.items() if not k.startswith("_") and k != "item_id"})
        elif new:
            # only in snapshot: add to the section with the same title, or the last section
            sec = next((s for s in draft["sections"] if s["title"] == new.get("_s")), None)
            if sec is None:
                sec = {"title": new.get("_s") or "Added", "condition": None, "items": []}
                draft["sections"].append(sec)
            sec["items"].append({k: v for k, v in new.items() if not k.startswith("_") and k != "item_id"})
    for s in draft["sections"]:
        for it in s["items"]:
            for k in list(it):
                if k.startswith("_") or k == "item_id":
                    del it[k]
    (case_dir / "gold.json").write_text(json.dumps(draft, indent=1))
    (case_dir / "decisions.json").write_text(json.dumps(decisions, indent=1))
    return draft


def mount(app: FastAPI, cfg, page):
    @app.get("/review", response_class=HTMLResponse)
    def review_list():
        rows = []
        for c in sorted(cfg.test_set_dir.glob("*/case.json")):
            d = c.parent
            st = "frozen" if (d / "gold.json").exists() else ("needs review" if (d / "reconcile.json").exists() else "needs gold-from-docx")
            rows.append(f"<tr><td><a href='/review/{e(d.name)}'>{e(d.name)}</a></td><td>{st}</td></tr>")
        return page("Test set", "<p>Each form's gold record is drafted from your corrected outline, then checked against the snapshot here.</p>"
                                f"<table>{''.join(rows)}</table>")

    @app.get("/review/{case}", response_class=HTMLResponse)
    def review_case(case: str):
        d = cfg.test_set_dir / Path(case).name
        if not (d / "reconcile.json").exists():
            raise HTTPException(404, "Run: outline-eval reconcile " + str(d))
        rec = json.loads((d / "reconcile.json").read_text())
        rows = []
        for x in rec["diffs"]:
            seed = json.dumps({k: v for k, v in (x["snapshot"] or x["outline"] or {}).items() if not k.startswith("_") and k != "item_id"}, indent=1)
            rows.append(f"""<tr><td>{e(x['id'])}<br><span class=muted>{e(x['kind'])}</span></td><td>{_show(x['outline'])}</td><td>{_show(x['snapshot'])}</td>
<td><label><input type=radio name="{x['id']}" value="outline" checked> Keep outline</label><label><input type=radio name="{x['id']}" value="snapshot"> Take snapshot</label>
<label><input type=radio name="{x['id']}" value="edit"> Edit:</label><textarea name="{x['id']}_json" rows=4 cols=40>{e(seed)}</textarea></td></tr>""")
        body = (f"<p>{len(rec['diffs'])} place(s) where your old outline and today's snapshot disagree. The snapshot shows the form as it is now.</p>"
                f"<form method=post><table><tr><th>#</th><th>Your outline</th><th>Snapshot</th><th>Decision</th></tr>{''.join(rows)}</table>"
                f"<button>Save and freeze gold record</button></form>")
        return page(f"Review: {case}", body)

    @app.post("/review/{case}")
    async def review_save(case: str, request: Request):
        d = cfg.test_set_dir / Path(case).name
        form = await request.form()
        rec = json.loads((d / "reconcile.json").read_text())
        decisions = {x["id"]: {"choice": form.get(x["id"], "outline"), "json": form.get(x["id"] + "_json")} for x in rec["diffs"]}
        apply_decisions(d, decisions)
        return RedirectResponse("/review", status_code=303)
