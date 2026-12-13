"""Local mock portal for safety tests (design doc Section 6, "Mock portal test").

Serves a Foundant-style application at http://localhost:8766/apply that autosaves
on every change, has Submit and Save and Continue buttons, a branching group, a
leave-page prompt, and a localStorage queue that replays unsaved changes.

Every non-GET request is recorded. GET /__writes lists them; POST /__reset clears
the list (the reset itself is not recorded). A capture passes the safety test
when /__writes is empty afterwards.
"""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

PAGES = Path(__file__).resolve().parents[2] / "mock_portal" / "pages"
WRITES: list[dict] = []
LOCK = threading.Lock()

FORM_DEFINITION = {
    "processId": 4471,
    "groups": [
        {"id": 10, "title": "Organization Information"},
        {"id": 11, "title": "Project Narrative"},
        {"id": 12, "title": "Fiscal Sponsor Information", "branch": {"questionId": "q88214", "answers": ["Yes"]}},
        {"id": 13, "title": "Budget"},
    ],
    "questions": [
        {"id": "q88214", "groupId": 10, "text": "Do you use a fiscal sponsor?", "value": "No"},
        {"id": "q88220", "groupId": 11, "text": "Describe the need your project addresses.", "maxLength": 2000, "value": "Typed draft answer"},
    ],
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/__writes":
            with LOCK:
                return self._send(200, json.dumps(WRITES).encode(), "application/json")
        if path == "/api/form-definition":
            return self._send(200, json.dumps(FORM_DEFINITION).encode(), "application/json")
        name = {"/": "apply.html", "/apply": "apply.html", "/apply/page2": "apply_page2.html",
                "/question-list": "question_list.html", "/submitted": "submitted.html"}.get(path)
        if name and (PAGES / name).exists():
            return self._send(200, (PAGES / name).read_bytes())
        if path.startswith("/static/") and (PAGES / path[8:]).exists():
            ctype = "text/javascript" if path.endswith(".js") else "text/css"
            return self._send(200, (PAGES / path[8:]).read_bytes(), ctype)
        return self._send(404, b"not found")

    def _write(self):
        path = urlparse(self.path).path
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        if path == "/__reset":
            with LOCK:
                WRITES.clear()
            return self._send(200, b"{}", "application/json")
        with LOCK:
            WRITES.append({"method": self.command, "path": path, "bytes": len(body)})
        if path == "/apply/submit":
            return self._send(200, b"<h1>Application submitted</h1>")
        return self._send(200, b'{"saved":true}', "application/json")

    do_POST = do_PUT = do_PATCH = do_DELETE = _write


def serve(port: int = 8766) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8766
    print(f"Mock portal on http://localhost:{port}/apply  (writes log: /__writes)")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
