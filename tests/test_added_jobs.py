"""v9.69: a job added by its link gets its company, title and place from the posting, and no file or letter is
ever made with "?" or "Company" where the employer goes. Recorded answers only; nothing touches the network."""

from __future__ import annotations

import json
import queue
import threading
from http.server import ThreadingHTTPServer
from urllib.request import ProxyHandler, Request, build_opener

import pytest

from resume_tools import added, autofill, fetch
from resume_tools import cli as agent
from resume_tools.store import Job, Store

from conftest import FIXTURES
from test_fetch import client, load
from test_flow import cli, cli_exit

GH = "https://job-boards.greenhouse.io/examplecorp/jobs/4012345"
LEVER = "https://jobs.lever.co/exampleco/0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
ASHBY = "https://jobs.ashbyhq.com/exampleco/0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
GONE = "https://jobs.example.org/careers/77"


def page(company: str) -> str:
    """A job page's own JobPosting data, as Lever and Ashby pages carry it."""
    data = {"@type": "JobPosting", "title": "x", "hiringOrganization": {"@type": "Organization", "name": company}}
    return f'<html><head><script type="application/ld+json">{json.dumps(data)}</script></head></html>'


ROUTES = {
    "https://boards-api.greenhouse.io/v1/boards/examplecorp/jobs/4012345": load("greenhouse_job.json"),
    "https://api.lever.co/v0/postings/exampleco/0f1e2d3c": load("lever_posting.json"),
    "https://jobs.lever.co/exampleco/": page("Example Co"),
    "https://api.ashbyhq.com/posting-api/job-board/exampleco": load("ashby_board.json"),
    "https://jobs.ashbyhq.com/exampleco/": page("Example Co"),
}


@pytest.fixture
def web(monkeypatch):
    """The recorded answers; a test can take routes away (a posting that can't be read) and put them back."""
    routes = dict(ROUTES)
    monkeypatch.setattr(fetch, "_client", lambda: client(routes))
    monkeypatch.setattr(agent, "push_queue", lambda *a, **k: None)
    monkeypatch.setattr(agent, "pull_sheet", lambda *a, **k: 0)
    monkeypatch.setattr(agent, "sync_sheet", lambda *a, **k: None)
    return routes


def only_row(cfg) -> dict:
    rows = Store(cfg).queue()
    assert len(rows) == 1
    return rows[0]


def no_placeholder(cfg) -> None:
    names = [p.name for p in cfg.resumes_dir.rglob("*")]
    assert not [n for n in names if n == "Company" or "_Company." in n or "?" in n], names


@pytest.mark.parametrize("url, company, role, location", [
    (GH, "Examplecorp", "Software Engineer, New Grad 2027", "San Francisco, CA"),
    (LEVER, "Example Co", "Backend Engineer, University Grad", "Oakland, CA"),
    (ASHBY, "Example Co", "Software Engineer, New Grad", None),
])
def test_a_link_alone_gets_company_title_and_place(cfg, capsys, web, url, company, role, location):
    cli(capsys, "queue", "add", url)
    row = only_row(cfg)
    assert (row["company"], row["role"]) == (company, role)
    assert row["location"] == (location or load("ashby_board.json")["jobs"][-1]["location"]) or row["location"]

    cli(capsys, "flow", "next")
    job = Store(cfg).current()
    assert (job.company, job.role, job.location) == (company, role, row["location"])
    assert job.tex.name == f"Ryan_Phan_Resume_{company.replace(' ', '')}.tex"
    assert job.folder.name == company.replace(" ", "")
    no_placeholder(cfg)


def test_the_boards_list_names_the_company_before_the_page_does(cfg, capsys, web):
    cfg.jobs_dir.mkdir(exist_ok=True)
    (cfg.jobs_dir / "ats_boards_learned.tsv").write_text("lever\texampleco\tExample\n", encoding="utf-8")
    cli(capsys, "queue", "add", LEVER)
    assert only_row(cfg)["company"] == "Example"


def test_the_boards_address_name_is_never_used_as_the_company(cfg, capsys, web):
    del web["https://jobs.lever.co/exampleco/"]
    said = cli(capsys, "queue", "add", LEVER)
    assert only_row(cfg)["company"] == "?" and added.need_company(LEVER) in said


def test_what_is_typed_wins(cfg, capsys, web):
    cli(capsys, "queue", "add", LEVER, "--company", "Typed Inc", "--role", "Typed Role")
    row = only_row(cfg)
    assert (row["company"], row["role"], row["location"]) == ("Typed Inc", "Typed Role", "Oakland, CA")
    cli(capsys, "flow", "next")
    assert (Store(cfg).current().company, Store(cfg).current().role) == ("Typed Inc", "Typed Role")


def test_an_old_row_with_question_marks_is_filled_when_its_turn_comes(cfg, capsys, web):
    Store(cfg).add_to_queue({"company": "?", "role": "?", "url": GH, "score": "50", "source": "added by Ryan"})
    cli(capsys, "flow", "next")
    job = Store(cfg).current()
    assert (job.company, job.role, job.location) == ("Examplecorp", "Software Engineer, New Grad 2027",
                                                     "San Francisco, CA")
    assert job.folder.name == "Examplecorp" and only_row(cfg)["company"] == "Examplecorp"
    no_placeholder(cfg)


def test_a_job_started_with_question_marks_moves_to_its_companys_name(cfg, capsys, web):
    store = Store(cfg)
    job = Job(id="old1", company="?", role="?", url=GH, folder=cfg.resumes_dir / "Company")
    job.cover_letter = "ready"
    job.save()
    store.set_current(job)
    for name, text in (("Ryan_Phan_Resume_Company.tex", "draft"), ("Ryan_Phan_CoverLetter_Company.pdf", "Dear ?"),
                       ("cover_letter.txt", "Dear ?")):
        (job.folder / name).write_text(text, encoding="utf-8")
    cli(capsys, "flow", "next")
    now = Store(cfg).current()
    assert now.company == "Examplecorp" and now.tex.read_text(encoding="utf-8") == "draft"
    assert not now.cover_pdf.exists() and not (now.folder / "cover_letter.txt").exists() and now.cover_letter == ""
    assert not (cfg.resumes_dir / "Company").exists()
    no_placeholder(cfg)


def test_a_posting_that_cant_be_read_stops_the_job_until_the_company_is_typed(cfg, capsys, web):
    said = cli(capsys, "queue", "add", GONE)
    assert added.need_company(GONE) in said
    said = cli(capsys, "flow", "next")
    assert added.need_company(GONE) in said and "NEXT STEP" not in said
    for command in (["flow", "resume"], ["flow", "publish"], ["fast"]):
        code, said = cli_exit(capsys, *command)
        assert added.need_company(GONE) in str(code) + said, command
    job = Store(cfg).current()
    with pytest.raises(SystemExit):
        agent.publish_cover(cfg, job, "A letter.")
    code, said = cli_exit(capsys, "done")
    assert "Nothing recorded" in str(code) and Store(cfg).applied() == []
    assert not list(cfg.resumes_dir.rglob("*.pdf")) and not list(cfg.resumes_dir.rglob("*.tex"))

    cli(capsys, "queue", "add", GONE, "--company", "Typed Inc", "--role", "Engineer")  # what the sentence says
    job = Store(cfg).current()
    assert (job.company, job.role, job.folder.name) == ("Typed Inc", "Engineer", "TypedInc")
    assert only_row(cfg)["company"] == "Typed Inc"
    cli(capsys, "flow", "resume")
    assert Store(cfg).current().tex.name == "Ryan_Phan_Resume_TypedInc.tex"


def test_done_takes_the_company_typed_with_it(cfg, capsys, web):
    cli(capsys, "queue", "add", GONE)
    cli(capsys, "flow", "next")
    cli(capsys, "done", "--company", "Typed Inc", "--role", "Engineer")
    row = Store(cfg).applied()[0]
    assert (row["company"], row["role"]) == ("Typed Inc", "Engineer")


def test_a_posting_read_later_names_the_job_then(cfg, capsys, web):
    route = "https://boards-api.greenhouse.io/v1/boards/examplecorp/jobs/4012345"
    answer = web.pop(route)
    cli(capsys, "queue", "add", GH)
    assert only_row(cfg)["company"] == "?"
    web[route] = answer
    cli(capsys, "flow", "next")
    assert Store(cfg).current().company == "Examplecorp"


def test_autopilot_stops_with_the_sentence(cfg, capsys, web, monkeypatch):
    from test_limits import _autopilot

    cli(capsys, "queue", "add", GONE)
    monkeypatch.setattr(agent, "pre_apply_skip", lambda *a: "")
    seen, said = _autopilot(monkeypatch, capsys, None)
    assert seen == [] and added.need_company(GONE) in said
    assert not list(cfg.resumes_dir.rglob("*.pdf"))


def test_the_night_job_leaves_a_job_without_a_company(cfg, capsys, web, monkeypatch):
    cli(capsys, "queue", "add", GONE)
    monkeypatch.setattr(agent.shutil, "which", lambda name: None)
    monkeypatch.setattr(agent, "pre_apply_skip", lambda *a: "")
    monkeypatch.setattr(agent, "fetch_into", lambda job: job.folder.joinpath("posting.md").write_text(
        (FIXTURES / "posting_backend.md").read_text(encoding="utf-8"), encoding="utf-8"))
    said = cli(capsys, "prep")
    assert added.need_company(GONE) in said
    assert not list(cfg.resumes_dir.rglob("*.pdf")) and not list(cfg.resumes_dir.rglob("*.tex"))


def test_the_form_gets_no_file_for_a_job_without_a_company(cfg, monkeypatch):
    job = Job(id="a1", company="?", role="?", url=GH, folder=cfg.resumes_dir / "Company")
    job.save()
    for name, value in (("cfg", cfg), ("token", "t"), ("current", job), ("filled", set()), ("edits", {})):
        monkeypatch.setattr(autofill.STATE, name, value)
    monkeypatch.setattr(autofill, "EVENTS", queue.Queue())
    server = ThreadingHTTPServer(("127.0.0.1", 0), autofill.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        body = json.dumps({"url": GH, "token": "t", "fields": []}).encode()
        request = Request(f"http://127.0.0.1:{server.server_port}/plan", body, {"X-Token": "t"})
        with build_opener(ProxyHandler({})).open(request, timeout=10) as r:
            answer = json.load(r)
    finally:
        server.shutdown()
        server.server_close()
    assert answer == {"ok": False, "error": added.need_company(GH)}
