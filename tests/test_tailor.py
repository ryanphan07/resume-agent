"""A tailoring reply with the wrong shape, or a step that crashes halfway, leaves the job its checked fast resume and
doesn't stop the night run. Claude and LaTeX are stubbed."""

from __future__ import annotations

import argparse
import json
from types import SimpleNamespace

import pytest

from resume_tools import cli as agent
from resume_tools import checks, oneshot, tailor
from resume_tools.store import Store

from conftest import FIXTURES

GOOD_PLAN = {
    "keywords": ["Python", "SQL"],
    "entries": {"E2": ["Built a React dashboard with draggable widgets"]},
    "skills": {"Languages": "SQL, Python, Go, JavaScript"},
    "notes": {"changes": ["Led with SQL"],
              "gaps": [{"keyword": "Kubernetes", "severity": "nice-to-have", "note": "not in the bank"}],
              "talking_points": ["Recursive SQL at GoFundMe"],
              "questions": ["How many users?"]},
}
GOOD_REVIEW = {"verdict": "advance", "six_second": "Backend intern", "comments": ["Explain the recursive query"],
               "entries": {}, "skills": {}}
REVIEW_FIX = {**GOOD_REVIEW, "skills": {"Data & Testing": "pytest, PostgreSQL, React"}}


# ------------------------------------------------------------------ helpers
def passing(*_a) -> checks.Report:
    return checks.Report(compiled=True, pages=1, coverage=(1, 2))


@pytest.fixture
def job(tmp_path, base_tex):
    folder = tmp_path / "job"
    folder.mkdir()
    (folder / "resume.tex").write_text(base_tex, encoding="utf-8")
    return SimpleNamespace(folder=folder, tex=folder / "resume.tex", company="Examplecorp", role="SWE")


@pytest.fixture
def run(cfg, job, monkeypatch):
    """Run tailor() on the job with these replies, one per Claude call. Returns (status, keywords each check got)."""
    monkeypatch.setattr(tailor, "system_file", lambda cfg: cfg.jobs_dir / "system.md")

    def go(*replies, check=passing):
        left, checked = list(replies), []
        monkeypatch.setattr(oneshot, "call", lambda *a, **k: json.dumps(left.pop(0)))

        def run_check(cfg, path, keywords=None):
            checked.append(keywords)
            return check(cfg, path, keywords)
        status = tailor.tailor(cfg, "claude", job, {}, run_check, log=lambda m: None)
        assert not left, "fewer Claude calls than replies"
        return status, checked
    return go


def read(job, name: str) -> str:
    return (job.folder / name).read_text(encoding="utf-8")


def section(job, head: str) -> list[str]:
    body = read(job, "notes.md").split(f"## {head}\n", 1)[1].split("\n## ", 1)[0]
    return [line for line in body.splitlines() if line]


# ------------------------------------------------------------------ good and bad replies
def test_a_well_formed_plan_gives_the_same_result(job, run, base_tex):
    status, checked = run(GOOD_PLAN, REVIEW_FIX)
    assert status == "ok" and checked == [["Python", "SQL"], ["Python", "SQL"]]
    tex = job.tex.read_text(encoding="utf-8")
    assert r"\resumeItem{Built a React dashboard with draggable widgets}" in tex
    assert "SQL, Python, Go, JavaScript" in tex and "pytest, PostgreSQL, React" in tex
    assert json.loads(read(job, "keywords.json")) == ["Python", "SQL"]
    assert section(job, "Changes") == ["- Led with SQL", "- Applied recruiter-review fixes"]
    assert section(job, "Gaps") == ["- **Kubernetes** (nice-to-have): not in the bank"]
    assert section(job, "Talking points") == ["- Recursive SQL at GoFundMe"]
    assert section(job, "Questions that would strengthen this resume") == ["- How many users?"]
    assert section(job, "Recruiter review") == ["- Verdict: advance", "- 6-second read: Backend intern",
                                                "- Explain the recursive query"]


WRONG_EDITS = [{"entries": ["E2.1"]}, {"entries": "E2.1"}, {"skills": ["Python"]}, {"skills": "Python"}]


@pytest.mark.parametrize("bad", WRONG_EDITS)
def test_a_first_plan_that_cant_be_applied_keeps_the_fast_resume(job, run, base_tex, bad):
    status, _ = run({**GOOD_PLAN, **bad})
    assert status == "failed" and job.tex.read_text(encoding="utf-8") == base_tex
    assert not (job.folder / "keywords.json").exists()


@pytest.mark.parametrize("bad", WRONG_EDITS)
def test_a_fix_reply_that_cant_be_applied_keeps_the_fast_resume(job, run, base_tex, bad):
    status, _ = run({**GOOD_PLAN, "entries": {"E9": ["E9.1"]}}, bad)  # E9 doesn't exist, so a fix is asked for
    assert status == "failed" and job.tex.read_text(encoding="utf-8") == base_tex


@pytest.mark.parametrize("bad", WRONG_EDITS)
def test_a_review_that_cant_be_applied_keeps_the_tailored_resume(job, run, bad):
    status, _ = run(GOOD_PLAN, {**REVIEW_FIX, **bad})
    tex = job.tex.read_text(encoding="utf-8")
    assert status == "ok" and "SQL, Python, Go, JavaScript" in tex and "pytest, PostgreSQL, React" not in tex
    assert section(job, "Changes") == ["- Led with SQL"]
    assert "Recruiter review" not in read(job, "notes.md")


@pytest.mark.parametrize("notes, changes", [
    ("Led with SQL", []),
    (["Led with SQL"], []),
    (None, []),
    ({"changes": None}, []),
    ({"changes": 3, "gaps": 4, "talking_points": True, "questions": {"a": 1}}, []),
    ({"changes": "Led with SQL"}, ["- Led with SQL"]),
])
def test_wrong_shapes_in_the_first_plans_notes_are_repaired(job, run, notes, changes):
    status, _ = run({**GOOD_PLAN, "notes": notes}, REVIEW_FIX)
    assert status == "ok"
    assert section(job, "Changes") == changes + ["- Applied recruiter-review fixes"]
    assert section(job, "Talking points") == []


@pytest.mark.parametrize("key, head", [("gaps", "Gaps"), ("talking_points", "Talking points"),
                                       ("questions", "Questions that would strengthen this resume")])
def test_a_note_that_is_one_string_is_one_line(job, run, key, head):
    status, _ = run({**GOOD_PLAN, "notes": {key: "No Kubernetes"}}, GOOD_REVIEW)
    assert status == "ok" and section(job, head) == ["- No Kubernetes"]


@pytest.mark.parametrize("notes", ["Led with SQL", {"changes": None}, {"changes": "Reordered"}])
def test_wrong_shapes_in_the_reviews_notes_change_nothing(job, run, notes):
    status, _ = run(GOOD_PLAN, {**REVIEW_FIX, "notes": notes})
    assert status == "ok" and section(job, "Changes") == ["- Led with SQL", "- Applied recruiter-review fixes"]


@pytest.mark.parametrize("comments, shown", [("Explain the query", ["- Explain the query"]), (None, []), (7, [])])
def test_review_comments_of_the_wrong_shape(job, run, comments, shown):
    status, _ = run(GOOD_PLAN, {**GOOD_REVIEW, "comments": comments})
    assert status == "ok" and section(job, "Recruiter review")[2:] == shown


@pytest.mark.parametrize("keywords, saved", [("Python, SQL,", ["Python", "SQL"]), (5, []), ({"Go": 1}, []),
                                             (None, [])])
def test_keywords_of_the_wrong_shape_in_the_first_plan(job, run, keywords, saved):
    status, checked = run({**GOOD_PLAN, "keywords": keywords}, GOOD_REVIEW)
    assert status == "ok" and checked == [saved or None]
    assert json.loads(read(job, "keywords.json")) == saved


@pytest.mark.parametrize("keywords, checked_with", [("Go, SQL", ["Go", "SQL"]), (5, ["Python", "SQL"]),
                                                    ({"Go": 1}, ["Python", "SQL"]), (None, ["Python", "SQL"])])
def test_keywords_of_the_wrong_shape_in_the_review(job, run, keywords, checked_with):
    status, checked = run(GOOD_PLAN, {**REVIEW_FIX, "keywords": keywords})
    assert status == "ok" and checked == [["Python", "SQL"], checked_with]
    assert json.loads(read(job, "keywords.json")) == ["Python", "SQL"]


# ------------------------------------------------------------------ crashes
@pytest.mark.parametrize("stop", [FileNotFoundError("pdflatex"), KeyboardInterrupt(), SystemExit(130)])
def test_a_check_that_raises_puts_the_fast_resume_back(job, run, base_tex, stop):
    def check(cfg, path, keywords):
        assert path.read_text(encoding="utf-8") != base_tex  # the draft is there when it happens
        raise stop
    with pytest.raises(type(stop)):
        run(GOOD_PLAN, check=check)
    assert job.tex.read_text(encoding="utf-8") == base_tex


def test_a_crash_after_the_checks_puts_the_fast_resume_back(job, run, base_tex, monkeypatch):
    def fail(*a):
        raise OSError("disk full")
    monkeypatch.setattr(tailor, "write_notes", fail)
    with pytest.raises(OSError):
        run(GOOD_PLAN, GOOD_REVIEW)
    assert job.tex.read_text(encoding="utf-8") == base_tex


# ------------------------------------------------------------------ the night run
@pytest.fixture
def night(cfg, base_tex, monkeypatch):
    """Two queued jobs and the night run with Claude, the network and LaTeX stubbed out. Returns a function that runs
    it; `replies` maps a company to what Claude says for its tailoring call (a good plan unless set)."""
    cfg.reuse_custom = cfg.auto_referral = False
    cfg.queue_low = 0
    cfg.also_copy_to = ""
    state = SimpleNamespace(replies={}, built=[], extras=[], broken_rebuild=set())

    def fast(cfg, store, job, archetype=None):
        if job.company in state.broken_rebuild and job.company in state.built:
            raise FileNotFoundError("pdflatex")
        state.built.append(job.company)
        job.tex.write_text(base_tex, encoding="utf-8")
        job.mode = "fast:test"
        job.mark("resume")
        job.save()
        return {"label": "test", "shown": [], "gaps": [], "missing": []}

    def claude(claude, system, task, *a, **k):
        kind = task.split()[0]
        if kind != "TAILOR-TASK":
            return json.dumps(GOOD_REVIEW)
        company = task.split()[2]
        return json.dumps(state.replies.get(company, GOOD_PLAN))

    monkeypatch.setattr(agent.shutil, "which", lambda name: "claude" if name == "claude" else None)
    monkeypatch.setattr(agent, "do_fast", fast)
    monkeypatch.setattr(agent, "run_check", passing)
    monkeypatch.setattr(agent, "pre_apply_skip", lambda *a: "")
    monkeypatch.setattr(agent, "screen_job", lambda *a: None)
    monkeypatch.setattr(agent, "pull_sheet", lambda *a: None)
    monkeypatch.setattr(agent, "migrate", lambda *a, **k: None)
    monkeypatch.setattr(agent, "fetch_into", lambda job: job.folder.joinpath("posting.md").write_text(
        (FIXTURES / "posting_backend.md").read_text(encoding="utf-8"), encoding="utf-8"))
    monkeypatch.setattr(agent, "_start_trace", lambda cfg: None)
    monkeypatch.setattr(agent, "_prep_extras", lambda cfg: state.extras.append(1))
    monkeypatch.setattr(tailor, "system_file", lambda cfg: cfg.jobs_dir / "system.md")
    monkeypatch.setattr(oneshot, "call", claude)
    monkeypatch.setenv("RESUME_AGENT_POINTER", "current")
    for n in (1, 2):
        Store(cfg).add_to_queue({"id": f"j{n}", "company": f"Company{n}", "role": "SWE",
                                 "url": f"https://example.com/{n}"})

    def go(all_custom=True, no_write=True):
        agent.cmd_prep(argparse.Namespace(refill=False, all=all_custom, no_write=no_write, count=5, model=None), cfg)
    state.go = go
    return state


def history(cfg) -> list[tuple[str, str]]:
    lines = Store(cfg).history_p.read_text(encoding="utf-8").splitlines()
    return [(r["event"], r["id"]) for r in map(json.loads, lines) if r["event"] in ("prepped", "prep_failed")]


def test_a_malformed_reply_does_not_stop_the_night_run(cfg, night, base_tex, capsys):
    night.replies["Company1"] = {**GOOD_PLAN, "entries": ["E2.1"]}
    night.go()
    assert history(cfg) == [("prep_failed", "j1"), ("prepped", "j2")]
    first, second = Store(cfg).find_job("j1"), Store(cfg).find_job("j2")
    assert first.status == second.status == "parked"
    assert "resume" in first.steps and first.tex.read_text(encoding="utf-8") == base_tex
    assert "SQL, Python, Go, JavaScript" in second.tex.read_text(encoding="utf-8")
    assert night.built.count("Company1") == 2  # the checked fast resume was built again
    assert night.extras == [1]


def test_a_crash_in_tailoring_is_named_and_the_fast_resume_rebuilt(cfg, night, monkeypatch, capsys):
    real = tailor.tailor

    def crash(cfg, claude, job, *a, **k):
        if job.company == "Company1":
            raise ValueError("unbalanced\nbraces")
        return real(cfg, claude, job, *a, **k)
    monkeypatch.setattr(tailor, "tailor", crash)
    night.go()
    assert "(ValueError: unbalanced braces)" in capsys.readouterr().out
    assert history(cfg) == [("prep_failed", "j1"), ("prepped", "j2")]
    assert "resume" in Store(cfg).find_job("j1").steps


def test_when_the_rebuild_fails_too_the_next_job_is_still_tried(cfg, night, capsys):
    night.replies["Company1"] = {**GOOD_PLAN, "entries": ["E2.1"]}
    night.broken_rebuild.add("Company1")
    night.go()
    assert "Company1: custom tailoring failed (FileNotFoundError: pdflatex)" in capsys.readouterr().out
    assert history(cfg) == [("prep_failed", "j1"), ("prepped", "j2")]
    first = Store(cfg).find_job("j1")
    assert first.status == "parked" and "resume" not in first.steps  # the next night rebuilds it
    assert Store(cfg).find_job("j2").status == "parked"
    assert not (Store(cfg).dir / "prep.json").exists()
    assert night.extras == [1]


def test_ctrl_c_still_stops_the_night_run(cfg, night, base_tex, monkeypatch):
    def interrupted(*a):
        raise KeyboardInterrupt
    monkeypatch.setattr(agent, "run_check", interrupted)
    with pytest.raises(KeyboardInterrupt):
        night.go()
    assert history(cfg) == [] and night.built == ["Company1", "Company2"]  # no rebuild, no second job
    assert Store(cfg).find_job("j1").tex.read_text(encoding="utf-8") == base_tex


def test_written_answers_that_raise_for_one_job_do_not_stop_the_others(cfg, night, monkeypatch, capsys):
    asked = []

    def write(cfg, claude, job, env, **k):
        asked.append(job.id)
        if job.id == "j1":
            raise OSError("disk full")
        return {"status": "nothing"}
    monkeypatch.setattr(agent, "write_for_job", write)
    night.go(all_custom=False, no_write=False)
    assert asked == ["j1", "j2"]
    assert "Company1: written answers failed (OSError: disk full)" in capsys.readouterr().out
    assert night.extras == [1]


def test_a_plan_that_keeps_failing_is_fixed_twice_and_no_more(job, run, base_tex):
    def failing(*_a):
        return checks.Report(compiled=True, pages=2, errors=["2 pages"])
    # One plan and two fixes. `run` fails if a reply is left over, and a fourth call would find none to take.
    status, checked = run(GOOD_PLAN, GOOD_PLAN, GOOD_PLAN, check=failing)
    assert status == "failed" and job.tex.read_text(encoding="utf-8") == base_tex
    assert len(checked) == 4  # the three tries, then the fast resume again
