"""Searches one careers page for job links, with a Scrapling browser fallback."""
import threading
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from jobs_finder import log
from jobs_finder.net import SESSION
from jobs_finder.terms import find_date, matches_term

JOB_URL_PATTERNS = (
    "/job", "/career", "/position", "/vaga", "/vacanc", "/opening",
    "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com",
    "smartrecruiters.com", "bamboohr.com", "recruitee.com",
    "teamtailor.com", "breezy.hr", "jobvite.com", "myworkdayjobs.com",
)
EXCLUDED_HOSTS = ("play.google.com", "apps.apple.com")

# JS-heavy sites (SPA with no links at all in the static HTML) always use
# Scrapling. Any other site only falls back to Scrapling if the plain
# request gets a 403/timeout (see find_job_links) -- this avoids running a
# real browser for the ~700 companies that work fine with a plain request.
STEALTH_FALLBACK_HOSTS = ("mercadolibre.com",)

# Each stealth fetch launches a headless Chromium (~300 MB). Without this the
# 100-wide pool could run 100 browsers at once.
MAX_STEALTH_WORKERS = 8
# Plain request timeout for careers pages: a site slower than this is not worth
# the wait across ~1000 pages.
PAGE_TIMEOUT_SECONDS = 6
_stealth_slots = threading.Semaphore(MAX_STEALTH_WORKERS)


def is_job_link(url: str) -> bool:
    parsed = urlparse(url)
    if any(host in parsed.netloc.lower() for host in EXCLUDED_HOSTS):
        return False
    return any(pattern in url.lower() for pattern in JOB_URL_PATTERNS)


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
