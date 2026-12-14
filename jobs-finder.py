#!/usr/bin/env python3
"""Search for a term (e.g. "Android") on the careers pages of companies
listed at https://github.com/yanirs/established-remote,
https://github.com/remoteintech/remote-jobs and
https://github.com/AfonsoFeliciano/Empresas-Brasileiras-Trabalho-Remoto,
plus the Rebase Jobs API (https://rebasedev.com.br/jobs/api) when
REBASE_JOBS_TOKEN is set and the open issues of https://github.com/velrino/jobs."""
import argparse
import html
import json
import logging
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from urllib3.util.retry import Retry

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("finder")

ESTABLISHED_REMOTE_README = "https://raw.githubusercontent.com/yanirs/established-remote/master/README.md"
REMOTEINTECH_TREE = "https://api.github.com/repos/remoteintech/remote-jobs/git/trees/main?recursive=1"
REMOTEINTECH_RAW = "https://raw.githubusercontent.com/remoteintech/remote-jobs/main/{path}"
AWESOME_REMOTE_README = (
    "https://raw.githubusercontent.com/fireball787b/awesome-remote-companies/main/README.md"
)
# Sources whose README is a `| Company | URL |` markdown table.
MARKDOWN_TABLE_SOURCES = (
    (
        "empresas-br",
        "https://raw.githubusercontent.com/AfonsoFeliciano/Empresas-Brasileiras-Trabalho-Remoto/main/README.md",
    ),
    # Archived repo, but still the largest list of Brazilian remote companies.
    ("remote-jobs-brazil", "https://raw.githubusercontent.com/lerrua/remote-jobs-brazil/master/README.md"),
)

# Job catalog, not a company list: searched by term through its API.
REBASE_JOBS_API = "https://rebasedev.com.br/api/v1/jobs"
REBASE_SUFFIX = " (via Rebase Jobs)"
# Job board kept as GitHub issues titled "[Company] Title — Location / Mode".
VELRINO_SEARCH_API = "https://api.github.com/search/issues"
VELRINO_SUFFIX = " (via velrino/jobs)"
VELRINO_TITLE_RE = re.compile(r"^\[([^\]]+)\]\s*(.+)$")
VELRINO_APPLY_RE = re.compile(r"## Original posting and application\s+(\S+)")
# Suffix marking a hit's source -> badge label in the HTML report.
SOURCE_BADGES = ((REBASE_SUFFIX, "Rebase Jobs"), (VELRINO_SUFFIX, "velrino/jobs"))

CACHE_FILE = Path(__file__).parent / ".companies_cache.json"
ENV_FILE = Path(__file__).parent / ".env"
REPORTS_DIR = Path(__file__).parent / "data"
CACHE_TTL_SECONDS = 24 * 60 * 60
# A bare User-Agent is not enough: some hosts 403 unless the request looks like a
# real navigation. Measured: 2 of 8 sampled 403s clear with these headers alone,
# no browser needed.
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}
MAX_WORKERS = 100
# Each stealth fetch launches a headless Chromium (~300 MB). Without this the
# 100-wide pool could run 100 browsers at once.
MAX_STEALTH_WORKERS = 8
# Plain request timeout for careers pages: a site slower than this is not worth
# the wait across ~1000 pages.
PAGE_TIMEOUT_SECONDS = 6
_stealth_slots = threading.Semaphore(MAX_STEALTH_WORKERS)

SESSION = requests.Session()
SESSION.headers.update(HEADERS)
_retry = Retry(total=2, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504])
_adapter = requests.adapters.HTTPAdapter(
    pool_connections=MAX_WORKERS, pool_maxsize=MAX_WORKERS, max_retries=_retry
)
SESSION.mount("http://", _adapter)
SESSION.mount("https://", _adapter)

ROW_RE = re.compile(r"^\[([^\]]+)\]\(([^)]+)\).*?:keyboard:\s*\[Jobs\]\(([^)]+)\)", re.MULTILINE)
MARKDOWN_TABLE_ROW_RE = re.compile(r"^\|\s*([^|]+?)\s*\|\s*(https?://\S+?)\s*\|", re.MULTILINE)
AWESOME_REMOTE_ROW_RE = re.compile(r"^\d+\.\s*\[([^\]]+)\]\((https?://[^)]+)\)", re.MULTILINE)
CAREERS_URL_RE = re.compile(r'^careers_url:\s*(\S+)', re.MULTILINE)
TITLE_RE = re.compile(r'^title:\s*"?([^"\n]+)"?', re.MULTILINE)

JOB_URL_PATTERNS = (
    "/job", "/career", "/position", "/vaga", "/vacanc", "/opening",
    "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com",
    "smartrecruiters.com", "bamboohr.com", "recruitee.com",
    "teamtailor.com", "breezy.hr", "jobvite.com", "myworkdayjobs.com",
)
EXCLUDED_HOSTS = ("play.google.com", "apps.apple.com")
# Profile pages, not careers pages: they answer 403/999 and would only spend a
# Scrapling browser launch each to yield nothing.
NON_CAREERS_HOSTS = ("linkedin.com", "facebook.com", "twitter.com", "x.com", "instagram.com")
# One host, many companies under different paths -- deduped by full URL, not host.
SHARED_ATS_HOSTS = tuple(p for p in JOB_URL_PATTERNS if not p.startswith("/")) + (
    "angel.co",
    "wellfound.com",
    "gupy.io",
    "solides.com",
    "indeedjobs.com",
    "recruiterbox.com",
)

DATE_PATTERNS = (
    r"\d+\s*(?:day|hour|minute|week|month)s?\s*ago",
    r"posted\s+(?:on\s+)?[a-z0-9,./ -]+\d{4}",
    r"\d{4}-\d{2}-\d{2}",
    r"\d{1,2}/\d{1,2}/\d{2,4}",
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2},?\s+\d{4}",
)
DATE_RE = re.compile("|".join(DATE_PATTERNS), re.IGNORECASE)


def find_date(text: str) -> str | None:
    match = DATE_RE.search(text)
    return match.group(0).strip() if match else None


def split_terms(term: str) -> list[str]:
    """ "Android, engineer manager" -> ["Android", "engineer manager"]."""
    return [t.strip() for t in term.split(",") if t.strip()]


def matches_term(text: str, term: str) -> bool:
    """Whole-word match of any comma-separated term, so "go" does not hit
    "Golang Designer" or /categories/."""
    text = text.lower()
    return any(
        re.search(rf"(?<![a-z0-9]){re.escape(t.lower())}(?![a-z0-9])", text) is not None
        for t in split_terms(term)
    )


def _add_job(by_company: dict, company: str, job: tuple[str, str, str | None]) -> None:
    """Groups a job under its company, skipping a link another term already found."""
    jobs = by_company.setdefault(company, [])
    if all(link != job[1] for _text, link, _date in jobs):
        jobs.append(job)

EXTRA_COMPANIES = [
    ("Nubank", "https://nubank.com.br/carreiras/"),
    ("iFood", "https://vagas.ifood.com.br/"),
    ("MercadoLivre", "https://careers-meli.mercadolibre.com/en/positions"),
    ("Pipefy", "https://www.pipefy.com/pt-br/carreiras"),
]
# Sources whose companies are Brazilian, for --br filtering.
BR_SOURCE_LABELS = {"empresas-br", "remote-jobs-brazil"}
BR_EXTRA_COMPANIES = {name for name, _url in EXTRA_COMPANIES}

# JS-heavy sites (SPA with no links at all in the static HTML) always use
# Scrapling. Any other site only falls back to Scrapling if the plain
# request gets a 403/timeout (see find_job_links) -- this avoids running a
# real browser for the ~700 companies that work fine with a plain request.
STEALTH_FALLBACK_HOSTS = ("mercadolibre.com",)


def is_job_link(url: str) -> bool:
    parsed = urlparse(url)
    if any(host in parsed.netloc.lower() for host in EXCLUDED_HOSTS):
        return False
    return any(pattern in url.lower() for pattern in JOB_URL_PATTERNS)


def fetch_established_remote() -> list[tuple[str, str]]:
    log.info("established-remote: downloading README...")
    resp = SESSION.get(ESTABLISHED_REMOTE_README, timeout=15)
    resp.raise_for_status()
    companies = [(name, jobs_url) for name, _company_url, jobs_url in ROW_RE.findall(resp.text)]
    log.info("established-remote: %d companies found", len(companies))
    return companies


def fetch_markdown_table(label: str, url: str) -> list[tuple[str, str]]:
    """For sources whose README is a `| Company | URL |` table."""
    log.info("%s: downloading README...", label)
    resp = SESSION.get(url, timeout=15)
    resp.raise_for_status()
    companies = [
        (name, company_url)
        for name, company_url in MARKDOWN_TABLE_ROW_RE.findall(resp.text)
        if name.lower() not in ("empresa", "name")
    ]
    log.info("%s: %d companies found", label, len(companies))
    return companies


def fetch_awesome_remote_companies() -> list[tuple[str, str]]:
    log.info("awesome-remote: downloading README...")
    resp = SESSION.get(AWESOME_REMOTE_README, timeout=15)
    resp.raise_for_status()
    try:
        section = resp.text.split("## Companies")[1].split("## Compare")[0]
    except IndexError:
        log.warning("awesome-remote: 'Companies' section not found, skipping source")
        return []
    companies = AWESOME_REMOTE_ROW_RE.findall(section)
    log.info("awesome-remote: %d companies found", len(companies))
    return companies


def _fetch_remoteintech_company(path: str) -> tuple[str, str] | None:
    try:
        resp = SESSION.get(REMOTEINTECH_RAW.format(path=path), timeout=10)
        resp.raise_for_status()
    except requests.RequestException as exc:
        log.warning("remoteintech: failed to download %s (%s)", path, exc)
        return None
    careers_match = CAREERS_URL_RE.search(resp.text)
    title_match = TITLE_RE.search(resp.text)
    if not careers_match:
        return None
    name = title_match.group(1).strip() if title_match else path
    return name, careers_match.group(1).strip()


def fetch_remoteintech() -> list[tuple[str, str]]:
    log.info("remoteintech: listing company files...")
    resp = SESSION.get(REMOTEINTECH_TREE, timeout=15)
    resp.raise_for_status()
    tree = resp.json().get("tree", [])
    paths = [t["path"] for t in tree if t["path"].startswith("src/companies/") and t["path"].endswith(".md")]
    log.info("remoteintech: %d files to download", len(paths))

    companies = []
    done = 0
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        for result in pool.map(_fetch_remoteintech_company, paths):
            done += 1
            if done % 100 == 0:
                log.info("remoteintech: %d/%d files processed", done, len(paths))
            if result:
                companies.append(result)
    log.info("remoteintech: %d companies with careers_url", len(companies))
    return companies


def _load_cache() -> list[tuple[str, str]] | None:
    if not CACHE_FILE.exists():
        return None
    try:
        data = json.loads(CACHE_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    if time.time() - data.get("timestamp", 0) > CACHE_TTL_SECONDS:
        return None
    return [tuple(c) for c in data["companies"]]


def _save_cache(companies: list[tuple[str, str]]) -> None:
    CACHE_FILE.write_text(json.dumps({"timestamp": time.time(), "companies": companies}))


def _drop_repeated_hosts(companies: list[tuple[str, str, bool]]) -> list[tuple[str, str, bool]]:
    """Keeps the first URL seen per host, so a company listed by several sources is
    only checked once. Sources are concatenated best-first, so the earlier entry is
    the more specific careers URL and a later plain company site is dropped.

    Shared ATS hosts are the exception: one host serves many companies under
    different paths, so there the whole URL is the key."""
    seen = set()
    unique = []
    for name, url, is_br in companies:
        parsed = urlparse(url.lower())
        host = parsed.netloc.removeprefix("www.")
        if not host or any(bad in host for bad in NON_CAREERS_HOSTS):
            continue
        if any(ats in host for ats in SHARED_ATS_HOSTS):
            key = (host, parsed.path.rstrip("/"), parsed.query)
        else:
            key = host
        if key in seen:
            continue
        seen.add(key)
        unique.append((name, url, is_br))
    return unique


def fetch_companies(force: bool = False) -> list[tuple[str, str, bool]]:
    if not force:
        cached = _load_cache()
        if cached is not None:
            log.info("using cache (%d companies, %s)", len(cached), CACHE_FILE)
            return cached

    with ThreadPoolExecutor(max_workers=2 + len(MARKDOWN_TABLE_SOURCES)) as pool:
        established_future = pool.submit(fetch_established_remote)
        remoteintech_future = pool.submit(fetch_remoteintech)
        awesome_future = pool.submit(fetch_awesome_remote_companies)
        table_futures = [pool.submit(fetch_markdown_table, label, url) for label, url in MARKDOWN_TABLE_SOURCES]
        # EXTRA_COMPANIES first: hand-picked careers URLs must win the host filter
        # below over the plain company sites the extra sources list.
        extra = [(name, url, name in BR_EXTRA_COMPANIES) for name, url in EXTRA_COMPANIES]
        companies = (
            extra
            + [(name, url, False) for name, url in established_future.result()]
            + [(name, url, False) for name, url in remoteintech_future.result()]
        )
        for label, future in zip((label for label, _url in MARKDOWN_TABLE_SOURCES), table_futures):
            companies += [(name, url, label in BR_SOURCE_LABELS) for name, url in future.result()]
        companies += [(name, url, False) for name, url in awesome_future.result()]
    log.info("total: %d companies combined", len(companies))
    companies = _drop_repeated_hosts(companies)
    log.info("total: %d companies after dedupe", len(companies))
    _save_cache(companies)
    return companies


def _has_links(html: str) -> bool:
    """Whether the page has any anchor at all, regardless of the search term."""
    return BeautifulSoup(html, "lxml").find("a", href=True) is not None


def _extract_job_links(html: str, base_url: str, term: str) -> list[tuple[str, str, str | None]]:
    soup = BeautifulSoup(html, "lxml")
    links = []
    seen = set()
    for a in soup.find_all("a", href=True):
        text = a.get_text(" ", strip=True)
        href = a["href"]
        if matches_term(text, term) or matches_term(href, term):
            full_url = urljoin(base_url, href)
            if is_job_link(full_url) and full_url not in seen:
                seen.add(full_url)
                context = a.parent.get_text(" ", strip=True) if a.parent else text
                date = find_date(context)
                links.append((text or full_url, full_url, date))
    return links


def _fetch_with_stealth(url: str, term: str) -> tuple[str, list[tuple[str, str, str | None]]]:
    from scrapling.fetchers import StealthyFetcher

    try:
        with _stealth_slots:
            # One attempt, 20s: Scrapling's default (3 x 30s) spent 90s on a single
            # dead site in a 147s run. Images/fonts/CSS are not needed to read links.
            page = StealthyFetcher.fetch(url, headless=True, retries=1, timeout=20_000, disable_resources=True)
    except Exception as exc:
        log.warning("scrapling: failed to access %s (%s)", url, exc)
        return "error", []
    if not page.status or page.status >= 400:
        log.warning("scrapling: %s returned status %s", url, page.status)
        return "error", []
    return "ok", _extract_job_links(page.html_content, page.url, term)


def find_job_links(url: str, term: str) -> tuple[str, list[tuple[str, str, str | None]]]:
    """Returns (status, [(job_text, absolute_url, date_or_None), ...]).
    status is one of: "ok", "empty", "error".

    "empty" means the page was never really searched: it answered 200 but no
    link survived parsing, and the stealth retry did not find any either."""
    needs_stealth = any(host in url.lower() for host in STEALTH_FALLBACK_HOSTS)
    if needs_stealth:
        return _fetch_with_stealth(url, term)

    try:
        resp = SESSION.get(url, timeout=PAGE_TIMEOUT_SECONDS)
        resp.raise_for_status()
    except requests.RequestException as exc:
        status = getattr(exc.response, "status_code", None)
        # Only 403 (anti-bot) goes to the browser. A timeout means the site is down
        # or too slow, and a browser would just wait on it longer.
        if status == 403:
            log.info("fallback to scrapling: %s (%s)", url, exc)
            return _fetch_with_stealth(url, term)
        log.warning("error accessing %s (%s)", url, exc)
        return "error", []

    links = _extract_job_links(resp.text, resp.url, term)
    if links or _has_links(resp.text):
        return "ok", links
    # 200 with no <a href> at all: an SPA that renders its listings in JS. A plain
    # request can never match here, so retry in a browser before calling it "ok".
    log.info("fallback to scrapling (no links in static HTML): %s", url)
    status, links = _fetch_with_stealth(url, term)
    if status == "error":
        return "error", []
    return ("ok" if links else "empty"), links


def search_rebase_jobs(term: str) -> list[tuple[str, str, list[tuple[str, str, str | None]]]]:
    """Searches the Rebase Jobs catalog by title. Returns hits in main()'s format,
    one entry per company. Never raises: a failure here must not throw away the
    minutes-long scan of the careers pages."""
    token = os.environ.get("REBASE_JOBS_TOKEN")
    if not token:
        log.info("rebase: REBASE_JOBS_TOKEN not set, skipping (get one at https://rebasedev.com.br/jobs/perfil/agentes)")
        return []
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    by_company: dict[str, list[tuple[str, str, str | None]]] = {}
    for single_term in split_terms(term):
        _search_rebase_term(single_term, headers, by_company)
    log.info("rebase: %d jobs found", sum(len(jobs) for jobs in by_company.values()))
    return [(name + REBASE_SUFFIX, "https://rebasedev.com.br/jobs", jobs) for name, jobs in by_company.items()]


def _search_rebase_term(term: str, headers: dict, by_company: dict) -> None:
    page, pages = 1, 1
    while page <= pages:
        try:
            resp = SESSION.get(
                REBASE_JOBS_API,
                params={"q": term, "onde": "titulo", "por_pagina": 50, "pagina": page},
                headers=headers,
                timeout=15,
            )
            if resp.status_code in (401, 403, 422):
                message = resp.json().get("error", {}).get("message", resp.text)
                if resp.status_code == 403:
                    message += " (accept the terms at https://rebasedev.com.br/jobs/perfil/aceite)"
                log.warning("rebase: %s %s", resp.status_code, message)
                return
            resp.raise_for_status()
            body = resp.json()
        except (requests.RequestException, ValueError) as exc:
            log.warning("rebase: request failed (%s)", exc)
            return
        for job in body["data"]:
            company = (job.get("company") or {}).get("name") or "Unknown company"
            link = job.get("apply_url") or job["url"]
            date = (job.get("published_at") or "")[:10] or None
            _add_job(by_company, company, (job["title"], link, date))
        pages = body["meta"]["paginas"]
        page += 1


# ANSI colors only on a real terminal, so piping to a file stays plain text.
USE_COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ


def color(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if USE_COLOR else text


def search_velrino_jobs(term: str, br: bool) -> list[tuple[str, str, list[tuple[str, str, str | None]]]]:
    """Searches the open issues of github.com/velrino/jobs by title. Returns hits in
    main()'s format, one entry per company. Never raises, like search_rebase_jobs.
    With br, keeps only issues labeled region:brazil."""
    by_company: dict[str, list[tuple[str, str, str | None]]] = {}
    for single_term in split_terms(term):
        _search_velrino_term(single_term, br, by_company)
    log.info("velrino: %d jobs found", sum(len(jobs) for jobs in by_company.values()))
    return [(name + VELRINO_SUFFIX, "https://github.com/velrino/jobs/issues", jobs) for name, jobs in by_company.items()]


def _search_velrino_term(term: str, br: bool, by_company: dict) -> None:
    query = f'repo:velrino/jobs is:issue state:open in:title "{term}"'
    if br:
        query += " label:region:brazil"
    # ponytail: unauthenticated search API (10 calls/min, 1000 results max); add a
    # GITHUB_TOKEN header if a broad term ever hits that ceiling.
    page, seen, total = 1, 0, 1
    while seen < min(total, 1000):
        try:
            resp = SESSION.get(
                VELRINO_SEARCH_API,
                params={"q": query, "per_page": 100, "page": page},
                headers={"Accept": "application/vnd.github+json"},
                timeout=15,
            )
            resp.raise_for_status()
            body = resp.json()
        except (requests.RequestException, ValueError) as exc:
            log.warning("velrino: request failed (%s)", exc)
            return
        items = body["items"]
        if not items:
            break
        total, seen, page = body["total_count"], seen + len(items), page + 1
        for issue in items:
            title_match = VELRINO_TITLE_RE.match(issue["title"])
            company, title = title_match.groups() if title_match else ("Unknown company", issue["title"])
            # GitHub search is stemmed and fuzzy; keep the same whole-word rule as the scraper.
            if not matches_term(title, term):
                continue
            apply_match = VELRINO_APPLY_RE.search(issue.get("body") or "")
            link = apply_match.group(1) if apply_match else issue["html_url"]
            _add_job(by_company, company, (title, link, issue["created_at"][:10]))


def _html_link(url: str, css: str = "") -> str:
    """Scraped hrefs are untrusted: only http(s) becomes a clickable link, so a
    javascript: URL can't run when the report is opened."""
    escaped = html.escape(url)
    if urlparse(url).scheme in ("http", "https"):
        return f'<a href="{escaped}" target="_blank" rel="noopener" class="{css}">{escaped}</a>'
    return f'<span class="{css}">{escaped}</span>'


def _stat_card(label: str, value: int, css: str) -> str:
    return (
        f'<div class="rounded-xl bg-slate-900 p-4 shadow-sm ring-1 ring-slate-800">'
        f'<div class="text-sm text-slate-400">{label}</div>'
        f'<div class="mt-1 text-3xl font-semibold {css}">{value}</div></div>'
    )


def _company_card(name: str, jobs_url: str, job_links: list) -> str:
    badge = ""
    for suffix, label in SOURCE_BADGES:
        if name.endswith(suffix):
            name = name.removesuffix(suffix)
            badge = f'<span class="rounded-full bg-violet-500/15 px-2 py-0.5 text-xs font-medium text-violet-300">{label}</span>'
    jobs = "".join(
        '<li class="py-3">'
        '<div class="flex flex-wrap items-baseline justify-between gap-2">'
        f'<span class="font-medium text-slate-100">{html.escape(text)}</span>'
        + (f'<span class="rounded bg-amber-500/10 px-2 py-0.5 text-xs text-amber-300">{html.escape(when)}</span>' if when else "")
        + "</div>"
        + _html_link(link, "mt-1 block truncate text-sm text-sky-400 hover:underline")
        + "</li>"
        for text, link, when in job_links
    )
    return (
        '<section class="rounded-xl bg-slate-900 p-5 shadow-sm ring-1 ring-slate-800">'
        '<header class="flex flex-wrap items-center gap-2">'
        f'<h3 class="text-lg font-semibold text-slate-100">{html.escape(name)}</h3>{badge}'
        f'<span class="ml-auto rounded-full bg-slate-800 px-2 py-0.5 text-xs text-slate-300">{len(job_links)} job{"s" if len(job_links) != 1 else ""}</span>'
        "</header>"
        + _html_link(jobs_url, "block truncate text-xs text-slate-500 hover:underline")
        + f'<ul class="mt-2 divide-y divide-slate-800">{jobs}</ul></section>'
    )


def _job_matches(job: tuple[str, str, str | None], term: str) -> bool:
    return matches_term(job[0], term) or matches_term(job[1], term)


def _filter_jobs(hits: list, keep) -> list:
    """Same hits, keeping only the jobs where keep(job) holds; drops emptied companies."""
    filtered = [(name, url, [job for job in jobs if keep(job)]) for name, url, jobs in hits]
    return [hit for hit in filtered if hit[2]]


def _count_jobs(hits: list) -> int:
    return sum(len(job_links) for _name, _url, job_links in hits)


def group_by_term(term: str, hits: list) -> list[tuple[str, list]]:
    """[(term, hits), ...] for each comma-separated term, skipping empty ones. A job
    matching several terms shows in each; one matching none (fuzzy API search)
    lands in "other"."""
    terms = split_terms(term)
    groups = [(t, _filter_jobs(hits, lambda job, t=t: _job_matches(job, t))) for t in terms]
    groups.append(("other", _filter_jobs(hits, lambda job: not any(_job_matches(job, t) for t in terms))))
    return [(t, group) for t, group in groups if group]


def write_html_report(term: str, br: bool, stats: dict[str, int], hits: list, out_dir: Path = REPORTS_DIR) -> Path:
    """Writes the summary to data/<date>-<term>[-br].html and returns the path.
    Styled with the Tailwind CDN, so the page needs internet to look right."""
    today = date.today().isoformat()
    slug = re.sub(r"[^a-z0-9]+", "-", term.lower()).strip("-") or "search"
    path = out_dir / f"{today}-{slug}{'-br' if br else ''}.html"
    total_jobs = sum(len(job_links) for _name, _url, job_links in hits)
    if len(split_terms(term)) > 1:
        sections = "".join(
            f'<h2 class="mb-4 mt-10 text-xl font-semibold text-slate-100">{html.escape(t)} '
            f'<span class="text-base font-normal text-slate-400">({_count_jobs(group)} jobs)</span></h2>'
            f'<div class="space-y-4">{"".join(_company_card(*hit) for hit in group)}</div>'
            for t, group in group_by_term(term, hits)
        )
    else:
        sections = f'<div class="space-y-4">{"".join(_company_card(*hit) for hit in hits)}</div>' if hits else ""
    title = f"Jobs: {html.escape(term)}"
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"""<!DOCTYPE html>
<html lang="en" style="color-scheme: dark"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} ({today})</title>
<script src="https://cdn.jsdelivr.net/npm/@tailwindcss/browser@4"></script>
</head>
<body class="bg-slate-950 text-slate-300 antialiased">
<main class="mx-auto max-w-4xl px-4 py-10">
<header class="mb-8">
<h1 class="text-3xl font-bold text-slate-100">{title}</h1>
<p class="mt-1 text-slate-400">{today}{" · Brazilian companies only" if br else ""}</p>
</header>
<div class="mb-10 grid grid-cols-2 gap-4 sm:grid-cols-4">
{_stat_card("Companies checked", stats["checked"], "text-slate-100")}
{_stat_card("✔ OK", stats["ok"], "text-emerald-400")}
{_stat_card("○ Empty", stats["empty"], "text-amber-400")}
{_stat_card("✘ Error", stats["error"], "text-rose-400")}
</div>
<h2 class="mb-4 text-xl font-semibold text-slate-100">{len(hits)} companies, {total_jobs} jobs found with '{html.escape(term)}'</h2>
{sections or '<p class="text-slate-400">No jobs found.</p>'}
</main>
</body></html>
""")
    return path


def load_env_file(path: Path = ENV_FILE) -> None:
    """Minimal .env reader (KEY=value per line). A variable already set in the
    shell wins over the file."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        key, sep, value = line.strip().removeprefix("export ").partition("=")
        if sep and key and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def main() -> None:
    load_env_file()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("term", help='Search term(s), comma-separated for any of them, e.g. "Android, engineer manager"')
    parser.add_argument("--limit", type=int, default=0, help="Limit the number of companies (0 = all)")
    parser.add_argument("--force", action="store_true", help="Ignore cache and fetch the company list again")
    parser.add_argument("--br", action="store_true", help="Search only Brazilian companies")
    args = parser.parse_args()

    companies = fetch_companies(force=args.force)
    if args.br:
        companies = [(name, url) for name, url, is_br in companies if is_br]
    else:
        companies = [(name, url) for name, url, _is_br in companies]
    if args.limit:
        companies = companies[: args.limit]

    log.info("searching for '%s' across %d careers pages...", args.term, len(companies))

    hits = []
    ok_count = 0
    empty_count = 0
    error_count = 0
    done = 0

    def check(company: tuple[str, str]):
        name, jobs_url = company
        status, job_links = find_job_links(jobs_url, args.term)
        return name, jobs_url, status, job_links

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        for name, jobs_url, status, job_links in pool.map(check, companies):
            done += 1
            if status == "ok":
                ok_count += 1
            elif status == "empty":
                empty_count += 1
            else:
                error_count += 1
            if done % 50 == 0:
                log.info("progress: %d/%d pages checked", done, len(companies))
            if job_links:
                hits.append((name, jobs_url, job_links))
                log.info("match: %s", name)

    # Rebase lists foreign companies hiring in Brazil, so it is not part of --br.
    if not args.br:
        hits += search_rebase_jobs(args.term)
    hits += search_velrino_jobs(args.term, args.br)

    print(color("\n━━━ Summary ━━━", "1"))
    print(f"Companies checked: {color(str(len(companies)), '1')}")
    print(f"  {color('✔ OK:', '32')} {ok_count}")
    print(f"  {color('○ Empty (no links even in a browser):', '33')} {empty_count}")
    print(f"  {color('✘ Error:', '31')} {error_count}")
    total_jobs = sum(len(job_links) for _name, _url, job_links in hits)
    print(color(f"\n{len(hits)} companies, {total_jobs} jobs found with '{args.term}':\n", "1"))
    multi = len(split_terms(args.term)) > 1
    for group_term, group in group_by_term(args.term, hits) if multi else [(args.term, hits)]:
        if multi:
            print(color(f"━━ {group_term} ({_count_jobs(group)} jobs) ━━\n", "1;35"))
        for name, jobs_url, job_links in group:
            print(f"{color('▸ ' + name, '1;36')}  {color(jobs_url, '2')}")
            for text, link, date in job_links:
                suffix = f"  {color(f'[{date}]', '33')}" if date else ""
                print(f"    • {color(text, '1')}{suffix}")
                print(f"      {color(link, '34')}")
            print()

    stats = {"checked": len(companies), "ok": ok_count, "empty": empty_count, "error": error_count}
    report = write_html_report(args.term, args.br, stats, hits)
    print(f"HTML report: {color(str(report), '1')}")


if __name__ == "__main__":
    main()
