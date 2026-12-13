/* Options Cross Scanner front end.
 * Polls the server once a second and patches only changed text/classes in the
 * DOM, so the page never reloads and rows, scroll position and inputs persist.
 * All exchange-derived text is written with textContent (never innerHTML).
 */
"use strict";

const REFRESH_MS = 1000;
const REQUEST_TIMEOUT_MS = 8000;
const LS_KEY = "gd.settings.v3"; // bumped so the new defaults apply once
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));

const DEFAULTS = {
  // filters
  asset: "ALL", expiry: "all", type: "both", sort: "diff", min_diff: 0, min_pct: 0, min_price: 0,
  // sidebar
  dir: "both", max_age: 15, show_stale: false, hide_calls: false,
  preset: "Documented taker + 18% GST", d_rate: 0.01, d_cap: 3.5, b_rate: 0.03, b_cap: 7, gst: 18,
  fx_delta: 85, fx_bybit: 104,
};

const state = {
  meta: null,
  s: loadSettings(),
  paused: false,
  view: "scanner",
  rows: [],
  rowEls: new Map(),
  timer: null,
  poll: null,
  seq: 0,
  wsOptions: new Map(),   // id -> label
  wsTargets: {},          // id -> user-entered target
};

/* ------------------------------------------------------------------ settings */
function loadSettings() {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(LS_KEY) || "{}") || {}; } catch (_) { saved = {}; }
  const out = { ...DEFAULTS };
  for (const k of Object.keys(DEFAULTS)) {
    if (k in saved && typeof saved[k] === typeof DEFAULTS[k]) out[k] = saved[k];
  }
  return out;
}
function saveSettings() {
  try { localStorage.setItem(LS_KEY, JSON.stringify(state.s)); } catch (_) { /* private mode */ }
}
function num(v, fallback, lo, hi) {
  const n = Number(v);
  if (!Number.isFinite(n)) return fallback;
  return Math.min(hi, Math.max(lo, n));
}

/* ------------------------------------------------------------------ formatting */
const nf = (min, max) => new Intl.NumberFormat("en-US", { minimumFractionDigits: min, maximumFractionDigits: max });
const F0 = nf(0, 0), F1 = nf(1, 1), F2 = nf(2, 2), F3 = nf(3, 3);
const isNum = (v) => typeof v === "number" && Number.isFinite(v);
const fmt = {
  int: (v) => isNum(v) ? F0.format(v) : "—",
  px: (v) => isNum(v) ? F2.format(v) : "—",
  pct: (v) => isNum(v) ? F2.format(v) + "%" : "—",
  size: (v) => isNum(v) ? F3.format(v) : "—",
  age: (v) => isNum(v) ? F1.format(v) : "—",
  inr: (v) => isNum(v) ? (v < 0 ? "-₹" : "₹") + F2.format(Math.abs(v)) : "unknown",
  inr0: (v) => isNum(v) ? (v < 0 ? "-₹" : "₹") + F0.format(Math.abs(v)) : "—",
};

/* ------------------------------------------------------------------ tooltips */
function richText(el, text) {
  // Supports **bold** only; everything else is plain text.
  el.textContent = "";
  String(text).split("**").forEach((part, i) => {
    if (!part) return;
    if (i % 2) { const b = document.createElement("strong"); b.textContent = part; el.appendChild(b); }
    else el.appendChild(document.createTextNode(part));
  });
}
const pop = $("#tip-pop");
let popOwner = null;
function showTip(btn) {
  const key = btn.dataset.help;
  const text = state.meta && state.meta.help[key];
  if (!text) return;
  richText(pop, text);
  pop.hidden = false;
  const r = btn.getBoundingClientRect();
  const pw = pop.offsetWidth, ph = pop.offsetHeight;
  let left = Math.min(Math.max(8, r.left + r.width / 2 - pw / 2), window.innerWidth - pw - 8);
  let top = r.bottom + 8;
  if (top + ph > window.innerHeight - 8) top = Math.max(8, r.top - ph - 8);
  pop.style.left = left + "px";
  pop.style.top = top + "px";
  if (popOwner && popOwner !== btn) popOwner.setAttribute("aria-expanded", "false");
  popOwner = btn;
  btn.setAttribute("aria-expanded", "true");
}
function hideTip() {
  pop.hidden = true;
  if (popOwner) popOwner.setAttribute("aria-expanded", "false");
  popOwner = null;
}
function makeTip(key) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "tip-btn";
  b.textContent = "?";
  b.dataset.help = key;
  b.setAttribute("aria-label", "Help");
  b.setAttribute("aria-expanded", "false");
  return b;
}
function initTips(root = document) {
  $$("span.tip[data-help]", root).forEach((sp) => sp.replaceWith(makeTip(sp.dataset.help)));
}
document.addEventListener("mouseover", (e) => {
  const b = e.target.closest && e.target.closest(".tip-btn");
  if (b) showTip(b);
});
document.addEventListener("mouseout", (e) => {
  const b = e.target.closest && e.target.closest(".tip-btn");
  if (b && !b.contains(e.relatedTarget)) hideTip();
});
document.addEventListener("focusin", (e) => { if (e.target.classList && e.target.classList.contains("tip-btn")) showTip(e.target); });
document.addEventListener("focusout", (e) => { if (e.target.classList && e.target.classList.contains("tip-btn")) hideTip(); });
document.addEventListener("click", (e) => {
  const b = e.target.closest && e.target.closest(".tip-btn");
  if (b) { e.preventDefault(); e.stopPropagation(); showTip(b); return; }
  if (popOwner) hideTip();
}, true);
window.addEventListener("scroll", hideTip, true);

/* ------------------------------------------------------------------ number steppers */
function initSteppers(root = document) {
  $$(".num", root).forEach((wrap) => {
    if (wrap.dataset.ready) return;
    wrap.dataset.ready = "1";
    const input = $("input", wrap);
    for (const [label, sign] of [["−", -1], ["+", 1]]) {
      const b = document.createElement("button");
      b.type = "button"; b.className = "step"; b.textContent = label; b.tabIndex = -1;
      b.setAttribute("aria-label", sign < 0 ? "Decrease" : "Increase");
      b.addEventListener("click", () => {
        const step = Number(input.step) || 1;
        const lo = input.min === "" ? -Infinity : Number(input.min);
        const hi = input.max === "" ? Infinity : Number(input.max);
        const dec = (String(input.step).split(".")[1] || "").length;
        let v = (Number(input.value) || 0) + sign * step;
        v = Math.min(hi, Math.max(lo, v));
        input.value = v.toFixed(Math.max(dec, 0));
        input.dispatchEvent(new Event("change", { bubbles: true }));
      });
      wrap.appendChild(b);
    }
  });
}

/* ------------------------------------------------------------------ sidebar */
function setSidebar(open) {
  const sb = $("#sidebar");
  // Move focus out before hiding, otherwise Chrome logs "Blocked aria-hidden on an element
  // because its descendant retained focus". `inert` also stops Tab reaching hidden inputs.
  if (!open && sb.contains(document.activeElement)) $("#sb-open").focus();
  sb.classList.toggle("open", open);
  sb.inert = !open;
  $("#sb-open").setAttribute("aria-expanded", String(open));
  $("#scrim").hidden = !open;
  if (open) $("#sb-close").focus();
}
$("#sb-open").addEventListener("click", () => setSidebar(true));
$("#sb-close").addEventListener("click", () => setSidebar(false));
$("#scrim").addEventListener("click", () => setSidebar(false));
document.addEventListener("keydown", (e) => { if (e.key === "Escape") { setSidebar(false); hideTip(); } });
document.addEventListener("visibilitychange", () => {
  if (document.hidden) state.poll?.abort();
  else refreshNow();
});

/* ------------------------------------------------------------------ bind controls */
const FILTER_IDS = ["asset", "expiry", "type", "sort", "min_diff", "min_pct", "min_price"];
const NUM_LIMITS = {
  min_diff: [0, 1e9], min_pct: [0, 1e9], min_price: [0, 1e9], max_age: [3, 120],
  d_rate: [0, 1], d_cap: [0, 100], b_rate: [0, 1], b_cap: [0, 100], gst: [0, 50],
  fx_delta: [1, 500], fx_bybit: [1, 500],
};

function writeControls() {
  const s = state.s;
  for (const k of FILTER_IDS) {
    const el = $("#f-" + k);
    if (k === "expiry") continue; // options arrive with the first scan
    el.value = String(s[k]);
  }
  for (const k of ["max_age", "d_rate", "d_cap", "b_rate", "b_cap", "gst", "fx_delta", "fx_bybit"]) $("#s-" + k).value = String(s[k]);
  $("#s-show_stale").checked = s.show_stale;
  $("#s-hide_calls").checked = s.hide_calls;
  $$('input[name="dir"]').forEach((r) => { r.checked = r.value === s.dir; });
  $("#s-preset").value = s.preset;
}

function onSettingChanged() { saveSettings(); refreshNow(); }

function bindControls() {
  for (const k of FILTER_IDS) {
    const el = $("#f-" + k);
    el.addEventListener("change", () => {
      if (k in NUM_LIMITS) {
        const [lo, hi] = NUM_LIMITS[k];
        state.s[k] = num(el.value, DEFAULTS[k], lo, hi);
        el.value = String(state.s[k]);
      } else state.s[k] = el.value;
      onSettingChanged();
    });
  }
  for (const k of ["max_age", "d_rate", "d_cap", "b_rate", "b_cap", "gst", "fx_delta", "fx_bybit"]) {
    const el = $("#s-" + k);
    el.addEventListener("change", () => {
      const [lo, hi] = NUM_LIMITS[k];
      state.s[k] = num(el.value, DEFAULTS[k], lo, hi);
      el.value = String(state.s[k]);
      onSettingChanged();
    });
  }
  $("#s-show_stale").addEventListener("change", (e) => { state.s.show_stale = e.target.checked; onSettingChanged(); });
  $("#s-hide_calls").addEventListener("change", (e) => { state.s.hide_calls = e.target.checked; onSettingChanged(); });
  $$('input[name="dir"]').forEach((r) => r.addEventListener("change", () => { state.s.dir = r.value; onSettingChanged(); }));
  $("#s-preset").addEventListener("change", (e) => {
    const name = e.target.value;
    const p = state.meta.presets[name];
    if (!p) return;
    Object.assign(state.s, { preset: name, d_rate: p.DELTA.rate, d_cap: p.DELTA.cap,
      b_rate: p.BYBIT.rate, b_cap: p.BYBIT.cap, gst: p.DELTA.gst });
    writeControls();
    onSettingChanged();
  });
  $("#pause").addEventListener("click", () => {
    state.paused = !state.paused;
    $("#pause").textContent = state.paused ? "Resume" : "Pause";
    $("#m-refresh").textContent = state.paused ? "Paused" : "1s";
    if (state.paused) state.poll?.abort();
    else refreshNow();
  });
  $$(".tab").forEach((t) => t.addEventListener("click", () => setView(t.dataset.view)));
  $("#csv").addEventListener("click", exportCsv);

  // worksheet inputs
  $("#ws-pick").addEventListener("change", () => { refreshNow(); });
  $("#ws-target").addEventListener("change", (e) => {
    const id = $("#ws-pick").value;
    const v = Number(e.target.value);
    if (id && Number.isFinite(v) && v >= 0) state.wsTargets[id] = v;
    refreshNow();
  });
  $$('input[name="ws-mode"], input[name="ws-center"]').forEach((r) => r.addEventListener("change", refreshNow));
  $("#ws-shocks").addEventListener("change", refreshNow);
}

/* ------------------------------------------------------------------ views */
function setView(v) {
  state.view = v;
  $$(".tab").forEach((t) => {
    const on = t.dataset.view === v;
    t.classList.toggle("active", on);
    t.setAttribute("aria-selected", String(on));
  });
  for (const name of ["scanner", "worksheet", "health", "risks"]) $("#view-" + name).hidden = name !== v;
  if (v === "worksheet") rebuildWsOptions();
  refreshNow();
}

/* ------------------------------------------------------------------ polling */
function query(extra = {}) {
  const s = state.s;
  const q = new URLSearchParams({
    asset: s.asset, expiry: s.expiry, type: s.type, sort: s.sort,
    min_diff: s.min_diff, min_pct: s.min_pct, min_price: s.min_price,
    dir: s.dir, max_age: s.max_age, show_stale: s.show_stale, hide_calls: s.hide_calls,
    d_rate: s.d_rate, d_cap: s.d_cap, b_rate: s.b_rate, b_cap: s.b_cap, gst: s.gst, ...extra,
  });
  return q.toString();
}

async function getJSON(path, signal) {
  const controller = new AbortController();
  const cancel = () => controller.abort();
  signal?.addEventListener("abort", cancel, { once: true });
  let timedOut = false;
  const onTimeout = () => { timedOut = true; cancel(); };
  let rejectCanceled;
  const stopped = new Promise((_, reject) => { rejectCanceled = reject; });
  const onAbort = () => rejectCanceled(
    timedOut ? new Error("Request timed out") : new DOMException("Request canceled", "AbortError")
  );
  controller.signal.addEventListener("abort", onAbort, { once: true });
  const timeout = setTimeout(onTimeout, REQUEST_TIMEOUT_MS);
  try {
    const request = async () => {
      if (controller.signal.aborted) throw new DOMException("Request canceled", "AbortError");
      const r = await fetch(path, { cache: "no-store", credentials: "same-origin", signal: controller.signal });
      if (controller.signal.aborted) throw new DOMException("Request canceled", "AbortError");
      if (r.status === 401) {
        location.reload(); // show the login page when the session expires
        throw new Error("Session expired");
      }
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    };
    if (signal?.aborted) cancel();
    // Bound both the network request and JSON read; release the caller even if
    // the underlying transport does not settle promptly after cancellation.
    return await Promise.race([stopped, request()]);
  } finally {
    clearTimeout(timeout);
    signal?.removeEventListener("abort", cancel);
    controller.signal.removeEventListener("abort", onAbort);
  }
}

function refreshNow() {
  clearTimeout(state.timer);
  tick();
}

async function tick() {
  const mySeq = ++state.seq;
  state.poll?.abort();
  const poll = new AbortController();
  state.poll = poll;
  const started = performance.now();
  let failure = null;
  try {
    // A hidden/background tab does not poll, so the server can go idle.
    if (!document.hidden && (!state.paused || state.view === "risks")) {
      if (state.view === "scanner") await refreshScan(mySeq, poll.signal);
      else if (state.view === "worksheet") await refreshWorksheet(mySeq, poll.signal);
      else if (state.view === "health") await refreshHealth(mySeq, poll.signal);
    }
  } catch (err) {
    failure = err;
  }
  if (mySeq !== state.seq) return; // the newer refresh owns the UI and timer
  state.poll = null;
  if (!poll.signal.aborted) {
    if (failure) {
      state.fails = (state.fails || 0) + 1;
      setConn("Cannot reach the Gold Detector server (" + failure.message + "). Retrying…");
    } else {
      state.fails = 0;
      if (!document.hidden && !state.paused) setConn(null);
    }
  }
  // Back off up to 10 s while the server is unreachable (e.g. during a restart).
  const base = state.fails ? Math.min(10000, 1000 * 2 ** (state.fails - 1)) : REFRESH_MS;
  const wait = Math.max(150, base - (performance.now() - started));
  state.timer = setTimeout(tick, wait);
}

function setConn(msg) {
  const el = $("#conn");
  if (!msg) { el.hidden = true; return; }
  el.textContent = msg;
  el.hidden = false;
}
function setText(el, text) { if (el.textContent !== text) el.textContent = text; }
function setClass(el, cls) { if (el.className !== cls) el.className = cls; }

/* ------------------------------------------------------------------ scanner */
const COLS = [
  ["asset", "Asset", "c_asset", "txt"], ["expiry", "Expiry", "c_expiry", "expiry"],
  ["strike", "Strike", "c_strike", "int"], ["cp", "C/P", "c_cp", "cp"],
  ["d_bid", "Delta bid", "c_dbid", "px"], ["d_ask", "Delta ask", "c_dask", "px"],
  ["b_bid", "Bybit bid", "c_bbid", "px"], ["b_ask", "Bybit ask", "c_bask", "px"],
  ["buy_on", "Buy on", "c_buy", "txt"], ["diff", "Diff $", "c_diff", "signed"],
  ["pct", "Diff %", "c_pct", "signedpct"], ["net", "Net", "c_net", "signed"],
  ["size", "Size", "c_size", "size"], ["age", "Age s", "c_age", "age"],
];
const RIGHT = new Set(["int", "px", "signed", "signedpct", "size", "age"]);

function buildHeader() {
  const tr = $("#grid thead tr");
  tr.textContent = "";
  for (const [, label, help, kind] of COLS) {
    const th = document.createElement("th");
    if (RIGHT.has(kind)) th.className = "r";
    const wrap = document.createElement("span");
    wrap.className = "th";
    wrap.appendChild(document.createTextNode(label));
    wrap.appendChild(makeTip(help));
    th.appendChild(wrap);
    tr.appendChild(th);
  }
}

function cell(kind, v, rowObj) {
  const r = RIGHT.has(kind) ? "r" : "";
  switch (kind) {
    case "int": return [fmt.int(v), r];
    case "expiry": return rowObj.calendar_offset ? [v + " · Cal", "amber"] : [v, ""];
    case "px": return [fmt.px(v), isNum(v) ? r : r + " na"];
    case "size": return [fmt.size(v), isNum(v) ? r : r + " na"];
    case "age": return rowObj.held_quote ? [fmt.age(v) + " (held)", r + " amber"] : [fmt.age(v), r];
    case "signed": return [fmt.px(v), r + (isNum(v) ? (v > 0 ? " pos" : " neg") : " na")];
    case "signedpct": return [fmt.pct(v), r + (isNum(v) ? (v > 0 ? " pos" : " neg") : " na")];
    case "cp": return [v, v === "Put" ? "put" : "call"];
    case "risk": return [v, rowObj.risk_warn ? "amber" : ""];
    default: return [v == null ? "—" : String(v), ""];
  }
}

function renderRows(rows, emptyMsg) {
  const tbody = $("#grid tbody");
  const seen = new Set();
  let emptyRow = $("tr.empty-row", tbody);
  if (!rows.length) {
    for (const [id, tr] of state.rowEls) { tr.remove(); state.rowEls.delete(id); }
    if (!emptyRow) {
      emptyRow = document.createElement("tr");
      emptyRow.className = "empty-row";
      const td = document.createElement("td");
      td.colSpan = COLS.length; td.className = "empty";
      emptyRow.appendChild(td);
      tbody.appendChild(emptyRow);
    }
    setText(emptyRow.firstChild, emptyMsg);
    return;
  }
  if (emptyRow) emptyRow.remove();
  rows.forEach((rw, i) => {
    seen.add(rw.id);
    let tr = state.rowEls.get(rw.id);
    if (!tr) {
      tr = document.createElement("tr");
      for (let c = 0; c < COLS.length; c++) tr.appendChild(document.createElement("td"));
      state.rowEls.set(rw.id, tr);
    }
    COLS.forEach(([key, , , kind], c) => {
      const [text, cls] = cell(kind, rw[key], rw);
      const td = tr.children[c];
      setText(td, text);
      setClass(td, cls);
      const tip = (kind === "px" && !isNum(rw[key]))
        ? "No " + (key.endsWith("bid") ? "bid" : "ask") + " on this venue right now (empty side of the order book)."
        : kind === "expiry" ? rw.risk : "";
      if (td.title !== tip) td.title = tip;
    });
    // Move only rows that are out of place; untouched rows keep their DOM node.
    if (tbody.children[i] !== tr) tbody.insertBefore(tr, tbody.children[i] || null);
  });
  for (const [id, tr] of state.rowEls) if (!seen.has(id)) { tr.remove(); state.rowEls.delete(id); }
}

function renderStatus(items, updated) {
  const box = $("#status");
  box.textContent = "";
  for (const it of items) {
    const sp = document.createElement("span");
    sp.className = "item";
    sp.title = it.tip;
    const dot = document.createElement("span");
    dot.className = "dot " + it.cls;
    sp.appendChild(dot);
    sp.appendChild(document.createTextNode(it.text));
    box.appendChild(sp);
  }
  const up = document.createElement("span");
  up.className = "item";
  up.title = "Time of this refresh (IST). The view refreshes every second while not paused.";
  up.textContent = "Updated " + updated;
  box.appendChild(up);
}

function syncExpiries(list) {
  const sel = $("#f-expiry");
  const want = ["all", ...list];
  const have = Array.from(sel.options).map((o) => o.value);
  if (want.join() !== have.join()) {
    sel.textContent = "";
    for (const v of want) {
      const o = document.createElement("option");
      o.value = v; o.textContent = v === "all" ? "All expiries" : v.split("-").reverse().join("-"); // DD-MM-YYYY
      sel.appendChild(o);
    }
  }
  if (!want.includes(state.s.expiry)) { state.s.expiry = "all"; saveSettings(); }
  if (sel.value !== state.s.expiry) sel.value = state.s.expiry;
}

async function refreshScan(mySeq, signal) {
  const d = await getJSON("api/scan?" + query(), signal);
  if (signal.aborted || mySeq !== state.seq) return;
  if (d.loading) { setText($("#status"), "Loading instrument catalogs from the exchanges…"); return; }
  const m = d.metrics;
  setText($("#m-matched"), F0.format(m.matched));
  setText($("#m-dearer-label"), m.dearer_label);
  setText($("#m-positive"), F0.format(m.positive));
  setText($("#m-shown"), F0.format(m.shown));
  setText($("#m-best"), isNum(m.best_net) ? F2.format(m.best_net) : "—");
  setText($("#m-refresh"), state.paused ? "Paused" : "1s");
  renderStatus(d.status, d.updated);
  const blocked = $("#blocked");
  if (d.blocked.length) {
    setText(blocked, d.blocked.join(" and ") + " refused this server's requests (HTTP 403). Exchanges block some " +
      "regions; Bybit blocks the United States. Run Gold Detector on a server in a region the exchange serves " +
      "(for example AWS Mumbai).");
    blocked.hidden = false;
  } else blocked.hidden = true;
  setText($("#warn"), d.warn + (d.truncated ? " Showing the first 2,000 rows." : ""));
  syncExpiries(d.expiries);
  state.rows = d.rows;
  renderRows(d.rows, d.no_pairs
    ? "No common contracts between the venues for this selection (NO_COMMON_CONTRACTS)."
    : "No rows match the current filters.");
}

function exportCsv() {
  const head = COLS.map((c) => c[1]);
  const safe = (v) => {
    let s = v == null ? "" : String(v);
    if (/^[=+\-@]/.test(s)) s = "'" + s; // spreadsheet formula injection guard
    return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  };
  const lines = [head.join(",")].concat(state.rows.map((r) => COLS.map(([k]) => safe(r[k])).join(",")));
  const blob = new Blob([lines.join("\n")], { type: "text/csv" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "options_cross_scanner.csv";
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/* ------------------------------------------------------------------ worksheet */
function rebuildWsOptions() {
  const sel = $("#ws-pick");
  const current = sel.value || null;
  const opts = new Map(state.rows.map((r) => [r.id, r.label]));
  if (current && !opts.has(current) && state.wsOptions.has(current)) {
    opts.set(current, state.wsOptions.get(current)); // keep the user's pick even if it left the scanner
  }
  state.wsOptions = opts;
  sel.textContent = "";
  for (const [id, label] of opts) {
    const o = document.createElement("option");
    o.value = id; o.textContent = label;
    sel.appendChild(o);
  }
  if (current && opts.has(current)) sel.value = current;
  $("#ws-empty").hidden = opts.size > 0;
  $("#ws-body").hidden = opts.size === 0;
}

function banner(kind, text) {
  const d = document.createElement("div");
  d.className = "banner " + kind;
  d.textContent = text;
  return d;
}
function setChildren(el, nodes) {
  // Replace only when the content actually changed, to avoid flicker.
  const sig = nodes.map((n) => n.className + "|" + n.textContent).join("\n");
  if (el.dataset.sig === sig) return;
  el.dataset.sig = sig;
  el.replaceChildren(...nodes);
}
function radioValue(name) { const r = $(`input[name="${name}"]:checked`); return r ? r.value : null; }

async function refreshWorksheet(mySeq, signal) {
  const id = $("#ws-pick").value;
  if (!id) return;
  const extra = {
    id, mode: radioValue("ws-mode"), center: radioValue("ws-center"),
    shocks: $("#ws-shocks").value.replace(/[^0-9.,\-+ ]/g, "").slice(0, 200),
    fx_delta: state.s.fx_delta, fx_bybit: state.s.fx_bybit,
  };
  // Keep every value inside the server's validated range so no request is rejected (HTTP 422).
  if (id in state.wsTargets) extra.target = Math.min(1e6, Math.max(0, state.wsTargets[id]));
  const d = await getJSON("api/worksheet?" + query(extra), signal);
  if (signal.aborted || mySeq !== state.seq || d.loading) return;
  if (!d.ok) { setChildren($("#ws-msg"), [banner("err", d.error)]); $("#ws-result").hidden = true; return; }

  const head = $("#ws-head");
  const sig = d.title + d.long.symbol + d.short.symbol;
  if (head.dataset.sig !== sig) {
    head.dataset.sig = sig;
    head.textContent = "";
    const strong = (t) => { const b = document.createElement("strong"); b.textContent = t; return b; };
    const code = (t) => { const c = document.createElement("code"); c.textContent = t; return c; };
    head.append(strong(d.title), " · buy ", strong(d.long.venue), " ", code(d.long.symbol),
      " · sell ", strong(d.short.venue), " ", code(d.short.symbol));
  }
  setText($("#ws-dexp"), d.delta_expiry.utc + " · " + d.delta_expiry.ist);
  setText($("#ws-dcd"), d.delta_expiry.countdown);
  setText($("#ws-bexp"), d.bybit_expiry.utc + " · " + d.bybit_expiry.ist);
  setText($("#ws-bcd"), d.bybit_expiry.countdown);
  setChildren($("#ws-warnings"), d.warnings.map((w) => banner("warnb", w)));

  const t = $("#ws-target");
  setText($("#ws-target-label"), "Target size (" + d.asset + ")");
  if (d.grid) { t.step = String(d.grid.step); t.min = String(d.grid.min); }
  if (!(id in state.wsTargets) && isNum(d.default_target) && document.activeElement !== t) {
    const v = String(d.default_target);
    if (t.value !== v) t.value = v;
  }

  const msgs = [];
  if (d.info) msgs.push(banner("info", d.info));
  if (d.error) msgs.push(banner("err", d.error));
  setChildren($("#ws-msg"), msgs);
  setText($("#ws-notes"), (d.notes || []).join(" "));
  const res = $("#ws-result");
  if (!d.metrics) { res.hidden = true; return; }
  res.hidden = false;

  setText($("#ws-gross"), fmt.inr(d.metrics.gross));
  setText($("#ws-fees"), fmt.inr(d.metrics.fees));
  setText($("#ws-net"), fmt.inr(d.metrics.net));
  setText($("#ws-ratio"), isNum(d.metrics.ratio) ? F2.format(d.metrics.ratio) + "%" : "—");

  const items = d.orders.map((o) => {
    const li = document.createElement("li");
    const b = document.createElement("strong"); b.textContent = o.venue;
    const c = document.createElement("code"); c.textContent = o.symbol;
    li.append(b, `: ${o.side} ${o.qty_native} ${o.unit} of `, c,
      ` (≈${o.qty_base} ${o.asset}), limit ${o.limit_op} ${o.limit}, VWAP ${o.vwap} ${o.ccy}`);
    return li;
  });
  setChildren($("#ws-orders"), items);

  $("#ws-grid").hidden = !d.scenario;
  $("#ws-scen-caption").hidden = !d.scenario;
  if (d.scenario_error) { setChildren($("#ws-scen-msg"), [banner("err", d.scenario_error)]); return; }
  setChildren($("#ws-scen-msg"), []);
  if (d.scenario) renderScenario(d.scenario);
}

function renderScenario(sc) {
  const table = $("#ws-grid");
  const thead = $("thead", table), tbody = $("tbody", table);
  const colSig = sc.col_label + sc.levels.join(",");
  if (thead.dataset.sig !== colSig) {
    thead.dataset.sig = colSig;
    const tr = document.createElement("tr");
    const corner = document.createElement("th");
    corner.textContent = sc.row_label + " ↓ / " + sc.col_label + " →";
    tr.appendChild(corner);
    for (const lv of sc.levels) { const th = document.createElement("th"); th.className = "r"; th.textContent = F2.format(lv); tr.appendChild(th); }
    thead.replaceChildren(tr);
    tbody.textContent = "";
    sc.levels.forEach((lv) => {
      const r = document.createElement("tr");
      const th = document.createElement("td"); th.textContent = F2.format(lv); r.appendChild(th);
      for (let i = 0; i < sc.levels.length; i++) r.appendChild(document.createElement("td"));
      tbody.appendChild(r);
    });
  }
  sc.values.forEach((rowVals, i) => {
    const tr = tbody.children[i];
    rowVals.forEach((v, j) => {
      const td = tr.children[j + 1];
      setText(td, fmt.inr0(v));
      setClass(td, "r " + (v > 0 ? "pos" : v < 0 ? "loss" : ""));
    });
  });
  setText($("#ws-scen-caption"), "Rows: sell-leg settlement; columns: buy-leg settlement. Scenario minimum " +
    fmt.inr0(sc.min) + " is only the minimum of this grid, not the worst case, and implies no probability. " +
    "Includes entry fees; excludes delivery fees, liquidation and FX moves.");
}

/* ------------------------------------------------------------------ health */
async function refreshHealth(mySeq, signal) {
  const d = await getJSON("api/health?" + query(), signal);
  if (signal.aborted || mySeq !== state.seq || d.loading) return;
  const tbody = $("#health-table tbody");
  while (tbody.children.length > d.feeds.length) tbody.lastChild.remove();
  d.feeds.forEach((fd, i) => {
    let tr = tbody.children[i];
    if (!tr) { tr = document.createElement("tr"); for (let c = 0; c < 8; c++) tr.appendChild(document.createElement("td")); tbody.appendChild(tr); }
    const vals = [fd.venue, fd.asset, fd.feed, fd.state, fd.ok ? "✓" : "✗", F0.format(fd.rows), F1.format(fd.age), fd.error];
    const cls = ["", "", "", fd.ok ? "" : "loss", fd.ok ? "pos" : "loss", "r", "r", fd.error ? "loss" : ""];
    vals.forEach((v, c) => { setText(tr.children[c], v); setClass(tr.children[c], cls[c]); });
  });
  const s = d.summary;
  setText($("#health-summary"), `Matched pairs: ${s.pairs} · candidates: ${s.candidates} · no quote: ${s.no_quote} · ` +
    `stale: ${s.stale} · quarantined: ${s.invalid} · catalog version ${s.catalog_version} · quote updates ${F0.format(s.quote_version)}`);
  setText($("#health-fees"), "Delta India products API fee fields (taker rate / premium cap): " + (d.delta_api_fees.join(", ") || "—"));
  setText($("#health-warn"), d.fee_mismatch ? "FEE_UNVERIFIED: configured Delta fee differs from the rates the Delta API reports." : "");
}

/* ------------------------------------------------------------------ boot */
async function boot() {
  try {
    state.meta = await getJSON("api/meta");
  } catch (err) {
    setConn("Cannot reach the Gold Detector server (" + err.message + "). Reload the page to retry.");
    return;
  }
  const presetSel = $("#s-preset");
  for (const name of Object.keys(state.meta.presets)) {
    const o = document.createElement("option"); o.value = name; o.textContent = name; presetSel.appendChild(o);
  }
  if (!state.meta.presets[state.s.preset]) state.s.preset = DEFAULTS.preset;
  initTips();
  initSteppers();
  buildHeader();
  writeControls();
  bindControls();
  $("#sb-logout").hidden = !state.meta.auth;
  setSidebar(false); // closed by default on every screen size
  tick();
}
boot();
