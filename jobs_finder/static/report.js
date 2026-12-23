// Added by the dashboard to every report it serves, old ones included.

// "Adapt CV" button per job.
for (const li of document.querySelectorAll("section li")) {
  const link = li.querySelector("a[href]");
  if (!link) continue;
  const button = document.createElement("a");
  button.href = "/adapt?" + new URLSearchParams({
    title: li.querySelector("span").textContent,
    company: li.closest("section").querySelector("h3").textContent,
    url: link.href,
  });
  button.target = "_blank";
  button.textContent = "Adapt CV";
  button.className = "mt-2 inline-block rounded-lg bg-slate-800 px-3 py-1 text-sm text-slate-100 hover:bg-slate-700";
  li.append(button);
}

// Link to each CV already adapted to a job.
async function showCvs() {
  const cvs = await (await fetch("/cvs")).json();
  for (const old of document.querySelectorAll("[data-cv]")) old.remove();
  for (const li of document.querySelectorAll("section li")) {
    for (const cv of cvs.filter((c) => c.url && c.url === li.querySelector("a[href]")?.href)) {
      const link = document.createElement("a");
      link.dataset.cv = "";
      link.href = "/cvs/" + encodeURI(cv.name);
      link.target = "_blank";
      link.textContent = "Open CV: " + cv.version;
      link.className = "ml-2 mt-2 inline-block rounded-lg bg-emerald-700 px-3 py-1 text-sm text-white hover:bg-emerald-600";
      li.append(link);
    }
  }
}
showCvs();
// The CV is made in another tab: look again when the user comes back to this one.
document.addEventListener("visibilitychange", () => { if (!document.hidden) showCvs(); });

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
  el.className = "rounded-lg bg-slate-900 px-3 py-2 text-slate-100 ring-1 ring-slate-700 focus:ring-sky-500 focus:outline-none";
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

function filterJobs() {
  const keepPlace = { br: hiresInBrazil, pt: inPortuguese }[place.value] ?? (() => true);
  // Reports from before the filter bar have no applyFilters.
  if (window.applyFilters) applyFilters();
  else for (const el of document.querySelectorAll("section li")) el.hidden = false;
  let shown = 0;
  for (const card of document.querySelectorAll("section")) {
    let visible = 0;
    for (const li of card.querySelectorAll("li")) {
      li.hidden ||= !(keepPlace(li) && keepDate(li));
      visible += !li.hidden;
    }
    card.hidden = !visible;
    shown += visible;
  }
  for (const h of document.querySelectorAll("h2[data-group]")) {
    h.hidden = !h.nextElementSibling.querySelector("section:not([hidden])");
  }
  const count = document.getElementById("shown");
  if (count) count.textContent = `${shown} jobs shown`;
}

const source = document.getElementById("source");
if (source) source.after(place, age);
else document.querySelector("section")?.parentElement.before(place, age);
// Registered after the report's own listeners, so this runs last.
for (const el of [document.getElementById("q"), source]) el?.addEventListener("input", filterJobs);
source?.addEventListener("change", filterJobs);
