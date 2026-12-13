/*
 * Content script: runs the adapter for the detected portal and answers the
 * service worker / side panel. Never types, never sends Enter, and clicks only
 * elements OG.isSafeToClick approves.
 */
(function () {
  if (window.__ogContentInstalled) return;
  window.__ogContentInstalled = true;
  const OG = globalThis.OG;

  // ------------------------------------------------------ main-world channel
  let seq = 0;
  function mainWorld(cmd, arg, timeout = 1500) {
    return new Promise((resolve) => {
      const id = "og" + Date.now() + "_" + seq++;
      const onMsg = (e) => {
        if (e.source === window && e.data && e.data.__og_reply === id) {
          window.removeEventListener("message", onMsg);
          resolve(e.data.data);
        }
      };
      window.addEventListener("message", onMsg);
      window.postMessage({ __og_cmd: cmd, id, arg }, "*");
      setTimeout(() => {
        window.removeEventListener("message", onMsg);
        resolve(null);
      }, timeout);
    });
  }

  // ------------------------------------------------------------- banner
  function showBanner() {
    if (document.getElementById("og-capture-banner")) return;
    const b = document.createElement("div");
    b.id = "og-capture-banner";
    b.setAttribute("data-og-ignore", "");
    b.textContent = "Outline capture running. Saving is paused. Please do not type in the form.";
    b.style.cssText = "position:fixed;top:0;left:0;right:0;z-index:2147483647;background:#b45309;color:#fff;font:600 14px system-ui;padding:8px 12px;text-align:center;";
    document.documentElement.appendChild(b);
  }
  function hideBanner() {
    const b = document.getElementById("og-capture-banner");
    if (b) b.remove();
  }

  // --------------------------------------------------------------- settle
  function waitSettled(quietMs = 1500, maxMs = 10000) {
    return new Promise((resolve) => {
      const start = Date.now();
      let last = Date.now();
      const obs = new MutationObserver(() => (last = Date.now()));
      obs.observe(document.documentElement, { subtree: true, childList: true, attributes: true, characterData: true });
      const iv = setInterval(() => {
        const loading = !!document.querySelector(".loading:not([hidden]), .spinner:not([hidden]), [aria-busy=true]");
        if ((Date.now() - last >= quietMs && !loading) || Date.now() - start > maxMs) {
          clearInterval(iv);
          obs.disconnect();
          resolve({ settled: Date.now() - last >= quietMs && !loading, waited_ms: Date.now() - start, loading_visible: loading });
        }
      }, 100);
    });
  }

  async function scrollThrough() {
    const h = () => document.documentElement.scrollHeight;
    for (let y = 0; y < h(); y += Math.max(400, window.innerHeight * 0.8)) {
      window.scrollTo(0, y);
      await new Promise((r) => setTimeout(r, 120));
    }
    window.scrollTo(0, 0);
  }

  async function expandSafe(adapter) {
    let n = 0;
    for (const sel of adapter.safeExpandSelectors || []) {
      for (const el of document.querySelectorAll(sel)) {
        if (n > 100) return n;
        if (OG.isSafeToClick(el, adapter, "expand")) {
          if (el.tagName === "SUMMARY" && el.parentElement.open) continue;
          el.click();
          n++;
        }
      }
    }
    if (n) await waitSettled(500, 3000);
    return n;
  }

  // -------------------------------------------------- value fingerprints
  // For the reload check. Values are hashed in memory and never stored or sent.
  async function sha(s) {
    const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
    return Array.from(new Uint8Array(buf)).slice(0, 12).map((b) => b.toString(16).padStart(2, "0")).join("");
  }
  async function valueHashes() {
    const out = {};
    const els = document.querySelectorAll("input:not([type=hidden]),textarea,select,[contenteditable=''],[contenteditable=true]");
    for (const el of els) {
      const key = OG.cssPath(el) + (el.type === "radio" || el.type === "checkbox" ? "::" + el.value : "");
      let v;
      if (el.type === "radio" || el.type === "checkbox") v = el.checked ? "1" : "0";
      else if (el.tagName === "SELECT") v = Array.from(el.selectedOptions).map((o) => o.value).join("\u0001");
      else if (el.type === "file") v = String(el.files ? el.files.length : 0);
      else if ("value" in el) v = el.value;
      else v = el.innerText;
      out[key] = await sha(v || "");
    }
    return out;
  }

  // ------------------------------------------------------ stored changes
  let storageCopy = null;
  function copyStorage() {
    storageCopy = { local: {}, session: {} };
    for (const [name, st] of [["local", localStorage], ["session", sessionStorage]]) {
      for (let i = 0; i < st.length; i++) storageCopy[name][st.key(i)] = st.getItem(st.key(i));
    }
  }
  function restoreStorage() {
    if (!storageCopy) return;
    for (const [name, st] of [["local", localStorage], ["session", sessionStorage]]) {
      const keep = storageCopy[name];
      const keys = [];
      for (let i = 0; i < st.length; i++) keys.push(st.key(i));
      keys.forEach((k) => { if (!(k in keep) && k !== "__og_firewall") st.removeItem(k); });
      Object.entries(keep).forEach(([k, v]) => st.setItem(k, v));
    }
  }

  // ------------------------------------------------------------ extraction
  function current() {
    return OG.detectAdapter(document, location.href);
  }

  async function extract(pageId, howReached) {
    const { adapter } = current();
    const full = adapter.readFullView ? adapter.readFullView(document) : null;
    if (full) return { page_id: pageId, full_view: full, sign_in_page: false };
    await scrollThrough();
    const settle = await waitSettled();
    const expanded = await expandSafe(adapter);
    let page = adapter.synthesizePage ? adapter.synthesizePage(document) : null;
    if (!page) page = OG.extractPage(document, { page_id: pageId, adapter });
    page.page_id = pageId;
    page.blocks.forEach((b) => { if (b.page_id) b.page_id = pageId; });
    page.census.forEach((c) => (c.page_id = pageId));
    page.visited = true;
    page.how_reached = howReached || "auto";
    page.settled = settle.settled;
    page.settle_ms = settle.waited_ms;
    page.loading_visible = settle.loading_visible;
    page.expanded = expanded;
    page.sign_in_page = !!document.querySelector("input[type=password]");
    return page;
  }

  // ------------------------------------------------------------- probe (layer 4)
  const NO_TOUCH = /\b(sign|signature|certif|agree|attest|acknowledg|consent|terms)\w*/i;
  async function probe(limits) {
    const { adapter } = current();
    const t0 = Date.now();
    const maxChanges = (limits && limits.maxChanges) || 60;
    const maxMs = (limits && limits.maxMs) || 180000;
    const page = OG.extractPage(document, { adapter });
    const hidden = page.blocks.filter((b) => b.type === "control" && !b.visible && !b.condition_hint);
    if (!hidden.length) return { ran: true, results: [], unfinished: [], changes: 0 };
    copyStorage();
    const results = [];
    const unfinished = [];
    let changes = 0;
    const cands = page.blocks.filter((b) => b.type === "control" && b.visible && ["radio_group", "select", "checkbox", "checkbox_group"].includes(b.control) && !NO_TOUCH.test(b.label));
    const isHidden = (sel) => {
      const el = document.querySelector(sel);
      return el ? !OG.isVisible(el) : true;
    };
    for (const c of cands) {
      if (changes >= maxChanges || Date.now() - t0 > maxMs) { unfinished.push(c.selector); continue; }
      const els = c.member_selectors.map((s) => document.querySelector(s)).filter(Boolean);
      const firstHiddenAfter = hidden.filter((h) => h.doc_index > c.doc_index);
      if (!firstHiddenAfter.length) continue;
      // record originals (memory only)
      const orig = els.map((e) => (e.tagName === "SELECT" ? e.value : e.checked));
      const options = c.control === "select" ? Array.from(els[0].options).filter((o) => o.value !== "") : els;
      for (const opt of options) {
        if (changes >= maxChanges || Date.now() - t0 > maxMs) { unfinished.push(c.selector); break; }
        const before = firstHiddenAfter.filter((h) => isHidden(h.selector)).map((h) => h.selector);
        if (c.control === "select") {
          els[0].value = opt.value;
          els[0].dispatchEvent(new Event("input", { bubbles: true }));
          els[0].dispatchEvent(new Event("change", { bubbles: true }));
        } else {
          opt.checked = true;
          opt.dispatchEvent(new Event("input", { bubbles: true }));
          opt.dispatchEvent(new Event("change", { bubbles: true }));
        }
        changes++;
        await waitSettled(300, 2000);
        const shown = before.filter((s) => !isHidden(s));
        const label = c.control === "select" ? OG.clean(opt.textContent) : (c.options[els.indexOf(opt)] || {}).label;
        shown.forEach((s) => results.push({ target_selector: s, trigger_selector: c.selector, value_label: label }));
        // restore
        els.forEach((e, i) => {
          if (e.tagName === "SELECT") e.value = orig[i];
          else e.checked = orig[i];
          e.dispatchEvent(new Event("change", { bubbles: true }));
        });
        await waitSettled(200, 1000);
      }
    }
    restoreStorage();
    return { ran: true, results, unfinished, changes };
  }

  // -------------------------------------------------------------- snapshot
  const PLACE_ANSWER = "";
  async function snapshot() {
    const { adapter } = current();
    const live = Array.from(document.querySelectorAll("*"));
    const clone = document.documentElement.cloneNode(true);
    const cloned = Array.from(clone.querySelectorAll("*"));
    // clone.querySelectorAll("*") excludes the root; live list includes <head>... align by index
    const liveAll = live.filter((e) => e !== document.documentElement);
    const info = [];
    for (let i = 0; i < liveAll.length && i < cloned.length; i++) {
      const el = liveAll[i];
      const c = cloned[i];
      if (el.id === "og-capture-banner") { c.remove(); continue; }
      if (el.tagName === "SCRIPT") {
        // keep text (definitions such as FB_PUBLIC_LOAD_DATA_) but never execute
        c.setAttribute("type", "text/og-disabled");
        c.removeAttribute("src");
        continue;
      }
      if (document.body && document.body.contains(el)) {
        const vis = OG.isVisible(el);
        c.setAttribute("data-og-visible", vis ? "1" : "0");
        if (el.matches(OG.CONTROL_SELECTOR) || /^H[1-6]$/.test(el.tagName)) {
          const r = el.getBoundingClientRect();
          c.setAttribute("data-og-rect", [r.x, r.y + window.scrollY, r.width, r.height].map(Math.round).join(","));
          info.push({ selector: OG.cssPath(el), visible: vis, rect: [r.x, r.y + window.scrollY, r.width, r.height].map(Math.round) });
        }
      }
      // remove answers
      if (el.tagName === "INPUT") {
        const t = (el.type || "text").toLowerCase();
        if (t === "hidden") { c.removeAttribute("value"); continue; }
        if (t === "radio" || t === "checkbox") { c.removeAttribute("checked"); continue; }
        if (t === "password") { c.removeAttribute("value"); continue; }
        const ro = el.readOnly || el.disabled;
        if (ro && el.value) {
          c.setAttribute("value", "[autofilled]");
          c.setAttribute("data-og-redacted", "autofilled");
        } else {
          c.setAttribute("value", PLACE_ANSWER);
          if (el.value) c.setAttribute("data-og-redacted", "answer");
        }
      } else if (el.tagName === "TEXTAREA") {
        if ((el.readOnly || el.disabled) && el.value) { c.textContent = "[autofilled]"; c.setAttribute("data-og-redacted", "autofilled"); }
        else { if (el.value) c.setAttribute("data-og-redacted", "answer"); c.textContent = ""; }
      } else if (el.tagName === "OPTION") {
        c.removeAttribute("selected");
      } else if (el.isContentEditable && el.getAttribute("contenteditable") !== null) {
        if (el.innerText.trim()) c.setAttribute("data-og-redacted", "answer");
        c.innerHTML = "";
      } else if (el.tagName === "IFRAME") {
        c.removeAttribute("src");
      }
      // adapter-known profile values shown as text
      if (adapter.profileValueSelector && el.matches(adapter.profileValueSelector)) { c.textContent = "[autofilled]"; c.setAttribute("data-og-redacted", "autofilled"); }
    }
    const head = clone.querySelector("head");
    if (head) {
      const base = document.createElement("base");
      base.href = location.origin + location.pathname;
      head.insertBefore(base, head.firstChild);
      const meta = document.createElement("meta");
      meta.name = "og-snapshot";
      meta.content = JSON.stringify({ url: location.origin + location.pathname, adapter: adapter.id, taken: new Date().toISOString() });
      head.appendChild(meta);
    }
    const copies = await mainWorld("copies");
    const reqs = await mainWorld("requests");
    return {
      html: "<!DOCTYPE html>\n" + clone.outerHTML,
      elements: info,
      definitions: (copies && copies.copies) || [],
      requests: (reqs && reqs.requests) || [],
      url: location.origin + location.pathname,
      adapter: adapter.id,
      storage_keys: { local: Object.keys(localStorage), session: Object.keys(sessionStorage) },
      indexeddb: !!(indexedDB && indexedDB.databases),
    };
  }

  // ------------------------------------------------------------- navigation
  async function navigate(pageRef) {
    const { adapter } = current();
    const el = pageRef && pageRef.selector && document.querySelector(pageRef.selector);
    if (!el) return { ok: false, reason: "link not found" };
    if (!OG.isSafeToClick(el, adapter, "nav")) return { ok: false, reason: "not a known safe link; please click to the page yourself" };
    el.click();
    await waitSettled(800, 8000);
    return { ok: true };
  }

  // ------------------------------------------------------------- dispatcher
  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
    (async () => {
      const { adapter, confidence } = current();
      switch (msg.type) {
        case "detect": {
          const fw = await mainWorld("status", null, 500);
          return {
            adapter: adapter.id, adapter_version: adapter.version, vendor: adapter.vendor, confidence,
            url: location.origin + location.pathname, title: document.title,
            pages: adapter.listPages ? adapter.listPages(document) : [],
            firewall_installed: !!(fw && fw.installed),
            allowlist: adapter.writeAllowlist || [],
            sign_in_page: !!document.querySelector("input[type=password]"),
          };
        }
        case "arm":
          showBanner();
          return mainWorld("arm", { allow: adapter.writeAllowlist || [] });
        case "disarm":
          hideBanner();
          return mainWorld("disarm");
        case "banner":
          showBanner();
          return { ok: true };
        case "valueHashes":
          return valueHashes();
        case "extract":
          return extract(msg.page_id, msg.how_reached);
        case "navigate":
          return navigate(msg.page);
        case "net": {
          const log = await mainWorld("log");
          const copies = await mainWorld("copies");
          const def = adapter.readFormDefinition ? adapter.readFormDefinition((copies && copies.copies) || []) : null;
          return { firewall: log, definitions: (copies && copies.copies) || [], parsed_definition: def };
        }
        case "probe":
          return probe(msg.limits);
        case "snapshot":
          return snapshot();
        case "fingerprint": {
          const p = OG.extractPage(document, { adapter });
          return { fingerprint: p.fingerprint, title: p.title };
        }
        default:
          return { error: "unknown message " + msg.type };
      }
    })().then(sendResponse, (e) => sendResponse({ error: String(e && e.stack || e) }));
    return true;
  });
})();
