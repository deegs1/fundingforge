"""Judgment step (model). Annotates items the normalizer already found; never adds or deletes them.

Tasks (design doc Section 3, "Who decides what"):
  * split a long label into question and guidance text (wording must be preserved)
  * borderline scaffolding: instruction text the rules could not classify
  * group items into sections when a page has no headings
  * polish the wording of editorial note entries

Output must match a JSON schema and may only reference existing item IDs. A
rejected response is retried once; then plain-code defaults stand and the
affected items are flagged. Answer values never reach this step: the record
holds no answers.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .normalizer import Normalized, norm_key
from .schema import DomRef, EditorialDecision, Excluded, Section

OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "label_splits": {"type": "array", "items": {"type": "object", "properties": {
            "item_id": {"type": "string"}, "question": {"type": "string"}, "guidance": {"type": "string"}},
            "required": ["item_id", "question", "guidance"], "additionalProperties": False}},
        "scaffolding": {"type": "array", "items": {"type": "object", "properties": {
            "item_id": {"type": "string"}, "decision": {"type": "string", "enum": ["keep", "scaffolding"]},
            "reason": {"type": "string"}}, "required": ["item_id", "decision", "reason"], "additionalProperties": False}},
        "sections": {"type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"}, "first_item_id": {"type": "string"}},
            "required": ["title", "first_item_id"], "additionalProperties": False}},
        "editorial": {"type": "array", "items": {"type": "object", "properties": {
            "index": {"type": "integer"}, "text": {"type": "string"}},
            "required": ["index", "text"], "additionalProperties": False}},
    },
    "required": ["label_splits", "scaffolding", "sections", "editorial"],
    "additionalProperties": False,
}

SYSTEM = """You help turn a grant application form into a plain outline. You receive a JSON list of items already found on the form. You never add or remove items and never change limits, options, or order. You only annotate:

1. label_splits: for an item whose label holds both a question and instructions (for example "Please describe your program (include outcomes and timeline)."), give the question part and the guidance part. Together they must use the original words exactly, in order; do not reword. Skip labels that are a single question.
2. scaffolding: for each item of kind "instruction", decide "keep" (funder instructions or content the applicant needs) or "scaffolding" (portal chrome: help-desk notices, save reminders, system messages, staff contact listings). Give a short reason.
3. sections: only if needs_sections is true, propose section titles, each starting at an item ID, in form order. Use a heading text from the form if one exists nearby; otherwise a short plain title.
4. editorial: lightly polish each editorial note sentence for plain English. Keep every fact and every quoted label exactly. Return the same index.

Return only the JSON object."""


@dataclass
class JudgmentResult:
    used_model: bool = False
    accepted: bool = True
    attempts: int = 0
    errors: list[str] = field(default_factory=list)
    flagged_items: list[str] = field(default_factory=list)
    call_files: list[str] = field(default_factory=list)


def build_request(n: Normalized) -> dict:
    rec = n.record
    sections_present = {s.section_id for s in rec.sections}
    needs_sections = any(
        len([i for i in rec.items if i.section_id == s.section_id]) > 8 and s.title == next((p.title for p in rec.pages if p.page_id == s.page_id), None)
        for s in rec.sections
    ) and len(sections_present) <= len(rec.pages)
    items = []
    for it in rec.items:
        d = {"item_id": it.item_id, "kind": it.kind, "label": it.label, "field_type": it.field_type, "section_id": it.section_id}
        if it.guidance:
            d["guidance"] = it.guidance
        items.append(d)
    return {
        "funder": rec.provenance.funder_name,
        "needs_sections": needs_sections,
        "sections": [{"section_id": s.section_id, "title": s.title} for s in rec.sections],
        "items": items,
        "editorial": [{"index": k, "text": d.rendered_text} for k, d in enumerate(rec.editorial_decisions)],
    }


def validate(resp: dict, n: Normalized, req: dict) -> list[str]:
    errs = []
    ids = {i.item_id for i in n.record.items}
    for s in resp.get("label_splits", []):
        if s["item_id"] not in ids:
            errs.append(f"unknown item {s['item_id']}")
            continue
        orig = n.record.item(s["item_id"]).label
        joined = norm_key(s["question"] + s["guidance"])
        if joined != norm_key(orig):
            errs.append(f"split of {s['item_id']} changes the wording")
        if not s["question"].strip():
            errs.append(f"split of {s['item_id']} has an empty question")
    for s in resp.get("scaffolding", []):
        if s["item_id"] not in ids:
            errs.append(f"unknown item {s['item_id']}")
        elif n.record.item(s["item_id"]).kind != "instruction":
            errs.append(f"scaffolding decision on non-instruction item {s['item_id']}")
    if resp.get("sections") and not req["needs_sections"]:
        errs.append("sections proposed when not requested")
    for s in resp.get("sections", []):
        if s["first_item_id"] not in ids:
            errs.append(f"unknown item {s['first_item_id']}")
    n_ed = len(n.record.editorial_decisions)
    for e in resp.get("editorial", []):
        if not 0 <= e["index"] < n_ed:
            errs.append(f"editorial index {e['index']} out of range")
            continue
        orig = n.record.editorial_decisions[e["index"]].rendered_text
        # every quoted label and every number must survive the polish
        for q in re.findall(r'"([^"]+)"', orig) + re.findall(r"\d+", orig):
            if q not in e["text"]:
                errs.append(f"editorial {e['index']} drops {q!r}")
    return errs


def apply(resp: dict, n: Normalized) -> None:
    rec = n.record
    for s in resp.get("label_splits", []):
        it = rec.item(s["item_id"])
        q, g = s["question"].strip(), s["guidance"].strip()
        if not g:
            continue
        it.label = q
        it.guidance = (g + (" " + it.guidance if it.guidance else "")).strip()
        it.evidence.append("Label split into question and guidance by the model")
        if "model_judgment" not in it.flags:
            it.flags.append("model_judgment")
    for s in resp.get("scaffolding", []):
        if s["decision"] != "scaffolding":
            continue
        it = rec.item(s["item_id"])
        rec.excluded.append(Excluded(text=it.label[:200], dom_ref=it.dom_ref or DomRef(selector=""), reason="other", rule_or_model="model"))
        rec.items = [x for x in rec.items if x.item_id != it.item_id]
        rec.editorial_decisions.append(EditorialDecision(action="omitted", item_ids=[], reason=s["reason"],
                                                         rendered_text=f'Omitted portal text "{it.label[:80]}" ({s["reason"]}).'))
    if resp.get("sections"):
        starts = {s["first_item_id"]: s["title"] for s in resp["sections"]}
        new_secs: list[Section] = []
        cur = None
        for it in rec.items:
            if it.item_id in starts or cur is None:
                old = rec.section(it.section_id)
                cur = Section(section_id=f"s{len(rec.sections) + len(new_secs) + 1}", title=starts.get(it.item_id, old.title),
                              page_id=old.page_id, order=0, condition=old.condition)
                new_secs.append(cur)
            it.section_id = cur.section_id
            if "model_judgment" not in it.flags:
                it.flags.append("model_judgment")
        for k, s in enumerate(new_secs, 1):
            s.order = k
        rec.sections = new_secs
    for e in resp.get("editorial", []):
        rec.editorial_decisions[e["index"]].rendered_text = e["text"].strip()
    rec.verification.items_total = len(rec.items)
    rec.verification.excluded_total = len(rec.excluded)


def call_model(api_key: str, model: str, req: dict, retry_note: Optional[str]) -> tuple[dict, dict]:
    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    user = "Form items:\n" + json.dumps(req, indent=1)
    if retry_note:
        user += "\n\nYour previous answer was rejected: " + retry_note + "\nFix these problems."
    params = dict(
        model=model,
        max_tokens=16000,
        system=SYSTEM,
        messages=[{"role": "user", "content": user}],
        output_config={"format": {"type": "json_schema", "schema": OUTPUT_SCHEMA}},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    resp = client.beta.messages.create(**params)
    if resp.stop_reason == "refusal":
        raise RuntimeError("model declined the request")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("model response was cut off")
    text = next(b.text for b in resp.content if b.type == "text")
    record = {"request": {k: v for k, v in params.items() if k != "output_config"}, "response": resp.to_dict()}
    return json.loads(text), record


def run(n: Normalized, api_key: Optional[str], model: str, out_dir: Optional[Path]) -> JudgmentResult:
    res = JudgmentResult()
    if not api_key:
        return res
    req = build_request(n)
    if not req["items"]:
        return res
    note = None
    for attempt in (1, 2):
        res.attempts = attempt
        try:
            data, record = call_model(api_key, model, req, note)
        except Exception as e:  # network, auth, refusal: plain-code defaults stand
            res.errors.append(f"attempt {attempt}: {type(e).__name__}: {e}")
            record, data = {"request": req, "error": str(e)}, None
        res.used_model = True
        if out_dir:
            out_dir.mkdir(parents=True, exist_ok=True)
            f = out_dir / f"judgment_{attempt:02d}.json"
            f.write_text(json.dumps(record, indent=1, default=str))
            res.call_files.append(f"model/{f.name}")
        if data is None:
            note = "the request failed"
            continue
        errs = validate(data, n, req)
        if not errs:
            apply(data, n)
            res.accepted = True
            return res
        res.errors += errs
        note = "; ".join(errs[:20])
    res.accepted = False
    # fall back: flag the items the model was asked about
    res.flagged_items = [i.item_id for i in n.record.items if i.kind == "instruction" or len(i.label) > 160]
    for i in n.record.items:
        if i.item_id in res.flagged_items and "model_rejected" not in i.flags:
            i.flags.append("model_rejected")
    return res
