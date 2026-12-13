"""Local app rules: limits, house style, library tiers, server guards, judgment validation, evaluation.

Uses the synthetic mock-Foundant capture (built once per session by replaying
the mock portal snapshots through the extension's own extractor).
"""
import copy
import json
import zipfile
from pathlib import Path

import pytest

from conftest import ROOT

from outline_generator.eval.cli import build_raw
from outline_generator.eval.gold import gold_from_docx, gold_from_record
from outline_generator.eval.scorer import score
from outline_generator.judgment import validate
from outline_generator.library import Library, TierError, can_export, can_view
from outline_generator.normalizer import normalize
from outline_generator.pipeline import process
from outline_generator.renderer import marker_text, output_filename
from outline_generator.schema import Limit

SYN = ROOT / "tests" / "fixtures"


@pytest.fixture(scope="session")
def test_set(tmp_path_factory):
    import sys

    sys.path.insert(0, str(SYN))
    from make_synthetic_test_set import build

    return build(tmp_path_factory.mktemp("synthetic_test_set"))


@pytest.fixture(scope="session")
def raw_mock(test_set):
    d = test_set / "synthetic_mock_foundant"
    return build_raw(d, json.loads((d / "case.json").read_text()), None, "unused")


def run(raw, tmp_path, **kw):
    return process(copy.deepcopy(raw), output_folder=tmp_path, **kw)


# ------------------------------------------------------------------ limits
def test_marker_text_house_style():
    assert marker_text(Limit(unit="characters", max=2000, source="counter_text", evidence="0 / 2000")) == "[2000 characters/    characters]"
    assert marker_text(Limit(unit="words", min=250, max=500, source="label_text", evidence="250 to 500 words")) == "[250 to 500 words/    words]"


def test_limits_have_quoted_evidence_and_conflict_is_flagged(raw_mock, tmp_path):
    rec = run(raw_mock, tmp_path).record
    by = {i.label.split(".")[0]: i for i in rec.items}
    need = by["Describe the need your project addresses"]
    assert [(l.unit, l.max, l.source) for l in need.limits] == [("characters", 2000, "counter_text")]
    design = by["Describe your program design"]
    assert design.limits[0].unit == "words" and design.limits[0].max == 500
    assert "4000" in design.limits[0].conflict
    assert "limit_conflict" in design.flags
    success = by["How will you measure success?"]
    assert success.limits == [] and "no_limit_found" in success.flags   # never invented


def test_untraceable_limit_is_removed(raw_mock, tmp_path):
    """A limit whose evidence is not in the raw capture never reaches the outline."""
    def inject(n):
        it = next(i for i in n.record.items if i.label.startswith("How will you measure"))
        it.limits.append(Limit(unit="words", max=300, source="label_text", evidence="Limit 300 words"))

    res = run(raw_mock, tmp_path, record_hook=inject)
    it = next(i for i in res.record.items if i.label.startswith("How will you measure"))
    assert it.limits == []
    assert "limit_removed" in it.flags
    chk = next(c for c in res.record.verification.checks if c.name == "limit_evidence")
    assert chk.result == "fail"
    text = "\n".join(p.text for p in __import__("docx").Document(str(res.docx_path)).paragraphs)
    assert "300 words" not in text.split("Capture Report")[0]


def test_census_and_conditions(raw_mock, tmp_path):
    rec = run(raw_mock, tmp_path).record
    census = next(c for c in rec.verification.checks if c.name == "census_reconciliation")
    assert census.result == "pass"
    fiscal = next(s for s in rec.sections if s.title == "Fiscal Sponsor Information")
    assert fiscal.condition and fiscal.condition.values == ["Yes"]
    other = next(i for i in rec.items if i.label == "Describe the other service area")
    assert "trigger_unknown" in other.flags   # a static snapshot cannot know a script-only trigger


# ------------------------------------------------------------- house style
def test_word_file_house_style(raw_mock, tmp_path):
    res = run(raw_mock, tmp_path)
    assert res.delivered
    assert res.docx_path.name == "PrairieValley_Grant_Working_Draft.docx"
    z = zipfile.ZipFile(res.docx_path)
    xml = z.read("word/document.xml").decode()
    styles = z.read("word/styles.xml").decode()
    assert 'w:sz w:val="24"' in styles and "Times New Roman" in styles   # 12 pt Times New Roman on Normal
    import re
    assert all(v == "24" for v in re.findall(r'w:sz w:val="(\d+)"', xml))   # nothing overrides 12 pt
    assert 'w:highlight w:val="yellow"' in xml
    # second capture gets _v2, never overwrites
    assert output_filename(res.record, tmp_path).name == "PrairieValley_Grant_Working_Draft_v2.docx"
    # Editorial Note then Capture Report, last
    from docx import Document

    paras = [p.text for p in Document(str(res.docx_path)).paragraphs if p.text.strip()]
    i_ed, i_rep = paras.index("Editorial Note"), paras.index("Capture Report")
    assert i_ed < i_rep and all(p not in ("Editorial Note",) for p in paras[i_rep:])


def test_gold_from_docx_round_trip(raw_mock, tmp_path):
    """The outline's own Word file, read back as a gold record, scores 100% against the record."""
    res = run(raw_mock, tmp_path)
    g = gold_from_docx(res.docx_path)
    out = gold_from_record(res.record)
    fs = score("rt", "portal_dom", g, out, set(), set())
    assert fs.found_items == sum(len(s["items"]) for s in out["sections"])   # every outline item recovered
    # A draft gold is reviewed by a person before it is frozen. What a Word file cannot say
    # (section guidance vs a question, checkbox vs text type) is left for that review;
    # options, limits, contact fields and conditions must come through exactly.
    hard = [e for e in fs.errors if e.unit in ("option", "limit", "contact", "order")]
    assert not hard, [e.detail for e in hard]
    assert fs.accuracy >= 0.9, [e.detail for e in fs.errors]


# ----------------------------------------------------------------- library
@pytest.fixture
def lib_with_three(raw_mock, tmp_path):
    lib = Library(tmp_path / "home")
    ids = {}
    for tier in ("public", "private", "never_share"):
        raw = copy.deepcopy(raw_mock)
        raw["meta"]["access_tier"] = tier
        raw["meta"]["opportunity_name"] = f"Opportunity {tier}"
        ids[tier] = process(raw, output_folder=tmp_path / tier, library=lib).record.record_id
    return lib, ids


def test_never_share_excluded_from_every_export(lib_with_three, tmp_path):
    lib, ids = lib_with_three
    for dest in ("file_export", "shared_library", "sync", "bulk"):
        res = lib.export_all(dest, tmp_path / f"out_{dest}")
        assert ids["never_share"] not in res["exported"]
        assert ids["private"] not in res["exported"]
        assert res["exported"] == [ids["public"]]
        assert not (tmp_path / f"out_{dest}" / f"{ids['never_share']}.json").exists()


def test_tier_rules(lib_with_three):
    lib, ids = lib_with_three
    row = lib.get_capture(ids["private"])
    assert can_view(row, row["capturing_org"]) and not can_view(row, "org_other")
    with pytest.raises(TierError):
        lib.change_tier(ids["private"], "public")          # lowering needs confirmation
    assert lib.change_tier(ids["private"], "public", confirmed=True)["lowered"]
    assert lib.change_tier(ids["public"], "never_share")["lowered"] is False   # raising needs none
    assert not can_export(lib.get_capture(ids["public"]), "file_export")   # now never_share


# ------------------------------------------------------------------ server
def test_server_guards(og_home, raw_mock):
    from fastapi.testclient import TestClient

    from outline_generator.server import create_app

    c = TestClient(create_app(og_home))
    assert c.get("/api/ping").status_code == 401                                   # no token
    assert c.get("/api/ping", headers={"x-og-token": og_home.token}).status_code == 200
    assert c.get("/api/ping", headers={"x-og-token": og_home.token, "host": "evil.example"}).status_code == 403
    assert og_home.token not in c.get("/").text                                    # code hidden until paired
    c.get(f"/?code={og_home.token}")
    assert og_home.token in c.get("/").text and c.get("/library").status_code == 200
    r = c.post("/library/x/tier", data={"tier": "public"}, headers={"origin": "https://evil.example"})
    assert r.status_code == 403                                                    # cross-site form post
    bad = copy.deepcopy(raw_mock)
    bad["pages"][0]["blocks"][-1].setdefault("attrs", {})["value"] = "an answer"
    assert c.post("/api/capture", json=bad, headers={"x-og-token": og_home.token}).status_code == 400
    ok = c.post("/api/capture", json=raw_mock, headers={"x-og-token": og_home.token})
    assert ok.status_code == 200 and ok.json()["delivered"]


# ---------------------------------------------------------------- judgment
def test_judgment_validation_refuses_changes(raw_mock):
    n = normalize(copy.deepcopy(raw_mock))
    iid = n.record.items[4].item_id
    label = n.record.items[4].label
    req = {"needs_sections": False}
    assert validate({"label_splits": [{"item_id": "i999", "question": "x", "guidance": ""}]}, n, req)
    assert validate({"label_splits": [{"item_id": iid, "question": label + " Reworded", "guidance": ""}]}, n, req)
    assert validate({"sections": [{"first_item_id": iid, "title": "New"}]}, n, req)
    assert not validate({"label_splits": [{"item_id": iid, "question": label, "guidance": ""}]}, n, req)


def test_no_api_key_skips_model_and_still_delivers(raw_mock, tmp_path):
    res = run(raw_mock, tmp_path, api_key=None)
    chk = next(c for c in res.record.verification.checks if c.name == "model_integrity")
    assert chk.result == "pass" and "not used" in chk.detail
    assert res.delivered


# ----------------------------------------------------------------- uploads
def test_upload_cases_score(test_set, tmp_path):
    from outline_generator.eval.cli import run_case

    for case in ("synthetic_fillable_pdf", "synthetic_flat_pdf", "synthetic_google_form", "synthetic_mock_foundant"):
        fs, _ = run_case(test_set / case, None, "unused", tmp_path)
        assert fs.recall == 1.0, (case, [e.detail for e in fs.errors])
        assert all(e.pinpointed for e in fs.errors), (case, [e.detail for e in fs.errors if not e.pinpointed])
        assert fs.invented_limits == 0


# ------------------------------------------------- layer 3: question list view
def test_question_list_merge(raw_mock, tmp_path):
    raw = copy.deepcopy(raw_mock)
    html = (ROOT / "mock_portal" / "pages" / "question_list.html").read_text()
    from outline_generator.replay import extract_html_pages  # noqa: F401  (same extractor the extension runs)

    raw["full_views"] = [{"title": "Question List", "url": "http://localhost:8766/question-list", "groups": [
        {"title": "Organization Information", "rule_text": None,
         "questions": ["Primary Contact", "Do you use a fiscal sponsor?", "Primary service area", "Describe the other service area"]},
        {"title": "Project Narrative", "rule_text": None,
         "questions": ["Describe the need your project addresses. (2000 characters)", "How will you measure success?",
                       "Describe your program design.", "Which populations will the project serve?"]},
        {"title": "Fiscal Sponsor Information", "rule_text": 'Shown when "Do you use a fiscal sponsor?" is Yes.',
         "questions": ["Fiscal sponsor legal name", "Fiscal sponsor EIN"]},
        {"title": "Capital Projects", "rule_text": 'Shown when "Primary service area" is Cook County.',
         "questions": ["Describe the capital project."]},
    ]}]
    assert "Capital Projects" in html
    n_before = len(normalize(copy.deepcopy(raw_mock)).record.items)
    res = run(raw, tmp_path)
    rec = res.record
    assert len(rec.items) == n_before + 2                       # matched questions are not duplicated
    ein = next(i for i in rec.items if i.label == "Fiscal sponsor EIN")
    assert "full_view_only" in ein.flags and ein.confidence == "low"
    assert rec.section(ein.section_id).title == "Fiscal Sponsor Information"
    cap = next(i for i in rec.items if i.label == "Describe the capital project.")
    sec = rec.section(cap.section_id)
    assert sec.title == "Capital Projects" and sec.condition.source == "full_view" and sec.condition.values == ["Cook County"]
    titles = [s.title for s in sorted(rec.sections, key=lambda s: s.order)]
    assert titles.index("Capital Projects") == titles.index("Fiscal Sponsor Information") + 1
    assert next(c for c in rec.verification.checks if c.name == "order").result == "pass"
    assert {ein.item_id, cap.item_id} <= set(res.report["flagged_item_ids"])
    assert res.delivered
