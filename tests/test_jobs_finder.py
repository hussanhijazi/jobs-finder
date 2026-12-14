"""Self-check for the jobs_finder search logic.

Run from the project root: venv/bin/python -m tests.test_jobs_finder
"""
import os
from unittest import mock

import requests

from jobs_finder import boards, cli, report, scraper, terms
from jobs_finder.net import SESSION


class FakeResponse:
    def __init__(self, text, url="https://example.com/careers"):
        self.text = text
        self.url = url

    def raise_for_status(self):
        pass


WITH_JOB = '<a href="/jobs/android-dev">Android Developer</a>'
WITH_OTHER_LINKS = '<a href="/about">About us</a><a href="/contact">Contact</a>'
SPA = '<div id="root"></div><script>renderJobs()</script>'


def test_match_in_static_html_is_ok():
    with mock.patch.object(SESSION, "get", return_value=FakeResponse(WITH_JOB)):
        status, links = scraper.find_job_links("https://example.com/careers", "android")
    assert status == "ok", status
    assert len(links) == 1, links


def test_page_with_links_but_no_match_stays_ok_without_browser():
    """The page was really searched -- must not spend a browser launch."""
    stealth = mock.Mock()
    with mock.patch.object(SESSION, "get", return_value=FakeResponse(WITH_OTHER_LINKS)), \
            mock.patch.object(scraper, "_fetch_with_stealth", stealth):
        status, links = scraper.find_job_links("https://example.com/careers", "android")
    assert status == "ok", status
    assert links == [], links
    assert not stealth.called, "no-match page must not trigger the stealth fallback"


def test_spa_retries_in_browser_and_reports_ok_on_hit():
    """200 with zero anchors is an SPA: retry, and a browser hit counts as ok."""
    found = [("Android Dev", "https://example.com/jobs/1", None)]
    with mock.patch.object(SESSION, "get", return_value=FakeResponse(SPA)), \
            mock.patch.object(scraper, "_fetch_with_stealth", return_value=("ok", found)) as stealth:
        status, links = scraper.find_job_links("https://example.com/careers", "android")
    assert stealth.called, "SPA must trigger the stealth fallback"
    assert status == "ok", status
    assert links == found, links


def test_spa_with_no_browser_hit_is_empty_not_ok():
    """The regression this guards: an unsearchable page must not inflate OK."""
    with mock.patch.object(SESSION, "get", return_value=FakeResponse(SPA)), \
            mock.patch.object(scraper, "_fetch_with_stealth", return_value=("ok", [])):
        status, links = scraper.find_job_links("https://example.com/careers", "android")
    assert status == "empty", status
    assert links == [], links


def test_403_still_falls_back():
    exc = requests.HTTPError(response=mock.Mock(status_code=403))
    with mock.patch.object(SESSION, "get", side_effect=exc), \
            mock.patch.object(scraper, "_fetch_with_stealth", return_value=("ok", [])) as stealth:
        status, _ = scraper.find_job_links("https://example.com/careers", "android")
    assert stealth.called, "403 must still trigger the stealth fallback"
    assert status == "ok", status


def test_timeout_is_error_without_browser():
    """A dead site must not spend a browser launch (was 90s of a 147s run)."""
    with mock.patch.object(SESSION, "get", side_effect=requests.Timeout("slow")), \
            mock.patch.object(scraper, "_fetch_with_stealth") as stealth:
        status, _ = scraper.find_job_links("https://example.com/careers", "android")
    assert not stealth.called, "timeout must not trigger the stealth fallback"
    assert status == "error", status


def test_stealth_failure_is_error():
    with mock.patch.object(SESSION, "get", return_value=FakeResponse(SPA)), \
            mock.patch.object(scraper, "_fetch_with_stealth", return_value=("error", [])):
        status, _ = scraper.find_job_links("https://example.com/careers", "android")
    assert status == "error", status


class FakeJsonResponse:
    def __init__(self, body, status_code=200):
        self.body = body
        self.status_code = status_code
        self.text = str(body)

    def json(self):
        return self.body

    def raise_for_status(self):
        pass


def _rebase_job(title, company, apply_url):
    return {"title": title, "company": company, "apply_url": apply_url,
            "url": "https://rebasedev.com.br/jobs/x", "published_at": "2026-12-01T10:00:00Z"}


def test_rebase_paginates_and_groups_by_company():
    pages = [
        FakeJsonResponse({"data": [_rebase_job("Android Dev", {"name": "Acme", "slug": "acme"}, "https://a/1")],
                          "meta": {"paginas": 2}}),
        FakeJsonResponse({"data": [_rebase_job("Senior Android", {"name": "Acme", "slug": "acme"}, None),
                                   _rebase_job("Android Lead", None, "https://b/1")],
                          "meta": {"paginas": 2}}),
    ]
    with mock.patch.dict(os.environ, {"REBASE_JOBS_TOKEN": "t"}), \
            mock.patch.object(SESSION, "get", side_effect=pages) as get:
        hits = boards.search_rebase_jobs("android")
    assert get.call_count == 2, get.call_count
    assert [call.kwargs["params"]["pagina"] for call in get.call_args_list] == [1, 2]
    by_name = {name: jobs for name, _url, jobs in hits}
    assert by_name["Acme (via Rebase Jobs)"] == [
        ("Android Dev", "https://a/1", "2026-12-01"),
        ("Senior Android", "https://rebasedev.com.br/jobs/x", "2026-12-01"),
    ], by_name
    assert by_name["Unknown company (via Rebase Jobs)"] == [("Android Lead", "https://b/1", "2026-12-01")]


def test_rebase_without_token_makes_no_request():
    with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(SESSION, "get") as get:
        assert boards.search_rebase_jobs("android") == []
    assert not get.called


def test_rebase_auth_error_returns_empty():
    resp = FakeJsonResponse({"error": {"code": "forbidden", "message": "no access"}}, status_code=403)
    with mock.patch.dict(os.environ, {"REBASE_JOBS_TOKEN": "t"}), \
            mock.patch.object(SESSION, "get", return_value=resp):
        assert boards.search_rebase_jobs("android") == []


def test_env_file_loads_without_overriding_shell():
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as tmp:
        env = Path(tmp) / ".env"
        env.write_text('# comment\nREBASE_JOBS_TOKEN="abc"\nexport OTHER=x\nSHELL_WINS=file\n\n')
        with mock.patch.dict(os.environ, {"SHELL_WINS": "shell"}, clear=True):
            cli.load_env_file(env)
            assert os.environ["REBASE_JOBS_TOKEN"] == "abc"
            assert os.environ["OTHER"] == "x"
            assert os.environ["SHELL_WINS"] == "shell"


def test_velrino_parses_issues_and_filters_whole_word():
    body = {"total_count": 3, "items": [
        {"title": "[Acme] Android Dev — Brazil / Remote", "html_url": "https://github.com/velrino/jobs/issues/1",
         "created_at": "2026-12-01T00:00:00Z",
         "body": "## Original posting and application\n\nhttps://acme.gupy.io/jobs/1\n\n## Source key"},
        {"title": "Senior Android Engineer", "html_url": "https://github.com/velrino/jobs/issues/2",
         "created_at": "2026-12-02T00:00:00Z", "body": None},
        {"title": "[Beta] Androids Lead", "html_url": "https://github.com/velrino/jobs/issues/3",
         "created_at": "2026-12-03T00:00:00Z", "body": ""},
    ]}
    with mock.patch.object(SESSION, "get", return_value=FakeJsonResponse(body)) as get:
        hits = boards.search_velrino_jobs("android", br=True)
    assert get.call_count == 1, get.call_count
    assert "label:region:brazil" in get.call_args.kwargs["params"]["q"]
    by_name = {name: jobs for name, _url, jobs in hits}
    assert by_name == {
        "Acme (via velrino/jobs)": [("Android Dev — Brazil / Remote", "https://acme.gupy.io/jobs/1", "2026-12-01")],
        "Unknown company (via velrino/jobs)": [
            ("Senior Android Engineer", "https://github.com/velrino/jobs/issues/2", "2026-12-02")],
    }, by_name


def test_comma_separated_terms_match_any():
    assert terms.split_terms(" Android, engineer manager ,") == ["Android", "engineer manager"]
    assert terms.matches_term("Senior Engineer Manager", "Android, engineer manager")
    assert terms.matches_term("Android Dev", "Android, engineer manager")
    assert not terms.matches_term("Engineer (Manager track)", "Android, engineer manager")


def test_rebase_one_query_per_term_without_duplicate_links():
    page = FakeJsonResponse({"data": [_rebase_job("Android Manager", {"name": "Acme", "slug": "acme"}, "https://a/1")],
                             "meta": {"paginas": 1}})
    with mock.patch.dict(os.environ, {"REBASE_JOBS_TOKEN": "t"}), \
            mock.patch.object(SESSION, "get", return_value=page) as get:
        hits = boards.search_rebase_jobs("Android, manager")
    assert [call.kwargs["params"]["q"] for call in get.call_args_list] == ["Android", "manager"]
    assert hits == [("Acme (via Rebase Jobs)", "https://rebasedev.com.br/jobs",
                     [("Android Manager", "https://a/1", "2026-12-01")])], hits


def test_html_report_escapes_and_blocks_js_links():
    import tempfile
    from pathlib import Path
    hits = [("A<b>", "https://a.com/careers", [
        ("Android <Dev>", "https://a.com/jobs/1", "2026-12-01"),
        ("Bad", "javascript:alert(1)//job", None),
    ])]
    stats = {"checked": 1, "ok": 1, "empty": 0, "error": 0}
    with tempfile.TemporaryDirectory() as tmp:
        path = report.write_html_report("C++ Dev", True, stats, hits, Path(tmp))
        page = path.read_text()
    assert path.name.endswith("-c-dev-br.html"), path.name
    assert "Android &lt;Dev&gt;" in page and "A&lt;b&gt;" in page
    assert 'href="https://a.com/jobs/1"' in page
    assert 'href="javascript' not in page


def test_html_report_groups_jobs_by_term():
    import tempfile
    from pathlib import Path
    hits = [("Acme", "https://acme.com/careers", [
        ("Android Developer", "https://acme.com/jobs/1", None),
        ("Engineering Manager", "https://acme.com/jobs/2", None),
        ("Android Manager", "https://acme.com/jobs/3", None),
        ("Mobile Lead", "https://acme.com/jobs/4", None),
    ])]
    stats = {"checked": 1, "ok": 1, "empty": 0, "error": 0}
    with tempfile.TemporaryDirectory() as tmp:
        page = report.write_html_report("Android, manager", False, stats, hits, Path(tmp)).read_text()
    android, rest = page.split(">Android <span", 1)[1].split(">manager <span", 1)
    manager, other = rest.split(">other <span", 1)
    assert "jobs/1" in android and "jobs/3" in android and "jobs/2" not in android
    assert "jobs/2" in manager and "jobs/3" in manager and "jobs/1" not in manager
    assert "jobs/4" in other and "jobs/1" not in other


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all passed")
