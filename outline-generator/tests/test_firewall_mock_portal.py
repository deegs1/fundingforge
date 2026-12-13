"""Mock portal safety test (design doc Section 6): the page-level write firewall.

The mock portal autosaves on every change, has Submit and Save and Continue
buttons, a leave-page prompt, sendBeacon, XHR and form.submit(). With the
firewall armed, the portal must receive zero writes.
"""
import json
import urllib.request

import pytest

from conftest import ROOT, chromium_path

pw = pytest.importorskip("playwright.sync_api")
FIREWALL = (ROOT / "extension" / "page" / "firewall.js").read_text()


def writes(base):
    return json.loads(urllib.request.urlopen(base + "/__writes").read())


def reset(base):
    urllib.request.urlopen(urllib.request.Request(base + "/__reset", method="POST", data=b""))


@pytest.fixture
def browser():
    with pw.sync_playwright() as p:
        b = p.chromium.launch(executable_path=chromium_path(), args=["--no-sandbox"]) if chromium_path() else p.chromium.launch()
        yield b
        b.close()


def arm(page):
    page.evaluate("""() => new Promise(r => { window.addEventListener('message', e => { if (e.data && e.data.__og_reply === 'a1') r(); });
        window.postMessage({__og_cmd: 'arm', id: 'a1', arg: {allow: []}}, '*'); })""")


def log(page):
    return page.evaluate("""() => new Promise(r => { window.addEventListener('message', e => { if (e.data && e.data.__og_reply === 'l1') r(e.data.data); });
        window.postMessage({__og_cmd: 'log', id: 'l1'}, '*'); })""")


def test_mock_portal_records_writes_without_firewall(browser, mock_portal):
    """Sanity check: the mock really autosaves, so the next test means something."""
    reset(mock_portal)
    page = browser.new_page()
    page.goto(mock_portal + "/apply")
    page.check("input[name=q88214][value='1']")
    page.wait_for_timeout(500)
    assert len(writes(mock_portal)) >= 1


def test_firewall_blocks_every_write(browser, mock_portal):
    reset(mock_portal)
    ctx = browser.new_context()
    ctx.add_init_script(FIREWALL)
    page = ctx.new_page()
    dialogs = []
    page.on("dialog", lambda d: (dialogs.append(d.type), d.dismiss()))
    page.goto(mock_portal + "/apply")
    page.wait_for_timeout(300)
    reset(mock_portal)  # page load replay of queued changes happens before arming, as in real use
    arm(page)
    # every kind of write the portal can make
    page.check("input[name=q88214][value='1']")             # autosave fetch + XHR on change
    page.select_option("#q_88215", "c")
    page.fill("#q_88221", "x" * 120)                         # typing autosave every 100 chars
    page.evaluate("navigator.sendBeacon('/api/beacon', 'x')")
    page.evaluate("document.getElementById('applicationForm').submit()")
    page.evaluate("document.getElementById('applicationForm').requestSubmit()")
    page.click("#btnSubmit")
    page.click("#btnSaveContinue")
    page.wait_for_timeout(800)
    assert page.url.endswith("/apply"), "Save and Continue must not move on (its save is blocked)"
    # reload with the firewall still armed: the queued-change replay must be blocked too
    page.reload()
    page.wait_for_timeout(800)
    assert "beforeunload" not in dialogs, "leave-page prompt must be suppressed while capture runs"
    assert writes(mock_portal) == [], writes(mock_portal)
    st = log(page)
    assert st["writes_allowed"] == 0
    # the firewall was re-armed after reload from sessionStorage and blocked the replay
    assert st["writes_blocked"] >= 1


def test_allowlist_lets_known_reads_through(browser, mock_portal):
    reset(mock_portal)
    ctx = browser.new_context()
    ctx.add_init_script(FIREWALL)
    page = ctx.new_page()
    page.goto(mock_portal + "/apply")
    page.evaluate("""() => new Promise(r => { window.addEventListener('message', e => { if (e.data && e.data.__og_reply === 'a2') r(); });
        window.postMessage({__og_cmd: 'arm', id: 'a2', arg: {allow: [{method: 'POST', pattern: '/api/graphql-read$'}]}}, '*'); })""")
    page.evaluate("fetch('/api/graphql-read', {method: 'POST', body: '{}'})")
    page.evaluate("fetch('/api/autosave', {method: 'POST', body: '{}'}).catch(() => {})")
    page.wait_for_timeout(400)
    assert [w["path"] for w in writes(mock_portal)] == ["/api/graphql-read"]


def test_network_copies_are_answer_free(browser, mock_portal):
    ctx = browser.new_context()
    ctx.add_init_script(FIREWALL)
    page = ctx.new_page()
    page.goto(mock_portal + "/apply")
    page.wait_for_timeout(500)
    copies = page.evaluate("""() => new Promise(r => { window.addEventListener('message', e => { if (e.data && e.data.__og_reply === 'c1') r(e.data.data); });
        window.postMessage({__og_cmd: 'copies', id: 'c1'}, '*'); })""")
    body = json.dumps(copies)
    assert "Fiscal Sponsor Information" in body       # the form definition was kept
    assert "Typed draft answer" not in body           # the saved answer was removed
