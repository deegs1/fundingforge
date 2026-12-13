"""Gold records (design doc Section 10).

A gold record is the answer key for one test form. It is drafted from one of
Diego's hand-corrected .docx outlines, reconciled against the snapshot in the
review screen, then frozen in test_set/<case>/gold.json.

Gold format (plain JSON):
{
  "title": "...",
  "sections": [
    {"title": "...", "condition": null | {"trigger": "<question label>", "values": ["Yes"]},
     "items": [{"label": "...", "type": "<field_type>", "limits": [{"unit": "words", "max": 500, "min": null}],
                "options": ["Yes", "No"], "multi": false, "contact_parts": null | [...], "table_columns": null | [...],
                "condition": null | {...}}]}
  ]
}
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from ..schema import FormRecord

MARKER = re.compile(r"\[(?:at least )?([\d,]+)(?: to ([\d,]+))? (words|characters)/\s*(?:words|characters)\]")
COND = re.compile(r'^Conditional: appears only if "(.+)" is answered (.+?)\.?$')
COND_UNKNOWN = re.compile(r"^Conditional: appears only after a certain answer", re.I)
CONTACT_PART = re.compile(r"^(Name|First Name|Last Name|Title|Email|E-mail|Phone|Address|City|State|Zip|Organization):$", re.I)
STOP_HEADERS = {"editorial note", "capture report"}


def _is_bold(p) -> bool:
    runs = [r for r in p.runs if r.text.strip()]
    return bool(runs) and all(r.bold for r in runs)


def gold_from_docx(path: Path) -> dict:
    from docx import Document

    doc = Document(str(path))
    paras = [(p.text.strip(), _is_bold(p)) for p in doc.paragraphs]
    title = None
    sections: list[dict] = []
    cur: Optional[dict] = None
    last: Optional[dict] = None
    mode = None  # "options" | "contact" | None
    nonblank = [t for t, _ in paras if t]
    nxt = {}
    for k in range(len(nonblank) - 1):
        nxt.setdefault(k, nonblank[k + 1])
    k_nb = -1
    for text, bold in paras:
        if text:
            k_nb += 1
        if not text:
            mode = None if mode == "options" else mode
            continue
        if bold and not MARKER.search(text):
            if title is None:
                title = text
                continue
            if text.lower() in STOP_HEADERS:
                break
            cur = {"title": text, "condition": None, "items": []}
            sections.append(cur)
            last, mode = None, None
            continue
        if cur is None:
            cur = {"title": title or "Form", "condition": None, "items": []}
            sections.append(cur)
        m = COND.match(text)
        if m or COND_UNKNOWN.match(text):
            cond = {"trigger": m.group(1), "values": [v.strip() for v in re.split(r"\s+or\s+", m.group(2))]} if m else {"trigger": None, "values": []}
            if last is None:
                cur["condition"] = cond
            else:
                last["condition"] = cond
            continue
        ms = MARKER.findall(text)
        if ms and last is not None:
            for lo, hi, unit in ms:
                if hi:
                    last["limits"].append({"unit": unit, "min": float(lo.replace(",", "")), "max": float(hi.replace(",", ""))})
                elif "at least" in text:
                    last["limits"].append({"unit": unit, "min": float(lo.replace(",", "")), "max": None})
                else:
                    last["limits"].append({"unit": unit, "min": None, "max": float(lo.replace(",", ""))})
            last["type"] = "long_text"
            continue
        if text.startswith("Options (select"):
            if last is not None:
                last["multi"] = "all that apply" in text
                last["type"] = "checkbox_group" if last["multi"] else "radio"
            mode = "options"
            continue
        if mode == "options" and last is not None:
            follower = nxt.get(k_nb, "")
            starts_question = bool(follower.startswith(("Options (select", "Columns:", "Upload:", "Conditional:")) or MARKER.search(follower)
                                   or (CONTACT_PART.match(follower) and not CONTACT_PART.match(text)))
            ends_item = (starts_question or text.endswith("?") or len(text) > 70
                         or (text.endswith(":") and not re.match(r"^other\b", text, re.I)))
            if not ends_item:
                last["options"].append(re.sub(r":$", "", text))
                continue
            mode = None
        if CONTACT_PART.match(text) and last is not None:
            last["type"] = "contact"
            last["contact_parts"] = (last.get("contact_parts") or []) + [text.rstrip(":")]
            continue
        if text.startswith("Columns:") and last is not None:
            last["type"] = "table"
            last["table_columns"] = [c.strip() for c in text[len("Columns:"):].split(",") if c.strip()]
            continue
        if text.startswith("Upload:") and last is not None:
            last["type"] = "file_upload"
            continue
        if text.startswith("Repeatable:"):
            continue
        if last is not None and last["type"] == "table" and len(text) < 50 and not text.endswith(("?", ":")):
            last.setdefault("table_rows", []).append(text)
            continue
        last = {"label": text.rstrip(":") if text.endswith(":") else text, "type": "short_text" if text.endswith(":") else "long_text",
                "limits": [], "options": [], "multi": False, "contact_parts": None, "table_columns": None, "condition": None}
        cur["items"].append(last)
    # a long_text with no marker and no options is just a question with no limit
    return {"title": title, "sections": sections}


def gold_from_record(rec: FormRecord) -> dict:
    """Gold-shaped view of a pipeline record (used by reconcile and by the scorer)."""
    out = {"title": f"{rec.provenance.funder_name}: {rec.provenance.opportunity_name}", "sections": []}
    for s in sorted(rec.sections, key=lambda s: s.order):
        sec = {"title": s.title, "condition": _cond(s.condition, rec, s.trigger_unknown), "items": [], "section_id": s.section_id}
        for it in sorted((i for i in rec.items if i.section_id == s.section_id), key=lambda i: i.order):
            label = it.label + (" " + it.guidance if it.guidance and it.kind != "contact_block" else "")
            sec["items"].append({
                "label": label, "type": it.field_type, # only limits the outline prints (markers appear on long text only)
                "limits": [{"unit": l.unit, "min": l.min, "max": l.max} for l in it.limits] if it.field_type == "long_text" else [],
                "options": [o.label for o in sorted(it.options, key=lambda o: o.order)], "multi": it.multi_select or it.field_type == "checkbox_group",
                "contact_parts": it.contact_parts, "table_columns": it.table_columns,
                "condition": _cond(it.condition, rec, "trigger_unknown" in it.flags), "item_id": it.item_id,
            })
        out["sections"].append(sec)
    return out


def _cond(c, rec: FormRecord, unknown: bool):
    if c and c.depends_on:
        return {"trigger": rec.item(c.depends_on).label, "values": c.values}
    if unknown:
        return {"trigger": None, "values": [], "flagged": True}
    return None


def load_gold(case_dir: Path) -> Optional[dict]:
    p = case_dir / "gold.json"
    return json.loads(p.read_text()) if p.exists() else None
