"""The fast (no Claude) resume: skill names that are also everyday English words ("Go", "React", "REST", "Spring")
count only when the posting means the tool."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from resume_tools import cli as agent
from resume_tools.data import load_project
from resume_tools.fast import choose, fast_tailor, reorder_coursework, reorder_skills, _norm
from resume_tools.similar import names_term, terms_in
from resume_tools.store import Job

ENGLISH = "Go above and beyond. React quickly to the rest of the team. Python."


@pytest.mark.parametrize("term, text", [
    ("Go", "Experience with Go, React and REST APIs."),
    ("React", "Experience with Go, React and REST APIs."),
    ("REST", "Experience with Go, React and REST APIs."),
    ("Go", "Python/Go/Java"),
    ("Go", "Go/React stack"),
    ("React", "Go/React stack"),
    ("Go", "Services written in Go."),
    ("Go", "We write Golang services"),
    ("go", "we write golang"),
    ("Go", "- Go, Python, SQL"),
    ("Go", "Our stack:\n• Go services"),
    ("Go", "Tech stack: Go and Postgres"),
    ("go", r"\textbf{Languages}{: Python, Go} \\"),
    ("react", r"\textbf{Frontend}{: React} \\"),
    ("REST", "REST is how our services talk"),
    ("React", "React Native"),
    ("React", "(e.g. React or Angular)"),
    ("React", "**React** experience"),
    ("Swift", "Swift, Kotlin"),
    ("Swift", "We build the iOS app in Swift"),
    ("Spring", "Spring Boot"),
    ("Spring", "Java, Spring, and Hibernate"),
    ("spring", "| Frameworks | Spring | coursework |"),
    ("Spark", "Experience with Apache Spark"),
    ("Rust", "Rust developer wanted"),
    ("Rails", "Ruby on Rails"),
    ("REST APIs", "we design rest\nAPIs"),  # a longer term: any case, any whitespace
])
def test_the_tool_counts(term, text):
    assert names_term(text, term)


@pytest.mark.parametrize("term, text", [
    ("Go", "Go above and beyond."),
    ("Go", "We move fast.\nGo the extra mile"),
    ("Go", "• Go above and beyond"),
    ("Go", "**Bias for action**: Go above and beyond"),
    ("Go", "You are ready to Go to any length"),
    ("Go", "Join our Go-to-market team"),
    ("Go", "where ideas go to grow"),
    ("React", "React quickly to change."),
    ("React", "Ownership: React quickly to change."),
    ("REST", "the rest of the team"),
    ("Swift", "swift response"),
    ("Swift", "Swift action is valued"),
    ("Spring", "Spring 2027 start"),
    ("spring", "Start date: Spring 2027"),
    ("Spring", "for Spring of 2027"),
    ("Spring", "our Spring '27 class"),
    ("Spring", "the 2027 Spring cohort"),
    ("Spring", "during the Spring semester"),
    ("Spring", "in your Spring quarter"),
    ("Spring", "over Spring break"),
    ("Spring", "the Spring/Summer cohort"),
    ("Spring", "a Fall or Spring internship"),
    ("Spring", "available Summer and Spring"),
    ("Spark", "a spark for learning"),
    ("Spark", "Spark joy in our users"),
    ("Rust", "Rust never sleeps"),
    ("Rust", "no rust on these skills"),
    ("Rails", "Rails to success is our motto"),
    ("Rails", "safety rails for agents"),
])
def test_the_everyday_word_does_not_count(term, text):
    assert not names_term(text, term)


def test_terms_in_skips_everyday_words():
    assert terms_in(ENGLISH, ["Go", "React", "REST", "Python"]) == {"python"}


def test_choose_gives_no_points_for_everyday_words():
    _, scores = choose("Member of Staff", ENGLISH)
    assert scores["swe_backend"] == 1  # python only
    assert scores["swe_fullstack"] == 0


def test_reorder_skills_leaves_go_and_react_where_they_were(base_tex):
    tex, moved = reorder_skills(base_tex, _norm(ENGLISH))
    assert moved == ["Python"] and tex == base_tex


def test_reorder_coursework_still_moves_a_matching_course_to_the_front(base_tex):
    out = reorder_coursework(base_tex, _norm("We value Problem\n   Solving."))
    assert r"\textbf{Coursework:} Algorithms, Data Structures, Database Systems, Computer Security}" in out


def test_fast_tailor_writes_no_false_terms(cfg):
    job = Job(id="abc", company="Examplecorp", role="Software Engineer", folder=cfg.resumes_dir / "Examplecorp")
    job.folder.mkdir()
    (job.folder / "posting.md").write_text(
        f"{ENGLISH}\nBring a spark for learning and a swift response.\nStart date: Spring 2027.\n", encoding="utf-8")
    assert load_project(cfg).bank  # the vocabulary comes from the fixture bank

    res = fast_tailor(cfg, job, lambda *a: SimpleNamespace(ok=True))

    assert json.loads((job.folder / "keywords.json").read_text(encoding="utf-8")) == ["python"]
    notes = (job.folder / "notes.md").read_text(encoding="utf-8")
    assert "this resume shows (1): python\n" in notes
    assert "doesn't show (0): none\n" in notes
    assert "never added): none found\n" in notes
    assert "Skills moved to the front of their lines: Python\n" in notes
    assert res["gaps"] == []


def test_skillgaps_does_not_list_the_season(cfg, capsys):
    for i in range(5):
        folder = cfg.resumes_dir / f"Company{i}"
        folder.mkdir()
        (folder / "posting.md").write_text("Start date: Spring 2027.\nExperience with Kafka.\n", encoding="utf-8")

    agent.main(["skillgaps"])

    out = capsys.readouterr().out
    assert "kafka" in out
    assert "spring" not in out
