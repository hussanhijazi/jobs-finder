"""Command line: python -m jobs_finder "Android" [--br] [--limit N] [--force]."""
import argparse
import logging
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jobs_finder
from jobs_finder import ENV_FILE, log
from jobs_finder.boards import search_rebase_jobs, search_velrino_jobs
from jobs_finder.net import MAX_WORKERS
from jobs_finder.report import write_html_report
from jobs_finder.scraper import find_job_links
from jobs_finder.sources import fetch_companies
from jobs_finder.terms import count_jobs, group_by_term, split_terms

# ANSI colors only on a real terminal, so piping to a file stays plain text.
USE_COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ


def color(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if USE_COLOR else text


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
    # The dashboard parses these lines (format and messages) for its progress bar.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
    load_env_file()
    parser = argparse.ArgumentParser(prog="python -m jobs_finder", description=jobs_finder.__doc__)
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
    done_lock = threading.Lock()

    def check(company: tuple[str, str]):
        nonlocal done
        name, jobs_url = company
        status, job_links = find_job_links(jobs_url, args.term)
        # Logged as each page finishes: pool.map yields in order, so counting there
        # stalls behind one slow page and then jumps (the dashboard reads these lines).
        if job_links:
            log.info("match: %s", name)
        with done_lock:
            done += 1
            if done % 50 == 0:
                log.info("progress: %d/%d pages checked", done, len(companies))
        return name, jobs_url, status, job_links

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        for name, jobs_url, status, job_links in pool.map(check, companies):
            if status == "ok":
                ok_count += 1
            elif status == "empty":
                empty_count += 1
            else:
                error_count += 1
            if job_links:
                hits.append((name, jobs_url, job_links))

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
            print(color(f"━━ {group_term} ({count_jobs(group)} jobs) ━━\n", "1;35"))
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

