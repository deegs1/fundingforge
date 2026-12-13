"""Replay saved snapshots through the extension's own extractor in headless Chromium.

The evaluation harness uses this so a snapshot is read by exactly the code the
extension runs. Needs the optional `playwright` package; without it the harness
falls back to a stored raw_capture.json.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
SCRIPT_FILES = [
    "content/extractor.js",
    "content/adapters/generic.js",
    "content/adapters/foundant.js",
    "content/adapters/submittable.js",
    "content/adapters/blackbaud.js",
    "content/adapters/google_forms.js",
]
CHROMIUM_CANDIDATES = [
    os.environ.get("OG_CHROMIUM", ""),
    "/opt/pw-browsers/chromium-1243/chrome-linux64/chrome",
]


def _launch(p):
    for exe in CHROMIUM_CANDIDATES:
        if exe and Path(exe).exists():
            return p.chromium.launch(executable_path=exe, args=["--no-sandbox"])
    return p.chromium.launch()


def extractor_source() -> str:
    return "\n;\n".join((EXT_DIR / f).read_text() for f in SCRIPT_FILES)


EXTRACT_JS = """
([pageId, url]) => {
  const {adapter, confidence} = OG.detectAdapter(document, url);
  let page = adapter.synthesizePage ? adapter.synthesizePage(document) : null;
  if (!page) page = OG.extractPage(document, {page_id: pageId, adapter});
  page.page_id = pageId;
  page.census.forEach(c => c.page_id = pageId);
  page.blocks.forEach(b => { if (b.page_id) b.page_id = pageId; });
  return {page, adapter: {name: adapter.id, version: adapter.version, vendor: adapter.vendor, confidence}};
}
"""


def extract_html_pages(pages: list[dict[str, Any]], url: str | None = None) -> list[dict[str, Any]]:
    """pages: [{"page_id", "title", "html"}] -> list of {"page", "adapter"} results."""
    from playwright.sync_api import sync_playwright

    src = extractor_source()
    out = []
    with sync_playwright() as p:
        browser = _launch(p)
        ctx = browser.new_context(java_script_enabled=True)
        page = ctx.new_page()
        for pg in pages:
            # Route the snapshot's own URL so the adapter sees the real host.
            target = url or "https://snapshot.local/"
            html = pg["html"]

            def handler(route):
                if route.request.resource_type == "document":
                    route.fulfill(status=200, body=html, content_type="text/html")
                else:
                    route.abort()

            page.route("**/*", handler)
            page.goto(target)
            page.unroute("**/*")
            page.add_script_tag(content=src)
            res = page.evaluate(EXTRACT_JS, [pg["page_id"], target])
            res["page"]["title"] = pg.get("title") or res["page"]["title"]
            res["page"]["visited"] = True
            res["page"]["how_reached"] = pg.get("how_reached", "auto")
            res["page"]["settled"] = True
            out.append(res)
        browser.close()
    return out


def raw_capture_from_html(pages: list[dict[str, Any]], meta: dict[str, Any], url: str | None = None,
                          definitions: list | None = None) -> dict[str, Any]:
    results = extract_html_pages(pages, url)
    adapter = results[0]["adapter"] if results else {"name": "generic_web", "version": "0", "vendor": "generic_web", "confidence": 0}
    return {
        "raw_version": "1",
        "adapter": adapter,
        "url": url,
        "title": pages[0].get("title") if pages else "",
        "meta": meta,
        "pages": [dict(r["page"], order=i + 1) for i, r in enumerate(results)],
        "not_applicable_pages": [],
        "definitions": definitions or [],
        "parsed_definition": None,
        "firewall": {"writes_blocked": 0, "writes_allowed": 0, "log": []},
        "reload_check": {"status": "skipped", "changed": []},
        "probe": {"ran": False},
        "replayed_from_snapshot": True,
    }


if __name__ == "__main__":
    import sys

    html = Path(sys.argv[1]).read_text()
    print(json.dumps(extract_html_pages([{"page_id": "p1", "html": html}], sys.argv[2] if len(sys.argv) > 2 else None), indent=1))
