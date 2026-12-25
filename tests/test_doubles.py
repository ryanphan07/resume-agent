"""One posting is one row on the job list (v9.70). All companies, links and postings are invented."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from resume_tools import cli as agent
from resume_tools.doubles import merge
from resume_tools.findjobs import candidates, norm_title
from resume_tools.store import QUEUE_FIELDS, Job, Store, _write_csv, job_id

GH_CAREERS = "https://careers.examplecorp.com/jobs/1111111?gh_jid=1111111"
ASHBY = "https://jobs.ashbyhq.com/examplecorp/0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
GH_BOARD = "https://boards.greenhouse.io/examplecorp/jobs/2222222"
SITE = "https://jobs.example.com/careers/job/3333333"
WD = "https://examplecorp.wd5.myworkdayjobs.com/External/job/Santa-Clara/Software-Engineer--Full-Stack_JR4444444"
FIRST, SECOND = "New Grad 2027: Software Engineer, Full Stack", "Software Engineer, Full Stack - New College Grad 2027"
POSTING = "We use Python, SQL, JavaScript, Docker, Linux and Git to build our services.\n"
OTHER_POSTING = "Our team builds the interface in React and JavaScript, with Git and Go.\n"


def row(jid, url, role="Software Engineer", company="Examplecorp", **more):
    return {"id": jid, "url": url, "role": role, "company": company, "score": "5", "date_added": date.today().isoformat(),
            **more}


def put(cfg, *rows) -> Store:
    """Rows as an older version left them: written straight to the list, past add_to_queue's own check."""
    st = Store(cfg)
    _write_csv(st.queue_p, QUEUE_FIELDS, list(rows))
    return st


def folder(cfg, jid, posting=POSTING, resume=False, steps=("posting",)):
    job = Job(id=jid, company="Examplecorp", role="Software Engineer", folder=cfg.resumes_dir / f"Examplecorp_{jid}",
              status="parked", steps={s: "done" for s in steps})
    job.save()
    (job.folder / "posting.md").write_text(posting, encoding="utf-8")
    if resume:
        job.tex.write_text("resume", encoding="utf-8")
    return job.folder


def ids(st) -> list[str]:
    return [r["id"] for r in st.queue()]


@pytest.mark.parametrize("a,b", [
    (row("a", GH_CAREERS, "New Grad 2027: Security Software Engineer"),
     row("b", GH_CAREERS, "[2027] Security Software Engineer, Early Career")),
    (row("a", ASHBY), row("b", ASHBY + "/application?embed=true")),
    (row("a", GH_BOARD), row("b", GH_BOARD + "?gh_jid=2222222")),
])
def test_one_link_written_two_ways_is_one_row(cfg, a, b):
    st = put(cfg, a, b)
    assert len(merge(cfg, st)) == 1
    assert len(ids(st)) == 1


def test_one_posting_on_two_sites_of_a_company_is_one_row(cfg):
    st = put(cfg, row("a", SITE, FIRST), row("b", WD, SECOND))
    folder(cfg, "a")
    folder(cfg, "b")
    said = merge(cfg, st)
    assert len(said) == 1 and len(ids(st)) == 1
    [line] = [h for h in st.history() if h["event"] == "merged"]
    assert {line["id"], line["into"]} == {"a", "b"} and line["id"] != line["into"]
    assert not st.skipped_ids() and not st.skipped_urls() and not st.skipped_postings()


@pytest.mark.parametrize("a,b,posting", [
    # two numbers on one site
    (row("a", GH_BOARD), row("b", "https://boards.greenhouse.io/examplecorp/jobs/2222223"), POSTING),
    (row("a", SITE), row("b", "https://jobs.example.com/careers/job/3333334"), POSTING),
    # two sites, but different work, or different titles for the same work
    (row("a", SITE), row("b", WD), OTHER_POSTING),
    (row("a", SITE, "Software Engineer, Security"), row("b", WD, "Software Engineer, Machine Learning"), POSTING),
    # two companies
    (row("a", SITE), row("b", WD, company="Othercorp"), POSTING),
])
def test_two_different_postings_both_stay(cfg, a, b, posting):
    st = put(cfg, a, b)
    folder(cfg, "a")
    folder(cfg, "b", posting)
    assert merge(cfg, st) == []
    assert sorted(ids(st)) == ["a", "b"]


def test_a_title_one_site_shows_twice_is_not_matched_to_another_site(cfg):
    st = put(cfg, row("a", SITE), row("b", "https://jobs.example.com/careers/job/3333334"), row("c", WD))
    for jid in "abc":
        folder(cfg, jid)
    for _ in range(2):
        assert merge(cfg, st) == []
    assert sorted(ids(st)) == ["a", "b", "c"]


def test_without_a_saved_posting_two_sites_stay_apart(cfg):
    st = put(cfg, row("a", SITE, FIRST), row("b", WD, SECOND))
    assert merge(cfg, st) == []


def test_the_row_with_a_resume_stays_and_takes_over_what_the_other_knew(cfg):
    old, new = (date.today() - timedelta(days=5)).isoformat(), date.today().isoformat()
    st = put(cfg, row("work", WD, score="4", date_posted=new, flags="needs an account"),
             row("bare", GH_CAREERS, score="9", date_posted=old, flags="no account needed; US citizenship required",
                 source="added by Ryan"))
    st.postings_dir.mkdir(parents=True, exist_ok=True)
    (st.postings_dir / f"{job_id(GH_CAREERS)}.md").write_text(POSTING, encoding="utf-8")
    kept_folder = folder(cfg, "work", resume=True)
    merge(cfg, st)
    [kept] = st.queue()
    assert (kept["id"], kept["url"], kept["score"], kept["date_posted"]) == ("work", WD, "9", old)
    assert kept["flags"] == "needs an account; US citizenship required"
    assert "added by Ryan" in kept["reason"]
    assert (kept_folder / "posting.md").exists()


def test_between_rows_without_work_the_one_without_an_account_stays(cfg):
    st = put(cfg, row("account", WD, SECOND, score="9"), row("free", GH_BOARD, FIRST, score="4"))
    for url in (WD, GH_BOARD):  # saved postings, no resume folder
        st.postings_dir.mkdir(parents=True, exist_ok=True)
        (st.postings_dir / f"{job_id(url)}.md").write_text(POSTING, encoding="utf-8")
    merge(cfg, st)
    assert ids(st) == ["free"]


def test_of_two_resumes_the_newer_stays_and_both_folders_are_left(cfg):
    import os
    st = put(cfg, row("older", GH_BOARD, score="9"), row("newer", GH_BOARD + "?gh_jid=2222222", score="4"))
    a, b = folder(cfg, "older", resume=True), folder(cfg, "newer", resume=True)
    os.utime(next(a.glob("*.tex")), (1_000_000, 1_000_000))
    merge(cfg, st)
    assert ids(st) == ["newer"]
    assert next(a.glob("*.tex")).exists() and next(b.glob("*.tex")).exists()


def test_the_job_that_is_open_never_leaves(cfg):
    st = put(cfg, row("open", GH_BOARD, score="1"), row("done", GH_BOARD + "?gh_jid=2222222", score="9"))
    folder(cfg, "open")
    folder(cfg, "done", resume=True)
    st.set_current(st.find_job("open"))
    merge(cfg, st)
    assert ids(st) == ["open"]


def test_a_second_run_changes_nothing(cfg):
    st = put(cfg, row("a", GH_CAREERS), row("b", GH_CAREERS), row("c", SITE, FIRST), row("d", WD, SECOND))
    folder(cfg, "c")
    folder(cfg, "d")
    assert len(merge(cfg, st)) == 2
    before = st.queue_p.read_bytes(), st.history_p.read_bytes()
    assert merge(cfg, st) == []
    assert (st.queue_p.read_bytes(), st.history_p.read_bytes()) == before


def test_the_link_that_left_is_not_offered_again_even_after_the_kept_job_is_gone(cfg):
    st = put(cfg, row("a", SITE, FIRST), row("b", WD, SECOND))
    folder(cfg, "a")
    folder(cfg, "b")
    merge(cfg, st)
    [left] = st.merged_urls()
    st.save_queue([])
    listing = {"active": True, "title": "Backend Software Engineer", "company_name": "Examplecorp", "url": left,
               "locations": ["San Jose, CA"]}
    assert candidates(cfg, st, "", [listing])[0] == []


@pytest.mark.parametrize("title", [
    "New Grad 2027: Software Engineer", "Software Engineer - New College Grad 2027",
    "[2027] Software Engineer, Early Career", "Software Engineer (New Graduate '27)",
    "Software Engineer, New Grad 🛂", "2027 New Grad Software Engineer", "Software Engineer (2027)",
])
def test_one_title_in_many_wordings(title):
    assert norm_title(title) == "softwareengineer"


@pytest.mark.parametrize("title,kept", [
    ("New Grad 2027: Machine Learning Engineer", "machinelearningengineer"),
    ("[2027] Security Software Engineer, Early Career", "securitysoftwareengineer"),
    ("Software Engineer II - New College Grad 2027", "softwareengineerii"),
    ("Software Engineer, Early Career Platform", "softwareengineerearlycareerplatform"),
    ("New Grad 2027", "newgrad2027"),  # nothing but level wording: left as it is
])
def test_words_that_tell_jobs_apart_stay(title, kept):
    assert norm_title(title) == kept


def test_findjobs_add_leaves_one_row(cfg, capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "pull_sheet", lambda store: 0)
    st = put(cfg, row("a", GH_CAREERS), row("b", GH_CAREERS))
    st.dir.joinpath("candidates.json").write_text("[]", encoding="utf-8")
    picks = tmp_path / "picks.json"
    picks.write_text(json.dumps([]), encoding="utf-8")
    agent.main(["findjobs", "--add", str(picks)])
    assert "were on it twice" in capsys.readouterr().out
    assert len(ids(st)) == 1


def test_the_night_job_gives_a_second_row_no_resume(cfg, capsys, monkeypatch):
    st = put(cfg, row("a", SITE, FIRST, score="8"), row("b", WD, SECOND, score="5"))
    monkeypatch.setattr(agent.shutil, "which", lambda name: None)  # no Claude
    monkeypatch.setattr(agent, "pull_sheet", lambda store: 0)
    monkeypatch.setattr(agent, "pre_apply_skip", lambda *a: "")
    monkeypatch.setattr(agent, "fetch_into", lambda job: job.folder.joinpath("posting.md").write_text(
        POSTING, encoding="utf-8"))
    built = []
    def fake_fast(cfg, store, job):
        job.tex.write_text("resume", encoding="utf-8")
        built.append(job.id)
        return {}

    monkeypatch.setattr(agent, "do_fast", fake_fast)
    agent.main(["prep"])
    assert built == ["a"] and ids(st) == ["a"]
    assert "were on it twice" in capsys.readouterr().out
