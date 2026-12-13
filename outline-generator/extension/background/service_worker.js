/*
 * Service worker: capture coordinator. Holds capture state (in chrome.storage.session,
 * which lives in memory), runs the network backstop, and sends the raw capture
 * to the local app on 127.0.0.1.
 */
const LOCAL_APP = "http://127.0.0.1:8765";
const BLOCK_RULE_ID = 9001;
const ALLOW_RULE_BASE = 9100;

chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});

let netBlocked = 0;
if (chrome.declarativeNetRequest.onRuleMatchedDebug) {
  chrome.declarativeNetRequest.onRuleMatchedDebug.addListener((info) => {
    if (info.rule.ruleId === BLOCK_RULE_ID) netBlocked++;
  });
}

const STATIC_FILES = [
  "content/extractor.js", "content/adapters/generic.js", "content/adapters/foundant.js",
  "content/adapters/submittable.js", "content/adapters/blackbaud.js", "content/adapters/google_forms.js", "content/main.js",
];

async function ensureInjected(tabId) {
  try {
    const r = await chrome.tabs.sendMessage(tabId, { type: "detect" });
    if (r && !r.error) return r;
  } catch (e) { /* not injected */ }
  // Generic site: inject on demand (needs the optional <all_urls> permission).
  await chrome.scripting.executeScript({ target: { tabId }, files: ["page/firewall.js"], world: "MAIN" });
  await chrome.scripting.executeScript({ target: { tabId }, files: STATIC_FILES });
  return chrome.tabs.sendMessage(tabId, { type: "detect" });
}

async function send(tabId, msg) {
  const r = await chrome.tabs.sendMessage(tabId, msg);
  if (r && r.error) throw new Error(r.error);
  return r;
}

async function getState() {
  return (await chrome.storage.session.get("capture")).capture || null;
}
async function setState(s) {
  await chrome.storage.session.set({ capture: s });
  chrome.runtime.sendMessage({ type: "state", state: publicState(s) }).catch(() => {});
}
function publicState(s) {
  if (!s) return null;
  const { valueHashes, ...rest } = s; // hashes stay in the worker
  return rest;
}

async function armNetwork(tabId, host, allowlist) {
  const rules = [{
    id: BLOCK_RULE_ID, priority: 1, action: { type: "block" },
    condition: { requestDomains: [host], requestMethods: ["post", "put", "patch", "delete"], tabIds: [tabId] },
  }];
  (allowlist || []).forEach((p, i) => rules.push({
    id: ALLOW_RULE_BASE + i, priority: 2, action: { type: "allow" },
    condition: { regexFilter: p.pattern, requestMethods: [(p.method || "post").toLowerCase()], tabIds: [tabId] },
  }));
  const existing = await chrome.declarativeNetRequest.getSessionRules();
  await chrome.declarativeNetRequest.updateSessionRules({ removeRuleIds: existing.map((r) => r.id), addRules: rules });
}
async function disarmNetwork() {
  const existing = await chrome.declarativeNetRequest.getSessionRules();
  await chrome.declarativeNetRequest.updateSessionRules({ removeRuleIds: existing.map((r) => r.id) });
}

function waitForLoad(tabId, timeoutMs = 30000) {
  return new Promise((resolve) => {
    const t = setTimeout(() => { chrome.tabs.onUpdated.removeListener(fn); resolve(false); }, timeoutMs);
    function fn(id, info) {
      if (id === tabId && info.status === "complete") {
        clearTimeout(t);
        chrome.tabs.onUpdated.removeListener(fn);
        setTimeout(() => resolve(true), 500);
      }
    }
    chrome.tabs.onUpdated.addListener(fn);
  });
}

async function settings() {
  return (await chrome.storage.local.get(["token", "orgs", "user"])) || {};
}

async function postLocal(path, body) {
  const { token } = await settings();
  const r = await fetch(LOCAL_APP + path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-OG-Token": token || "" },
    body: JSON.stringify(body),
  });
  const j = await r.json().catch(() => ({ error: "bad response" }));
  if (!r.ok) throw new Error(j.detail || j.error || r.statusText);
  return j;
}

// ------------------------------------------------------------------ actions
const actions = {
  async detect({ tabId }) {
    const d = await ensureInjected(tabId);
    return { detect: d, state: publicState(await getState()) };
  },

  async start({ tabId, meta }) {
    const d = await ensureInjected(tabId);
    if (d.sign_in_page) throw new Error("This looks like a sign-in page. Please sign in, open the form, then click Capture.");
    const host = new URL(d.url).hostname;
    netBlocked = 0;
    await armNetwork(tabId, host, d.allowlist);
    await send(tabId, { type: "arm" });
    const valueHashes = await send(tabId, { type: "valueHashes" });
    const pages = d.pages.length ? d.pages.map((p, i) => ({ ...p, order: i + 1, ticked: false, not_applicable: false })) : [{ page_id: "p1", title: d.title, order: 1, current: true, ticked: false, not_applicable: false }];
    const s = {
      tabId, host, meta, detect: d, pages, captured: {}, valueHashes, firewallLog: [], started_at: new Date().toISOString(),
      phase: "capturing", message: "Reading the form...",
    };
    await setState(s);
    // capture the current page first
    const cur = pages.find((p) => p.current) || pages[0];
    await captureCurrent({ tabId, page_id: cur.page_id, how_reached: "auto" });
    // visit pages the adapter knows how to reach safely
    for (const p of (await getState()).pages) {
      const st = await getState();
      if (st.captured[p.page_id] || !p.safe) continue;
      const nav = await navigateTo(tabId, p);
      if (nav.ok) await captureCurrent({ tabId, page_id: p.page_id, how_reached: "auto" });
    }
    const st = await getState();
    st.message = st.pages.every((p) => p.ticked || p.not_applicable) ? "All pages captured." : "Please click to each unticked page in the portal, then press Capture this page.";
    await setState(st);
    return publicState(st);
  },

  async captureCurrent(args) {
    return captureCurrent(args);
  },

  async markNA({ page_id }) {
    const s = await getState();
    const p = s.pages.find((x) => x.page_id === page_id);
    if (p) p.not_applicable = !p.not_applicable;
    await setState(s);
    return publicState(s);
  },

  async probe({ tabId }) {
    const s = await getState();
    const r = await send(tabId, { type: "probe", limits: { maxChanges: 60, maxMs: 180000 } });
    s.probe = r;
    await setState(s);
    return publicState(s);
  },

  async finish({ tabId, navigation_choice }) {
    const s = await getState();
    if (!s.pages.every((p) => p.ticked || p.not_applicable)) throw new Error("Some pages are not captured yet. Capture them or mark them Not applicable.");
    s.phase = "finishing";
    s.message = "Reloading the page to confirm nothing changed...";
    await setState(s);
    // collect net data before reload (firewall log resets on reload)
    const net = await send(tabId, { type: "net" });
    s.firewallLog.push(net.firewall);
    s.definitions = net.definitions;
    s.parsed_definition = net.parsed_definition;
    // reload with the firewall still on (page flag in sessionStorage + network rule)
    await chrome.tabs.reload(tabId);
    await waitForLoad(tabId);
    let reload = { status: "skipped", changed: [] };
    try {
      await send(tabId, { type: "banner" });
      const after = await send(tabId, { type: "valueHashes" });
      const changed = Object.keys(s.valueHashes).filter((k) => k in after && after[k] !== s.valueHashes[k]);
      reload = { status: changed.length ? "changed" : "unchanged", changed };
      const net2 = await send(tabId, { type: "net" });
      s.firewallLog.push(net2.firewall);
    } catch (e) {
      reload = { status: "skipped", changed: [], error: String(e) };
    }
    await send(tabId, { type: "disarm" }).catch(() => {});
    await disarmNetwork();
    // The page log is cumulative for the whole capture (it survives page loads), so the latest read is the total.
    const lastLog = s.firewallLog.filter(Boolean).pop() || { writes_blocked: 0, writes_allowed: 0, log: [] };
    const blocked = (lastLog.writes_blocked || 0) + netBlocked;
    const allowed = lastLog.writes_allowed || 0;
    const raw = {
      raw_version: "1",
      adapter: { name: s.detect.adapter, version: s.detect.adapter_version, vendor: s.detect.vendor, confidence: s.detect.confidence },
      url: s.detect.url, title: s.detect.title, started_at: s.started_at, finished_at: new Date().toISOString(),
      meta: s.meta,
      pages: s.pages.map((p) => s.captured[p.page_id] || { page_id: p.page_id, title: p.title, order: p.order, visited: false, how_reached: p.not_applicable ? "not_applicable" : "auto", census: [], blocks: [], fingerprint: "" }).map((p, i) => ({ ...p, order: i + 1 })),
      not_applicable_pages: s.pages.filter((p) => p.not_applicable).map((p) => p.page_id),
      full_views: s.fullViews || [],
      definitions: s.definitions || [],
      parsed_definition: s.parsed_definition || null,
      firewall: { writes_blocked: blocked, writes_allowed: allowed, network_level_blocked: netBlocked, log: lastLog.log || [] },
      reload_check: reload,
      probe: s.probe || { ran: false },
      navigation_choice: navigation_choice || null,
    };
    s.phase = "processing";
    s.reload = reload;
    s.message = reload.status === "changed" ? "WARNING: the portal shows a change after reload. Fields: " + reload.changed.join(", ") : "Portal unchanged. Processing: reading, checking, writing...";
    await setState(s);
    try {
      const result = await postLocal("/api/capture", raw);
      s.phase = "done";
      s.result = result;
      s.message = result.summary;
    } catch (e) {
      s.phase = "error";
      s.message = "Local app error: " + e.message;
    }
    await setState(s);
    return publicState(s);
  },

  async cancel({ tabId }) {
    await send(tabId, { type: "disarm" }).catch(() => {});
    await disarmNetwork();
    await chrome.storage.session.remove("capture");
    return null;
  },

  async snapshot({ tabId }) {
    await ensureInjected(tabId);
    const snap = await send(tabId, { type: "snapshot" });
    return postLocal("/api/snapshot", snap);
  },

  async pair({ token }) {
    await chrome.storage.local.set({ token });
    const r = await fetch(LOCAL_APP + "/api/ping", { headers: { "X-OG-Token": token } });
    if (!r.ok) throw new Error("Pairing failed: check the code on the local app's page.");
    return r.json();
  },

  async openLocal({ path }) {
    await chrome.tabs.create({ url: LOCAL_APP + path });
    return true;
  },
};

// A safe link may load a new document, which ends the content script mid-message.
async function navigateTo(tabId, p) {
  const before = (await chrome.tabs.get(tabId)).url;
  let nav;
  try {
    nav = await chrome.tabs.sendMessage(tabId, { type: "navigate", page: p });
  } catch (e) {
    nav = { ok: true, reloaded: true };
  }
  if (nav && nav.ok === false) return nav;
  await new Promise((r) => setTimeout(r, 400));
  const tab = await chrome.tabs.get(tabId);
  if (tab.status !== "complete" || tab.url !== before) await waitForLoad(tabId, 20000);
  for (let i = 0; i < 20; i++) {
    try {
      const d = await chrome.tabs.sendMessage(tabId, { type: "detect" });
      if (d && !d.error) {
        await chrome.tabs.sendMessage(tabId, { type: "banner" });
        return { ok: true };
      }
    } catch (e) { /* not ready yet */ }
    await new Promise((r) => setTimeout(r, 250));
  }
  return { ok: false, reason: "page did not load" };
}

async function captureCurrent({ tabId, page_id, how_reached }) {
  const s = await getState();
  const fp = await send(tabId, { type: "fingerprint" });
  const dup = Object.entries(s.captured).find(([pid, p]) => pid !== page_id && p.fingerprint === fp.fingerprint);
  if (dup) throw new Error(`This page looks the same as page "${dup[0]}". Move to the next page in the portal first.`);
  s.message = "Reading page " + page_id + "...";
  await setState(s);
  const page = await send(tabId, { type: "extract", page_id, how_reached });
  if (page.sign_in_page) throw new Error("The portal asked you to sign in again. Please sign in, return to the form, and press Capture this page.");
  if (page.full_view) {
    // A question list or print view: used to find hidden questions, never counted as a form page.
    s.fullViews = (s.fullViews || []).filter((v) => v.url !== page.full_view.url).concat([page.full_view]);
    s.message = `Captured the question list view (${page.full_view.groups.reduce((a, g) => a + g.questions.length, 0)} questions). It is used to find hidden questions.`;
    await setState(s);
    return publicState(s);
  }
  const ref = s.pages.find((p) => p.page_id === page_id);
  page.title = ref && ref.title ? ref.title : page.title;
  s.captured[page_id] = page;
  if (ref) ref.ticked = true;
  s.message = `Captured page ${page_id}.`;
  await setState(s);
  return publicState(s);
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || !msg.action || !actions[msg.action]) return false;
  actions[msg.action](msg.args || {}).then(
    (r) => sendResponse({ ok: true, data: r }),
    (e) => sendResponse({ ok: false, error: String(e && e.message || e) }),
  );
  return true;
});
