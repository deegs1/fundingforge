"""The processing pipeline: normalize -> judge -> verify -> render -> check -> store."""
from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import judgment, renderer, verifier
from .config import Config
from .library import Library
from .normalizer import Normalized, normalize
from .schema import FormRecord


@dataclass
class PipelineResult:
    record: FormRecord
    report: dict
    docx_path: Optional[Path]
    delivered: bool
    problems: list[str] = field(default_factory=list)
    folder: Optional[Path] = None
    normalized: Optional[Normalized] = None

    @property
    def summary(self) -> str:
        n = len(self.record.items)
        k = len(self.report.get("check_these", []))
        if not self.delivered:
            return f"Outline not delivered: {'; '.join(self.problems[:3])}"
        return f"{n} items captured, {k} to check"


def process(raw: dict, *, api_key: Optional[str] = None, model: str = "claude-sonnet-5-5", output_folder: Optional[Path] = None,
            library: Optional[Library] = None, capturing_org: Optional[dict] = None, captured_by: Optional[str] = None,
            record_hook=None, snapshots: Optional[dict[str, str]] = None) -> PipelineResult:
    meta = raw.setdefault("meta", {})
    if capturing_org:
        meta.setdefault("capturing_org", capturing_org)
    if captured_by:
        meta.setdefault("captured_by_user", captured_by)
    n = normalize(raw)
    if record_hook:
        record_hook(n)
    FormRecord.model_validate(n.record.model_dump())
    counts_before = (len(n.record.items), len(n.record.excluded))

    work = Path(tempfile.mkdtemp(prefix="og_"))
    model_dir = work / "model"
    jr = judgment.run(n, api_key, model, model_dir)
    n.record.model_calls = jr.call_files
    verifier.run_checks(n, jr, counts_before)
    lines_report, report = verifier.build_report(n.record)
    lines = renderer.build_lines(n.record, lines_report)

    out_folder = Path(output_folder) if output_folder else work
    out_folder.mkdir(parents=True, exist_ok=True)
    docx_path = renderer.output_filename(n.record, out_folder)
    renderer.write_docx(lines, docx_path)

    style = renderer.check_style(docx_path, lines)
    rt = renderer.round_trip(docx_path, n.record)
    verifier._check(n.record, "render_round_trip", "pass" if rt.ok else "fail", "all labels, options, markers and headers found in order" if rt.ok else "; ".join(rt.problems[:10]))
    verifier._check(n.record, "house_style", "pass" if style.ok else "fail", "style checker passed" if style.ok else "; ".join(style.problems[:10]))
    report["checks"] = [c.model_dump() for c in n.record.verification.checks]
    problems = []
    delivered = rt.ok and style.ok
    if not delivered:
        problems = (["house style: " + p for p in style.problems] + ["round trip: " + p for p in rt.problems])
        failed = docx_path.with_suffix(".FAILED_CHECKS.docx")
        docx_path.replace(failed)
        docx_path = failed
    FormRecord.model_validate(n.record.model_dump())
    folder = None
    if library:
        folder = library.save_capture(n.record, raw, docx_path, report, model_dir, snapshots)
        if delivered:
            pass
    return PipelineResult(record=n.record, report=report, docx_path=docx_path if delivered else None, delivered=delivered,
                          problems=problems, folder=folder, normalized=n)


def process_with_config(raw: dict, cfg: Config, library: Library, snapshots: Optional[dict[str, str]] = None) -> PipelineResult:
    return process(raw, api_key=cfg.api_key(), model=cfg.model, output_folder=cfg.output_folder, library=library,
                   capturing_org={"org_id": cfg.capturing_org_id, "name": cfg.capturing_org_name}, captured_by=cfg.captured_by_user,
                   snapshots=snapshots)


if __name__ == "__main__":
    import sys

    raw = json.loads(Path(sys.argv[1]).read_text())
    res = process(raw, output_folder=Path(sys.argv[2]) if len(sys.argv) > 2 else Path("."))
    print(res.summary, res.docx_path)
    print("\n".join(res.report["lines"]))
