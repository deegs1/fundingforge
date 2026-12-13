/*
 * Page-context script ("main world"), injected at document_start.
 *
 * Job 1 - observe: keeps answer-free copies of JSON the page downloads (form
 * definitions, branching rules) and a list of requests by method and address.
 * Job 2 - write firewall (design doc Section 6): while armed, blocks every
 * request that is not a GET/HEAD unless it matches the adapter's allowlist of
 * known read-only requests; cancels form submits; silences sendBeacon and
 * WebSocket sends; suppresses "unsaved changes" prompts.
 *
 * The armed flag survives page loads and the final reload through sessionStorage so
 * the page is protected from its very first script. The write log rides along, so the
 * capture report counts blocked attempts on every page of the capture, not only the last.
 */
(function () {
  if (window.__ogFirewallInstalled) return;
  window.__ogFirewallInstalled = true;

  const KEY = "__og_firewall";
  const MAX_COPIES = 60;
  const MAX_COPY_BYTES = 2_000_000;
  // Keys whose string values are treated as answers and replaced.
  const ANSWER_KEYS = /^(value|values|answer|answers|answertext|response|responses|responsetext|savedvalue|uservalue|currentvalue|text_value|textvalue|selected|selectedvalue|draft|content|body|html)$/i;

  const state = {
    armed: false,
    allow: [],
    log: [], // {t, method, url, via, blocked}
    requests: [], // {method, url}
    copies: [], // {url, body}
  };
  try {
    const saved = JSON.parse(sessionStorage.getItem(KEY) || "null");
    if (saved && saved.armed) {
      state.armed = true;
      state.allow = saved.allow || [];
      state.log = saved.log || []; // blocked attempts on earlier pages of this capture, same tab
    }
  } catch (e) { /* storage blocked */ }

  const native = {
    fetch: window.fetch,
    xhrOpen: XMLHttpRequest.prototype.open,
    xhrSend: XMLHttpRequest.prototype.send,
    beacon: navigator.sendBeacon ? navigator.sendBeacon.bind(navigator) : null,
    wsSend: window.WebSocket ? WebSocket.prototype.send : null,
    submit: HTMLFormElement.prototype.submit,
    requestSubmit: HTMLFormElement.prototype.requestSubmit,
    addEventListener: EventTarget.prototype.addEventListener,
  };

  function stripUrl(u) {
    try {
      const x = new URL(u, location.href);
      return x.origin + x.pathname; // query strings can hold session tokens
    } catch (e) {
      return String(u).split("?")[0];
    }
  }

  function allowed(method, url) {
    const abs = new URL(url, location.href).href;
    return state.allow.some((p) => {
      try {
        if (p.method && p.method.toUpperCase() !== method) return false;
        return new RegExp(p.pattern).test(abs);
      } catch (e) {
        return false;
      }
    });
  }

  function decide(method, url, via) {
    method = (method || "GET").toUpperCase();
    state.requests.push({ method, url: stripUrl(url) });
    if (state.requests.length > 1000) state.requests.shift();
    if (!state.armed || method === "GET" || method === "HEAD" || method === "OPTIONS") return true;
    const ok = allowed(method, url);
    state.log.push({ t: Date.now(), method, url: stripUrl(url), via, blocked: !ok, allowlisted: ok });
    if (state.log.length > 500) state.log.shift();
    persist();
    return ok;
  }

  function redact(o, depth) {
    if (depth > 30) return null;
    if (Array.isArray(o)) return o.map((x) => redact(x, depth + 1));
    if (o && typeof o === "object") {
      const out = {};
      for (const k of Object.keys(o)) {
        const v = o[k];
        if (ANSWER_KEYS.test(k) && (typeof v === "string" || typeof v === "number")) out[k] = "[answer removed]";
        else out[k] = redact(v, depth + 1);
      }
      return out;
    }
    return o;
  }

  function keepCopy(url, text) {
    if (!text || text.length > MAX_COPY_BYTES || state.copies.length >= MAX_COPIES) return;
    const t = text.trim();
    if (t[0] !== "{" && t[0] !== "[") return;
    try {
      state.copies.push({ url: stripUrl(url), body: redact(JSON.parse(t), 0) });
    } catch (e) { /* not JSON */ }
  }

  // ---- fetch
  window.fetch = function (input, init) {
    const url = typeof input === "string" ? input : input && input.url;
    const method = (init && init.method) || (input && input.method) || "GET";
    if (!decide(method, url, "fetch")) {
      return Promise.reject(new TypeError("Blocked by outline capture: saving is paused"));
    }
    return native.fetch.apply(this, arguments).then((resp) => {
      try {
        const ct = resp.headers.get("content-type") || "";
        if (/json|javascript|text\/plain/i.test(ct)) resp.clone().text().then((t) => keepCopy(url, t)).catch(() => {});
      } catch (e) { /* opaque */ }
      return resp;
    });
  };

  // ---- XMLHttpRequest
  XMLHttpRequest.prototype.open = function (method, url) {
    this.__og = { method: (method || "GET").toUpperCase(), url: String(url) };
    return native.xhrOpen.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function () {
    const info = this.__og || { method: "GET", url: "" };
    if (!decide(info.method, info.url, "xhr")) {
      const xhr = this;
      setTimeout(() => {
        try { xhr.dispatchEvent(new ProgressEvent("error")); } catch (e) { /* ignore */ }
        try { xhr.dispatchEvent(new ProgressEvent("loadend")); } catch (e) { /* ignore */ }
      }, 0);
      return;
    }
    this.addEventListener("load", () => {
      try {
        if (this.responseType === "" || this.responseType === "text") keepCopy(info.url, this.responseText);
        else if (this.responseType === "json" && this.response) keepCopy(info.url, JSON.stringify(this.response));
      } catch (e) { /* ignore */ }
    });
    return native.xhrSend.apply(this, arguments);
  };

  // ---- sendBeacon (always a POST)
  if (native.beacon) {
    navigator.sendBeacon = function (url) {
      if (!decide("POST", url, "sendBeacon")) return false;
      return native.beacon.apply(navigator, arguments);
    };
  }

  // ---- WebSocket: every send is treated as a write
  if (native.wsSend) {
    WebSocket.prototype.send = function () {
      if (!decide("WS", this.url, "websocket")) return;
      return native.wsSend.apply(this, arguments);
    };
  }

  // ---- forms
  HTMLFormElement.prototype.submit = function () {
    if (!decide(this.method || "GET", this.action || location.href, "form.submit")) return;
    return native.submit.apply(this, arguments);
  };
  if (native.requestSubmit) {
    HTMLFormElement.prototype.requestSubmit = function () {
      if (!decide(this.method || "GET", this.action || location.href, "form.requestSubmit")) return;
      return native.requestSubmit.apply(this, arguments);
    };
  }
  native.addEventListener.call(window, "submit", (e) => {
    if (!state.armed) return;
    const f = e.target;
    const method = (f && f.method) || "GET";
    if (!decide(method, (f && f.action) || location.href, "submit-event")) {
      e.preventDefault();
      e.stopImmediatePropagation();
    }
  }, true);

  // ---- leave-page prompts
  EventTarget.prototype.addEventListener = function (type, fn, opts) {
    if (type === "beforeunload" && this === window && fn) {
      const wrapped = function (ev) {
        if (state.armed) return undefined;
        return typeof fn === "function" ? fn.call(this, ev) : fn.handleEvent(ev);
      };
      return native.addEventListener.call(this, type, wrapped, opts);
    }
    return native.addEventListener.apply(this, arguments);
  };
  let pageOnBeforeUnload = null;
  try {
    Object.defineProperty(window, "onbeforeunload", {
      configurable: true,
      get: () => pageOnBeforeUnload,
      set: (fn) => { pageOnBeforeUnload = fn; },
    });
    native.addEventListener.call(window, "beforeunload", (ev) => {
      if (state.armed || !pageOnBeforeUnload) return;
      const r = pageOnBeforeUnload.call(window, ev);
      if (r !== undefined && r !== null) {
        ev.preventDefault();
        ev.returnValue = r;
      }
    });
  } catch (e) { /* non-configurable in this browser */ }

  // ---- control channel with the content script
  function persist() {
    try {
      // The log holds methods and query-free URLs only, never request bodies or answers.
      if (state.armed) sessionStorage.setItem(KEY, JSON.stringify({ armed: true, allow: state.allow, log: state.log }));
      else sessionStorage.removeItem(KEY);
    } catch (e) { /* ignore */ }
  }

  native.addEventListener.call(window, "message", (e) => {
    if (e.source !== window || !e.data || !e.data.__og_cmd) return;
    const { __og_cmd: cmd, id, arg } = e.data;
    let reply = null;
    switch (cmd) {
      case "arm":
        state.armed = true;
        state.allow = (arg && arg.allow) || [];
        persist();
        reply = { armed: true };
        break;
      case "disarm":
        state.armed = false;
        persist();
        reply = { armed: false };
        break;
      case "status":
        reply = { armed: state.armed, installed: true };
        break;
      case "log":
        reply = {
          writes_blocked: state.log.filter((x) => x.blocked).length,
          writes_allowed: state.log.filter((x) => !x.blocked).length,
          log: state.log.slice(-200),
        };
        break;
      case "copies":
        reply = { copies: state.copies };
        break;
      case "requests":
        reply = { requests: state.requests.slice() };
        break;
      default:
        return;
    }
    window.postMessage({ __og_reply: id, data: reply }, "*");
  });
})();
