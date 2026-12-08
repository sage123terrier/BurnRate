"use strict";

const COLORS = {
  "Dining": "#f59e0b",
  "Groceries": "#4ade80",
  "Transportation": "#60a5fa",
  "Shopping": "#f472b6",
  "Entertainment": "#a78bfa",
  "Bills & Utilities": "#22d3ee",
  "Subscriptions": "#fb7185",
  "Health": "#34d399",
  "Travel": "#facc15",
  "Education": "#818cf8",
  "Income": "#86efac",
  "Transfers & Payments": "#94a3b8",
  "Other": "#64748b",
};
const RANGE_LABEL = { 7: "Last 7 days", 30: "Last 30 days", 90: "Last 90 days", 365: "Last 12 months" };
const money = (n) => n.toLocaleString("en-US", { style: "currency", currency: "USD" });

const state = { days: 30, category: null, q: "", config: null, charts: {} };

// ---------- helpers ----------
async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: { "Content-Type": "application/json", "X-Requested-With": "budget-app", ...(opts.headers || {}) },
  });
  if (res.status === 401) { location.href = "/login"; throw new Error("logged out"); }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `Request failed (${res.status})`);
  return body;
}

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  Object.assign(node, props);
  for (const c of children) node.append(c);
  return node;
}

let toastTimer;
function toast(message, actionLabel, onAction) {
  const t = document.getElementById("toast");
  t.replaceChildren(el("span", { textContent: message }));
  if (actionLabel) {
    t.append(el("button", { textContent: actionLabel, onclick: () => { t.classList.add("hidden"); onAction(); } }));
  }
  t.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), actionLabel ? 7000 : 6000);
}

// ---------- charts ----------
Chart.defaults.color = "#8b92a1";
Chart.defaults.borderColor = "#262a33";
Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;

function drawDonut(data) {
  const ctx = document.getElementById("donut");
  state.charts.donut?.destroy();
  state.charts.donut = new Chart(ctx, {
    type: "doughnut",
    data: {
      labels: data.by_category.map((c) => c.category),
      datasets: [{
        data: data.by_category.map((c) => c.total),
        backgroundColor: data.by_category.map((c) => COLORS[c.category] || "#64748b"),
        borderWidth: 0,
      }],
    },
    options: {
      maintainAspectRatio: false, cutout: "68%",
      plugins: { legend: { display: false },
        tooltip: { callbacks: { label: (i) => ` ${i.label}: ${money(i.raw)}` } } },
      onClick: (_e, items) => { if (items.length) setCategory(data.by_category[items[0].index].category); },
    },
  });
}

function drawBars(data) {
  const ctx = document.getElementById("bars");
  state.charts.bars?.destroy();
  const series = state.category ? data.series.filter((s) => s.category === state.category) : data.series;
  state.charts.bars = new Chart(ctx, {
    type: "bar",
    data: {
      labels: data.labels,
      datasets: series.map((s) => ({
        label: s.category, data: s.values, backgroundColor: COLORS[s.category] || "#64748b",
        borderRadius: 3, maxBarThickness: 28,
      })),
    },
    options: {
      maintainAspectRatio: false,
      scales: {
        x: { stacked: true, grid: { display: false }, ticks: { maxRotation: 0, autoSkipPadding: 12 } },
        y: { stacked: true, ticks: { callback: (v) => "$" + v } },
      },
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { label: (i) => ` ${i.dataset.label}: ${money(i.raw)}` } },
      },
    },
  });
}

function drawLegend(data) {
  const ul = document.getElementById("legend");
  ul.replaceChildren();
  for (const c of data.by_category) {
    const pct = data.total ? Math.round((c.total / data.total) * 100) : 0;
    const dot = el("span", { className: "dot" });
    dot.style.background = COLORS[c.category] || "#64748b";
    const li = el("li", { onclick: () => setCategory(c.category) },
      dot, el("span", { className: "name", textContent: c.category }),
      el("span", { className: "pct", textContent: pct + "%" }),
      el("span", { className: "amt", textContent: money(c.total) }));
    if (state.category && state.category !== c.category) li.style.opacity = ".45";
    ul.append(li);
  }
}

// ---------- transactions ----------
function renderTransactions(rows) {
  const ul = document.getElementById("tx-list");
  ul.replaceChildren();
  document.getElementById("empty").classList.toggle("hidden", rows.length > 0);
  for (const t of rows) {
    const select = el("select", { className: t.edited ? "edited" : "", ariaLabel: "Category" });
    for (const c of state.config.categories) select.append(el("option", { value: c, textContent: c, selected: c === t.category }));
    select.addEventListener("change", () => changeCategory(t, select.value));

    const merchant = el("div", { className: "merchant", textContent: t.merchant });
    if (t.status === "pending") merchant.append(el("span", { className: "pending", textContent: "pending" }));
    const date = new Date(t.date + "T00:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" });
    const acct = t.last_four ? `${t.account} ••${t.last_four}` : t.account;

    ul.append(el("li", { className: "tx", title: t.description },
      merchant,
      el("div", { className: "amount" + (t.amount > 0 ? " in" : ""),
        textContent: (t.amount > 0 ? "+" : "") + money(Math.abs(t.amount)) }),
      el("div", { className: "meta", textContent: `${date} · ${acct}` }),
      select));
  }
}

async function changeCategory(t, category) {
  try {
    await api(`/api/transactions/${encodeURIComponent(t.id)}`,
      { method: "PATCH", body: JSON.stringify({ category, apply_to_merchant: false }) });
    await refresh();
    toast(`Moved to ${category}.`, `Always for ${t.merchant.slice(0, 18)}`, async () => {
      await api(`/api/transactions/${encodeURIComponent(t.id)}`,
        { method: "PATCH", body: JSON.stringify({ category, apply_to_merchant: true }) });
      await refresh();
      toast(`All ${t.merchant} charges now go to ${category}.`);
    });
  } catch (e) { toast(e.message); }
}

// ---------- bank links ----------
async function renderLinks() {
  const links = await api("/api/items");
  const ul = document.getElementById("links");
  ul.replaceChildren();
  const broken = links.filter((l) => l.status === "error");
  const banner = document.getElementById("banner");
  banner.classList.toggle("hidden", broken.length === 0);
  banner.textContent = broken.length ? `${broken[0].institution}: ${broken[0].status_detail}. Tap "Reconnect" below.` : "";

  if (!links.length) ul.append(el("li", { className: "muted", textContent: "None yet." }));
  for (const l of links) {
    const when = l.last_synced_at ? "Synced " + new Date(l.last_synced_at).toLocaleString() : "Not synced yet";
    const info = el("div", {}, el("div", { textContent: l.institution }),
      el("div", { className: l.status === "error" ? "status-error" : "muted small",
        textContent: l.status === "error" ? l.status_detail : when }));
    const buttons = el("div", { className: "actions" });
    if (l.status === "error") {
      buttons.append(el("button", { textContent: "Reconnect", onclick: () => openPlaid(l.id) }));
    }
    buttons.append(el("button", { className: "ghost", textContent: "Remove", onclick: () => {
      toast(`Remove ${l.institution}? Its data is deleted here and its Plaid access is revoked. ` +
            `On the free Trial plan this does not free up a link slot.`, "Remove", async () => {
        await api(`/api/items/${encodeURIComponent(l.id)}`, { method: "DELETE" });
        await refresh();
        toast("Removed.");
      });
    } }));
    ul.append(el("li", {}, info, buttons));
  }
}

async function openPlaid(reconnectItemId) {
  if (typeof Plaid === "undefined") { toast("Plaid Link didn't load. Check your connection."); return; }
  let token;
  try {
    const q = reconnectItemId ? `?item_id=${encodeURIComponent(reconnectItemId)}` : "";
    token = (await api(`/api/link-token${q}`, { method: "POST" })).link_token;
  } catch (e) { toast(e.message); return; }

  const handler = Plaid.create({
    token,
    onSuccess: async (publicToken, metadata) => {
      try {
        if (reconnectItemId) {
          await api(`/api/items/${encodeURIComponent(reconnectItemId)}/reconnected`, { method: "POST" });
          toast("Reconnected.");
        } else {
          toast("Linked. Pulling transactions…");
          const r = await api("/api/items", { method: "POST", body: JSON.stringify({
            public_token: publicToken,
            institution: (metadata.institution && metadata.institution.name) || "Bank",
          }) });
          toast(r.transactions ? `Imported ${r.transactions} transactions.`
            : "Linked. Your bank is still preparing history; tap Sync in a minute.");
        }
      } catch (e) { toast(e.message); }
      await refresh();
    },
  });
  handler.open();
}

// ---------- state ----------
function setCategory(cat) {
  state.category = state.category === cat ? null : cat;
  refresh();
}

async function refresh() {
  const params = new URLSearchParams({ days: state.days });
  if (state.category) params.set("category", state.category);
  if (state.q) params.set("q", state.q);
  const [spend, txs] = await Promise.all([
    api(`/api/spending?days=${state.days}`),
    api(`/api/transactions?${params}`),
  ]);
  const shownTotal = state.category
    ? (spend.by_category.find((c) => c.category === state.category)?.total || 0) : spend.total;
  document.getElementById("total").textContent = money(shownTotal);
  document.getElementById("range-label").textContent =
    (state.category ? state.category + " · " : "") + RANGE_LABEL[state.days];
  const chip = document.getElementById("clear-filter");
  chip.classList.toggle("hidden", !state.category);
  chip.textContent = state.category ? `${state.category} ✕` : "";
  drawDonut(spend);
  drawBars(spend);
  drawLegend(spend);
  renderTransactions(txs);
  await renderLinks();
}

async function init() {
  state.config = await api("/api/config");
  document.getElementById("ranges").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-days]");
    if (!b) return;
    document.querySelectorAll("#ranges button").forEach((x) => x.classList.toggle("active", x === b));
    state.days = Number(b.dataset.days);
    refresh();
  });
  document.getElementById("clear-filter").onclick = () => setCategory(state.category);
  let searchTimer;
  document.getElementById("search").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { state.q = e.target.value.trim(); refresh(); }, 250);
  });
  document.getElementById("link-btn").onclick = () => openPlaid();
  document.getElementById("sync-btn").onclick = async (e) => {
    e.target.disabled = true; e.target.textContent = "Syncing…";
    try {
      const r = await api("/api/sync", { method: "POST" });
      const errs = Object.values(r).filter((v) => typeof v === "string");
      toast(errs.length ? "Some banks need reconnecting." : "Up to date.");
    }
    catch (err) { toast(err.message); }
    e.target.disabled = false; e.target.textContent = "Sync";
    refresh();
  };
  document.getElementById("logout-btn").onclick = async () => {
    await api("/api/logout", { method: "POST" });
    location.href = "/login";
  };
  await refresh();
}

init().catch((e) => toast(e.message));
