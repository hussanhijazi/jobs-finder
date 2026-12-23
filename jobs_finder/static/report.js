// Added by the dashboard to every report it serves, old ones included.

document.querySelector("main").prepend(Object.assign(document.createElement("a"), {
  href: "/", textContent: "All reports and CVs", className: "mb-4 inline-block text-sm text-sky-400 hover:underline",
}));

// Same key for a job and its application form. job_key in dashboard.py has the same rule.
function jobKey(url) {
  const [path, ...query] = url.split("?");
  return [path.replace(/\/+$/, "").replace(/\/(apply|application)$/, ""), ...query].join("?");
}

function linkButton(text, href, css) {
  const a = document.createElement("a");
  Object.assign(a, { textContent: text, href, target: "_blank", className: css });
  return a;
}

// Per job: "Adapt CV", the CVs already made and "Mark as applied".
const jobs = [];
for (const li of document.querySelectorAll("section li")) {
  const url = li.querySelector("a[href]")?.href;
  if (!url) continue;
  const actions = document.createElement("div"), applied = document.createElement("button");
  actions.className = "actions";
  applied.className = "btn";
  const adapt = linkButton("Adapt CV", "/adapt?" + new URLSearchParams({
    title: li.querySelector("span").textContent,
    company: li.closest("section").querySelector("h3").textContent,
    url,
  }), "btn");
  actions.append(adapt, applied);
  li.append(actions);
  applied.addEventListener("click", async () => {
    const on = applied.ariaPressed === "true" ? "" : "1";
    await fetch("/applied", { method: "POST", body: new URLSearchParams({ url, on }) });
    showState();
  });
  jobs.push({ key: jobKey(url), actions, adapt, applied });
}

async function showState() {
  const state = await (await fetch("/state")).json();
  for (const { key, actions, adapt, applied } of jobs) {
    const made = state.cvs.filter((cv) => cv.key === key).map((cv) =>
      linkButton("Open CV: " + cv.version, "/cvs/" + encodeURI(cv.name), "btn btn-paper"));
    // Only when they changed, so coming back from a CV keeps the focus on its button.
    const shownCvs = [...actions.querySelectorAll(".btn-paper")];
    if (made.map((a) => a.href).join() !== shownCvs.map((a) => a.href).join()) {
      for (const old of shownCvs) old.remove();
      adapt.before(...made);
    }
    const when = state.applied[key];
    applied.textContent = when ? "Applied " + when : "Mark as applied";
    applied.ariaPressed = String(Boolean(when));
  }
}
showState();
// The CV is made in another tab: look again when the user comes back to this one.
document.addEventListener("visibilitychange", () => { if (!document.hidden) showState(); });

// Location and date filters, on top of the report's own text and source filters.
// "BR" only in capitals: "Engineering Manager (BR based only)".
const BRAZIL = /bra[sz]il|latin america|latam|s[ãa]o[ -]paulo/i, BR = /\bBR\b/;
const PORTUGUESE = /desenvolvedor|engenheir[ao]|gerente|coordenador|est[áa]gio|vaga|pessoa|sênior|\bpleno\b|\bremoto\b/i;
// Rebase itself is a .com.br, but its jobs are mostly in English.
const PORTUGUESE_URL = /gupy\.io|inhire\.app|(?<!rebasedev)\.com\.br|pt-br/i;

function inPortuguese(li) {
  return PORTUGUESE.test(li.querySelector("span").textContent) || PORTUGUESE_URL.test(li.querySelector("a[href]")?.href);
}
function hiresInBrazil(li) {
  const title = li.querySelector("span").textContent;
  return inPortuguese(li) || BRAZIL.test(title + " " + li.querySelector("a[href]")?.href) || BR.test(title)
    // The Rebase catalog only lists jobs that hire people living in Brazil.
    || li.closest("section").querySelector("header").textContent.includes("Rebase Jobs");
}

// The job's date, or null when it has none or it can't be read ("03/12/2026" is ambiguous).
function jobDate(li) {
  const text = li.querySelectorAll("span")[1]?.textContent.toLowerCase().replace(/^posted\s+(on\s+)?/, "");
  if (!text || text.includes("/")) return null;
  const ago = text.match(/^(\d+)\s*(minute|hour|day|week|month)/);
  if (ago) {
    // Counted from the day the report was made, which starts its file name.
    const date = new Date(location.pathname.match(/\d{4}-\d\d-\d\d/)?.[0] + "T00:00");
    date.setDate(date.getDate() - ago[1] * ({ day: 1, week: 7, month: 30 }[ago[2]] ?? 0));
    return isNaN(date) ? null : date;
  }
  const date = new Date(/^\d{4}-\d\d-\d\d$/.test(text) ? text + "T00:00" : text);
  return isNaN(date) ? null : date;
}

function select(label, options) {
  const el = document.createElement("select");
  el.setAttribute("aria-label", label);
  el.className = "rounded-md bg-slate-900 px-3 py-2 text-slate-100 ring-1 ring-slate-700 focus:ring-sky-500 focus:outline-none";
  el.append(...options.map(([text, value]) => new Option(text, value)));
  el.addEventListener("change", filterJobs);
  return el;
}
const place = select("Location", [["All locations", ""], ["Hires in Brazil", "br"], ["In Portuguese", "pt"]]);
const age = select("Date", [["Any date", ""], ["Last 7 days", "7"], ["Last 15 days", "15"], ["Last 30 days", "30"],
  ["Last 90 days", "90"], ["No date", "none"]]);

function keepDate(li) {
  if (!age.value) return true;
  const date = jobDate(li);
  if (age.value === "none") return !date;
  const oldest = new Date();
  oldest.setHours(0, 0, 0, 0);
  oldest.setDate(oldest.getDate() - age.value);
  return date !== null && date >= oldest;
}

const none = document.createElement("p");
none.textContent = "No jobs match these filters. Try a longer period or all locations.";
none.hidden = true;
if (jobs.length) document.querySelector("main").append(none);

function filterJobs() {
  const keepPlace = { br: hiresInBrazil, pt: inPortuguese }[place.value] ?? (() => true);
  // Reports from before the filter bar have no applyFilters.
  if (window.applyFilters) applyFilters();
  else for (const el of document.querySelectorAll("section li")) el.hidden = false;
  let shown = 0;
  // A job listed by several sources shows once: the first copy that passes the filters.
  const seen = new Set();
  for (const card of document.querySelectorAll("section")) {
    let visible = 0;
    for (const li of card.querySelectorAll("li")) {
      const url = li.querySelector("a[href]")?.href, key = url && jobKey(url);
      li.hidden ||= !(keepPlace(li) && keepDate(li)) || seen.has(key);
      if (key && !li.hidden) seen.add(key);
      visible += !li.hidden;
    }
    card.hidden = !visible;
    shown += visible;
  }
  for (const h of document.querySelectorAll("h2[data-group]")) {
    const left = h.nextElementSibling.querySelectorAll("section:not([hidden]) li:not([hidden])").length;
    h.hidden = !left;
    const total = h.querySelector("span");
    if (total) total.textContent = `(${left} job${left === 1 ? "" : "s"})`;
  }
  none.hidden = shown > 0;
  const count = document.getElementById("shown");
  if (count) count.textContent = `${shown} jobs shown`;
}

const source = document.getElementById("source");
if (source) source.after(place, age);
else {
  const bar = document.createElement("div");
  bar.className = "mb-6 flex flex-wrap gap-3";
  bar.append(place, age);
  document.querySelector("section")?.parentElement.before(bar);
}
document.getElementById("shown")?.setAttribute("role", "status");
// Registered after the report's own listeners, so this runs last.
for (const el of [document.getElementById("q"), source]) el?.addEventListener("input", filterJobs);
source?.addEventListener("change", filterJobs);
filterJobs();
