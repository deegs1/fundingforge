"""Normalizer (plain code): RawCapture -> draft form record.

Every decision the page structure can settle is made here, the same way for any
portal: item kinds and field types, limits from attributes, counters and text,
option lists, order, sections, pages, conditions, and scaffolding removal.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit

from ulid import ULID

from . import __version__
from .schema import (
    DEFAULT_TIER_REASON, CensusEntry, Condition, DomRef, EditorialDecision, Excluded, FormRecord, Item, Limit,
    Option, Org, Page, Provenance, Repeatable, Section, UploadRules, Verification,
)

# ----------------------------------------------------------------- patterns
LIMIT_PATTERNS = [
    # range: 250 to 500 words
    (re.compile(r"\b([\d,]+)\s*(?:-|to|–|—)\s*([\d,]+)\s+(words?|characters?|chars?)\b", re.I), "range"),
    # Limit your response to 500 words / maximum of 2,000 characters / up to 300 words / no more than ...
    (re.compile(r"\b(?:maximum|max\.?|limit(?:ed)?(?:\s+(?:your\s+\w+\s+)?to)?|up\s+to|no\s+more\s+than|not\s+to\s+exceed|at\s+most|cannot\s+exceed|should\s+not\s+exceed)\s+(?:of\s+)?([\d,]+)\s+(words?|characters?|chars?)\b", re.I), "max"),
    # 500 words maximum / 500-word limit / (500 words) / 2,000 characters or less
    (re.compile(r"\b([\d,]+)[\s-]+(words?|characters?|chars?)\s*(?:max(?:imum)?|limit|or\s+less|or\s+fewer|\))", re.I), "max"),
    (re.compile(r"\(\s*([\d,]+)\s+(words?|characters?|chars?)\s*\)", re.I), "max"),
    # minimum of 100 words
    (re.compile(r"\b(?:minimum|min\.?|at\s+least)\s+(?:of\s+)?([\d,]+)\s+(words?|characters?|chars?)\b", re.I), "min"),
]
COUNTER_PAT = re.compile(r"^\s*(?:[\d,]+\s*(?:/|of)\s*([\d,]+)|([\d,]+)\s+(characters?|words?)\s+(?:remaining|left))\s*(words?|characters?|chars?)?", re.I)

SCAFFOLD_RULES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b\d{1,3}\s*%\s*(complete|completed|done)\b|\bprogress\b.*\d+\s*%", re.I), "status_indicator"),
    (re.compile(r"^(last\s+(saved|edited|modified|updated)|saved\s+at|draft\s+saved|autosaved?|all\s+changes\s+saved|changes\s+saved)", re.I), "status_indicator"),
    (re.compile(r"\blast\s+edited\s+by\b", re.I), "status_indicator"),
    (re.compile(r"^(showing\s+\d+\s+(of|to)\s+\d+|page\s+\d+\s+of\s+\d+|\d+\s+of\s+\d+\s+(records|results|items))", re.I), "record_count"),
    (re.compile(r"^welcome(\s+back)?\b", re.I), "welcome_text"),
    (re.compile(r"(fields?\s+marked\s+(with\s+)?(an\s+)?(\*|asterisk)|^\*\s*(indicates|denotes)\s+(a\s+)?required|^required\s+fields?\b|indicates\s+a\s+required\s+field)", re.I), "required_notice"),
    (re.compile(r"\bcookies?\b.*\b(accept|policy|consent)\b", re.I), "other"),
    (re.compile(r"^\s*\d+\s*/\s*\d+\s*$|\b(characters?|words?)\s+(remaining|left)\b", re.I), "other"),
]

CONTACT_WORDS = re.compile(r"^(full\s+)?(first\s+|last\s+)?name$|^(job\s+)?title$|^position$|^e-?mail(\s+address)?$|^(phone|telephone)(\s+number)?$|^(mobile|cell)(\s+phone)?$|^(street\s+)?address(\s+line\s+\d)?$|^city$|^state$|^zip(\s+code)?$|^postal\s+code$|^salutation$|^prefix$|^suffix$|^organization$|^ext(ension)?\.?$", re.I)
CONTACT_CORE = {"name", "title", "email", "phone"}
SIGNATURE = re.compile(r"\bsignature\b|\bsign\s+here\b|\btyped\s+name\b.*\bsign", re.I)

SHORT_TYPES = {"short_text", "number", "currency", "percent", "date", "email", "phone", "url"}


def clean_label(text: str) -> tuple[str, bool]:
    """Strip scaffolding (asterisks, '(required)'). Returns (label, had_required_marker)."""
    t = re.sub(r"\s+", " ", (text or "").replace(" ", " ")).strip()
    req = False
    new = re.sub(r"\s*\*+\s*$", "", t)
    new = re.sub(r"^\s*\*+\s*", "", new)
    new = re.sub(r"\s*\((required|req\.?)\)\s*$", "", new, flags=re.I)
    new = re.sub(r"\s+required$", "", new, flags=re.I) if re.search(r"\s+required$", new, re.I) and len(new) > 12 else new
    if new != t:
        req = True
    return new.strip(), req


def norm_key(s: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def short_name(full: str) -> str:
    stop = {"the", "of", "and", "for", "community", "foundation", "fund", "trust", "inc", "corporation", "corp", "charitable"}
    words = [w for w in re.split(r"[^A-Za-z0-9]+", full or "") if w]
    keep = [w for w in words if w.lower() not in stop] or words
    return "".join(w[0].upper() + w[1:] for w in keep) or "Funder"


def slug(s: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", (s or "").lower())).strip("-")


def strip_url(u: Optional[str]) -> Optional[str]:
    if not u:
        return None
    p = urlsplit(u)
    # keep only non-personal query keys commonly used to identify a form
    keep = [kv for kv in p.query.split("&") if kv.split("=")[0].lower() in {"urlkey", "formid", "form", "id"}]
    return urlunsplit((p.scheme, p.netloc, p.path, "&".join(keep), ""))


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _unit(u: str) -> str:
    return "words" if u.lower().startswith("word") else "characters"


def limits_from_text(text: str, source: str) -> list[dict]:
    out = []
    if not text:
        return out
    for pat, kind in LIMIT_PATTERNS:
        for m in pat.finditer(text):
            g = m.groups()
            if kind == "range":
                out.append({"unit": _unit(g[2]), "min": _num(g[0]), "max": _num(g[1]), "source": source, "evidence": m.group(0).strip()})
            elif kind == "min":
                out.append({"unit": _unit(g[1]), "min": _num(g[0]), "max": None, "source": source, "evidence": m.group(0).strip()})
            else:
                out.append({"unit": _unit(g[1]), "min": None, "max": _num(g[0]), "source": source, "evidence": m.group(0).strip()})
        if out:
            break  # first pattern family that matches wins; avoids double counting
    return out


# ------------------------------------------------------------- normalizer
@dataclass
class ItemCtx:
    covers: list[str] = field(default_factory=list)  # census selectors this item accounts for
    blocks: list[dict] = field(default_factory=list)  # raw blocks used
    limit_candidates: list[dict] = field(default_factory=list)
    raw_option_count: Optional[int] = None
    doc_pos: tuple = (0, 0)
    page_order: int = 0


@dataclass
class Normalized:
    record: FormRecord
    item_ctx: dict[str, ItemCtx]
    excluded_covers: dict[int, list[str]]
    raw: dict
    pending_text_items: list[str] = field(default_factory=list)


class _Builder:
    def __init__(self, raw: dict):
        self.raw = raw
        self.items: list[Item] = []
        self.ctx: dict[str, ItemCtx] = {}
        self.sections: list[Section] = []
        self.section_containers: dict[str, str] = {}  # section_id -> hidden/conditional container selector
        self.excluded: list[Excluded] = []
        self.excluded_covers: dict[int, list[str]] = {}
        self.decisions: list[tuple[tuple, EditorialDecision]] = []
        self.asterisk_count = 0
        self.n_item = 0
        self.n_sec = 0
        self.item_keys: dict[str, str] = {}  # normalized name/id -> item_id
        self.item_options: dict[str, list[Option]] = {}

    # --------------------------------------------------------- helpers
    def new_section(self, title: str, page_id: str, parent: Optional[str] = None) -> Section:
        self.n_sec += 1
        s = Section(section_id=f"s{self.n_sec}", title=title, page_id=page_id, order=self.n_sec, parent_section_id=parent)
        self.sections.append(s)
        return s

    def exclude(self, text: str, selector: str, page_id: str, reason: str, covers: list[str] | None = None, rule_or_model="rule"):
        self.excluded.append(Excluded(text=text[:200], dom_ref=DomRef(page_id=page_id, selector=selector or ""), reason=reason, rule_or_model=rule_or_model))
        self.excluded_covers[len(self.excluded) - 1] = covers or []

    def decide(self, pos: tuple, action: str, item_ids: list[str], reason: str, text: str):
        self.decisions.append((pos, EditorialDecision(action=action, item_ids=item_ids, reason=reason, rendered_text=text)))

    def add_item(self, section: Section, block: dict, page_order: int, **kw) -> Item:
        self.n_item += 1
        iid = f"i{self.n_item}"
        attrs = {k: v for k, v in (block.get("attrs") or {}).items() if k in ("maxlength", "minlength", "name", "data-question-id", "accept")}
        item = Item(item_id=iid, section_id=section.section_id, order=self.n_item,
                    dom_ref=DomRef(page_id=block.get("page_id"), selector=block.get("selector", ""), attrs=attrs), **kw)
        self.items.append(item)
        self.ctx[iid] = ItemCtx(blocks=[block], doc_pos=(page_order, block.get("doc_index", 0)), page_order=page_order)
        for k in (block.get("name"), block.get("id"), block.get("selector")):
            if k:
                self.item_keys.setdefault(norm_key(k), iid)
                self.item_keys.setdefault(norm_key(k.lstrip("#")), iid)
        for s in block.get("member_selectors") or []:
            self.item_keys.setdefault(norm_key(s), iid)
        return item

    # ------------------------------------------------------- field typing
    @staticmethod
    def field_type(block: dict, label: str) -> tuple[str, str]:
        c = block["control"]
        lab = label.lower()
        if c in ("textarea", "richtext"):
            return "question", "long_text"
        if c in ("radio_group", "radiogroup"):
            return "question", "radio"
        if c in ("select", "combobox", "listbox"):
            return "question", "dropdown"
        if c in ("checkbox_group", "multiselect"):
            return "question", "checkbox_group"
        if c == "checkbox":
            return "field", "single_checkbox"
        if c == "file":
            return "upload", "file_upload"
        if SIGNATURE.search(lab):
            return "field", "signature"
        if c == "email" or re.search(r"\be-?mail\b", lab):
            return "field", "email"
        if c == "tel" or re.search(r"\b(phone|telephone|fax)\b", lab):
            return "field", "phone"
        if c == "url" or re.search(r"\b(website|url|web\s+address)\b", lab):
            return "field", "url"
        if c in ("date", "datetime-local", "month") or re.search(r"\bdate\b", lab):
            return "field", "date"
        if re.search(r"\$|\bamount\b|\bbudget\b|\bcost\b|\bdollars?\b|\bfunding\s+request", lab):
            return "field", "currency"
        if "%" in lab or re.search(r"\bpercent(age)?\b", lab):
            return "field", "percent"
        if c in ("number", "range"):
            return "field", "number"
        if re.search(r"\baddress\b", lab):
            return "field", "address"
        return "field", "short_text"

    # ------------------------------------------------------------ limits
    def collect_limits(self, block: dict, label_raw: str, guidance_texts: list[tuple[str, str]], ftype: str) -> tuple[list[Limit], list[dict], list[str]]:
        cands: list[dict] = []
        attrs = block.get("attrs") or {}
        if ftype in ("long_text", "short_text", "address", "email", "url", "phone"):
            if attrs.get("maxlength") and attrs["maxlength"].isdigit() and int(attrs["maxlength"]) > 0:
                cands.append({"unit": "characters", "max": float(attrs["maxlength"]), "min": None, "source": "attribute", "evidence": f"{block.get('control') if block.get('control') == 'textarea' else 'input'} maxlength={attrs['maxlength']}"})
            if attrs.get("minlength") and attrs["minlength"].isdigit() and int(attrs["minlength"]) > 0:
                cands.append({"unit": "characters", "max": None, "min": float(attrs["minlength"]), "source": "attribute", "evidence": f"minlength={attrs['minlength']}"})
        v = block.get("validator")
        if v and v.get("n"):
            sub = v.get("subtype")
            # Google Forms length validators (belief): 202 = max chars, 203 = min chars
            if sub == 203:
                cands.append({"unit": "characters", "min": float(v["n"]), "max": None, "source": "validator_config", "evidence": f"validator {sub} n={v['n']}"})
            else:
                cands.append({"unit": "characters", "max": float(v["n"]), "min": None, "source": "validator_config", "evidence": f"validator {sub} n={v['n']}"})
        counter = block.get("counter")
        if counter and counter.get("text"):
            m = COUNTER_PAT.match(counter["text"])
            if m:
                n = m.group(1) or m.group(2)
                unit = _unit(m.group(4) or m.group(3) or ("words" if "word" in counter["text"].lower() else "characters"))
                if n and _num(n) > 0:
                    cands.append({"unit": unit, "max": _num(n), "min": None, "source": "counter_text", "evidence": counter["text"]})
        for ml in block.get("model_limits") or []:
            cands.append({"unit": ml["unit"], "max": ml.get("max"), "min": ml.get("min"), "source": "model_read", "evidence": ml.get("evidence", "")})
        if block.get("limit_source_override"):
            for c in cands:
                if c["source"] == "attribute":
                    c["source"] = block["limit_source_override"]
        cands += limits_from_text(label_raw, "label_text")
        for gtext, _sel in guidance_texts:
            cands += limits_from_text(gtext, "guidance_text")

        # choose shown value per unit: visible text beats counter beats attribute
        rank = {"label_text": 0, "guidance_text": 0, "model_read": 1, "pdf_field": 1, "counter_text": 2, "validator_config": 3, "attribute": 3}
        flags: list[str] = []
        limits: list[Limit] = []
        visible_units = {c["unit"] for c in cands if c["source"] in ("label_text", "guidance_text", "counter_text")}
        by_unit: dict[str, list[dict]] = {}
        for c in cands:
            by_unit.setdefault(c["unit"], []).append(c)
        hidden_conflicts: list[str] = []
        for unit in ("words", "characters"):
            cs = by_unit.get(unit)
            if not cs:
                continue
            cs.sort(key=lambda c: rank[c["source"]])
            if visible_units and unit not in visible_units:
                # only a hidden attribute in this unit while the applicant sees another unit
                hidden_conflicts += [f"{c['source']}: {int(c['max'] or c['min'])} {unit} ({c['evidence']})" for c in cs]
                continue
            best = dict(cs[0])
            # merge a min from another source of the same unit
            if best.get("min") is None:
                for c in cs[1:]:
                    if c.get("min") is not None and c.get("max") is None:
                        best["min"] = c["min"]
            others = [c for c in cs[1:] if c.get("max") is not None and best.get("max") is not None and c["max"] != best["max"]]
            conflict = "; ".join(f"{c['source']}: {int(c['max'])} {unit} ({c['evidence']})" for c in others) or None
            if best.get("max") is None and best.get("min") is None:
                continue
            if conflict:
                flags.append("limit_conflict")
            limits.append(Limit(unit=unit, max=best.get("max"), min=best.get("min"), source=best["source"], evidence=best["evidence"], conflict=conflict))
        if hidden_conflicts and limits:
            limits[0].conflict = "; ".join(filter(None, [limits[0].conflict] + hidden_conflicts))
            flags.append("limit_conflict")
        return limits, cands, flags

    # --------------------------------------------------------- conditions
    def resolve_trigger(self, ref: Optional[str]) -> Optional[str]:
        if not ref:
            return None
        k = norm_key(ref)
        if k in self.item_keys:
            return self.item_keys[k]
        # partial: q88214 vs input[name="q88214"]
        for key, iid in self.item_keys.items():
            if k and (key.endswith(k) or k.endswith(key)) and len(key) >= 3:
                return iid
        return None

    def resolve_values(self, trigger_id: Optional[str], values: list[str]) -> list[str]:
        if not trigger_id:
            return values
        opts = self.item_options.get(trigger_id) or []
        out = []
        for v in values:
            match = next((o.label for o in opts if o.label == v), None) or next((o.label for o in opts if o.value == v), None) \
                or next((o.label for o in opts if o.label.lower() == str(v).lower()), None)
            out.append(match or v)
        return out

    def condition_from_hint(self, hint: Optional[dict]) -> Optional[Condition]:
        if not hint:
            return None
        trig = self.resolve_trigger(hint.get("trigger_ref"))
        if not trig:
            return None
        vals = self.resolve_values(trig, hint.get("values") or [])
        op = hint.get("operator") or ("any_of" if len(vals) > 1 else "equals")
        return Condition(depends_on=trig, operator=op, values=vals, source=hint.get("source", "hidden_dom_rule"), evidence=hint.get("evidence", "")[:300])

    # ---------------------------------------------------------- main pass
    def build(self) -> Normalized:
        raw = self.raw
        meta = raw.get("meta") or {}
        adapter = raw.get("adapter") or {}
        vendor = adapter.get("vendor") or adapter.get("name") or "generic_web"
        pages: list[Page] = []
        pending_section_hints: list[tuple[Section, dict]] = []
        deferred_item_hints: list[tuple[Item, dict]] = []

        for p_index, rp in enumerate(raw.get("pages") or []):
            page_id = rp.get("page_id") or f"p{p_index + 1}"
            page_order = rp.get("order") or p_index + 1
            how = rp.get("how_reached") or "auto"
            if page_id in (raw.get("not_applicable_pages") or []):
                how = "not_applicable"
            pages.append(Page(page_id=page_id, title=rp.get("title") or f"Page {page_order}", order=page_order,
                              visited=bool(rp.get("visited", True)) and how != "not_applicable", how_reached=how,
                              field_census=len(rp.get("census") or [])))
            section: Optional[Section] = None
            section_has_items = False
            heading_stack: list[tuple[int, Section]] = []
            pending_texts: list[dict] = []
            last_item: Optional[Item] = None
            blocks = rp.get("blocks") or []
            i = 0

            def ensure_section():
                nonlocal section, section_has_items
                if section is None:
                    section = self.new_section(rp.get("title") or f"Page {page_order}", page_id)
                    section_has_items = False
                return section

            def flush_texts(before_item: bool):
                nonlocal pending_texts
                for tb in pending_texts:
                    sec = ensure_section()
                    if not section_has_items:
                        sec.guidance = (sec.guidance + " " if sec.guidance else "") + tb["text"]
                        if tb.get("condition_hint") and not sec.condition:
                            pending_section_hints.append((sec, tb["condition_hint"]))
                    else:
                        it = self.add_item(sec, dict(tb, page_id=page_id), page_order, kind="instruction", label=tb["text"], field_type="display_only",
                                           evidence=["Instruction text between questions"], confidence="medium")
                        it.hidden_at_capture = not tb.get("visible", True)
                        if tb.get("condition_hint"):
                            deferred_item_hints.append((it, tb["condition_hint"]))
                pending_texts = []

            while i < len(blocks):
                b = blocks[i]
                b.setdefault("page_id", page_id)
                t = b["type"]
                if t == "heading":
                    flush_texts(False)
                    title, _ = clean_label(b["text"])
                    if b.get("form_title") or (norm_key(title) == norm_key(rp.get("title")) and b.get("level", 3) <= 1):
                        i += 1
                        continue
                    lvl = b.get("level", 3)
                    while heading_stack and heading_stack[-1][0] >= lvl:
                        heading_stack.pop()
                    parent = heading_stack[-1][1].section_id if heading_stack else None
                    # A parent heading with no items of its own and a child: keep nesting
                    section = self.new_section(title, page_id, parent)
                    section_has_items = False
                    heading_stack.append((lvl, section))
                    if b.get("condition_hint"):
                        pending_section_hints.append((section, b["condition_hint"]))
                    if not b.get("visible", True):
                        section.trigger_unknown = True  # cleared when a rule is found
                        self.section_containers[section.section_id] = b.get("hidden_container") or (b.get("condition_hint") or {}).get("container") or ""
                    elif b.get("condition_hint"):
                        self.section_containers[section.section_id] = b["condition_hint"].get("container") or ""
                    i += 1
                    continue
                if t == "text":
                    reason = b.get("scaffold_hint")
                    if not reason:
                        for pat, r in SCAFFOLD_RULES:
                            if pat.search(b["text"]):
                                reason = r
                                break
                    if not reason and b.get("in_nav"):
                        reason = "navigation"
                    if reason:
                        self.exclude(b["text"], b.get("selector", ""), page_id, reason)
                        i += 1
                        continue
                    # text equal to the legend of the next control group is a label, not content
                    nxt = blocks[i + 1] if i + 1 < len(blocks) else None
                    if nxt and nxt.get("type") == "control" and nxt.get("group") and norm_key(nxt["group"].get("legend")) == norm_key(b["text"]):
                        i += 1
                        continue
                    pending_texts.append(b)
                    i += 1
                    continue

                # ----------------------------------------------- controls
                # gather runs for contact blocks and tables
                run = [b]
                if b.get("table"):
                    j = i + 1
                    while j < len(blocks) and blocks[j].get("type") == "control" and (blocks[j].get("table") or {}).get("selector") == b["table"]["selector"]:
                        run.append(blocks[j])
                        j += 1
                    if len(run) > 1:
                        label = b["table"].get("caption") or (pending_texts.pop()["text"] if pending_texts else "Table")
                        if pending_texts and norm_key(pending_texts[-1]["text"]) == norm_key(label):
                            pending_texts.pop()
                        flush_texts(True)
                        sec = ensure_section()
                        cols = b["table"].get("columns") or []
                        rows = []
                        for r in run:
                            rl = (r.get("table") or {}).get("row_label")
                            if rl and rl not in rows:
                                rows.append(rl)
                        if rows and len(cols) > 1:
                            cols = cols[1:]
                        lab, req = clean_label(label)
                        it = self.add_item(sec, b, page_order, kind="table", label=lab, field_type="table", table_columns=cols, table_rows=rows or None,
                                           evidence=[f"{len(run)} inputs in one table"], required=None)
                        self.ctx[it.item_id].covers = [r["selector"] for r in run]
                        self.ctx[it.item_id].blocks = run
                        it.hidden_at_capture = not b.get("visible", True)
                        if b.get("condition_hint"):
                            deferred_item_hints.append((it, b["condition_hint"]))
                        section_has_items = True
                        last_item = it
                        i = j
                        continue
                grp = b.get("group")
                if grp and grp.get("selector"):
                    j = i + 1
                    while j < len(blocks) and blocks[j].get("type") == "control" and (blocks[j].get("group") or {}).get("selector") == grp["selector"]:
                        run.append(blocks[j])
                        j += 1
                    parts = [clean_label(r["label"])[0] for r in run]
                    words = {re.sub(r"^(first|last|full)\s+", "", p.lower()).replace("e-mail", "email").replace("telephone", "phone").split(" ")[0] for p in parts}
                    contactish = sum(1 for p in parts if CONTACT_WORDS.match(p))
                    if len(run) >= 2 and contactish >= len(run) - 1 and len(words & CONTACT_CORE) >= 2:
                        legend = grp.get("legend") or (pending_texts.pop()["text"] if pending_texts else "Contact")
                        if pending_texts and norm_key(pending_texts[-1]["text"]) == norm_key(legend):
                            pending_texts.pop()
                        flush_texts(True)
                        sec = ensure_section()
                        lab, req = clean_label(legend)
                        if req:
                            self.asterisk_count += 1
                        # profile-filled subfields are excluded, not rendered
                        kept = [r for r in run if not r.get("prefilled")]
                        for r in run:
                            if r.get("prefilled"):
                                self.exclude(clean_label(r["label"])[0], r["selector"], page_id, "autofilled", [r["selector"]])
                        it = self.add_item(sec, b, page_order, kind="contact_block", label=lab, field_type="contact",
                                           contact_parts=[clean_label(r["label"])[0] for r in kept], required=req or None,
                                           evidence=[f"{len(run)} inputs under one label: " + ", ".join(parts)])
                        it.dom_ref.selector = grp["selector"]
                        self.ctx[it.item_id].covers = [r["selector"] for r in kept]
                        self.ctx[it.item_id].blocks = run
                        it.hidden_at_capture = not b.get("visible", True)
                        if b.get("condition_hint"):
                            deferred_item_hints.append((it, b["condition_hint"]))
                        self.decide((page_order, b.get("doc_index", 0)), "expanded", [it.item_id], "Contact entry",
                                    f"Expanded {lab} into {_join_and(it.contact_parts or [])}.")
                        section_has_items = True
                        last_item = it
                        i = j
                        continue
                    run = [b]

                # single control ------------------------------------------
                label_raw = b.get("label") or ""
                if not label_raw and pending_texts:
                    label_raw = pending_texts.pop()["text"]
                label, req_marker = clean_label(label_raw)
                if req_marker:
                    self.asterisk_count += 1
                # "Other, please specify" text box belongs to the option before it
                if last_item and last_item.options and b["control"] in ("text",) and b.get("group") and \
                        any(norm_key(o.label) == norm_key(label) or (o.has_text_box and norm_key(label).startswith("other")) for o in last_item.options):
                    for o in last_item.options:
                        if norm_key(o.label) == norm_key(label) or norm_key(o.label).startswith("other"):
                            o.has_text_box = True
                    self.ctx[last_item.item_id].covers.append(b["selector"])
                    self.decide((page_order, b.get("doc_index", 0)), "merged", [last_item.item_id], "Other text box",
                                f'Merged the "{label}" text box into the options for "{last_item.label}".')
                    i += 1
                    continue
                if b.get("prefilled"):
                    self.exclude(label or "(unlabeled field)", b["selector"], page_id, "autofilled", [b["selector"]])
                    i += 1
                    continue
                flush_texts(True)
                sec = ensure_section()
                kind, ftype = self.field_type(b, label)
                guidance_parts = [(h["text"], h.get("selector")) for h in (b.get("help") or [])] + \
                                 [(n["text"], n.get("selector")) for n in (b.get("nearby") or []) if not COUNTER_PAT.match(n["text"])]
                limits, cands, lflags = self.collect_limits(b, label_raw, guidance_parts, ftype)
                options: list[Option] = []
                raw_opts = b.get("options") or []
                for o in raw_opts:
                    if o.get("placeholder"):
                        continue
                    options.append(Option(label=o["label"], value=o.get("value"), order=len(options) + 1, has_text_box=bool(o.get("has_text_box"))))
                attrs = b.get("attrs") or {}
                required = True if ("required" in attrs or attrs.get("aria-required") == "true" or req_marker) else None
                evidence = []
                if limits:
                    evidence += [l.evidence for l in limits]
                if options:
                    evidence.append(f"{len(options)} options from {b.get('options_source')}")
                flags = list(lflags)
                if ftype == "long_text" and not limits:
                    flags.append("no_limit_found")
                    evidence.append("No maxlength, no counter, no limit text found")
                if ftype in ("dropdown", "radio", "checkbox_group") and not options:
                    flags.append("options_not_visible")
                upload_rules = None
                if ftype == "file_upload":
                    accept = attrs.get("accept")
                    types = [t.strip() for t in accept.split(",")] if accept else []
                    size = None
                    count = None
                    for gtext, _ in guidance_parts:
                        m = re.search(r"([\d.]+)\s*(KB|MB|GB)\b", gtext, re.I)
                        if m:
                            size = f"{m.group(1)} {m.group(2).upper()}"
                        m = re.search(r"up\s+to\s+(\d+)\s+files?", gtext, re.I)
                        if m:
                            count = int(m.group(1))
                    upload_rules = UploadRules(file_types=types, size_limit=size, count=count)
                guidance = " ".join(g for g, _ in guidance_parts) or None
                it = self.add_item(sec, b, page_order, kind=kind, label=label or "(unlabeled field)", guidance=guidance, field_type=ftype,
                                   required=required, limits=limits, options=options,
                                   options_source=b.get("options_source") if options else None,
                                   multi_select=bool(b.get("multiple")) or b["control"] == "multiselect",
                                   upload_rules=upload_rules, evidence=evidence, flags=flags)
                if not label:
                    it.flags.append("label_missing")
                if b.get("repeatable"):
                    it.repeatable = Repeatable(max=b["repeatable"].get("max"))
                c = self.ctx[it.item_id]
                c.covers = [b["selector"]]
                c.limit_candidates = cands
                c.raw_option_count = len([o for o in raw_opts if not o.get("placeholder")]) if raw_opts else None
                it.hidden_at_capture = not b.get("visible", True)
                self.item_options[it.item_id] = options
                if b.get("condition_hint"):
                    deferred_item_hints.append((it, b["condition_hint"]))
                section_has_items = True
                last_item = it
                if "no_limit_found" in it.flags:
                    self.decide((page_order, b.get("doc_index", 0)), "missing_limit", [it.item_id], "No limit on form",
                                f'No limit marker added for "{it.label}" because the form states no limit.')
                i += 1
            flush_texts(True)

        # --------------------------------------------------- conditions
        # Layer 1: parsed form definition (adapter.readFormDefinition)
        pdef = raw.get("parsed_definition") or {}
        for rule in pdef.get("rules") or []:
            tgt = rule.get("target") or {}
            trig = self.resolve_trigger((rule.get("trigger") or {}).get("ref")) or self._item_by_label((rule.get("trigger") or {}).get("label"))
            if not trig:
                continue
            cond = Condition(depends_on=trig, operator=rule.get("operator") or "equals", values=self.resolve_values(trig, rule.get("values") or []),
                             source="form_definition", evidence=(rule.get("evidence") or "")[:300])
            if tgt.get("container_title"):
                for s in self.sections:
                    if norm_key(s.title) == norm_key(tgt["container_title"]):
                        s.condition = cond
                        s.trigger_unknown = False
            elif tgt.get("label"):
                it = self._item_by_label(tgt["label"])
                if it:
                    self.item(it).condition = cond

        # Layer 2: hidden DOM rules
        for sec, hint in pending_section_hints:
            if sec.condition:
                continue
            cond = self.condition_from_hint(hint)
            if cond:
                sec.condition = cond
                sec.trigger_unknown = False
        for it, hint in deferred_item_hints:
            if it.condition:
                continue
            sec = next(s for s in self.sections if s.section_id == it.section_id)
            cont = self.section_containers.get(sec.section_id)
            if sec.condition and cont and hint.get("container") == cont:
                continue  # covered by the section's condition
            cond = self.condition_from_hint(hint)
            if cond:
                it.condition = cond
        # Layer 3: question list / print views (read only; never counted as form pages)
        for fv in raw.get("full_views") or []:
            self.merge_full_view(fv)
        # Layer 4: probe results
        for r in (raw.get("probe") or {}).get("results") or []:
            tid = self.resolve_trigger(r.get("target_selector"))
            trig = self.resolve_trigger(r.get("trigger_selector"))
            if not tid or not trig:
                continue
            it = self.item(tid)
            if it.condition:
                continue
            sec = next(s for s in self.sections if s.section_id == it.section_id)
            cond = Condition(depends_on=trig, operator="equals", values=[r.get("value_label")], source="probe",
                             evidence=f'Probe: setting "{self.item(trig).label}" to "{r.get("value_label")}" revealed this item')
            if sec.trigger_unknown and all(x.hidden_at_capture for x in self.items if x.section_id == sec.section_id):
                sec.condition = cond
                sec.trigger_unknown = False
            else:
                if it.condition and it.condition.depends_on == trig:
                    it.condition.values.append(r.get("value_label"))
                else:
                    it.condition = cond

        # items hidden at capture with no condition: trigger unknown
        for it in self.items:
            sec = next(s for s in self.sections if s.section_id == it.section_id)
            if it.hidden_at_capture and not it.condition and not sec.condition:
                if sec.trigger_unknown and all(x.hidden_at_capture for x in self.items if x.section_id == sec.section_id):
                    continue  # section-level unknown
                it.flags.append("trigger_unknown")
        # a hidden heading whose items are visible is not conditional
        for sec in self.sections:
            if sec.trigger_unknown and not sec.condition:
                its = [x for x in self.items if x.section_id == sec.section_id]
                if its and not all(x.hidden_at_capture for x in its):
                    sec.trigger_unknown = False

        # editorial: conditionals
        for sec in self.sections:
            first = next((x for x in self.items if x.section_id == sec.section_id), None)
            pos = self.ctx[first.item_id].doc_pos if first else (99, 0)
            if sec.condition:
                trig = self.item(sec.condition.depends_on)
                self.decide(pos, "marked_conditional", [x.item_id for x in self.items if x.section_id == sec.section_id], _cond_reason(sec.condition),
                            f'Kept {sec.title} and marked it conditional on {_values_phrase(sec.condition)} to "{trig.label}".')
            elif sec.trigger_unknown:
                self.decide(pos, "marked_conditional", [x.item_id for x in self.items if x.section_id == sec.section_id], "Hidden at capture; trigger not found",
                            f"Kept {sec.title}, which was hidden at capture, and marked it conditional; the triggering answer was not found.")
        for it in self.items:
            if it.condition:
                trig = self.item(it.condition.depends_on)
                self.decide(self.ctx[it.item_id].doc_pos, "marked_conditional", [it.item_id], _cond_reason(it.condition),
                            f'Kept "{it.label}" and marked it conditional on {_values_phrase(it.condition)} to "{trig.label}".')
            elif "trigger_unknown" in it.flags and "full_view_only" in it.flags:
                self.decide(self.ctx[it.item_id].doc_pos, "marked_conditional", [it.item_id], "Found only in the question list view",
                            f'Added "{it.label}" from the question list view (it was not shown on the form pages) and marked it conditional; the triggering answer was not found.')
            elif "trigger_unknown" in it.flags:
                self.decide(self.ctx[it.item_id].doc_pos, "marked_conditional", [it.item_id], "Hidden at capture; trigger not found",
                            f'Kept "{it.label}", which was hidden at capture, and marked it conditional; the triggering answer was not found.')

        # drop empty sections (headings with nothing under them), keeping nesting parents
        used = {x.section_id for x in self.items} | {s.parent_section_id for s in self.sections if s.parent_section_id}
        for s in list(self.sections):
            if s.section_id not in used:
                if s.guidance:
                    # guidance with no questions becomes an instruction item
                    used.add(s.section_id)
                    self.n_item += 1
                    it = Item(item_id=f"i{self.n_item}", section_id=s.section_id, order=self.n_item, kind="instruction", label=s.guidance,
                              field_type="display_only", dom_ref=DomRef(page_id=s.page_id, selector=""), evidence=["Section text with no questions"], confidence="medium")
                    s.guidance = None
                    self.items.append(it)
                    self.ctx[it.item_id] = ItemCtx(doc_pos=(99, 0))
                    continue
                self.sections.remove(s)
        for n, s in enumerate(self.sections, 1):
            s.order = n

        # editorial: grouped omissions
        omitted = {}
        for e in self.excluded:
            omitted.setdefault(e.reason, []).append(e)
        if self.asterisk_count:
            self.exclude(f"Required-field asterisks on {self.asterisk_count} questions", "", None, "asterisk")
        texts = {
            "autofilled": lambda es: (f"Omitted the auto-filled {es[0].text} field." if len(es) == 1 else
                                      f"Omitted {len(es)} auto-filled organization profile fields: {', '.join(e.text for e in es)}."),
            "status_indicator": lambda es: "Omitted portal status text (progress and save indicators).",
            "required_notice": lambda es: "Omitted the required-field notice.",
            "welcome_text": lambda es: "Omitted portal welcome text.",
            "record_count": lambda es: "Omitted record counts and page numbers.",
            "portal_contact_listing": lambda es: "Omitted the portal's staff contact listing.",
            "navigation": lambda es: "Omitted portal navigation text.",
            "other": lambda es: f"Omitted {len(es)} other portal text element{'s' if len(es) > 1 else ''}.",
        }
        for reason, es in omitted.items():
            if reason in texts:
                self.decide((0, 0), "omitted", [], {"autofilled": "Auto-filled organization profile values"}.get(reason, reason.replace("_", " ")), texts[reason](es))

        # renumber items in form order (pages, then document position)
        order_index = {it.item_id: n for n, it in enumerate(sorted(self.items, key=lambda x: (self.ctx[x.item_id].doc_pos, x.order)), 1)}
        for it in self.items:
            it.order = order_index[it.item_id]
        self.items.sort(key=lambda x: x.order)

        # census mapping
        mapping: list[CensusEntry] = []
        cover_index: dict[str, str] = {}
        for it in self.items:
            for sel in self.ctx[it.item_id].covers:
                cover_index.setdefault(sel, it.item_id)
        for n, sels in self.excluded_covers.items():
            for sel in sels:
                cover_index.setdefault(sel, f"excluded:{n}")
        for rp in raw.get("pages") or []:
            for c in rp.get("census") or []:
                mapping.append(CensusEntry(selector=c["selector"], page_id=c.get("page_id") or rp.get("page_id"), maps_to=cover_index.get(c["selector"])))

        # provenance
        funder = meta.get("funder_name") or "Unknown Funder"
        short = re.sub(r"[^A-Za-z0-9]", "", meta.get("funder_short_name") or "") or short_name(funder)
        kind = meta.get("form_kind") or "application"
        opp = meta.get("opportunity_name") or raw.get("title") or "Application"
        tier = meta.get("access_tier") or "private"
        if meta.get("invite_only"):
            tier = "never_share"
        source_type = meta.get("source_type") or ("google_form" if vendor == "google_forms" else "portal_dom")
        prov = Provenance(
            funder_name=funder, funder_short_name=short, opportunity_name=opp, form_kind=kind,
            portal_vendor=vendor if vendor in ("blackbaud_grantmaking", "foundant_glm", "submittable", "google_forms", "generic_web") else "none",
            source_type=source_type, url=strip_url(raw.get("url")),
            capture_date=raw.get("finished_at") or datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            capturing_org=Org(**(meta.get("capturing_org") or {"org_id": "org_001", "name": "FundingForge"})),
            account_holder_org=meta.get("account_holder_org"), captured_by_user=meta.get("captured_by_user") or "Diego",
            access_tier=tier, tier_reason=meta.get("tier_reason") or DEFAULT_TIER_REASON[tier],
            tool_version=__version__, adapter_name=adapter.get("name") or "none", adapter_version=adapter.get("version") or "0",
            snapshot_ref="snapshots/p1.html.gz",
        )
        fw = raw.get("firewall") or {}
        rc = (raw.get("reload_check") or {}).get("status") or "skipped"
        record = FormRecord(
            record_id=str(ULID()), form_key=f"{short.lower()}-{slug(opp)}-{kind}", provenance=prov,
            pages=pages, sections=self.sections, items=self.items, excluded=self.excluded,
            verification=Verification(census_total=len(mapping), items_total=len(self.items), excluded_total=len(self.excluded),
                                      census_mapping=mapping, pages_found=len(pages), pages_visited=sum(1 for p in pages if p.visited),
                                      firewall={"writes_blocked": fw.get("writes_blocked", 0), "writes_allowed": fw.get("writes_allowed", 0)},
                                      reload_check=rc if rc in ("unchanged", "changed", "skipped") else "skipped"),
            editorial_decisions=[d for _, d in sorted(self.decisions, key=lambda x: x[0])],
        )
        return Normalized(record=record, item_ctx=self.ctx, excluded_covers=self.excluded_covers, raw=raw)

    def item(self, iid: str) -> Item:
        return next(x for x in self.items if x.item_id == iid)

    # ------------------------------------------------- layer 3 helpers
    @staticmethod
    def _fv_key(text: str) -> str:
        """Question text without trailing notes such as "(2000 characters)" or "(check all that apply)"."""
        return norm_key(re.sub(r"\s*\([^)]*\)\s*$", "", text or ""))

    def _fv_match(self, q: str, it: Item) -> bool:
        a, b = self._fv_key(q), self._fv_key(it.label)
        if not a or not b:
            return False
        if a == b or a.startswith(b) or b.startswith(a):
            return True
        ta, tb = set(a.split()), set(b.split())
        return len(ta & tb) / max(1, min(len(ta), len(tb))) >= 0.85 and abs(len(ta) - len(tb)) <= 3

    def merge_full_view(self, fv: dict) -> None:
        """Design doc Section 5, layer 3: match by label and order; add questions found only in the full view."""
        ordered = [x for x in sorted(self.items, key=lambda x: self.ctx[x.item_id].doc_pos) if x.kind != "instruction"]
        used: set[str] = set()
        prev: Optional[Item] = None
        pos = 0
        for g in fv.get("groups") or []:
            sec = next((s for s in self.sections if norm_key(s.title) == norm_key(g.get("title"))), None)
            for q in g.get("questions") or []:
                hit = next((x for x in ordered[pos:] if x.item_id not in used and self._fv_match(q, x)), None) or \
                      next((x for x in ordered if x.item_id not in used and self._fv_match(q, x)), None)
                if hit:
                    used.add(hit.item_id)
                    prev = hit
                    pos = max(pos, ordered.index(hit) + 1)
                    sec = sec or next(s for s in self.sections if s.section_id == hit.section_id)
                    continue
                label = re.sub(r"\s*\((check all that apply|select one)\)\s*$", "", q, flags=re.I).strip()
                if sec is None:
                    after = next((s for s in self.sections if prev and s.section_id == prev.section_id), None)
                    sec = self.new_section(g.get("title") or "Additional questions", after.page_id if after else "p1")
                    if after:  # place it where its questions fall, not at the end
                        self.sections.remove(sec)
                        self.sections.insert(self.sections.index(after) + 1, sec)
                dp = self.ctx[prev.item_id].doc_pos if prev else (0, -1)
                self.n_item += 1
                new = Item(item_id=f"i{self.n_item}", section_id=sec.section_id, order=self.n_item, kind="question", label=label,
                           field_type="long_text", dom_ref=DomRef(page_id=sec.page_id, selector=""),
                           evidence=[f'Question List view: "{q}"'], confidence="low", flags=["full_view_only"], hidden_at_capture=True)
                at = self.items.index(prev) + 1 if prev else 0
                self.items.insert(at, new)
                self.ctx[new.item_id] = ItemCtx(doc_pos=(dp[0], dp[1] + 0.5), page_order=dp[0])
                prev = new
                used.add(new.item_id)
            rule = g.get("rule_text") or ""
            m = re.search(r'"([^"]+)"\s+is\s+(?:answered\s+)?(.+?)\.?$', rule)
            if sec is not None and m and not sec.condition:
                trig = self._item_by_label(m.group(1)) or next((x.item_id for x in self.items if self._fv_match(m.group(1), x)), None)
                if trig:
                    vals = [v.strip().strip('"') for v in re.split(r"\s+or\s+|,\s*", m.group(2)) if v.strip()]
                    sec.condition = Condition(depends_on=trig, operator="any_of" if len(vals) > 1 else "equals",
                                              values=self.resolve_values(trig, vals), source="full_view", evidence=rule[:300])
                    sec.trigger_unknown = False

    def _item_by_label(self, label: Optional[str]) -> Optional[str]:
        if not label:
            return None
        k = norm_key(label)
        for it in self.items:
            if norm_key(it.label) == k:
                return it.item_id
        return None


def _join_and(parts: list[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    if len(parts) == 2:
        return f"{parts[0]} and {parts[1]}"
    return ", ".join(parts[:-1]) + f", and {parts[-1]}"


def _values_phrase(c: Condition) -> str:
    if c.operator == "is_checked":
        return "a check"
    vals = c.values or ["a certain answer"]
    if len(vals) == 1:
        return f"a {vals[0]}" if len(vals[0]) < 12 else f'"{vals[0]}"'
    return " or ".join(f'"{v}"' for v in vals)


def _cond_reason(c: Condition) -> str:
    return {"form_definition": "Branch rule", "hidden_dom_rule": "Hidden rule in page", "full_view": "Stated in the question list view", "probe": "Found by trigger probe", "label_text": "Stated in label"}[c.source]


def normalize(raw: dict) -> Normalized:
    return _Builder(raw).build()
