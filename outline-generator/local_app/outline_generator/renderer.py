"""Renderer (plain code): form record -> house-style Word outline (design doc Section 8).

The same record always produces the same file. After writing, the style checker
and the round-trip check reopen the file; either failure stops delivery.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from docx import Document
from docx.enum.text import WD_COLOR_INDEX, WD_LINE_SPACING
from docx.oxml.ns import qn
from docx.shared import Inches, Pt

from .schema import Condition, FormRecord, Item, Limit, Section

STYLE_PROFILE = Path(__file__).resolve().parent / "style_profile.json"
DEFAULT_PROFILE = {
    "font": "Times New Roman",
    "size_pt": 12,
    "page_width_in": 8.5,
    "page_height_in": 11,
    "margins_in": {"top": 1, "bottom": 1, "left": 1, "right": 1},
    "space_before_pt": 0,
    "space_after_pt": 0,
    "marker_gap": "    ",
    "source": "design document Section 8 defaults (reference file not yet supplied)",
}
SHORT_TYPES = {"short_text", "number", "currency", "percent", "date", "email", "phone", "url"}
MARKER_RE = re.compile(r"^\[(?:at least )?[\d.]+(?: to [\d.]+)? (?:words|characters)/ {4}(?:words|characters)\]$")


def profile() -> dict:
    if STYLE_PROFILE.exists():
        return {**DEFAULT_PROFILE, **json.loads(STYLE_PROFILE.read_text())}
    return dict(DEFAULT_PROFILE)


# ------------------------------------------------------------ line model
@dataclass
class Line:
    text: str
    kind: str  # title | header | plain | marker | blank
    markers: list[str] = field(default_factory=list)  # for marker lines: each bracketed marker


def _n(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else str(x)


def marker_text(lim: Limit, gap: str = "    ") -> Optional[str]:
    if lim.max is None and lim.min is None:
        return None
    if lim.max is not None and lim.min is not None:
        num = f"{_n(lim.min)} to {_n(lim.max)}"
    elif lim.max is not None:
        num = _n(lim.max)
    else:
        num = f"at least {_n(lim.min)}"
    return f"[{num} {lim.unit}/{gap}{lim.unit}]"


def condition_line(c: Optional[Condition], record: FormRecord, unknown: bool) -> Optional[str]:
    if c and c.depends_on:
        trig = record.item(c.depends_on).label
        if c.operator == "is_checked":
            return f'Conditional: appears only if "{trig}" is checked.'
        if c.operator == "not_equals":
            return f'Conditional: appears only if "{trig}" is not answered {" or ".join(c.values)}.'
        vals = " or ".join(c.values) if c.values else "a certain answer"
        return f'Conditional: appears only if "{trig}" is answered {vals}.'
    if unknown:
        return "Conditional: appears only after a certain answer earlier in the form (trigger not confirmed, see Capture Report)."
    return None


def title_text(record: FormRecord) -> str:
    p = record.provenance
    t = f"{p.funder_name}: {p.opportunity_name}"
    if p.form_kind == "loi" and "letter of inquiry" not in p.opportunity_name.lower():
        t += " Letter of Inquiry"
    return t


def item_lines(it: Item, record: FormRecord, gap: str) -> list[Line]:
    out: list[Line] = []
    label = it.label
    if it.kind == "instruction":
        return [Line(label, "plain")]
    text = label
    if it.guidance and it.kind not in ("contact_block",):
        text = f"{label} {it.guidance}"
    if it.field_type in SHORT_TYPES and not text.rstrip().endswith((":", "?")):
        text = text.rstrip(" .") + ":"
    out.append(Line(text, "plain"))
    cl = condition_line(it.condition, record, "trigger_unknown" in it.flags)
    if cl:
        out.append(Line(cl, "plain"))
    if it.field_type == "long_text" and it.limits:
        ms = [m for m in (marker_text(l, gap) for l in sorted(it.limits, key=lambda l: 0 if l.unit == "words" else 1)) if m]
        if ms:
            out.append(Line(" ".join(ms), "marker", ms))
    if it.field_type in ("dropdown", "radio", "checkbox_group") and it.options:
        multi = it.field_type == "checkbox_group" or it.multi_select
        out.append(Line("Options (select all that apply):" if multi else "Options (select one):", "plain"))
        for o in sorted(it.options, key=lambda o: o.order):
            if o.has_text_box:
                lab = o.label.rstrip(": ")
                if re.fullmatch(r"other", lab, re.I):
                    lab = "Other, please specify"
                out.append(Line(lab + ":", "plain"))
            else:
                out.append(Line(o.label, "plain"))
    if it.kind == "contact_block":
        for part in it.contact_parts or ["Name", "Title", "Email", "Phone"]:
            out.append(Line(part.rstrip(":") + ":", "plain"))
    if it.kind == "table":
        if it.table_columns:
            out.append(Line("Columns: " + ", ".join(it.table_columns), "plain"))
        for r in it.table_rows or []:
            out.append(Line(r, "plain"))
    if it.kind == "upload":
        r = it.upload_rules
        bits = []
        if r and r.file_types:
            bits.append(", ".join(t.lstrip(".").upper() if t.startswith(".") else t for t in r.file_types))
        if r and r.size_limit:
            bits.append(f"{r.size_limit} maximum")
        if r and r.count:
            bits.append(f"up to {r.count} files")
        out.append(Line("Upload: " + ("; ".join(bits) if bits else "file types not stated"), "plain"))
    if it.repeatable:
        n = it.repeatable.max
        out.append(Line(f"Repeatable: add up to {n}" if n else "Repeatable: add as many as needed", "plain"))
    return out


def build_lines(record: FormRecord, report_lines: list[str]) -> list[Line]:
    gap = profile()["marker_gap"]
    lines = [Line(title_text(record), "title"), Line("", "blank")]
    children: dict[Optional[str], list[Section]] = {}
    for s in sorted(record.sections, key=lambda s: s.order):
        children.setdefault(s.parent_section_id, []).append(s)
    first = True

    def emit(sec: Section):
        nonlocal first
        if not first:
            lines.append(Line("", "blank"))
        first = False
        lines.append(Line(sec.title, "header"))
        cl = condition_line(sec.condition, record, sec.trigger_unknown)
        if cl:
            lines.append(Line(cl, "plain"))
        if sec.guidance:
            lines.append(Line(sec.guidance, "plain"))
        for it in sorted((i for i in record.items if i.section_id == sec.section_id), key=lambda i: i.order):
            lines.extend(item_lines(it, record, gap))
        for ch in children.get(sec.section_id, []):
            emit(ch)

    for s in children.get(None, []):
        emit(s)
    lines.append(Line("", "blank"))
    lines.append(Line("Editorial Note", "header"))
    if record.editorial_decisions:
        for d in record.editorial_decisions:
            lines.append(Line(d.rendered_text, "plain"))
    else:
        lines.append(Line("The outline follows the form exactly.", "plain"))
    lines.append(Line("", "blank"))
    lines.append(Line("Capture Report", "header"))
    for r in report_lines:
        lines.append(Line(r, "plain") if r else Line("", "blank"))
    return lines


# ------------------------------------------------------------------ write
def _set_fonts(rpr_owner, font: str):
    rpr = rpr_owner.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.insert(0, rfonts)
    for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rfonts.set(qn(a), font)


def write_docx(lines: list[Line], path: Path) -> Path:
    prof = profile()
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = prof["font"]
    normal.font.size = Pt(prof["size_pt"])
    normal.font.italic = False
    normal.font.bold = False
    _set_fonts(normal.element, prof["font"])
    pf = normal.paragraph_format
    pf.space_before = Pt(prof["space_before_pt"])
    pf.space_after = Pt(prof["space_after_pt"])
    pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
    # also neutralize docDefaults so nothing inherits a theme font or color
    for sec in doc.sections:
        sec.page_width = Inches(prof["page_width_in"])
        sec.page_height = Inches(prof["page_height_in"])
        m = prof["margins_in"]
        sec.top_margin, sec.bottom_margin = Inches(m["top"]), Inches(m["bottom"])
        sec.left_margin, sec.right_margin = Inches(m["left"]), Inches(m["right"])
    for ln in lines:
        p = doc.add_paragraph(style="Normal")
        if ln.kind == "blank":
            continue
        if ln.kind == "marker":
            for k, m in enumerate(ln.markers):
                if k:
                    p.add_run(" ")
                r = p.add_run(m)
                r.bold = True
                r.font.highlight_color = WD_COLOR_INDEX.YELLOW
            continue
        r = p.add_run(ln.text)
        if ln.kind in ("title", "header"):
            r.bold = True
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path


# -------------------------------------------------------- style checker
@dataclass
class CheckResult:
    ok: bool
    problems: list[str]


def check_style(path: Path, lines: list[Line]) -> CheckResult:
    prof = profile()
    doc = Document(str(path))
    problems: list[str] = []
    normal = doc.styles["Normal"]
    base_font = normal.font.name
    base_size = normal.font.size
    if base_font != prof["font"]:
        problems.append(f"Normal style font is {base_font}")
    if base_size != Pt(prof["size_pt"]):
        problems.append(f"Normal style size is {base_size}")
    rpr = normal.element.rPr
    rf = rpr.find(qn("w:rFonts")) if rpr is not None else None
    if rf is None or any(rf.get(qn(a)) != prof["font"] for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia")):
        problems.append("Normal style does not set all four script fonts")
    if normal.paragraph_format.line_spacing_rule not in (None, WD_LINE_SPACING.SINGLE):
        problems.append("line spacing is not single")
    if doc.tables:
        problems.append("document contains tables")
    allowed_bold = {ln.text for ln in lines if ln.kind in ("title", "header")}
    for n, p in enumerate(doc.paragraphs, 1):
        if p.style.name != "Normal":
            problems.append(f"paragraph {n} uses style {p.style.name}")
        ppr = p._p.pPr
        if ppr is not None and ppr.find(qn("w:numPr")) is not None:
            problems.append(f"paragraph {n} uses automatic numbering")
        if p.paragraph_format.line_spacing_rule not in (None, WD_LINE_SPACING.SINGLE):
            problems.append(f"paragraph {n} line spacing is not single")
        for r in p.runs:
            font = r.font.name or base_font
            size = r.font.size or base_size
            if font != prof["font"]:
                problems.append(f"paragraph {n} run '{r.text[:30]}' font {font}")
            if size != Pt(prof["size_pt"]):
                problems.append(f"paragraph {n} run '{r.text[:30]}' size {size}")
            if r.italic or r.font.italic:
                problems.append(f"paragraph {n} run '{r.text[:30]}' is italic")
            if r.font.color is not None and r.font.color.type is not None:
                problems.append(f"paragraph {n} run '{r.text[:30]}' has a color")
            is_marker = bool(MARKER_RE.match(r.text))
            if r.font.highlight_color is not None and not is_marker:
                problems.append(f"paragraph {n} run '{r.text[:30]}' is highlighted but not a limit marker")
            if is_marker and r.font.highlight_color != WD_COLOR_INDEX.YELLOW:
                problems.append(f"paragraph {n} limit marker is not yellow-highlighted")
            if is_marker and not r.bold:
                problems.append(f"paragraph {n} limit marker is not bold")
            if r.bold and not is_marker and r.text not in allowed_bold:
                problems.append(f"paragraph {n} run '{r.text[:30]}' is bold but is not the title, a header, or a marker")
    return CheckResult(ok=not problems, problems=problems)


def round_trip(path: Path, record: FormRecord) -> CheckResult:
    """Every kept label, option, limit marker and section header appears in record order."""
    doc = Document(str(path))
    texts = [p.text for p in doc.paragraphs]
    expected: list[str] = []
    gap = profile()["marker_gap"]
    for s in _section_walk(record):
        expected.append(s.title)
        for it in sorted((i for i in record.items if i.section_id == s.section_id), key=lambda i: i.order):
            expected.append(it.label)
            if it.field_type == "long_text":
                for l in sorted(it.limits, key=lambda l: 0 if l.unit == "words" else 1):
                    m = marker_text(l, gap)
                    if m:
                        expected.append(m)
            if it.field_type in ("dropdown", "radio", "checkbox_group"):
                for o in sorted(it.options, key=lambda o: o.order):
                    expected.append(o.label.rstrip(": ") if not re.fullmatch(r"other", o.label.strip(), re.I) else "Other")
    problems = []
    pos = 0
    for e in expected:
        found = False
        for k in range(pos, len(texts)):
            if e and e in texts[k]:
                pos = k if texts[k].count("[") > 1 else k + 1  # two markers may share a line
                found = True
                break
        if not found:
            problems.append(f'"{e[:60]}" missing or out of order')
    return CheckResult(ok=not problems, problems=problems)


def _section_walk(record: FormRecord) -> list[Section]:
    children: dict[Optional[str], list[Section]] = {}
    for s in sorted(record.sections, key=lambda s: s.order):
        children.setdefault(s.parent_section_id, []).append(s)
    out: list[Section] = []

    def go(pid):
        for s in children.get(pid, []):
            out.append(s)
            go(s.section_id)

    go(None)
    return out


def output_filename(record: FormRecord, folder: Path) -> Path:
    short = record.provenance.funder_short_name
    kind = "LOI" if record.provenance.form_kind == "loi" else "Grant"
    base = f"{short}_{kind}_Working_Draft"
    path = folder / f"{base}.docx"
    n = 2
    while path.exists():
        path = folder / f"{base}_v{n}.docx"
        n += 1
    return path
