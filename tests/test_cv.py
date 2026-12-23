"""Self-check for cv.py and its dashboard routes. No network, no real CV.

Run from the project root: venv/bin/python -m tests.test_cv
"""
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from jobs_finder import cv, dashboard

CV_HTML = """<html><body>
<p class="name">Jane Doe</p>
<p class="contact">jane@example.com</p>
<p class="section">{role}</p>
<p class="body">Developer with 10 years in Kotlin.</p>
<p class="role">Acme | 2020</p>
<p class="body">Roles at Stone: Developer.</p>
<p class="bullet">• Cut tickets by 30% with Compose.</p>
<p class="section">SKILLS</p>
<p class="body">Kotlin • Compose • Team management</p>
<p class="section">LANGUAGES</p>
<p class="body">English: intermediate</p>
</body></html>"""
# Same contract as ~/cv/fontes/gerar.py.
FAKE_GERAR = """
def gerar(fonte, destino):
    destino.write_text("partial")
    if "LONG" in fonte.read_text().upper():
        raise ValueError("o conteúdo excede uma página")
"""
SUMMARY, ROLES, BULLET_ID, SKILLS, LANGUAGES = 3, 5, 6, 8, 10
JOB = {"title": "Android <Dev>", "company": "Foo & Co", "url": "https://foo.dev/jobs/1"}
ARGS = {"title": JOB["title"], "company": JOB["company"], "url": JOB["url"], "description": "posting", "version": "Dev - EN"}


@contextmanager
def fake_setup(*answers):
    """Temp CV folder, a key in the environment, and a model giving these answers in order."""
    saved = cv.SOURCES_DIR, cv.CVS_DIR, cv.ask_model, cv.fetch_job_text, os.environ.get("GEMINI_API_KEY")
    saved_applied = dashboard.APPLIED_FILE
    calls, queue = [], list(answers)

    def ask(messages):
        calls.append(list(messages))
        return queue.pop(0)

    with tempfile.TemporaryDirectory() as tmp:
        cv.SOURCES_DIR, cv.CVS_DIR = Path(tmp) / "src", Path(tmp) / "out"
        dashboard.APPLIED_FILE = Path(tmp) / "applied.json"
        cv.SOURCES_DIR.mkdir()
        (cv.SOURCES_DIR / "gerar.py").write_text(FAKE_GERAR)
        for role in ("Dev", "Manager"):
            (cv.SOURCES_DIR / f"Jane Doe - {role} - EN.html").write_text(CV_HTML.format(role=role.upper()))
        cv.ask_model, cv.fetch_job_text = ask, lambda url: "posting"
        os.environ["GEMINI_API_KEY"] = "test"
        try:
            yield calls
        finally:
            cv.SOURCES_DIR, cv.CVS_DIR, cv.ask_model, cv.fetch_job_text = saved[:4]
            dashboard.APPLIED_FILE = saved_applied
            os.environ.pop("GEMINI_API_KEY")
            if saved[4] is not None:
                os.environ["GEMINI_API_KEY"] = saved[4]


def answer(*edits, is_job=True):
    return json.dumps({"is_job_posting": is_job, "edits": [{"id": i, "text": t} for i, t in edits]})


def adapt_error(**changes):
    try:
        cv.adapt(**ARGS | changes)
    except cv.AdaptError as exc:
        return str(exc)
    raise AssertionError("AdaptError expected")


def test_adapts_and_keeps_sources():
    with fake_setup(answer((SUMMARY, "Kotlin developer, 10 years."), (BULLET_ID, "• With Compose, cut tickets by 30%."))) as calls:
        before = {p: p.read_bytes() for p in cv.SOURCES_DIR.iterdir()}
        result = cv.adapt(**ARGS)
        assert result["pdf"] == "foo-co-android-dev/Jane Doe - Dev - EN.pdf"
        folder = (cv.CVS_DIR / result["pdf"]).parent
        assert sorted(p.name for p in folder.iterdir()) == ["Jane Doe - Dev - EN.json", "Jane Doe - Dev - EN.pdf"]
        assert result["changes"][1] == ("Cut tickets by 30% with Compose.", "With Compose, cut tickets by 30%.")
        assert {p: p.read_bytes() for p in cv.SOURCES_DIR.iterdir()} == before
        sent = json.dumps(calls)
        assert "Jane" not in sent and "jane@example.com" not in sent


def test_rejects_invented_facts_and_locked_paragraphs():
    bad = [
        (SUMMARY, "Developer with 15 years in Kotlin."), (SUMMARY, "Kotlin developer since 2020."), (SUMMARY, "Developer using Swift."),
        (SKILLS, "Kotlin • graphql"), (SKILLS, "Swift • Kotlin"),
        (LANGUAGES, "English: fluent"), (ROLES, "Developer"), (0, "John"), (SUMMARY, " "),
    ]
    for edit in bad:
        with fake_setup(answer(edit), answer((SKILLS, "Compose • Kotlin"))) as calls:
            assert cv.adapt(**ARGS)["changes"] == [("Kotlin • Compose • Team management", "Compose • Kotlin")], edit
            assert len(calls) == 2 and "Rejected" in calls[1][-1]["content"], edit


def test_overflow_and_garbage_leave_no_pdf():
    with fake_setup(answer((SUMMARY, "Too long")), "not json", "[]"):
        assert "3 attempts" in adapt_error()
        assert not list(cv.CVS_DIR.rglob("*.pdf"))


def test_pick_version():
    pt = "Buscamos uma pessoa para o time. Você não precisa ter experiência em tudo."
    en = "We are looking for someone to join the team and work with you."
    es = "Buscamos una persona para el equipo de desarrollo, con experiencia en Kotlin."
    for title, url, text, expected in [
        ("Engineering Manager, Android", "https://x.co/1", en, "Engineering Manager - EN"),
        ("Gerente de Engenharia", "https://x.co/1", pt, "Engineering Manager - PT"),
        ("Engineering Manager", "https://x.co/1", pt, "Engineering Manager - PT"),
        ("Senior Software Engineer (Android) Team Lead", "https://x.co/1", en, "Android Developer - EN"),
        ("Android Developer", "https://x.co/1", pt, "Android Developer - PT"),
        ("Android Developer", "https://x.co/1", es, "Android Developer - EN"),
        ("Apply now", "https://x.co/careers/engineering-manager_227e", en, "Engineering Manager - EN"),
        ("Apply now", "https://x.co/jobs/1", en + " Manager role, manager of managers.", "Engineering Manager - EN"),
        ("Engenheira(o) de Software Sênior Android", "https://x.co/1", "", "Android Developer - PT"),
    ]:
        assert cv.pick_version(title, url, text) == expected, (title, text)


def test_unreadable_or_wrong_page_and_missing_key():
    with fake_setup() as calls:
        assert "Paste" in adapt_error(description="")
        assert "not found" in adapt_error(version="../Dev - EN")
        assert not calls
    with fake_setup(answer(is_job=False)):
        assert "Paste" in adapt_error()
    saved = {name: os.environ.pop(name, None) for name, _url, _model in cv.PROVIDERS}
    try:
        assert "GEMINI_API_KEY" in adapt_error()
    finally:
        os.environ.update({k: v for k, v in saved.items() if v is not None})


def test_routes():
    client = dashboard.app.test_client()
    with fake_setup(answer((SUMMARY, "Kotlin developer, 10 years."))):
        page = client.get("/adapt", query_string=JOB)
        assert page.status_code == 200 and b"Android &lt;Dev&gt;" in page.data
        assert client.get("/adapt", query_string={"url": "javascript:alert(1)"}).status_code == 400
        assert client.post("/job", data=JOB).json == {"description": "posting", "version": "Android Developer - EN"}
        assert client.post("/job", data=JOB | {"description": "Você não"}).json["version"] == "Android Developer - PT"
        assert client.post("/job", data={"url": "file:///etc/passwd"}).status_code == 400
        page = client.post("/adapt", data=JOB | ARGS)
        assert b"Kotlin developer, 10 years." in page.data and b"Open CV" in page.data
        assert client.get("/cvs/foo-co-android-dev/Jane Doe - Dev - EN.pdf").status_code == 200
        name = "foo-co-android-dev/Jane Doe - Dev - EN.pdf"
        home = client.get("/").text
        assert "Android &lt;Dev&gt;" in home and "Foo &amp; Co" in home and 'href="https://foo.dev/jobs/1"' in home
        review = client.get("/adapt", query_string={"cv": name}).text
        assert ">10</mark>" not in review and ">Kotlin</mark>" not in review and "Open CV" in review
        assert ">posting</textarea>" in review
        assert client.get("/adapt", query_string={"cv": "../x.pdf"}).status_code == 404
        # Applying through the form's URL marks the same job.
        assert list(client.post("/applied", data={"url": JOB["url"] + "/apply", "on": "1"}).json) == [JOB["url"]]
        state = client.get("/state").json
        assert state["cvs"] == [{"name": name, "version": "Dev - EN", "key": JOB["url"]}] and JOB["url"] in state["applied"]
        assert "Applied 20" in client.get("/").text
        assert client.post("/applied", data={"url": JOB["url"], "on": ""}).json == {}
        assert client.get("/cvs/../src/gerar.py").status_code == 404
        assert client.get("/cvs/..%2F..%2F.env").status_code == 404


def test_mark_new():
    assert cv.mark_new("Kotlin apps, since 2020.", "Apps since 2014 (Kotlin)") == [
        ("Apps", False), ("since", False), ("2014", True), ("(Kotlin)", False)]


def test_refuses_other_sites():
    client = dashboard.app.test_client()
    for path in ("/run", "/adapt", "/job", "/applied"):
        assert client.post(path, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403, path
    assert client.get("/state", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/", headers={"Host": "127.0.0.1:5050"}).status_code == 200


def test_report_gets_button_script():
    saved = dashboard.REPORTS_DIR
    with tempfile.TemporaryDirectory() as tmp:
        dashboard.REPORTS_DIR = Path(tmp)
        (Path(tmp) / "old.html").write_text("<head><title>Jobs: C &amp; C++ (2026-01-02)</title></head><body><p>old report</p></body>")
        try:
            page = dashboard.app.test_client().get("/reports/old.html").text
            assert dashboard.list_reports()[0]["term"] == "C & C++"
        finally:
            dashboard.REPORTS_DIR = saved
    assert '<link rel="stylesheet" href="/static/report.css"></head>' in page
    assert '<p>old report</p><script src="/static/report.js"></script></body>' in page
    for name in ("report.js", "report.css", "theme.css"):
        assert dashboard.app.test_client().get(f"/static/{name}").status_code == 200


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all passed")
