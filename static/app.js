"use strict";
/* BurnRate front end. Plain JS, no build step. Views: plan, tx, reports, settings.
   Desktop (>= 1000px): sidebar + table + right panel. Phone: tab bar + lists + bottom sheets. */

// ================================================================ helpers
const $ = (sel) => document.querySelector(sel);
const fmt = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const money = (n) => fmt.format(n || 0).replace("-", "−");
const short = (n) => (n < 0 ? "−" : "") + "$" + Math.round(Math.abs(n)).toLocaleString("en-US");
const kfmt = (n) => (n < 0 ? "−" : "") + "$" + (Math.abs(n) >= 1000 ? (Math.abs(n) / 1000).toFixed(1) + "k" : Math.round(Math.abs(n)));
const todayMonth = () => new Date().toISOString().slice(0, 7);
const addMonths = (m, n) => { const d = new Date(+m.slice(0, 4), +m.slice(5, 7) - 1 + n, 1); return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0"); };
const monthName = (m, style = "short") => new Date(+m.slice(0, 4), +m.slice(5, 7) - 1, 1).toLocaleDateString("en-US", style === "long" ? { month: "long", year: "numeric" } : style === "mon" ? { month: "short" } : { month: "short", year: "numeric" });
const titleCase = (s) => s.toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase());
const ago = (iso) => { const mins = Math.round((Date.now() - new Date(iso)) / 6e4);
  return mins < 1 ? "just now" : mins < 60 ? `${mins} min ago` : mins < 1440 ? `${Math.round(mins / 60)} h ago` : new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }); };
const shortDate = (d) => new Date(d + "T00:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" });
const parseMoney = (v) => { const n = parseFloat(String(v).replace(/[^0-9.\-]/g, "")); return isNaN(n) ? 0 : n; };
const isDesk = () => matchMedia("(min-width: 1000px)").matches;
const store = { get: (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } }, set: (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* ignore */ } } };

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style") el.style.cssText = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k in el && !k.includes("-")) el[k] = v;
    else el.setAttribute(k, v);
  }
  for (const c of kids.flat(Infinity)) if (c != null && c !== false) el.append(c.nodeType ? c : String(c));
  return el;
}
function s(tag, attrs, ...kids) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v);
  for (const c of kids.flat()) if (c) el.append(c);
  return el;
}
const ICON = {
  left: "M15 18l-6-6 6-6", right: "M9 18l6-6-6-6", undo: "M9 14L4 9l5-5M4 9h10a6 6 0 0 1 0 12h-3", redo: "M15 14l5-5-5-5M20 9H10a6 6 0 0 0 0 12h3",
  cal: "M4 6h16v14H4zM4 10h16M8 3v4M16 3v4", clock: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 7v5l3 2", sync: "M21 12a9 9 0 1 1-3-6.7L21 8M21 3v5h-5", down: "M6 9l6 6 6-6", close: "M6 6l12 12M18 6L6 18", menu: "M4 6h16M7 12h10M10 18h4",
  plan: "M3 7a3 3 0 0 1 3-3h12a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3zM3 10h18M9 10v10", tx: "M4 6h16M4 12h16M4 18h10",
  reports: "M4 20V10M10 20V4M16 20v-7M22 20H2", gear: "M3 8a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM3 10h18",
};
const icon = (name) => s("svg", { viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 2, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" }, s("path", { d: ICON[name] }));

async function api(path, method = "GET", body) {
  const res = await fetch(path, { method, headers: { "Content-Type": "application/json", "X-Requested-With": "budget-app" },
    body: body === undefined ? undefined : JSON.stringify(body) });
  if (res.status === 401) { location.href = "/login"; throw new Error("Logged out"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail?.[0]?.msg || data.detail || `Request failed (${res.status})`);
  return data;
}
let toastTimer;
function toast(msg, action, onAction) {
  const t = $("#toast");
  t.replaceChildren(...[h("span", {}, msg), action ? h("button", { onclick: () => { t.classList.add("out"); onAction(); } }, action) : null].filter(Boolean));
  t.classList.remove("hidden"); void t.offsetWidth; t.classList.remove("out");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("out"), action ? 7000 : 3200);
}
const run = (fn) => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message); } };

// ================================================================ theme
const ACCENTS = {
  ember: ["Ember", "#EA580C", "#C2410C", "#FB923C", "234,88,12"], ocean: ["Ocean", "#0EA5E9", "#0369A1", "#38BDF8", "14,165,233"],
  violet: ["Violet", "#8B5CF6", "#6D28D9", "#A78BFA", "139,92,246"], rose: ["Rose", "#F43F5E", "#BE123C", "#FB7185", "244,63,94"],
  gold: ["Gold", "#EAB308", "#A16207", "#FACC15", "234,179,8"], mint: ["Mint", "#10B981", "#047857", "#34D399", "16,185,129"],
};
const POSITIVES = { green: ["Green", "#4ADE80", "#12261A", "#1D4A2C"], teal: ["Teal", "#2DD4BF", "#0C2624", "#134E4A"], sky: ["Sky", "#7DD3FC", "#0C1F2C", "#164E63"] };
function applyTheme() {
  const st = document.documentElement.style, cfg = state.settings;
  const a = ACCENTS[cfg.accent] || ACCENTS.ember, p = POSITIVES[cfg.positive] || POSITIVES.green;
  [["--accent", a[1]], ["--accent-btn", a[2]], ["--accent-text", a[3]], ["--accent-rgb", a[4]], ["--pos", p[1]], ["--pos-bg", p[2]], ["--pos-border", p[3]]]
    .forEach(([k, v]) => st.setProperty(k, v));
  document.documentElement.classList.toggle("glow", cfg.glow === true);
  document.documentElement.classList.toggle("no-bars", cfg.bars === false);
}
const accentColor = () => getComputedStyle(document.documentElement).getPropertyValue("--accent").trim();

// ================================================================ state, sidebar, routing
const state = {
  view: "plan", month: todayMonth(), plan: null, cats: null, accounts: [], settings: {},
  filter: "all", selected: new Set(), tx: { filter: "all", q: "", range: "month", sel: new Set() }, span: "year",
};

async function loadCats() { state.cats = await api("/api/categories"); }
async function loadAccounts() { state.accounts = await api("/api/accounts"); renderSide(); }

function renderSide() {
  const side = $("#side");
  const collapsed = store.get("acctCollapsed", {});
  const nav = (v, label, ic, href = "#" + v) => h("a", { class: "nav" + (state.view === v && !(v === "tx" && state.tx.filter.startsWith("acct:")) ? " on" : ""), href }, icon(ic), label);
  const groups = [["Cash", state.accounts.filter((a) => a.type !== "credit")], ["Credit", state.accounts.filter((a) => a.type === "credit")]];
  side.replaceChildren(...[
    h("div", { class: "brand" }, h("img", { src: "/static/icon.svg", width: 26, height: 26, alt: "" }),
      h("div", {}, h("div", { style: "font-weight:600;font-size:14px" }, "BurnRate"), h("div", { class: "small muted" }, monthName(todayMonth(), "long")))),
    nav("plan", "Plan", "plan"), nav("reports", "Reports", "reports"),
    h("a", { class: "nav" + (state.view === "tx" && state.tx.filter === "all" ? " on" : ""), href: "#tx", onclick: () => { state.tx.filter = "all"; } }, icon("tx"), "All transactions"),
    h("div", { style: "height:14px" }),
    groups.filter(([, list]) => list.length).map(([name, list]) => {
      const total = list.reduce((a, x) => a + (x.balance || 0), 0);
      return [
        h("button", { class: "agroup", "aria-expanded": String(!collapsed[name]), onclick: () => { collapsed[name] = !collapsed[name]; store.set("acctCollapsed", collapsed); renderSide(); } },
          h("span", {}, (collapsed[name] ? "▸ " : "▾ ") + name), h("span", { class: total < 0 ? "over" : "" }, money(total))),
        collapsed[name] ? null : list.map((a) => h("a", { class: "acc" + (state.view === "tx" && state.tx.filter === "acct:" + a.id ? " on" : ""), href: "#tx",
          onclick: () => { state.tx.filter = "acct:" + a.id; } },
          h("span", {}, a.last_four ? `${a.name} ··${a.last_four}` : a.name), h("span", { class: a.balance < 0 ? "over" : "" }, money(a.balance)))),
      ];
    }),
    h("a", { class: "nav", style: "color:var(--accent-text);margin-top:6px", href: "#settings" }, "+ Add account"),
    h("div", { style: "flex:1" }),
    nav("settings", "Accounts & settings", "gear")].flat(Infinity).filter(Boolean));
}

function route() {
  state.view = (location.hash.slice(1) || "plan").split("?")[0];
  if (state.view === "review") { state.view = "tx"; state.tx.filter = "review"; history.replaceState(null, "", "#tx"); }
  document.querySelectorAll("#tabs a").forEach((a) => a.classList.toggle("on", a.dataset.v === state.view));
  closeSheet();
  renderSide();
  const v = $("#view"); v.classList.remove("enter"); void v.offsetWidth; v.classList.add("enter");
  ({ plan: viewPlan, tx: viewTx, reports: viewReports, settings: viewSettings }[state.view] || viewPlan)();
}
window.addEventListener("hashchange", route);
// refresh when you come back to the app (keeps phone + laptop in step)
document.addEventListener("visibilitychange", () => { if (!document.hidden && !$("#sheet").classList.contains("show")) route(); });

// ================================================================ sheets
let sheetTimer;
function openSheet(...content) {
  const sh = $("#sheet");
  clearTimeout(sheetTimer);
  const wasOpen = sh.classList.contains("show");
  sh.replaceChildren(h("div", { class: "sheetp", onclick: (e) => e.stopPropagation() }, h("div", { class: "handle" }), content));
  sh.onclick = closeSheet;
  sh.classList.remove("hidden");
  if (!wasOpen) { void sh.offsetWidth; sh.classList.add("show"); } else sh.querySelector(".sheetp").classList.add("swap");
}
function closeSheet() {
  const sh = $("#sheet");
  if (!sh.classList.contains("show")) return sh.classList.add("hidden");
  sh.classList.remove("show");
  sheetTimer = setTimeout(() => sh.classList.add("hidden"), 300);
}
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeSheet();
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && state.view === "plan" && !/INPUT|TEXTAREA/.test(document.activeElement.tagName)) {
    e.preventDefault(); (e.shiftKey ? redo : undo)();
  }
});
const sheetHead = (title, sub) => h("div", { style: "display:flex;justify-content:space-between;align-items:center;gap:10px" },
  h("div", { style: "min-width:0" }, h("h2", { style: "font-size:17px" }, title), sub ? h("div", { class: "small muted" }, sub) : null),
  h("button", { class: "ib", "aria-label": "Close", onclick: closeSheet }, icon("close")));

// ================================================================ plan
const FILTERS = [["all", "All"], ["underfunded", "Underfunded"], ["overfunded", "Overfunded"], ["available", "Money available"], ["snoozed", "Snoozed"]];
const matchesFilter = (c) => ({ all: true, underfunded: c.needed > 0, overfunded: c.overfunded, available: c.available > 0, snoozed: c.snoozed }[state.filter]);
const allCats = () => state.plan.groups.flatMap((g) => g.categories);
const findCat = (id) => allCats().find((c) => c.id === id);

async function refreshPlan() { state.plan = await api(`/api/plan?month=${state.month}`); }
const undo = run(async () => { const r = await api("/api/undo", "POST"); if (r.changed) { await refreshPlan(); drawPlan(); toast("Undone."); } });
const redo = run(async () => { const r = await api("/api/redo", "POST"); if (r.changed) { await refreshPlan(); drawPlan(); toast("Redone."); } });

const viewPlan = run(async () => { if (!state.cats) await loadCats(); await refreshPlan(); drawPlan(); });
function switchMonth(n) {
  state.month = addMonths(state.month, n);
  $(".ptable")?.classList.add("loading");
  state.anim = "swap"; viewPlan();
}

function drawPlan() {
  const p = state.plan, sel = state.selected;
  for (const id of [...sel]) if (!findCat(id)) sel.delete(id);
  const rtaCls = p.ready_to_assign < -0.004 ? " neg" : Math.abs(p.ready_to_assign) < 0.005 ? " zero" : "";
  const top = h("div", { class: "bar-top" },
    h("div", { style: "display:flex;align-items:center;gap:2px" },
      h("button", { class: "ib", "aria-label": "Previous month", onclick: () => switchMonth(-1) }, icon("left")),
      h("h1", { style: "min-width:92px;text-align:center" }, monthName(state.month)),
      h("button", { class: "ib", "aria-label": "Next month", onclick: () => switchMonth(1) }, icon("right")),
      p.age_of_money != null ? h("span", { class: "small muted", style: "margin-left:10px", title: "Age of Money: how many days your dollars sat before you spent them, over your last 10 outflows" },
        "Age of Money ", h("b", { style: "color:var(--text)" }, `${p.age_of_money} day${p.age_of_money === 1 ? "" : "s"}`)) : null),
    h("div", { style: "flex:1;display:flex;justify-content:center;min-width:0" },
      h("div", { class: "rta" + rtaCls },
        h("div", {}, h("div", { class: "v" }, money(p.ready_to_assign)), h("div", { class: "l" }, p.ready_to_assign < -0.004 ? "Assigned more than you have" : "Ready to Assign")),
        h("button", { class: "btn primary", onclick: () => isDesk() ? autoAssign("underfunded") : summarySheet() }, "Assign"))),
    h("div", { style: "display:flex;gap:2px" },
      h("button", { class: "ib", "aria-label": "Undo", title: "Undo (Ctrl+Z)", disabled: !p.can_undo, onclick: undo }, icon("undo")),
      h("button", { class: "ib desk-only", "aria-label": "Redo", title: "Redo (Ctrl+Shift+Z)", disabled: !p.can_redo, onclick: redo }, icon("redo")),
      h("button", { class: "ib", "aria-label": "Upcoming bills", title: "Upcoming bills", onclick: scheduledSheet }, icon("cal")),
      h("button", { class: "ib desk-only", "aria-label": "Recent moves", title: "Recent moves", onclick: movesSheet }, icon("clock")),
      h("button", { class: "ib phone-only", "aria-label": "Month summary and auto-assign", onclick: summarySheet }, icon("menu"))));

  const filters = h("div", { style: "display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;padding:10px 20px" },
    h("div", { class: "tabsrow" }, FILTERS.map(([k, l]) => {
      const n = k === "all" ? 0 : allCats().filter((c) => !c.hidden && ({ underfunded: c.needed > 0, overfunded: c.overfunded, available: c.available > 0, snoozed: c.snoozed }[k])).length;
      return h("button", { class: "tabb" + (state.filter === k ? " on" : ""), onclick: () => { state.filter = k; state.anim = "swap"; drawPlan(); } }, l + (n && k !== "available" ? ` · ${n}` : ""));
    })),
    h("div", { style: "display:flex;gap:4px" },
      p.uncategorized ? h("a", { class: "btn alert", href: "#review" }, `${p.uncategorized} to review`) : null,
      h("button", { class: "tabb desk-only", style: "color:var(--text2)", onclick: addGroupSheet }, "+ Group"),
      h("button", { class: "tabb desk-only", style: "color:var(--text2)", onclick: run(async () => {
        const any = p.groups.some((g) => !g.collapsed); await api("/api/groups/collapse", "POST", { collapsed: any }); await refreshPlan(); drawPlan();
      }) }, p.groups.some((g) => !g.collapsed) ? "Collapse all" : "Expand all")));

  const visible = allCats().filter((c) => !c.hidden && matchesFilter(c));
  const allChecked = visible.length > 0 && visible.every((c) => sel.has(c.id));
  const table = h("div", { class: "ptable" },
    h("div", { class: "trow head" },
      h("span", { class: "ck" }, h("input", { type: "checkbox", class: "cb", checked: allChecked, "aria-label": "Select all", onchange: (e) => { visible.forEach((c) => e.target.checked ? sel.add(c.id) : sel.delete(c.id)); drawPlan(); } })),
      h("span", {}, "Category"), h("span", { class: "c2" }, "Assigned"), h("span", { class: "c3" }, "Activity"), h("span", { class: "c4" }, "Available")),
    p.groups.map((g) => {
      const cats = g.categories.filter((c) => !c.hidden && matchesFilter(c));
      if (!cats.length && (state.filter !== "all" || g.hidden)) return null;
      const open = !g.collapsed || state.filter !== "all";
      const gChecked = cats.length > 0 && cats.every((c) => sel.has(c.id));
      return [
        h("div", { class: "trow grp" },
          h("span", { class: "ck" }, h("input", { type: "checkbox", class: "cb", checked: gChecked, "aria-label": `Select ${g.name}`, onclick: (e) => e.stopPropagation(),
            onchange: (e) => { cats.forEach((c) => e.target.checked ? sel.add(c.id) : sel.delete(c.id)); drawPlan(); } })),
          h("span", { style: "display:flex;align-items:center;gap:8px;min-width:0" },
            h("button", { class: "chev" + (open ? "" : " closed"), "aria-expanded": String(open), "aria-label": `${open ? "Collapse" : "Expand"} ${g.name}`,
              onclick: run(async (e) => {
                e.currentTarget.classList.toggle("closed");
                if (open) { document.querySelectorAll(`.trow[data-g="${g.id}"]`).forEach((r) => r.classList.add("vanish")); await new Promise((r) => setTimeout(r, 140)); }
                else state.justOpened = g.id;
                g.collapsed = open; drawPlan();
                api(`/api/groups/${g.id}`, "PATCH", { collapsed: open }).catch((err) => toast(err.message));
              }) }, icon("down"), g.name),
            g.system ? null : h("button", { class: "tabb", style: "height:24px;padding:0 6px", "aria-label": `Edit ${g.name}`, onclick: () => groupSheet(g) }, "Edit")),
          h("span", { class: "c2" }, money(g.assigned)), h("span", { class: "c3" }, money(g.activity)), h("span", { class: "c4" }, money(g.available))),
        open ? cats.map((c, i) => planRow(c, g.id, i)) : null,
      ];
    }),
    hiddenSection(),
    h("div", { class: "phone-only", style: "padding:16px" }, h("button", { class: "btn wide", onclick: addGroupSheet }, "+ Add category group")));

  if (state.anim === "swap") table.classList.add("swap");
  const panelKey = [...sel].sort().join(",") + "|" + state.month;
  const panel = h("aside", { class: "panel" + (state.panelKey !== undefined && state.panelKey !== panelKey ? " swap" : ""), "aria-label": "Details" }, panelContent());
  state.panelKey = panelKey;
  const view = $("#view");
  const scroll = window.scrollY;
  view.replaceChildren(h("div", { class: "plan" },
    h("div", { class: "main" }, top, filters, h("div", { style: "overflow-x:auto" }, table)), panel),
    h("button", { class: "fab", "aria-label": "Add transaction", onclick: addTxSheet }, "+"));
  window.scrollTo(0, scroll);
  // settle animations: bars slide to their new width, Ready to Assign counts to its new value
  requestAnimationFrame(() => requestAnimationFrame(() => view.querySelectorAll("[data-w]").forEach((el) => { el.style.width = el.dataset.w; })));
  tweenNumber(view.querySelector(".rta .v"), state.prevRta, p.ready_to_assign);
  state.prevRta = p.ready_to_assign; state.prev = state.next; state.next = {}; state.anim = null; state.justOpened = null;
}

function tweenNumber(el, from, to) {
  if (!el || from == null || Math.abs(from - to) < 0.005 || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const t0 = performance.now(), dur = 380;
  const step = (now) => {
    const k = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - k, 3);
    el.textContent = money(from + (to - from) * e);
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function hiddenSection() {
  const hidden = state.plan.groups.flatMap((g) => g.categories.filter((c) => c.hidden && c.kind === "budget"));
  if (!hidden.length || state.filter !== "all") return null;
  const open = !!state.showHidden;
  return [
    h("div", { class: "trow grp" }, h("span", { class: "ck" }),
      h("span", {}, h("button", { class: "chev" + (open ? "" : " closed"), "aria-expanded": String(open), onclick: () => { state.showHidden = !open; drawPlan(); } }, icon("down"), `Hidden (${hidden.length})`)),
      h("span", { class: "c2" }), h("span", { class: "c3" }), h("span", { class: "c4" }, money(hidden.reduce((a, c) => a + c.available, 0)))),
    open ? hidden.map((c, i) => h("div", { class: "trow appear", style: `opacity:.7;--i:${i}` }, h("span", { class: "ck" }),
      h("div", { class: "namecell" }, h("div", { class: "nm" }, c.name)), h("span", { class: "c2" }), h("span", { class: "c3" }),
      h("span", { class: "c4" }, h("button", { class: "btn", onclick: run(async (e) => { e.stopPropagation(); await api(`/api/categories/${c.id}`, "PATCH", { hidden: false }); await refreshPlan(); drawPlan(); toast(`${c.name} is back.`); }) }, "Unhide")))) : null,
  ];
}

function planRow(c, gid, idx = 0) {
  const sel = state.selected.has(c.id), t = c.target;
  let sub = null;
  if (c.status === "over") sub = h("div", { class: "sub over" }, "Overspent. Cover it from another category.");
  else if (c.status === "credit") sub = h("div", { class: "sub warn" }, "Overspent on credit. Adds to your card balance.");
  else if (c.needed > 0) sub = h("div", { class: "sub warn" }, `${money(c.needed)} more needed`);
  else if (c.upcoming_short > 0) sub = h("div", { class: "sub warn" }, `${money(c.upcoming)} due this month, ${money(c.upcoming_short)} short`);
  else if (c.reserve) sub = h("div", { class: "sub muted" }, "🐷 Piggy bank" + (c.release_mode === "avg_spent" ? " · pays your average spending" : c.release_amount ? ` · pays ${money(c.release_amount)}/mo` : ""));
  else if (c.snoozed) sub = h("div", { class: "sub muted" }, "Target snoozed this month");
  else if (t && t.type === "by_date") sub = h("div", { class: "sub muted" }, `${money(c.available)} of ${money(t.amount)} by ${monthName(t.date.slice(0, 7))}`);
  const barColor = c.status === "over" ? "var(--over)" : c.needed > 0 || c.status === "credit" ? "var(--warn)" : "var(--pos)";
  const prev = state.prev?.[c.id];
  const slide = (w, was) => ({ style: `width:${was ?? w}%`, "data-w": w + "%" });
  const pw = Math.round(c.progress * 100);
  const bar = t ? h("div", { class: "prog" }, h("div", { ...slide(pw, prev?.pw), style: `width:${prev?.pw ?? pw}%;background:${barColor}` })) : null;
  const amt = h("input", { class: "amt", value: c.assigned.toFixed(2), inputmode: "decimal", "aria-label": `${c.name} assigned`,
    onclick: (e) => e.stopPropagation(), onfocus: (e) => e.target.select(), onkeydown: (e) => { if (e.key === "Enter") e.target.blur(); if (e.key === "Escape") { e.target.value = c.assigned.toFixed(2); e.target.blur(); } },
    onchange: run(async (e) => { state.plan = await api(`/api/plan/${state.month}/${c.id}`, "PUT", { amount: evalMoney(e.target.value, c.assigned) }); drawPlan(); }) });
  // phone: full-width bar + plain-language status under each category
  const spent = Math.max(0, -c.activity), pool = spent + Math.max(0, c.available);
  let cap, capCls = "muted";
  if (c.kind === "ccpay") cap = c.available > 0 ? "Set aside for your next payment" : "Nothing set aside yet";
  else if (c.reserve) cap = c.release_mode === "avg_spent" ? "Piggy bank · pays out your average spending monthly" : `Piggy bank · pays out ${money(c.release_amount || 0)} monthly`;
  else if (c.status === "over") { cap = `Overspent by ${money(-c.available)}`; capCls = "over"; }
  else if (c.status === "credit") { cap = `Overspent on credit by ${money(-c.available)}`; capCls = "warn"; }
  else if (c.needed > 0) { cap = `${money(c.needed)} more needed` + (spent ? ` · spent ${money(spent)}` : ""); capCls = "warn"; }
  else if (c.upcoming_short > 0) { cap = `${money(c.upcoming_short)} short for upcoming bills`; capCls = "warn"; }
  else if (c.snoozed) cap = "Target snoozed this month";
  else if (t && t.type === "by_date") cap = `${money(c.available)} of ${money(t.amount)} · by ${monthName(t.date.slice(0, 7))}`;
  else if (c.available > 0) cap = (t ? "Funded" : "Available") + (spent ? ` · spent ${money(spent)} of ${money(pool)}` : "");
  else cap = spent ? `All spent · ${money(spent)}` : "Nothing assigned";
  const fill = c.status === "over" ? "var(--over)" : c.status === "credit" || c.needed > 0 ? "var(--warn)" : c.available > 0 || spent > 0 ? "var(--pos)" : "transparent";
  const spentPct = c.available > 0 && pool ? Math.round(spent / pool * 100) : Math.abs(c.available) < 0.005 && spent > 0 ? 100 : 0;
  const meta = h("div", { class: "pmeta phone-only" },
    h("div", { class: "pbar", style: `background:${fill === "transparent" ? "#26231F" : fill}` }, h("div", slide(spentPct, prev?.sp))),
    h("div", { class: "pcap " + capCls }, cap));
  const changed = prev && Math.abs(prev.av - c.available) > 0.004;
  (state.next ||= {})[c.id] = { pw, sp: spentPct, av: c.available };
  const appear = state.justOpened === gid;
  return h("div", { class: "trow" + (sel ? " sel" : "") + (appear ? " appear" : ""), "data-g": gid, style: appear ? `--i:${idx}` : null, onclick: (e) => {
      if (!isDesk()) return categorySheet(c.id);
      if (e.shiftKey || e.ctrlKey || e.metaKey) { sel.has(c.id) ? state.selected.delete(c.id) : state.selected.add(c.id); }
      else { const only = state.selected.size === 1 && sel; state.selected.clear(); if (!only) state.selected.add(c.id); }
      drawPlan();
    } },
    h("span", { class: "ck" }, h("input", { type: "checkbox", class: "cb", checked: sel, "aria-label": `Select ${c.name}`, onclick: (e) => e.stopPropagation(),
      onchange: (e) => { e.target.checked ? state.selected.add(c.id) : state.selected.delete(c.id); drawPlan(); } })),
    h("div", { class: "namecell", style: "min-width:0;padding-right:16px" }, h("div", { class: "nm" }, c.name), sub, bar),
    amt, h("span", { class: "c3" }, money(c.activity)),
    h("span", { class: "c4" }, h("span", { class: `pill ${c.status}` + (changed ? " bump" : "") }, money(c.available))), meta);
}
// "150+25", "300/2" or "+10" (adds to the current amount) in the assigned box. A tiny parser: no eval.
function evalMoney(text, current) {
  const t = String(text).replace(/[$,\s]/g, "");
  if (!t) return 0;
  if (/^[+*/]/.test(t)) return calc(current + t);
  return calc(t);
}
function calc(expr) {
  const toks = expr.match(/\d*\.?\d+|[+\-*/()]/g) || [];
  let i = 0;
  const num = () => { const t = toks[i++]; if (t === "(") { const v = add(); i++; return v; } if (t === "-") return -num(); return parseFloat(t) || 0; };
  const mul = () => { let v = num(); while (toks[i] === "*" || toks[i] === "/") { const op = toks[i++], r = num(); v = op === "*" ? v * r : r ? v / r : v; } return v; };
  const add = () => { let v = mul(); while (toks[i] === "+" || toks[i] === "-") { const op = toks[i++], r = mul(); v = op === "+" ? v + r : v - r; } return v; };
  const v = add();
  return Math.round(v * 100) / 100;
}

// ---------- right panel / sheets content
function panelContent() {
  const sel = [...state.selected];
  if (sel.length === 1) return inspector(findCat(sel[0]));
  return summaryContent(sel);
}

function summaryContent(sel = []) {
  const p = state.plan, sm = p.summary;
  const ids = sel.length ? sel : null;
  const pick = (k) => ids ? ids.map(findCat).filter(Boolean).reduce((a, c) => a + (k === "underfunded" ? c.needed : k === "reset_available" ? Math.max(0, c.available) : k === "reset_assigned" ? c.assigned : c.auto[k]), 0) : p.auto_totals[k];
  const AUTO = [["underfunded", "Underfunded"], ["assigned_last", "Assigned last month"], ["spent_last", "Spent last month"], ["avg_assigned", "Average assigned"],
    ["avg_spent", "Average spent"], ["reset_available", "Reset available amounts"], ["reset_assigned", "Reset assigned amounts"]];
  const note = h("textarea", { class: "field", placeholder: `A note for ${monthName(state.month, "mon")}…`, value: p.note, "aria-label": "Month note",
    onchange: run(async (e) => { await api(`/api/notes/${state.month}`, "PUT", { note: e.target.value }); p.note = e.target.value; }) });
  return [
    h("div", { style: "display:flex;justify-content:space-between;align-items:baseline" }, h("h2", {}, sel.length ? `${sel.length} selected` : `${monthName(state.month, "mon")} summary`),
      sel.length ? h("button", { class: "tabb", onclick: () => { state.selected.clear(); drawPlan(); } }, "Clear") : null),
    sel.length ? null : h("div", { class: "box" },
      h("div", { class: "line" }, h("span", {}, `Left over from ${monthName(addMonths(state.month, -1), "mon")}`), h("span", {}, money(sm.left_over))),
      sm.starting ? h("div", { class: "line" }, h("span", {}, "Starting balance"), h("span", {}, money(sm.starting))) : null,
      h("div", { class: "line" }, h("span", {}, "Income this month"), h("span", {}, money(sm.income))),
      h("div", { class: "line" }, h("span", {}, "Assigned this month"), h("span", {}, money(-sm.assigned))),
      sm.assigned_future ? h("div", { class: "line" }, h("span", {}, "Assigned in future months"), h("span", {}, money(-sm.assigned_future))) : null,
      sm.overspent_last ? h("div", { class: "line" }, h("span", {}, `Overspent in ${monthName(addMonths(state.month, -1), "mon")}`), h("span", { class: "over" }, money(-sm.overspent_last))) : null,
      h("div", { class: "line", style: "border-top:1px solid var(--line);border-radius:0;font-weight:600;color:var(--pos)" }, h("span", {}, "Ready to Assign"), h("span", {}, money(p.ready_to_assign)))),
    sel.length || !p.friends_owe ? null : h("div", { class: "box" }, h("button", { class: "line", onclick: iousSheet }, h("span", {}, "Friends owe you"), h("b", {}, money(p.friends_owe) + " →"))),
    sel.length ? null : runwayCard(p),
    h("div", {}, h("div", { class: "sec" }, "Auto-assign" + (sel.length ? " to selected" : "")),
      h("div", { class: "box" }, AUTO.map(([k, l]) => h("button", { class: "line", onclick: () => autoAssign(k, ids) }, h("span", {}, l), h("b", {}, k.startsWith("reset") ? "" : money(pick(k))))))),
    sel.length ? null : h("div", {}, h("label", { class: "lbl" }, "Notes"), note),
  ];
}
const autoAssign = run(async (mode, ids = null) => {
  state.plan = await api(`/api/plan/${state.month}/auto-assign`, "POST", { mode, ids });
  closeSheet(); drawPlan(); toast("Done.", "Undo", undo);
});
// ---------------------------------------------------------------- friends owe me
function owedSheet(t) {
  const total = -t.amount, rows = h("div", {});
  const left = h("div", { class: "sub" });
  const update = () => { const owed = [...rows.querySelectorAll(".num")].reduce((a, i) => a + (parseMoney(i.value) || 0), 0);
    left.textContent = owed > total + 0.005 ? `That's more than the ${money(total)} charge.` : `Your share: ${money(total - owed)}`; };
  const addRow = (amt = "") => { rows.append(h("div", { class: "row2" }, h("input", { class: "field", placeholder: "Who (e.g. Sam)" }),
    h("input", { class: "field num", inputmode: "decimal", placeholder: "Amount", value: amt, oninput: update }))); update(); };
  const even = (n) => () => { rows.replaceChildren(); for (let i = 0; i < n - 1; i++) addRow((total / n).toFixed(2)); };
  addRow();
  openSheet(sheetHead(`Friends owe me: ${payeeOf(t)}`, `${shortDate(t.date)} · ${money(t.amount)}. Their share stays out of your spending and out of Ready to Assign until they pay you back.`),
    h("div", { class: "row2" }, h("button", { class: "btn", onclick: even(2) }, "Split with 1 friend"), h("button", { class: "btn", onclick: even(3) }, "Split 3 ways")),
    rows, left, h("button", { class: "btn wide", onclick: () => addRow() }, "Add another person"),
    h("button", { class: "btn primary wide", onclick: run(async () => {
      const owed = [...rows.children].map((r) => ({ person: r.querySelector("input").value.trim(), amount: parseMoney(r.querySelector(".num").value) })).filter((x) => x.person && x.amount > 0);
      if (!owed.length) return toast("Add who owes you and how much.");
      await api(`/api/transactions/${encodeURIComponent(t.id)}/owed`, "POST", { owed });
      closeSheet(); viewTx(true); toast(`Tracking ${money(owed.reduce((a, x) => a + x.amount, 0))} owed to you.`);
    }) }, "Save"));
}
const iousSheet = run(async () => {
  const d = await api("/api/ious");
  const picked = new Set();
  const deposit = h("select", { class: "field" }, h("option", { value: "" }, "Paid in cash, or not in BurnRate"),
    d.candidates.map((c) => h("option", { value: c.id }, `${shortDate(c.date)} · ${c.payee_name || titleCase(c.merchant)} · +${money(c.amount)}`)));
  const sumLbl = h("b", {}, "");
  const upd = () => { sumLbl.textContent = picked.size ? `Selected ${money(d.open.filter((i) => picked.has(i.id)).reduce((a, i) => a + i.amount, 0))}` : ""; };
  const refresh = async () => { if (state.view === "plan") { await refreshPlan(); drawPlan(); } iousSheet(); };
  openSheet(sheetHead("Friends owe me", d.total ? `${money(d.total)} outstanding` : "Nobody owes you anything right now"),
    Object.keys(d.people).length ? h("div", { class: "box" }, Object.entries(d.people).map(([who, amt]) => h("div", { class: "line" }, h("span", {}, who), h("b", {}, money(amt))))) : null,
    d.open.length ? h("label", { class: "lbl", style: "margin-top:10px" }, "Tick what was paid back") : h("p", { class: "muted" }, "Open a charge and tap \"Friends owe me for this…\" to start tracking."),
    d.open.map((i) => h("div", { class: "li" },
      h("label", { style: "display:flex;gap:10px;align-items:center;flex:1;min-width:0" },
        h("input", { type: "checkbox", class: "cb", onchange: (e) => { e.target.checked ? picked.add(i.id) : picked.delete(i.id); upd(); } }),
        h("span", {}, `${i.person} · ${money(i.amount)}`, h("div", { class: "muted", style: "font-size:12px" }, `${i.payee_name || titleCase(i.merchant || "")} · ${i.date ? shortDate(i.date) : ""}`))),
      h("button", { class: "tabb", title: "They don't owe you after all", onclick: run(async () => {
        if (!confirm(`Forget that ${i.person} owes ${money(i.amount)}? It becomes your own spending.`)) return;
        await api(`/api/ious/${i.id}`, "DELETE"); await refresh(); }) }, "Forget"))),
    d.open.length ? [h("label", { class: "lbl", style: "margin-top:10px" }, "Paid back with"), deposit, sumLbl,
      h("button", { class: "btn primary wide", onclick: run(async () => {
        if (!picked.size) return toast("Tick what was paid back.");
        await api("/api/ious/settle", "POST", { ids: [...picked], tx_id: deposit.value || null });
        toast("Marked paid back."); await refresh();
      }) }, "Mark paid back")] : null,
    d.settled.length ? [h("label", { class: "lbl", style: "margin-top:10px" }, "Paid back recently"),
      d.settled.map((i) => h("div", { class: "line muted" }, h("span", {}, `${i.person} · ${i.payee_name || titleCase(i.merchant || "")}`), h("span", {}, money(i.amount))))] : null);
});

// ---------------------------------------------------------------- piggy bank + runway
const piggyCats = () => allCats().filter((c) => c.reserve);
function runwayCard(p) {
  const piggies = piggyCats();
  if (!piggies.length) return h("div", {}, h("div", { class: "sec" }, "Piggy bank"),
    h("div", { class: "box" }, h("p", { class: "muted", style: "padding:10px 12px;margin:0" }, "Hold savings back and pay yourself a monthly allowance from it."),
      h("button", { class: "line", onclick: piggySetupSheet }, h("span", {}, "Set up a piggy bank"), h("b", {}, "→"))));
  const r = p.runway || {}, pig = piggies[0];
  const left = r.months == null ? "No spending yet to measure" : `Lasts ${r.months} month${r.months === 1 ? "" : "s"}, until ${monthName(r.until)}`;
  return h("div", {}, h("div", { class: "sec" }, pig.name),
    h("div", { class: "box" },
      h("div", { class: "line" }, h("span", {}, "In the piggy bank"), h("b", {}, money(r.balance || 0))),
      h("div", { class: "line" }, h("span", {}, pig.release_mode === "avg_spent" ? "Allowance (your average spending)" : "Monthly allowance"), h("span", {}, money(r.burn || 0))),
      h("div", { class: "line" }, h("span", {}, left), h("span", {}, "")),
      h("button", { class: "line", onclick: () => piggyEditSheet(pig) }, h("span", {}, "Change allowance"), h("b", {}, "→")),
      p.ready_to_assign > 0.004 ? h("button", { class: "line", onclick: run(async () => {
        state.plan = await api(`/api/plan/${state.month}/move`, "POST", { from_id: null, to_id: pig.id, amount: p.ready_to_assign });
        drawPlan(); closeSheet(); toast(`Added ${money(p.ready_to_assign)} to ${pig.name}.`, "Undo", undo);
      }) }, h("span", {}, "Put Ready to Assign in the piggy bank"), h("b", {}, money(p.ready_to_assign))) : null,
      state.month === todayMonth() ? h("button", { class: "line", onclick: run(async () => {
        state.plan = await api(`/api/piggy/${pig.id}/skip`, "POST"); drawPlan(); closeSheet(); toast("This month's allowance went back in the piggy bank.");
      }) }, h("span", {}, "Skip this month's allowance"), h("b", {}, "")) : null));
}
function piggySetupSheet() {
  const p = state.plan;
  const name = h("input", { class: "field", value: "Internship Piggy Bank", "aria-label": "Name" });
  const candidates = p.groups.flatMap((g) => g.categories).filter((c) => c.kind === "budget" && !c.reserve && c.available > 0).sort((a, b) => b.available - a.available);
  const from = h("select", { class: "field", "aria-label": "Piggy bank category" }, h("option", { value: "" }, "A new category"),
    candidates.map((c, i) => h("option", { value: c.id, selected: i === 0 && c.available >= 1000 }, `${c.name} (${money(c.available)})`)));
  const amt = h("input", { class: "field num", inputmode: "decimal", placeholder: "How much to put in", value: p.ready_to_assign > 0 ? p.ready_to_assign.toFixed(2) : "" });
  const amtLbl = h("label", { class: "lbl" }, "Starting amount (from Ready to Assign)");
  const syncFrom = () => { const existing = !!from.value; amtLbl.textContent = existing ? "Add from Ready to Assign (optional)" : "Starting amount (from Ready to Assign)"; if (existing) amt.value = ""; };
  from.onchange = syncFrom; syncFrom();
  const mode = h("select", { class: "field" }, h("option", { value: "fixed" }, "Pay me a set amount each month"), h("option", { value: "avg_spent" }, "Pay me what I usually spend"));
  const rel = h("input", { class: "field num", inputmode: "decimal", placeholder: "Monthly allowance", value: p.auto_totals.avg_spent ? Math.round(p.auto_totals.avg_spent) : "" });
  mode.onchange = () => rel.classList.toggle("hidden", mode.value !== "fixed");
  openSheet(sheetHead("Set up a piggy bank", "Money here stays out of Ready to Assign. On the 1st of each month your allowance moves into Ready to Assign."),
    h("label", { class: "lbl" }, "Use"), from, h("label", { class: "lbl" }, "Name"), name, amtLbl, amt,
    h("label", { class: "lbl" }, "Allowance"), mode, rel,
    h("button", { class: "btn primary wide", onclick: run(async () => {
      state.plan = await api("/api/piggy", "POST", { name: name.value.trim() || "Internship Piggy Bank", amount: Math.max(0, parseMoney(amt.value)),
        release_amount: mode.value === "fixed" ? Math.max(0, parseMoney(rel.value)) : null, release_mode: mode.value, category_id: from.value ? Number(from.value) : null });
      await loadCats(); closeSheet(); drawPlan(); toast("Piggy bank ready. This month is already funded; your first allowance arrives next month.");
    }) }, "Create piggy bank"));
}
function piggyEditSheet(pig) {
  const mode = h("select", { class: "field" }, h("option", { value: "fixed", selected: pig.release_mode !== "avg_spent" }, "Pay me a set amount each month"),
    h("option", { value: "avg_spent", selected: pig.release_mode === "avg_spent" }, "Pay me what I usually spend"));
  const rel = h("input", { class: "field num", inputmode: "decimal", placeholder: "Monthly allowance", value: pig.release_amount ?? "" });
  const sync = () => rel.classList.toggle("hidden", mode.value !== "fixed"); mode.onchange = sync; sync();
  openSheet(sheetHead(`${pig.name} allowance`, "Takes effect from next month's release."), mode, rel,
    h("button", { class: "btn primary wide", onclick: run(async () => {
      await api(`/api/piggy/${pig.id}`, "PUT", { release_amount: mode.value === "fixed" ? Math.max(0, parseMoney(rel.value)) : null, release_mode: mode.value });
      await loadCats(); await refreshPlan(); closeSheet(); drawPlan(); toast("Allowance saved.");
    }) }, "Save"));
}

function summarySheet() { openSheet(sheetHead(`${monthName(state.month, "long")}`), summaryContent()); }
const movesSheet = run(async () => {
  const moves = await api("/api/moves");
  openSheet(sheetHead("Recent moves", "Assigning and moving money, newest first"),
    moves.length ? h("div", { class: "box" }, moves.map((m) => h("div", { class: "line", style: m.undone ? "opacity:.45" : "" },
      h("span", { style: "min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, `${m.label} · ${m.names || ""}`),
      h("span", {}, `${monthName(m.month, "mon")} ${m.delta >= 0 ? "+" : ""}${money(m.delta)}`)))) : h("p", { class: "muted" }, "Nothing yet."));
});

const FREQ = [["monthly", "Monthly"], ["weekly", "Weekly"], ["biweekly", "Every 2 weeks"], ["yearly", "Yearly"], ["once", "Once"]];
const scheduledSheet = run(async () => {
  if (!state.cats) await loadCats();
  const data = await api("/api/scheduled?days=45");
  const cats = state.cats.categories.filter((c) => (c.kind === "budget" && !c.hidden) || c.kind === "income");
  const payee = h("input", { class: "field", placeholder: "Payee, e.g. Rent" });
  const amt = h("input", { class: "field num", inputmode: "decimal", placeholder: "Amount" });
  const dir = h("select", { class: "field" }, h("option", { value: "-1" }, "Outflow"), h("option", { value: "1" }, "Inflow"));
  const cat = h("select", { class: "field" }, h("option", { value: "" }, "No category"), cats.map((c) => h("option", { value: c.id }, c.name)));
  const when = h("input", { class: "field", type: "date", value: new Date().toISOString().slice(0, 10) });
  const freq = h("select", { class: "field" }, FREQ.map(([v, l]) => h("option", { value: v }, l)));
  const add = run(async () => {
    const amount = Math.abs(parseMoney(amt.value)) * +dir.value;
    if (!payee.value.trim() || !amount) return toast("Add a payee and an amount.");
    await api("/api/scheduled", "POST", { payee: payee.value.trim(), amount, category_id: cat.value ? +cat.value : null, next_date: when.value, frequency: freq.value });
    toast("Scheduled."); scheduledSheet(); if (state.view === "plan") { await refreshPlan(); drawPlan(); }
  });
  const del = (id) => run(async () => { await api(`/api/scheduled/${id}`, "DELETE"); scheduledSheet(); if (state.view === "plan") { await refreshPlan(); drawPlan(); } });
  const fl = Object.fromEntries(FREQ);
  openSheet(sheetHead("Upcoming bills", "Next 45 days. Forecasts only; your bank brings in the real charges."),
    data.upcoming.length ? h("div", { class: "box" }, data.upcoming.map((u) => h("div", { class: "line" },
      h("span", {}, `${shortDate(u.date)} · ${u.payee}` + (u.category ? ` · ${u.category}` : "")), h("span", {}, money(u.amount))))) : h("p", { class: "muted" }, "Nothing scheduled yet."),
    data.items.length ? h("label", { class: "lbl", style: "margin-top:10px" }, "Schedules") : null,
    data.items.map((s) => h("div", { class: "li" }, h("span", {}, `${s.payee} · ${money(s.amount)} · ${fl[s.frequency]} · next ${shortDate(s.next_date)}`),
      h("button", { class: "btn", onclick: del(s.id) }, "Remove"))),
    h("label", { class: "lbl", style: "margin-top:10px" }, "Add a schedule"),
    payee, h("div", { class: "row2" }, amt, dir), cat, h("div", { class: "row2" }, when, freq),
    h("button", { class: "btn primary wide", onclick: add }, "Add"));
});

function inspector(c) {
  if (!c) return [];
  const t = c.target || {}, id = c.id, others = allCats().filter((x) => x.id !== id && !x.hidden);
  const after = async (msg) => { await refreshPlan(); drawPlan(); if (!isDesk()) categorySheet(id); if (msg) toast(msg); };
  const quick = [["Underfunded", c.auto.underfunded], ["Assigned last month", c.auto.assigned_last], ["Spent last month", c.auto.spent_last],
    ["Average assigned", c.auto.avg_assigned], ["Average spent", c.auto.avg_spent]];
  const ttype = h("select", { class: "field" }, [["", "No target"], ["monthly", "Need this much every month"], ["weekly", "Need this much every week"], ["yearly", "Need this much every year"],
    ["by_date", "Save this much by a date"], ["balance", "Refill up to this balance"]]
    .map(([v, l]) => h("option", { value: v, selected: (t.type || "") === v }, l)));
  const tamt = h("input", { class: "field num", inputmode: "decimal", placeholder: "Amount", value: t.amount ?? "" });
  const tdate = h("input", { class: "field", type: "month", value: t.date && t.date.length > 1 ? t.date.slice(0, 7) : addMonths(state.month, 3) });
  const tday = h("select", { class: "field" }, ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    .map((d, i) => h("option", { value: i, selected: t.type === "weekly" && String(i) === t.date }, `Every ${d}`)));
  const dateWrap = h("div", {}, tdate, tday);
  const syncT = () => { dateWrap.classList.toggle("hidden", !["by_date", "yearly", "weekly"].includes(ttype.value));
    tdate.classList.toggle("hidden", ttype.value === "weekly"); tday.classList.toggle("hidden", ttype.value !== "weekly"); };
  ttype.onchange = syncT; syncT();
  const moveAmt = h("input", { class: "field num", inputmode: "decimal", placeholder: "Amount", value: c.available < 0 ? (-c.available).toFixed(2) : "" });
  const moveOther = h("select", { class: "field" }, h("option", { value: "" }, "Ready to Assign"), [...others].sort((a, b) => b.available - a.available).map((o, i) => h("option", { value: o.id, selected: c.available < 0 && i === 0 && o.available >= -c.available }, `${o.name} (${money(o.available)})`)));
  const move = (dir) => run(async () => {
    const amount = parseMoney(moveAmt.value), other = moveOther.value ? +moveOther.value : null;
    if (amount <= 0) return toast("Enter an amount.");
    await api(`/api/plan/${state.month}/move`, "POST", dir === "in" ? { from_id: other, to_id: id, amount } : { from_id: id, to_id: other, amount });
    await after("Moved.");
  });
  const deleteTo = h("select", { class: "field" }, others.filter((o) => o.kind === "budget").map((o) => h("option", { value: o.id }, o.name)));
  const budgetCat = c.kind === "budget";
  return [
    h("div", { style: "display:flex;gap:8px;align-items:center" },
      budgetCat ? h("input", { class: "title-input", value: c.name, "aria-label": "Category name",
        onchange: run(async (e) => { await api(`/api/categories/${id}`, "PATCH", { name: e.target.value.trim() }); await loadCats(); await after("Renamed."); }) })
        : h("h2", { style: "flex:1;font-size:17px" }, c.name),
      isDesk() ? h("button", { class: "ib", "aria-label": "Close details", onclick: () => { state.selected.clear(); drawPlan(); } }, icon("close")) : h("button", { class: "ib", "aria-label": "Close", onclick: closeSheet }, icon("close"))),
    h("div", { class: "stats" },
      h("div", { class: "stat" }, h("span", { class: "small muted" }, "Assigned"), h("b", {}, money(c.assigned))),
      h("div", { class: "stat" }, h("span", { class: "small muted" }, "Activity"), h("b", {}, money(c.activity))),
      h("div", { class: "stat", style: c.available < 0 ? "background:var(--over-bg)" : "" }, h("span", { class: "small muted" }, "Available"), h("b", { class: c.available < 0 ? "over" : "pos" }, money(c.available)))),
    isDesk() ? null : h("div", {}, h("label", { class: "lbl" }, "Assigned this month"), h("div", { class: "row2" },
      h("input", { class: "field num", inputmode: "decimal", value: c.assigned.toFixed(2), id: "assignIn" }),
      h("button", { class: "btn primary", style: "flex:0 0 auto;height:38px", onclick: run(async () => { await api(`/api/plan/${state.month}/${id}`, "PUT", { amount: evalMoney($("#assignIn").value, c.assigned) }); await after(); }) }, "Save"))),
    budgetCat ? h("div", {}, h("div", { class: "sec" }, "Quick assign"),
      h("div", { class: "box" }, quick.map(([l, v]) => h("button", { class: "line", onclick: run(async () => { await api(`/api/plan/${state.month}/${id}`, "PUT", { amount: v }); await after(); }) }, h("span", {}, l), h("b", {}, money(v)))))) : null,
    h("div", {}, h("div", { class: "sec" }, c.available < 0 ? "Cover overspending" : "Move money"),
      h("div", { class: "row2" }, moveAmt, moveOther),
      h("div", { class: "row2", style: "margin-top:8px" },
        h("button", { class: "btn" + (c.available < 0 ? " primary" : ""), onclick: move("in") }, c.available < 0 ? "Cover from" : "Move in"),
        h("button", { class: "btn", onclick: move("out") }, "Move out"))),
    budgetCat ? h("div", {}, h("div", { class: "sec" }, "Target"),
      h("div", { style: "display:flex;flex-direction:column;gap:8px" }, ttype, tamt, dateWrap,
        h("div", { class: "row2" },
          h("button", { class: "btn", onclick: run(async () => {
            await api(`/api/categories/${id}`, "PATCH", ttype.value ? { target_type: ttype.value, target_amount: parseMoney(tamt.value), target_date: ttype.value === "weekly" ? tday.value : ["by_date", "yearly"].includes(ttype.value) ? tdate.value + "-01" : null }
              : { target_type: null, target_amount: null, target_date: null });
            await after("Target saved.");
          }) }, "Save target"),
          t.type ? h("button", { class: "btn", onclick: run(async () => { await api(`/api/categories/${id}`, "PATCH", { snoozed: c.snoozed ? null : state.month }); await after(c.snoozed ? "Target back on." : "Snoozed for this month."); }) }, c.snoozed ? "Unsnooze" : "Snooze this month") : null))) : null,
    h("div", {}, h("label", { class: "lbl" }, "Note"), h("textarea", { class: "field", placeholder: "Anything to remember…", value: c.note,
      onchange: run(async (e) => { await api(`/api/categories/${id}`, "PATCH", { note: e.target.value }); }) })),
    h("div", {}, h("a", { href: "#tx", onclick: () => { state.tx.filter = "cat:" + id; state.tx.range = "month"; } }, "See this month's transactions →")),
    budgetCat ? h("div", {}, h("div", { class: "sec" }, "Hide or delete"),
      h("div", { class: "row2" },
        h("button", { class: "btn", onclick: run(async () => { await api(`/api/categories/${id}`, "PATCH", { hidden: true }); state.selected.delete(id); closeSheet(); await refreshPlan(); drawPlan();
          toast("Hidden.", "Undo", run(async () => { await api(`/api/categories/${id}`, "PATCH", { hidden: false }); await refreshPlan(); drawPlan(); })); }) }, "Hide"),
        h("button", { class: "btn danger", onclick: run(async () => {
          if (!deleteTo.value || !confirm(`Delete "${c.name}"? Its transactions, rules and assigned money move to "${deleteTo.selectedOptions[0].text}".`)) return;
          await api(`/api/categories/${id}?move_to=${deleteTo.value}`, "DELETE"); state.selected.delete(id); await loadCats(); closeSheet(); await refreshPlan(); drawPlan(); toast("Deleted.");
        }) }, "Delete")),
      h("label", { class: "lbl", style: "margin-top:8px" }, "On delete, move everything into"), deleteTo) : null,
  ];
}
function categorySheet(id) { openSheet(inspector(findCat(id))); }

function groupSheet(g) {
  const name = h("input", { class: "field", value: g.name });
  const newCat = h("input", { class: "field", placeholder: "New category name" });
  openSheet(sheetHead("Edit group"),
    h("div", {}, h("label", { class: "lbl" }, "Group name"), h("div", { class: "row2" }, name,
      h("button", { class: "btn primary", style: "flex:0 0 auto;height:38px", onclick: run(async () => { await api(`/api/groups/${g.id}`, "PATCH", { name: name.value.trim() }); closeSheet(); viewPlan(); }) }, "Rename"))),
    h("div", {}, h("label", { class: "lbl" }, "Add a category"), h("div", { class: "row2" }, newCat,
      h("button", { class: "btn primary", style: "flex:0 0 auto;height:38px", onclick: run(async () => { if (!newCat.value.trim()) return; await api("/api/categories", "POST", { group_id: g.id, name: newCat.value.trim() }); await loadCats(); closeSheet(); viewPlan(); }) }, "Add"))),
    g.categories.some((c) => c.hidden) ? h("div", {}, h("div", { class: "sec" }, "Hidden categories"),
      g.categories.filter((c) => c.hidden).map((c) => h("div", { class: "li" }, h("span", {}, c.name),
        h("button", { class: "btn", onclick: run(async () => { await api(`/api/categories/${c.id}`, "PATCH", { hidden: false }); closeSheet(); viewPlan(); }) }, "Show")))) : null,
    h("div", { class: "row2" },
      h("button", { class: "btn", onclick: run(async () => { await api(`/api/groups/${g.id}`, "PATCH", { hidden: !g.hidden }); closeSheet(); viewPlan(); }) }, g.hidden ? "Show group" : "Hide group"),
      h("button", { class: "btn danger", onclick: run(async () => { if (!confirm(`Delete group "${g.name}"?`)) return; await api(`/api/groups/${g.id}`, "DELETE"); closeSheet(); viewPlan(); }) }, "Delete group")));
}
function addGroupSheet() {
  const name = h("input", { class: "field", placeholder: "e.g. Goals" });
  openSheet(sheetHead("New category group"), name,
    h("button", { class: "btn primary wide", onclick: run(async () => { if (!name.value.trim()) return; await api("/api/groups", "POST", { name: name.value.trim() }); closeSheet(); viewPlan(); }) }, "Create group"));
  name.focus();
}

// ================================================================ transactions
function dayLabel(d) {
  const t = new Date(); t.setHours(0, 0, 0, 0);
  const diff = Math.round((t - new Date(d + "T00:00:00")) / 864e5);
  return diff === 0 ? "Today" : diff === 1 ? "Yesterday" : shortDate(d);
}
const RANGES = { month: "This month", "30": "Last 30 days", year: "This year", all: "All time" };

const viewTx = run(async (rowsOnly = false) => {
  if (!state.cats) await loadCats();
  const f = state.tx, p = new URLSearchParams({ limit: 1000 });
  if (f.filter === "review") p.set("days", 3650);
  else if (f.range === "month") p.set("month", todayMonth());
  else p.set("days", f.range === "30" ? 30 : f.range === "year" ? Math.ceil((Date.now() - new Date(new Date().getFullYear(), 0, 1)) / 864e5) + 1 : 3650);
  if (f.filter === "review") p.set("review", "true");
  else if (f.filter.startsWith("cat:")) p.set("category_id", f.filter.slice(4));
  else if (f.filter.startsWith("acct:")) p.set("account_id", f.filter.slice(5));
  if (f.q) p.set("q", f.q);
  const [rows, accounts, unc] = await Promise.all([api("/api/transactions?" + p), api("/api/accounts"), api("/api/transactions?review=true&days=3650&limit=500")]);
  state.accounts = accounts; renderSide();
  const acct = f.filter.startsWith("acct:") ? accounts.find((a) => a.id === f.filter.slice(5)) : null;
  const catName = f.filter.startsWith("cat:") ? (state.cats.categories.find((c) => "cat:" + c.id === f.filter) || {}).name : null;
  const cash = accounts.filter((a) => a.type !== "credit").reduce((a, x) => a + x.balance, 0), credit = accounts.filter((a) => a.type === "credit").reduce((a, x) => a + x.balance, 0);
  const search = h("input", { type: "search", placeholder: "Search payee, memo", value: f.q, "aria-label": "Search", style: "border:0;outline:0;background:transparent;flex:1;min-width:0" });
  let timer; search.oninput = () => { clearTimeout(timer); timer = setTimeout(() => { f.q = search.value.trim(); viewTx(true); }, 250); };
  const title = acct ? (acct.last_four ? `${acct.name} ··${acct.last_four}` : acct.name) : catName || (f.filter === "review" ? "To review" : "All transactions");

  const header = h("div", { class: "bar-top", style: "align-items:flex-end;justify-content:space-between" },
    h("div", {}, h("h1", {}, title),
      h("div", { class: "small muted num", style: "display:flex;gap:18px;margin-top:6px;flex-wrap:wrap" },
        acct ? [h("span", {}, "Balance ", h("b", { class: acct.balance < 0 ? "over" : "", style: "color:var(--text)" }, money(acct.balance))),
          acct.tracking ? h("span", {}, "Tracking (not in budget)") : null,
          h("span", {}, acct.reconciled_at ? `Reconciled ${shortDate(acct.reconciled_at.slice(0, 10))}` : "Never reconciled"),
          h("button", { class: "tabb", onclick: () => reconcileSheet(acct) }, "Reconcile")]
          : [h("span", {}, "Cash ", h("b", { style: "color:var(--text)" }, money(cash))), h("span", {}, "Credit ", h("b", { class: "over" }, money(credit))), h("span", {}, "Net ", h("b", { style: "color:var(--text)" }, money(cash + credit)))])),
    h("div", { style: "display:flex;gap:6px;flex-wrap:wrap;align-items:center" },
      h("label", { class: "btn", style: "width:210px;cursor:text" }, h("span", { class: "sr" }, "Search"), search),
      h("select", { class: "field", style: "width:auto;height:32px;font-size:13px", "aria-label": "Date range", onchange: (e) => { f.range = e.target.value; viewTx(); } },
        Object.entries(RANGES).map(([k, l]) => h("option", { value: k, selected: f.range === k }, l))),
      unc.length ? h("button", { class: "btn alert", onclick: () => { f.filter = f.filter === "review" ? "all" : "review"; viewTx(); } }, f.filter === "review" ? "Show all" : `${unc.length} to review`) : null,
      unc.length ? h("button", { class: "btn primary", onclick: () => reviewQueue(unc) }, "Review one by one") : null,
      h("button", { class: "btn", onclick: iousSheet }, "Friends owe me"),
      f.filter !== "all" && f.filter !== "review" ? h("button", { class: "btn", onclick: () => { f.filter = "all"; viewTx(); } }, "Clear filter ✕") : null,
      h("button", { class: "btn", onclick: run(async (e) => {
        const b = e.currentTarget; b.disabled = true; b.classList.add("spin"); b.lastChild.textContent = "Syncing…";
        try { const r = await api("/api/sync", "POST");
          toast(Object.values(r).some((v) => typeof v === "string") ? "Some banks need reconnecting (see Accounts)." : "Up to date."); }
        finally { b.disabled = false; b.classList.remove("spin"); b.lastChild.textContent = "Sync"; }
        viewTx(true); }) }, icon("sync"), h("span", {}, "Sync")),
      h("button", { class: "btn primary desk-only", onclick: addTxSheet }, "+ Add transaction")));

  // desktop ledger
  const ledger = h("div", { class: "desk-only", style: "overflow-x:auto" }, h("div", { class: "ttbl" },
    h("div", { class: "tx head" }, h("span", {}), h("span", {}, "Date"), h("span", {}, acct ? "Balance" : "Account"), h("span", {}, "Payee"), h("span", {}, "Category"), h("span", {}, "Memo"),
      h("span", { class: "r" }, "Outflow"), h("span", { class: "r" }, "Inflow"), h("span", {})),
    rows.map((t) => h("div", { class: "tx" + (f.sel.has(t.id) ? " sel" : "") },
      h("span", { class: "ck" }, h("input", { type: "checkbox", class: "cb", checked: f.sel.has(t.id), "aria-label": "Select", onchange: (e) => { e.target.checked ? f.sel.add(t.id) : f.sel.delete(t.id); viewTx(true); } })),
      h("span", { class: "muted" }, shortDate(t.date)), acct && t.running != null ? h("span", { class: "num", style: "color:var(--text2)" }, money(t.running))
        : h("span", { style: "color:var(--text2)" }, t.last_four ? `${t.account} ··${t.last_four}` : t.account),
      h("span", { style: "font-weight:500" }, payeeOf(t)),
      h("span", {}, tagFor(t)),
      h("span", {}, h("input", { class: "memo", value: t.memo || "", placeholder: "", "aria-label": "Memo", onchange: run(async (e) => { await api(`/api/transactions/${encodeURIComponent(t.id)}`, "PATCH", { memo: e.target.value }); }) })),
      h("span", { class: "r" }, t.amount < 0 ? money(-t.amount) : ""), h("span", { class: "r pos" }, t.amount > 0 ? money(t.amount) : ""),
      h("span", { title: t.status === "pending" ? "Pending" : t.reconciled ? "Reconciled" : "Cleared", style: `text-align:center;color:${t.status === "pending" ? "var(--warn)" : t.reconciled ? "var(--pos)" : "#4A4540"}` }, t.status === "pending" ? "◔" : t.reconciled ? "🔒" : "✓"))),
    rows.length ? null : h("p", { class: "muted", style: "padding:16px 20px" }, "Nothing here.")));
  if (f.sel.size) {
    const selRows = rows.filter((t) => f.sel.has(t.id));
    ledger.prepend(h("div", { style: "display:flex;gap:8px;align-items:center;padding:8px 20px;border-bottom:1px solid var(--line);background:var(--sel)" },
      h("b", {}, `${f.sel.size} selected`), h("span", { class: "muted num" }, money(selRows.reduce((a, t) => a + t.amount, 0))),
      h("button", { class: "btn", onclick: () => pickerSheet(null, selRows) }, "Categorize…"), h("button", { class: "tabb", onclick: () => { f.sel.clear(); viewTx(); } }, "Clear")));
  }

  // phone list
  const list = h("div", { class: "phone-only" });
  let last = null;
  for (const t of rows) {
    if (t.date !== last) { list.append(h("div", { class: "day" }, dayLabel(t.date))); last = t.date; }
    list.append(h("div", { class: "ptx" },
      h("div", { class: "av" }, t.merchant.replace(/[^A-Z0-9]/gi, "").slice(0, 1) || "?"),
      h("div", { style: "flex:1;min-width:0" }, h("div", { class: "m" }, payeeOf(t), t.status === "pending" ? h("span", { class: "badge" }, "Pending") : null),
        h("div", { style: "margin-top:4px" }, tagFor(t))),
      h("div", { class: "num", style: `text-align:right;font-weight:600;${t.amount > 0 ? "color:var(--pos)" : ""}` }, (t.amount > 0 ? "+" : "") + money(t.amount),
        acct && t.running != null ? h("div", { class: "muted", style: "font-weight:400;font-size:12px" }, money(t.running)) : null)));
  }
  if (!rows.length) list.append(h("p", { class: "muted", style: "padding:16px" }, "Nothing here."));

  const body = $("#txbody");
  if (rowsOnly && body) { body.replaceChildren(ledger, list); body.classList.remove("swap"); void body.offsetWidth; body.classList.add("swap"); return; }
  $("#view").replaceChildren(header, h("div", { id: "txbody" }, ledger, list), h("button", { class: "fab", "aria-label": "Add transaction", onclick: addTxSheet }, "+"));
});

const unsure = (t) => !!t.review;
const payeeOf = (t) => t.payee_name || titleCase(t.merchant);

// swipe review: a card per charge. Swipe right (or Approve) to file it, left (or Skip) to come back to it later.
// Keys: Enter or → approves, S or ← skips, 1-6 pick a category, Z undoes, Esc closes.
async function reviewQueue(items) {
  if (!state.cats) await loadCats();
  const [recent, plan] = await Promise.all([api("/api/transactions?days=180&limit=2000"), api(`/api/plan?month=${todayMonth()}`)]);
  const byId = Object.fromEntries(state.cats.categories.map((c) => [c.id, c]));
  const avail = Object.fromEntries(plan.groups.flatMap((g) => g.categories).map((c) => [c.id, c.available]));
  const usable = (c) => c && !c.hidden && (c.kind === "budget" || c.kind === "income");
  const counts = {}, byMerchant = {};
  for (const r of recent) {
    if (!r.category_id || r.review || !usable(byId[r.category_id])) continue;
    counts[r.category_id] = (counts[r.category_id] || 0) + 1;
    ((byMerchant[r.merchant] ||= {})[r.category_id] = (byMerchant[r.merchant][r.category_id] || 0) + 1);
  }
  const common = Object.entries(counts).sort((x, y) => y[1] - x[1]).map(([id]) => byId[id]);
  const income = state.cats.categories.find((c) => c.kind === "income");
  const suggest = (t) => {
    const mine = Object.entries(byMerchant[t.merchant] || {}).sort((x, y) => y[1] - x[1]).map(([id]) => byId[id]);
    const guess = t.category_id && usable(byId[t.category_id]) ? [byId[t.category_id]] : [];
    const list = [...guess, ...(t.amount > 0 && income ? [income] : []), ...mine, ...common];
    return list.filter((c, k) => usable(c) && list.findIndex((x) => x.id === c.id) === k).slice(0, 6);
  };

  const queue = [...items], undo = [], picked = {};
  let done = 0, busy = false, enterFrom = 0;
  const root = h("div", { class: "swipe", role: "dialog", "aria-label": "Review transactions" });
  document.body.append(root);
  const close = () => { document.removeEventListener("keydown", onKey); root.remove(); viewTx(true); if (done) toast(`Reviewed ${done}.`); };
  const ready = (t) => !!(picked[t.id] ?? t.category_id);
  const limit = () => Math.min(130, root.clientWidth * 0.3);       // drag this far left or right to fill the ring
  const RING = 2 * Math.PI * 15;

  // the tint, ring and label follow left/right distance only; up/down just moves the card
  function progress(el, dx, t) {
    const p = Math.min(1, Math.abs(dx) / limit()), right = dx > 0, ok = el.querySelector(".sover.ok"), sk = el.querySelector(".sover.skip");
    const shown = right && !ready(t) ? Math.min(p, 0.55) : p;
    for (const [o, on] of [[ok, right], [sk, !right]]) {
      o.style.opacity = on ? Math.min(1, shown * 1.15) : 0;
      o.querySelector(".ring").style.strokeDashoffset = on ? RING * (1 - shown) : RING;
      const full = on && shown >= 1;
      if (full && !o.classList.contains("full") && navigator.vibrate) navigator.vibrate(12);
      o.classList.toggle("full", full);
    }
    ok.querySelector("span").textContent = ready(t) ? "Approve" : "Pick a category";
    const next = root.querySelector(".scard.next");
    if (next) next.style.transform = `scale(${0.95 + 0.05 * p}) translateY(${12 * (1 - p)}px)`;
    return shown;
  }

  async function act(kind, t, el, motion = {}) {
    if (busy) return;
    if (kind === "approve" && !ready(t)) { toast("Pick a category first."); return springBack(el); }
    busy = true;
    const dir = kind === "approve" ? 1 : -1, W = root.clientWidth;
    const { dx = 0, dy = 0, vx = 0, vy = 0, tilt = 1 } = motion;
    if (!motion.dragged) progress(el, dir * limit(), t);
    const fx = dir * (W + el.offsetWidth) * 0.9 + vx * 120, fy = dy + vy * 260;
    el.style.transition = `transform ${motion.dragged ? 0.3 : 0.38}s cubic-bezier(.25,.7,.35,1)`;
    el.style.transform = `translate(${fx}px, ${fy}px) rotate(${dir * tilt * 22}deg)`;
    const next = root.querySelector(".scard.next");
    if (next) { next.style.transition = "transform .3s var(--ease)"; next.style.transform = "none"; }
    const cid = picked[t.id] ?? t.category_id;
    try {
      const save = kind !== "approve" ? null : cid === t.category_id ? api(`/api/transactions/${encodeURIComponent(t.id)}/confirm`, "POST")
        : api(`/api/transactions/${encodeURIComponent(t.id)}`, "PATCH", { category_id: cid });
      await Promise.all([save, new Promise((r) => setTimeout(r, 260))]);
      if (kind === "approve") { done++; queue.shift(); } else queue.push(queue.shift());
      undo.push({ kind, t });
    } catch (e) { toast(e.message); }
    busy = false; draw();
  }
  function springBack(el) {
    el.style.transition = "transform .5s cubic-bezier(.2,1.5,.4,1)";
    el.style.transform = "";
    el.querySelectorAll(".sover").forEach((o) => { o.style.transition = "opacity .25s ease"; o.style.opacity = 0; o.classList.remove("full");
      o.querySelector(".ring").style.strokeDashoffset = RING; });
    const next = root.querySelector(".scard.next");
    if (next) { next.style.transition = "transform .4s var(--ease)"; next.style.transform = ""; }
  }
  const undoLast = run(async () => {
    const u = undo.pop(); if (!u || busy) return;
    if (u.kind === "approve") { await api(`/api/transactions/${encodeURIComponent(u.t.id)}/unreview`, "POST"); done--; queue.unshift(u.t); }
    else { const k = queue.lastIndexOf(u.t); if (k >= 0) queue.splice(k, 1); queue.unshift(u.t); }
    enterFrom = u.kind === "approve" ? 1 : -1;     // it comes back from the side it left
    draw();
  });

  const overlay = (kind, label) => h("div", { class: "sover " + kind, "aria-hidden": "true" }, h("div", { class: "sbadge" },
    s("svg", { viewBox: "0 0 36 36", width: 42, height: 42 },
      s("circle", { class: "dot", cx: 18, cy: 18, r: 15 }),
      s("circle", { cx: 18, cy: 18, r: 15, fill: "none", stroke: "rgba(255,255,255,.35)", "stroke-width": 2.4 }),
      s("circle", { class: "ring", cx: 18, cy: 18, r: 15, fill: "none", stroke: "#fff", "stroke-width": 2.4, "stroke-linecap": "round",
        "stroke-dasharray": RING, "stroke-dashoffset": RING, transform: "rotate(-90 18 18)" }),
      s("path", { class: "mark", d: kind === "ok" ? "M11.5 18.5l4.3 4.3 8.7-9.3" : "M13.5 13.5l9 9M22.5 13.5l-9 9", fill: "none", "stroke-width": 2.6, "stroke-linecap": "round", "stroke-linejoin": "round" })),
    h("span", {}, label)));

  function card(t, top) {
    const cid = picked[t.id] ?? t.category_id;
    const chips = suggest(t);
    if (cid && !chips.some((c) => c.id === cid) && byId[cid]) chips.unshift(byId[cid]);
    const memo = h("input", { class: "memo", placeholder: "Add a memo", value: t.memo || "", "aria-label": "Memo",
      onpointerdown: (e) => e.stopPropagation(), onchange: run(async (e) => { await api(`/api/transactions/${encodeURIComponent(t.id)}`, "PATCH", { memo: e.target.value }); t.memo = e.target.value; }) });
    const el = h("div", { class: "scard" + (top ? " top" : " next") + (t.amount > 0 ? " in" : "") },
      h("div", { class: "shead" },
        h("div", { class: "small", style: "opacity:.85" }, t.last_four ? `${t.account} ··${t.last_four}` : t.account),
        h("div", { class: "small", style: "opacity:.85;margin-top:6px" }, new Date(t.date + "T00:00:00").toLocaleDateString("en-US", { month: "long", day: "numeric", year: "numeric" }),
          t.status === "pending" ? " · Pending" : ""),
        h("div", { class: "samt num" }, (t.amount > 0 ? "+" : "") + money(t.amount)),
        h("div", { class: "spayee" }, payeeOf(t)),
        t.description && t.description.toUpperCase() !== t.merchant ? h("div", { class: "small", style: "opacity:.7;margin-top:2px" }, t.description) : null),
      h("div", { class: "sbody" },
        h("div", { class: "chips" }, chips.map((c, k) => h("button", { class: "chip" + (c.id === cid ? " on" : ""), "aria-pressed": String(c.id === cid),
            onclick: (e) => { picked[t.id] = c.id; const me = e.currentTarget;
              me.parentNode.querySelectorAll(".chip").forEach((x) => { x.classList.toggle("on", x === me); x.setAttribute("aria-pressed", String(x === me)); });
              const ab = root.querySelector(".sbtns .primary"); if (ab) ab.disabled = false; } },
            c.kind === "income" ? "Ready to Assign" : c.name, isDesk() ? h("span", { class: "muted", style: "margin-left:6px;font-size:11px" }, String(k + 1)) : null)),
          h("button", { class: "chip", onclick: () => otherList(t) }, "🔍 Other")),
        memo),
      overlay("ok", "Approve"), overlay("skip", "Skip for now"));
    if (top) drag(el, t);
    return el;
  }

  // free drag: the card follows the finger in both directions and tilts around where you grabbed it.
  // A tap (under 6px of movement) still reaches the chip under your finger.
  function drag(el, t) {
    let start = null, moved = false, dx = 0, dy = 0, tilt = 1, hist = [];
    el.onpointerdown = (e) => {
      if (busy || e.button > 0) return;
      const r = el.getBoundingClientRect();
      start = { x: e.clientX, y: e.clientY, id: e.pointerId }; moved = false; dx = dy = 0; hist = [{ x: e.clientX, y: e.clientY, t: e.timeStamp }];
      tilt = e.clientY - r.top > r.height * 0.6 ? -1 : 1;
    };
    el.onpointermove = (e) => {
      if (!start || e.pointerId !== start.id) return;
      dx = e.clientX - start.x; dy = e.clientY - start.y;
      if (!moved) {
        if (Math.hypot(dx, dy) < 6) return;
        moved = true; el.setPointerCapture(e.pointerId); el.classList.add("dragging");
        el.style.transition = "none"; el.querySelectorAll(".sover").forEach((o) => (o.style.transition = "none"));
        const next = root.querySelector(".scard.next"); if (next) next.style.transition = "none";
      }
      hist.push({ x: e.clientX, y: e.clientY, t: e.timeStamp }); if (hist.length > 6) hist.shift();
      el.style.transform = `translate(${dx}px, ${dy}px) rotate(${tilt * dx / root.clientWidth * 16}deg)`;
      progress(el, dx, t);
    };
    const end = (e) => {
      if (!start || e.pointerId !== start.id) return;
      start = null; el.classList.remove("dragging");
      if (!moved) return;
      const a = hist[0], b = hist[hist.length - 1], dt = Math.max(1, b.t - a.t);
      const vx = (b.x - a.x) / dt, vy = (b.y - a.y) / dt;          // px per ms
      const flick = Math.abs(vx) > 0.6 && Math.abs(dx) > 40 && Math.sign(vx) === Math.sign(dx);
      if (Math.abs(dx) >= limit() || flick) return act(dx > 0 ? "approve" : "skip", t, el, { dragged: true, dx, dy, vx, vy, tilt });
      springBack(el);
    };
    el.onpointerup = end; el.onpointercancel = end;
  }

  function otherList(t) {
    const cid = picked[t.id] ?? t.category_id;
    const opt = (c) => h("button", { class: "opt" + (c.id === cid ? " on" : ""), "data-name": c.name.toLowerCase(), onclick: () => { picked[t.id] = c.id; draw(); } },
      h("span", {}, c.kind === "income" ? "Ready to Assign" : c.name), avail[c.id] != null && c.kind === "budget" ? h("span", { class: "num " + (avail[c.id] < 0 ? "over" : "muted") }, money(avail[c.id])) : null);
    const groups = state.cats.groups.map((g) => [g, state.cats.categories.filter((c) => c.group_id === g.id && c.kind === "budget" && !c.hidden)]).filter(([, k]) => k.length);
    const list = h("div", { class: "opts" },
      h("div", { class: "optsec" }, h("div", { class: "optg" }, "Suggested"), suggest(t).map(opt)),
      income ? h("div", { class: "optsec" }, h("div", { class: "optg" }, "Inflow"), opt(income)) : null,
      groups.map(([g, kids]) => h("div", { class: "optsec" }, h("div", { class: "optg" }, g.name), kids.map(opt))));
    const search = h("input", { class: "field", type: "search", placeholder: "Search categories", "aria-label": "Search categories", oninput: () => {
      const q = search.value.trim().toLowerCase();
      list.querySelectorAll(".opt").forEach((o) => o.classList.toggle("hidden", !!q && !o.dataset.name.includes(q)));
      list.querySelectorAll(".optsec").forEach((sec) => sec.classList.toggle("hidden", !sec.querySelector(".opt:not(.hidden)")));
    } });
    root.replaceChildren(h("div", { class: "sbar" }, h("button", { class: "tabb", "aria-label": "Back", onclick: draw }, "←"), h("b", {}, "Category"), h("span", {})),
      h("div", { class: "spick" }, search, list));
    search.focus();
  }

  function draw() {
    const bar = h("div", { class: "sbar" },
      h("button", { class: "tabb", "aria-label": "Close", onclick: close }, "←"),
      h("b", {}, queue.length ? `${queue.length} to go` : "All caught up"),
      h("button", { class: "btn", disabled: !undo.length, onclick: undoLast }, "Undo"));
    if (!queue.length) {
      root.replaceChildren(bar, h("div", { class: "sdone" }, h("div", { style: "font-size:44px" }, "🎉"), h("h2", {}, "All caught up"),
        h("p", { class: "muted" }, done ? `You reviewed ${done}.` : "Nothing to review."), h("button", { class: "btn primary", onclick: close }, "Done")));
      return;
    }
    const t = queue[0], top = card(t, true);
    root.replaceChildren(bar,
      h("div", { class: "sstack" }, queue[1] ? card(queue[1], false) : null, top),
      h("div", { class: "sbtns" }, h("button", { class: "btn", onclick: () => act("skip", t, root.querySelector(".scard.top")) }, "Skip for now"),
        h("button", { class: "btn primary", disabled: !ready(t), onclick: () => act("approve", t, root.querySelector(".scard.top")) }, "Approve")));
    if (enterFrom) {
      const from = enterFrom; enterFrom = 0;
      top.style.animation = "none"; top.style.transition = "none";
      top.style.transform = `translate(${from * root.clientWidth}px, 0) rotate(${from * 16}deg)`;
      requestAnimationFrame(() => requestAnimationFrame(() => { top.style.transition = "transform .42s cubic-bezier(.2,1.1,.35,1)"; top.style.transform = ""; }));
    }
  }
  function onKey(e) {
    if (/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) || $("#sheet").classList.contains("show")) return;
    const t = queue[0], el = root.querySelector(".scard.top");
    if (e.key === "Escape") return el ? close() : draw();
    if (!t || !el) return;
    if (e.key === "Enter" || e.key === "ArrowRight") { e.preventDefault(); return act("approve", t, el); }
    if (e.key.toLowerCase() === "s" || e.key === "ArrowLeft") return act("skip", t, el);
    if (e.key.toLowerCase() === "z") return undoLast();
    const n = +e.key, chips = el.querySelectorAll(".chips .chip");
    if (n >= 1 && n < chips.length) chips[n - 1].click();
  }
  document.addEventListener("keydown", onKey);
  draw();
}
function tagFor(t) {
  if (!t.category_id) return h("button", { class: "tag none", onclick: () => pickerSheet(t) }, "Needs a category");
  return h("button", { class: "tag" + (unsure(t) ? " guess" : ""), title: unsure(t) ? "Best guess. Tap to confirm or change." : null, onclick: () => pickerSheet(t) },
    t.category + (unsure(t) ? " ?" : ""));
}

function pickerSheet(t, many = null) {
  const { groups, categories } = state.cats;
  const items = many || [t];
  const always = h("button", { class: "switch", role: "switch", "aria-checked": "false", "aria-label": "Always use for this payee",
    onclick: () => always.setAttribute("aria-checked", String(always.getAttribute("aria-checked") !== "true")) });
  const pick = (c) => run(async () => {
    const all = !many && always.getAttribute("aria-checked") === "true";
    for (const x of items) await api(`/api/transactions/${encodeURIComponent(x.id)}`, "PATCH", { category_id: c.id, apply_to_merchant: all });
    closeSheet(); state.tx.sel.clear(); viewTx(true); toast(all ? `All ${payeeOf(t)} charges now go to ${c.name}.` : `Moved to ${c.name}.`);
  });
  const opt = (c) => h("button", { class: "opt" + (t && c.id === t.category_id ? " on" : ""), "data-name": c.name.toLowerCase(), onclick: pick(c) },
    h("span", {}, c.name), t && c.id === t.category_id ? h("span", { "aria-hidden": "true" }, "✓") : null);
  const list = h("div", { class: "opts" },
    h("div", { class: "optsec" }, h("div", { class: "optg" }, "Special"), categories.filter((c) => c.kind === "income" || c.kind === "transfer").map(opt)),
    groups.map((g) => { const kids = categories.filter((c) => c.group_id === g.id && c.kind === "budget" && !c.hidden); return kids.length ? h("div", { class: "optsec" }, h("div", { class: "optg" }, g.name), kids.map(opt)) : null; }));
  const search = h("input", { class: "field", type: "search", placeholder: "Find a category", "aria-label": "Find a category", oninput: () => {
    const q = search.value.trim().toLowerCase();
    list.querySelectorAll(".opt").forEach((o) => o.classList.toggle("hidden", !!q && !o.dataset.name.includes(q)));
    list.querySelectorAll(".optsec").forEach((sec) => sec.classList.toggle("hidden", !sec.querySelector(".opt:not(.hidden)")));
  } });
  openSheet(sheetHead(many ? `Categorize ${many.length} transactions` : payeeOf(t), many ? null : `${shortDate(t.date)} · ${money(t.amount)} · ${t.account}`),
    !many && unsure(t) && t.category_id ? h("button", { class: "btn primary wide", onclick: run(async () => {
      await api(`/api/transactions/${encodeURIComponent(t.id)}/confirm`, "POST"); closeSheet(); viewTx(true); toast(`Kept in ${t.category}.`);
    }) }, `Looks right: ${t.category}`) : null,
    search, list,
    many ? null : h("div", { class: "li", style: "border-top:0" }, h("span", {}, `Always use for ${payeeOf(t)}`), always),
    !many && !isDesk() ? h("input", { class: "field", placeholder: "Memo (optional)", value: t.memo || "", "aria-label": "Memo",
      onchange: run(async (e) => { await api(`/api/transactions/${encodeURIComponent(t.id)}`, "PATCH", { memo: e.target.value }); toast("Memo saved."); }) }) : null,
    !many ? h("button", { class: "btn wide", onclick: run(async () => {
      const name = prompt(`Show "${t.merchant}" as`, payeeOf(t));
      if (name === null) return;
      await api(`/api/payees/${encodeURIComponent(t.merchant)}`, "PUT", { name }); closeSheet(); viewTx(true); toast(name.trim() ? `Renamed to ${name.trim()}.` : "Name reset.");
    }) }, "Rename payee") : null,
    !many && t.split_of ? h("button", { class: "btn wide", onclick: run(async () => {
      await api(`/api/transactions/${encodeURIComponent(t.split_of)}/split`, "DELETE"); closeSheet(); viewTx(true); toast("Split removed.");
    }) }, "Undo split") : null,
    !many && !t.split_of ? h("button", { class: "btn wide", onclick: () => splitSheet(t) }, "Split across categories") : null,
    !many && !t.split_of && t.amount < 0 && t.kind === "budget" ? h("button", { class: "btn wide", onclick: () => owedSheet(t) }, "Friends owe me for this…") : null,
    !many && t.manual ? h("button", { class: "btn danger wide", onclick: run(async () => { await api(`/api/transactions/${encodeURIComponent(t.id)}`, "DELETE"); closeSheet(); viewTx(); }) }, "Delete transaction") : null);
  setTimeout(() => search.focus(), 50);
}

function splitSheet(t) {
  const { categories } = state.cats;
  const usable = categories.filter((c) => (c.kind === "budget" && !c.hidden) || c.kind === "income");
  const left = h("div", { class: "sub" });
  const rows = h("div", {});
  const total = () => [...rows.querySelectorAll("input")].reduce((s, i) => s + (parseMoney(i.value) || 0), 0);
  const update = () => { const r = Math.abs(t.amount) - total(); left.textContent = Math.abs(r) < 0.005 ? "Parts add up." : `${money(r)} left to split`; };
  const addRow = (cid, amt) => {
    const sel = h("select", { class: "field" }, usable.map((c) => h("option", { value: c.id, selected: c.id === cid }, c.name)));
    const inp = h("input", { class: "field num", inputmode: "decimal", placeholder: "Amount", value: amt ? amt.toFixed(2) : "", oninput: update });
    rows.append(h("div", { class: "row2" }, sel, inp)); update();
  };
  addRow(t.category_id, Math.abs(t.amount)); addRow(null, 0);
  const save = run(async () => {
    const sign = t.amount < 0 ? -1 : 1;
    const parts = [...rows.children].map((r) => ({ category_id: +r.querySelector("select").value, amount: sign * (parseMoney(r.querySelector("input").value) || 0) }))
      .filter((x) => x.amount);
    await api(`/api/transactions/${encodeURIComponent(t.id)}/split`, "POST", { parts });
    closeSheet(); viewTx(true); toast(`Split into ${parts.length} parts.`);
  });
  openSheet(sheetHead(`Split ${payeeOf(t)}`, `${shortDate(t.date)} · ${money(t.amount)}`), rows, left,
    h("button", { class: "btn wide", onclick: () => addRow(null, 0) }, "Add another part"),
    h("button", { class: "btn primary wide", onclick: save }, "Save split"));
}

function reconcileSheet(a) {
  const bal = h("input", { class: "field num", inputmode: "decimal", placeholder: "Balance your bank shows", value: a.balance.toFixed(2) });
  const out = h("div", {});
  const go = (adjust) => run(async () => {
    const r = await api(`/api/accounts/${encodeURIComponent(a.id)}/reconcile`, "POST", { balance: parseMoney(bal.value), adjust });
    if (r.ok) { closeSheet(); viewTx(true); return toast(r.difference ? `Reconciled with a ${money(r.difference)} adjustment.` : "Reconciled. Balances match."); }
    out.replaceChildren(h("p", { class: "warn" }, `Off by ${money(r.difference)}. BurnRate shows ${money(r.balance)}.`),
      a.item_id ? h("p", { class: "muted" }, "This balance comes from your bank. Try Sync, or look for a missing charge.")
        : h("button", { class: "btn primary wide", onclick: go(true) }, `Add a ${money(r.difference)} adjustment and reconcile`));
  });
  openSheet(sheetHead(`Reconcile ${a.name}`, "Does BurnRate's balance match your bank?"), bal, out, h("button", { class: "btn primary wide", onclick: go(false) }, "Check"));
}

const addTxSheet = run(async () => {
  if (!state.cats) await loadCats();
  const date = h("input", { class: "field", type: "date", value: new Date().toISOString().slice(0, 10) });
  const payee = h("input", { class: "field", placeholder: "Payee" });
  const amount = h("input", { class: "field num", inputmode: "decimal", placeholder: "0.00" });
  const dir = h("select", { class: "field" }, h("option", { value: "-1" }, "Money out"), h("option", { value: "1" }, "Money in"));
  const { groups, categories } = state.cats;
  const cat = h("select", { class: "field" }, h("option", { value: "" }, "Category"),
    categories.filter((c) => c.kind === "income").map((c) => h("option", { value: c.id }, c.name)),
    groups.map((g) => { const k = categories.filter((c) => c.group_id === g.id && c.kind === "budget" && !c.hidden); return k.length ? h("optgroup", { label: g.name }, k.map((c) => h("option", { value: c.id }, c.name))) : null; }));
  const memo = h("input", { class: "field", placeholder: "Memo (optional)" });
  const own = (state.accounts || await api("/api/accounts")).filter((a) => !a.item_id);
  const cur = state.tx.filter.startsWith("acct:") ? state.tx.filter.slice(5) : "manual";
  const acctSel = h("select", { class: "field" }, own.map((a) => h("option", { value: a.id, selected: a.id === cur }, a.name)));
  openSheet(sheetHead("Add transaction"), own.length > 1 ? acctSel : null, payee, h("div", { class: "row2" }, amount, dir), h("div", { class: "row2" }, date, cat), memo,
    h("button", { class: "btn primary wide", onclick: run(async () => {
      if (!payee.value.trim() || !parseMoney(amount.value)) return toast("Add a payee and amount.");
      await api("/api/transactions", "POST", { account_id: own.length > 1 ? acctSel.value : "manual", date: date.value, payee: payee.value.trim(), amount: Math.abs(parseMoney(amount.value)) * +dir.value,
        category_id: cat.value ? +cat.value : null, memo: memo.value || null });
      closeSheet(); viewTx(); toast("Added.");
    }) }, "Add"));
  payee.focus();
});

// ================================================================ reports
const viewReports = run(async () => {
  const r = await api(`/api/reports?span=${state.span}`);
  const acc = accentColor(), ramp = [acc, "#FDBA74", "#A8A29E", "#78716C", "#57534E"];
  const label = { month: "this month", year: "this year", all: "all time" }[state.span];
  const kpi = (k, v, sub, cls = "") => h("div", { class: "card kpi", style: "flex:1 1 180px" }, h("div", { class: "small muted" }, k), h("div", { class: "v " + cls }, v), h("div", { class: "small muted" }, sub));
  const cats = r.by_category.slice(0, 4);
  const rest = r.by_category.slice(4).reduce((a, c) => a + c.total, 0);
  if (rest > 0) cats.push({ name: "Everything else", total: rest });
  const f = r.facts;
  const favorite = [...r.merchants].sort((a, b) => b.visits - a.visits)[0];
  const bigDay = Object.entries(r.daily).sort((a, b) => b[1] - a[1])[0];
  $("#view").replaceChildren(
    h("div", { class: "bar-top", style: "justify-content:space-between" }, h("h1", {}, "Reports"),
      h("div", { class: "tabsrow" }, [["month", "This month"], ["year", "This year"], ["all", "All time"]].map(([k, l]) => h("button", { class: "tabb" + (state.span === k ? " on" : ""), onclick: () => { state.span = k; viewReports(); } }, l)))),
    h("div", { class: "pagepad" }, h("div", { class: "grid" },
      kpi(`Spent ${label}`, short(r.spent), `${money(f.avg_day)} a day`),
      kpi(`Income ${label}`, short(r.income), r.income ? `${Math.round(Math.max(0, r.kept) / r.income * 100)}% kept` : "None yet"),
      kpi("Kept", short(r.kept), r.kept < 0 ? "spent more than came in" : "came in, didn't go out", r.kept < 0 ? "over" : "pos"),
      kpi("Net worth", short(r.net_worth), "across your accounts"),
      h("section", { class: "card", style: "flex:2 1 520px" }, h("div", { style: "display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px" }, h("h2", {}, "Money in vs money out"),
        h("span", { class: "small muted" }, h("span", { class: "dot", style: "background:var(--text2);margin-right:4px" }), "In", h("span", { class: "dot", style: `background:${acc};margin:0 4px 0 12px` }), "Out")),
        inOutChart(r.inout, acc)),
      h("section", { class: "card" }, h("h2", {}, "Where it went"), donut(cats, r.spent, ramp),
        cats.map((c, i) => h("div", { class: "legend" }, h("span", { class: "dot", style: `background:${ramp[i]}` }), h("span", { style: "flex:1" }, c.name),
          h("span", { class: "muted" }, r.spent ? Math.round(c.total / r.spent * 100) + "%" : ""), h("b", { class: "num", style: "width:70px;text-align:right" }, short(c.total))))),
      h("section", { class: "card", style: "flex:2 1 520px" }, h("div", { style: "display:flex;justify-content:space-between" }, h("h2", {}, "Every day"), h("span", { class: "small muted" }, "brighter = more spent")), heatmap(r.daily, r.start)),
      h("section", { class: "card" }, h("h2", {}, "Average day of the week"), h("div", { class: "small muted" }, "What a typical Monday, Tuesday… costs you"), weekdayChart(r.weekday, acc),
        f.priciest_day ? h("div", { class: "small muted", style: "margin-top:10px" }, `You spend the most on ${f.priciest_day}: about ${money(Math.max(...r.weekday))} on a typical one.`) : null),
      h("section", { class: "card" }, h("h2", {}, "Net worth"), netWorthBars(r.net_worth_series)),
      h("section", { class: "card" }, h("h2", {}, "Category trends"), h("div", { class: "small muted" }, "Last month vs. your usual month"), r.trends.length ? r.trends.map(trendRow) : h("p", { class: "muted small" }, "Needs a couple of months of data.")),
      h("section", { class: "card" }, h("h2", {}, "Top merchants"), r.merchants.map((m) => h("div", { style: "margin-top:10px" },
        h("div", { style: "display:flex;justify-content:space-between;font-size:13px" }, h("span", {}, titleCase(m.name), h("span", { class: "muted" }, ` · ${m.visits} visits`)), h("b", { class: "num" }, short(m.total))),
        h("div", { class: "prog", style: "max-width:none;height:5px" }, h("div", { style: `width:${Math.round(m.total / r.merchants[0].total * 100)}%;background:${acc}` }))))),
      h("section", { class: "card", style: "flex:1 1 100%" }, h("h2", {}, "Useless but fun"),
        h("div", { style: "display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));column-gap:28px;margin-top:6px" },
          fact(money(f.coffee_total), `on coffee across ${f.coffee_count} visits. About ${Math.round(f.coffee_total / 5)} lattes.`),
          favorite ? fact(`${favorite.visits}×`, `${titleCase(favorite.name)} is your regular. ${short(favorite.total)} total, ${money(favorite.total / favorite.visits)} a visit.`) : null,
          f.biggest ? fact(short(f.biggest.amount), `biggest single charge: ${titleCase(f.biggest.merchant)} on ${shortDate(f.biggest.date)}.`) : null,
          bigDay ? fact(short(bigDay[1]), `your priciest day: ${shortDate(bigDay[0])}.`) : null)))));
});
const fact = (big, text) => h("div", { class: "fact" }, h("b", { class: "num" }, big), h("span", {}, text));
function donut(items, total, ramp) {
  const C = 2 * Math.PI * 15.9; let off = 0;
  const arcs = items.map((it, i) => { const len = total ? it.total / total * C : 0; const a = s("circle", { cx: 21, cy: 21, r: 15.9, fill: "none", stroke: ramp[i], "stroke-width": 5,
    "stroke-dasharray": `${Math.max(0, len - 0.4)} ${C}`, "stroke-dashoffset": -off, class: "arc", style: `animation-delay:${i * 90}ms` }); off += len; return a; });
  return h("div", { style: "position:relative;width:150px;height:150px;margin:12px auto" },
    s("svg", { viewBox: "0 0 42 42", width: 150, height: 150, style: "transform:rotate(-90deg)", role: "img", "aria-label": "Spending by category" },
      s("circle", { cx: 21, cy: 21, r: 15.9, fill: "none", stroke: "#26231F", "stroke-width": 5 }), arcs),
    h("div", { style: "position:absolute;inset:0;display:grid;place-items:center;text-align:center" }, h("div", {}, h("div", { class: "small muted" }, "Spent"), h("b", { class: "num" }, short(total)))));
}
function inOutChart(rows, acc) {
  const max = Math.max(1, ...rows.flatMap((r) => [r.in, r.out]));
  return [h("div", { class: "cols" }, rows.map((r, i) => h("div", { class: "pair", title: `${monthName(r.month)}: in ${money(r.in)}, out ${money(r.out)}` },
      h("span", { class: "b", style: `height:${r.in / max * 100}%;background:var(--text2);--i:${i}` }), h("span", { class: "b", style: `height:${r.out / max * 100}%;background:${acc};--i:${i}` })))),
    h("div", { class: "xl" }, rows.map((r) => h("span", {}, monthName(r.month, "mon"))))];
}
function weekdayChart(vals, acc) {
  const max = Math.max(1, ...vals), top = vals.indexOf(Math.max(...vals));
  return [h("div", { class: "cols", style: "height:150px" }, vals.map((v, i) => h("div", { title: `${money(v)} on an average day` },
      h("span", { class: "val", style: (i === top ? "color:var(--accent-text);" : "") + `--i:${i}` }, "$" + Math.round(v)),
      h("span", { class: "b", style: `height:${v / max * 82}%;background:${i === top ? acc : "#3A3633"};--i:${i}` })))),
    h("div", { class: "xl" }, ["M", "T", "W", "T", "F", "S", "S"].map((d) => h("span", {}, d)))];
}
function netWorthBars(series) {
  if (!series.length) return h("p", { class: "muted small" }, "Link an account to see this.");
  const vals = series.map((p) => p.value), n = vals.length;
  const hi = Math.max(...vals), lo = Math.min(...vals), pad = (hi - lo) * 0.15 || Math.abs(hi) * 0.1 || 1;
  const top = hi + pad, bot = lo - pad;
  const pt = (v, i) => [(i + 0.5) / n * 100, (top - v) / (top - bot) * 100];
  const pts = vals.map(pt), line = pts.map(([x, y]) => `${x},${y}`).join(" ");
  const area = `${pts[0][0]},100 ${line} ${pts.at(-1)[0]},100`;
  return [h("div", { style: "position:relative;height:150px;margin-top:22px;border-bottom:1px solid var(--line3)" },
      s("svg", { viewBox: "0 0 100 100", preserveAspectRatio: "none", width: "100%", height: "100%", style: "position:absolute;inset:0;overflow:visible", "aria-label": "Net worth by month", role: "img" },
        s("polygon", { points: area, fill: "var(--pos-bg)" }),
        s("polyline", { points: line, fill: "none", stroke: "var(--pos)", "stroke-width": 2, "stroke-linejoin": "round", "vector-effect": "non-scaling-stroke" })),
      series.map((p, i) => { const [x, y] = pts[i], last = i === n - 1, show = last || i % 3 === 2;
        return h("div", { title: `${monthName(p.month)}: ${money(p.value)}`, style: `position:absolute;left:${x}%;top:${y}%;transform:translate(-50%,-50%)` },
          h("span", { style: `display:block;width:${last ? 9 : 6}px;height:${last ? 9 : 6}px;border-radius:50%;background:${p.value < 0 ? "var(--over)" : "var(--pos)"}` }),
          show ? h("span", { class: "small num", style: `position:absolute;bottom:10px;left:50%;transform:translateX(-50%);white-space:nowrap;font-weight:600;font-size:10.5px;color:${p.value < 0 ? "var(--over)" : "var(--pos)"}` }, kfmt(p.value)) : null); })),
    h("div", { class: "xl", style: "gap:0" }, series.map((p) => h("span", {}, monthName(p.month, "mon").slice(0, 1))))];
}
function heatmap(daily, start) {
  const vals = Object.values(daily).sort((a, b) => a - b);
  const q = (pp) => vals[Math.floor(pp * (vals.length - 1))] || 0;
  const cuts = [q(0.25), q(0.5), q(0.8)];
  const colors = ["var(--line)", "rgba(var(--accent-rgb),.22)", "rgba(var(--accent-rgb),.45)", "rgba(var(--accent-rgb),.75)", "var(--accent)"];
  const d = new Date(start + "T00:00:00"), end = new Date();
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  const cells = [];
  for (; d <= end; d.setDate(d.getDate() + 1)) {
    const key = d.toISOString().slice(0, 10), v = daily[key] || 0;
    cells.push(h("i", { style: `background:${colors[!v ? 0 : v <= cuts[0] ? 1 : v <= cuts[1] ? 2 : v <= cuts[2] ? 3 : 4]}`, title: `${shortDate(key)}: ${money(v)}` }));
  }
  return h("div", { class: "heat" }, cells);
}
function trendRow(t) {
  const v = t.values, mx = Math.max(...v), mn = Math.min(...v), span = mx - mn || 1;
  const prior = v.slice(0, -2), avg = prior.reduce((a, b) => a + b, 0) / Math.max(1, prior.length);
  const delta = avg ? Math.round((v.at(-2) - avg) / avg * 100) : 0;
  const y = (x) => 21 - ((x - mn) / span) * 18, tone = delta > 0 ? "var(--over)" : "var(--pos)";
  return h("div", { class: "li" }, h("span", { style: "flex:1" }, t.name),
    s("svg", { width: 90, height: 24, viewBox: "0 0 90 24", "aria-hidden": "true", style: "overflow:visible" },
      s("polyline", { points: v.map((x, i) => `${i * 15},${y(x)}`).join(" "), fill: "none", stroke: "var(--line3)", "stroke-width": 1.8, "stroke-linejoin": "round" }),
      s("circle", { cx: (v.length - 2) * 15, cy: y(v.at(-2)), r: 3, fill: tone })),
    h("b", { class: delta > 0 ? "over" : "pos", style: "width:48px;text-align:right" }, (delta > 0 ? "+" : "") + delta + "%"));
}

// ================================================================ accounts & settings
const rulesSheet = run(async () => {
  const rules = await api("/api/rules");
  const again = () => rulesSheet();
  openSheet(sheetHead("Payees & rules", `${rules.length} payee${rules.length === 1 ? "" : "s"}`),
    rules.length ? rules.map((r) => h("div", { class: "li", style: "flex-wrap:wrap;gap:6px" },
      h("div", { style: "flex:1;min-width:160px" }, h("div", {}, r.payee_name || titleCase(r.merchant)),
        h("div", { class: "muted", style: "font-size:12px" }, `${r.merchant} · ${r.count} charge${r.count === 1 ? "" : "s"}` + (r.category ? ` · always ${r.category}` : ""))),
      h("button", { class: "btn", onclick: run(async () => {
        const name = prompt(`Show "${r.merchant}" as`, r.payee_name || titleCase(r.merchant));
        if (name === null) return;
        await api(`/api/payees/${encodeURIComponent(r.merchant)}`, "PUT", { name }); again();
      }) }, "Rename"),
      r.category ? h("button", { class: "btn", onclick: run(async () => { await api(`/api/rules/${encodeURIComponent(r.merchant)}`, "DELETE"); toast("Rule removed."); again(); }) }, "Remove rule") : null))
    : h("p", { class: "muted" }, "No rules yet. Turn on \"Always use for…\" when you categorize a charge."));
});

const viewSettings = run(async () => {
  const [items, accounts] = await Promise.all([api("/api/items"), api("/api/accounts")]);
  state.accounts = accounts; renderSide();
  const cfg = state.settings;
  const save = run(async (patch) => { Object.assign(cfg, patch); applyTheme(); viewSettings(); await api("/api/settings", "PUT", patch); });
  const toggle = (label, key, on) => h("div", { class: "li" }, h("span", {}, label),
    h("button", { class: "switch", role: "switch", "aria-checked": String(on), "aria-label": label, onclick: () => save({ [key]: !on }) }));
  $("#view").replaceChildren(
    h("div", { class: "bar-top" }, h("h1", {}, "Accounts & settings")),
    h("div", { class: "pagepad" }, h("div", { class: "grid" },
      h("section", { class: "card" }, h("div", { class: "sec" }, "Accounts"),
        accounts.map((a) => h("div", { class: "li" },
          h("input", { class: "memo", style: "color:var(--text);font-size:13.5px", value: a.name, "aria-label": `Rename ${a.name}`,
            onchange: run(async (e) => { await api(`/api/accounts/${encodeURIComponent(a.id)}`, "PATCH", { name: e.target.value.trim() }); loadAccounts(); toast("Renamed."); }) }),
          h("span", { class: "muted small" }, a.last_four ? `··${a.last_four}` : a.institution), h("b", { class: "num " + (a.balance < 0 ? "over" : ""), style: "white-space:nowrap" }, money(a.balance)))),
        h("div", { class: "sec", style: "margin-top:16px" }, "Bank links"),
        items.map((it) => h("div", { class: "li" },
          h("div", {}, h("div", {}, it.institution), h("div", { class: "small " + (it.status === "error" ? "over" : "muted") },
            it.status === "error" ? it.status_detail : !it.last_synced_at ? "Not synced yet"
              : [it.bank_updated_at ? `Plaid last got data from the bank ${ago(it.bank_updated_at)}` : "Plaid hasn't reported when it last checked the bank",
                 h("br", {}), `BurnRate checked Plaid ${ago(it.last_synced_at)}` + (it.newest ? ` · newest charge ${shortDate(it.newest)}` : "")])),
          h("div", { style: "display:flex;gap:6px" },
            it.status === "error" ? h("button", { class: "btn primary", onclick: () => openPlaid(it.id) }, "Reconnect") : null,
            h("button", { class: "btn danger", onclick: run(async () => {
              if (!confirm(`Remove ${it.institution}? Its data is deleted here and Plaid access is revoked. On Plaid's free Trial plan this does not free up a link slot.`)) return;
              await api(`/api/items/${encodeURIComponent(it.id)}`, "DELETE"); viewSettings();
            }) }, "Remove")))),
        h("button", { class: "btn primary wide", style: "margin-top:12px", onclick: () => openPlaid() }, "+ Link a bank")),
      h("section", { class: "card" }, h("div", { class: "sec" }, "Budget start"),
        h("p", { class: "muted" }, "Months before this are left out of the plan. What your accounts held on the 1st becomes your starting balance in Ready to Assign. Transactions and reports keep all history."),
        h("input", { class: "field", type: "month", value: cfg.budget_start || "", "aria-label": "Start budget from",
          onchange: run(async (e) => { await api("/api/settings", "PUT", { budget_start: e.target.value || null }); cfg.budget_start = e.target.value || null; state.plan = null; toast(e.target.value ? `Budget now starts ${monthName(e.target.value, "long")}.` : "Budget starts with your first transaction."); }) }),
        h("p", { class: "muted", style: "font-size:12px" }, cfg.budget_start ? "To go back to the default, clear the month." : "Not set, so your budget starts with your first transaction. Most people leave this alone.")),
      h("section", { class: "card" }, h("div", { class: "sec" }, "Manual & tracking accounts"),
        h("p", { class: "muted" }, "Cash, Venmo, or anything your bank link misses. Loans and investments are tracked for net worth but stay out of the budget."),
        accounts.filter((a) => !a.item_id && a.id !== "manual").map((a) => h("div", { class: "li" },
          h("span", {}, `${a.name} · ${money(a.balance)}` + (a.tracking ? " · tracking" : "")),
          h("button", { class: "btn", onclick: run(async () => { if (!confirm(`Delete ${a.name} and its transactions?`)) return; await api(`/api/accounts/${a.id}`, "DELETE"); viewSettings(); }) }, "Delete"))),
        h("button", { class: "btn wide", onclick: () => {
          const name = h("input", { class: "field", placeholder: "Name, e.g. Venmo" });
          const type = h("select", { class: "field" }, [["depository", "Cash / checking"], ["credit", "Credit card"], ["loan", "Loan (tracking)"], ["investment", "Investment (tracking)"], ["other", "Other asset (tracking)"]].map(([v, l]) => h("option", { value: v }, l)));
          const bal = h("input", { class: "field num", inputmode: "decimal", placeholder: "Current balance (negative if you owe)" });
          openSheet(sheetHead("Add account"), name, type, bal, h("button", { class: "btn primary wide", onclick: run(async () => {
            if (!name.value.trim()) return toast("Give it a name.");
            await api("/api/accounts", "POST", { name: name.value.trim(), type: type.value, tracking: type.value === "other", balance: parseMoney(bal.value) });
            closeSheet(); viewSettings(); toast("Account added.");
          }) }, "Add account"));
        } }, "+ Add manual account")),
      h("section", { class: "card" }, h("div", { class: "sec" }, "Import from YNAB"),
        h("p", { class: "muted" }, "In YNAB: Budget menu → Export budget, then unzip it. Pick the Register CSV (your transactions) and the Plan CSV (what you assigned each month). BurnRate copies YNAB's categories onto matching transactions and brings in your assigned amounts. You'll see a preview first."),
        h("input", { type: "file", accept: ".csv,text/csv", multiple: true, class: "field", "aria-label": "YNAB export files", onchange: run(async (e) => {
          const files = [...e.target.files], body = {};
          for (const f of files) { const text = await f.text(); const head = text.slice(0, 400);
            if (/"?Payee"?/.test(head)) body.register_csv = text; else if (/"?Month"?/.test(head)) body.plan_csv = text; }
          if (!body.register_csv && !body.plan_csv) return toast("Those don't look like YNAB export files.");
          const r = await api("/api/import/ynab", "POST", body);
          const newCats = Object.entries(r.new_categories);
          const accts = (await api("/api/accounts")).filter((a) => !a.tracking);
          const hist = (r.accounts || []).filter((a) => a.older > 0).map((a) => {
            const sel = h("select", { class: "field" }, h("option", { value: "" }, "Don't bring these in"),
              accts.map((x) => h("option", { value: x.id, selected: x.id === a.suggested }, x.last_four ? `${x.name} ··${x.last_four}` : x.name)));
            return { a, sel };
          });
          openSheet(sheetHead("Import from YNAB", r.first_date ? `${shortDate(r.first_date)} to ${shortDate(r.last_date)}` : null),
            h("div", { class: "box" },
              body.register_csv ? [h("div", { class: "line" }, h("span", {}, "YNAB transactions"), h("b", {}, String(r.transactions))),
                h("div", { class: "line" }, h("span", {}, "Matched to BurnRate"), h("b", {}, String(r.matched))),
                h("div", { class: "line" }, h("span", {}, "Category will change"), h("b", {}, String(r.changed))),
                r.splits ? h("div", { class: "line" }, h("span", {}, "Split like in YNAB"), h("b", {}, String(r.splits))) : null,
                h("div", { class: "line" }, h("span", {}, "Not found in BurnRate"), h("b", {}, String(r.unmatched))),
                h("div", { class: "line" }, h("span", {}, "Merchants to always file like YNAB"), h("b", {}, String(r.rules_learned))),
                h("div", { class: "line" }, h("span", {}, "Starter categories to redirect"), h("b", {}, String(r.keys_remapped)))] : null,
              body.plan_csv ? h("div", { class: "line" }, h("span", {}, "Assigned amounts"), h("b", {}, `${r.assigned_rows} in ${r.assigned_months.length} months`)) : null),
            body.register_csv ? [h("label", { class: "lbl", style: "margin-top:10px" }, "What BurnRate read from your file"),
              h("div", { class: "box" },
                h("div", { class: "line" }, h("span", {}, "BurnRate's history starts"), h("b", {}, r.oldest_burnrate ? shortDate(r.oldest_burnrate) : "no bank data")),
                h("div", { class: "line" }, h("span", {}, "Matched, already the same category"), h("b", {}, String(r.matched_same))),
                h("div", { class: "line" }, h("span", {}, "Matched, but no category in the file"), h("b", {}, String(r.matched_no_category)))),
              h("p", { class: "muted", style: "font-size:12px" }, "Columns: " + r.columns.join(", ")),
              h("p", { class: "muted", style: "font-size:12px" }, "Categories on matched rows: " + Object.entries(r.categories_seen).sort((a, b) => b[1] - a[1]).slice(0, 12).map(([c, n]) => `${c} (${n})`).join(", "))] : null,
            newCats.length ? [h("label", { class: "lbl", style: "margin-top:10px" }, "New categories to create"),
              h("p", { class: "muted" }, newCats.map(([c, g]) => `${c} (${g})`).join(", "))] : null,
            r.unmatched ? [h("label", { class: "lbl", style: "margin-top:10px" }, "Not found (older than your bank history, or other accounts)"),
              r.unmatched_examples.map((u) => h("div", { class: "line muted" }, h("span", {}, `${shortDate(u.date)} · ${u.payee}`), h("span", {}, money(u.amount))))] : null,
            hist.length ? [h("label", { class: "lbl", style: "margin-top:10px" }, "Bring in older history"),
              h("p", { class: "muted", style: "font-size:12px" }, "Your bank only gave BurnRate part of your history. These YNAB transactions are older than that; pick which account each belongs to. Balances still come from your bank."),
              hist.map(({ a, sel }) => h("div", { style: "margin-bottom:8px" },
                h("div", { class: "small" }, `YNAB "${a.ynab}": ${a.older} transactions from ${shortDate(a.first)}` + (a.cutoff ? ` to before ${shortDate(a.cutoff)}` : "")), sel))] : null,
            h("button", { class: "btn primary wide", onclick: run(async () => {
              const history = Object.fromEntries(hist.filter(({ sel }) => sel.value).map(({ a, sel }) => [a.ynab, sel.value]));
              const done = await api("/api/import/ynab", "POST", { ...body, apply: true, history });
              closeSheet(); await loadCats(); state.plan = null;
              toast(`Imported: ${done.changed} categorized` + (done.history_added ? `, ${done.history_added} older transactions` : "") + (done.assigned_rows ? `, ${done.assigned_rows} assigned amounts` : "") + (done.rules_learned ? `, ${done.rules_learned} merchant rules learned.` : "."));
            }) }, "Import"));
          e.target.value = "";
        }) })),
      h("section", { class: "card" }, h("div", { class: "sec" }, "Payees & rules"),
        h("p", { class: "muted" }, "Renamed payees and \"Always for\" category rules."),
        h("button", { class: "btn wide", onclick: rulesSheet }, "Manage payees & rules")),
      h("section", { class: "card" }, h("div", { class: "sec" }, "Notifications"),
        h("label", { class: "lbl", style: "text-transform:none;letter-spacing:0;font-size:13px;color:var(--text2)" }, "Tell me about"),
        h("select", { class: "field", onchange: (e) => save({ notify: e.target.value }) },
          [["unsure", "New charges I need to check"], ["all", "Every new charge"], ["off", "Nothing"]].map(([v, l]) => h("option", { value: v, selected: (cfg.notify || "unsure") === v }, l))),
        h("label", { class: "lbl", style: "text-transform:none;letter-spacing:0;font-size:13px;color:var(--text2);margin-top:12px" }, "Check the bank every"),
        h("select", { class: "field", onchange: (e) => save({ sync_hours: +e.target.value }) },
          [[1, "Hour"], [3, "3 hours"], [6, "6 hours"], [12, "12 hours"]].map(([v, l]) => h("option", { value: v, selected: (cfg.sync_hours || 6) === v }, l))),
        h("button", { class: "btn wide", style: "margin-top:12px", onclick: run(async () => { const r = await api("/api/notify/test", "POST"); toast(r.detail); }) }, "Send a test notification"),
        toggle("Sunday summary at 6 pm", "digest", cfg.digest !== false),
        h("button", { class: "btn wide", style: "margin-top:8px", onclick: run(async () => {
          const d = await api("/api/digest");
          openSheet(sheetHead(d.title, "What Sunday's notification would say right now"), h("p", {}, d.body),
            d.top.length ? h("div", { class: "box" }, d.top.map((t) => h("div", { class: "line" }, h("span", {}, t.name || "Uncategorized"), h("span", {}, money(t.total))))) : null,
            h("button", { class: "btn primary wide", onclick: run(async () => { const r = await api("/api/digest/send", "POST"); toast(r.detail); }) }, "Send it to my phone now"));
        }) }, "Preview this week's summary"),
        h("p", { class: "small muted", style: "margin:10px 0 0" }, "Notifications come from your phone (Termux:API). Banks usually post new charges a few times a day, so checking every hour catches them soonest.")),
      h("section", { class: "card" }, h("div", { class: "sec" }, "Accent color"),
        h("div", { class: "swatches" }, Object.entries(ACCENTS).map(([k, a]) => h("button", { class: "sw" + ((cfg.accent || "ember") === k ? " on" : ""), "aria-label": a[0], style: `background:${a[1]}`, onclick: () => save({ accent: k }) }))),
        h("div", { class: "sec", style: "margin-top:18px" }, "Money-left color"),
        h("div", { class: "row2" }, Object.entries(POSITIVES).map(([k, p]) => h("button", { class: "btn", style: `justify-content:center;color:${p[1]};${(cfg.positive || "green") === k ? `border-color:${p[1]}` : ""}`, onclick: () => save({ positive: k }) }, p[0]))),
        h("div", { style: "margin-top:12px" },
          toggle("Background gradient", "glow", cfg.glow === true),
          toggle("Target progress bars", "bars", cfg.bars !== false),
          h("div", { class: "li" }, h("span", {}, "Log out"), h("button", { class: "btn", onclick: run(async () => { await api("/api/logout", "POST"); location.href = "/login"; }) }, "Log out")))))));
});

async function openPlaid(reconnectId) {
  if (typeof Plaid === "undefined") return toast("Plaid Link didn't load. Check your connection.");
  const { link_token } = await api("/api/link-token" + (reconnectId ? `?item_id=${encodeURIComponent(reconnectId)}` : ""), "POST").catch((e) => (toast(e.message), {}));
  if (!link_token) return;
  Plaid.create({
    token: link_token,
    onSuccess: run(async (publicToken, meta) => {
      if (reconnectId) { await api(`/api/items/${encodeURIComponent(reconnectId)}/reconnected`, "POST"); toast("Reconnected."); }
      else {
        toast("Linked. Pulling transactions…");
        const r = await api("/api/items", "POST", { public_token: publicToken, institution: meta?.institution?.name || "Bank" });
        toast(r.transactions ? `Imported ${r.transactions} transactions.` : "Linked. Your bank is still preparing history; check back in a minute.");
      }
      await loadCats(); await loadAccounts(); route();
    }),
  }).open();
}

// ================================================================ boot
(async () => {
  try { state.settings = await api("/api/settings"); } catch { return; }
  applyTheme();
  loadAccounts().catch(() => {});
  route();
})();
