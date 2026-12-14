#!/usr/bin/env python3
"""Web dashboard for jobs-finder.py: start a search from a form, follow its log,
and browse the HTML reports saved in data/.

Run: venv/bin/python dashboard.py  ->  http://127.0.0.1:5050"""
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from flask import Flask, abort, redirect, render_template_string, request, send_from_directory, url_for

ROOT = Path(__file__).parent
SCRIPT = ROOT / "jobs-finder.py"
REPORTS_DIR = ROOT / "data"
LOG_FILE = REPORTS_DIR / "last-run.log"

app = Flask(__name__)
# ponytail: one scan at a time in a module global; fine for a local single-user tool.
_proc: subprocess.Popen | None = None
_started = 0.0

# Lines jobs-finder.py logs while it runs, used to draw the progress bar.
SEARCH_RE = re.compile(r"across (\d+) careers pages")
PROGRESS_RE = re.compile(r"progress: (\d+)/\d+")
BOARDS_RE = re.compile(r"\] (?:rebase|velrino): ")


def build_command(term: str, br: bool, limit: int, force: bool) -> list[str]:
    """argv for the scan. "--" keeps a term starting with "-" from being read as a flag."""
    cmd = [sys.executable, "-u", str(SCRIPT)]
    if br:
        cmd.append("--br")
    if limit:
        cmd += ["--limit", str(limit)]
    if force:
        cmd.append("--force")
    return cmd + ["--", term]


def is_running() -> bool:
    return _proc is not None and _proc.poll() is None


def list_reports() -> list[dict]:
    files = sorted(REPORTS_DIR.glob("*.html"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [
        {"name": p.name, "modified": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
         "size_kb": p.stat().st_size // 1024}
        for p in files
    ]


def log_tail(lines: int = 60) -> str:
    if not LOG_FILE.exists():
        return ""
    return "\n".join(LOG_FILE.read_text(errors="replace").splitlines()[-lines:])


def progress() -> dict:
    """Scan stage parsed from the script's log. The script logs progress every 50
    pages, so a short --limit run shows no partial progress."""
    text = LOG_FILE.read_text(errors="replace") if LOG_FILE.exists() else ""
    searching = SEARCH_RE.search(text)
    if not searching:
        return {"stage": "Loading company list", "done": 0, "total": 0, "matches": 0}
    total = int(searching.group(1))
    steps = PROGRESS_RE.findall(text)
    done = int(steps[-1]) if steps else 0
    stage = "Checking careers pages"
    if BOARDS_RE.search(text):
        stage, done = "Searching job boards (Rebase, velrino)", total
    return {"stage": stage, "done": done, "total": total, "matches": text.count("] match: ")}


PAGE = """<!DOCTYPE html>
<html lang="en" style="color-scheme: dark"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>jobs-finder dashboard</title>
<script src="https://cdn.jsdelivr.net/npm/@tailwindcss/browser@4"></script>
</head>
<body class="bg-slate-950 text-slate-300 antialiased">
<main class="mx-auto max-w-5xl px-4 py-10 space-y-8">
<h1 class="text-3xl font-bold text-slate-100">jobs-finder</h1>

{% if error %}<p class="rounded-lg bg-rose-500/10 px-4 py-2 text-rose-300">{{ error }}</p>{% endif %}

<form method="post" action="{{ url_for('run') }}" class="rounded-xl bg-slate-900 p-5 ring-1 ring-slate-800 space-y-4">
  <label class="block">
    <span class="text-sm text-slate-400">Search term(s), comma-separated</span>
    <input name="term" required placeholder="Android, engineering manager"
      class="mt-1 w-full rounded-lg bg-slate-950 px-3 py-2 text-slate-100 ring-1 ring-slate-700 focus:ring-sky-500 focus:outline-none">
  </label>
  <div class="flex flex-wrap items-center gap-6">
    <label class="flex items-center gap-2"><input type="checkbox" name="br"> Brazilian companies only</label>
    <label class="flex items-center gap-2"><input type="checkbox" name="force"> Refresh company list</label>
    <label class="flex items-center gap-2">Limit
      <input type="number" name="limit" min="0" placeholder="all"
        class="w-24 rounded-lg bg-slate-950 px-2 py-1 ring-1 ring-slate-700"></label>
    <button {% if running %}disabled{% endif %}
      class="ml-auto rounded-lg bg-sky-600 px-4 py-2 font-medium text-white hover:bg-sky-500 disabled:opacity-40">
      {{ "Running..." if running else "Search" }}</button>
  </div>
</form>

<section class="rounded-xl bg-slate-900 p-5 ring-1 ring-slate-800">
  <h2 class="mb-2 font-semibold text-slate-100">Log
    <span id="status" class="ml-2 rounded-full px-2 py-0.5 text-xs
      {{ 'bg-amber-500/15 text-amber-300' if running else 'bg-slate-800 text-slate-400' }}">
      {{ "running" if running else "idle" }}</span></h2>
  {% if running %}
  <div class="mb-4 space-y-2">
    <div class="flex items-center gap-3 text-sm text-slate-300">
      <svg class="size-4 animate-spin text-sky-400" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/>
        <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v4a4 4 0 00-4 4H4z"/></svg>
      <span id="stage" role="status">Starting…</span>
      <span id="elapsed" class="ml-auto tabular-nums text-slate-500"></span>
    </div>
    <div class="h-2 overflow-hidden rounded-full bg-slate-800">
      <div id="bar" class="h-full w-full animate-pulse rounded-full bg-sky-500 transition-all duration-500"></div></div>
    <div id="counts" class="text-xs text-slate-500"></div>
  </div>
  {% endif %}
  <pre id="log" class="max-h-96 overflow-auto whitespace-pre-wrap text-xs text-slate-400">{{ log or "No run yet." }}</pre>
</section>

<section class="rounded-xl bg-slate-900 p-5 ring-1 ring-slate-800">
  <h2 class="mb-3 font-semibold text-slate-100">Reports</h2>
  {% if reports %}
  <ul class="divide-y divide-slate-800">
    {% for r in reports %}
    <li class="flex items-center justify-between py-2">
      <a href="{{ url_for('report', name=r.name) }}" target="_blank" class="text-sky-400 hover:underline">{{ r.name }}</a>
      <span class="text-xs text-slate-500">{{ r.modified }} · {{ r.size_kb }} KB</span>
    </li>
    {% endfor %}
  </ul>
  {% else %}<p class="text-slate-400">No reports yet.</p>{% endif %}
</section>
</main>
{% if running %}
<script>
const $ = (id) => document.getElementById(id);
const log = $("log"), started = {{ started }} * 1000;
log.scrollTop = log.scrollHeight;

function showElapsed() {
  const s = Math.floor((Date.now() - started) / 1000);
  $("elapsed").textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

async function poll() {
  const data = await (await fetch("{{ url_for('status') }}")).json();
  if (!data.running) { location.reload(); return; }
  log.textContent = data.log;
  log.scrollTop = log.scrollHeight;
  const p = data.progress;
  $("stage").textContent = p.stage + "…";
  // No partial count yet: keep the bar full and pulsing instead of an empty 0%.
  $("bar").style.width = p.done ? `${Math.round(100 * p.done / p.total)}%` : "100%";
  $("bar").classList.toggle("animate-pulse", !p.done || p.done === p.total);
  $("counts").textContent = p.total
    ? `${p.done}/${p.total} pages checked · ${p.matches} companies with matches` : "";
}

showElapsed(); poll();
setInterval(showElapsed, 1000);
setInterval(poll, 2000);
</script>
{% endif %}
</body></html>
"""


@app.get("/")
def index():
    return render_template_string(
        PAGE, running=is_running(), started=_started, log=log_tail(), reports=list_reports(), error=request.args.get("error")
    )


@app.post("/run")
def run():
    global _proc, _started
    if is_running():
        return redirect(url_for("index", error="A search is already running."))
    term = request.form.get("term", "").strip()
    limit = request.form.get("limit", "").strip() or "0"
    if not term or not limit.isdigit():
        return redirect(url_for("index", error="Enter a term and a non-negative limit."))
    REPORTS_DIR.mkdir(exist_ok=True)
    with LOG_FILE.open("w") as log:
        _proc = subprocess.Popen(
            build_command(term, "br" in request.form, int(limit), "force" in request.form),
            cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
        )
    _started = time.time()
    return redirect(url_for("index"))


@app.get("/status")
def status():
    return {"running": is_running(), "log": log_tail(), "progress": progress()}


@app.get("/reports/<path:name>")
def report(name: str):
    if not name.endswith(".html"):
        abort(404)
    return send_from_directory(REPORTS_DIR, name)


if __name__ == "__main__":
    # No debug reloader: it would run the app twice and lose track of the running scan.
    app.run(host="127.0.0.1", port=5050)
