// Reparrot frontend: hash router + search typeahead. No build step.
const app = document.getElementById("app");
const qInput = document.getElementById("q");
const suggest = document.getElementById("suggest");

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const api = async (path) => {
  const r = await fetch(path);
  if (!r.ok) {
    let detail = "";
    try { detail = (await r.json()).error || ""; } catch {}
    throw new Error(r.status === 404 ? "Not found" : detail || `Request failed (${r.status})`);
  }
  return r.json();
};
const years = (m) => m.min_year ? (m.min_year === m.max_year ? m.min_year : `${m.min_year}–${m.max_year}`) : "";
const modelHref = (m, y) => `#/p/${m.manufacturer_slug}/${m.model_slug}${y ? "/" + y : ""}`;
const crumbs = (items) => `<nav class="crumbs" aria-label="Breadcrumb">${items.map(([href, label], i) =>
  (i ? '<span aria-hidden="true">›</span>' : "") + (href ? `<a href="${href}">${esc(label)}</a>` : `<span>${esc(label)}</span>`)
).join("")}</nav>`;

const TYPE_LABEL = {
  owners_manual: "Owner's manual", service_manual: "Service manual", navigation_manual: "Navigation & multimedia",
  quick_start: "Quick reference",
  parts_catalog: "Parts catalog", warranty: "Warranty", wiring_diagram: "Wiring diagram", video: "Video", other: "Other",
};
const TYPE_ICON = { video: "▶", owners_manual: "📘", service_manual: "🔧", warranty: "🛡", parts_catalog: "⚙",
  navigation_manual: "🧭", quick_start: "⚡" };
const TYPE_ORDER = ["owners_manual", "quick_start", "navigation_manual", "service_manual", "warranty",
  "wiring_diagram", "parts_catalog", "video", "other"];
const TYPE_HEADING = { owners_manual: "Owner's manuals", quick_start: "Quick reference guides",
  navigation_manual: "Navigation & multimedia manuals", service_manual: "Service manuals",
  warranty: "Warranty & maintenance", wiring_diagram: "Wiring diagrams", parts_catalog: "Parts catalogs",
  video: "Videos", other: "Other documents" };
let CONFIG = { mode: "online" };
const KIND_LABEL = { direct: "Direct link", portal: "Manufacturer site", search: "Search results" };

function resourceItem(r) {
  return `<a class="item" href="${esc(r.url)}" target="_blank" rel="noopener noreferrer">
    <span class="ico" aria-hidden="true">${TYPE_ICON[r.type] || "📄"}</span>
    <span><div class="t">${esc(r.title)}</div>
      <div class="m">${r.file_format ? `<span class="tag fmt">${esc(r.file_format)}</span>` : ""}
        ${CONFIG.mode === "device" && r.link_kind === "direct" ? (r.stored
          ? '<span class="tag stored">On this device</span>'
          : `<span class="tag search">${CONFIG.fetch_missing ? "Downloads on first open" : "Not on this device"}</span>`) : ""}
        ${r.link_kind !== "direct" ? `<span class="tag ${r.link_kind === "search" ? "search" : ""}">${KIND_LABEL[r.link_kind]}</span>` : ""}
        ${r.is_official ? '<span class="tag">Official</span>' : ""}
        ${r.external_id ? `<span>${esc(r.external_id)}</span>` : ""}
        ${r.source ? `<span>${esc(r.source)}</span>` : ""}</div></span>
    <span class="ext" aria-hidden="true">↗</span></a>`;
}

function groupedResources(list, year) {
  const docs = list.filter((r) => r.type !== "video");
  const vids = list.filter((r) => r.type === "video");
  if (!docs.length && !vids.length)
    return `<h2>Manuals</h2><p class="empty">No manuals published${year ? ` for ${year}` : ""} yet. Try a neighboring year.</p>`;
  let html = docs.length ? "" : `<h2>Manuals</h2><p class="empty">No manuals published${year ? ` for ${year}` : ""} yet. Try a neighboring year.</p>`;
  for (const t of TYPE_ORDER) {
    const g = list.filter((r) => r.type === t);
    if (g.length) html += `<h2>${TYPE_HEADING[t]} <span class="count">${g.length}</span></h2><div class="res">${g.map(resourceItem).join("")}</div>`;
  }
  return html;
}

function modelGrid(models, { showMake = true } = {}) {
  if (!models.length) return `<p class="empty">No products here yet.</p>`;
  return `<div class="models">${models.map((m) => `<a class="model" href="${modelHref(m)}">
      <b>${showMake ? esc(m.manufacturer_name) + " " : ""}${esc(m.model_name)}</b>
      <small>${esc(years(m))} · ${esc(m.category_name)}</small></a>`).join("")}</div>`;
}

// ---------- Views ----------
async function home() {
  const [cats, mfrs] = await Promise.all([api("/api/categories"), api("/api/manufacturers")]);
  document.title = "Reparrot — find any manual";
  app.innerHTML = `<section class="hero"><h1>Find the manual for anything you own.</h1>
    <p class="sub">Owner's manuals, service guides and how-to videos for vehicles, generators and household appliances.</p></section>
    <h2>Browse by category</h2>
    <div class="grid">${cats.map((c) => `<div class="card">
      <h3><a href="#/c/${c.slug}">${esc(c.name)}</a></h3><span class="count">${c.model_count} products</span>
      <ul>${c.children.map((k) => `<li><a href="#/c/${k.slug}">${esc(k.name)}</a><span class="count">${k.model_count}</span></li>`).join("")}</ul>
    </div>`).join("")}</div>
    <h2>Browse by brand</h2>
    <div class="chips">${mfrs.map((m) => `<a class="chip" href="#/b/${m.slug}">${esc(m.name)} <span class="count">${m.model_count}</span></a>`).join("")}</div>`;
}

async function categoryView(slug, filterMake) {
  const c = await api(`/api/categories/${encodeURIComponent(slug)}`);
  document.title = `${c.name} manuals — Reparrot`;
  const makes = [...new Map(c.models.map((m) => [m.manufacturer_slug, m.manufacturer_name])).entries()];
  const models = filterMake ? c.models.filter((m) => m.manufacturer_slug === filterMake) : c.models;
  const trail = [["#/", "Home"]];
  if (c.parent) trail.push([`#/c/${c.parent.slug}`, c.parent.name]);
  trail.push([null, c.name]);
  app.innerHTML = `${crumbs(trail)}<h1>${esc(c.name)}</h1>
    <p class="sub">${c.models.length} products${makes.length ? ` from ${makes.length} brand${makes.length > 1 ? "s" : ""}` : ""}</p>
    ${c.children.length ? `<div class="chips">${c.children.map((k) =>
      `<a class="chip" href="#/c/${k.slug}">${esc(k.name)} <span class="count">${k.model_count}</span></a>`).join("")}</div>` : ""}
    ${makes.length > 1 ? `<h2>Brand</h2><div class="chips">
      <a class="chip ${filterMake ? "" : "on"}" href="#/c/${slug}">All</a>
      ${makes.map(([s, n]) => `<a class="chip ${s === filterMake ? "on" : ""}" href="#/c/${slug}/${s}">${esc(n)}</a>`).join("")}</div>` : ""}
    <h2>Models</h2>${modelGrid(models)}`;
}

async function brandView(slug) {
  const m = await api(`/api/manufacturers/${encodeURIComponent(slug)}`);
  document.title = `${m.name} manuals — Reparrot`;
  const groups = Object.groupBy ? Object.groupBy(m.models, (x) => x.category_name)
    : m.models.reduce((a, x) => ((a[x.category_name] ||= []).push(x), a), {});
  app.innerHTML = `${crumbs([["#/", "Home"], [null, m.name]])}<h1>${esc(m.name)}</h1>
    <p class="sub">${m.models.length} models${m.website ? ` · <a href="${esc(m.website)}" target="_blank" rel="noopener">${esc(m.website.replace(/^https?:\/\//, ""))}</a>` : ""}</p>
    ${Object.entries(groups).map(([cat, list]) => `<h2>${esc(cat)}</h2>${modelGrid(list, { showMake: false })}`).join("")}`;
}

async function productView(mfr, model, year) {
  const m = await api(`/api/models/${encodeURIComponent(mfr)}/${encodeURIComponent(model)}`);
  const v = m.variants.find((x) => String(x.year) === year) || m.variants[0];
  const label = `${v?.year ? v.year + " " : ""}${m.manufacturer_name} ${m.model_name}`;
  document.title = `${label} manuals — Reparrot`;
  app.innerHTML = `${crumbs([["#/", "Home"], [`#/c/${m.category_slug}`, m.category_name],
      [`#/b/${m.manufacturer_slug}`, m.manufacturer_name], [null, m.model_name]])}
    <h1>${esc(label)}</h1><p class="sub">${esc(m.category_name)} · ${m.variants.length} model years (${esc(years(m))})</p>
    ${m.variants.length > 1 ? `<h2>Model year</h2><div class="years">${m.variants.map((x) =>
      `<a class="chip ${x.id === v.id ? "on" : ""}" href="${modelHref(m, x.year)}">${x.year ?? esc(x.variant)}</a>`).join("")}</div>` : ""}
    ${groupedResources(v?.resources || [], v?.year)}
    ${m.resources.length ? `<h2>For all ${esc(m.model_name)} years</h2><div class="res">${m.resources.map(resourceItem).join("")}</div>` : ""}`;
}

async function searchView(q) {
  qInput.value = q;
  const d = await api(`/api/search?q=${encodeURIComponent(q)}`);
  document.title = `“${q}” — Reparrot`;
  app.innerHTML = `${crumbs([["#/", "Home"], [null, "Search"]])}<h1>Results for “${esc(q)}”</h1>
    <p class="sub">${d.results.length} match${d.results.length === 1 ? "" : "es"}${d.year ? ` in model year ${d.year}` : ""}</p>
    ${d.results.length ? `<div class="models">${d.results.map((m) => `<a class="model" href="${modelHref(m, d.year)}">
      <b>${d.year ? d.year + " " : ""}${esc(m.manufacturer_name)} ${esc(m.model_name)}</b>
      <small>${esc(years(m))} · ${esc(m.category_name)}</small></a>`).join("")}</div>`
      : `<p class="empty">Nothing found. Try a brand or model name, like “Camry” or “Toyota truck”.</p>`}`;
}

// ---------- Router ----------
async function route() {
  hideSuggest();
  const hash = location.hash.slice(1) || "/";
  const [path, qs] = hash.split("?");
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  app.innerHTML = '<p class="loading">Loading…</p>';
  try {
    if (!parts.length) await home();
    else if (parts[0] === "c") await categoryView(parts[1], parts[2]);
    else if (parts[0] === "b") await brandView(parts[1]);
    else if (parts[0] === "p") await productView(parts[1], parts[2], parts[3]);
    else if (parts[0] === "search") await searchView(new URLSearchParams(qs).get("q") || "");
    else throw new Error("Not found");
  } catch (e) {
    app.innerHTML = `<h1>${esc(e.message)}</h1><p><a href="#/">Back to home</a></p>`;
  }
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", route);
api("/api/config").then((c) => {
  CONFIG = c;
  if (c.mode === "device") document.getElementById("modeBadge").hidden = false;
}).catch(() => {}).finally(route);

// ---------- Typeahead ----------
let timer, active = -1, lastItems = [];
function hideSuggest() { suggest.hidden = true; active = -1; }
function renderSuggest(d) {
  lastItems = d.results.slice(0, 8);
  if (!lastItems.length) return hideSuggest();
  suggest.innerHTML = lastItems.map((m, i) => `<li role="option" class="${i === active ? "active" : ""}">
    <a href="${modelHref(m, d.year)}"><span>${d.year ? d.year + " " : ""}${esc(m.manufacturer_name)} ${esc(m.model_name)}</span>
    <small>${esc(m.category_name)}</small></a></li>`).join("");
  suggest.hidden = false;
}
qInput.addEventListener("input", () => {
  clearTimeout(timer);
  const v = qInput.value.trim();
  if (v.length < 2) return hideSuggest();
  timer = setTimeout(async () => {
    try { active = -1; renderSuggest(await api(`/api/search?q=${encodeURIComponent(v)}`)); } catch { hideSuggest(); }
  }, 150);
});
qInput.addEventListener("keydown", (e) => {
  if (suggest.hidden) return;
  const items = suggest.querySelectorAll("li");
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    // cycles through -1 (nothing selected) .. n-1
    const n = items.length;
    active = e.key === "ArrowDown" ? (active + 1 >= n ? -1 : active + 1) : (active - 1 < -1 ? n - 1 : active - 1);
    items.forEach((li, i) => li.classList.toggle("active", i === active));
  } else if (e.key === "Escape") hideSuggest();
});
document.getElementById("searchForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const sel = suggest.querySelector("li.active a");
  if (sel) location.hash = sel.getAttribute("href");
  else if (qInput.value.trim()) location.hash = `#/search?q=${encodeURIComponent(qInput.value.trim())}`;
  hideSuggest();
  qInput.blur();
});
document.addEventListener("click", (e) => { if (!e.target.closest(".search")) hideSuggest(); });
