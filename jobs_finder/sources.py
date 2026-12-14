"""Combined list of companies to check, from public remote-company lists."""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests

from jobs_finder import CACHE_FILE, log
from jobs_finder.net import MAX_WORKERS, SESSION
from jobs_finder.scraper import JOB_URL_PATTERNS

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
CACHE_TTL_SECONDS = 24 * 60 * 60

ROW_RE = re.compile(r"^\[([^\]]+)\]\(([^)]+)\).*?:keyboard:\s*\[Jobs\]\(([^)]+)\)", re.MULTILINE)
MARKDOWN_TABLE_ROW_RE = re.compile(r"^\|\s*([^|]+?)\s*\|\s*(https?://\S+?)\s*\|", re.MULTILINE)
AWESOME_REMOTE_ROW_RE = re.compile(r"^\d+\.\s*\[([^\]]+)\]\((https?://[^)]+)\)", re.MULTILINE)
CAREERS_URL_RE = re.compile(r'^careers_url:\s*(\S+)', re.MULTILINE)
TITLE_RE = re.compile(r'^title:\s*"?([^"\n]+)"?', re.MULTILINE)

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

EXTRA_COMPANIES = [
    ("Nubank", "https://nubank.com.br/carreiras/"),
    ("iFood", "https://vagas.ifood.com.br/"),
    ("MercadoLivre", "https://careers-meli.mercadolibre.com/en/positions"),
    ("Pipefy", "https://www.pipefy.com/pt-br/carreiras"),
]
# Sources whose companies are Brazilian, for --br filtering.
BR_SOURCE_LABELS = {"empresas-br", "remote-jobs-brazil"}
BR_EXTRA_COMPANIES = {name for name, _url in EXTRA_COMPANIES}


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
