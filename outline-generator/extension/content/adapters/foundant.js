/*
 * Foundant Grant Lifecycle Manager (applicant side).
 *
 * PROVISIONAL: the selectors below are a starting point written before any real
 * Foundant page was inspected. Milestone 0 snapshots confirm or replace each one;
 * findings go in ADAPTER_NOTES.md. The local mock portal (meta og-mock-vendor)
 * uses the same markup so the pipeline can be tested end to end.
 */
OG.registerAdapter({
  id: "foundant_glm",
  version: "0.1.0",
  vendor: "foundant_glm",
  detect(url, doc) {
    const mock = doc.querySelector('meta[name="og-mock-vendor"]');
    if (mock && mock.content === "foundant_glm") return 0.9;
    if (/(^|\.)grantinterface\.com$/i.test(url.hostname)) return 0.95;
    if (/foundant/i.test(doc.title)) return 0.5;
    return 0;
  },
  formRoot: (doc) => doc.querySelector("#applicationForm, form.application-form, .application-body, main form, form") || doc.body,
  sectionSelector: ".question-group-title, .group-header, h2, h3",
  questionContainerSelector: ".question, .form-question, .questionContainer",
  questionLabelSelector: ".question-label, .questionText, label",
  helpSelector: ".question-help, .help-text, .questionHelp, .description",
  pageTitle: (doc) => {
    const el = doc.querySelector(".page-title, .process-title, h1");
    return el ? el.textContent : null;
  },
  stepperCount(doc) {
    const steps = doc.querySelectorAll(".application-steps a, .stepper .step");
    return steps.length || null;
  },
  listPages(doc) {
    return Array.from(doc.querySelectorAll(".application-steps a, .stepper .step a")).map((a, i) => ({
      page_id: "p" + (i + 1),
      title: OG.clean(a.textContent),
      selector: OG.cssPath(a),
      current: a.classList.contains("active") || a.getAttribute("aria-current") === "page",
      safe: a.matches(".application-steps a[data-safe-nav], .stepper .step a[data-safe-nav]"),
    }));
  },
  // Links that change the view without saving. Empty until a snapshot proves one is safe.
  safeNavSelectors: [".application-steps a[data-safe-nav]"],
  safeExpandSelectors: [".collapsed[data-toggle=collapse]", "details > summary", ".show-more"],
  submitDenylist: ["#btnSubmit", ".btn-submit", "[data-action=submit]"],
  scaffoldSelector: ".progress-banner, .alert-info.autosave, .last-saved, .required-legend, .portal-contacts, .welcome",
  scaffoldReason(el) {
    const c = el.closest(".progress-banner, .alert-info.autosave, .last-saved, .required-legend, .portal-contacts, .welcome");
    if (!c) return "other";
    if (c.matches(".required-legend")) return "required_notice";
    if (c.matches(".portal-contacts")) return "portal_contact_listing";
    if (c.matches(".welcome")) return "welcome_text";
    return "status_indicator";
  },
  conditionFrom(el) {
    // Provisional: branched question groups carrying the parent question id.
    const pq = el.getAttribute && el.getAttribute("data-branch-parent");
    if (!pq) return null;
    const vals = (el.getAttribute("data-branch-values") || "").split("|").filter(Boolean);
    return { trigger_ref: pq, values: vals, operator: vals.length > 1 ? "any_of" : "equals", evidence: `Branch rule data-branch-parent="${pq}" data-branch-values="${vals.join("|")}"` };
  },
  /**
   * Layer 3: Foundant's Question List view shows every question, including hidden ones.
   * PROVISIONAL selectors (from the mock portal); confirm from Milestone 0 snapshots.
   * Returns {title, groups:[{title, rule_text, questions:[text]}]} or null when this is not that view.
   */
  readFullView(doc) {
    const root = doc.querySelector(".question-list");
    if (!root) return null;
    const groups = [];
    let cur = null;
    for (const el of root.querySelectorAll(".question-group-title, p, li")) {
      if (el.matches(".question-group-title")) {
        cur = { title: OG.clean(el.textContent), rule_text: null, questions: [] };
        groups.push(cur);
      } else if (!cur) {
        continue;
      } else if (el.tagName === "P") {
        cur.rule_text = OG.clean(el.textContent);
      } else {
        cur.questions.push(OG.clean(el.textContent));
      }
    }
    const h = doc.querySelector("h1");
    return { title: h ? OG.clean(h.textContent) : doc.title, url: location.href.split("?")[0], groups };
  },
  readFormDefinition(copies) {
    // Looks for downloaded JSON with branching rules shaped like
    // {groups:[{id,title,branch:{questionId,answers:[...]}}], questions:[{id,groupId,...}]}
    for (const c of copies || []) {
      const b = c.body;
      if (!b || !Array.isArray(b.groups)) continue;
      const rules = [];
      for (const g of b.groups) {
        if (g.branch && g.branch.questionId) {
          rules.push({ target: { container_title: g.title, container_selector: g.selector || null }, trigger: { ref: String(g.branch.questionId) }, operator: (g.branch.answers || []).length > 1 ? "any_of" : "equals", values: g.branch.answers || [], evidence: `Branch rule on group '${g.title}': show when question ${g.branch.questionId} = ${(g.branch.answers || []).join(" or ")}` });
        }
      }
      return { rules, source_url: c.url };
    }
    return null;
  },
  writeAllowlist: [],
});
