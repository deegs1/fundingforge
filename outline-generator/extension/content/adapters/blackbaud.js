/*
 * Blackbaud Grantmaking, Applicant and Grantee Portal. PROVISIONAL selectors.
 * Administrators report the visible counter can differ from the field's real
 * limit, so both are captured and the normalizer flags any conflict.
 */
OG.registerAdapter({
  id: "blackbaud_grantmaking",
  version: "0.1.0",
  vendor: "blackbaud_grantmaking",
  detect(url, doc) {
    const mock = doc.querySelector('meta[name="og-mock-vendor"]');
    if (mock && mock.content === "blackbaud_grantmaking") return 0.9;
    if (/blackbaud/i.test(url.hostname) && /grant|applicant|portal/i.test(url.href + doc.title)) return 0.85;
    return 0;
  },
  formRoot: (doc) => doc.querySelector("form, main, [role=main]") || doc.body,
  sectionSelector: "h2, h3, .section-header, [role=heading]",
  questionContainerSelector: ".form-group, .bb-form-field, .field",
  questionLabelSelector: "label, .control-label",
  helpSelector: ".help-block, .bb-help-text, .field-hint",
  listPages: (doc) => Array.from(doc.querySelectorAll(".bb-wizard-step, .wizard-steps li, [role=tab]")).map((a, i) => ({ page_id: "p" + (i + 1), title: OG.clean(a.textContent), selector: OG.cssPath(a), current: a.getAttribute("aria-selected") === "true" || a.classList.contains("active"), safe: false })),
  stepperCount: (doc) => doc.querySelectorAll(".bb-wizard-step, .wizard-steps li").length || null,
  safeNavSelectors: [],
  safeExpandSelectors: ["details > summary", "[aria-expanded=false].bb-collapse"],
  submitDenylist: ["button[type=submit]"],
  scaffoldSelector: ".bb-status, .autosave-status, .pending-submission",
  scaffoldReason: () => "status_indicator",
  readFormDefinition: () => null,
  writeAllowlist: [],
});
