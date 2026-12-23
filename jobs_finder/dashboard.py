"""Web dashboard: start a search from a form, follow its log, browse the HTML
reports saved in data/ and adapt a CV to a job found.

Run: venv/bin/python -m jobs_finder.dashboard  ->  http://127.0.0.1:5050"""
import json
import re
import subprocess
import sys
import time
from datetime import date, datetime
from html import unescape

from flask import Flask, abort, redirect, render_template, request, send_from_directory, url_for

from jobs_finder import REPORTS_DIR, ROOT, cv
from jobs_finder.cli import load_env_file

LOG_FILE = REPORTS_DIR / "last-run.log"
APPLIED_FILE = REPORTS_DIR / "applied.json"  # {job key: date}

app = Flask(__name__)
# Any page open in the browser can send requests to 127.0.0.1. These two checks keep other
# sites from starting searches, spending the AI quota or reading the CVs.
app.config["TRUSTED_HOSTS"] = ["127.0.0.1", "localhost"]


@app.before_request
def refuse_other_sites():
    if request.method == "POST" and request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
        abort(403)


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
        {"name": p.name, "term": _report_term(p),
         "modified": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")}
        for p in files
    ]


def _report_term(path) -> str:
    """What was searched, from the page's <title>Jobs: <term> (<date>)</title>."""
    with path.open(errors="replace") as page:
        title = re.search(r"<title>Jobs: (.*) \(", page.read(2000))
    term = unescape(title[1]) if title else path.stem
    return term + " (Brazilian companies)" if path.stem.endswith("-br") else term


def list_cvs() -> list[dict]:
    """Adapted CVs, newest first, with what cv.adapt saved next to each PDF."""
    files = sorted(cv.CVS_DIR.glob("*/*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    applied = load_applied()
    made = []
    for path in files:
        job = json.loads(path.read_text())
        made.append(job | {
            "name": path.with_suffix(".pdf").relative_to(cv.CVS_DIR).as_posix(),
            "applied": applied.get(job_key(job["url"])),
            "modified": datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
        })
    return made


def job_key(url: str) -> str:
    """Same key for a job and its application form. static/report.js has the same rule."""
    path, mark, query = url.partition("?")
    return re.sub(r"/(?:apply|application)$", "", path.rstrip("/")) + mark + query


def load_applied() -> dict[str, str]:
    return json.loads(APPLIED_FILE.read_text()) if APPLIED_FILE.exists() else {}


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
        "dashboard.html", running=is_running(), started=_started, log=log_tail(), reports=list_reports(),
        cvs=list_cvs(), error=request.args.get("error"),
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
    if name not in {r["name"] for r in list_reports()}:
        abort(404)
    # Added here, not in the report template: reports saved long ago get the look, the
    # Adapt CV button and the extra filters too, and one opened as a file, with no server
    # to adapt a CV, does not.
    styles = "".join(f'<link rel="stylesheet" href="/static/{css}">' for css in ("theme.css", "report.css"))
    script = '<script src="/static/report.js"></script>'
    html = (REPORTS_DIR / name).read_text()
    return html.replace("</head>", styles + "</head>").replace("</body>", script + "</body>")


@app.route("/adapt", methods=["GET", "POST"])
def adapt():
    """GET shows the form (the report's button) or a CV already made (?cv=); POST calls the AI."""
    fields = ("title", "company", "url", "version", "description")
    versions = list(cv.load_sources())
    if name := request.args.get("cv"):
        made = next((c for c in list_cvs() if c["name"] == name), None) or abort(404)
        result = {"cv": made["version"], "changes": made["changes"], "pdf": name}
        return render_template(
            "adapt.html", job={k: made[k] for k in fields}, result=result, versions=versions, mark_new=cv.mark_new
        )
    job = {k: request.values.get(k, "").strip() for k in fields}
    if not job["url"].startswith(("http://", "https://")):
        abort(400)
    result = error = None
    if request.method == "POST":
        try:
            result = cv.adapt(**job)
        except cv.AdaptError as exc:
            error = str(exc)
    return render_template(
        "adapt.html", job=job, result=result, error=error, versions=versions, mark_new=cv.mark_new
    )


@app.post("/job")
def job_details():
    """Reads the job page, unless a description is given, and picks the closest CV."""
    title, url, text = (request.form.get(k, "").strip() for k in ("title", "url", "description"))
    if not url.startswith(("http://", "https://")):
        abort(400)
    text = text or cv.fetch_job_text(url)[: cv.MAX_JOB_TEXT]
    return {"description": text, "version": cv.pick_version(title, url, text)}


@app.get("/state")
def state():
    """What the reports show on each job: its CVs and when the user applied."""
    cvs = [{"name": c["name"], "version": c["version"], "key": job_key(c["url"])} for c in list_cvs()]
    return {"cvs": cvs, "applied": load_applied()}


@app.post("/applied")
def set_applied():
    """Marks (on=1) or unmarks a job as applied to.
    ponytail: read-change-write without a lock; fine for one user clicking."""
    url = request.form.get("url", "")
    if not url.startswith(("http://", "https://")):
        abort(400)
    applied = load_applied()
    if request.form.get("on"):
        applied[job_key(url)] = date.today().isoformat()
    else:
        applied.pop(job_key(url), None)
    # Replaced in one step, so a crash can't leave half a file.
    tmp = APPLIED_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(applied, indent=1))
    tmp.replace(APPLIED_FILE)
    return applied


@app.get("/cvs/<path:name>")
def cv_pdf(name: str):
    if not name.endswith(".pdf"):
        abort(404)
    return send_from_directory(cv.CVS_DIR, name)


if __name__ == "__main__":
    load_env_file()
    # No debug reloader: it would run the app twice and lose track of the running scan.
    app.run(host="127.0.0.1", port=5050)
