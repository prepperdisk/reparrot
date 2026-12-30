// Reparrot frontend: hash router + search typeahead. No build step.
const app = document.getElementById("app");
const qInput = document.getElementById("q");
const suggest = document.getElementById("suggest");

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
// Responses are kept for as long as the server says they're fresh (CONFIG.cache_s; 0 on a Prepper Disk),
// so going back to a page is instant.
const LOGO = document.querySelector("img.logo")?.getAttribute("src") || "logo.svg";  // version-tagged copy
const LOADER = `<div class="loader" role="status"><img src="${LOGO}" alt="" width="96" height="96"><span class="shadow"></span><p>Loading…</p></div>`;
const memo = new Map();
const STALE = new Error("stale");  // a newer navigation started; this result is no longer wanted
let navSeq = 0;
// This page's version (the ?v= on app.js). API requests carry it, so after a deploy the browser never
// reuses an answer it cached from the previous version, whose shape the new code may not expect.
const APP_VERSION = (() => {
  try { return new URL(document.currentScript.src).searchParams.get("v") || ""; } catch { return ""; }
})();
const api = async (path) => {
  const ttl = (CONFIG.cache_s || 0) * 1000, seq = navSeq;
  const hit = memo.get(path);
  if (ttl && hit && hit.until > Date.now()) return hit.value;
  const r = await fetch(APP_VERSION ? `${path}${path.includes("?") ? "&" : "?"}v=${APP_VERSION}` : path);
  if (!r.ok) {
    let detail = "";
    try { detail = (await r.json()).error || ""; } catch {}
    throw new Error(r.status === 404 ? "Not found" : detail || `Request failed (${r.status})`);
  }
  const value = await r.json();
  if (ttl) {
    memo.set(path, { until: Date.now() + ttl, value });
    if (memo.size > 300) memo.delete(memo.keys().next().value);  // oldest first
  }
  if (seq !== navSeq) throw STALE;
  return value;
};
const years = (m) => m.min_year ? (m.min_year === m.max_year ? m.min_year : `${m.min_year}–${m.max_year}`) : "";
// The public-domain guides collection (scripts/seed_public_guides.py): organized by topic, not a brand
const GUIDES = "guides";
const isGuide = (m) => m.manufacturer_slug === GUIDES;
const modelName = (m) => isGuide(m) ? m.model_name : `${m.manufacturer_name} ${m.model_name}`;
// Guide titles end with their publisher, e.g. "Automotive Brakes (🪖 U.S. Army, 1941)": show it separately.
// Only a trailing parenthesis that starts with an emoji counts, so "(MEP-003A)" stays in the title.
const splitSource = (title) => {
  const m = /\s*\(((?:\p{Extended_Pictographic})[^()]*)\)\s*$/u.exec(title || "");
  return m ? [title.slice(0, m.index), m[1]] : [title, ""];
};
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
  video: "Videos", other: "Guides & other documents" };
let CONFIG = { mode: "online" };
const KIND_LABEL = { direct: "Direct link", portal: "Publisher's site", search: "Search results" };

function resourceItem(r) {
  if (r.owner) return `<div class="item-wrap">${resourceLink(r)}
    <button class="del" type="button" data-del="${r.upload_id}" title="Remove this upload from the disk">Remove</button></div>`;
  return resourceLink(r);
}

function resourceLink(r) {
  const [title, publisher] = splitSource(r.title);
  return `<a class="item" href="${esc(r.url)}" target="_blank" rel="noopener noreferrer">
    <span class="ico" aria-hidden="true">${TYPE_ICON[r.type] || "📄"}</span>
    <span><div class="t">${esc(title)}</div>
      <div class="m">${publisher ? `<span class="tag pub">${esc(publisher)}</span>` : ""}
        ${r.file_format ? `<span class="tag fmt">${esc(r.file_format)}</span>` : ""}
        ${CONFIG.mode === "device" && r.link_kind === "direct" ? (r.stored
          ? '<span class="tag stored">On this device</span>'
          : `<span class="tag search">${CONFIG.fetch_missing ? "Downloads on first open" : "Not on this device"}</span>`) : ""}
        ${r.link_kind !== "direct" ? `<span class="tag ${r.link_kind === "search" ? "search" : ""}">${KIND_LABEL[r.link_kind]}</span>` : ""}
        ${r.owner ? '<span class="tag owner">Added by you</span>' : ""}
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

// ---------- Videos ----------
const fmtDur = (s) => s ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : "";
const LICENSE_NAME = { "CC BY": "Creative Commons Attribution" };
const langName = (code) => {
  try { return new Intl.DisplayNames(["en"], { type: "language" }).of(code); } catch { return code; }
};

function videoCard(v, { showAppliance = false } = {}) {
  const lic = v.license ? `<span class="tag lic" title="${esc(LICENSE_NAME[v.license] || v.license)} — by ${esc(v.author)}">${esc(v.license)}</span>` : "";
  return `<a class="vcard" href="${esc(v.url)}" target="_blank" rel="noopener noreferrer">
    <span class="thumb">${v.thumbnail_url ? `<img src="${esc(v.thumbnail_url)}" alt="" loading="lazy">` : ""}
      <span class="play" aria-hidden="true">▶</span>${v.duration_seconds ? `<span class="dur">${fmtDur(v.duration_seconds)}</span>` : ""}</span>
    <span class="vbody">
      <span class="vt">${esc(v.title)}</span>
      <span class="vm">${esc(v.author)}${v.published_on ? ` · ${v.published_on.slice(0, 4)}` : ""}</span>
      ${v.description ? `<span class="vd">${esc(v.description)}</span>` : ""}
      <span class="vtags">${showAppliance ? `<span class="tag">${esc(v.category_name)}</span>` : ""}${v.language && !["en", "und"].includes(v.language) ? `<span class="tag lang">${esc(langName(v.language))} audio</span>` : ""}${(v.brands || []).map((b) => `<span class="tag brand">${esc(b)}</span>`).join("")}${lic}</span>
    </span></a>`;
}

// groups: [{slug, name, count, topics: [{topic, videos}]}]
function videoSections(groups, { appliancesAsHeadings = true } = {}) {
  return groups.map((g) => `<section class="vsection" id="v-${esc(g.slug)}">
    ${appliancesAsHeadings ? `<h2 class="vhead">${aIcon(g.slug)}<a href="#/videos/${esc(g.slug)}">${esc(g.name)}</a> <span class="count">${g.count} video${g.count === 1 ? "" : "s"}</span></h2>` : ""}
    <div class="tgrid">${g.topics.map((t) => `<div class="tblock span${Math.min(t.videos.length, 3)}">
      <h3 class="topic"><span class="tplay" aria-hidden="true">▶</span>${esc(t.topic)} ${t.videos.length > 1 ? `<span class="count">${t.videos.length}</span>` : ""}</h3>
      <div class="tcards">${t.videos.map((v) => videoCard(v)).join("")}</div></div>`).join("")}</div>
  </section>`).join("");
}

// Video sections get their own look: a red play badge and an icon per appliance
const APPLIANCE_ICON = { refrigerators: "🧊", washers: "🫧", dryers: "🌀", dishwashers: "🍽️", "ranges-ovens": "🔥",
  microwaves: "⏲️", vacuums: "🧹" };
const VBADGE = '<span class="vbadge" aria-hidden="true">▶</span>';
const aIcon = (slug) => APPLIANCE_ICON[slug] ? `<span class="aico" aria-hidden="true">${APPLIANCE_ICON[slug]}</span>` : "";

const CC_NOTE = `<p class="note">Videos are shared by their creators under Creative Commons licenses (CC BY: free to reuse with credit to the creator). Each card links to the original on YouTube.</p>`;

const countLabel = (k) => [k.model_count ? `${k.model_count}` : (k.video_count ? "" : "0"),
  k.video_count ? `${k.video_count} <span class="vplay" aria-hidden="true">▶</span>` : ""].filter(Boolean).join(" · ");

function modelGrid(models, { showMake = true } = {}) {
  if (!models.length) return `<p class="empty">No products here yet.</p>`;
  return `<div class="models">${models.map((m) => `<a class="model" href="${modelHref(m)}">
      <b>${esc(showMake ? modelName(m) : m.model_name)}</b>
      <small>${esc([years(m), m.category_name].filter(Boolean).join(" · "))}</small></a>`).join("")}</div>`;
}

// ---------- Views ----------
async function home() {
  const [cats, mfrs, vids, guides] = await Promise.all([api("api/categories"), api("api/manufacturers"),
    api("api/videos"), api("api/guides").then((g) => g.filter((t) => t.model_slug)).catch(() => [])]);
  document.title = "Reparrot — Manuals, guides & videos to help you repair it";
  app.innerHTML = `<section class="hero"><h1>Manuals, Guides, and Videos to help you Repair It!</h1>
    <p class="sub">For vehicles, generators and household appliances.</p></section>
    <h2>Browse by category</h2>
    <div class="grid">${cats.map((c) => `<div class="card">
      <h3><a href="#/c/${c.slug}">${esc(c.name)}</a></h3><span class="count">${c.model_count} products${c.video_count ? ` · ${c.video_count} videos` : ""}</span>
      <ul>${c.children.map((k) => `<li><a href="#/c/${k.slug}">${esc(k.name)}</a><span class="count">${countLabel(k)}</span></li>`).join("")}</ul>
      ${c.brands?.length ? `<p class="brands">Brands: ${c.brands.map((b) =>
        `<a href="#/c/${c.slug}/${b.slug}">${esc(b.name)}</a>`).join(" · ")}</p>` : ""}
    </div>`).join("")}</div>
    ${guides.length ? `<h2 class="ghead"><span class="gbadge" aria-hidden="true">📚</span>Guides &amp; field manuals
      <span class="note">Free, public-domain U.S. Government publications</span></h2>
    <div class="grid">${guides.map((g) => `<a class="card gtile" href="${modelHref(g)}">
      <h3>${esc(g.model_name)}</h3><span class="count">${g.doc_count} documents</span>
      <ul>${(g.titles || []).map((t) => { const [main, src] = splitSource(t);
        return `<li><span class="gt">${esc(main)}</span>${src ? `<span class="gs">${esc(src)}</span>` : ""}</li>`; }).join("")}${g.doc_count > (g.titles || []).length
        ? `<li class="more">and ${g.doc_count - (g.titles || []).length} more</li>` : ""}</ul>
    </a>`).join("")}</div>` : ""}
    ${vids.length ? `<h2 class="vhead">${VBADGE}How-to repair videos <a class="more" href="#/videos">See all ›</a></h2>
    <div class="grid">${vids.map((g) => {
      const thumbs = g.topics.flatMap((t) => t.videos).filter((v) => v.thumbnail_url).slice(0, 3);
      return `<a class="card vtile" href="#/videos/${g.slug}">
      ${thumbs.length ? `<span class="vstrip n${thumbs.length}">${thumbs.map((v) => `<img src="${esc(v.thumbnail_url)}" alt="" loading="lazy">`).join("")}
        <span class="play" aria-hidden="true">▶</span></span>` : ""}
      <h3>${aIcon(g.slug)}${esc(g.name)}</h3><span class="count">${g.count} video${g.count === 1 ? "" : "s"}</span>
      <ul>${g.topics.slice(0, 4).map((t) => `<li><span class="tplay" aria-hidden="true">▶</span>${esc(t.topic)}</li>`).join("")}</ul></a>`;
    }).join("")}</div>` : ""}
    <h2>Browse by brand</h2>
    <div class="chips">${mfrs.map((m) => `<a class="chip" href="#/b/${m.slug}">${esc(m.name)} <span class="count">${m.model_count}</span></a>`).join("")}</div>`;
}

async function categoryView(slug, filterMake) {
  const c = await api(`api/categories/${encodeURIComponent(slug)}`);
  document.title = `${c.name} manuals — Reparrot`;
  // Brands in this category, with model counts (models arrive sorted by brand, then model)
  const makes = [];
  for (const m of c.models) {
    const last = makes[makes.length - 1];
    if (last && last.slug === m.manufacturer_slug) last.n++;
    else makes.push({ slug: m.manufacturer_slug, name: m.manufacturer_name, n: 1 });
  }
  const make = filterMake ? makes.find((b) => b.slug === filterMake) : null;
  const models = make ? c.models.filter((m) => m.manufacturer_slug === filterMake) : c.models;
  const nVideos = c.videos.reduce((n, g) => n + g.count, 0);
  const videosHtml = nVideos ? `<h2 class="vhead">${VBADGE}How-to videos <span class="count">${nVideos}</span></h2>
    ${videoSections(c.videos, { appliancesAsHeadings: c.videos.length > 1 })}${CC_NOTE}` : "";
  const trail = [["#/", "Home"]];
  if (c.parent) trail.push([`#/c/${c.parent.slug}`, c.parent.name]);
  if (make) trail.push([`#/c/${slug}`, c.name], [null, make.name]);
  else trail.push([null, c.name]);
  if (make) document.title = `${make.name} ${c.name.toLowerCase()} manuals — Reparrot`;
  const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
  const brandChips = makes.length ? `<h2>Browse by brand</h2><div class="chips brands">
      ${makes.length > 1 ? `<a class="chip ${make ? "" : "on"}" href="#/c/${slug}">All brands</a>` : ""}
      ${makes.map((b) => `<a class="chip ${make && b.slug === make.slug ? "on" : ""}" href="#/c/${slug}/${b.slug}">${esc(b.name)}
        <span class="count">${b.n}</span></a>`).join("")}</div>` : "";
  // Unfiltered with several brands: one section per brand. Otherwise a single grid.
  const modelsHtml = !make && makes.length > 1
    ? `<h2>Models</h2>${makes.map((b) => `<h3 class="brandhead">${esc(b.name)} <span class="count">${plural(b.n, "model")}</span>
        <a class="more" href="#/c/${slug}/${b.slug}">Only ${esc(b.name)} ›</a></h3>
        ${modelGrid(c.models.filter((m) => m.manufacturer_slug === b.slug), { showMake: false })}`).join("")}`
    : `<h2>${make ? `${esc(make.name)} models` : "Models"}</h2>${modelGrid(models, { showMake: !make })}`;
  app.innerHTML = `${crumbs(trail)}<h1>${make ? `${esc(make.name)} ${esc(c.name)}` : esc(c.name)}</h1>
    <p class="sub">${make ? plural(make.n, "model")
      : `${c.models.length} products${makes.length ? ` from ${plural(makes.length, "brand")}` : ""}`}${nVideos ? ` · ${plural(nVideos, "how-to video")}` : ""}</p>
    ${c.children.length ? `<div class="chips">${c.children.map((k) =>
      `<a class="chip" href="#/c/${k.slug}">${esc(k.name)} <span class="count">${countLabel(k)}</span></a>`).join("")}</div>` : ""}
    ${brandChips}
    ${c.models.length || !nVideos ? modelsHtml : ""}
    ${videosHtml}`;
}

async function videosView(slug) {
  const all = await api("api/videos");
  const groups = slug ? all.filter((g) => g.slug === slug) : all;
  if (slug && !groups.length) throw new Error("Not found");
  const total = groups.reduce((n, g) => n + g.count, 0);
  const name = slug ? groups[0].name : null;
  document.title = `${name ? name + " " : ""}how-to repair videos — Reparrot`;
  app.innerHTML = `${crumbs([["#/", "Home"], slug ? ["#/videos", "How-to videos"] : [null, "How-to videos"], ...(slug ? [[null, name]] : [])])}
    <h1 class="vhead">${slug ? aIcon(slug) : VBADGE}${name ? `${esc(name)}: how-to videos` : "How-to repair videos"}</h1>
    <p class="sub">${total} video${total === 1 ? "" : "s"}, organized ${slug ? "by problem" : "by appliance and problem"}.</p>
    <div class="chips vchips"><a class="chip ${slug ? "" : "on"}" href="#/videos">All</a>
      ${all.map((g) => `<a class="chip ${g.slug === slug ? "on" : ""}" href="#/videos/${g.slug}">${esc(g.name)} <span class="count">${g.count}</span></a>`).join("")}</div>
    ${slug ? `<div class="chips topics vchips">${groups[0].topics.map((t, i) => `<a class="chip" href="#" data-jump="t-${i}">${esc(t.topic)} <span class="count">${t.videos.length}</span></a>`).join("")}</div>` : ""}
    ${videoSections(groups, { appliancesAsHeadings: !slug })}
    ${CC_NOTE}`;
  // Topic jump links (hash routing is taken, so scroll in-page)
  app.querySelectorAll("h3.topic").forEach((h, i) => (h.id = `t-${i}`));
  app.querySelectorAll("[data-jump]").forEach((a) => a.addEventListener("click", (e) => {
    e.preventDefault();
    document.getElementById(a.dataset.jump)?.scrollIntoView({ behavior: "smooth", block: "start" });
  }));
}

async function brandView(slug) {
  const m = await api(`api/manufacturers/${encodeURIComponent(slug)}`);
  document.title = `${m.name} manuals — Reparrot`;
  const groups = Object.groupBy ? Object.groupBy(m.models, (x) => x.category_name)
    : m.models.reduce((a, x) => ((a[x.category_name] ||= []).push(x), a), {});
  app.innerHTML = `${crumbs([["#/", "Home"], [null, m.name]])}<h1>${esc(m.name)}</h1>
    <p class="sub">${m.models.length} models${m.website ? ` · <a href="${esc(m.website)}" target="_blank" rel="noopener">${esc(m.website.replace(/^https?:\/\//, ""))}</a>` : ""}</p>
    ${Object.entries(groups).map(([cat, list]) => `<h2>${esc(cat)}</h2>${modelGrid(list, { showMake: false })}`).join("")}`;
}

async function productView(mfr, model, year) {
  const m = await api(`api/models/${encodeURIComponent(mfr)}/${encodeURIComponent(model)}`);
  const v = m.variants.find((x) => String(x.year) === year) || m.variants[0];
  const label = `${v?.year ? v.year + " " : ""}${modelName(m)}`;
  document.title = `${label} manuals — Reparrot`;
  app.innerHTML = `${crumbs(isGuide(m) ? [["#/", "Home"], [`#/b/${GUIDES}`, m.manufacturer_name], [null, m.model_name]]
      : [["#/", "Home"], [`#/c/${m.category_slug}`, m.category_name],
      [`#/b/${m.manufacturer_slug}`, m.manufacturer_name], [null, m.model_name]])}
    <h1>${esc(label)}</h1><p class="sub">${esc(m.category_name)} · ${m.variants.length
      ? `${m.variants.length} model years (${esc(years(m))})` : `${m.resources.length} documents`}</p>
    ${m.variants.length > 1 ? `<h2>Model year</h2><div class="years">${m.variants.map((x) =>
      `<a class="chip ${x.id === v.id ? "on" : ""}" href="${modelHref(m, x.year)}">${x.year ?? esc(x.variant)}</a>`).join("")}</div>` : ""}
    ${CONFIG.uploads && v ? uploadBox(m, v, label) : ""}
    ${v ? groupedResources(v.resources, v.year) : groupedResources(m.resources)}
    ${v && m.resources.length ? `<h2>For all ${esc(m.model_name)} years</h2><div class="res">${m.resources.map(resourceItem).join("")}</div>` : ""}`;
  if (CONFIG.uploads) wireUploads();
}

// ---------- Owner uploads (Prepper Disk only) ----------
// Brands whose manuals Reparrot can't download for you, and why.
const UPLOAD_HINT = {
  audi: { why: "Audi's manual site asks you to pass a security check (a CAPTCHA) and enter your VIN, so Reparrot can't download Audi manuals for you.",
          step: "complete the security check, and enter your car's VIN" },
  ford: { why: "Ford's website doesn't allow automated downloads, so Reparrot can't download Ford manuals for you.",
          step: "choose your year and model, and download the PDF" },
  lincoln: { why: "Lincoln's website doesn't allow automated downloads, so Reparrot can't download Lincoln manuals for you.",
          step: "choose your year and model, and download the PDF" },
  volkswagen: { why: "Volkswagen only shows its manuals after you enter your car's VIN on vw.com, so Reparrot can't download them for you.",
          step: "enter your car's VIN, and save or print the manual as a PDF" },
};
const UPLOAD_TYPES = ["owners_manual", "quick_start", "service_manual", "navigation_manual", "warranty",
  "wiring_diagram", "parts_catalog", "other"];
const UPLOAD_TITLE = { owners_manual: "Owner's Manual", service_manual: "Service Manual", quick_start: "Quick Reference Guide",
  navigation_manual: "Navigation & Multimedia Manual", warranty: "Warranty Guide", wiring_diagram: "Wiring Diagram",
  parts_catalog: "Parts Catalog", other: "Document" };

function uploadBox(m, v, label) {
  const docs = (v.resources || []).filter((r) => r.type !== "video");
  const hasPdf = docs.some((r) => r.link_kind === "direct" && (r.file_format || "").toUpperCase() === "PDF");
  const portal = docs.find((r) => r.link_kind === "portal");
  const hint = UPLOAD_HINT[m.manufacturer_slug] || {};
  const form = `<form class="upform" data-make="${esc(m.manufacturer_slug)}" data-model="${esc(m.model_slug)}" data-year="${v.year ?? ""}" data-label="${esc(label)}">
      <label class="file">PDF file <input type="file" name="file" accept="application/pdf,.pdf" required></label>
      <label>Title <input type="text" name="title" maxlength="200" value="${esc(`${label} Owner's Manual`)}"></label>
      <label>Type <select name="type">${UPLOAD_TYPES.map((t) =>
        `<option value="${t}">${esc(TYPE_LABEL[t])}</option>`).join("")}</select></label>
      <div class="uprow"><button type="submit">Upload to this disk</button>
        <span class="upstatus" role="status"></span></div>
      <small>PDF only, up to ${CONFIG.max_upload_mb} MB. It stays on this disk, including after catalog updates.</small>
    </form>`;
  if (hasPdf) return `<details class="upload"><summary>Have another manual for this ${esc(m.model_name)}? Add it to this disk</summary>${form}</details>`;
  const site = portal ? `<a href="${esc(portal.source_url || portal.url)}" target="_blank" rel="noopener noreferrer">${esc(m.manufacturer_name)}'s manual site</a>`
    : `${esc(m.manufacturer_name)}'s owner website`;
  return `<section class="upload prompt">
    <h2>Add the manual for your ${esc(label)}</h2>
    <p>${hint.why ? esc(hint.why) + " " : `This disk doesn't have a downloadable manual for the ${esc(label)}. `}You can download it yourself and add it here; it then works offline like any other manual on this disk.</p>
    <ol><li>When you have internet, open ${site}${hint.step ? `, ${esc(hint.step)}` : ""}.</li>
      <li>Download the owner's manual PDF.</li>
      <li>Come back to this page on the disk's network and upload it below.</li></ol>
    ${form}</section>`;
}

function wireUploads() {
  app.querySelectorAll("form.upform").forEach((form) => {
    // The suggested title follows the type until the owner edits it
    const { title, type } = form.elements;  // not form.title: that's the form's own title attribute
    let auto = title.value;
    type.addEventListener("change", () => {
      if (title.value === auto) title.value = auto = `${form.dataset.label} ${UPLOAD_TITLE[type.value]}`;
    });
  });
  app.querySelectorAll("form.upform").forEach((form) => form.addEventListener("submit", (e) => {
    e.preventDefault();
    const status = form.querySelector(".upstatus");
    const btn = form.querySelector("button");
    const file = form.elements.file.files[0];
    if (!file) return;
    if (file.size > CONFIG.max_upload_mb * 1048576) { status.textContent = `That file is larger than ${CONFIG.max_upload_mb} MB.`; return; }
    const data = new FormData(form);
    data.append("make", form.dataset.make); data.append("model", form.dataset.model);
    if (form.dataset.year) data.append("year", form.dataset.year);
    const xhr = new XMLHttpRequest();  // fetch() can't report upload progress
    xhr.open("POST", "api/uploads");
    xhr.upload.onprogress = (ev) => { if (ev.lengthComputable) status.textContent = `Uploading… ${Math.round(100 * ev.loaded / ev.total)}%`; };
    xhr.onload = () => {
      if (xhr.status === 201) { status.textContent = "Added."; memo.clear(); route(); return; }
      let msg = `Upload failed (${xhr.status}).`;
      try { msg = JSON.parse(xhr.responseText).error || msg; } catch {}
      status.textContent = msg; btn.disabled = false;
    };
    xhr.onerror = () => { status.textContent = "Upload failed: couldn't reach the disk."; btn.disabled = false; };
    btn.disabled = true; status.textContent = "Uploading…";
    xhr.send(data);
  }));
  app.querySelectorAll("button[data-del]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("Remove this manual from the disk?")) return;
    const r = await fetch(`api/uploads/${b.dataset.del}`, { method: "DELETE" });
    if (r.ok) { memo.clear(); route(); } else alert("Couldn't remove it.");
  }));
}

async function searchView(q) {
  qInput.value = q;
  const d = await api(`api/search?q=${encodeURIComponent(q)}`);
  document.title = `“${q}” — Reparrot`;
  const vids = d.videos || [], docs = d.documents || [];
  const n = d.results.length + vids.length + docs.length;
  app.innerHTML = `${crumbs([["#/", "Home"], [null, "Search"]])}<h1>Results for “${esc(q)}”</h1>
    <p class="sub">${n} match${n === 1 ? "" : "es"}${d.year ? ` in model year ${d.year}` : ""}</p>
    ${d.results.length ? `${vids.length || docs.length ? "<h2>Products</h2>" : ""}<div class="models">${d.results.map((m) => `<a class="model" href="${modelHref(m, d.year)}">
      <b>${d.year ? d.year + " " : ""}${esc(modelName(m))}</b>
      <small>${esc([years(m), m.category_name].filter(Boolean).join(" · "))}</small></a>`).join("")}</div>` : ""}
    ${docs.length ? `<h2>Guides &amp; manuals <span class="count">${docs.length}</span></h2><div class="res">${docs.map(resourceItem).join("")}</div>` : ""}
    ${vids.length ? `<h2 class="vhead">${VBADGE}How-to videos</h2><div class="vgrid">${vids.map((v) => videoCard(v, { showAppliance: true })).join("")}</div>` : ""}
    ${n ? "" : `<p class="empty">Nothing found. Try a model like “Camry”, or a problem like “dryer not heating”.</p>`}`;
}

// ---------- Router ----------
async function route() {
  hideSuggest();
  const hash = location.hash.slice(1) || "/";
  const [path, qs] = hash.split("?");
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  const seq = ++navSeq;
  // Keep the current page up while the next one loads; dim it only if that takes a moment
  if (!app.children.length) app.innerHTML = LOADER;
  const busy = setTimeout(() => app.classList.add("busy"), 250);
  try {
    if (!parts.length) await home();
    else if (parts[0] === "c") await categoryView(parts[1], parts[2]);
    else if (parts[0] === "b") await brandView(parts[1]);
    else if (parts[0] === "p") await productView(parts[1], parts[2], parts[3]);
    else if (parts[0] === "search") await searchView(new URLSearchParams(qs).get("q") || "");
    else if (parts[0] === "videos") await videosView(parts[1]);
    else throw new Error("Not found");
  } catch (e) {
    if (e === STALE || seq !== navSeq) return;
    app.innerHTML = `<h1>${esc(e.message)}</h1><p><a href="#/">Back to home</a></p>`;
  } finally {
    clearTimeout(busy);
    if (seq === navSeq) app.classList.remove("busy");
  }
  if (seq === navSeq) window.scrollTo(0, 0);
}
window.addEventListener("hashchange", route);
api("api/config").then((c) => {
  CONFIG = c;
  if (c.mode === "device") document.getElementById("modeBadge").hidden = false;
}).catch(() => {}).finally(route);

// ---------- Typeahead ----------
let timer, active = -1, lastItems = [];
function hideSuggest() { suggest.hidden = true; active = -1; }
function renderSuggest(d) {
  const models = d.results.slice(0, 6);
  const docs = (d.documents || []).slice(0, models.length ? 3 : 5);
  const vids = (d.videos || []).slice(0, models.length || docs.length ? 3 : 6);
  lastItems = [...models, ...docs, ...vids];
  if (!lastItems.length) return hideSuggest();
  suggest.innerHTML = models.map((m) => `<li role="option">
    <a href="${modelHref(m, d.year)}"><span>${d.year ? d.year + " " : ""}${esc(modelName(m))}</span>
    <small>${esc(m.category_name)}</small></a></li>`).join("")
    + docs.map((r) => `<li role="option">
    <a href="${modelHref(r)}"><span>📄 ${esc(splitSource(r.title)[0])}</span>
    <small>${esc(r.model_name)}</small></a></li>`).join("")
    + vids.map((v) => `<li role="option" class="vsug">
    <a href="${esc(v.url)}" target="_blank" rel="noopener noreferrer"><span>▶ ${esc(v.title)}</span>
    <small>${esc(v.category_name)}</small></a></li>`).join("");
  suggest.hidden = false;
}
qInput.addEventListener("input", () => {
  clearTimeout(timer);
  const v = qInput.value.trim();
  if (v.length < 2) return hideSuggest();
  timer = setTimeout(async () => {
    try { active = -1; renderSuggest(await api(`api/search?q=${encodeURIComponent(v)}`)); } catch { hideSuggest(); }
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
  if (sel && sel.target === "_blank") window.open(sel.href, "_blank", "noopener");
  else if (sel) location.hash = sel.getAttribute("href");
  else if (qInput.value.trim()) location.hash = `#/search?q=${encodeURIComponent(qInput.value.trim())}`;
  hideSuggest();
  qInput.blur();
});
document.addEventListener("click", (e) => { if (!e.target.closest(".search")) hideSuggest(); });
