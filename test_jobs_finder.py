"""Self-check for the status logic in find_job_links.

Run: ./venv/bin/python test_jobs_finder.py
"""
import importlib.util
from unittest import mock

spec = importlib.util.spec_from_file_location("jf", "jobs-finder.py")
jf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jf)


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
    with mock.patch.object(jf.SESSION, "get", return_value=FakeResponse(WITH_JOB)):
        status, links = jf.find_job_links("https://example.com/careers", "android")
    assert status == "ok", status
    assert len(links) == 1, links


def test_page_with_links_but_no_match_stays_ok_without_browser():
    """The page was really searched -- must not spend a browser launch."""
    stealth = mock.Mock()
    with mock.patch.object(jf.SESSION, "get", return_value=FakeResponse(WITH_OTHER_LINKS)), \
            mock.patch.object(jf, "_fetch_with_stealth", stealth):
        status, links = jf.find_job_links("https://example.com/careers", "android")
    assert status == "ok", status
    assert links == [], links
    assert not stealth.called, "no-match page must not trigger the stealth fallback"


def test_spa_retries_in_browser_and_reports_ok_on_hit():
    """200 with zero anchors is an SPA: retry, and a browser hit counts as ok."""
    found = [("Android Dev", "https://example.com/jobs/1", None)]
    with mock.patch.object(jf.SESSION, "get", return_value=FakeResponse(SPA)), \
            mock.patch.object(jf, "_fetch_with_stealth", return_value=("ok", found)) as stealth:
        status, links = jf.find_job_links("https://example.com/careers", "android")
    assert stealth.called, "SPA must trigger the stealth fallback"
    assert status == "ok", status
    assert links == found, links


def test_spa_with_no_browser_hit_is_empty_not_ok():
    """The regression this guards: an unsearchable page must not inflate OK."""
    with mock.patch.object(jf.SESSION, "get", return_value=FakeResponse(SPA)), \
            mock.patch.object(jf, "_fetch_with_stealth", return_value=("ok", [])):
        status, links = jf.find_job_links("https://example.com/careers", "android")
    assert status == "empty", status
    assert links == [], links


def test_403_still_falls_back():
    exc = jf.requests.HTTPError(response=mock.Mock(status_code=403))
    with mock.patch.object(jf.SESSION, "get", side_effect=exc), \
            mock.patch.object(jf, "_fetch_with_stealth", return_value=("ok", [])) as stealth:
        status, _ = jf.find_job_links("https://example.com/careers", "android")
    assert stealth.called, "403 must still trigger the stealth fallback"
    assert status == "ok", status


def test_stealth_failure_is_error():
    with mock.patch.object(jf.SESSION, "get", return_value=FakeResponse(SPA)), \
            mock.patch.object(jf, "_fetch_with_stealth", return_value=("error", [])):
        status, _ = jf.find_job_links("https://example.com/careers", "android")
    assert status == "error", status


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all passed")
