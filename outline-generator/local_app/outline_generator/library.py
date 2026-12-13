"""Library: SQLite index plus one folder per capture (design doc Section 9).

Every read of a capture goes through can_view(); every export through
can_export(). No other module reads the captures table directly, so multi-user
rules later change these two functions rather than the whole app.
"""
from __future__ import annotations

import difflib
import gzip
import json
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from .schema import TIER_ORDER, FormRecord

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS orgs (org_id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS funders (funder_id INTEGER PRIMARY KEY, full_name TEXT UNIQUE NOT NULL, short_name TEXT NOT NULL,
  portal_vendors TEXT DEFAULT '[]', notes TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS forms (form_key TEXT PRIMARY KEY, funder_id INTEGER REFERENCES funders(funder_id),
  opportunity_name TEXT, form_kind TEXT);
CREATE TABLE IF NOT EXISTS captures (record_id TEXT PRIMARY KEY, form_key TEXT REFERENCES forms(form_key), capture_date TEXT,
  tier TEXT NOT NULL, capturing_org TEXT, account_holder_org TEXT, source_type TEXT, vendor TEXT, tool_version TEXT,
  adapter_name TEXT, adapter_version TEXT, estimated_accuracy TEXT, folder TEXT, docx_path TEXT);
CREATE TABLE IF NOT EXISTS corrections (id INTEGER PRIMARY KEY, record_id TEXT REFERENCES captures(record_id), item_id TEXT,
  what_was_wrong TEXT, corrected_value TEXT, date TEXT);
CREATE TABLE IF NOT EXISTS tier_log (id INTEGER PRIMARY KEY, record_id TEXT, old_tier TEXT, new_tier TEXT, confirmed INTEGER,
  date TEXT, note TEXT);
"""

EXPORT_DESTINATIONS = {"file_export", "shared_library", "sync", "bulk"}


class TierError(Exception):
    pass


# ------------------------------------------------------------ access rules
def can_view(capture: dict, viewer_org: str) -> bool:
    """Version 1: the capturing org sees every tier; others see only public."""
    if capture["tier"] == "public":
        return True
    return capture["capturing_org"] == viewer_org


def can_export(capture: dict, destination: str, effective_tier: Optional[str] = None) -> bool:
    """Only public-tier forms leave the library. never_share is excluded from every export, sync and bulk operation."""
    if destination not in EXPORT_DESTINATIONS:
        raise ValueError(f"unknown export destination {destination}")
    tier = effective_tier or capture["tier"]
    if tier == "never_share" or capture["tier"] == "never_share":
        return False
    return tier == "public"


class Library:
    def __init__(self, home: Path, capturing_org: tuple[str, str] = ("org_001", "FundingForge")):
        self.home = Path(home)
        self.captures_dir = self.home / "captures"
        self.captures_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.home / "library.sqlite"
        self.org_id = capturing_org[0]
        with self._db() as db:
            db.executescript(SCHEMA_SQL)
            db.execute("INSERT OR IGNORE INTO orgs VALUES (?,?,?)", (capturing_org[0], capturing_org[1], "capturing"))

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    # ----------------------------------------------------------- writing
    def save_capture(self, record: FormRecord, raw: dict, docx_path: Optional[Path], report: dict,
                     model_dir: Optional[Path] = None, snapshots: Optional[dict[str, str]] = None) -> Path:
        folder = self.captures_dir / record.record_id
        (folder / "snapshots").mkdir(parents=True, exist_ok=True)
        (folder / "model").mkdir(exist_ok=True)
        (folder / "record.json").write_text(record.model_dump_json(indent=1))
        with gzip.open(folder / "raw_capture.json.gz", "wt") as f:
            json.dump(raw, f)
        (folder / "report.json").write_text(json.dumps(report, indent=1))
        if docx_path and Path(docx_path).exists():
            shutil.copy(docx_path, folder / "outline.docx")
        if model_dir and Path(model_dir).exists() and Path(model_dir) != folder / "model":
            for f in Path(model_dir).glob("*.json"):
                shutil.copy(f, folder / "model" / f.name)
        for name, html in (snapshots or {}).items():
            with gzip.open(folder / "snapshots" / f"{name}.html.gz", "wt") as f:
                f.write(html)
        p = record.provenance
        with self._db() as db:
            if p.account_holder_org:
                db.execute("INSERT OR IGNORE INTO orgs VALUES (?,?,?)", ("acct:" + p.account_holder_org, p.account_holder_org, "account_holder"))
            row = db.execute("SELECT funder_id, portal_vendors FROM funders WHERE full_name=?", (p.funder_name,)).fetchone()
            if row:
                fid = row["funder_id"]
                vendors = set(json.loads(row["portal_vendors"] or "[]")) | {p.portal_vendor}
                db.execute("UPDATE funders SET short_name=?, portal_vendors=? WHERE funder_id=?", (p.funder_short_name, json.dumps(sorted(vendors)), fid))
            else:
                fid = db.execute("INSERT INTO funders(full_name, short_name, portal_vendors) VALUES (?,?,?)",
                                 (p.funder_name, p.funder_short_name, json.dumps([p.portal_vendor]))).lastrowid
            db.execute("INSERT OR IGNORE INTO forms VALUES (?,?,?,?)", (record.form_key, fid, p.opportunity_name, p.form_kind))
            db.execute("INSERT OR REPLACE INTO captures VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                record.record_id, record.form_key, p.capture_date, p.access_tier, p.capturing_org.org_id, p.account_holder_org,
                p.source_type, p.portal_vendor, p.tool_version, p.adapter_name, p.adapter_version,
                record.verification.estimated_accuracy_text, str(folder), str(docx_path) if docx_path else None))
        return folder

    # ----------------------------------------------------------- reading
    def _row(self, record_id: str) -> Optional[dict]:
        with self._db() as db:
            r = db.execute("SELECT c.*, f.funder_id, f.opportunity_name, f.form_kind, fu.full_name AS funder_name, fu.short_name "
                           "FROM captures c JOIN forms f USING(form_key) JOIN funders fu USING(funder_id) WHERE record_id=?", (record_id,)).fetchone()
        return dict(r) if r else None

    def get_capture(self, record_id: str, viewer_org: Optional[str] = None) -> Optional[dict]:
        row = self._row(record_id)
        if not row or not can_view(row, viewer_org or self.org_id):
            return None
        return row

    def load_record(self, record_id: str, viewer_org: Optional[str] = None) -> Optional[FormRecord]:
        row = self.get_capture(record_id, viewer_org)
        if not row:
            return None
        return FormRecord.model_validate_json((Path(row["folder"]) / "record.json").read_text())

    def load_report(self, record_id: str, viewer_org: Optional[str] = None) -> Optional[dict]:
        row = self.get_capture(record_id, viewer_org)
        if not row:
            return None
        return json.loads((Path(row["folder"]) / "report.json").read_text())

    def list_captures(self, viewer_org: Optional[str] = None, q: str = "", funder: str = "", vendor: str = "", tier: str = "",
                      date_from: str = "", date_to: str = "") -> list[dict]:
        sql = ("SELECT c.*, f.opportunity_name, f.form_kind, fu.full_name AS funder_name, fu.short_name "
               "FROM captures c JOIN forms f USING(form_key) JOIN funders fu USING(funder_id) WHERE 1=1")
        args: list[Any] = []
        if q:
            sql += " AND (fu.full_name LIKE ? OR f.opportunity_name LIKE ? OR c.form_key LIKE ?)"
            args += [f"%{q}%"] * 3
        if funder:
            sql += " AND fu.full_name = ?"
            args.append(funder)
        if vendor:
            sql += " AND c.vendor = ?"
            args.append(vendor)
        if tier:
            sql += " AND c.tier = ?"
            args.append(tier)
        if date_from:
            sql += " AND c.capture_date >= ?"
            args.append(date_from)
        if date_to:
            sql += " AND c.capture_date <= ?"
            args.append(date_to + "T23:59:59")
        sql += " ORDER BY c.capture_date DESC"
        with self._db() as db:
            rows = [dict(r) for r in db.execute(sql, args).fetchall()]
        viewer = viewer_org or self.org_id
        return [r for r in rows if can_view(r, viewer)]

    def funders(self) -> list[dict]:
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM funders ORDER BY full_name").fetchall()]

    def effective_tier(self, form_key: str) -> str:
        """If one form has captures at different tiers, the strictest governs."""
        with self._db() as db:
            tiers = [r["tier"] for r in db.execute("SELECT tier FROM captures WHERE form_key=?", (form_key,)).fetchall()]
        return max(tiers, key=lambda t: TIER_ORDER[t]) if tiers else "private"

    # ------------------------------------------------------------ tiers
    def change_tier(self, record_id: str, new_tier: str, confirmed: bool = False, note: str = "") -> dict:
        if new_tier not in TIER_ORDER:
            raise TierError(f"unknown tier {new_tier}")
        row = self.get_capture(record_id)
        if not row:
            raise TierError("capture not found")
        old = row["tier"]
        lowering = TIER_ORDER[new_tier] < TIER_ORDER[old]
        if lowering and not confirmed:
            raise TierError(f"Lowering the tier from {old} to {new_tier} needs confirmation.")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._db() as db:
            db.execute("UPDATE captures SET tier=? WHERE record_id=?", (new_tier, record_id))
            db.execute("INSERT INTO tier_log(record_id, old_tier, new_tier, confirmed, date, note) VALUES (?,?,?,?,?,?)",
                       (record_id, old, new_tier, int(confirmed), now, note))
        rec_path = Path(row["folder"]) / "record.json"
        rec = FormRecord.model_validate_json(rec_path.read_text())
        rec.provenance.access_tier = new_tier
        from .schema import DEFAULT_TIER_REASON
        rec.provenance.tier_reason = note or DEFAULT_TIER_REASON[new_tier]
        rec_path.write_text(rec.model_dump_json(indent=1))
        return {"record_id": record_id, "old": old, "new": new_tier, "lowered": lowering}

    def tier_log(self, record_id: str) -> list[dict]:
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM tier_log WHERE record_id=? ORDER BY id", (record_id,)).fetchall()]

    # ----------------------------------------------------------- exports
    def export(self, record_ids: list[str], destination: str, out_dir: Path) -> dict:
        """Copy records allowed by can_export to out_dir. Returns what was exported and what was refused."""
        out_dir.mkdir(parents=True, exist_ok=True)
        done, refused = [], []
        for rid in record_ids:
            row = self.get_capture(rid)
            if not row:
                refused.append({"record_id": rid, "reason": "not viewable"})
                continue
            if not can_export(row, destination, self.effective_tier(row["form_key"])):
                refused.append({"record_id": rid, "reason": f"tier {row['tier']} (form tier {self.effective_tier(row['form_key'])})"})
                continue
            shutil.copy(Path(row["folder"]) / "record.json", out_dir / f"{rid}.json")
            done.append(rid)
        return {"exported": done, "refused": refused}

    def export_all(self, destination: str, out_dir: Path) -> dict:
        return self.export([r["record_id"] for r in self.list_captures()], destination, out_dir)

    # ------------------------------------------------------- corrections
    def add_correction(self, record_id: str, item_id: str, what_was_wrong: str, corrected_value: str) -> int:
        if not self.get_capture(record_id):
            raise KeyError(record_id)
        with self._db() as db:
            return db.execute("INSERT INTO corrections(record_id, item_id, what_was_wrong, corrected_value, date) VALUES (?,?,?,?,?)",
                              (record_id, item_id, what_was_wrong, corrected_value, datetime.now(timezone.utc).isoformat(timespec="seconds"))).lastrowid

    def corrections(self, record_id: Optional[str] = None) -> list[dict]:
        with self._db() as db:
            if record_id:
                return [dict(r) for r in db.execute("SELECT * FROM corrections WHERE record_id=? ORDER BY id", (record_id,)).fetchall()]
            return [dict(r) for r in db.execute("SELECT * FROM corrections ORDER BY id").fetchall()]

    # --------------------------------------------------- recapture diff
    def previous_capture(self, record_id: str) -> Optional[str]:
        row = self.get_capture(record_id)
        if not row:
            return None
        with self._db() as db:
            r = db.execute("SELECT record_id FROM captures WHERE form_key=? AND capture_date < ? ORDER BY capture_date DESC LIMIT 1",
                           (row["form_key"], row["capture_date"])).fetchone()
        return r["record_id"] if r and self.get_capture(r["record_id"]) else None

    def compare(self, old_id: str, new_id: str) -> dict:
        a, b = self.load_record(old_id), self.load_record(new_id)
        if not a or not b:
            raise KeyError("capture not found")
        return compare_records(a, b)


def _nk(s: str) -> str:
    import re
    return re.sub(r"[^a-z0-9 ]", "", s.lower()).strip()


def compare_records(a: FormRecord, b: FormRecord) -> dict:
    """Plain comparison: questions added, removed, reworded; limits and options changed."""
    ai = [i for i in a.items if i.kind != "instruction"]
    bi = [i for i in b.items if i.kind != "instruction"]
    matched_b = set()
    pairs = []
    removed = []
    for x in ai:
        best, score = None, 0.0
        for y in bi:
            if y.item_id in matched_b:
                continue
            s = difflib.SequenceMatcher(None, _nk(x.label), _nk(y.label)).ratio()
            if s > score:
                best, score = y, s
        if best and score >= 0.6:
            matched_b.add(best.item_id)
            pairs.append((x, best, score))
        else:
            removed.append(x.label)
    added = [y.label for y in bi if y.item_id not in matched_b]
    reworded, limits, options = [], [], []
    for x, y, s in pairs:
        if _nk(x.label) != _nk(y.label):
            reworded.append({"old": x.label, "new": y.label})
        la = sorted((l.unit, l.min, l.max) for l in x.limits)
        lb = sorted((l.unit, l.min, l.max) for l in y.limits)
        if la != lb:
            fmt = lambda ls: ", ".join(f"{'' if mn is None else str(int(mn)) + ' to '}{'' if mx is None else int(mx)} {u}" for u, mn, mx in ls) or "none"
            limits.append({"question": y.label, "old": fmt(la), "new": fmt(lb)})
        oa, ob = [o.label for o in x.options], [o.label for o in y.options]
        if oa != ob:
            options.append({"question": y.label, "added": [o for o in ob if o not in oa], "removed": [o for o in oa if o not in ob],
                            "reordered": sorted(oa) == sorted(ob)})
    return {"old": a.record_id, "new": b.record_id, "added": added, "removed": removed, "reworded": reworded,
            "limits_changed": limits, "options_changed": options}
