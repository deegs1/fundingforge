"""Verifier (plain code): the Section 7 checks, item confidence, and the capture report.

Every control on every page must be accounted for, either as an item or as an
excluded entry with a reason. Each check result feeds a one-page report that
tells Diego exactly where to look.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from .judgment import JudgmentResult
from .normalizer import Normalized, norm_key
from .schema import Check, FormRecord, Item

VENDOR_LABEL = {
    "foundant_glm": "Foundant", "submittable": "Submittable", "blackbaud_grantmaking": "Blackbaud Grantmaking",
    "google_forms": "Google Forms", "generic_web": "a web page (generic adapter)", "none": "an upload",
}
SOURCE_LABEL = {"pdf_fillable": "a fillable PDF", "pdf_flat": "a flat PDF", "screenshots": "screenshots"}
UPLOAD_CAVEAT = ("This outline was made from {src}. {src_short} cannot show dropdown, checkbox, and radio options "
                 "that are not printed, hidden conditional questions, or limits not printed on the page.")
TEXT_LIMIT_SOURCES = {"label_text", "guidance_text"}


def _check(rec: FormRecord, name: str, result: str, detail: str):
    rec.verification.checks = [c for c in rec.verification.checks if c.name != name]
    rec.verification.checks.append(Check(name=name, result=result, detail=detail))


def _raw_blocks_by_selector(raw: dict) -> dict[str, dict]:
    out = {}
    for p in raw.get("pages") or []:
        heading = None
        for b in p.get("blocks") or []:
            if b["type"] == "heading":
                heading = b["text"]
            b = dict(b, _heading=heading, _page=p.get("page_id"))
            if b.get("selector"):
                out[b["selector"]] = b
            for s in b.get("member_selectors") or []:
                out.setdefault(s, b)
    return out


def _evidence_in_raw(lim, blocks: list[dict]) -> bool:
    ev = (lim.evidence or "").strip()
    if not ev:
        return False
    if lim.source in ("pdf_field", "model_read"):
        return True  # quoted from the file or the model's reading; checked against the source in upload processing
    for b in blocks:
        attrs = b.get("attrs") or {}
        if lim.source == "attribute":
            if any(f"{k}={v}" in ev for k, v in attrs.items()):
                return True
        elif lim.source == "counter_text":
            if (b.get("counter") or {}).get("text") == ev:
                return True
        elif lim.source == "validator_config":
            if b.get("validator"):
                return True
        else:
            hay = " ".join([b.get("label") or ""] + [h["text"] for h in b.get("help") or []] + [x["text"] for x in b.get("nearby") or []]
                           + [b.get("text") or ""])
            if norm_key(ev) and norm_key(ev) in norm_key(hay):
                return True
    return False


def run_checks(n: Normalized, jr: Optional[JudgmentResult] = None, counts_before: Optional[tuple[int, int]] = None) -> None:
    rec, raw = n.record, n.raw
    v = rec.verification
    is_upload = rec.provenance.source_type in ("pdf_fillable", "pdf_flat", "screenshots")
    by_sel = _raw_blocks_by_selector(raw)

    # 1 census reconciliation
    cover: dict[str, str] = {}
    for it in rec.items:
        for s in n.item_ctx.get(it.item_id).covers if it.item_id in n.item_ctx else []:
            cover.setdefault(s, it.item_id)
    for k, sels in n.excluded_covers.items():
        for s in sels:
            cover.setdefault(s, f"excluded:{k}")
    unaccounted = []
    for c in v.census_mapping:
        c.maps_to = cover.get(c.selector) if (cover.get(c.selector) or "").startswith("excluded") or cover.get(c.selector) in {i.item_id for i in rec.items} else None
        if c.maps_to is None:
            b = by_sel.get(c.selector, {})
            unaccounted.append(f'page {c.page_id}, near "{b.get("_heading") or "top of page"}": "{(b.get("label") or c.selector)[:80]}"')
    v.unaccounted = unaccounted
    v.census_total = len(v.census_mapping)
    _check(rec, "census_reconciliation", "fail" if unaccounted else "pass",
           f"{v.census_total - len(unaccounted)} of {v.census_total} controls mapped" + (": unmapped " + "; ".join(unaccounted) if unaccounted else ""))

    # 2 page coverage
    pages = rec.pages
    na = [p for p in pages if p.how_reached == "not_applicable"]
    missing = [p for p in pages if not p.visited and p.how_reached != "not_applicable"]
    fps = [p.get("fingerprint") for p in raw.get("pages") or [] if p.get("fingerprint") and p.get("visited", True)]
    dups = len(fps) != len(set(fps))
    stepper = max([p.get("stepper_count") or 0 for p in raw.get("pages") or []] or [0])
    stepper_bad = bool(stepper) and stepper != len(pages)
    v.pages_found, v.pages_visited = len(pages), sum(1 for p in pages if p.visited)
    if missing or dups or stepper_bad:
        detail = []
        if missing:
            detail.append("missing pages: " + ", ".join(p.title for p in missing))
        if dups:
            detail.append("two pages have the same fingerprint (a page visit failed)")
        if stepper_bad:
            detail.append(f"the portal's stepper shows {stepper} pages but {len(pages)} were listed (possible page not reached)")
        _check(rec, "page_coverage", "fail", "; ".join(detail))
    else:
        _check(rec, "page_coverage", "pass", f"{v.pages_visited} of {v.pages_found} pages visited" + (f"; {len(na)} marked not applicable" if na else ""))

    # 3 settled page
    unsettled = [p.get("title") or p.get("page_id") for p in raw.get("pages") or [] if p.get("visited", True) and (p.get("settled") is False or p.get("loading_visible"))]
    _check(rec, "settled_page", "warn" if unsettled else "pass", ("pages still changing at capture: " + ", ".join(unsettled)) if unsettled else "every page settled")

    # 4 options complete
    bad_opts = []
    for it in rec.items:
        if it.field_type not in ("dropdown", "radio", "checkbox_group"):
            continue
        ctx = n.item_ctx.get(it.item_id)
        if it.options_source == "dom_select" and ctx and ctx.raw_option_count is not None and ctx.raw_option_count != len(it.options):
            bad_opts.append(it)
        elif it.options_source not in ("dom_select", "dom_inputs", "form_definition", "aria_listbox", "pdf_field"):
            bad_opts.append(it)
    for it in bad_opts:
        if "options_not_verified" not in it.flags:
            it.flags.append("options_not_verified")
    _check(rec, "options_complete", "warn" if bad_opts else "pass",
           ("options not verified for " + ", ".join(i.item_id for i in bad_opts)) if bad_opts else "every option list verified")

    # 5 limit evidence: a limit can never be invented
    removed = []
    for it in rec.items:
        blocks = n.item_ctx[it.item_id].blocks if it.item_id in n.item_ctx else []
        keep = []
        for lim in it.limits:
            if (blocks or lim.source in ("pdf_field", "model_read")) and _evidence_in_raw(lim, blocks):
                keep.append(lim)
            else:
                removed.append(f"{it.item_id} ({lim.max} {lim.unit}, source {lim.source})")
                if "limit_removed" not in it.flags:
                    it.flags.append("limit_removed")
        it.limits = keep
    _check(rec, "limit_evidence", "fail" if removed else "pass",
           ("limits without a traceable source removed: " + "; ".join(removed)) if removed else "every limit has a quoted source")

    # 6 limit conflicts
    conflicts = [it for it in rec.items if any(l.conflict for l in it.limits)]
    for it in conflicts:
        if "limit_conflict" not in it.flags:
            it.flags.append("limit_conflict")
    _check(rec, "limit_conflicts", "warn" if conflicts else "pass",
           ("conflicting limit sources on " + ", ".join(i.item_id for i in conflicts)) if conflicts else "all limit sources agree")

    # 7 missing limits
    nolimit = []
    for it in rec.items:
        if it.field_type == "long_text" and not it.limits:
            if "no_limit_found" not in it.flags:
                it.flags.append("no_limit_found")
            nolimit.append(it)
    _check(rec, "missing_limits", "warn" if nolimit else "pass",
           ("long text with no limit: " + ", ".join(i.item_id for i in nolimit)) if nolimit else "every long text item has a limit")

    # 8 order
    out_of_order = []
    last = None
    for it in sorted(rec.items, key=lambda x: x.order):
        p = n.item_ctx[it.item_id].doc_pos if it.item_id in n.item_ctx else None
        if not p or p == (99, 0):
            continue
        if last is not None and p < last:
            out_of_order.append(it.item_id)
        last = p if last is None or p > last else last
    _check(rec, "order", "fail" if out_of_order else "pass", ("out of order: " + ", ".join(out_of_order)) if out_of_order else "item order matches page order")

    # 9 conditions
    ids_order = {i.item_id: i.order for i in rec.items}
    cond_problems = []
    for it in rec.items:
        sec = rec.section(it.section_id)
        if it.hidden_at_capture and not (it.condition or sec.condition or sec.trigger_unknown or "trigger_unknown" in it.flags):
            cond_problems.append(f"{it.item_id} hidden with no condition")
        for c, owner_order in ((it.condition, it.order), (sec.condition, min((x.order for x in rec.items if x.section_id == sec.section_id), default=0))):
            if c and c.depends_on:
                if c.depends_on not in ids_order:
                    cond_problems.append(f"{it.item_id} trigger {c.depends_on} missing")
                elif ids_order[c.depends_on] >= owner_order:
                    cond_problems.append(f"{it.item_id} trigger {c.depends_on} does not come earlier")
    unknowns = [s.title for s in rec.sections if s.trigger_unknown] + [i.item_id for i in rec.items if "trigger_unknown" in i.flags]
    _check(rec, "conditions", "fail" if cond_problems else ("warn" if unknowns else "pass"),
           "; ".join(cond_problems) if cond_problems else (("trigger unknown: " + ", ".join(unknowns)) if unknowns else "every conditional item has a confirmed trigger"))

    # 10 model integrity
    if jr is None or not jr.used_model:
        _check(rec, "model_integrity", "pass", "model not used (no API key, or nothing to judge); plain-code defaults")
    else:
        total_after = len(rec.items) + len(rec.excluded)
        changed = counts_before is not None and sum(counts_before) != total_after
        if not jr.accepted or changed:
            _check(rec, "model_integrity", "warn", "model response rejected after retry; plain-code defaults used: " + "; ".join(jr.errors[:5]))
        else:
            _check(rec, "model_integrity", "pass", f"model output accepted (attempt {jr.attempts}); item and excluded totals unchanged")

    # 13 portal unchanged
    fw = v.firewall
    if is_upload:
        _check(rec, "portal_unchanged", "pass", "upload: no portal involved")
    elif fw.writes_allowed or v.reload_check == "changed":
        _check(rec, "portal_unchanged", "fail", f"{fw.writes_allowed} writes allowed; reload check: {v.reload_check}")
    elif v.reload_check == "skipped":
        _check(rec, "portal_unchanged", "warn", f"{fw.writes_blocked} save attempts blocked, 0 allowed; reload check skipped")
    else:
        _check(rec, "portal_unchanged", "pass", f"{fw.writes_blocked} save attempts blocked, 0 allowed; reload check unchanged")

    assign_confidence(n)


# ------------------------------------------------------------ confidence
WARN_FLAGS = {"limit_conflict", "no_limit_found", "options_not_verified", "options_not_visible", "trigger_unknown",
              "model_judgment", "model_rejected"}
FAIL_FLAGS = {"limit_removed", "label_missing", "full_view_only"}


def assign_confidence(n: Normalized) -> None:
    rec = n.record
    generic = rec.provenance.adapter_name == "generic_web" or rec.provenance.portal_vendor == "generic_web"
    low_source = rec.provenance.source_type in ("pdf_flat", "screenshots")
    unmapped_items = set()
    for it in rec.items:
        sec = rec.section(it.section_id)
        facts_text = any(l.source in TEXT_LIMIT_SOURCES for l in it.limits)
        facts_model = any(l.source == "model_read" for l in it.limits) or it.options_source == "model_read"
        probe = (it.condition and it.condition.source == "probe") or (sec.condition and sec.condition.source == "probe")
        if generic or low_source or facts_model or (set(it.flags) & FAIL_FLAGS) or it.item_id in unmapped_items:
            it.confidence = "low"
        elif facts_text or probe or (set(it.flags) & WARN_FLAGS) or it.kind == "instruction" or sec.trigger_unknown:
            it.confidence = "medium"
        else:
            it.confidence = "high"
    hi = sum(1 for i in rec.items if i.confidence == "high")
    rec.verification.estimated_accuracy = None  # needs measured adapter accuracy from the test set
    rec.verification.estimated_accuracy_text = f"{hi} of {len(rec.items)} items high confidence"


# ---------------------------------------------------------------- report
def _reason(it: Item, rec: FormRecord) -> tuple[str, str]:
    """(what is uncertain, the one action) for a flagged item."""
    sec = rec.section(it.section_id)
    f = set(it.flags)
    if "label_missing" in f:
        return "no label was found for this field", "Find the field in the portal and add its label."
    if "limit_removed" in f:
        return "a limit was found without a traceable source and was removed", "Check the portal for a limit."
    if "limit_conflict" in f:
        lim = next((l for l in it.limits if l.conflict), it.limits[0] if it.limits else None)
        shown = f"{int(lim.max)} {lim.unit}" if lim and lim.max else "a limit"
        return f"the form shows {shown}, but another source says {lim.conflict if lim else 'otherwise'}", "Check which limit the portal enforces."
    if "options_not_verified" in f or "options_not_visible" in f:
        return "dropdown options could not be read from the page", f"Open the dropdown in the portal and compare with the {len(it.options)} options listed."
    if "full_view_only" in f:
        return ("found only in the question list view, not on the form pages, so its answer type, limit and trigger were not seen",
                "Find it in the portal and check its type, limit, and which answer reveals it.")
    if "trigger_unknown" in f:
        return "marked conditional, but the triggering answer was not found. The question was hidden at capture", "Check which answer reveals it."
    if "no_limit_found" in f:
        return "no limit found on the form", "Confirm in the portal whether a limit applies."
    if "model_rejected" in f:
        return "the model's wording judgment was rejected and plain defaults were used", "Check the wording against the portal."
    if "model_judgment" in f:
        return "the question and guidance split (or section grouping) was decided by the model", "Check the wording against the portal."
    if (it.condition and it.condition.source == "probe") or (sec.condition and sec.condition.source == "probe"):
        return "the trigger was found by the trigger finder", "Confirm the answer that reveals it."
    tl = next((l for l in it.limits if l.source in TEXT_LIMIT_SOURCES), None)
    if tl:
        return f'limit read from text ("{tl.evidence}")', "Confirm the number."
    if it.kind == "instruction":
        return "kept as instruction text", "Delete it if it is portal text rather than funder instructions."
    if rec.provenance.source_type in ("pdf_flat", "screenshots"):
        return f"read from {SOURCE_LABEL[rec.provenance.source_type]}", "Compare the wording, options, and limits with the source."
    return "captured by the generic adapter", "Compare with the form."


def _upload_affected(rec: FormRecord) -> list[str]:
    """Name the questions the upload caveat applies to, so nothing is left vague."""
    def names(items):
        q = [f'"{i.label[:60]}"' for i in items]
        return ", ".join(q[:8]) + (f", and {len(q) - 8} more" if len(q) > 8 else "")

    out = []
    if rec.provenance.source_type != "pdf_fillable":
        choice = [i for i in rec.items if i.field_type in ("dropdown", "radio", "checkbox_group")]
        if choice:
            out.append(f"Options may be incomplete for: {names(choice)}.")
    no_limit = [i for i in rec.items if i.field_type == "long_text" and not i.limits]
    if no_limit:
        out.append(f"No limit printed, so none shown, for: {names(no_limit)}. Confirm each with the funder.")
    return out


def build_report(rec: FormRecord) -> tuple[list[str], dict]:
    p = rec.provenance
    v = rec.verification
    is_upload = p.source_type in ("pdf_fillable", "pdf_flat", "screenshots")
    try:
        dt = datetime.fromisoformat(p.capture_date)
        when = dt.strftime("%B %-d, %Y at %-I:%M %p")
    except ValueError:
        when = p.capture_date
    lines: list[str] = []
    flagged = [i for i in rec.items if i.confidence in ("medium", "low")]
    flagged_sections = [s for s in rec.sections if s.trigger_unknown]
    n_check = len(flagged) + len([s for s in flagged_sections if not any(i.section_id == s.section_id for i in flagged)])
    if n_check > 10:
        cause = "Portal layout not recognized; generic adapter used" if p.adapter_name == "generic_web" else \
            ("Source is a flat PDF or screenshots, read by the model" if p.source_type in ("pdf_flat", "screenshots") else
             ("Some fields on the page could not be matched" if v.unaccounted else "Many items could not be confirmed from the page structure"))
        lines.append(f"WARNING: this capture is unreliable ({n_check} items to check). Likely cause: {cause}.")
    if is_upload:
        src = SOURCE_LABEL[p.source_type]
        src_short = "Screenshots" if p.source_type == "screenshots" else "A " + src.replace("a ", "", 1)
        lines.append(UPLOAD_CAVEAT.format(src=src, src_short=src_short))
        lines += _upload_affected(rec)
        lines += rec.report_notes
    if is_upload:
        lines.append(f"Source: {src}, processed {when}.")
    else:
        login = f" ({p.account_holder_org} login)" if p.account_holder_org else ""
        lines.append(f"Source: {VENDOR_LABEL.get(p.portal_vendor, p.portal_vendor)}, captured {when} from the applicant portal{login}.")
    n_opts = sum(1 for i in rec.items if i.options)
    n_lim = sum(len(i.limits) for i in rec.items)
    n_cond = sum(1 for s in rec.sections if s.condition or s.trigger_unknown)
    n_cond_items = sum(1 for i in rec.items if i.condition or "trigger_unknown" in i.flags)
    pl = lambda k, w: f"{k} {w}{'' if k == 1 else 's'}"
    cap = f"Captured: {pl(len(rec.sections), 'section')}, {pl(len(rec.pages), 'page')}, {pl(len(rec.items), 'item')}, {pl(n_opts, 'option list')}, {pl(n_lim, 'limit')}, {pl(n_cond, 'conditional section')}"
    if n_cond_items:
        cap += f", {pl(n_cond_items, 'conditional question')}"
    lines.append(cap + ".")
    if v.unaccounted:
        lines.append(f"Not verified: {len(v.unaccounted)} field(s) on the page are not in this outline: " + "; ".join(v.unaccounted) + ".")
    else:
        lines.append("Verified: every field on the page is in this outline or listed as omitted in the Editorial Note." if not is_upload
                     else "Verified: every field found in the file is in this outline or listed as omitted in the Editorial Note.")
    if not is_upload:
        fw = v.firewall
        if fw.writes_allowed or v.reload_check == "changed":
            lines.insert(0, f"RED WARNING: the portal may have changed. {fw.writes_allowed} write(s) were allowed; reload check: {v.reload_check}. Check the draft in the portal now.")
            lines.append(f"Portal check FAILED: {fw.writes_blocked} save attempts blocked, {fw.writes_allowed} allowed; reload check {v.reload_check}.")
        elif v.reload_check == "skipped":
            lines.append(f"Portal unchanged: {fw.writes_blocked} automatic save attempt{'s were' if fw.writes_blocked != 1 else ' was'} blocked; nothing was allowed through. The reload check was skipped.")
        else:
            lines.append(f"Portal unchanged: {fw.writes_blocked} automatic save attempt{'s were' if fw.writes_blocked != 1 else ' was'} blocked; nothing was saved or submitted.")
    lines.append("")
    # Check these, ordered by page then position
    entries = []
    page_order = {pg.page_id: pg.order for pg in rec.pages}
    qnum = {i.item_id: k for k, i in enumerate((x for x in sorted(rec.items, key=lambda x: x.order) if x.kind != "instruction"), 1)}
    seen_sections = set()
    for it in sorted(rec.items, key=lambda x: x.order):
        sec = rec.section(it.section_id)
        pg = next((pp for pp in rec.pages if pp.page_id == sec.page_id), None)
        page_txt = f"page {pg.order} ({pg.title}), " if pg and len(rec.pages) > 1 else ""
        if sec.trigger_unknown and sec.section_id not in seen_sections:
            seen_sections.add(sec.section_id)
            entries.append(((page_order.get(sec.page_id, 0), it.order - 0.5), it.item_id,
                            f"{page_txt}{sec.title}: marked conditional, but the triggering answer was not found. The section was hidden at capture; check which answer reveals it."))
        if it.confidence == "high":
            continue
        what, action = _reason(it, rec)
        num = f", question {qnum[it.item_id]}" if it.item_id in qnum else ""
        entries.append(((page_order.get(sec.page_id, 0), it.order), it.item_id, f'{page_txt}{sec.title}{num}, "{it.label[:90]}": {what}. {action}'))
    entries.sort(key=lambda e: e[0])
    lines.append(f"Check these ({len(entries)}):" if entries else "Check these: nothing.")
    for k, (_, _, txt) in enumerate(entries, 1):
        lines.append(f"{k}. {txt}")
    lines.append("")
    not_captured = [f"page {pg.title} (marked not applicable)" for pg in rec.pages if pg.how_reached == "not_applicable"]
    not_captured += [f"page {pg.title} (not visited)" for pg in rec.pages if not pg.visited and pg.how_reached != "not_applicable"]
    for c in v.checks:
        if c.name == "page_coverage" and "possible page not reached" in c.detail:
            not_captured.append("possible page not reached (" + c.detail + ")")
    lines.append("Not captured: " + ("; ".join(not_captured) if not_captured else "nothing") + ".")
    data = {
        "lines": lines,
        "check_these": [{"item_id": iid, "text": txt} for _, iid, txt in entries],
        "flagged_item_ids": [iid for _, iid, _ in entries],
        "flagged_section_ids": sorted(seen_sections),
        "checks": [c.model_dump() for c in v.checks],
        "estimated_accuracy_text": v.estimated_accuracy_text,
        "unreliable": n_check > 10,
    }
    return lines, data
