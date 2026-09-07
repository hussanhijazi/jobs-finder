# jobs-finder

Search for a term (e.g. "Android") on the careers pages of companies listed at:

- [yanirs/established-remote](https://github.com/yanirs/established-remote)
- [remoteintech/remote-jobs](https://github.com/remoteintech/remote-jobs)
- [nodesk.co/remote-companies](https://nodesk.co/remote-companies/)
- Extra companies added manually (Nubank, iFood, MercadoLivre)

For each job found, shows the direct link to the job (not just the general careers page).

## Setup

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
```

Sites with anti-bot blocking (403) or that render jobs via JavaScript use
[Scrapling](https://github.com/D4Vinci/Scrapling) as a fallback (real headless browser).
On first use, install the browser dependencies:

```bash
venv/bin/scrapling install
```

## Usage

```bash
venv/bin/python jobs-finder.py "Android"
```

Limit the number of companies checked (useful for a quick test):

```bash
venv/bin/python jobs-finder.py "Android" --limit 20
```

The combined company list (from all sources) is cached for 1 day in
`.companies_cache.json`, since fetching it takes a few minutes (mostly due
to nodesk.co). Use `--force` to ignore the cache and fetch the list again:

```bash
venv/bin/python jobs-finder.py "Android" --force
```

## Output

```
Companies checked: 689
  OK: 650
  Error: 39

6 companies found with 'Android':

- Reddit (https://www.redditinc.com/careers)
    * Senior Android Engineer, Design System Remote - United States: https://job-boards.greenhouse.io/reddit/jobs/8055374
...
```

When the page exposes the job's date near the link, it shows up at the end of the line in brackets, e.g. `[3 days ago]`.

## How it works

1. `fetch_companies()` fetches the combined list from all sources (established-remote's markdown README, remoteintech's frontmatter files, nodesk.co company profiles) plus the extra companies, caching the result for 1 day.
2. For each company, `find_job_links()` downloads the careers page and looks for links (`<a>`) whose text or URL contains the search term.
3. A filter (`is_job_link`) discards links that don't look like a real job (e.g. a link to an app on the Play Store/App Store), requiring patterns like `/job`, `/career`, or known ATS domains (Greenhouse, Lever, Workday, etc).
4. If the plain request fails with 403/timeout, or if the site is known to depend on JavaScript (e.g. MercadoLivre), the search automatically falls back to Scrapling (real browser), slower but bypasses simple blocks.
5. The whole process runs in parallel (`ThreadPoolExecutor`, 50 workers) to speed up the hundreds of requests.

## Known limitations

- Sites that render the job listing entirely via JavaScript, with no links at all in the HTML (not even Scrapling can extract the real title, only generic metadata) — e.g. MercadoLivre shows a category ("Logistics") but not the job title.
- Sites with more aggressive anti-bot blocking (WAF by IP/datacenter) remain blocked even with Scrapling — e.g. Nubank, iFood.
- Date extraction is best-effort: it only works when the date is in the static HTML near the link, and depends on common patterns (e.g. "3 days ago", "2026-09-01").
- nodesk.co is an SPA: listing the ~700 companies and finding each one's site requires Scrapling (real browser) on every profile, which takes a few minutes. The link obtained is sometimes the company's main site (not the direct careers page), so the search depends on that site having a job link reachable from its home page.
