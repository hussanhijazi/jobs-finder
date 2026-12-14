"""Search-term matching, job dates and grouping of hits by term."""
import re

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


def add_job(by_company: dict, company: str, job: tuple[str, str, str | None]) -> None:
    """Groups a job under its company, skipping a link another term already found."""
    jobs = by_company.setdefault(company, [])
    if all(link != job[1] for _text, link, _date in jobs):
        jobs.append(job)


def _job_matches(job: tuple[str, str, str | None], term: str) -> bool:
    return matches_term(job[0], term) or matches_term(job[1], term)


def _filter_jobs(hits: list, keep) -> list:
    """Same hits, keeping only the jobs where keep(job) holds; drops emptied companies."""
    filtered = [(name, url, [job for job in jobs if keep(job)]) for name, url, jobs in hits]
    return [hit for hit in filtered if hit[2]]


def count_jobs(hits: list) -> int:
    return sum(len(job_links) for _name, _url, job_links in hits)


def group_by_term(term: str, hits: list) -> list[tuple[str, list]]:
    """[(term, hits), ...] for each comma-separated term, skipping empty ones. A job
    matching several terms shows in each; one matching none (fuzzy API search)
    lands in "other"."""
    terms = split_terms(term)
    groups = [(t, _filter_jobs(hits, lambda job, t=t: _job_matches(job, t))) for t in terms]
    groups.append(("other", _filter_jobs(hits, lambda job: not any(_job_matches(job, t) for t in terms))))
    return [(t, group) for t, group in groups if group]
