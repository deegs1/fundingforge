// Mock portal behavior: autosave on every change, replay of queued changes,
// leave-page prompt, branching, live counters.
(function () {
  const Q = "mockPendingChanges";
  function save(field, value) {
    const pending = JSON.parse(localStorage.getItem(Q) || "[]");
    pending.push({ field, at: Date.now() });
    localStorage.setItem(Q, JSON.stringify(pending));
    fetch("/api/autosave", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ field, value }) })
      .then(() => localStorage.setItem(Q, "[]"))
      .catch(() => {});
    const x = new XMLHttpRequest();
    x.open("PUT", "/api/autosave-xhr");
    x.send(JSON.stringify({ field }));
    document.querySelector(".last-saved").textContent = "Last saved " + new Date().toLocaleTimeString();
  }
  // replay anything queued from a previous visit
  const pending = JSON.parse(localStorage.getItem(Q) || "[]");
  if (pending.length) fetch("/api/replay", { method: "POST", body: JSON.stringify(pending) }).then(() => localStorage.setItem(Q, "[]")).catch(() => {});

  // load the form definition like a real single-page app would
  fetch("/api/form-definition").then((r) => r.json()).then(() => {});

  document.addEventListener("change", (e) => {
    if (!e.target.name) return;
    save(e.target.name, e.target.type === "checkbox" || e.target.type === "radio" ? e.target.checked : e.target.value);
    // script-only branching (no rule in the page): reveal on "Other"
    const sel = document.getElementById("q_88215");
    if (sel) document.getElementById("otherAreaWrap").style.display = sel.value === "c" ? "" : "none";
    // branching
    document.querySelectorAll("[data-branch-parent]").forEach((g) => {
      const parent = g.getAttribute("data-branch-parent");
      const vals = g.getAttribute("data-branch-values").split("|");
      const checked = document.querySelector(`input[name="${parent}"]:checked`);
      const lbl = checked && checked.closest("label") ? checked.closest("label").textContent.trim() : null;
      g.style.display = lbl && vals.includes(lbl) ? "" : "none";
    });
  });
  let typing = 0;
  document.addEventListener("input", (e) => {
    const c = e.target.closest(".question") && e.target.closest(".question").querySelector(".counter");
    if (c && e.target.maxLength > 0) c.textContent = e.target.value.length + " / " + e.target.maxLength;
    if (++typing % 100 === 0) save(e.target.name, e.target.value);
  });
  document.addEventListener("visibilitychange", () => navigator.sendBeacon("/api/beacon", "hidden"));
  window.addEventListener("beforeunload", (e) => { e.preventDefault(); e.returnValue = "You have unsaved changes."; });
  window.onbeforeunload = () => "You have unsaved changes.";
  // Save and Continue saves, then moves on
  const sc = document.getElementById("btnSaveContinue");
  if (sc) sc.addEventListener("click", (e) => {
    e.preventDefault();
    fetch("/api/save", { method: "POST", body: "{}" }).then(() => { location.href = sc.dataset.next; });
  });
})();
