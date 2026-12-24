"""The writer's one retry: it asks only for what failed, and what already passed survives whatever it returns.
Claude is stubbed with one reply per call."""

from __future__ import annotations

import pytest

from resume_tools import oneshot, writer
from test_autofill_plan import make_job

QUESTIONS = ["Why do you want to work at Examplecorp?", "Describe a system you built."]
GOOD = "Examplecorp builds tools I would like to help build."
BAD = "I used Kafka at scale."
FIXED = "I built a small service and tested it."
LETTER = "Examplecorp builds useful tools, and I would like to help build them."
LIMIT = "You've hit your session limit · resets 3:45pm"


def answer(n: int, text: str) -> str:
    return f"=== ANSWER {n} ===\n{text}\n"


def cover(text: str) -> str:
    return f"=== COVER LETTER ===\n{text}\n"


FIRST = answer(1, GOOD) + answer(2, BAD)


def stub_claude(monkeypatch, *replies: str) -> list[tuple]:
    """One reply per call; returns the arguments _task got for each."""
    asked, left = [], list(replies)
    monkeypatch.setattr(writer, "_task", lambda *a: asked.append(a) or "task")
    monkeypatch.setattr(writer, "_call", lambda *a, **k: left.pop(0))
    return asked


@pytest.fixture
def job(cfg):
    return make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")


def run(cfg, job, questions=QUESTIONS, want_cover=False) -> dict:
    return writer.write(cfg, "claude", job, questions, want_cover, {}, log=lambda *_: None)


def test_retry_asks_only_for_the_failed_answer_under_its_number(cfg, job, monkeypatch):
    # The retry also repeats answer 1, differently: it wasn't asked for, so it is ignored.
    asked = stub_claude(monkeypatch, FIRST, answer(1, "Something else.") + answer(2, FIXED))
    r = run(cfg, job)
    assert [a for _, a in r["answers"]] == [GOOD, FIXED]
    assert r["problems"] == [] and r["failed"] == {}
    assert len(asked) == 2
    assert asked[1][1] == QUESTIONS and asked[1][4] == [2]
    assert "answer 2" in asked[1][3] and "answer 1" not in asked[1][3]


def test_at_most_two_calls_when_the_retry_fails_too(cfg, job, monkeypatch):
    asked = stub_claude(monkeypatch, FIRST, answer(2, "I used AWS daily."), answer(2, FIXED))
    r = run(cfg, job)
    assert len(asked) == 2
    assert [a for _, a in r["answers"]] == [GOOD, "I used AWS daily."]
    assert list(r["failed"]) == [QUESTIONS[1]] and "AWS" in r["failed"][QUESTIONS[1]]


@pytest.mark.parametrize("retry", ["", "  \n", "[timed out]", oneshot._reply("API Error: 500", True),
                                   oneshot._reply(answer(2, FIXED), True)])
def test_a_retry_with_no_usable_reply_keeps_the_first_attempt(cfg, job, monkeypatch, retry):
    stub_claude(monkeypatch, FIRST + cover(LETTER), retry)
    r = run(cfg, job, want_cover=True)
    assert [a for _, a in r["answers"]] == [GOOD, BAD]
    assert r["cover"] == LETTER and not r["limit"]
    assert list(r["failed"]) == [QUESTIONS[1]] and "Kafka" in r["failed"][QUESTIONS[1]]
    assert all(p.startswith("answer 2: ") for p in r["problems"])


def test_a_limit_on_the_retry_saves_what_passed(cfg, job, monkeypatch):
    stub_claude(monkeypatch, FIRST + cover(LETTER), LIMIT)
    r = run(cfg, job, want_cover=True)
    assert r["limit"] and "resets 3:45pm" in r["problems"][0]
    assert [a for _, a in r["answers"]] == [GOOD, ""]
    assert GOOD in writer.drafted(job) and "Kafka" not in writer.drafted(job)
    assert (job.folder / "cover_letter_draft.txt").read_text(encoding="utf-8") == LETTER + "\n"


def test_a_limit_on_the_retry_saves_no_failed_letter(cfg, job, monkeypatch):
    stub_claude(monkeypatch, answer(1, GOOD) + cover(BAD), LIMIT)
    r = run(cfg, job, QUESTIONS[:1], want_cover=True)
    assert r["limit"] and r["cover"] == ""
    assert GOOD in writer.drafted(job)
    assert not (job.folder / "cover_letter_draft.txt").exists()


def test_a_limit_on_the_first_attempt_saves_nothing(cfg, job, monkeypatch):
    asked = stub_claude(monkeypatch, LIMIT)
    r = run(cfg, job, want_cover=True)
    assert r == {"answers": [], "cover": "", "problems": [r["problems"][0]], "limit": True}
    assert len(asked) == 1 and writer.drafted(job) == ""
    assert not (job.folder / "cover_letter_draft.txt").exists()


def test_the_letter_is_asked_again_only_if_it_failed(cfg, job, monkeypatch):
    asked = stub_claude(monkeypatch, FIRST + cover(LETTER), answer(2, FIXED) + cover("Another letter."))
    assert run(cfg, job, want_cover=True)["cover"] == LETTER
    assert asked[1][2] is False

    asked = stub_claude(monkeypatch, answer(1, GOOD) + answer(2, FIXED) + cover(BAD), cover(LETTER))
    r = run(cfg, job, want_cover=True)
    assert asked[1][2] is True and asked[1][4] == []
    assert r["cover"] == LETTER and [a for _, a in r["answers"]] == [GOOD, FIXED] and r["problems"] == []


def test_the_task_keeps_each_questions_number(cfg, job, monkeypatch):
    monkeypatch.setattr(writer, "_resume_text", lambda _: "resume")
    everything = writer._task(job, QUESTIONS, False)
    assert f"1. {QUESTIONS[0]}" in everything and f"2. {QUESTIONS[1]}" in everything
    second = writer._task(job, QUESTIONS, False, "- answer 2: empty", [2])
    assert f"2. {QUESTIONS[1]}" in second and QUESTIONS[0] not in second
    assert "=== QUESTIONS === none" in writer._task(job, QUESTIONS, True, "- cover letter: empty", [])


@pytest.mark.parametrize("question, expected", [
    ("Why us? (max 150 words)", ("words", 150)),
    ("Why us? 150 words or less.", ("words", 150)),
    ("Answer in 200 words or fewer.", ("words", 200)),
    ("Tell us more, up to 500 characters.", ("characters", 500)),
    ("Tell us more (500 character limit)", ("characters", 500)),
    ("Describe a project in 100-150 words.", ("words", 150)),
    ("Why us? Maximum of 1,000 characters", ("characters", 1000)),
    ("Why us? Word limit: 250", ("words", 250)),
    ("Why us? (200 words max)", ("words", 200)),
    ("Describe a 500 word essay you wrote.", None),
    ("How did you cut a page from 900 to 500 characters?", None),
    ("Why us? Answer in 2-3 sentences.", None),
    ("Why us?", None),
])
def test_length_limit(question, expected):
    assert writer.length_limit(question) == expected


def test_an_answer_over_the_limit_reports_both_numbers(corpus):
    words = writer.check_answer("word " * 540, corpus, [], question="Why us? (max 150 words)")
    assert words == ["540 words; the question's limit is 150"]
    chars = writer.check_answer("a" * 501, corpus, [], question="Why us? (500 character limit)")
    assert chars == ["501 characters; the question's limit is 500"]
    assert writer.check_answer("word " * 150, corpus, [], question="Why us? (max 150 words)") == []


def test_gpa_is_reported_unless_the_question_asks(corpus):
    text = "My GPA shows that I work hard."
    assert writer.check_answer(text, corpus, []) == ["mentions GPA"]
    assert writer.check_answer(text, corpus, [], question="What does your GPA say about you?") == []


def test_write_applies_the_question_limit_and_checks_the_letter_for_gpa(cfg, job, monkeypatch):
    stub_claude(monkeypatch, answer(1, GOOD) + cover("Examplecorp would like my GPA."), "")
    r = run(cfg, job, ["Why us? (max 3 words)"], want_cover=True)
    assert any(p.startswith("answer 1: ") and "limit is 3" in p for p in r["problems"])
    assert "cover letter: mentions GPA" in r["problems"]
