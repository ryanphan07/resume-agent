"""Graduation choices, questions too long to be a line's key, ways of declining, and questions asked in many wordings.
Made-up applicant and questions."""

from __future__ import annotations

import pytest

from resume_tools import autofill
from resume_tools import cli as agent
from resume_tools.gradchoice import choose_graduation


@pytest.mark.parametrize("options,pick", [
    (["Fall 2026", "Spring 2027", "Fall 2027"], "Spring 2027"),
    (["January - April 2027", "May - August 2027"], "May - August 2027"),
    (["May 2027", "Spring 2027", "2027"], "May 2027"),  # the narrowest that holds it
    (["December 2026 - June 2027", "July 2027 - June 2028"], "December 2026 - June 2027"),
    (["December - May 2027", "June - November 2027"], "December - May 2027"),
    (["Class of 2026", "Class of 2027"], "Class of 2027"),
    (["Before 2027", "2027 or later"], "2027 or later"),
    (["Winter/Spring 2027", "Summer/Fall 2027"], "Winter/Spring 2027"),
    (["05/2027", "12/2027"], "05/2027"),
])
def test_the_choice_that_holds_may_2027_is_picked(options, pick):
    assert choose_graduation(options) == (pick, "")


@pytest.mark.parametrize("options,why", [
    (["December 2026", "June 2027"], 'the nearest was "June 2027"'),
    (["May 2026", "May 2028"], "no choice includes May 2027"),  # never another year
    (["Before May 2027", "After May 2027"], "no choice includes May 2027"),
    (["January - May 2027", "May - August 2027"], "more than one choice includes May 2027"),
])
def test_nothing_that_holds_it_leaves_the_question_open(options, why):
    pick, note = choose_graduation(options)
    assert pick is None and why in note


def test_choices_that_are_not_dates_say_nothing():
    assert choose_graduation(["Yes", "No", "I graduated 3 years ago"]) == (None, "")


def field(label: str, typ: str = "text", options=()):
    return {"id": "f", "label": label, "type": typ, "options": list(options), "required": True}


def fill(cfg, *args):
    plan = autofill.build_plan(cfg, None, [field(*args)], None, None)
    got = plan["fills"][0] if plan["fills"] else {}
    return got.get("value", got.get("option", got.get("type_text", got.get("check"))))


def answers(cfg, *lines: tuple[str, str]) -> None:
    body = "".join(f"- {k}: {v}\n" for k, v in lines)
    (cfg.data_dir / "application_answers.md").write_text("# Answers\n\n" + body, encoding="utf-8")


START = ("Our team builds paperclip sorting machines for offices around the world and we care a great deal about how "
         "people like to work together on them, so tell us: which shift would you pick if it were up to you")
LONG_Q = START + " this coming summer?"


def test_a_long_question_is_saved_and_found_again_when_its_last_word_changes(cfg):
    key = autofill.answer_key(LONG_Q)
    assert 3 <= len(key) <= 160 and key == autofill.answer_key(LONG_Q)
    answers(cfg)
    agent.save_answer(cfg, key, "Mornings")
    assert agent.saved_answers(cfg) == [(key, "Mornings")]
    assert fill(cfg, LONG_Q) == "Mornings"
    changed = START + " this coming autumn?"
    assert fill(cfg, changed) == "Mornings"
    assert agent.match_answer(changed, agent.saved_answers(cfg)) == "Mornings"
    assert fill(cfg, START.replace("shift", "desk") + " this coming summer?") is None


def test_two_saved_long_questions_that_both_fit_leave_it_open(cfg):
    saved = [(autofill.answer_key(f"{START} this coming {end}?"), v)
             for end, v in (("summer", "Mornings"), ("winter", "Evenings"))]
    answers(cfg, *saved)
    assert fill(cfg, f"{START} this coming summer?") == "Mornings"  # its own exact words
    assert fill(cfg, f"{START} this coming autumn?") is None


def test_a_long_legal_question_needs_its_exact_words(cfg):
    q = START + " and do you agree to the arbitration terms for this coming summer?"
    answers(cfg, (autofill.answer_key(q), "No"))
    assert fill(cfg, q) == "No"
    assert fill(cfg, q.replace("summer", "autumn")) is None


@pytest.mark.parametrize("theirs", [
    "I don't wish to answer", "I do not want to answer", "Prefer not to say", "I prefer not to answer",
    "Choose not to disclose", "Decline to answer",
])
def test_a_saved_decline_picks_the_forms_wording(cfg, theirs):
    answers(cfg, ("Gender", "Decline to self-identify"))
    assert fill(cfg, "Gender", "select", ["Man", "Woman", theirs]) == theirs


def test_two_ways_of_declining_in_one_list_are_not_guessed_between(cfg):
    answers(cfg, ("Gender", "Decline to self-identify"))
    assert fill(cfg, "Gender", "select", ["Man", "Prefer not to say", "I don't wish to answer"]) is None


def test_the_userscript_gets_the_same_list_of_wordings(cfg):
    script = autofill.userscript()
    assert "__DECLINE__" not in script
    assert all(w.replace("\\", "\\\\") in script for w in autofill.DECLINE_WORDINGS)


def test_how_did_you_hear_takes_only_a_saved_answer(cfg):
    answers(cfg)
    assert fill(cfg, "How did you hear about us?") is None
    answers(cfg, ("How did you hear about us?", "A friend"))
    assert fill(cfg, "Where did you find this position?") == "A friend"


def test_the_interview_language_saved_once_answers_other_wordings(cfg):
    answers(cfg, ("In which language can you interview?", "English"))
    assert fill(cfg, "What language would you like to use during your interview?") == "English"
    answers(cfg)
    assert fill(cfg, "In which language can you interview?") is None


@pytest.mark.parametrize("typ", ["select", "radio"])
def test_the_plan_picks_the_graduation_range_and_says_when_there_is_none(cfg, typ):
    answers(cfg)
    assert fill(cfg, "When do you graduate?", typ, ["Sept - Dec 2026", "May - Aug 2027"]) == "May - Aug 2027"
    plan = autofill.build_plan(cfg, None, [field("When do you graduate?", typ, ["May 2028", "June 2027"])], None, None)
    assert plan["fills"] == [] and plan["missing"] == ["f"]
    assert any('nearest was "June 2027"' in n for n in plan["notes"])
