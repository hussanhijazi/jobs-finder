"""Job boards searched by term through an API: Rebase Jobs and velrino/jobs."""
import os
import re

import requests

from jobs_finder import log
from jobs_finder.net import SESSION
from jobs_finder.terms import add_job, matches_term, split_terms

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
            add_job(by_company, company, (job["title"], link, date))
        pages = body["meta"]["paginas"]
        page += 1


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
            add_job(by_company, company, (title, link, issue["created_at"][:10]))
