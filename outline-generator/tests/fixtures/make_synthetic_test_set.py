"""Build the SYNTHETIC demo test set.

These forms are invented. They exist only to prove that the evaluation tool,
the replay path and the upload paths run end to end. They are NOT the
Section 10 test set: that one must be built from Diego's real past outlines
and real portal snapshots (Milestone 0). Scores on this set say nothing about
accuracy on real funder forms.

Every gold.json here was written by hand from what the form really asks, not
from the program's output.

Run:  python tests/fixtures/make_synthetic_test_set.py [OUT_DIR]
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MOCK = ROOT / "mock_portal" / "pages"


def item(label, type_, limits=None, options=None, multi=False, contact_parts=None, table_columns=None, condition=None):
    return {"label": label, "type": type_, "limits": limits or [], "options": options or [], "multi": multi,
            "contact_parts": contact_parts, "table_columns": table_columns, "condition": condition}


def lim(unit, mx=None, mn=None):
    return {"unit": unit, "max": mx, "min": mn}


def write_case(out: Path, case: dict, gold: dict, files: dict[str, bytes | str] | None = None):
    d = out / case["case_id"]
    if d.exists():
        shutil.rmtree(d)
    (d / "snapshots").mkdir(parents=True)
    for name, data in (files or {}).items():
        p = d / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data) if isinstance(data, bytes) else p.write_text(data)
    case = {"synthetic": True, "held_out": False, "access_tier": "private", **case}
    (d / "case.json").write_text(json.dumps(case, indent=1))
    (d / "gold.json").write_text(json.dumps(gold, indent=1))


# --------------------------------------------------------------- 1. mock Foundant
def mock_foundant(out: Path):
    case = {"case_id": "synthetic_mock_foundant", "funder_name": "Prairie Valley Community Foundation",
            "funder_short_name": "PrairieValley", "opportunity_name": "2027 Community Impact Grant", "form_kind": "application",
            "portal": "foundant_glm", "source_type": "portal_dom", "url": "http://localhost:8766/apply",
            "pages": [{"page_id": "p1", "title": "Application", "file": "apply.html"},
                      {"page_id": "p2", "title": "Budget and Attachments", "file": "apply_page2.html"}],
            "conditional": True, "multi_page": True}
    gold = {"title": "Prairie Valley Community Foundation: 2027 Community Impact Grant", "sections": [
        {"title": "Organization Information", "condition": None, "items": [
            item("Primary Contact", "contact", contact_parts=["Name", "Title", "Email", "Phone"]),
            item("Do you use a fiscal sponsor?", "radio", options=["Yes", "No"]),
            item("Primary service area", "dropdown", options=["DuPage County", "Cook County", "Other, please specify"]),
            # revealed only by page script when "Other" is chosen: the probe finds the trigger; a static replay cannot
            item("Describe the other service area", "short_text",
                 condition={"trigger": "Primary service area", "values": ["Other, please specify"]}),
        ]},
        {"title": "Project Narrative", "condition": None, "items": [
            item("Describe the need your project addresses. Include local data where available.", "long_text", limits=[lim("characters", 2000)]),
            item("How will you measure success?", "long_text"),
            item("Describe your program design. Limit your response to 500 words.", "long_text", limits=[lim("words", 500)]),
            item("Which populations will the project serve? (check all that apply)", "checkbox_group",
                 options=["Youth", "Seniors", "Veterans", "Other, please specify"], multi=True),
        ]},
        {"title": "Fiscal Sponsor Information", "condition": {"trigger": "Do you use a fiscal sponsor?", "values": ["Yes"]}, "items": [
            item("Fiscal sponsor legal name", "short_text"),
        ]},
        {"title": "Budget", "condition": None, "items": [
            item("Amount requested ($)", "currency"),
            item("Project budget", "table", table_columns=["Requested", "Other sources"]),
        ]},
        {"title": "Attachments", "condition": None, "items": [
            item("Most recent audit PDF only, maximum 10 MB.", "file_upload"),
            item("I certify that the information in this application is accurate.", "single_checkbox"),
        ]},
    ]}
    write_case(out, case, gold, {"snapshots/apply.html": (MOCK / "apply.html").read_text(),
                                 "snapshots/apply_page2.html": (MOCK / "apply_page2.html").read_text()})


# --------------------------------------------------------------- 2. Google Form
def google_form(out: Path):
    # Shape follows the belief recorded in ADAPTER_NOTES.md (unverified against a real form).
    data = [None, [
        "Short application for the Riverbend Neighborhood Fund.",
        [
            [101, "Organization name", None, 0, [[1001, None, 1]]],
            [102, "Is your organization a 501(c)(3)?", None, 2, [[1002, [["Yes", None, 103], ["No", None, -2]], 1]]],
            [103, "Eligible applicants", None, 8, None],
            [104, "Project summary", "Keep it brief.", 1, [[1004, None, 1, None, [[6, 202, [1500]]]]]],
            [105, "Focus areas", None, 4, [[1005, [["Housing"], ["Food access"], ["Arts"], ["", None, None, None, 1]], 0]]],
        ],
        None, None, None, None, None, None, "Riverbend Neighborhood Fund 2027"],
        "/forms", "Riverbend Neighborhood Fund 2027"] + [None] * 10 + ["synthetic-form-id"]
    page = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Riverbend Neighborhood Fund 2027</title></head>
<body><form><div role="heading">Riverbend Neighborhood Fund 2027</div></form>
<script>var FB_PUBLIC_LOAD_DATA_ = {json.dumps(data)};</script></body></html>"""
    case = {"case_id": "synthetic_google_form", "funder_name": "Riverbend Neighborhood Fund", "funder_short_name": "Riverbend",
            "opportunity_name": "2027 Small Grants", "form_kind": "application", "portal": "google_forms", "source_type": "portal_dom",
            "url": "https://docs.google.com/forms/d/e/synthetic-form-id/viewform",
            "pages": [{"page_id": "p1", "title": "Riverbend Neighborhood Fund 2027", "file": "form.html"}],
            "conditional": True, "multi_page": False}
    gold = {"title": "Riverbend Neighborhood Fund: 2027 Small Grants", "sections": [
        {"title": "Riverbend Neighborhood Fund 2027", "condition": None, "items": [
            item("Organization name", "short_text"),
            item("Is your organization a 501(c)(3)?", "radio", options=["Yes", "No"]),
        ]},
        {"title": "Eligible applicants", "condition": {"trigger": "Is your organization a 501(c)(3)?", "values": ["Yes"]}, "items": [
            item("Project summary Keep it brief.", "long_text", limits=[lim("characters", 1500)]),
            item("Focus areas", "checkbox_group", options=["Housing", "Food access", "Arts", "Other"], multi=True),
        ]},
    ]}
    write_case(out, case, gold, {"snapshots/form.html": page})


# --------------------------------------------------------------- 3. fillable PDF
def fillable_pdf(out: Path):
    import io

    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(72, 720, "Applicant Information")
    c.setFont("Helvetica", 10)
    c.drawString(72, 690, "Organization legal name")
    c.acroForm.textfield(name="org_name", x=72, y=665, width=300, height=18, maxlen=120)
    c.drawString(72, 640, "Annual operating budget ($)")
    c.acroForm.textfield(name="budget", x=72, y=615, width=150, height=18)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(72, 570, "Proposal")
    c.setFont("Helvetica", 10)
    c.drawString(72, 540, "Statement of need")
    c.acroForm.textfield(name="need", x=72, y=440, width=450, height=90, fieldFlags="multiline", maxlen=2500)
    c.drawString(72, 410, "Type of request")
    c.acroForm.choice(name="req_type", x=72, y=385, width=200, height=18, options=["General operating", "Program", "Capital"],
                      value="General operating")
    c.save()
    case = {"case_id": "synthetic_fillable_pdf", "funder_name": "Lakeshore Family Foundation", "funder_short_name": "Lakeshore",
            "opportunity_name": "2027 Application Form", "form_kind": "application", "portal": "pdf", "source_type": "pdf_fillable",
            "pages": [], "conditional": False, "multi_page": False}
    gold = {"title": "Lakeshore Family Foundation: 2027 Application Form", "sections": [
        {"title": "Applicant Information", "condition": None, "items": [
            item("Organization legal name", "short_text"),
            item("Annual operating budget ($)", "currency"),
        ]},
        {"title": "Proposal", "condition": None, "items": [
            item("Statement of need", "long_text", limits=[lim("characters", 2500)]),
            item("Type of request", "dropdown", options=["General operating", "Program", "Capital"]),
        ]},
    ]}
    write_case(out, case, gold, {"source.pdf": buf.getvalue()})


# --------------------------------------------------------------- 4. flat PDF
def flat_pdf(out: Path):
    import io

    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    y = 720
    for font, size, text in [
        ("Helvetica-Bold", 16, "Letter of Inquiry"),
        ("Helvetica", 10, "Answer each question in two pages or fewer."),
        ("Helvetica", 10, "1. Describe your organization's mission and history."),
        ("Helvetica", 10, "2. What problem will the proposed project address?"),
        ("Helvetica-Bold", 16, "Contact"),
        ("Helvetica", 10, "Executive Director name:"),
    ]:
        c.setFont(font, size)
        c.drawString(72, y, text)
        y -= 30
    c.save()
    case = {"case_id": "synthetic_flat_pdf", "funder_name": "Oak Hollow Trust", "funder_short_name": "OakHollow",
            "opportunity_name": "2027 Letter of Inquiry", "form_kind": "loi", "portal": "pdf", "source_type": "pdf_flat",
            "pages": [], "conditional": False, "multi_page": False}
    gold = {"title": "Oak Hollow Trust: 2027 Letter of Inquiry", "sections": [
        {"title": "Letter of Inquiry", "condition": None, "items": [
            item("Describe your organization's mission and history.", "long_text"),
            item("What problem will the proposed project address?", "long_text"),
        ]},
        {"title": "Contact", "condition": None, "items": [item("Executive Director name", "short_text")]},
    ]}
    write_case(out, case, gold, {"source.pdf": buf.getvalue()})


def build(out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    (out / "README.md").write_text("SYNTHETIC demo test set. Invented forms; scores here say nothing about real-form accuracy.\n"
                                   "Rebuild with: python tests/fixtures/make_synthetic_test_set.py\n")
    for f in (mock_foundant, google_form, fillable_pdf, flat_pdf):
        f(out)
    return out


if __name__ == "__main__":
    print(build(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "synthetic_test_set"))
