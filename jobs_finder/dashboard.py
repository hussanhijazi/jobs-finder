"""Web dashboard: start a search from a form, follow its log, and browse the
HTML reports saved in data/.

Run: venv/bin/python -m jobs_finder.dashboard  ->  http://127.0.0.1:5050"""
import re
import subprocess
import sys
import time
from datetime import datetime

from flask import Flask, abort, redirect, render_template, request, send_from_directory, url_for

from jobs_finder import REPORTS_DIR, ROOT

LOG_FILE = REPORTS_DIR / "last-run.log"

app = Flask(__name__)
# ponytail: one scan at a time in a module global; fine for a local single-user tool.
_proc: subprocess.Popen | None = None
_started = 0.0

# Lines the search logs while it runs, used to draw the progress bar.
SEARCH_RE = re.compile(r"across (\d+) careers pages")
PROGRESS_RE = re.compile(r"progress: (\d+)/\d+")
BOARDS_RE = re.compile(r"\] (?:rebase|velrino): ")


def build_command(term: str, br: bool, limit: int, force: bool) -> list[str]:
    """argv for the scan. "--" keeps a term starting with "-" from being read as a flag."""
    cmd = [sys.executable, "-u", "-m", "jobs_finder"]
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


@app.get("/")
def index():
    return render_template(
        "dashboard.html", running=is_running(), started=_started, log=log_tail(), reports=list_reports(), error=request.args.get("error")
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
