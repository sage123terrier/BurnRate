"use strict";
/* BurnRate front end: plain JS, no build step. Views: plan, tx, reports, settings. */

// ---------------------------------------------------------------- helpers
const $ = (sel) => document.querySelector(sel);
const fmt = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const money = (n) => fmt.format(n || 0).replace("-", "−");
const short = (n) => "$" + Math.round(Math.abs(n)).toLocaleString("en-US");
const todayMonth = () => new Date().toISOString().slice(0, 7);
const addMonths = (m, n) => { const d = new Date(+m.slice(0, 4), +m.slice(5, 7) - 1 + n, 1); return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0"); };
const monthName = (m, long = true) => new Date(+m.slice(0, 4), +m.slice(5, 7) - 1, 1).toLocaleDateString("en-US", { month: long ? "long" : "short", year: long ? "numeric" : undefined });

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
  t.replaceChildren(h("span", {}, msg), action && h("button", { onclick: () => { t.classList.add("hidden"); onAction(); } }, action));
  t.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), action ? 7000 : 3500);
}
const run = (fn) => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message); } };

// ---------------------------------------------------------------- theme
const ACCENTS = {
  ember: ["Ember", "#EA580C", "#C2410C", "#FB923C", "234,88,12"], ocean: ["Ocean", "#0EA5E9", "#0369A1", "#38BDF8", "14,165,233"],
  violet: ["Violet", "#8B5CF6", "#6D28D9", "#A78BFA", "139,92,246"], rose: ["Rose", "#F43F5E", "#BE123C", "#FB7185", "244,63,94"],
  gold: ["Gold", "#EAB308", "#A16207", "#FACC15", "234,179,8"], mint: ["Mint", "#10B981", "#047857", "#34D399", "16,185,129"],
};
const POSITIVES = { green: ["Green", "#4ADE80", "#10251A", "#1F4D30"], teal: ["Teal", "#2DD4BF", "#0C2624", "#134E4A"], sky: ["Sky", "#7DD3FC", "#0C1F2C", "#164E63"] };
function applyTheme() {
  const st = document.documentElement.style, cfg = state.settings;
  const a = ACCENTS[cfg.accent] || ACCENTS.ember, p = POSITIVES[cfg.positive] || POSITIVES.green;
  [["--accent", a[1]], ["--accent-btn", a[2]], ["--accent-text", a[3]], ["--accent-rgb", a[4]],
   ["--pos", p[1]], ["--pos-bg", p[2]], ["--pos-border", p[3]]].forEach(([k, v]) => st.setProperty(k, v));
  document.documentElement.classList.toggle("no-glow", cfg.glow === false);
}
const chartRamp = () => [getComputedStyle(document.documentElement).getPropertyValue("--accent").trim(), "#FDBA74", "#A8A29E", "#78716C", "#57534E"];

// ---------------------------------------------------------------- state & routing
const state = { view: "plan", month: todayMonth(), plan: null, cats: null, settings: {}, tx: { filter: "all", q: "" }, span: "year" };

async function loadCats() { state.cats = await api("/api/categories"); }
function catOptions(selected, { includeSpecial = true, placeholder } = {}) {
  const { groups, categories } = state.cats;
  const opts = placeholder ? [h("option", { value: "" }, placeholder)] : [];
  if (includeSpecial) for (const c of categories.filter((c) => c.kind !== "budget")) opts.push(h("option", { value: c.id, selected: c.id === selected }, c.name));
  for (const g of groups) {
    const kids = categories.filter((c) => c.group_id === g.id && c.kind === "budget")
      .map((c) => h("option", { value: c.id, selected: c.id === selected }, c.name));
    if (kids.length) opts.push(h("optgroup", { label: g.name }, kids));
  }
  return opts;
}

function route() {
  state.view = (location.hash.slice(1) || "plan").split("?")[0];
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("on", a.dataset.v === state.view));
  closeSheet();
  ({ plan: viewPlan, tx: viewTx, reports: viewReports, settings: viewSettings }[state.view] || viewPlan)();
}
window.addEventListener("hashchange", route);

// ---------------------------------------------------------------- plan
const viewPlan = run(async () => {
  const p = state.plan = await api(`/api/plan?month=${state.month}`);
  const view = $("#view");
  const neg = p.ready_to_assign < 0;
  view.replaceChildren(
    h("div", { class: "top" },
      h("div", { style: "display:flex;align-items:center;gap:4px" },
        h("button", { class: "btn icon", "aria-label": "Previous month", onclick: () => { state.month = addMonths(state.month, -1); viewPlan(); } }, "‹"),
        h("h1", { style: "margin:0 8px;min-width:170px;text-align:center" }, monthName(state.month)),
        h("button", { class: "btn icon", "aria-label": "Next month", onclick: () => { state.month = addMonths(state.month, 1); viewPlan(); } }, "›")),
      h("div", { style: "display:flex;gap:8px" },
        h("button", { class: "btn", onclick: run(async () => { state.plan = await api(`/api/plan/${state.month}/auto-assign`, "POST"); viewPlan(); toast("Assigned what your targets need."); }) }, "Auto-assign"),
        h("button", { class: "btn", onclick: addGroupSheet }, "+ Group"))),
    h("div", { class: "rta" + (neg ? " neg" : ""), style: "margin-bottom:12px" },
      h("div", {}, h("div", { class: "amt num" }, money(p.ready_to_assign)),
        h("div", { class: "small", style: "font-weight:500" }, neg ? "Assigned more than you have. Take some back." : "Ready to Assign")),
      p.uncategorized ? h("a", { href: "#tx", class: "small", onclick: () => { state.tx.filter = "none"; } }, `${p.uncategorized} uncategorized`) : null),
    h("div", { class: "ptable" },
      h("div", { class: "ghead", style: "border-top:0" }, h("span", {}, "Category"), h("span", { class: "a" }, "Assigned"), h("span", { class: "b" }, "Activity"), h("span", {}, "Available")),
      p.groups.filter((g) => !g.hidden || g.categories.some((c) => c.available)).map((g) => [
        h("div", { class: "ghead" },
          h("button", { onclick: () => groupSheet(g) }, g.name, " ✎"),
          h("span", { class: "a num" }, money(g.assigned)), h("span", { class: "b num" }, money(g.activity)), h("span", { class: "num" }, money(g.available))),
        g.categories.filter((c) => !c.hidden).map(planRow),
      ])));
});

function planRow(c) {
  const t = c.target;
  let sub = null;
  if (c.status === "over") sub = h("div", { class: "sub over" }, "Overspent. Cover it.");
  else if (c.needed > 0) sub = h("div", { class: "sub", style: "color:var(--warn)" }, `${money(c.needed)} more needed`);
  else if (t && t.type === "by_date") sub = h("div", { class: "sub muted" }, `${money(c.available)} of ${money(t.amount)} by ${monthName(t.date.slice(0, 7), false)}`);
  const bar = t ? h("div", { class: "bar" + (c.needed > 0 ? " under" : t.type === "by_date" ? " goal" : "") }, h("div", { style: `width:${Math.round(c.progress * 100)}%` })) : null;
  const input = h("input", { class: "assign num", value: c.assigned.toFixed(2), inputmode: "decimal", "aria-label": `${c.name} assigned`,
    onclick: (e) => e.stopPropagation(), onkeydown: (e) => { if (e.key === "Enter") e.target.blur(); },
    onchange: run(async (e) => { await api(`/api/plan/${state.month}/${c.id}`, "PUT", { amount: parseMoney(e.target.value) }); viewPlan(); }) });
  return h("div", { class: "prow", onclick: () => categorySheet(c.id) },
    h("div", { style: "min-width:0" }, h("div", { style: "font-weight:500" }, c.name), sub, bar),
    h("div", { class: "a" }, input), h("div", { class: "b num muted" }, money(c.activity)),
    h("span", { class: `pill num ${c.status}` }, money(c.available)));
}
const parseMoney = (v) => { const n = parseFloat(String(v).replace(/[^0-9.\-]/g, "")); return isNaN(n) ? 0 : n; };
const findCat = (id) => state.plan.groups.flatMap((g) => g.categories).find((c) => c.id === id);

// ---------------------------------------------------------------- sheets
function openSheet(...content) {
  const sh = $("#sheet");
  sh.replaceChildren(h("div", { class: "panel", onclick: (e) => e.stopPropagation() }, h("div", { class: "handle" }), content));
  sh.onclick = closeSheet;
  sh.classList.remove("hidden");
}
function closeSheet() { $("#sheet").classList.add("hidden"); }
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSheet(); });
const closeBtn = () => h("button", { class: "btn icon", "aria-label": "Close", onclick: closeSheet }, "✕");

const categorySheet = run(async (id) => {
  if (!state.cats) await loadCats();
  const c = findCat(id), t = c.target || {};
  const recent = await api(`/api/transactions?month=${state.month}&category_id=${id}&limit=6`);
  const others = state.plan.groups.flatMap((g) => g.categories).filter((x) => x.id !== id);
  const afterSave = async () => { await loadCats(); await viewPlan(); categorySheet(id); };
  const ttype = h("select", { class: "field" }, [["", "No target"], ["monthly", "Need this much every month"], ["by_date", "Save this much by a date"], ["balance", "Keep this balance"]]
    .map(([v, l]) => h("option", { value: v, selected: (t.type || "") === v }, l)));
  const tamt = h("input", { class: "field num", inputmode: "decimal", placeholder: "Amount", value: t.amount ?? "" });
  const tdate = h("input", { class: "field", type: "month", value: t.date ? t.date.slice(0, 7) : addMonths(state.month, 3) });
  const syncTarget = () => tdate.parentElement.classList.toggle("hidden", ttype.value !== "by_date");
  ttype.onchange = syncTarget;
  const moveAmt = h("input", { class: "field num", inputmode: "decimal", placeholder: "Amount", value: c.available < 0 ? (-c.available).toFixed(2) : "" });
  const moveOther = h("select", { class: "field" }, h("option", { value: "" }, "Ready to Assign"), others.map((o) => h("option", { value: o.id }, `${o.name} (${money(o.available)})`)));
  const move = (dir) => run(async () => {
    const amount = parseMoney(moveAmt.value), other = moveOther.value ? +moveOther.value : null;
    if (amount <= 0) return toast("Enter an amount.");
    await api(`/api/plan/${state.month}/move`, "POST", dir === "in" ? { from_id: other, to_id: id, amount } : { from_id: id, to_id: other, amount });
    await afterSave();
  });
  const deleteTo = h("select", { class: "field" }, others.map((o) => h("option", { value: o.id }, o.name)));

  openSheet(
    h("div", { style: "display:flex;gap:10px;align-items:center" },
      h("input", { class: "title-input", value: c.name, "aria-label": "Category name",
        onchange: run(async (e) => { await api(`/api/categories/${id}`, "PATCH", { name: e.target.value.trim() }); await loadCats(); viewPlan(); toast("Renamed."); }) }),
      closeBtn()),
    h("div", { class: "stats" },
      h("div", {}, h("span", { class: "small muted" }, "Assigned"), h("b", { class: "num" }, money(c.assigned))),
      h("div", {}, h("span", { class: "small muted" }, "Activity"), h("b", { class: "num" }, money(c.activity))),
      h("div", { style: c.available < 0 ? "background:var(--over-bg)" : "" }, h("span", { class: "small muted" }, "Available"), h("b", { class: "num " + (c.available < 0 ? "over" : "pos") }, money(c.available)))),
    h("div", {}, h("label", { class: "lbl" }, "Assigned this month"),
      h("div", { class: "row2" },
        h("input", { class: "field num", inputmode: "decimal", value: c.assigned.toFixed(2), id: "assignIn" }),
        h("button", { class: "btn primary", style: "flex:0 0 auto", onclick: run(async () => { await api(`/api/plan/${state.month}/${id}`, "PUT", { amount: parseMoney($("#assignIn").value) }); await afterSave(); }) }, "Save"))),
    h("div", {}, h("h3", { class: "sec" }, "Move money"),
      h("div", { class: "row2" }, moveAmt, moveOther),
      h("div", { class: "row2", style: "margin-top:8px" },
        h("button", { class: "btn" + (c.available < 0 ? " primary" : ""), onclick: move("in") }, c.available < 0 ? "Cover overspending" : "Move in"),
        h("button", { class: "btn", onclick: move("out") }, "Move out"))),
    h("div", {}, h("h3", { class: "sec" }, "Target"),
      h("div", { class: "stack", style: "gap:8px" }, ttype, tamt, h("div", {}, tdate),
        h("button", { class: "btn", onclick: run(async () => {
          await api(`/api/categories/${id}`, "PATCH", ttype.value
            ? { target_type: ttype.value, target_amount: parseMoney(tamt.value), target_date: ttype.value === "by_date" ? tdate.value + "-01" : null }
            : { target_type: null, target_amount: null, target_date: null });
          await afterSave(); toast("Target saved.");
        }) }, "Save target"))),
    h("div", {}, h("h3", { class: "sec" }, "This month"),
      recent.length ? recent.map((r) => h("div", { class: "li" }, h("span", {}, `${titleCase(r.merchant)} · ${shortDate(r.date)}`), h("span", { class: "num", style: "font-weight:600" }, money(r.amount))))
        : h("div", { class: "small muted" }, "No transactions yet."),
      recent.length ? h("div", { class: "li" }, h("a", { href: "#tx", onclick: () => { state.tx.filter = "cat:" + id; } }, "See all")) : null),
    h("div", {}, h("h3", { class: "sec" }, "Hide or delete"),
      h("div", { class: "row2" },
        h("button", { class: "btn", onclick: run(async () => { await api(`/api/categories/${id}`, "PATCH", { hidden: true }); closeSheet(); viewPlan(); toast("Hidden.", "Undo", run(async () => { await api(`/api/categories/${id}`, "PATCH", { hidden: false }); viewPlan(); })); }) }, "Hide"),
        h("button", { class: "btn danger", onclick: run(async () => {
          if (!confirm(`Delete "${c.name}"? Its transactions, rules and assigned money move to "${deleteTo.selectedOptions[0].text}".`)) return;
          await api(`/api/categories/${id}?move_to=${deleteTo.value}`, "DELETE"); await loadCats(); closeSheet(); viewPlan(); toast("Deleted.");
        }) }, "Delete")),
      h("label", { class: "lbl", style: "margin-top:8px" }, "When deleting, move everything into"), deleteTo));
  syncTarget();
});

function groupSheet(g) {
  const name = h("input", { class: "field", value: g.name });
  const newCat = h("input", { class: "field", placeholder: "New category name" });
  openSheet(
    h("div", { style: "display:flex;justify-content:space-between;align-items:center" }, h("h2", { style: "font-size:20px" }, "Edit group"), closeBtn()),
    h("div", {}, h("label", { class: "lbl" }, "Group name"), h("div", { class: "row2" }, name,
      h("button", { class: "btn primary", style: "flex:0 0 auto", onclick: run(async () => { await api(`/api/groups/${g.id}`, "PATCH", { name: name.value.trim() }); closeSheet(); viewPlan(); }) }, "Rename"))),
    h("div", {}, h("label", { class: "lbl" }, "Add a category to this group"), h("div", { class: "row2" }, newCat,
      h("button", { class: "btn primary", style: "flex:0 0 auto", onclick: run(async () => { if (!newCat.value.trim()) return; await api("/api/categories", "POST", { group_id: g.id, name: newCat.value.trim() }); await loadCats(); closeSheet(); viewPlan(); }) }, "Add"))),
    g.categories.some((c) => c.hidden) ? h("div", {}, h("h3", { class: "sec" }, "Hidden categories"),
      g.categories.filter((c) => c.hidden).map((c) => h("div", { class: "li" }, h("span", {}, c.name),
        h("button", { class: "btn", onclick: run(async () => { await api(`/api/categories/${c.id}`, "PATCH", { hidden: false }); closeSheet(); viewPlan(); }) }, "Show")))) : null,
    h("div", { class: "row2" },
      h("button", { class: "btn", onclick: run(async () => { await api(`/api/groups/${g.id}`, "PATCH", { hidden: !g.hidden }); closeSheet(); viewPlan(); }) }, g.hidden ? "Show group" : "Hide group"),
      h("button", { class: "btn danger", onclick: run(async () => { if (!confirm(`Delete group "${g.name}"?`)) return; await api(`/api/groups/${g.id}`, "DELETE"); closeSheet(); viewPlan(); }) }, "Delete group")));
}
function addGroupSheet() {
  const name = h("input", { class: "field", placeholder: "e.g. Goals" });
  openSheet(h("div", { style: "display:flex;justify-content:space-between;align-items:center" }, h("h2", { style: "font-size:20px" }, "New category group"), closeBtn()),
    name, h("button", { class: "btn primary", onclick: run(async () => { if (!name.value.trim()) return; await api("/api/groups", "POST", { name: name.value.trim() }); closeSheet(); viewPlan(); }) }, "Create group"));
  name.focus();
}

// ---------------------------------------------------------------- transactions
const titleCase = (s) => s.toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase());
const shortDate = (d) => new Date(d + "T00:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" });
function dayLabel(d) {
  const t = new Date(); t.setHours(0, 0, 0, 0);
  const diff = Math.round((t - new Date(d + "T00:00:00")) / 864e5);
  return diff === 0 ? "Today" : diff === 1 ? "Yesterday" : shortDate(d);
}

const viewTx = run(async () => {
  if (!state.cats) await loadCats();
  const f = state.tx, p = new URLSearchParams({ days: 3650, limit: 500 });
  if (f.filter === "none") p.set("uncategorized", "true");
  else if (f.filter.startsWith("cat:")) p.set("category_id", f.filter.slice(4));
  else if (f.filter.startsWith("acct:")) p.set("account_id", f.filter.slice(5));
  if (f.q) p.set("q", f.q);
  const [rows, accounts] = await Promise.all([api("/api/transactions?" + p), api("/api/accounts")]);
  const unc = f.filter === "none" ? rows.length : null;
  const chip = (key, label, extra = "") => h("button", { class: `chip ${f.filter === key ? "on" : ""} ${extra}`, onclick: () => { f.filter = key; viewTx(); } }, label);
  const search = h("input", { class: "field", type: "search", placeholder: "Search payees and memos", value: f.q, "aria-label": "Search" });
  let timer; search.oninput = () => { clearTimeout(timer); timer = setTimeout(() => { f.q = search.value.trim(); viewTx().then(() => { const el = $("#view input[type=search]"); el.focus(); el.setSelectionRange(99, 99); }); }, 300); };
  const list = h("div", { class: "card", style: "padding:0;overflow:hidden" });
  let last = null;
  for (const t of rows) {
    if (t.date !== last) { list.append(h("div", { class: "day" }, dayLabel(t.date))); last = t.date; }
    list.append(txRow(t));
  }
  if (!rows.length) list.append(h("p", { class: "muted", style: "padding:16px;margin:0" }, f.q || f.filter !== "all" ? "Nothing matches." : "No transactions yet. Link a bank under Accounts."));
  $("#view").replaceChildren(
    h("div", { class: "top" }, h("h1", {}, "Transactions"),
      h("button", { class: "btn", onclick: run(async (e) => { e.target.disabled = true; const r = await api("/api/sync", "POST"); e.target.disabled = false;
        toast(Object.values(r).some((v) => typeof v === "string") ? "Some banks need reconnecting (see Accounts)." : "Up to date."); viewTx(); }) }, "Sync")),
    h("div", { class: "stack" }, search,
      h("div", { class: "chips" }, chip("all", "All"), chip("none", unc === null ? "Uncategorized" : `Uncategorized · ${unc}`, "alert"),
        f.filter.startsWith("cat:") ? chip(f.filter, (state.cats.categories.find((c) => "cat:" + c.id === f.filter) || {}).name || "Category") : null,
        accounts.filter((a) => a.item_id || a.id === "manual").map((a) => chip("acct:" + a.id, a.last_four ? `••${a.last_four}` : a.name))),
      list),
    h("button", { class: "fab", "aria-label": "Add transaction", onclick: addTxSheet }, h("span", { style: "font-size:28px;line-height:1" }, "+")));
});

function txRow(t) {
  const isIn = t.amount > 0;
  return h("div", { class: "tx" },
    h("div", { class: "av" + (t.kind === "income" ? " in" : "") }, t.merchant.replace(/[^A-Z0-9]/gi, "").slice(0, 1) || "?"),
    h("div", { style: "flex:1;min-width:0" },
      h("div", { class: "m" }, titleCase(t.merchant), t.status === "pending" ? h("span", { class: "badge" }, "Pending") : null),
      h("button", { class: "tag" + (t.category_id ? "" : " none"), onclick: () => pickerSheet(t) }, t.category || "Choose category"),
      t.memo ? h("span", { class: "small muted", style: "margin-left:8px" }, t.memo) : null),
    h("div", { class: "num", style: `font-weight:600;${isIn ? "color:var(--pos)" : ""}` }, (isIn ? "+" : "") + money(t.amount)));
}

function pickerSheet(t) {
  const { groups, categories } = state.cats;
  const always = h("button", { class: "switch", role: "switch", "aria-checked": "false", "aria-label": `Always use for ${titleCase(t.merchant)}`,
    onclick: () => always.setAttribute("aria-checked", String(always.getAttribute("aria-checked") !== "true")) });
  const pick = (c) => run(async () => {
    const all = always.getAttribute("aria-checked") === "true";
    await api(`/api/transactions/${encodeURIComponent(t.id)}`, "PATCH", { category_id: c.id, apply_to_merchant: all });
    closeSheet(); viewTx(); toast(all ? `All ${titleCase(t.merchant)} charges now go to ${c.name}.` : `Moved to ${c.name}.`);
  });
  const opt = (c) => h("button", { class: "opt" + (c.id === t.category_id ? " on" : ""), "data-name": c.name.toLowerCase(), onclick: pick(c) },
    h("span", {}, c.name), c.id === t.category_id ? h("span", { "aria-hidden": "true" }, "✓") : null);
  const sections = [
    h("div", { class: "optsec" }, h("div", { class: "optg" }, "Special"), categories.filter((c) => c.kind !== "budget").map(opt)),
    groups.map((g) => {
      const kids = categories.filter((c) => c.group_id === g.id && c.kind === "budget" && !c.hidden);
      return kids.length ? h("div", { class: "optsec" }, h("div", { class: "optg" }, g.name), kids.map(opt)) : null;
    }),
  ];
  const list = h("div", { class: "opts" }, sections);
  const search = h("input", { class: "field", type: "search", placeholder: "Find a category", "aria-label": "Find a category",
    oninput: () => {
      const q = search.value.trim().toLowerCase();
      list.querySelectorAll(".opt").forEach((o) => o.classList.toggle("hidden", !!q && !o.dataset.name.includes(q)));
      list.querySelectorAll(".optsec").forEach((sec) => sec.classList.toggle("hidden", !sec.querySelector(".opt:not(.hidden)")));
    } });
  openSheet(
    h("div", { style: "display:flex;justify-content:space-between;align-items:center;gap:10px" },
      h("div", { style: "min-width:0" }, h("h2", { style: "font-size:18px" }, titleCase(t.merchant)),
        h("div", { class: "small muted" }, `${shortDate(t.date)} · ${money(t.amount)} · ${t.account}`)), closeBtn()),
    search, list,
    h("div", { class: "li", style: "align-items:center" }, h("span", {}, `Always use for ${titleCase(t.merchant)}`), always),
    h("input", { class: "field", placeholder: "Memo (optional)", value: t.memo || "", "aria-label": "Memo",
      onchange: run(async (e) => { await api(`/api/transactions/${encodeURIComponent(t.id)}`, "PATCH", { memo: e.target.value }); toast("Memo saved."); viewTx(); }) }),
    t.manual ? h("button", { class: "btn danger", onclick: run(async () => { await api(`/api/transactions/${encodeURIComponent(t.id)}`, "DELETE"); closeSheet(); viewTx(); }) }, "Delete transaction") : null);
}

const addTxSheet = run(async () => {
  if (!state.cats) await loadCats();
  const date = h("input", { class: "field", type: "date", value: new Date().toISOString().slice(0, 10) });
  const payee = h("input", { class: "field", placeholder: "Payee" });
  const amount = h("input", { class: "field num", inputmode: "decimal", placeholder: "0.00" });
  const dir = h("select", { class: "field" }, h("option", { value: "-1" }, "Money out"), h("option", { value: "1" }, "Money in"));
  const cat = h("select", { class: "field" }, catOptions(null, { placeholder: "Category" }));
  const memo = h("input", { class: "field", placeholder: "Memo (optional)" });
  openSheet(h("div", { style: "display:flex;justify-content:space-between;align-items:center" }, h("h2", { style: "font-size:20px" }, "Add transaction"), closeBtn()),
    payee, h("div", { class: "row2" }, amount, dir), h("div", { class: "row2" }, date, cat), memo,
    h("button", { class: "btn primary", onclick: run(async () => {
      if (!payee.value.trim() || !parseMoney(amount.value)) return toast("Add a payee and amount.");
      await api("/api/transactions", "POST", { date: date.value, payee: payee.value.trim(), amount: Math.abs(parseMoney(amount.value)) * +dir.value,
        category_id: cat.value ? +cat.value : null, memo: memo.value || null });
      closeSheet(); viewTx(); toast("Added.");
    }) }, "Add"));
  payee.focus();
});

// ---------------------------------------------------------------- reports
const viewReports = run(async () => {
  const r = await api(`/api/reports?span=${state.span}`);
  const ramp = chartRamp();
  const spanChip = (k, l) => h("button", { class: "chip" + (state.span === k ? " on" : ""), onclick: () => { state.span = k; viewReports(); } }, l);
  const label = { month: "this month", year: "this year", all: "all time" }[state.span];
  const kpi = (k, v, sub, cls = "") => h("div", { class: "card kpi", style: "flex:1 1 160px" }, h("div", { class: "small muted" }, k), h("div", { class: "v num " + cls }, v), h("div", { class: "small muted" }, sub));
  const cats = r.by_category.slice(0, 4);
  const rest = r.by_category.slice(4).reduce((a, c) => a + c.total, 0);
  if (rest > 0) cats.push({ name: "Everything else", total: rest });
  const f = r.facts;

  $("#view").replaceChildren(
    h("div", { class: "top" }, h("h1", {}, "Reports"), h("div", { class: "chips" }, spanChip("month", "This month"), spanChip("year", "This year"), spanChip("all", "All time"))),
    h("div", { class: "grid" },
      kpi(`Spent ${label}`, short(r.spent), `${money(f.avg_day)} a day`),
      kpi(`Income ${label}`, short(r.income), r.income ? `${Math.round(Math.max(0, r.kept) / r.income * 100)}% kept` : "None yet"),
      kpi("Kept", (r.kept < 0 ? "−" : "") + short(r.kept), r.kept < 0 ? "spent more than came in" : "came in, didn't go out", r.kept < 0 ? "over" : "pos"),
      kpi("Net worth", (r.net_worth < 0 ? "−" : "") + short(r.net_worth), "across linked accounts"),

      h("section", { class: "card", style: "flex:2 1 520px" }, h("div", { style: "display:flex;justify-content:space-between" }, h("h2", {}, "Money in vs money out"),
          h("span", { class: "small muted" }, h("span", { class: "dot", style: "display:inline-block;background:var(--text2);margin-right:4px" }), "In  ", h("span", { class: "dot", style: "display:inline-block;background:var(--accent);margin:0 4px 0 10px" }), "Out")),
        inOutChart(r.inout)),
      h("section", { class: "card" }, h("h2", {}, "Where it went"), donut(cats, r.spent, ramp),
        cats.map((c, i) => h("div", { class: "legend" }, h("span", { class: "dot", style: `background:${ramp[i]}` }), h("span", { style: "flex:1" }, c.name),
          h("span", { class: "muted" }, r.spent ? Math.round(c.total / r.spent * 100) + "%" : ""), h("span", { class: "num", style: "font-weight:600;width:70px;text-align:right" }, short(c.total))))),
      h("section", { class: "card", style: "flex:2 1 520px" }, h("div", { style: "display:flex;justify-content:space-between" }, h("h2", {}, "Every day"), h("span", { class: "small muted" }, "darker = more spent")), heatmap(r.daily, r.start)),
      h("section", { class: "card" }, h("h2", {}, "By day of the week"), weekdayChart(r.weekday), f.priciest_day ? h("div", { class: "small muted", style: "margin-top:10px" }, `${f.priciest_day} cost you the most.`) : null),
      h("section", { class: "card" }, h("h2", {}, "Net worth"), lineChart(r.net_worth_series)),
      h("section", { class: "card" }, h("h2", {}, "Category trends"), r.trends.map((t) => trendRow(t))),
      h("section", { class: "card" }, h("h2", {}, "Top merchants"), r.merchants.map((m) => h("div", { style: "margin-top:10px" },
        h("div", { style: "display:flex;justify-content:space-between;font-size:13px" }, h("span", {}, titleCase(m.name), h("span", { class: "muted" }, ` · ${m.visits} visits`)), h("b", { class: "num" }, short(m.total))),
        h("div", { class: "bar" }, h("div", { style: `width:${Math.round(m.total / r.merchants[0].total * 100)}%;background:var(--accent)` }))))),
      h("section", { class: "card", style: "flex:1 1 100%" }, h("h2", {}, "Useless but fun"),
        h("div", { style: "display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));column-gap:28px;margin-top:6px" },
          fact(money(f.coffee_total), `on coffee, ${f.coffee_count} visits. That's about ${Math.round(f.coffee_total / 5)} lattes.`),
          fact(`${f.best_streak} days`, `your longest stretch without spending anything. Current streak: ${f.current_streak}.`),
          f.biggest ? fact(short(f.biggest.amount), `biggest single charge: ${titleCase(f.biggest.merchant)} on ${shortDate(f.biggest.date)}.`) : null,
          f.common_count > 1 ? fact(money(f.common_amount), `your most common charge (${f.common_count} times). You know what it was.`) : null))));
});
const fact = (big, text) => h("div", { class: "fact" }, h("b", { class: "num" }, big), h("span", {}, text));

function donut(items, total, ramp) {
  const C = 2 * Math.PI * 15.9;
  let off = 0;
  const arcs = items.map((it, i) => { const len = total ? it.total / total * C : 0; const a = s("circle", { cx: 21, cy: 21, r: 15.9, fill: "none", stroke: ramp[i], "stroke-width": 5,
    "stroke-dasharray": `${Math.max(0, len - 0.4)} ${C}`, "stroke-dashoffset": -off }); off += len; return a; });
  return h("div", { style: "position:relative;width:150px;height:150px;margin:12px auto" },
    s("svg", { viewBox: "0 0 42 42", width: 150, height: 150, style: "transform:rotate(-90deg)", role: "img", "aria-label": "Spending by category" },
      s("circle", { cx: 21, cy: 21, r: 15.9, fill: "none", stroke: "#2A2724", "stroke-width": 5 }), arcs),
    h("div", { style: "position:absolute;inset:0;display:grid;place-items:center;text-align:center" }, h("div", {}, h("div", { class: "small muted" }, "Spent"), h("b", { class: "num" }, short(total)))));
}
function inOutChart(rows) {
  const max = Math.max(1, ...rows.flatMap((r) => [r.in, r.out]));
  return [h("div", { class: "cols" }, rows.map((r) => h("div", { title: `${monthName(r.month, false)}: in ${money(r.in)}, out ${money(r.out)}` },
      h("span", { style: `height:${r.in / max * 100}%;background:var(--text2)` }), h("span", { style: `height:${r.out / max * 100}%;background:var(--accent)` })))),
    h("div", { class: "xl" }, rows.map((r) => h("span", {}, monthName(r.month, false))))];
}
function weekdayChart(vals) {
  const max = Math.max(1, ...vals), top = vals.indexOf(Math.max(...vals));
  return [h("div", { class: "cols", style: "height:130px" }, vals.map((v, i) => h("div", { title: `${money(v)} on an average day` },
      h("span", { style: `width:70%;height:${v / max * 100}%;background:${i === top ? "var(--accent)" : "#3A3633"}` })))),
    h("div", { class: "xl" }, ["M", "T", "W", "T", "F", "S", "S"].map((d) => h("span", {}, d)))];
}
function heatmap(daily, start) {
  const vals = Object.values(daily).sort((a, b) => a - b);
  const q = (p) => vals[Math.floor(p * (vals.length - 1))] || 0;
  const cuts = [q(0.25), q(0.5), q(0.8)];
  const colors = ["#262320", "rgba(var(--accent-rgb),.25)", "rgba(var(--accent-rgb),.5)", "var(--accent)", "#FDBA74"];
  const d = new Date(start + "T00:00:00"), end = new Date();
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7)); // start on a Monday
  const cells = [];
  for (; d <= end; d.setDate(d.getDate() + 1)) {
    const key = d.toISOString().slice(0, 10), v = daily[key] || 0;
    const lvl = !v ? 0 : v <= cuts[0] ? 1 : v <= cuts[1] ? 2 : v <= cuts[2] ? 3 : 4;
    cells.push(h("i", { style: `background:${colors[lvl]}`, title: `${shortDate(key)}: ${money(v)}` }));
  }
  return h("div", { class: "heat" }, cells);
}
function lineChart(series) {
  if (!series.length) return h("p", { class: "muted small" }, "Link an account to see this.");
  const vals = series.map((p) => p.value), mn = Math.min(...vals), mx = Math.max(...vals), span = mx - mn || 1;
  const pts = vals.map((v, i) => `${(i / (vals.length - 1)) * 300},${110 - ((v - mn) / span) * 95}`).join(" ");
  return [s("svg", { viewBox: "0 0 300 120", width: "100%", height: 140, preserveAspectRatio: "none", role: "img", "aria-label": "Net worth over the last 12 months", style: "margin-top:12px;display:block" },
      s("polygon", { points: `0,118 ${pts} 300,118`, fill: "var(--pos-bg)" }),
      s("polyline", { points: pts, fill: "none", stroke: "var(--pos)", "stroke-width": 2.5, "stroke-linejoin": "round", "vector-effect": "non-scaling-stroke" })),
    h("div", { style: "display:flex;justify-content:space-between", class: "small muted" }, h("span", {}, `${monthName(series[0].month, false)} ${money(vals[0])}`), h("span", {}, `${monthName(series.at(-1).month, false)} ${money(vals.at(-1))}`))];
}
function trendRow(t) {
  const v = t.values, mx = Math.max(...v), mn = Math.min(...v), span = mx - mn || 1;
  // last full month vs the average of the months before it (the current month is still in progress)
  const prior = v.slice(0, -2), avg = prior.reduce((a, b) => a + b, 0) / Math.max(1, prior.length);
  const delta = avg ? Math.round((v.at(-2) - avg) / avg * 100) : 0;
  return h("div", { class: "li", style: "align-items:center" }, h("span", { style: "flex:1" }, t.name),
    s("svg", { width: 90, height: 24, viewBox: "0 0 90 24", "aria-hidden": "true" },
      s("polyline", { points: v.map((x, i) => `${i * 15},${21 - ((x - mn) / span) * 18}`).join(" "), fill: "none", stroke: "var(--accent)", "stroke-width": 1.8, "stroke-linejoin": "round" })),
    h("b", { class: delta > 0 ? "over" : "pos", style: "width:48px;text-align:right" }, (delta > 0 ? "+" : "") + delta + "%"));
}

// ---------------------------------------------------------------- settings & accounts
const viewSettings = run(async () => {
  const [items, accounts] = await Promise.all([api("/api/items"), api("/api/accounts")]);
  const cfg = state.settings;
  const save = run(async (patch) => { Object.assign(cfg, patch); applyTheme(); viewSettings(); await api("/api/settings", "PUT", patch); });
  $("#view").replaceChildren(
    h("div", { class: "top" }, h("h1", {}, "Accounts & settings")),
    h("div", { class: "grid" },
      h("section", { class: "card" }, h("h3", { class: "sec" }, "Accounts"),
        accounts.filter((a) => a.item_id).map((a) => h("div", { class: "li" }, h("span", {}, `${a.name}${a.last_four ? " ••" + a.last_four : ""}`),
          h("b", { class: "num " + ((a.type === "credit" ? -a.balance : a.balance) < 0 ? "over" : "") }, a.balance == null ? "" : money(a.type === "credit" ? -a.balance : a.balance)))),
        items.map((it) => h("div", { class: "li", style: "align-items:center" },
          h("div", {}, h("div", {}, it.institution), h("div", { class: "small " + (it.status === "error" ? "over" : "muted") },
            it.status === "error" ? it.status_detail : it.last_synced_at ? "Synced " + new Date(it.last_synced_at).toLocaleString() : "Not synced yet")),
          h("div", { style: "display:flex;gap:6px" },
            it.status === "error" ? h("button", { class: "btn primary", onclick: () => openPlaid(it.id) }, "Reconnect") : null,
            h("button", { class: "btn danger", onclick: run(async () => {
              if (!confirm(`Remove ${it.institution}? Its data is deleted here and Plaid access is revoked. On Plaid's free Trial plan this does not free up a link slot.`)) return;
              await api(`/api/items/${encodeURIComponent(it.id)}`, "DELETE"); viewSettings();
            }) }, "Remove")))),
        h("button", { class: "btn primary", style: "margin-top:12px;width:100%", onclick: () => openPlaid() }, "+ Link a bank")),
      h("section", { class: "card" }, h("h3", { class: "sec" }, "Accent color"),
        h("div", { class: "swatches" }, Object.entries(ACCENTS).map(([k, a]) => h("button", { class: "sw" + ((cfg.accent || "ember") === k ? " on" : ""), "aria-label": a[0], style: `background:${a[1]}`, onclick: () => save({ accent: k }) }))),
        h("h3", { class: "sec", style: "margin-top:18px" }, "Money-left color"),
        h("div", { class: "row2" }, Object.entries(POSITIVES).map(([k, p]) => h("button", { class: "btn", style: `color:${p[1]};${(cfg.positive || "green") === k ? `border-color:${p[1]}` : ""}`, onclick: () => save({ positive: k }) }, p[0]))),
        h("div", { class: "li", style: "align-items:center;margin-top:14px" }, h("span", {}, "Background gradient"),
          h("button", { class: "switch", role: "switch", "aria-checked": String(cfg.glow !== false), "aria-label": "Background gradient", onclick: () => save({ glow: cfg.glow === false }) })),
        h("div", { class: "li", style: "align-items:center" }, h("span", {}, "Log out"), h("button", { class: "btn", onclick: run(async () => { await api("/api/logout", "POST"); location.href = "/login"; }) }, "Log out")))));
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
      route();
    }),
  }).open();
}

// ---------------------------------------------------------------- boot
(async () => {
  try { state.settings = await api("/api/settings"); } catch { /* login redirect */ return; }
  applyTheme();
  route();
})();
