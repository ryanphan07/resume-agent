"""Questions in other words, and answers typed on a form that the board offers to keep."""
from __future__ import annotations

import json

import pytest

from resume_tools import autofill, board, typed
from resume_tools.autofill import value_for, for_job, profile
from resume_tools.cli import saved_answers
from resume_tools.store import Job

LINES = """# Invented answers
- Name: Jordan Rivera (first: Jordan, last: Rivera)
- Email: jordan@example.org
- Phone: (555) 010-4477
- Location / city: Testville, CA (United States)
- Previously worked at this company: No
- Veteran status: I am not a protected veteran
- Open to in-office or hybrid work: Yes, open to in-office, hybrid, or remote (saved 2026-11-02)
- Years of professional experience: Less than 1 year (software engineering internship)
- Willing to relocate: Yes
- Do you have 4+ years of Java experience?: No
"""


@pytest.fixture
def his(cfg):
    (cfg.data_dir / "application_answers.md").write_text(LINES, encoding="utf-8")
    return cfg


def job(cfg, location="San Francisco, CA", company="Acme"):
    j = Job(id="a1", company=company, role="Engineer", folder=cfg.resumes_dir / "Acme", url="https://boards.greenhouse.io/acme/jobs/1111111",
            location=location)
    j.save()
    return j


def ask(cfg, q, **kw):
    a = saved_answers(cfg)
    return value_for(q, for_job(profile(cfg, a), job(cfg, **kw)), a, True)


@pytest.mark.parametrize("q,want", [
    ("Which state do you live in?", "California"),
    ("Which U.S. State or Canadian Province do you reside in?", "California"),
    ("State of residence", "California"),
    ("Are you a former Acme employee?", "No"),
    ("Are you currently an Acme employee?", "No"),
    ("Are you a current or former employee of Acme?", "No"),
    ("Do you have 6+ years of experience?", "No"),
    ("Do you have at least six years of professional software engineering experience?", "No"),
    ("Do you have 5 or more years of industry experience?", "No"),
    ("Do you have at least four years of Java experience?", "No"),
    ("Is your degree in Computer Science or a related field?", "Yes"),
    ("Are you currently pursuing a Bachelor's degree in Computer Science?", "Yes"),
    ("Are you willing to work in the office 5 days per week?", "Yes"),
    ("Are you able to work onsite five days a week?", "Yes"),
    ("Are you willing to work onsite at least 3 days a week?", "Yes"),
    ("Are you able to work in the office 3+ days per week?", "Yes"),
    ("Are you comfortable with working onsite at our San Francisco HQ 5 days a week?", "Yes"),
    ("This is not a question about the office", ""),
    ("Are you currently, or have you previously, worked at Acme?", "No"),
    ("Please select your current state of residence. Select \"Not in the US\" if you reside abroad.", "California"),
])
def test_a_reworded_question_gets_the_saved_fact(his, q, want):
    assert ask(his, q) == want


@pytest.mark.parametrize("q", [
    "Which state is your legal residence for tax purposes?", "Which state do you plan to work from?", "Which state were you born in?",
    "Which state do you currently live in, and will you relocate to Texas?",
    "Are you a former government employee?", "Are you a former Globex employee?", "Do you know a current Acme employee?",
    "Have you ever managed an Acme employee?",
    "Do you have 2+ years of experience?", "Do you have 3+ years of Python experience?", "Do you have less than 6 years of experience?",
    "Do you have 5+ years of experience living abroad?", "How many years of experience do you have?",
    "Is your degree in Electrical Engineering?", "Is your degree in Computer Science complete?", "Is your PhD in Computer Science?",
    "Are you pursuing a Master's degree in Computer Science?", "Is your degree in Computer Science from a US university?",
    "Are you unable to work onsite five days a week?", "Are you willing to work onsite in New York 5 days a week?",
    "Are you willing to work onsite on weekends?", "Are you willing to work onsite 6 days a week?",
    "Are you willing to work onsite 7 days a week?", "Are you able to work in the office six days per week?",
    "Are you willing to work onsite 5-6 days a week?", "Are you willing to work onsite at least 6 days a week?",
    "Are you willing to work onsite at our San Diego office?",
    "Are you willing to work onsite 5+ days a week?", "Are you willing to work onsite at least 5 days a week?",
    "Are you willing to work onsite 5 or more days a week?", "Are you willing to work onsite a minimum of five days a week?",
    "Are you willing to work onsite 5 + days a week?", "Are you willing to work onsite 5 days+ a week?",
    "Have you previously interviewed at Acme?", "Are you currently, or have you previously, worked at Globex?", "Would you not be willing to work onsite?",
    "Are you open to relocation?",
])
def test_a_question_that_asks_something_else_is_left(his, q):
    assert ask(his, q) == ""


@pytest.mark.parametrize("location", ["New York, NY", "San Francisco, CA; New York, NY", "Toronto, CA", "Remote", ""])
def test_office_days_are_only_answered_for_california(his, location):
    assert ask(his, "Are you willing to work in the office 5 days per week?", location=location) == ""


def test_the_state_as_a_code(his):
    f = lambda opts: [{"id": "f", "label": "Which state do you live in?", "type": "select", "options": opts, "required": True}]
    got = lambda opts: autofill.build_plan(his, job(his), f(opts), None, None)["fills"]
    assert got(["AZ", "CA", "CO"]) == [{"id": "f", "option": "CA"}]
    assert got(["Arizona", "California"]) == [{"id": "f", "option": "California"}]
    assert got(["Texas", "Ohio"]) == []


# ------------------------------------------------------------------------------------------------ what he typed
def item(label, value, kind="text", options=(), sections=()):
    return {"label": label, "value": value, "type": kind, "options": list(options), "sections": list(sections)}


def offered(cfg, *items):
    j = job(cfg)
    typed.keep(cfg, j, [c for x in items if (c := typed.clean(x))])
    return {o["q"]: o["a"] for o in typed.offers(cfg)}


def test_what_he_typed_is_offered_once_and_saved_only_by_his_click(his):
    b = board.Board(his)
    got = offered(his, item("Favorite editor of yours?", "Vim"), item("Can you lift 20 pounds?", "Yes", "select", ["Select", "Yes", "No"]))
    assert got == {"Favorite editor of yours?": "Vim", "Can you lift 20 pounds?": "Yes"}
    assert offered(his, item("Favorite editor of yours?", "Emacs"))["Favorite editor of yours?"] == "Emacs", "the latest counts"
    assert "editor" not in (his.data_dir / "application_answers.md").read_text(encoding="utf-8")
    with pytest.raises(board.Refuse):
        b.act_keep_typed({"q": "Can you lift 20 pounds?", "a": "Maybe"})
    b.act_keep_typed({"q": "Can you lift 20 pounds?", "a": "Yes"})
    b.act_drop_typed({"q": "Favorite editor of yours?"})
    assert typed.offers(his) == [] and ask(his, "Can you lift 20 pounds?") == "Yes" and ask(his, "Favorite editor of yours?") == ""
    assert offered(his, item("Can you lift 20 pounds?", "Yes", "select", ["Select", "Yes", "No"])) == {}, "saved already"


@pytest.mark.parametrize("x", [
    item("Social Security Number", "000-00-0000"), item("What is your date of birth?", "01/01/2000"), item("Your signature", "Jordan Rivera"),
    item("Passport number of applicant", "X1"), item("Bank account number", "1"), item("Today's Date", "01/01/2027"),
    item("Driver's license number", "X1"), item("Enter the verification code", "123456"),
    item("Do you agree to arbitration?", "Yes", "select", ["Yes", "No"]), item("I certify that this is true", "Yes", "select", ["Yes", "No"]),
    item("Why do you want to work here?", "Because", "textarea"), item("Describe a project you are proud of in detail", "I built a thing"),
    item("Job title held there", "Intern", sections=["Work Experience 1"]), item("Course of study there", "Math", sections=["Education"]),
    item("Email", "other@example.org"), item("Phone number", "555"), item("Notes", "one word question"), item("", "no question"),
    item("Favorite long thing of yours?", "x" * 300), item("Your photo of choice", "a.png", "file"),
    item("Pick your favorite colors", "Red; Blue", "checkboxes", ["Red", "Blue"]),
])
def test_what_is_never_offered(his, x):
    assert offered(his, x) == {}


@pytest.mark.parametrize("label,name", [("Name", "signature"), ("Type it here to finish", "eeo[disabilitySignature]")])
def test_a_signature_box_is_known_by_its_own_name(label, name):
    assert typed.clean({**item(label, "Jordan Rivera"), "name": name}) is None
    assert typed.clean({**item(label, "Jordan Rivera"), "name": "cards[field0]"}), "only the name rules it out"


@pytest.mark.parametrize("bad", [None, 3, "x", [], {"label": None, "value": {}}, {"label": ["a"], "value": "b", "options": "no"}])
def test_odd_items_do_no_harm(his, bad):
    c = typed.clean(bad)
    assert c is None or typed.offer(his, job(his), c) is None
    (his.jobs_dir / "typed_answers.json").write_text("{broken", encoding="utf-8")
    assert typed.offers(his) == []


def test_changing_a_line_that_other_forms_use_says_so_first(his):
    opts = ["I am a veteran", "I am not a veteran"]
    typed.keep(his, job(his), [typed.clean(item("Veteran status", "I am not a veteran", "select", opts))])
    assert typed.offers(his)[0]["was"] == "I am not a protected veteran"
    with pytest.raises(board.Refuse, match="already saved"):
        board.Board(his).act_answer({"q": "Veteran status", "a": "I am not a veteran"})
    assert "I am not a protected veteran" in (his.data_dir / "application_answers.md").read_text(encoding="utf-8")


def test_try_a_question(his):
    b = board.Board(his)
    assert "California" in b.act_try_answer({"q": "Which state do you live in?"})
    assert "Nothing saved" in b.act_try_answer({"q": "What is your favorite color?"})


def test_the_offer_comes_with_the_recorded_application(his, monkeypatch):
    j = job(his)
    monkeypatch.setattr(autofill.STATE, "typed", {"a1": {"Favorite editor of yours?": typed.clean(item("Favorite editor of yours?", "Vim"))}})
    monkeypatch.setattr(autofill.STATE, "given", {"a1": {"Email": "jordan@example.org"}})
    from resume_tools import cli
    monkeypatch.setattr(cli, "record_applied", lambda *a, **k: None)
    b = board.Board(his)
    monkeypatch.setattr(b, "in_background", lambda f: None)
    b.write_down("a1", "autofill")
    assert json.loads((j.folder / "sent_answers.json").read_text(encoding="utf-8")) == {
        "Email": "jordan@example.org", "Favorite editor of yours?": "Vim"}
    assert [o["a"] for o in typed.offers(his)] == ["Vim"] and not autofill.STATE.typed
    assert any("Keep 1 answer" in t["what"] for t in b.state()["todo"])


@pytest.mark.parametrize("at", [75, 350])
def test_a_pick_far_down_a_long_list_can_be_saved(his, at):
    names = [f"Place {i}" for i in range(400)]
    q = "Favorite place of yours?"
    assert offered(his, item(q, names[at], "select", names)) == {q: names[at]}
    board.Board(his).act_keep_typed({"q": q, "a": names[at]})
    assert ask(his, q) == names[at]


# ------------------------------------------------------------------------------------------------ saved lines that disagree
HEARD = ["How did you hear about us: Online job board", "How did you first hear about this role?: LinkedIn"]


def heard(cfg, kind, opts, lines=HEARD):
    (cfg.data_dir / "application_answers.md").write_text(LINES + "".join(f"- {x}\n" for x in lines), encoding="utf-8")
    f = [{"id": "f", "label": "How did you learn about Acme?", "type": kind, "options": opts, "required": True}]
    return [x.get("option") or x.get("type_text") or x.get("value") for x in autofill.build_plan(cfg, job(cfg), f, None, None)["fills"]]


@pytest.mark.parametrize("opts,want", [
    (["Glassdoor", "LinkedIn", "Other"], ["LinkedIn"]),
    (["Online job board", "Friend"], ["Online job board"]),
    (["Website", "Job Site (Indeed, Zip, LinkedIn)", "Friend"], ["Job Site (Indeed, Zip, LinkedIn)"]),
    (["Job posting on LinkedIn or Indeed", "LinkedIn post", "Other"], []),
    (["Event", "LinkedIn (not a job posting)"], []),
    (["Job posting on LinkedIn, Indeed, or a job board", "LinkedIn post or content (not a job posting)"],
     ["Job posting on LinkedIn, Indeed, or a job board"]),
    (["Career fair", "Friend"], []),
])
def test_one_form_s_answer_to_how_he_heard_does_not_empty_the_others(his, opts, want):
    assert heard(his, "select", opts) == want


def test_how_he_heard_as_text_is_the_line_saved_last(his):
    assert heard(his, "text", []) == ["LinkedIn"] and heard(his, "text", [], HEARD[::-1]) == ["Online job board"]


@pytest.mark.parametrize("note", ["leave blank", "ask me"])
@pytest.mark.parametrize("wording", ["How did you learn about Acme?", "How did you hear about us?"])
@pytest.mark.parametrize("kind", ["select", "radio", "text"])
def test_a_note_not_to_answer_how_he_heard_beats_the_older_lines(his, note, wording, kind):
    assert heard(his, kind, ["Online job board", "LinkedIn", "Other"], [*HEARD, f"{wording}: {note}"]) == []


def test_relocation_lines_that_disagree_still_answer_nothing(his):
    (his.data_dir / "application_answers.md").write_text(
        LINES + "- Are you open to relocation?: No\n", encoding="utf-8")
    assert autofill._topic_answer("relocate", saved_answers(his)) == ""


SPONSOR = "Do you now or will you in the future require sponsorship to work in the United States? (e.g. H1-B, H1B1, TN, E3, CPT, OPT/STEM OPT, H4, J2, or other visa type)"


def test_sponsorship_with_visa_names_and_a_line_of_his_own(his):
    (his.data_dir / "application_answers.md").write_text(LINES + """- Authorized to work in the US: Yes
- Sponsorship required: No
- If offered employment by Globex, would you be legally eligible to begin immediately?: Yes
""", encoding="utf-8")
    assert ask(his, SPONSOR) == "No"
    assert ask(his, SPONSOR.replace("the United States", "Canada")) == ""
    assert ask(his, SPONSOR.replace("or other visa type", "or any other visa in Canada")) == ""
    assert ask(his, "Do you require sponsorship to work in any other country?") == ""
    own = "If offered employment by Globex, would you be legally eligible to begin immediately?"
    assert ask(his, own) == "Yes" and ask(his, own, location="Toronto, CA") == ""
