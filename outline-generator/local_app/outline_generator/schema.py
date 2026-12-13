"""Form record schema, version 1.0 (design doc Section 4).

Every pipeline step validates against these models. `python -m outline_generator.schema`
writes form_record.schema.json next to the package.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1.0"

FormKind = Literal["application", "loi", "report", "other"]
PortalVendor = Literal[
    "blackbaud_grantmaking", "foundant_glm", "submittable", "google_forms", "generic_web", "none"
]
SourceType = Literal["portal_dom", "pdf_fillable", "pdf_flat", "screenshots", "google_form"]
AccessTier = Literal["public", "private", "never_share"]
ItemKind = Literal["question", "field", "contact_block", "table", "upload", "instruction"]
FieldType = Literal[
    "short_text", "long_text", "number", "currency", "percent", "date", "email", "phone", "url",
    "address", "dropdown", "radio", "checkbox_group", "single_checkbox", "file_upload", "table",
    "signature", "contact", "display_only",
]
LimitSource = Literal[
    "attribute", "validator_config", "counter_text", "label_text", "guidance_text", "pdf_field",
    "model_read",
]
OptionsSource = Literal["dom_select", "dom_inputs", "form_definition", "aria_listbox", "pdf_field", "model_read"]
ConditionOperator = Literal["equals", "any_of", "not_equals", "is_checked"]
ConditionSource = Literal["form_definition", "hidden_dom_rule", "full_view", "probe", "label_text"]
Confidence = Literal["high", "medium", "low"]
ExcludeReason = Literal[
    "asterisk", "required_notice", "autofilled", "status_indicator", "record_count", "welcome_text",
    "portal_contact_listing", "navigation", "duplicate", "other",
]
EditorialAction = Literal["omitted", "moved", "expanded", "merged", "relabeled", "marked_conditional", "missing_limit"]

TIER_ORDER = {"public": 0, "private": 1, "never_share": 2}
DEFAULT_TIER_REASON = {
    "public": "Funder posts the form openly",
    "private": "Captured behind an applicant login",
    "never_share": "Invite-only form",
}


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Org(_M):
    org_id: str
    name: str


class Provenance(_M):
    funder_name: str
    funder_short_name: str = Field(pattern=r"^[A-Za-z0-9]+$")
    opportunity_name: str
    form_kind: FormKind
    portal_vendor: PortalVendor
    source_type: SourceType
    url: Optional[str] = None
    capture_date: str
    capturing_org: Org
    account_holder_org: Optional[str] = None
    captured_by_user: str
    access_tier: AccessTier
    tier_reason: str
    tool_version: str
    adapter_name: str
    adapter_version: str
    snapshot_ref: str


class Page(_M):
    page_id: str
    title: str
    order: int
    visited: bool
    how_reached: Literal["auto", "user_clicked", "not_applicable"]
    field_census: int


class Condition(_M):
    depends_on: Optional[str] = None  # item_id of trigger; None when trigger unknown
    operator: ConditionOperator = "equals"
    values: list[str] = Field(default_factory=list)
    source: ConditionSource
    evidence: str


class Section(_M):
    section_id: str
    title: str
    page_id: str
    order: int
    parent_section_id: Optional[str] = None
    condition: Optional[Condition] = None
    guidance: Optional[str] = None
    trigger_unknown: bool = False


class Limit(_M):
    unit: Literal["words", "characters"]
    max: Optional[float] = None
    min: Optional[float] = None
    source: LimitSource
    evidence: str
    conflict: Optional[str] = None


class Option(_M):
    label: str
    value: Optional[str] = None
    order: int
    has_text_box: bool = False


class DomRef(_M):
    page_id: Optional[str] = None
    selector: str
    attrs: dict[str, str] = Field(default_factory=dict)


class Repeatable(_M):
    min: Optional[int] = None
    max: Optional[int] = None


class UploadRules(_M):
    file_types: list[str] = Field(default_factory=list)
    size_limit: Optional[str] = None
    count: Optional[int] = None


class Item(_M):
    item_id: str
    section_id: str
    order: int
    kind: ItemKind
    label: str
    guidance: Optional[str] = None
    field_type: FieldType
    required: Optional[bool] = None
    limits: list[Limit] = Field(default_factory=list)
    options: list[Option] = Field(default_factory=list)
    options_source: Optional[OptionsSource] = None
    multi_select: bool = False
    contact_parts: Optional[list[str]] = None
    table_columns: Optional[list[str]] = None
    table_rows: Optional[list[str]] = None
    repeatable: Optional[Repeatable] = None
    upload_rules: Optional[UploadRules] = None
    condition: Optional[Condition] = None
    dom_ref: DomRef
    evidence: list[str] = Field(default_factory=list)
    confidence: Confidence = "high"
    flags: list[str] = Field(default_factory=list)
    hidden_at_capture: bool = False


class Excluded(_M):
    text: str
    dom_ref: DomRef
    reason: ExcludeReason
    rule_or_model: Literal["rule", "model"]


class CensusEntry(_M):
    selector: str
    page_id: str
    maps_to: Optional[str] = None  # item_id, or "excluded:<n>", or None when unaccounted


class Check(_M):
    name: str
    result: Literal["pass", "warn", "fail"]
    detail: str


class Firewall(_M):
    writes_blocked: int = 0
    writes_allowed: int = 0


class Verification(_M):
    census_total: int = 0
    items_total: int = 0
    excluded_total: int = 0
    census_mapping: list[CensusEntry] = Field(default_factory=list)
    unaccounted: list[str] = Field(default_factory=list)
    pages_found: int = 0
    pages_visited: int = 0
    checks: list[Check] = Field(default_factory=list)
    firewall: Firewall = Field(default_factory=Firewall)
    reload_check: Literal["unchanged", "changed", "skipped"] = "skipped"
    estimated_accuracy: Optional[float] = None
    estimated_accuracy_text: Optional[str] = None


class EditorialDecision(_M):
    action: EditorialAction
    item_ids: list[str] = Field(default_factory=list)
    reason: str
    rendered_text: str


class FormRecord(_M):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    record_id: str
    form_key: str
    provenance: Provenance
    pages: list[Page]
    sections: list[Section]
    items: list[Item]
    excluded: list[Excluded] = Field(default_factory=list)
    verification: Verification = Field(default_factory=Verification)
    editorial_decisions: list[EditorialDecision] = Field(default_factory=list)
    model_calls: list[str] = Field(default_factory=list)
    report_notes: list[str] = Field(default_factory=list)  # source-format caveats for uploads

    # helpers -----------------------------------------------------------
    def item(self, item_id: str) -> Item:
        for it in self.items:
            if it.item_id == item_id:
                return it
        raise KeyError(item_id)

    def section(self, section_id: str) -> Section:
        for s in self.sections:
            if s.section_id == section_id:
                return s
        raise KeyError(section_id)


def write_json_schema(path: Path | None = None) -> Path:
    path = path or Path(__file__).resolve().parent / "form_record.schema.json"
    schema = FormRecord.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["title"] = "Form record v1.0"
    path.write_text(json.dumps(schema, indent=2))
    return path


if __name__ == "__main__":
    print(write_json_schema())
