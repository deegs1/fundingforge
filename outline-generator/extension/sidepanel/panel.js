/* Side panel UI (design doc Section 2). */
const $ = (id) => document.getElementById(id);
let tabId = null;
let detected = null;
let state = null;

function call(action, args) {
  return new Promise((resolve, reject) => {
    chrome.runtime.sendMessage({ action, args: Object.assign({ tabId }, args || {}) }, (r) => {
      if (chrome.runtime.lastError) return reject(new Error(chrome.runtime.lastError.message));
      if (!r) return reject(new Error("No answer from the extension"));
      r.ok ? resolve(r.data) : reject(new Error(r.error));
    });
  });
}

function showError(e) {
  $("error").hidden = !e;
  $("error").textContent = e ? String(e.message || e) : "";
}

function busy(on) {
  document.querySelectorAll("button").forEach((b) => (b.disabled = on));
}

const VENDOR_NAMES = { foundant_glm: "Foundant", submittable: "Submittable", blackbaud_grantmaking: "Blackbaud Grantmaking", google_forms: "Google Forms", generic_web: "Generic web page (low confidence)" };

function shortName(full) {
  const stop = /^(the|of|and|for|community|foundation|fund|trust|inc|corporation|corp|charitable)$/i;
  const words = (full || "").replace(/[^A-Za-z0-9 ]/g, " ").split(/\s+/).filter(Boolean);
  const keep = words.filter((w) => !stop.test(w));
  return (keep.length ? keep : words).map((w) => w[0].toUpperCase() + w.slice(1)).join("") || "Funder";
}

async function loadSettings() {
  const s = await chrome.storage.local.get(["token", "orgs", "shortNames", "user"]);
  $("pairing").hidden = !!s.token;
  const orgs = s.orgs || ["College of DuPage", "College of DuPage Foundation"];
  $("orgs").value = orgs.join("\n");
  $("account_holder_org").innerHTML = orgs.map((o) => `<option>${o.replace(/</g, "&lt;")}</option>`).join("");
  return s;
}

async function init() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  tabId = tab.id;
  const s = await loadSettings();
  try {
    const r = await call("detect");
    detected = r.detect;
    state = r.state && r.state.tabId === tabId ? r.state : null;
  } catch (e) {
    // generic site without permission yet
    $("detected").textContent = "This site is not a known portal. Capture will ask for permission to read it.";
    $("setup").hidden = false;
    return;
  }
  $("detected").textContent = `${VENDOR_NAMES[detected.adapter] || detected.adapter} detected`;
  const title = (detected.title || "").split(/[|\-–]/)[0].trim();
  $("opportunity_name").value = title;
  $("funder_name").addEventListener("input", () => {
    const known = (s.shortNames || {})[$("funder_name").value];
    $("funder_short_name").value = known || shortName($("funder_name").value);
  });
  if (/letter of inquiry|\bloi\b/i.test(detected.title)) $("form_kind").value = "loi";
  if (detected.adapter === "foundant_glm") {
    $("viewHint").hidden = false;
    $("viewHint").textContent = "Tip: Foundant's Question List view shows every question, including branched ones. Before you press Finish, open it in this same tab and press Capture this page. It is only read, never saved, and is used to find hidden questions.";
  }
  render();
}

function render() {
  const phase = state ? state.phase : null;
  $("setup").hidden = !!phase;
  $("capture").hidden = !(phase === "capturing" || phase === "finishing" || phase === "processing" || phase === "error");
  $("result").hidden = phase !== "done";
  if (!state) return;
  $("status").textContent = state.message || "";
  $("pages").innerHTML = "";
  for (const p of state.pages || []) {
    const li = document.createElement("li");
    li.innerHTML = `<input type="checkbox" disabled ${p.ticked ? "checked" : ""}> <span>${(p.title || p.page_id).replace(/</g, "&lt;")}${p.not_applicable ? " (not applicable)" : ""}</span>`;
    const na = document.createElement("button");
    na.className = "na";
    na.textContent = p.not_applicable ? "Undo" : "Not applicable";
    na.hidden = p.ticked;
    na.onclick = () => run("markNA", { page_id: p.page_id });
    li.appendChild(na);
    $("pages").appendChild(li);
  }
  const untickedUnsafe = (state.pages || []).some((p) => !p.ticked && !p.not_applicable && !p.safe);
  $("navChoice").hidden = !untickedUnsafe;
  if (phase === "done" && state.result) {
    $("resultLine").textContent = state.result.summary;
    const unchanged = state.reload && state.reload.status === "unchanged";
    $("unchanged").className = unchanged ? "ok" : "red";
    $("unchanged").textContent = unchanged ? "Portal unchanged" : "Portal check: " + (state.reload ? state.reload.status : "skipped") + ". See the capture report.";
    $("openWord").hidden = !state.result.docx_url;
  }
}

async function run(action, args) {
  showError(null);
  busy(true);
  try {
    const r = await call(action, args);
    if (action !== "snapshot" && action !== "openLocal") state = r;
    render();
    return r;
  } catch (e) {
    showError(e);
  } finally {
    busy(false);
  }
}

chrome.runtime.onMessage.addListener((m) => {
  if (m && m.type === "state" && m.state && m.state.tabId === tabId) {
    state = m.state;
    render();
  }
});

$("pairBtn").onclick = async () => {
  try {
    await call("pair", { token: $("token").value.trim() });
    $("pairing").hidden = true;
  } catch (e) { showError(e); }
};
$("saveOrgs").onclick = async () => {
  const orgs = $("orgs").value.split("\n").map((x) => x.trim()).filter(Boolean);
  await chrome.storage.local.set({ orgs });
  loadSettings();
};
document.querySelectorAll("[data-open]").forEach((a) => (a.onclick = (e) => { e.preventDefault(); call("openLocal", { path: a.dataset.open }); }));

$("captureBtn").onclick = async () => {
  if (!detected) {
    const ok = await chrome.permissions.request({ origins: ["<all_urls>"] });
    if (!ok) return showError("Permission to read this site was not given.");
  }
  if (!/^[A-Za-z0-9]+$/.test($("funder_short_name").value)) return showError("Short name must be letters and digits only.");
  const shortNames = (await chrome.storage.local.get("shortNames")).shortNames || {};
  shortNames[$("funder_name").value] = $("funder_short_name").value;
  await chrome.storage.local.set({ shortNames });
  const tier = $("invite_only").checked ? "never_share" : $("access_tier").value;
  const meta = {
    funder_name: $("funder_name").value.trim(),
    funder_short_name: $("funder_short_name").value.trim(),
    opportunity_name: $("opportunity_name").value.trim(),
    form_kind: $("form_kind").value,
    access_tier: tier,
    invite_only: $("invite_only").checked,
    account_holder_org: $("account_holder_org").value,
  };
  if (!meta.funder_name || !meta.opportunity_name) return showError("Please fill in the funder and opportunity names.");
  state = { phase: "capturing", message: "Starting...", pages: [] };
  render();
  const r = await run("start", { meta });
  if (!r) { state = null; render(); }
};
$("capturePageBtn").onclick = () => {
  const next = (state.pages || []).find((p) => !p.ticked && !p.not_applicable);
  if (!next) return showError("Every page is already captured.");
  run("captureCurrent", { page_id: next.page_id, how_reached: "user_clicked" });
};
$("probeBtn").onclick = () => {
  const ok = confirm("The trigger finder will change each radio button and dropdown on this page, one at a time, and put every answer back. Saving stays blocked. Continue?");
  if (ok) run("probe");
};
$("finishBtn").onclick = () => {
  const c = document.querySelector("input[name=navc]:checked");
  run("finish", { navigation_choice: c ? c.value : null });
};
$("cancelBtn").onclick = async () => { await run("cancel"); state = null; render(); };
$("newCapture").onclick = async () => { await run("cancel"); state = null; render(); };
$("openWord").onclick = () => call("openLocal", { path: state.result.docx_url });
$("openReport").onclick = () => call("openLocal", { path: state.result.report_url });
$("openLibrary").onclick = () => call("openLocal", { path: state.result.library_url });
$("snapshotBtn").onclick = async () => {
  const r = await run("snapshot");
  if (r) $("detected").textContent = "Snapshot saved: " + r.path;
};

init().catch(showError);
