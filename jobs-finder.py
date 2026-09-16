#!/usr/bin/env python3
"""Search for a term (e.g. "Android") on the careers pages of companies
listed at https://github.com/yanirs/established-remote,
https://github.com/remoteintech/remote-jobs and
https://github.com/AfonsoFeliciano/Empresas-Brasileiras-Trabalho-Remoto."""
import argparse
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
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

CACHE_FILE = Path(__file__).parent / ".companies_cache.json"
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
MAX_WORKERS = 50
# Each stealth fetch launches a headless Chromium. Without this the 50-wide pool
# could run 50 browsers at once.
MAX_STEALTH_WORKERS = 4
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


def matches_term(text: str, term: str) -> bool:
    """Whole-word match, so "go" does not hit "Golang Designer" or /categories/."""
    return re.search(rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])", text.lower()) is not None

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
    return BeautifulSoup(html, "html.parser").find("a", href=True) is not None


def _extract_job_links(html: str, base_url: str, term: str) -> list[tuple[str, str, str | None]]:
    soup = BeautifulSoup(html, "html.parser")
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
            page = StealthyFetcher.fetch(url, headless=True)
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
        resp = SESSION.get(url, timeout=10)
        resp.raise_for_status()
    except requests.RequestException as exc:
        status = getattr(exc.response, "status_code", None)
        if status == 403 or isinstance(exc, requests.Timeout):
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("term", help='Search term, e.g. "Android"')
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

    print(f"\nCompanies checked: {len(companies)}")
    print(f"  OK: {ok_count}")
    print(f"  Empty (no links even in a browser): {empty_count}")
    print(f"  Error: {error_count}")
    print(f"\n{len(hits)} companies found with '{args.term}':\n")
    for name, jobs_url, job_links in hits:
        print(f"- {name} ({jobs_url})")
        for text, link, date in job_links:
            suffix = f" [{date}]" if date else ""
            print(f"    * {text}: {link}{suffix}")


if __name__ == "__main__":
    main()
