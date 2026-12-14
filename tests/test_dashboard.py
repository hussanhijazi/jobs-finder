"""Self-check for dashboard.py.

Run from the project root: venv/bin/python -m tests.test_dashboard
"""
import sys
import tempfile
from pathlib import Path

from jobs_finder import dashboard


def test_build_command_flags_and_dash_term():
    cmd = dashboard.build_command("-Android", br=True, limit=5, force=True)
    assert cmd[:4] == [sys.executable, "-u", "-m", "jobs_finder"]
    assert cmd[4:] == ["--br", "--limit", "5", "--force", "--", "-Android"]
    assert dashboard.build_command("go", br=False, limit=0, force=False)[4:] == ["--", "go"]


def test_report_rejects_traversal_and_non_html():
    client = dashboard.app.test_client()
    assert client.get("/reports/../jobs-finder.py").status_code == 404
    assert client.get("/reports/..%2F.env").status_code == 404
    assert client.get("/reports/last-run.log").status_code == 404


def test_run_refused_while_running():
    original = dashboard.is_running
    dashboard.is_running = lambda: True
    try:
        resp = dashboard.app.test_client().post("/run", data={"term": "Android"})
    finally:
        dashboard.is_running = original
    assert "already+running" in resp.headers["Location"]


def test_run_rejects_bad_limit():
    resp = dashboard.app.test_client().post("/run", data={"term": "Android", "limit": "-1"})
    assert "error=" in resp.headers["Location"]


def test_progress_stages():
    original = dashboard.LOG_FILE
    with tempfile.TemporaryDirectory() as tmp:
        dashboard.LOG_FILE = Path(tmp) / "run.log"
        try:
            dashboard.LOG_FILE.write_text("12:00:00 [INFO] remoteintech: 100/900 files processed\n")
            assert dashboard.progress()["stage"] == "Loading company list"
            dashboard.LOG_FILE.write_text(
                "12:00:01 [INFO] searching for 'Android' across 120 careers pages...\n"
                "12:00:02 [INFO] match: Reddit\n"
                "12:00:03 [INFO] progress: 50/120 pages checked\n"
                "12:00:04 [INFO] match: Acme\n"
                "12:00:05 [INFO] progress: 100/120 pages checked\n"
            )
            assert dashboard.progress() == {
                "stage": "Checking careers pages", "done": 100, "total": 120, "matches": 2
            }
            with dashboard.LOG_FILE.open("a") as log:
                log.write("12:00:06 [WARNING] rebase: request failed (timeout)\n")
            assert dashboard.progress()["done"] == 120
        finally:
            dashboard.LOG_FILE = original


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all passed")
