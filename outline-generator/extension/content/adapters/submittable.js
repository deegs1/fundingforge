/*
 * Submittable (submitter side). PROVISIONAL selectors; confirm from Milestone 0
 * snapshots. Submittable autosaves drafts and may read data with POST (GraphQL),
 * so the write allowlist starts empty and is filled only from observed reads.
 */
OG.registerAdapter({
  id: "submittable",
  version: "0.1.0",
  vendor: "submittable",
  detect(url, doc) {
    const mock = doc.querySelector('meta[name="og-mock-vendor"]');
    if (mock && mock.content === "submittable") return 0.9;
    return /(^|\.)submittable\.com$/i.test(url.hostname) ? 0.95 : 0;
  },
  formRoot: (doc) => doc.querySelector("form#submission-form, [data-testid=form-container], main form, form, main") || doc.body,
  sectionSelector: "h2, h3, [data-testid=form-section-title], .form-section-title",
  questionContainerSelector: "[data-testid=form-field], .form-field, .field-container",
  questionLabelSelector: "label, .field-label, [data-testid=field-label]",
  helpSelector: ".field-description, .help-block, [data-testid=field-description]",
  listPages: (doc) => Array.from(doc.querySelectorAll("[data-testid=form-page-tab], .form-pages a")).map((a, i) => ({ page_id: "p" + (i + 1), title: OG.clean(a.textContent), selector: OG.cssPath(a), current: a.getAttribute("aria-selected") === "true", safe: false })),
  safeNavSelectors: [],
  safeExpandSelectors: ["details > summary"],
  submitDenylist: ["[data-testid=submit-button]", "button[type=submit]"],
  scaffoldSelector: ".autosave-status, [data-testid=autosave-indicator], .form-progress",
  scaffoldReason: () => "status_indicator",
  readFormDefinition(copies) {
    // Unknown shape until snapshots show it. Look for a GraphQL-style form with
    // fields that carry visibility rules {fieldId, operator, values}.
    for (const c of copies || []) {
      const fields = findArray(c.body, (o) => o && typeof o === "object" && ("visibilityRules" in o || "formLogic" in o));
      if (!fields) continue;
      const rules = [];
      for (const f of fields) {
        for (const r of f.visibilityRules || f.formLogic || []) {
          rules.push({ target: { label: f.label || f.title || "" }, trigger: { label: r.fieldLabel || "", ref: r.fieldId ? String(r.fieldId) : null }, operator: r.values && r.values.length > 1 ? "any_of" : "equals", values: r.values || [], evidence: "Form Logic: " + JSON.stringify(r).slice(0, 200) });
        }
      }
      return { rules, source_url: c.url };
    }
    return null;
    function findArray(o, pred, depth = 0) {
      if (!o || depth > 8) return null;
      if (Array.isArray(o)) {
        if (o.some(pred)) return o;
        for (const x of o) { const r = findArray(x, pred, depth + 1); if (r) return r; }
      } else if (typeof o === "object") {
        for (const k in o) { const r = findArray(o[k], pred, depth + 1); if (r) return r; }
      }
      return null;
    }
  },
  writeAllowlist: [],
});
