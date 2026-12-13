"""Local server (FastAPI) on 127.0.0.1 only.

The extension pairs once with the code shown on the home page and sends it in
the X-OG-Token header. Browser pages (upload, library) use a cookie set by the
bookmark link that the installer creates. Requests whose Host is not 127.0.0.1
or localhost are refused, so other websites cannot reach the app.
"""
from __future__ import annotations

import gzip
import html
import json
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from . import __version__, uploads
from .config import Config, load
from .library import Library, TierError
from .pipeline import process_with_config
from .schema import TIER_ORDER

CSS = """body{font:15px/1.5 -apple-system,system-ui,sans-serif;max-width:980px;margin:24px auto;padding:0 16px;color:#1f2937}
a{color:#1d4ed8}nav a{margin-right:14px}h1{font-size:22px}table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #e5e7eb;padding:6px;text-align:left;vertical-align:top}
.code{font:700 28px monospace;letter-spacing:3px;background:#f3f4f6;padding:8px 14px;display:inline-block;border-radius:6px}
.flag{color:#92400e}.bad{color:#b91c1c;font-weight:700}.ok{color:#047857;font-weight:700}label{display:block;margin:8px 0}
input,select,textarea{font:inherit;padding:5px}pre{white-space:pre-wrap;background:#f9fafb;padding:12px;border-radius:6px}
button{font:inherit;padding:6px 14px;border-radius:6px;border:1px solid #1d4ed8;background:#1d4ed8;color:#fff;cursor:pointer}
.muted{color:#6b7280}.pill{font-size:12px;padding:1px 8px;border-radius:10px;background:#eef2ff}"""


def page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{html.escape(title)}</title><style>{CSS}</style></head>
<body><nav><a href="/">Home</a><a href="/upload">Upload</a><a href="/library">Library</a><a href="/snapshots">Snapshots</a><a href="/review">Test set</a></nav>
<h1>{html.escape(title)}</h1>{body}<p class="muted">Outline Generator {__version__}</p></body></html>""")


e = html.escape


def create_app(cfg: Optional[Config] = None) -> FastAPI:
    cfg = cfg or load()
    lib = Library(cfg.home, (cfg.capturing_org_id, cfg.capturing_org_name))
    app = FastAPI(title="Outline Generator", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.cfg = cfg
    app.state.lib = lib
    session_secret = cfg.token

    @app.middleware("http")
    async def guard(request: Request, call_next):
        host = (request.headers.get("host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost", "testserver"):
            return JSONResponse({"detail": "forbidden host"}, status_code=403)
        path = request.url.path
        token_ok = secrets.compare_digest(request.headers.get("x-og-token", ""), cfg.token)
        cookie_ok = secrets.compare_digest(request.cookies.get("og_session", ""), session_secret)
        if path == "/" and request.query_params.get("code"):
            if secrets.compare_digest(request.query_params["code"], cfg.token):
                resp = RedirectResponse("/", status_code=303)
                resp.set_cookie("og_session", session_secret, httponly=True, samesite="strict")
                return resp
        if path.startswith("/api/"):
            if not token_ok:
                return JSONResponse({"detail": "Not paired: enter the pairing code from the local app's home page."}, status_code=401)
        elif path != "/" and not (cookie_ok or token_ok):
            return page("Please open the app from its bookmark", "<p>This page needs the bookmark the installer created "
                        "(it carries your pairing code). Or go to the <a href='/'>home page</a> and enter the code.</p>")
        if request.method == "POST" and not path.startswith("/api/") and not token_ok:
            # browser form posts must come from our own pages
            origin = request.headers.get("origin") or request.headers.get("referer") or ""
            if origin and not re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?(/|$)", origin):
                return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
        return await call_next(request)

    # ---------------------------------------------------------------- home
    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        signed_in = secrets.compare_digest(request.cookies.get("og_session", ""), session_secret)
        key = "set" if cfg.api_key() else "<span class='bad'>not set</span> (judgment calls are skipped; screenshots cannot be read)"
        body = f"""<p>Pairing code for the Chrome extension:</p><p class="code">{e(cfg.token) if signed_in else '••••••••'}</p>
<p class="muted">{'Paste this code into the extension side panel once.' if signed_in else 'Open the app from its bookmark to see the code, or add ?code=YOURCODE to this address.'}</p>
<form method="get" action="/"><label>Have the code? <input name="code" autocomplete="off"></label><button>Open</button></form>
<h2>Status</h2><table><tr><td>Library folder</td><td>{e(str(cfg.home))}</td></tr>
<tr><td>Word files saved to</td><td>{e(str(cfg.output_folder))}</td></tr><tr><td>Model</td><td>{e(cfg.model)}</td></tr>
<tr><td>Anthropic API key</td><td>{key}</td></tr></table>"""
        return page("Outline Generator", body)

    @app.get("/api/ping")
    def ping():
        return {"ok": True, "version": __version__}

    # ------------------------------------------------------------ capture
    def result_json(res) -> dict:
        rid = res.record.record_id
        return {"record_id": rid, "summary": res.summary, "delivered": res.delivered, "problems": res.problems[:10],
                "docx_url": f"/files/docx/{rid}" if res.delivered else None, "report_url": f"/report/{rid}",
                "library_url": f"/library/{rid}", "docx_path": str(res.docx_path) if res.docx_path else None}

    @app.post("/api/capture")
    async def capture(request: Request):
        raw = await request.json()
        if not isinstance(raw, dict) or "pages" not in raw:
            raise HTTPException(400, "not a raw capture")
        _assert_answer_free(raw)
        res = process_with_config(raw, cfg, lib)
        return result_json(res)

    @app.post("/api/snapshot")
    async def snapshot(request: Request):
        snap = await request.json()
        host = re.sub(r"[^a-z0-9.-]", "_", (snap.get("url") or "page").split("/")[2] if "//" in (snap.get("url") or "") else "page")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        folder = cfg.snapshots_dir / f"{stamp}_{host}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "page.html").write_text(snap.get("html") or "")
        (folder / "elements.json").write_text(json.dumps(snap.get("elements") or [], indent=1))
        (folder / "definitions.json").write_text(json.dumps(snap.get("definitions") or [], indent=1))
        (folder / "requests.json").write_text(json.dumps(snap.get("requests") or [], indent=1))
        (folder / "meta.json").write_text(json.dumps({k: snap.get(k) for k in ("url", "adapter", "storage_keys", "indexeddb")}, indent=1))
        return {"path": str(folder)}

    # -------------------------------------------------------------- files
    @app.get("/files/docx/{record_id}")
    def docx(record_id: str):
        row = lib.get_capture(record_id)
        if not row or not row.get("docx_path") or not Path(row["docx_path"]).exists() or "FAILED_CHECKS" in row["docx_path"]:
            raise HTTPException(404, "Word file not found")
        p = Path(row["docx_path"])
        return FileResponse(p, filename=p.name, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")

    @app.get("/report/{record_id}", response_class=HTMLResponse)
    def report(record_id: str):
        rep = lib.load_report(record_id)
        if rep is None:
            raise HTTPException(404)
        checks = "".join(f"<tr><td>{e(c['name'])}</td><td class='{ 'ok' if c['result']=='pass' else ('flag' if c['result']=='warn' else 'bad')}'>{e(c['result'])}</td><td>{e(c['detail'])}</td></tr>" for c in rep["checks"])
        return page("Capture report", f"<pre>{e(chr(10).join(rep['lines']))}</pre><h2>All checks</h2><table>{checks}</table>"
                                      f"<p><a href='/library/{e(record_id)}'>Open in library</a></p>")

    # ------------------------------------------------------------- upload
    @app.get("/upload", response_class=HTMLResponse)
    def upload_form():
        return page("Upload a PDF or screenshots", """<form method="post" enctype="multipart/form-data">
<label>One PDF, or several screenshots in page order <input type="file" name="files" multiple accept=".pdf,.png,.jpg,.jpeg,.webp" required></label>
<label>Funder name <input name="funder_name" required size="50"></label>
<label>Short name for the file (letters and digits, optional) <input name="funder_short_name" pattern="[A-Za-z0-9]*"></label>
<label>Form type <select name="form_kind"><option value="application">Application</option><option value="loi">LOI</option><option value="report">Report</option><option value="other">Other</option></select></label>
<label>Opportunity name <input name="opportunity_name" required size="50"></label>
<label>Applicant organization <input name="account_holder_org" size="40"></label>
<label>Access tier <select name="access_tier"><option value="private">Private</option><option value="public">Public (downloaded from the funder's public site)</option><option value="never_share">Never share</option></select></label>
<button>Process</button></form>""")

    @app.post("/upload", response_class=HTMLResponse)
    async def upload(files: list[UploadFile] = File(...), funder_name: str = Form(...), funder_short_name: str = Form(""),
                     form_kind: str = Form("application"), opportunity_name: str = Form(...), account_holder_org: str = Form(""),
                     access_tier: str = Form("private")):
        meta = {"funder_name": funder_name, "funder_short_name": funder_short_name, "form_kind": form_kind,
                "opportunity_name": opportunity_name, "account_holder_org": account_holder_org or None, "access_tier": access_tier}
        datas = [(f.filename or "file", await f.read()) for f in files]
        try:
            if len(datas) == 1 and datas[0][0].lower().endswith(".pdf"):
                data = datas[0][1]
                if uploads.pdf_has_fields(data):
                    raw = uploads.process_fillable_pdf(data, meta)
                else:
                    raw = uploads.process_flat_pdf(data, meta, cfg.api_key(), cfg.model)
            elif all(not n.lower().endswith(".pdf") for n, _ in datas):
                raw = uploads.process_screenshots(datas, meta, cfg.api_key(), cfg.model)
            else:
                raise ValueError("Upload one PDF, or one or more screenshots (not both).")
        except ValueError as ex:
            return page("Upload problem", f"<p class='bad'>{e(str(ex))}</p><p><a href='/upload'>Back</a></p>")
        res = process_with_config(raw, cfg, lib)
        r = result_json(res)
        links = f"<a href='{r['docx_url']}'>Open Word file</a> · " if r["docx_url"] else ""
        return page("Upload processed", f"<p class='result'><b>{e(r['summary'])}</b></p><p>{links}<a href='{r['report_url']}'>Open capture report</a> · "
                                        f"<a href='{r['library_url']}'>Show in library</a></p><p class='muted'>Saved to {e(r['docx_path'] or '(not delivered)')}</p>")

    # ------------------------------------------------------------ library
    @app.get("/library", response_class=HTMLResponse)
    def library(q: str = "", funder: str = "", vendor: str = "", tier: str = "", date_from: str = "", date_to: str = ""):
        rows = lib.list_captures(q=q, funder=funder, vendor=vendor, tier=tier, date_from=date_from, date_to=date_to)
        funders = "".join(f"<option {'selected' if f['full_name']==funder else ''}>{e(f['full_name'])}</option>" for f in lib.funders())
        opt = lambda vals, cur: "".join(f"<option value='{v}' {'selected' if v==cur else ''}>{v or 'any'}</option>" for v in vals)
        trs = "".join(
            f"<tr><td><a href='/library/{r['record_id']}'>{e(r['funder_name'])}</a><br><span class='muted'>{e(r['opportunity_name'])} ({e(r['form_kind'])})</span></td>"
            f"<td>{e(r['vendor'])}</td><td><span class='pill'>{e(r['tier'])}</span></td><td>{e((r['capture_date'] or '')[:16].replace('T',' '))}</td>"
            f"<td>{e(r['estimated_accuracy'] or '')}</td></tr>" for r in rows)
        form = f"""<form><input name="q" value="{e(q)}" placeholder="Search"> <select name="funder"><option value="">any funder</option>{funders}</select>
<select name="vendor">{opt(['', 'foundant_glm', 'submittable', 'blackbaud_grantmaking', 'google_forms', 'generic_web', 'none'], vendor)}</select>
<select name="tier">{opt(['', 'public', 'private', 'never_share'], tier)}</select> from <input type="date" name="date_from" value="{e(date_from)}"> to <input type="date" name="date_to" value="{e(date_to)}"> <button>Filter</button></form>"""
        exp = """<form method="post" action="/library/export"><button>Export allowed records</button> <span class="muted">Only public-tier forms are exported; never-share forms are never included.</span></form>"""
        return page("Library", form + f"<table><tr><th>Funder / form</th><th>Portal</th><th>Tier</th><th>Captured</th><th>Confidence</th></tr>{trs}</table>" + exp)

    @app.post("/library/export", response_class=HTMLResponse)
    def export():
        out = cfg.home / "exports" / datetime.now().strftime("%Y%m%d_%H%M%S")
        r = lib.export_all("file_export", out)
        return page("Export", f"<p>Exported {len(r['exported'])} record(s) to {e(str(out))}.</p><p>Not exported (tier rules): {len(r['refused'])}.</p>")

    @app.get("/library/{record_id}", response_class=HTMLResponse)
    def detail(record_id: str, msg: str = ""):
        rec = lib.load_record(record_id)
        row = lib.get_capture(record_id)
        if not rec:
            raise HTTPException(404)
        p = rec.provenance
        prov = "".join(f"<tr><td>{e(k)}</td><td>{e(str(v))}</td></tr>" for k, v in p.model_dump().items())
        items = "".join(f"<tr><td>{e(i.item_id)}</td><td>{e(i.label[:120])}</td><td>{e(i.field_type)}</td><td>{e(i.confidence)}</td><td>{e(', '.join(i.flags))}</td></tr>" for i in rec.items)
        prev = lib.previous_capture(record_id)
        cmp_html = ""
        if prev:
            c = lib.compare(prev, record_id)
            cmp_html = "<h2>Changes since the previous capture</h2><pre>" + e(_compare_text(c)) + "</pre>"
        corr = "".join(f"<tr><td>{e(c['item_id'])}</td><td>{e(c['what_was_wrong'])}</td><td>{e(c['corrected_value'])}</td><td>{e(c['date'][:10])}</td></tr>" for c in lib.corrections(record_id))
        tiers = "".join(f"<option value='{t}' {'selected' if t == row['tier'] else ''}>{t}</option>" for t in TIER_ORDER)
        item_opts = "".join(f"<option value='{i.item_id}'>{e(i.item_id)}: {e(i.label[:60])}</option>" for i in rec.items)
        body = f"""<p class="flag">{e(msg)}</p>
<p><a href="/files/docx/{record_id}">Open Word file</a> · <a href="/report/{record_id}">Capture report</a></p>
<h2>Provenance</h2><table>{prov}</table><p>Form tier (strictest across captures): <b>{e(lib.effective_tier(rec.form_key))}</b></p>
<h2>Access tier</h2><form method="post" action="/library/{record_id}/tier"><select name="tier">{tiers}</select>
<label><input type="checkbox" name="confirm" value="1"> I confirm lowering the tier (needed only to make it less strict)</label>
<input name="note" placeholder="Reason (optional)" size="40"> <button>Change tier</button></form>
<h2>Log a correction</h2><form method="post" action="/library/{record_id}/correction"><select name="item_id">{item_opts}</select>
<label>What was wrong <input name="what" size="60" required></label><label>Correct value <input name="value" size="60"></label><button>Save correction</button></form>
<table><tr><th>Item</th><th>What was wrong</th><th>Correct value</th><th>Date</th></tr>{corr}</table>
{cmp_html}<h2>Items</h2><table><tr><th>ID</th><th>Label</th><th>Type</th><th>Confidence</th><th>Flags</th></tr>{items}</table>"""
        return page(f"{p.funder_name}: {p.opportunity_name}", body)

    @app.post("/library/{record_id}/tier")
    def tier(record_id: str, tier: str = Form(...), confirm: str = Form(""), note: str = Form("")):
        try:
            r = lib.change_tier(record_id, tier, confirmed=bool(confirm), note=note)
            msg = f"Tier changed from {r['old']} to {r['new']}."
        except TierError as ex:
            msg = str(ex)
        return RedirectResponse(f"/library/{record_id}?msg={msg}", status_code=303)

    @app.post("/library/{record_id}/correction")
    def correction(record_id: str, item_id: str = Form(...), what: str = Form(...), value: str = Form("")):
        lib.add_correction(record_id, item_id, what, value)
        return RedirectResponse(f"/library/{record_id}?msg=Correction saved.", status_code=303)

    # ---------------------------------------------------------- snapshots
    @app.get("/snapshots", response_class=HTMLResponse)
    def snapshots():
        rows = sorted(cfg.snapshots_dir.glob("*/meta.json"), reverse=True)
        trs = "".join(f"<tr><td><a href='/snapshots/{p.parent.name}'>{e(p.parent.name)}</a></td><td>{e(json.loads(p.read_text()).get('adapter') or '')}</td></tr>" for p in rows)
        return page("Snapshots", f"<p>Saved with the extension's “Save snapshot” button. Typed answers are removed and scripts are disabled.</p><table>{trs}</table>")

    @app.get("/snapshots/{name}", response_class=HTMLResponse)
    def snapshot_view(name: str):
        f = cfg.snapshots_dir / Path(name).name / "page.html"
        if not f.exists():
            raise HTTPException(404)
        # served with a strict CSP so nothing in the saved page can run or load
        return HTMLResponse(f.read_text(), headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:"})

    # --------------------------------------------------------- test set review
    from .eval import review as review_mod
    review_mod.mount(app, cfg, page)

    return app


def _compare_text(c: dict) -> str:
    out = []
    out += [f"Added: {x}" for x in c["added"]]
    out += [f"Removed: {x}" for x in c["removed"]]
    out += [f"Reworded: {x['old']}  ->  {x['new']}" for x in c["reworded"]]
    out += [f"Limit changed for {x['question']}: {x['old']} -> {x['new']}" for x in c["limits_changed"]]
    out += [f"Options changed for {x['question']}: added {x['added']}, removed {x['removed']}" for x in c["options_changed"]]
    return "\n".join(out) or "No changes."


ANSWER_KEYS = re.compile(r"^(value|answer|response|savedvalue)$", re.I)


def _assert_answer_free(raw: dict):
    """Defense in depth: a raw capture must not carry answer values."""
    for p in raw.get("pages") or []:
        for b in p.get("blocks") or []:
            for k in (b.get("attrs") or {}):
                if k.lower() == "value":
                    raise HTTPException(400, "raw capture contains an answer value")


def main():
    import uvicorn

    cfg = load()
    print(f"Outline Generator on http://127.0.0.1:{cfg.port}/?code={cfg.token}")
    uvicorn.run(create_app(cfg), host="127.0.0.1", port=cfg.port, log_level="warning")


if __name__ == "__main__":
    main()
