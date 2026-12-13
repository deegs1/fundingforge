/*
 * Google Forms. Belief (unverified): the page embeds the whole form in a script
 * variable FB_PUBLIC_LOAD_DATA_, including every section, option and branch
 * target. When it is present, the adapter builds the page blocks from it so no
 * clicking is needed. When absent, the generic extractor runs and Diego clicks
 * through the sections.
 */
(function () {
  const TYPE = { 0: "text", 1: "textarea", 2: "radio_group", 3: "select", 4: "checkbox_group", 5: "radio_group", 7: "grid", 9: "date", 10: "time", 13: "file" };
  function readData(doc) {
    for (const s of doc.querySelectorAll("script")) {
      const t = s.textContent;
      const m = /FB_PUBLIC_LOAD_DATA_\s*=\s*\[/.exec(t);
      if (!m) continue;
      const start = m.index + m[0].length - 1;
      const end = t.lastIndexOf("]");
      try {
        return JSON.parse(t.slice(start, end + 1));
      } catch (e) {
        continue; // not the data script; keep looking
      }
    }
    return null;
  }
  OG.registerAdapter({
    id: "google_forms",
    version: "0.1.0",
    vendor: "google_forms",
    detect: (url) => (url.hostname === "docs.google.com" && url.pathname.startsWith("/forms") ? 0.95 : 0),
    formRoot: (doc) => doc.querySelector("form") || doc.body,
    sectionSelector: "[role=heading]",
    questionContainerSelector: "[role=listitem]",
    listPages: () => [],
    safeNavSelectors: [],
    safeExpandSelectors: [],
    submitDenylist: ["[role=button]"],
    readFormDefinition: () => null,
    writeAllowlist: [],
    readData,
    /** Build a complete page from the embedded definition, or null. */
    synthesizePage(doc) {
      const data = readData(doc);
      if (!data || !Array.isArray(data[1]) || !Array.isArray(data[1][1])) return null;
      const items = data[1][1];
      const blocks = [];
      const census = [];
      let idx = 0;
      const sectionTitleById = {};
      items.forEach((it) => { if (it[3] === 8) sectionTitleById[it[0]] = it[1]; });
      // which options jump to which section
      const jumps = {}; // sectionId -> [{trigger_ref, value}]
      items.forEach((it) => {
        const entries = it[4] || [];
        entries.forEach((e) => (e[1] || []).forEach((o) => {
          if (o && o[2] != null && o[2] > 0) (jumps[o[2]] = jumps[o[2]] || []).push({ trigger_ref: "entry." + e[0], value: o[0] });
        }));
      });
      blocks.push({ type: "heading", text: OG.clean(data[1][8] || data[3] || doc.title), level: 1, selector: "form-title", visible: true, doc_index: idx++, condition_hint: null, hidden_container: null, form_title: true });
      if (data[1][0]) blocks.push({ type: "text", text: OG.clean(data[1][0]), selector: "form-description", classes: "", tag: "div", visible: true, doc_index: idx++, scaffold_hint: null, in_nav: false, condition_hint: null, hidden_container: null });
      let currentSection = null;
      let sectionHint = null;
      for (const it of items) {
        const [id, title, desc, type] = it;
        if (type === 8) {
          currentSection = id;
          const j = jumps[id];
          sectionHint = j && j.length ? { container: "section-" + id, trigger_ref: j[0].trigger_ref, values: j.filter((x) => x.trigger_ref === j[0].trigger_ref).map((x) => x.value), operator: j.length > 1 ? "any_of" : "equals", source: "form_definition", evidence: `Go to section "${OG.clean(title)}" based on answer` } : null;
          blocks.push({ type: "heading", text: OG.clean(title), level: 2, selector: "section-" + id, visible: currentSection === null, doc_index: idx++, condition_hint: sectionHint, hidden_container: null });
          if (desc) blocks.push({ type: "text", text: OG.clean(desc), selector: "section-" + id + "-desc", classes: "", tag: "div", visible: false, doc_index: idx++, scaffold_hint: null, in_nav: false, condition_hint: sectionHint, hidden_container: null });
          continue;
        }
        if (type === 6 || type === 11 || type === 12) {
          if (title || desc) blocks.push({ type: "text", text: OG.clean([title, desc].filter(Boolean).join(" ")), selector: "item-" + id, classes: "", tag: "div", visible: true, doc_index: idx++, scaffold_hint: null, in_nav: false, condition_hint: sectionHint, hidden_container: null });
          continue;
        }
        const e = (it[4] || [])[0];
        if (!e) continue;
        const kind = TYPE[type] || "text";
        const opts = (e[1] || []).filter((o) => o && o[0] != null).map((o) => ({ label: OG.clean(o[0] || (o[4] ? "Other" : "")), value: o[0], placeholder: false, has_text_box: !!o[4] }));
        if ((e[1] || []).some((o) => o && o[4])) opts.push({ label: "Other", value: "__other_option__", placeholder: false, has_text_box: true });
        const sel = `[name="entry.${e[0]}"]`;
        census.push({ selector: sel, control: kind, page_id: "p1" });
        const limits = [];
        const v = e[4] && e[4][0];
        // Validation rules: [type, subtype, [n]] where type 6 = length; subtype 202/203 = max/min chars (belief)
        if (v && v[0] === 6 && Array.isArray(v[2])) limits.push({ subtype: v[1], n: v[2][0] });
        blocks.push({
          type: "control", control: kind, selector: sel, member_selectors: [sel], name: "entry." + e[0], id: null,
          label: OG.clean(title), label_source: "form_definition", help: desc ? [{ text: OG.clean(desc), selector: sel }] : [],
          nearby: [], counter: null, attrs: e[2] ? { required: "" } : {}, visible: currentSection === null, prefilled: false,
          multiple: type === 4, options: opts.length ? opts : null, options_source: opts.length ? "form_definition" : null,
          rich_text: false, table: null, group: null, repeatable: null, condition_hint: sectionHint, hidden_container: currentSection ? "section-" + currentSection : null,
          doc_index: idx++, page_id: "p1", validator: limits.length ? limits[0] : null, from_definition: true,
        });
      }
      return { page_id: "p1", title: OG.clean(data[1][8] || data[3] || doc.title), census, blocks, fingerprint: "google-form:" + (data[14] || ""), stepper_count: null, synthesized_from: "FB_PUBLIC_LOAD_DATA_" };
    },
  });
})();
