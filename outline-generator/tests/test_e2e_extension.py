"""End to end: the real unpacked extension captures the mock portal.

Drives the service worker's actions directly (the side panel calls the same
actions), then checks: zero writes reached the portal, the reload check says
unchanged, the Word file was delivered, and the trigger probe found the
script-only conditional question.
"""
import json
import threading
import time
import urllib.request

import pytest

from conftest import ROOT, chromium_path, port_free

pw = pytest.importorskip("playwright.sync_api")
EXT = str(ROOT / "extension")


def writes(base):
    return json.loads(urllib.request.urlopen(base + "/__writes").read())


@pytest.fixture
def local_app(og_home):
    import uvicorn
    from outline_generator.server import create_app

    if not port_free(8765):
        pytest.skip("port 8765 busy")
    og_home.port = 8765
    server = uvicorn.Server(uvicorn.Config(create_app(og_home), host="127.0.0.1", port=8765, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(50):
        if not port_free(8765):
            break
        time.sleep(0.1)
    yield og_home
    server.should_exit = True
    t.join(5)


def test_extension_capture_end_to_end(tmp_path, mock_portal, local_app):
    urllib.request.urlopen(urllib.request.Request(mock_portal + "/__reset", method="POST", data=b""))
    with pw.sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(tmp_path / "profile"), executable_path=chromium_path(), headless=True,
            args=["--no-sandbox", f"--disable-extensions-except={EXT}", f"--load-extension={EXT}"])
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=15000)
        page = ctx.new_page()
        dialogs = []
        page.on("dialog", lambda d: (dialogs.append(d.type), d.dismiss()))
        page.goto(mock_portal + "/apply")
        page.wait_for_timeout(1000)
        urllib.request.urlopen(urllib.request.Request(mock_portal + "/__reset", method="POST", data=b""))
        sw.evaluate("t => chrome.storage.local.set({token: t})", local_app.token)
        tab_id = sw.evaluate("async () => (await chrome.tabs.query({url: 'http://localhost:8766/*'}))[0].id")
        call = lambda action, args=None: sw.evaluate(
            "([a, args]) => actions[a](args)", [action, dict(args or {}, tabId=tab_id)])

        det = call("detect")
        assert det["detect"]["adapter"] == "foundant_glm"
        meta = {"funder_name": "Prairie Valley Community Foundation", "funder_short_name": "PrairieValley",
                "opportunity_name": "2027 Community Impact Grant", "form_kind": "application", "access_tier": "private",
                "invite_only": False, "account_holder_org": "Example Food Pantry"}
        st = call("start", {"meta": meta})
        assert all(p_["ticked"] for p_ in st["pages"]), st["pages"]   # page 2 reached by a safe link
        assert page.url.endswith("/apply/page2")
        # the user goes back to page 1 to run the trigger finder there
        page.goto(mock_portal + "/apply")
        page.wait_for_timeout(1200)
        st = call("probe")
        assert st["probe"]["results"], st["probe"]
        # layer 3: the user opens the Question List in the same tab and captures it
        page.goto(mock_portal + "/question-list")
        page.wait_for_timeout(800)
        st = call("captureCurrent", {"page_id": "question_list", "how_reached": "user_clicked"})
        assert "question list view" in st["message"], st["message"]
        assert [p_["page_id"] for p_ in st["pages"]] == ["p1", "p2"]      # not counted as a form page
        page.goto(mock_portal + "/apply")
        page.wait_for_timeout(1200)
        st = call("finish", {"navigation_choice": None})
        assert st["phase"] == "done", st["message"]
        assert st["reload"]["status"] == "unchanged"
        res = st["result"]
        assert res["delivered"], res
        assert "beforeunload" not in dialogs
        assert writes(mock_portal) == [], writes(mock_portal)
        rules = sw.evaluate("chrome.declarativeNetRequest.getSessionRules()")
        assert rules == []   # network backstop removed after capture
        ctx.close()

    from outline_generator.library import Library
    lib = Library(local_app.home)
    rec = lib.load_record(res["record_id"])
    labels = [i.label for i in rec.items]
    assert "Describe the other service area" in labels
    other = next(i for i in rec.items if i.label == "Describe the other service area")
    assert other.condition and other.condition.source == "probe" and other.condition.values == ["Other, please specify"]
    ein = next(i for i in rec.items if i.label == "Fiscal sponsor EIN")
    assert "full_view_only" in ein.flags
    cap = next(i for i in rec.items if i.label == "Describe the capital project.")
    assert rec.section(cap.section_id).condition.source == "full_view"
    assert rec.verification.firewall.writes_allowed == 0
    assert rec.verification.firewall.writes_blocked >= 1
    assert rec.verification.reload_check == "unchanged"
