"""Upload processors (design doc Section 2B and Section 3).

* Fillable PDF: fields, options and MaxLen limits straight from the form fields (pypdf),
  labels and headings from the page text (pdfplumber).
* Flat PDF: text and layout through pdfplumber, then the model reads the pages. Any
  limit the model reports must quote text that pdfplumber also finds, or it is dropped.
  Without an API key a plain text heuristic is used and every item is low confidence.
* Screenshots: read by the model only (image input).

Each processor returns a RawCapture so the same normalizer, verifier and renderer run.
"""
from __future__ import annotations

import base64
import io
import json
import re
from pathlib import Path
from typing import Any, Optional

from .normalizer import norm_key

CANNOT_SHOW = ("dropdown, checkbox, and radio options that are not printed, hidden conditional questions, "
               "and limits not printed on the page")

MODEL_SCHEMA = {
    "type": "object",
    "properties": {
        "sections": {"type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"},
            "guidance": {"type": "string"},
            "items": {"type": "array", "items": {"type": "object", "properties": {
                "label": {"type": "string"},
                "guidance": {"type": "string"},
                "field_type": {"type": "string", "enum": ["short_text", "long_text", "number", "currency", "percent", "date", "email",
                                                          "phone", "url", "address", "dropdown", "radio", "checkbox_group",
                                                          "single_checkbox", "file_upload", "table", "signature", "contact", "display_only"]},
                "options": {"type": "array", "items": {"type": "string"}},
                "contact_parts": {"type": "array", "items": {"type": "string"}},
                "table_columns": {"type": "array", "items": {"type": "string"}},
                "limits": {"type": "array", "items": {"type": "object", "properties": {
                    "unit": {"type": "string", "enum": ["words", "characters"]},
                    "max": {"type": ["number", "null"]}, "min": {"type": ["number", "null"]},
                    "evidence": {"type": "string"}}, "required": ["unit", "max", "min", "evidence"], "additionalProperties": False}},
                "page": {"type": "integer"},
            }, "required": ["label", "guidance", "field_type", "options", "contact_parts", "table_columns", "limits", "page"],
                "additionalProperties": False}},
        }, "required": ["title", "guidance", "items"], "additionalProperties": False}},
    },
    "required": ["sections"],
    "additionalProperties": False,
}

MODEL_PROMPT = """Read this grant application form and list every question and field in order, grouped under the form's own section headings.
Rules:
- Copy question text exactly as printed. Put printed instructions for a question in its guidance.
- Leave out page numbers, headers and footers, and "required" markers.
- options: only options actually printed on the page.
- limits: only limits printed on the page. evidence must quote the printed words exactly (for example "Limit 500 words"). Never estimate a limit from the size of a box.
- page: 1-based page (or screenshot) number where the item appears.
Return only the JSON object."""


def _base_raw(meta: dict, source_type: str) -> dict:
    meta = dict(meta)
    meta["source_type"] = source_type
    return {
        "raw_version": "1",
        "adapter": {"name": "upload_" + source_type, "version": "0.1.0", "vendor": "none", "confidence": 1},
        "url": None, "title": meta.get("opportunity_name"), "meta": meta, "pages": [],
        "not_applicable_pages": [], "definitions": [], "parsed_definition": None,
        "firewall": {"writes_blocked": 0, "writes_allowed": 0, "log": []},
        "reload_check": {"status": "skipped", "changed": []}, "probe": {"ran": False},
    }


# ---------------------------------------------------------------- PDF text
def _lines(page) -> list[dict]:
    """Group pdfplumber words into lines with font size and boldness."""
    words = page.extract_words(extra_attrs=["size", "fontname"], keep_blank_chars=False, use_text_flow=True)
    lines: list[dict] = []
    for w in words:
        if lines and abs(lines[-1]["top"] - w["top"]) < 3 and w["x0"] >= lines[-1]["x1"] - 1:
            ln = lines[-1]
            ln["text"] += " " + w["text"]
            ln["x1"] = w["x1"]
            ln["bottom"] = max(ln["bottom"], w["bottom"])
            ln["sizes"].append(w["size"])
            ln["bold"].append("bold" in w["fontname"].lower())
        else:
            lines.append({"text": w["text"], "x0": w["x0"], "x1": w["x1"], "top": w["top"], "bottom": w["bottom"],
                          "sizes": [w["size"]], "bold": ["bold" in w["fontname"].lower()]})
    for ln in lines:
        ln["size"] = max(ln["sizes"])
        ln["is_bold"] = sum(ln["bold"]) > len(ln["bold"]) / 2
    return lines


def _is_heading(ln: dict, body_size: float) -> bool:
    t = ln["text"].strip()
    if len(t) > 90 or t.endswith((".", "?", ":")) or re.match(r"^\d+[.)]\s", t):
        return False
    return ln["size"] >= body_size + 1.5 or (ln["is_bold"] and len(t) < 70) or (t.isupper() and len(t) > 3)


PAGE_FURNITURE = re.compile(r"^(page\s+\d+(\s+of\s+\d+)?|\d+)$", re.I)


# ----------------------------------------------------------- fillable PDF
def _widget_fields(reader) -> list[dict]:
    """Each field once, in page order then top-to-bottom, left-to-right."""
    from pypdf.generic import NameObject

    out: dict[str, dict] = {}
    order = 0
    for pno, page in enumerate(reader.pages, 1):
        annots = page.get("/Annots") or []
        for a in annots:
            a = a.get_object()
            if a.get("/Subtype") != "/Widget":
                continue
            field = a if "/T" in a else a.get("/Parent").get_object() if a.get("/Parent") else a
            name = str(field.get("/T", f"field{order}"))
            parent = field.get("/Parent")
            full = name
            while parent is not None:
                parent = parent.get_object()
                if "/T" in parent:
                    full = f"{parent['/T']}.{full}"
                parent = parent.get("/Parent")
            ft = field.get("/FT") or (field.get("/Parent").get_object().get("/FT") if field.get("/Parent") else None)
            ff = int(field.get("/Ff", 0))
            rect = [float(x) for x in a.get("/Rect", [0, 0, 0, 0])]
            h = float(page.mediabox.height)
            pos = (pno, round(h - max(rect[1], rect[3])), round(min(rect[0], rect[2])))
            entry = out.get(full)
            if entry is None:
                order += 1
                kind = "text"
                if ft == "/Tx":
                    kind = "textarea" if ff & (1 << 12) else "text"
                elif ft == "/Btn":
                    kind = "radio_group" if ff & (1 << 15) else ("button" if ff & (1 << 16) else "checkbox")
                elif ft == "/Ch":
                    kind = "select" if ff & (1 << 17) else "listbox"
                elif ft == "/Sig":
                    kind = "signature"
                opts = []
                for o in field.get("/Opt") or []:
                    o = o.get_object() if hasattr(o, "get_object") else o
                    opts.append(str(o[1] if isinstance(o, list) and len(o) > 1 else (o[0] if isinstance(o, list) else o)))
                entry = out[full] = {
                    "name": full, "kind": kind, "tooltip": str(field.get("/TU", "")) or None,
                    "maxlen": int(field["/MaxLen"]) if "/MaxLen" in field else None, "required": bool(ff & 2),
                    "options": opts, "pos": pos, "rect": rect, "page": pno, "order": order, "export_values": [],
                }
            if entry["kind"] in ("radio_group", "checkbox"):
                ap = a.get("/AP", {}).get("/N", {}) if a.get("/AP") else {}
                for k in getattr(ap, "keys", lambda: [])():
                    if k != "/Off":
                        entry["export_values"].append(str(k).lstrip("/"))
            entry["pos"] = min(entry["pos"], pos)
    fields = [f for f in out.values() if f["kind"] != "button"]
    # several checkboxes sharing a name prefix and a group label become one group: kept as single checkboxes here
    for f in fields:
        if f["kind"] == "radio_group" and not f["options"]:
            f["options"] = f["export_values"]
    return sorted(fields, key=lambda f: f["pos"])


def process_fillable_pdf(data: bytes, meta: dict) -> dict:
    import pdfplumber
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    fields = _widget_fields(reader)
    raw = _base_raw(meta, "pdf_fillable")
    raw["adapter"]["name"] = "pdf_fillable"
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        all_lines = []
        for pno, page in enumerate(pdf.pages, 1):
            for ln in _lines(page):
                ln["page"] = pno
                all_lines.append(ln)
        sizes = sorted(ln["size"] for ln in all_lines) or [10]
        body = sizes[len(sizes) // 2]
        used = set()
        blocks_by_page: dict[int, list[tuple]] = {}
        for f in fields:
            pno = f["page"]
            page = pdf.pages[pno - 1]
            h = float(page.height)
            x0, y0, x1, y1 = f["rect"]
            top = h - max(y0, y1)
            bottom = h - min(y0, y1)
            left = min(x0, x1)
            label = f["tooltip"]
            label_src = "tooltip"
            if not label:
                # nearest line to the left on the same row, else the closest line above
                cands = [(i, ln) for i, ln in enumerate(all_lines) if ln["page"] == pno and i not in used]
                same = [c for c in cands if abs(((c[1]["top"] + c[1]["bottom"]) / 2) - ((top + bottom) / 2)) < 8 and c[1]["x1"] <= left + 2]
                above = [c for c in cands if c[1]["bottom"] <= top + 2 and top - c[1]["bottom"] < 40 and c[1]["x0"] < x1]
                pick = max(same, key=lambda c: c[1]["x1"]) if same else (max(above, key=lambda c: c[1]["bottom"]) if above else None)
                if pick:
                    used.add(pick[0])
                    label, label_src = pick[1]["text"], "page_text"
                else:
                    label, label_src = re.sub(r"[_\.]+", " ", f["name"]).strip(), "field_name"
            kind = f["kind"]
            ctl = {"text": "text", "textarea": "textarea", "radio_group": "radio_group", "checkbox": "checkbox", "select": "select",
                   "listbox": "listbox", "signature": "text"}[kind]
            sel = f"pdf-field:{f['name']}"
            blk = {
                "type": "control", "control": ctl, "selector": sel, "member_selectors": [sel], "name": f["name"], "id": None,
                "label": ("Signature" if kind == "signature" and label_src == "field_name" else label), "label_source": label_src,
                "help": [], "nearby": [], "counter": None,
                "attrs": ({"maxlength": str(f["maxlen"])} if f["maxlen"] else {}) | ({"required": ""} if f["required"] else {}),
                "visible": True, "prefilled": False, "multiple": kind == "listbox",
                "options": [{"label": o, "value": o, "placeholder": False, "has_text_box": False} for o in f["options"]] or None,
                "options_source": "pdf_field" if f["options"] else None, "rich_text": False, "table": None, "group": None,
                "repeatable": None, "condition_hint": None, "hidden_container": None, "page_id": f"p{pno}",
                "limit_source_override": "pdf_field",
            }
            blocks_by_page.setdefault(pno, []).append(((top, left), blk))
        for i, ln in enumerate(all_lines):
            if i in used or PAGE_FURNITURE.match(ln["text"].strip()):
                continue
            t = "heading" if _is_heading(ln, body) else "text"
            blk = {"type": t, "text": ln["text"], "selector": f"pdf-text:{ln['page']}:{round(ln['top'])}", "visible": True,
                   "condition_hint": None, "hidden_container": None, "level": 2}
            if t == "text":
                blk.update({"classes": "", "tag": "p", "scaffold_hint": None, "in_nav": False})
            blocks_by_page.setdefault(ln["page"], []).append(((ln["top"], ln["x0"]), blk))
        for pno in range(1, len(pdf.pages) + 1):
            items = sorted(blocks_by_page.get(pno, []), key=lambda x: x[0])
            blocks = []
            for k, (_, b) in enumerate(items):
                b["doc_index"] = k
                blocks.append(b)
            census = [{"selector": b["selector"], "control": b["control"], "page_id": f"p{pno}"} for b in blocks if b["type"] == "control"]
            raw["pages"].append({"page_id": f"p{pno}", "title": f"Page {pno}", "order": pno, "visited": True, "how_reached": "auto",
                                 "census": census, "blocks": blocks, "fingerprint": f"pdf-page-{pno}", "settled": True})
    raw["report_notes"] = [f"{sum(len(p['census']) for p in raw['pages'])} form fields were read from the PDF."]
    return raw


# --------------------------------------------------------------- flat PDF
def pdf_has_fields(data: bytes) -> bool:
    from pypdf import PdfReader

    try:
        r = PdfReader(io.BytesIO(data))
        return bool(r.get_fields())
    except Exception:
        return False


def _heuristic_from_lines(pages_lines: list[list[dict]]) -> list[dict]:
    """No-model fallback: numbered or question-mark lines become questions; headings from font size."""
    sizes = sorted(ln["size"] for pl in pages_lines for ln in pl) or [10]
    body = sizes[len(sizes) // 2]
    sections: list[dict] = []
    cur = None
    for pno, pl in enumerate(pages_lines, 1):
        for ln in pl:
            t = ln["text"].strip()
            if not t or PAGE_FURNITURE.match(t):
                continue
            if _is_heading(ln, body):
                cur = {"title": t, "guidance": "", "items": []}
                sections.append(cur)
                continue
            if cur is None:
                cur = {"title": f"Page {pno}", "guidance": "", "items": []}
                sections.append(cur)
            q = re.match(r"^(\d+[.)]|[a-z][.)]|•|-)\s*(.+)", t)
            if q or t.endswith("?") or re.search(r"(describe|explain|list|provide|please)\b", t, re.I) and len(t) > 25:
                label = q.group(2) if q else t
                cur["items"].append({"label": label, "guidance": "", "field_type": "long_text", "options": [], "contact_parts": [],
                                     "table_columns": [], "limits": [], "page": pno})
            elif t.endswith(":") and len(t) < 60:
                cur["items"].append({"label": t.rstrip(":"), "guidance": "", "field_type": "short_text", "options": [],
                                     "contact_parts": [], "table_columns": [], "limits": [], "page": pno})
            elif cur["items"]:
                cur["items"][-1]["guidance"] = (cur["items"][-1]["guidance"] + " " + t).strip()
            else:
                cur["guidance"] = (cur["guidance"] + " " + t).strip()
    return sections


def _model_read(content: list[dict], api_key: str, model: str, out_dir: Optional[Path]) -> dict:
    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    params = dict(model=model, max_tokens=32000, messages=[{"role": "user", "content": content + [{"type": "text", "text": MODEL_PROMPT}]}],
                  output_config={"format": {"type": "json_schema", "schema": MODEL_SCHEMA}},
                  betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    with client.beta.messages.stream(**params) as stream:
        resp = stream.get_final_message()
    if resp.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError(f"model stopped: {resp.stop_reason}")
    text = next(b.text for b in resp.content if b.type == "text")
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        safe = [{"type": c["type"]} if c["type"] in ("image", "document") else c for c in content]
        (out_dir / "upload_read_01.json").write_text(json.dumps({"request": {"model": model, "content": safe}, "response": resp.to_dict()}, default=str, indent=1))
    return json.loads(text)


def _raw_from_sections(sections: list[dict], meta: dict, source_type: str, check_text: Optional[str], n_pages: int) -> dict:
    raw = _base_raw(meta, source_type)
    by_page: dict[int, list[dict]] = {}
    dropped = []
    idx = 0
    kind_map = {"long_text": "textarea", "short_text": "text", "number": "number", "currency": "text", "percent": "text", "date": "date",
                "email": "email", "phone": "tel", "url": "url", "address": "text", "dropdown": "select", "radio": "radio_group",
                "checkbox_group": "checkbox_group", "single_checkbox": "checkbox", "file_upload": "file", "table": "text",
                "signature": "text", "contact": "text"}
    for s in sections:
        first_page = min([it.get("page") or 1 for it in s["items"]] or [1])
        by_page.setdefault(first_page, []).append({"type": "heading", "text": s["title"], "level": 2, "selector": f"read-h-{idx}",
                                                    "visible": True, "condition_hint": None, "hidden_container": None, "doc_index": idx})
        idx += 1
        if s.get("guidance"):
            by_page[first_page].append({"type": "text", "text": s["guidance"], "selector": f"read-t-{idx}", "classes": "", "tag": "p", "visible": True,
                                        "scaffold_hint": None, "in_nav": False, "condition_hint": None, "hidden_container": None, "doc_index": idx})
            idx += 1
        for it in s["items"]:
            pg = max(1, min(it.get("page") or 1, n_pages))
            ft = it["field_type"]
            if ft == "display_only":
                by_page.setdefault(pg, []).append({"type": "text", "text": it["label"], "selector": f"read-t-{idx}", "classes": "", "tag": "p",
                                                    "visible": True, "scaffold_hint": None, "in_nav": False, "condition_hint": None,
                                                    "hidden_container": None, "doc_index": idx})
                idx += 1
                continue
            limits = []
            for l in it.get("limits") or []:
                ev = (l.get("evidence") or "").strip()
                if check_text is not None and (not ev or norm_key(ev) not in norm_key(check_text)):
                    dropped.append(f'"{it["label"][:60]}": {l.get("max")} {l["unit"]} (quote not found in the PDF text)')
                    continue
                if not ev:
                    dropped.append(f'"{it["label"][:60]}": {l.get("max")} {l["unit"]} (no quote)')
                    continue
                limits.append({"unit": l["unit"], "max": l.get("max"), "min": l.get("min"), "evidence": ev})
            sel = f"read-c-{idx}"
            ctl = kind_map.get(ft, "text")
            blk = {"type": "control", "control": ctl, "selector": sel, "member_selectors": [sel], "name": None, "id": None,
                   "label": it["label"], "label_source": "model_read",
                   "help": [{"text": it["guidance"], "selector": sel}] if it.get("guidance") else [], "nearby": [], "counter": None,
                   "attrs": {}, "visible": True, "prefilled": False, "multiple": ft == "checkbox_group",
                   "options": [{"label": o, "value": None, "placeholder": False, "has_text_box": bool(re.search(r"\bother\b.*specify", o, re.I))}
                               for o in it.get("options") or []] or None,
                   "options_source": "model_read" if it.get("options") else None, "rich_text": False, "table": None, "group": None,
                   "repeatable": None, "condition_hint": None, "hidden_container": None, "page_id": f"p{pg}", "doc_index": idx,
                   "model_limits": limits}
            idx += 1
            if ft == "contact":
                # expand into a contact group the normalizer recognizes
                parts = it.get("contact_parts") or ["Name", "Title", "Email", "Phone"]
                grp = {"selector": sel + "-grp", "legend": it["label"]}
                for k, part in enumerate(parts):
                    s2 = f"{sel}-{k}"
                    by_page.setdefault(pg, []).append(dict(blk, selector=s2, member_selectors=[s2], label=part, group=grp, help=[], doc_index=idx))
                    idx += 1
                continue
            if ft == "table":
                cols = it.get("table_columns") or []
                tbl = {"selector": sel + "-tbl", "columns": ["", *cols] if cols else [], "row_label": None, "caption": it["label"]}
                for k in range(max(2, len(cols))):
                    s2 = f"{sel}-{k}"
                    by_page.setdefault(pg, []).append(dict(blk, selector=s2, member_selectors=[s2], table=tbl, doc_index=idx))
                    idx += 1
                continue
            by_page.setdefault(pg, []).append(blk)
    for pno in range(1, n_pages + 1):
        blocks = sorted(by_page.get(pno, []), key=lambda b: b["doc_index"])
        census = [{"selector": b["selector"], "control": b["control"], "page_id": f"p{pno}"} for b in blocks if b["type"] == "control"]
        raw["pages"].append({"page_id": f"p{pno}", "title": f"{'Screenshot' if source_type == 'screenshots' else 'Page'} {pno}", "order": pno,
                             "visited": True, "how_reached": "auto", "census": census, "blocks": blocks, "fingerprint": f"{source_type}-{pno}",
                             "settled": True})
    notes = []
    if dropped:
        notes.append("Limits the reader reported without matching printed text were dropped: " + "; ".join(dropped) + ".")
    raw["report_notes"] = notes
    return raw


def process_flat_pdf(data: bytes, meta: dict, api_key: Optional[str], model: str, out_dir: Optional[Path] = None) -> dict:
    import pdfplumber

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        pages_lines = [_lines(p) for p in pdf.pages]
        text = "\n".join(p.extract_text() or "" for p in pdf.pages)
        n = len(pdf.pages)
    if api_key:
        content = [{"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": base64.standard_b64encode(data).decode()}},
                   {"type": "text", "text": "Text extracted from the PDF, for reference:\n" + text[:150000]}]
        sections = _model_read(content, api_key, model, out_dir)["sections"]
        raw = _raw_from_sections(sections, meta, "pdf_flat", text, n)
        raw["adapter"]["name"] = "pdf_flat_model"
    else:
        sections = _heuristic_from_lines(pages_lines)
        # heuristic limits come from printed text, parsed by the normalizer
        raw = _raw_from_sections(sections, meta, "pdf_flat", text, n)
        raw["adapter"]["name"] = "pdf_flat_heuristic"
        raw["report_notes"].append("No API key is set, so the PDF was read by a simple text rule; check every item.")
    return raw


def process_screenshots(images: list[tuple[str, bytes]], meta: dict, api_key: Optional[str], model: str, out_dir: Optional[Path] = None) -> dict:
    if not api_key:
        raise ValueError("Screenshots are read by the model, which needs an Anthropic API key. Add the key file (see TESTING.md) and try again.")
    content: list[dict[str, Any]] = []
    for k, (name, data) in enumerate(images, 1):
        mt = "image/png" if name.lower().endswith(".png") else ("image/webp" if name.lower().endswith(".webp") else "image/jpeg")
        content.append({"type": "text", "text": f"Screenshot {k}:"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": mt, "data": base64.standard_b64encode(data).decode()}})
    sections = _model_read(content, api_key, model, out_dir)["sections"]
    raw = _raw_from_sections(sections, meta, "screenshots", None, len(images))
    raw["adapter"]["name"] = "screenshots_model"
    return raw
