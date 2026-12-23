# jobs-finder

Search for a term (e.g. "Android") on the careers pages of companies listed at:

- [yanirs/established-remote](https://github.com/yanirs/established-remote)
- [remoteintech/remote-jobs](https://github.com/remoteintech/remote-jobs)
- [AfonsoFeliciano/Empresas-Brasileiras-Trabalho-Remoto](https://github.com/AfonsoFeliciano/Empresas-Brasileiras-Trabalho-Remoto)
- [lerrua/remote-jobs-brazil](https://github.com/lerrua/remote-jobs-brazil) (archived, but still the largest list of Brazilian remote companies)
- [fireball787b/awesome-remote-companies](https://github.com/fireball787b/awesome-remote-companies)
- Extra companies added manually (Nubank, iFood, MercadoLivre, Pipefy)
- [Rebase Jobs](https://rebasedev.com.br/jobs/) via its [API](https://rebasedev.com.br/jobs/api#api) (needs a token, see below)
- [velrino/jobs](https://github.com/velrino/jobs/issues), a job board kept as GitHub issues (open issues only)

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

### Rebase Jobs (optional)

Rebase Jobs is a curated catalog of remote jobs that hire people living in Brazil.
Its API needs a personal token:

1. Sign in with LinkedIn and generate a token at https://rebasedev.com.br/jobs/perfil/agentes.
2. Accept the Rebase newsletter terms at https://rebasedev.com.br/jobs/perfil/aceite (without it the token gets 403).
3. Put it in a `.env` file at the project root (already in `.gitignore`):

```bash
echo 'REBASE_JOBS_TOKEN=your-token' >> .env
```

An exported `REBASE_JOBS_TOKEN` in the shell also works and takes precedence over `.env`.
Without the token the Rebase search is skipped. The API allows 60 calls per minute;
each search uses one call per 50 jobs found. Rebase results are not included with `--br`,
since the catalog lists foreign companies.

The token is personal: never commit it. Revoke it or generate a new one on the same
page where you created it. If the API refuses the token (401 invalid/revoked, 403 terms
not accepted), the script logs the API's message and keeps the careers-page results.

Rebase also offers an MCP server, for asking an AI agent about jobs instead of
running this script. To add it to Claude Code:

```bash
claude mcp add --transport http rebase-jobs https://rebasedev.com.br/mcp
```

Full API reference: https://rebasedev.com.br/jobs/api/docs.

## Usage

```bash
venv/bin/python -m jobs_finder "Android"
```

Search several terms at once by separating them with commas; a job matching any of them counts:

```bash
venv/bin/python -m jobs_finder "Android, engineering manager"
```

Each term is matched as a whole phrase ("engineering manager" must appear in that order).

Limit the number of companies checked (useful for a quick test):

```bash
venv/bin/python -m jobs_finder "Android" --limit 20
```

The combined company list (from all sources) is cached for 1 day in
`.companies_cache.json`. Use `--force` to ignore the cache and fetch the list again:

```bash
venv/bin/python -m jobs_finder "Android" --force
```

## Dashboard

A small Flask page to start a search from the browser and open the saved reports:

```bash
make ui
```

Then open http://127.0.0.1:5050. The form maps to the CLI options (term, `--br`, `--limit`, `--force`); one search runs at a time, its log is shown live (also saved to `data/last-run.log`), and every `data/*.html` report is listed newest first. A run shows a progress bar (stage, pages checked, elapsed time).

### Location and date filters

Reports opened from the dashboard also have a location filter, guessed from each job's title, URL and source:

- **Hires in Brazil**: mentions Brazil, São Paulo or Latin America, comes from Rebase Jobs, or is in Portuguese.
- **In Portuguese**: Portuguese words in the title, or a Brazilian job site (Gupy, InHire, `.com.br`).

Jobs that only say "Americas" or "Global" are left out, since they may not accept Brazil.

The date filter counts back from today. Many careers pages show no date: those jobs only appear
under **Any date** and **No date**.

### Jobs already applied to

**Mark as applied**, on each job of a report and on each adapted CV, saves today's date in
`data/applied.json`. Click again to undo. The mark shows up in every report that has the same job.

### Adapt a CV to a job

Reports opened from the dashboard show an **Adapt CV** button on each job. It reads the job
page and selects the closest CV (Android or Engineering Manager from the title, PT or EN from
the text; you can change it). Then AI rewrites the summary, bullets and skills, and the page shows each change before/after next to the PDF. If the job
page can't be read, paste the description in the form.

It needs one key in `.env` (restart the dashboard after adding it). Google is used when both are set:

```bash
echo 'GEMINI_API_KEY=your-key' >> .env       # https://aistudio.google.com/apikey
echo 'OPENROUTER_API_KEY=your-key' >> .env   # https://openrouter.ai/keys
```

- The CVs come from the HTML files in `~/cv/fontes` and are drawn by its `gerar.py` (system
  Python with Pycairo). Nothing in `~/cv` is changed; results go to `data/cvs/<company>-<job>/`
  and are listed on the dashboard, under **Adapted CVs**, where the changes can be reviewed again.
  The job itself also gets an **Open CV** button in the reports.
- Name and contact are not sent to the AI, but the rest of the CV is. On Gemini's free tier
  Google may use it to improve its products.
- Names and skills that are in no CV version are rejected, and so are numbers that were not in
  the same paragraph. Employers, dates, education and languages can't be edited. This does not catch every invented claim: review
  the changes before sending the CV.

## Output

```
━━━ Summary ━━━
Companies checked: 980
  ✔ OK: 920
  ○ Empty (no links even in a browser): 0
  ✘ Error: 60

6 companies, 9 jobs found with 'Android':

▸ Reddit  https://www.redditinc.com/careers
    • Senior Android Engineer, Design System Remote - United States
      https://job-boards.greenhouse.io/reddit/jobs/8055374
...
```

The same summary is saved as an HTML page in `data/<date>-<term>.html` (`-br` suffix with `--br`), e.g. `data/2026-12-07-android.html`; open it in a browser. It has a filter bar (text search over job titles and companies, and a source selector). The `data/` folder is gitignored.

On a terminal the summary is colored; when piped or with `NO_COLOR` set it is plain text.
When the page exposes the job's date near the link, it shows up after the title in brackets, e.g. `[3 days ago]`.

## Project layout

```
jobs_finder/
  __init__.py     # project paths (cache, .env, data/) and the shared logger
  __main__.py     # python -m jobs_finder
  cli.py          # argparse, the parallel scan and the terminal summary
  net.py          # shared requests session (headers, retries, pool size)
  terms.py        # term matching, date extraction, grouping by term
  sources.py      # company lists + 1-day cache
  scraper.py      # careers page search with the Scrapling fallback
  boards.py       # Rebase Jobs and velrino/jobs
  report.py       # HTML report rendered with Jinja
  dashboard.py    # Flask dashboard
  cv.py           # adapts a CV to a job with AI
  templates/      # base.html, report.html, dashboard.html, adapt.html
  static/         # theme.css (look of all pages), report.css and report.js (look, buttons and filters
                  # the dashboard adds to reports, old ones included)
tests/            # venv/bin/python -m tests.test_jobs_finder / tests.test_dashboard / tests.test_cv
```

## How it works

1. `sources.fetch_companies()` fetches the combined list from all sources (established-remote's markdown README, remoteintech's frontmatter files, the markdown tables of the two Brazilian lists, awesome-remote-companies' numbered list) plus the extra companies, caching the result for 1 day. `_drop_repeated_hosts()` then keeps a single URL per company: sources are concatenated best-first, so a hand-picked careers URL wins over the plain company site another source lists. Shared ATS hosts (Greenhouse, Lever, Gupy, ...) serve many companies under one host, so there the whole URL is the key; social profiles (LinkedIn etc) are dropped since they never expose job links.
2. For each company, `scraper.find_job_links()` downloads the careers page and looks for links (`<a>`) whose text or URL contains the search term.
3. A filter (`is_job_link`) discards links that don't look like a real job (e.g. a link to an app on the Play Store/App Store), requiring patterns like `/job`, `/career`, or known ATS domains (Greenhouse, Lever, Workday, etc).
4. If the plain request gets a 403, the page has no links at all in its static HTML, or the site is known to depend on JavaScript (e.g. MercadoLivre), the search falls back to Scrapling (real browser, up to 8 at once, one 20s attempt), slower but bypasses simple blocks. A plain request that times out (6s) counts as an error and does not go to the browser: a dead site would only make the browser wait too.
5. After the careers pages, `boards.search_rebase_jobs()` queries the Rebase Jobs API (`/api/v1/jobs?q=<term>&onde=titulo`), matching the term in the job title only, and adds the results grouped by company, marked `(via Rebase Jobs)`. They don't count in the OK/Empty/Error stats.
6. `boards.search_velrino_jobs()` searches the open issues of velrino/jobs through the GitHub search API (`in:title`, whole-word match like the scraper), linking to the original posting found in the issue body. With `--br` it keeps only issues labeled `region:brazil`. Unauthenticated, so GitHub allows 10 searches per minute and 1000 results per search.
7. The whole process runs in parallel (`ThreadPoolExecutor`, 100 workers; HTML parsed with lxml) to speed up the hundreds of requests.

## Known limitations

- Sites that render the job listing entirely via JavaScript, with no links at all in the HTML (not even Scrapling can extract the real title, only generic metadata) — e.g. MercadoLivre shows a category ("Logistics") but not the job title.
- Sites with more aggressive anti-bot blocking (WAF by IP/datacenter) remain blocked even with Scrapling — e.g. Nubank, iFood.
- A job found both on a company's careers page and on Rebase Jobs is listed twice in the terminal and in the HTML file. The dashboard shows it once, when both have the same link.
- Date extraction is best-effort: it only works when the date is in the static HTML near the link, and depends on common patterns (e.g. "3 days ago", "2026-09-01").
- The two Brazilian lists mostly point at the company's main site rather than its careers page (~176 of the 274 entries in remote-jobs-brazil). The search only finds a job there if the home page links to it directly, so these companies yield less than the sources that provide a real careers URL.
