"""HTML report of a search, rendered from templates/report.html."""
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from jinja2 import Environment, FileSystemLoader, select_autoescape

from jobs_finder import REPORTS_DIR
from jobs_finder.boards import SOURCE_BADGES
from jobs_finder.terms import count_jobs, group_by_term, split_terms

# Scraped titles and hrefs are untrusted: autoescape everything.
env = Environment(loader=FileSystemLoader(Path(__file__).parent / "templates"), autoescape=select_autoescape())
# Only http(s) becomes a clickable link, so a javascript: URL can't run when the
# report is opened.
env.tests["http"] = lambda url: urlparse(url).scheme in ("http", "https")


def _card(name: str, jobs_url: str, job_links: list) -> dict:
    """A hit as the template wants it: source split out of the "(via ...)" suffix."""
    source = "careers"
    for suffix, label in SOURCE_BADGES:
        if name.endswith(suffix):
            name, source = name.removesuffix(suffix), label
    return {"name": name, "source": source, "jobs_url": jobs_url, "jobs": job_links}


def write_html_report(term: str, br: bool, stats: dict[str, int], hits: list, out_dir: Path = REPORTS_DIR) -> Path:
    """Writes the summary to data/<date>-<term>[-br].html and returns the path.
    Styled with the Tailwind CDN, so the page needs internet to look right."""
    today = date.today().isoformat()
    slug = re.sub(r"[^a-z0-9]+", "-", term.lower()).strip("-") or "search"
    path = out_dir / f"{today}-{slug}{'-br' if br else ''}.html"
    if len(split_terms(term)) > 1:
        groups = [(t, count_jobs(group), [_card(*hit) for hit in group]) for t, group in group_by_term(term, hits)]
    else:
        groups = [(None, 0, [_card(*hit) for hit in hits])] if hits else []
    path.parent.mkdir(exist_ok=True)
    path.write_text(env.get_template("report.html").render(
        term=term, br=br, today=today, stats=stats, groups=groups,
        companies=len(hits), total_jobs=count_jobs(hits), sources=[label for _suffix, label in SOURCE_BADGES],
    ))
    return path
