# jobs-finder

Search for a term (e.g. "Android") on the careers pages of companies listed at:

- [yanirs/established-remote](https://github.com/yanirs/established-remote)
- [remoteintech/remote-jobs](https://github.com/remoteintech/remote-jobs)
- [AfonsoFeliciano/Empresas-Brasileiras-Trabalho-Remoto](https://github.com/AfonsoFeliciano/Empresas-Brasileiras-Trabalho-Remoto)
- [lerrua/remote-jobs-brazil](https://github.com/lerrua/remote-jobs-brazil) (archived, but still the largest list of Brazilian remote companies)
- [fireball787b/awesome-remote-companies](https://github.com/fireball787b/awesome-remote-companies)
- Extra companies added manually (Nubank, iFood, MercadoLivre, Pipefy)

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
`.companies_cache.json`. Use `--force` to ignore the cache and fetch the list again:

```bash
venv/bin/python jobs-finder.py "Android" --force
```

## Output

```
Companies checked: 980
  OK: 920
  Error: 60

6 companies found with 'Android':

- Reddit (https://www.redditinc.com/careers)
    * Senior Android Engineer, Design System Remote - United States: https://job-boards.greenhouse.io/reddit/jobs/8055374
...
```

When the page exposes the job's date near the link, it shows up at the end of the line in brackets, e.g. `[3 days ago]`.

## How it works

1. `fetch_companies()` fetches the combined list from all sources (established-remote's markdown README, remoteintech's frontmatter files, the markdown tables of the two Brazilian lists, awesome-remote-companies' numbered list) plus the extra companies, caching the result for 1 day. `_drop_repeated_hosts()` then keeps a single URL per company: sources are concatenated best-first, so a hand-picked careers URL wins over the plain company site another source lists. Shared ATS hosts (Greenhouse, Lever, Gupy, ...) serve many companies under one host, so there the whole URL is the key; social profiles (LinkedIn etc) are dropped since they never expose job links.
2. For each company, `find_job_links()` downloads the careers page and looks for links (`<a>`) whose text or URL contains the search term.
3. A filter (`is_job_link`) discards links that don't look like a real job (e.g. a link to an app on the Play Store/App Store), requiring patterns like `/job`, `/career`, or known ATS domains (Greenhouse, Lever, Workday, etc).
4. If the plain request fails with 403/timeout, or if the site is known to depend on JavaScript (e.g. MercadoLivre), the search automatically falls back to Scrapling (real browser), slower but bypasses simple blocks.
5. The whole process runs in parallel (`ThreadPoolExecutor`, 50 workers) to speed up the hundreds of requests.

## Known limitations

- Sites that render the job listing entirely via JavaScript, with no links at all in the HTML (not even Scrapling can extract the real title, only generic metadata) — e.g. MercadoLivre shows a category ("Logistics") but not the job title.
- Sites with more aggressive anti-bot blocking (WAF by IP/datacenter) remain blocked even with Scrapling — e.g. Nubank, iFood.
- Date extraction is best-effort: it only works when the date is in the static HTML near the link, and depends on common patterns (e.g. "3 days ago", "2026-09-01").
- The two Brazilian lists mostly point at the company's main site rather than its careers page (~176 of the 274 entries in remote-jobs-brazil). The search only finds a job there if the home page links to it directly, so these companies yield less than the sources that provide a real careers URL.
