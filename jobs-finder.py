#!/usr/bin/env python3
"""Search for a term (e.g. "Android") on the careers pages of companies
listed at https://github.com/yanirs/established-remote and
https://github.com/remoteintech/remote-jobs."""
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

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("finder")

ESTABLISHED_REMOTE_README = "https://raw.githubusercontent.com/yanirs/established-remote/master/README.md"
REMOTEINTECH_TREE = "https://api.github.com/repos/remoteintech/remote-jobs/git/trees/main?recursive=1"
REMOTEINTECH_RAW = "https://raw.githubusercontent.com/remoteintech/remote-jobs/main/{path}"
NODESK_COMPANIES_URL = "https://nodesk.co/remote-companies/"
NODESK_PROFILE_URL = "https://nodesk.co/remote-companies/{slug}/"
NODESK_WORKERS = 8

CACHE_FILE = Path(__file__).parent / ".companies_cache.json"
CACHE_TTL_SECONDS = 24 * 60 * 60
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}
MAX_WORKERS = 50

SESSION = requests.Session()
SESSION.headers.update(HEADERS)
_adapter = requests.adapters.HTTPAdapter(pool_connections=MAX_WORKERS, pool_maxsize=MAX_WORKERS)
SESSION.mount("http://", _adapter)
SESSION.mount("https://", _adapter)

ROW_RE = re.compile(r"^\[([^\]]+)\]\(([^)]+)\).*?:keyboard:\s*\[Jobs\]\(([^)]+)\)", re.MULTILINE)
CAREERS_URL_RE = re.compile(r'^careers_url:\s*(\S+)', re.MULTILINE)
TITLE_RE = re.compile(r'^title:\s*"?([^"\n]+)"?', re.MULTILINE)
NODESK_NAME_RE = re.compile(r'"name":"([^"]+)"')
NODESK_URL_RE = re.compile(r'"url":"([^"]+)"')

JOB_URL_PATTERNS = (
    "/job", "/career", "/position", "/vaga", "/vacanc", "/opening",
    "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com",
    "smartrecruiters.com", "bamboohr.com", "recruitee.com",
    "teamtailor.com", "breezy.hr", "jobvite.com", "myworkdayjobs.com",
)
EXCLUDED_HOSTS = ("play.google.com", "apps.apple.com")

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

EXTRA_COMPANIES = [
    ("Nubank", "https://nubank.com.br/carreiras/"),
    ("iFood", "https://vagas.ifood.com.br/"),
    ("MercadoLivre", "https://careers-meli.mercadolibre.com/en/positions"),
]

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
    lock = threading.Lock()
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        for result in pool.map(_fetch_remoteintech_company, paths):
            with lock:
                done += 1
                if done % 100 == 0:
                    log.info("remoteintech: %d/%d files processed", done, len(paths))
            if result:
                companies.append(result)
    log.info("remoteintech: %d companies with careers_url", len(companies))
    return companies


def _fetch_nodesk_company(slug: str) -> tuple[str, str] | None:
    from scrapling.fetchers import StealthyFetcher

    try:
        page = StealthyFetcher.fetch(NODESK_PROFILE_URL.format(slug=slug), headless=True)
    except Exception as exc:
        log.warning("nodesk: failed to access %s (%s)", slug, exc)
        return None
    if not page.status or page.status >= 400:
        return None
    name_match = NODESK_NAME_RE.search(page.html_content)
    url_match = NODESK_URL_RE.search(page.html_content)
    if not url_match:
        return None
    name = name_match.group(1) if name_match else slug
    return name, url_match.group(1).replace("\\u0026", "&")


def fetch_nodesk() -> list[tuple[str, str]]:
    from scrapling.fetchers import StealthyFetcher

    log.info("nodesk: listing companies...")
    try:
        page = StealthyFetcher.fetch(NODESK_COMPANIES_URL, headless=True)
    except Exception as exc:
        log.warning("nodesk: failed to list companies (%s)", exc)
        return []

    slugs = set()
    for a in page.css("a"):
        href = a.attrib.get("href", "")
        if href.startswith("/remote-companies/") and href not in ("/remote-companies/", "/remote-companies/new/"):
            slugs.add(href.strip("/").split("/")[-1])
    log.info("nodesk: %d companies found, fetching each one's site...", len(slugs))

    companies = []
    done = 0
    lock = threading.Lock()
    with ThreadPoolExecutor(max_workers=NODESK_WORKERS) as pool:
        for result in pool.map(_fetch_nodesk_company, sorted(slugs)):
            with lock:
                done += 1
                if done % 50 == 0:
                    log.info("nodesk: %d/%d profiles processed", done, len(slugs))
            if result:
                companies.append(result)
    log.info("nodesk: %d companies with a site", len(companies))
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


def fetch_companies(force: bool = False) -> list[tuple[str, str]]:
    if not force:
        cached = _load_cache()
        if cached is not None:
            log.info("using cache (%d companies, %s)", len(cached), CACHE_FILE)
            return cached

    with ThreadPoolExecutor(max_workers=3) as pool:
        established_future = pool.submit(fetch_established_remote)
        remoteintech_future = pool.submit(fetch_remoteintech)
        nodesk_future = pool.submit(fetch_nodesk)
        companies = established_future.result() + remoteintech_future.result() + nodesk_future.result()
    companies += EXTRA_COMPANIES
    log.info("total: %d companies combined", len(companies))
    _save_cache(companies)
    return companies


def _extract_job_links(html: str, base_url: str, term: str) -> list[tuple[str, str, str | None]]:
    soup = BeautifulSoup(html, "html.parser")
    term_lower = term.lower()
    links = []
    seen = set()
    for a in soup.find_all("a", href=True):
        text = a.get_text(" ", strip=True)
        href = a["href"]
        if term_lower in text.lower() or term_lower in href.lower():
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
    status is one of: "ok", "error"."""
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
    return "ok", _extract_job_links(resp.text, resp.url, term)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("term", help='Search term, e.g. "Android"')
    parser.add_argument("--limit", type=int, default=0, help="Limit the number of companies (0 = all)")
    parser.add_argument("--force", action="store_true", help="Ignore cache and fetch the company list again")
    args = parser.parse_args()

    companies = fetch_companies(force=args.force)
    if args.limit:
        companies = companies[: args.limit]

    log.info("searching for '%s' across %d careers pages...", args.term, len(companies))

    hits = []
    ok_count = 0
    error_count = 0
    done = 0
    lock = threading.Lock()

    def check(company: tuple[str, str]):
        name, jobs_url = company
        status, job_links = find_job_links(jobs_url, args.term)
        return name, jobs_url, status, job_links

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        for name, jobs_url, status, job_links in pool.map(check, companies):
            with lock:
                done += 1
                if status == "ok":
                    ok_count += 1
                else:
                    error_count += 1
                if done % 50 == 0:
                    log.info("progress: %d/%d pages checked", done, len(companies))
            if job_links:
                hits.append((name, jobs_url, job_links))
                log.info("match: %s", name)

    print(f"\nCompanies checked: {len(companies)}")
    print(f"  OK: {ok_count}")
    print(f"  Error: {error_count}")
    print(f"\n{len(hits)} companies found with '{args.term}':\n")
    for name, jobs_url, job_links in hits:
        print(f"- {name} ({jobs_url})")
        for text, link, date in job_links:
            suffix = f" [{date}]" if date else ""
            print(f"    * {text}: {link}{suffix}")


if __name__ == "__main__":
    main()
