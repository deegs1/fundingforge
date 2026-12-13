/*
 * Generic extractor (design doc Section 5, "What every adapter shares").
 *
 * Reads the page structure and produces one RawCapture page object. It never
 * reads answer values into the output: text inputs, text areas and editors are
 * described by their attributes only; for choice controls only the options
 * are recorded, never which one is selected.
 *
 * Loaded as a plain script. In the extension it runs in the content-script
 * world; in tests and in the evaluation harness it is injected into a saved
 * snapshot page. Everything hangs off globalThis.OG.
 */
(function () {
  const OG = (globalThis.OG = globalThis.OG || {});
  OG.adapters = OG.adapters || [];
  OG.EXTRACTOR_VERSION = "0.1.0";

  // ---------------------------------------------------------------- helpers
  const clean = (s) => (s || "").replace(/ /g, " ").replace(/\s+/g, " ").trim();
  OG.clean = clean;

  const CONTROL_SELECTOR = [
    "input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]):not([type=image])",
    "textarea", "select", "[contenteditable=''], [contenteditable=true]",
    "[role=textbox]", "[role=combobox]", "[role=listbox]", "[role=radiogroup]",
  ].join(",");
  OG.CONTROL_SELECTOR = CONTROL_SELECTOR;

  const EDITOR_SELECTOR = ".tox, .tox-tinymce, .mce-tinymce, .ck-editor, .cke, .ql-container, .ql-editor";

  function cssEscape(s) {
    return globalThis.CSS && CSS.escape ? CSS.escape(s) : String(s).replace(/([^a-zA-Z0-9_-])/g, "\\$1");
  }

  function cssPath(el) {
    const doc = el.ownerDocument;
    if (el.id && doc.querySelectorAll("#" + cssEscape(el.id)).length === 1) return "#" + cssEscape(el.id);
    const name = el.getAttribute && el.getAttribute("name");
    if (name) {
      const sel = `${el.tagName.toLowerCase()}[name="${name.replace(/"/g, '\\"')}"]`;
      if (doc.querySelectorAll(sel).length === 1) return sel;
    }
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === 1 && cur !== doc.documentElement) {
      if (cur.id && doc.querySelectorAll("#" + cssEscape(cur.id)).length === 1) {
        parts.unshift("#" + cssEscape(cur.id));
        break;
      }
      let idx = 1;
      let sib = cur;
      while ((sib = sib.previousElementSibling)) if (sib.tagName === cur.tagName) idx++;
      parts.unshift(`${cur.tagName.toLowerCase()}:nth-of-type(${idx})`);
      cur = cur.parentElement;
    }
    return parts.join(" > ");
  }
  OG.cssPath = cssPath;

  // Visibility. A snapshot page carries data-og-visible from capture time, which
  // wins because the portal's styles and scripts may not load in a snapshot.
  function isVisible(el) {
    for (let cur = el; cur && cur.nodeType === 1; cur = cur.parentElement) {
      const v = cur.getAttribute("data-og-visible");
      if (v === "0") return false;
      if (v === "1" && cur === el) return true;
      if (cur.hidden) return false;
      if (cur.getAttribute("aria-hidden") === "true" && cur !== el.ownerDocument.body) return false;
      const cs = cur.ownerDocument.defaultView.getComputedStyle(cur);
      if (cs.display === "none" || cs.visibility === "hidden" || cs.visibility === "collapse") return false;
    }
    if (el.getAttribute("data-og-visible") === "1") return true;
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) {
      // radios/checkboxes styled invisible but with a visible label count as visible
      if ((el.type === "radio" || el.type === "checkbox") && el.labels && el.labels.length) {
        return Array.from(el.labels).some((l) => l.getBoundingClientRect().width > 0);
      }
      return false;
    }
    return true;
  }
  OG.isVisible = isVisible;

  function ownText(el) {
    let t = "";
    for (const n of el.childNodes) if (n.nodeType === 3) t += n.textContent;
    return clean(t);
  }

  function textWithout(el, skipSel) {
    // text content excluding nested controls and elements matching skipSel
    const clone = el.cloneNode(true);
    clone.querySelectorAll("input,select,textarea,button,script,style,option" + (skipSel ? "," + skipSel : "")).forEach((n) => n.remove());
    return clean(clone.textContent);
  }

  const LIMIT_RE =
    /\b(?:(?:maximum|max\.?|limit(?:ed)?(?:\s+(?:your\s+\w+\s+)?to)?|up\s+to|no\s+more\s+than|not\s+to\s+exceed|at\s+most)\s+(?:of\s+)?([\d,]+)\s+(words?|characters?|chars?)|([\d,]+)\s*(?:-|to|–)\s*([\d,]+)\s+(words?|characters?|chars?)|([\d,]+)\s+(words?|characters?|chars?)\s*(?:max(?:imum)?|limit|or\s+less|or\s+fewer|\)))/i;
  const COUNTER_RE = /^\s*(?:\d[\d,]*\s*(?:\/|of)\s*([\d,]+)|([\d,]+)\s+(?:characters?|words?)\s+(?:remaining|left))\s*(words?|characters?|chars?)?\s*(?:remaining|left|used)?\s*$/i;
  OG.LIMIT_RE = LIMIT_RE;
  OG.COUNTER_RE = COUNTER_RE;

  // ------------------------------------------------------------- labelling
  function labelFor(el, adapter, consumed) {
    const doc = el.ownerDocument;
    if (adapter && adapter.labelFrom) {
      const r = adapter.labelFrom(el);
      if (r && r.text) {
        if (r.el) consumed.add(r.el);
        return { text: clean(r.text), source: "adapter" };
      }
    }
    const lb = el.getAttribute("aria-labelledby");
    if (lb) {
      const parts = lb.split(/\s+/).map((id) => doc.getElementById(id)).filter(Boolean);
      if (parts.length) {
        parts.forEach((p) => consumed.add(p));
        return { text: clean(parts.map((p) => textWithout(p)).join(" ")), source: "aria-labelledby" };
      }
    }
    if (el.id) {
      const l = doc.querySelector(`label[for="${el.id.replace(/"/g, '\\"')}"]`);
      if (l) {
        consumed.add(l);
        return { text: textWithout(l), source: "label-for" };
      }
    }
    const wrap = el.closest("label");
    if (wrap) {
      consumed.add(wrap);
      return { text: textWithout(wrap), source: "label-wrap" };
    }
    if (el.getAttribute("aria-label")) return { text: clean(el.getAttribute("aria-label")), source: "aria-label" };
    if (el.title) return { text: clean(el.title), source: "title" };
    if (el.placeholder) return { text: clean(el.placeholder), source: "placeholder" };
    return { text: "", source: "none" };
  }

  function helpFor(el, consumed) {
    const doc = el.ownerDocument;
    const out = [];
    const db = el.getAttribute("aria-describedby");
    if (db) {
      for (const id of db.split(/\s+/)) {
        const d = doc.getElementById(id);
        if (d) {
          consumed.add(d);
          const t = textWithout(d);
          if (t) out.push({ text: t, selector: cssPath(d) });
        }
      }
    }
    return out;
  }

  function optionLabelForInput(inp, consumed) {
    const l = labelFor(inp, null, consumed);
    return l.text;
  }

  // ----------------------------------------------------------- conditions
  const TRIGGER_ATTRS = ["data-depends-on", "data-parent-question", "data-trigger-question", "data-condition-question", "data-show-when-question"];
  const VALUE_ATTRS = ["data-show-if", "data-show-value", "data-show-values", "data-condition-value", "data-trigger-value", "data-show-when-value"];

  function conditionHint(el, adapter, root) {
    for (let cur = el; cur && cur !== root && cur.nodeType === 1; cur = cur.parentElement) {
      if (adapter && adapter.conditionFrom) {
        const r = adapter.conditionFrom(cur);
        if (r) return Object.assign({ container: cssPath(cur), source: "hidden_dom_rule" }, r);
      }
      const tAttr = TRIGGER_ATTRS.find((a) => cur.hasAttribute(a));
      if (tAttr) {
        const vAttr = VALUE_ATTRS.find((a) => cur.hasAttribute(a));
        const raw = vAttr ? cur.getAttribute(vAttr) : "";
        const values = raw ? raw.split(/\s*[|;]\s*/).filter(Boolean) : [];
        return {
          container: cssPath(cur),
          trigger_ref: cur.getAttribute(tAttr),
          values,
          operator: values.length > 1 ? "any_of" : "equals",
          source: "hidden_dom_rule",
          evidence: `${tAttr}="${cur.getAttribute(tAttr)}"` + (vAttr ? ` ${vAttr}="${raw}"` : ""),
        };
      }
      if (cur.id) {
        const ctl = el.ownerDocument.querySelector(`[aria-controls~="${cur.id}"]`);
        if (ctl && ctl.matches("input[type=radio],input[type=checkbox],option,select")) {
          const lbl = ctl.type === "checkbox" || ctl.type === "radio" ? optionLabelForInput(ctl, new Set()) : clean(ctl.textContent);
          return {
            container: cssPath(cur),
            trigger_ref: ctl.name || ctl.id,
            values: ctl.type === "checkbox" && !ctl.name ? [] : [lbl],
            operator: ctl.type === "checkbox" ? "is_checked" : "equals",
            source: "hidden_dom_rule",
            evidence: `aria-controls="${cur.id}" on option "${lbl}"`,
          };
        }
      }
    }
    return null;
  }

  // Nearest hidden ancestor container (for "hidden at capture" grouping)
  function hiddenContainer(el, root) {
    let last = null;
    for (let cur = el.parentElement; cur && cur !== root; cur = cur.parentElement) {
      if (!isVisible(cur)) last = cur;
    }
    return last ? cssPath(last) : null;
  }

  // -------------------------------------------------------------- controls
  function controlKind(el) {
    const tag = el.tagName.toLowerCase();
    if (tag === "textarea") return "textarea";
    if (tag === "select") return el.multiple ? "multiselect" : "select";
    if (tag === "input") {
      const t = (el.getAttribute("type") || "text").toLowerCase();
      if (t === "radio") return "radio";
      if (t === "checkbox") return "checkbox";
      return t; // text, email, tel, url, number, date, file, ...
    }
    const role = el.getAttribute("role");
    if (el.isContentEditable || el.getAttribute("contenteditable") !== null) return "richtext";
    if (role === "textbox") return el.getAttribute("aria-multiline") === "true" ? "richtext" : "text";
    if (role === "combobox") return "combobox";
    if (role === "listbox") return "listbox";
    if (role === "radiogroup") return "radiogroup";
    return tag;
  }

  function prefilled(el) {
    // Value set by the portal (read-only or disabled with content). Only a boolean
    // leaves this function; the value itself is never stored.
    const ro = el.readOnly || el.disabled || el.getAttribute("aria-readonly") === "true" || el.getAttribute("data-og-redacted") === "autofilled";
    if (!ro) return false;
    if ("value" in el && el.value) return true;
    if (el.getAttribute("data-og-redacted") === "autofilled") return true;
    return false;
  }

  const ATTR_KEEP = /^(maxlength|minlength|max|min|step|required|aria-required|readonly|disabled|accept|multiple|pattern|data-[\w-]+|aria-describedby|aria-controls|role|type|name|id)$/i;
  function keptAttrs(el) {
    const out = {};
    for (const a of el.attributes) {
      if (!ATTR_KEEP.test(a.name)) continue;
      if (a.name === "data-og-redacted" || a.name === "data-og-visible" || a.name === "data-og-rect") continue;
      if (/^data-(value|answer|response|saved)/i.test(a.name)) continue; // possible answer carriers
      out[a.name] = a.value.slice(0, 200);
    }
    return out;
  }

  const PLACEHOLDER_OPT = /^(-+\s*)?(select|choose|please select|pick)( one| an option| an answer)?(\s*-+)?\.*$|^-+$|^$/i;

  function selectOptions(el) {
    return Array.from(el.options).map((o) => ({
      label: clean(o.textContent),
      value: o.value,
      placeholder: PLACEHOLDER_OPT.test(clean(o.textContent)) || (o.value === "" && o.index === 0),
      has_text_box: false, // a dropdown option has no text box of its own
    }));
  }

  function nearestCounter(el, container, consumed) {
    const scope = container || el.parentElement;
    if (!scope) return null;
    const cands = scope.querySelectorAll("*");
    for (const c of cands) {
      if (c.children.length) continue;
      const t = clean(c.textContent);
      if (t && COUNTER_RE.test(t)) {
        consumed.add(c);
        return { text: t, selector: cssPath(c) };
      }
    }
    return null;
  }

  // ---------------------------------------------------------------- page
  /**
   * Extract one page. Returns {census, blocks, title, fingerprint, stepper_count}.
   * opts: {page_id, adapter, root}
   */
  OG.extractPage = function extractPage(doc, opts) {
    opts = opts || {};
    const adapter = opts.adapter || null;
    const pageId = opts.page_id || "p1";
    const root = opts.root || (adapter && adapter.formRoot && adapter.formRoot(doc)) || doc.body;
    const consumed = new Set();

    // pass 1: find controls, group radios/checkboxes, compute labels and help
    const all = Array.from(root.querySelectorAll(CONTROL_SELECTOR));
    const editorBacked = new Set();
    const controls = [];
    const seenGroups = new Map();

    for (const el of all) {
      // nested custom controls inside other controls (e.g. listbox inside combobox) are skipped
      if (el.parentElement && el.parentElement.closest(CONTROL_SELECTOR) && !el.matches("input,select,textarea")) continue;
      if (el.closest("[data-og-ignore]")) continue;
      // contenteditable inside a known editor that backs a textarea: the textarea is the control
      if (el.matches("[contenteditable],[role=textbox]") && el.closest(EDITOR_SELECTOR)) {
        const host = el.closest(EDITOR_SELECTOR).parentElement;
        if (host && host.querySelector("textarea")) continue;
      }
      const kind = controlKind(el);
      if (kind === "radio" || kind === "checkbox") {
        const group = el.name ? `${kind}:${el.name}` : null;
        const sameName = el.name ? root.querySelectorAll(`input[type=${kind}][name="${el.name.replace(/"/g, '\\"')}"]`) : [el];
        if (group && seenGroups.has(group)) {
          seenGroups.get(group).members.push(el);
          continue;
        }
        if (kind === "checkbox" && sameName.length < 2) {
          // single checkbox, or part of a fieldset group without shared name
          const fs = el.closest("fieldset,[role=group]");
          const fsBoxes = fs ? fs.querySelectorAll("input[type=checkbox]") : [];
          if (fs && fsBoxes.length > 1) {
            const g = "checkboxfs:" + cssPath(fs);
            if (seenGroups.has(g)) {
              seenGroups.get(g).members.push(el);
              continue;
            }
            const rec = { el, kind: "checkbox_group", members: [el], groupEl: fs };
            seenGroups.set(g, rec);
            controls.push(rec);
            continue;
          }
          controls.push({ el, kind: "checkbox", members: [el] });
          continue;
        }
        const rec = { el, kind: kind === "radio" ? "radio_group" : "checkbox_group", members: [el] };
        if (group) seenGroups.set(group, rec);
        controls.push(rec);
        continue;
      }
      if (kind === "textarea") {
        const host = el.parentElement;
        if (host && host.querySelector(EDITOR_SELECTOR)) editorBacked.add(el);
      }
      controls.push({ el, kind, members: [el] });
    }

    const qSel = adapter && adapter.questionContainerSelector;
    const blocks = [];
    const ctlByEl = new Map();

    for (const c of controls) {
      const el = c.el;
      const container = (qSel && el.closest(qSel)) || null;
      c.container = container;
      // group container: fieldset/role=group/adapter question container
      const groupEl = c.groupEl || el.closest("fieldset,[role=group],[role=radiogroup]") || null;
      let label;
      if (c.kind === "radio_group" || c.kind === "checkbox_group") {
        const fs = c.groupEl || el.closest("fieldset,[role=radiogroup],[role=group]");
        const legend = fs && (fs.querySelector(":scope > legend") || (fs.getAttribute("aria-labelledby") && doc.getElementById(fs.getAttribute("aria-labelledby"))));
        if (adapter && adapter.labelFrom && adapter.labelFrom(el)) label = labelFor(el, adapter, consumed);
        else if (legend) {
          consumed.add(legend);
          label = { text: textWithout(legend), source: "legend" };
        } else if (fs && fs.getAttribute("aria-label")) label = { text: clean(fs.getAttribute("aria-label")), source: "aria-label" };
        else if (container) {
          const lab = container.querySelector(adapter.questionLabelSelector || "label, .question-label, .label");
          if (lab && !lab.contains(el)) {
            consumed.add(lab);
            label = { text: textWithout(lab), source: "container" };
          }
        }
        if (!label) {
          // text immediately before the first option
          let prev = (fs || el.closest("div,p,li") || el).previousElementSibling;
          while (prev && !clean(prev.textContent)) prev = prev.previousElementSibling;
          if (prev && !prev.querySelector(CONTROL_SELECTOR)) {
            consumed.add(prev);
            label = { text: textWithout(prev), source: "preceding_text" };
          } else label = { text: "", source: "none" };
        }
      } else {
        label = labelFor(el, adapter, consumed);
        if (!label.text && container) {
          const lab = container.querySelector(adapter.questionLabelSelector || "label, .question-label, .label");
          if (lab) {
            consumed.add(lab);
            label = { text: textWithout(lab), source: "container" };
          }
        }
      }
      c.label = label;
      c.help = helpFor(el, consumed);
      if (container && adapter && adapter.helpSelector) {
        container.querySelectorAll(adapter.helpSelector).forEach((h) => {
          if (consumed.has(h)) return;
          consumed.add(h);
          const t = textWithout(h);
          if (t) c.help.push({ text: t, selector: cssPath(h) });
        });
      }
      c.counter = nearestCounter(el, container || (groupEl && groupEl !== root ? groupEl : null) || el.parentElement, consumed);
      // options
      if (c.kind === "select" || c.kind === "multiselect") {
        c.options = selectOptions(el);
        c.options_source = "dom_select";
      } else if (c.kind === "radio_group" || c.kind === "checkbox_group") {
        c.options = c.members.map((m) => {
          const t = optionLabelForInput(m, consumed);
          const box = m.closest("label,li,div") && m.closest("label,li,div").querySelector("input[type=text]");
          return { label: t, value: m.value, placeholder: false, has_text_box: !!box || /\bother\b.*(specify|describe|explain)/i.test(t) };
        });
        c.options_source = "dom_inputs";
      } else if (c.kind === "listbox" || c.kind === "combobox" || c.kind === "radiogroup") {
        const lbId = el.getAttribute("aria-controls") || el.getAttribute("aria-owns");
        const lb = c.kind === "combobox" ? lbId && doc.getElementById(lbId) : el;
        const opts2 = lb ? lb.querySelectorAll("[role=option],[role=radio]") : [];
        c.options = Array.from(opts2).map((o) => ({ label: clean(o.textContent || o.getAttribute("aria-label")), value: o.getAttribute("data-value") || null, placeholder: false, has_text_box: false }));
        c.options_source = c.options.length ? "aria_listbox" : null;
      }
      ctlByEl.set(el, c);
      c.members.forEach((m) => ctlByEl.set(m, c));
    }

    // pass 2: document-order walk emitting headings, text and controls
    const secSel = (adapter && adapter.sectionSelector) || "h1,h2,h3,h4,h5,h6,legend.section,[role=heading]";
    const scaffoldSel = (adapter && adapter.scaffoldSelector) || null;
    const emitted = new Set();
    const walker = doc.createTreeWalker(root, NodeFilter.SHOW_ELEMENT, {
      acceptNode(n) {
        const tag = n.tagName.toLowerCase();
        if (["script", "style", "noscript", "template", "svg", "option", "datalist"].includes(tag)) return NodeFilter.FILTER_REJECT;
        if (n.hasAttribute("data-og-ignore") || n.id === "og-capture-banner") return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      },
    });
    let docIndex = 0;
    let node;
    while ((node = walker.nextNode())) {
      docIndex++;
      const c = ctlByEl.get(node);
      if (c) {
        if (emitted.has(c)) continue;
        emitted.add(c);
        blocks.push(controlBlock(c, docIndex));
        continue;
      }
      if (consumedAncestor(node, consumed)) continue;
      // header and row-label cells of input tables are captured with the table
      const tbl = node.closest("table");
      if (tbl && tbl.querySelectorAll(CONTROL_SELECTOR).length > 1 && !node.querySelector(CONTROL_SELECTOR)) continue;
      // nav / buttons: record as scaffolding text so the census of text is complete
      const tag = node.tagName.toLowerCase();
      if (tag === "button" || (tag === "a" && node.closest("nav,[role=navigation],.pagination,.stepper,.steps"))) continue;
      if (node.matches(secSel)) {
        const t = textWithout(node);
        if (t) {
          blocks.push({ type: "heading", text: t, level: /^h(\d)$/i.test(tag) ? +tag[1] : 3, selector: cssPath(node), visible: isVisible(node), doc_index: docIndex, condition_hint: conditionHint(node, adapter, root), hidden_container: hiddenContainer(node, root) });
          consumed.add(node);
        }
        continue;
      }
      if (node.querySelector(CONTROL_SELECTOR) || node.querySelector(secSel)) {
        // container with controls: only its own direct text counts
        const t = ownText(node);
        if (t && t.length > 2) blocks.push(textBlock(node, t, docIndex));
        continue;
      }
      // text element with no controls inside: emitted once, children skipped
      const t = textWithout(node);
      if (!t) continue;
      consumed.add(node);
      blocks.push(textBlock(node, t, docIndex));
    }

    function textBlock(node, t, idx) {
      const hint = scaffoldSel && node.closest(scaffoldSel) ? (adapter.scaffoldReason ? adapter.scaffoldReason(node) : "other") : null;
      return {
        type: "text", text: t.slice(0, 2000), selector: cssPath(node), classes: (node.className && node.className.baseVal === undefined ? node.className : "") || "",
        tag: node.tagName.toLowerCase(), visible: isVisible(node), doc_index: idx, scaffold_hint: hint,
        in_nav: !!node.closest("nav,[role=navigation],header,footer"),
        condition_hint: conditionHint(node, adapter, root), hidden_container: hiddenContainer(node, root),
      };
    }

    function controlBlock(c, idx) {
      const el = c.el;
      const visible = editorBacked.has(el) ? isVisible(el.parentElement) : c.members.some((m) => isVisible(m)) || (c.groupEl ? isVisible(c.groupEl) : false);
      const table = el.closest("table");
      let tableCtx = null;
      if (table && table.querySelectorAll(CONTROL_SELECTOR).length > 1) {
        const headRow = table.querySelector("thead tr") || table.querySelector("tr");
        const ths = headRow ? Array.from(headRow.querySelectorAll("th, td")).map((th) => clean(th.textContent)) : [];
        const tr = el.closest("tr");
        const rowTh = tr && tr.querySelector("th, td:first-child");
        tableCtx = {
          selector: cssPath(table),
          columns: ths.filter((x, i) => x || i > 0),
          row_label: rowTh && !rowTh.querySelector(CONTROL_SELECTOR) ? clean(rowTh.textContent) : null,
          caption: clean((table.caption && table.caption.textContent) || table.getAttribute("aria-label") || ""),
        };
      }
      const groupEl = el.closest("fieldset,[role=group]");
      let group = null;
      if (groupEl && c.kind !== "radio_group" && c.kind !== "checkbox_group") {
        const legend = groupEl.querySelector(":scope > legend");
        group = { selector: cssPath(groupEl), legend: legend ? textWithout(legend) : clean(groupEl.getAttribute("aria-label") || "") };
        if (legend) consumed.add(legend);
      } else if (c.container && c.container.querySelectorAll(CONTROL_SELECTOR).length > 1 && c.kind !== "radio_group" && c.kind !== "checkbox_group") {
        const lab = c.container.querySelector(":scope > .question-label, :scope > label, :scope > .label, :scope > h4, :scope > h5");
        group = { selector: cssPath(c.container), legend: lab ? textWithout(lab) : "" };
      }
      const addBtn = (groupEl || c.container || el.parentElement || el).parentElement;
      let repeatable = null;
      if (addBtn) {
        const b = Array.from(addBtn.querySelectorAll("button,a,[role=button]")).find((x) => /\badd (another|more|row|item|additional)\b/i.test(clean(x.textContent)));
        if (b) repeatable = { button_text: clean(b.textContent), max: (b.getAttribute("data-max") && +b.getAttribute("data-max")) || null };
      }
      const nearby = [];
      const scope = c.container || (groupEl && groupEl !== root ? groupEl : null);
      if (scope) {
        scope.querySelectorAll("p,span,div,small,em,strong,li").forEach((n) => {
          if (n.querySelector(CONTROL_SELECTOR) || n.children.length > 3) return;
          if (consumedAncestor(n, consumed)) return;
          const t = textWithout(n);
          if (t && t.length < 600) {
            nearby.push({ text: t, selector: cssPath(n) });
            consumed.add(n);
          }
        });
      }
      return {
        type: "control", control: c.kind, selector: c.kind === "radio_group" || c.kind === "checkbox_group" ? groupSelector(c) : cssPath(el),
        member_selectors: c.members.map(cssPath), name: el.getAttribute("name"), id: el.id || null,
        label: c.label.text, label_source: c.label.source, help: c.help, nearby, counter: c.counter,
        attrs: keptAttrs(el), visible, prefilled: c.members.some(prefilled), multiple: !!el.multiple || c.kind === "multiselect",
        options: c.options || null, options_source: c.options_source || null,
        rich_text: editorBacked.has(el) || c.kind === "richtext", table: tableCtx, group, repeatable,
        condition_hint: conditionHint(el, adapter, root), hidden_container: hiddenContainer(el, root),
        doc_index: idx, page_id: pageId,
      };
    }

    function groupSelector(c) {
      const el = c.el;
      if (el.name) return `input[name="${el.name.replace(/"/g, '\\"')}"]`;
      return cssPath(c.groupEl || el);
    }

    // census: every control on the page; radio/checkbox groups count once
    const census = controls.map((c) => ({ selector: c.kind === "radio_group" || c.kind === "checkbox_group" ? groupSelector(c) : cssPath(c.el), control: c.kind, page_id: pageId }));

    const labels = blocks.filter((b) => b.type === "control").map((b) => b.label);
    const titleEl = (adapter && adapter.pageTitle && adapter.pageTitle(doc)) || null;
    const title = clean(titleEl || (doc.querySelector("h1") && doc.querySelector("h1").textContent) || doc.title);
    return {
      page_id: pageId, title, census, blocks,
      fingerprint: [title, labels[0] || "", labels[labels.length - 1] || ""].join(" | "),
      stepper_count: adapter && adapter.stepperCount ? adapter.stepperCount(doc) : null,
    };
  };

  function consumedAncestor(n, consumed) {
    for (let cur = n; cur; cur = cur.parentElement) if (consumed.has(cur)) return true;
    return false;
  }

  // ---------------------------------------------------------------- adapters
  OG.registerAdapter = function (a) {
    OG.adapters = OG.adapters.filter((x) => x.id !== a.id);
    OG.adapters.push(a);
  };

  OG.detectAdapter = function (doc, url) {
    let best = null;
    let bestScore = 0;
    for (const a of OG.adapters) {
      let s = 0;
      try {
        s = a.detect(new URL(url || doc.location.href), doc);
      } catch (e) {
        s = 0;
      }
      if (s > bestScore) {
        best = a;
        bestScore = s;
      }
    }
    if (!best || bestScore < 0.3) best = OG.adapters.find((a) => a.id === "generic_web");
    return { adapter: best, confidence: bestScore };
  };

  // ---------------------------------------------------------- click policy
  const DENY_WORDS = /\b(submit|save|send|sign|certify|finish|complete|apply|confirm|delete|remove|withdraw|cancel|transfer|invite|upload|pay)\w*/i;
  OG.DENY_WORDS = DENY_WORDS;

  /** True only when the element matches an adapter safe list and no denylist word. */
  OG.isSafeToClick = function (el, adapter, kind) {
    if (!el || !adapter) return false;
    const list = kind === "expand" ? adapter.safeExpandSelectors || [] : adapter.safeNavSelectors || [];
    if (!list.some((s) => el.matches(s))) return false;
    const text = [el.textContent, el.value, el.title, el.getAttribute("aria-label")].map(clean).join(" ");
    if (DENY_WORDS.test(text)) return false;
    if ((adapter.submitDenylist || []).some((s) => el.matches(s))) return false;
    const tag = el.tagName.toLowerCase();
    if (tag === "input" && /^(submit|image|reset|file)$/i.test(el.type)) return false;
    if (tag === "button" && el.closest("form") && (el.getAttribute("type") || "submit").toLowerCase() === "submit") return false;
    return true;
  };
})();
