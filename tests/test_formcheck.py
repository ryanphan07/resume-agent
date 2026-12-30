"""formcheck: which required questions of a prepared job's form can't be answered yet. Every posting here is invented,
in the shape of the real Greenhouse and Lever answers, and the test client refuses any other host."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from resume_tools import autofill, formcheck
from resume_tools import cli as agent
from resume_tools.cli import open_job, save_answer, saved_answers
from resume_tools.store import Store

GH_URL = "https://job-boards.greenhouse.io/examplecorp/jobs/1111111"
LEVER_ID = "00000000-1111-2222-3333-444444444444"
LEVER_URL = f"https://jobs.lever.co/samplesoft/{LEVER_ID}"
WHY = "Why do you want to work at Examplecorp?"
CLIP = "Which paperclip color do you like best?"
TOOLS = "Which of these tools have you used?"
AUTH = "Are you legally authorized to work in the United States?"


def _q(label, kind, required=True, values=(), name="question_1"):
    return {"label": label, "required": required,
            "fields": [{"name": name, "type": kind, "values": [{"label": v, "value": i} for i, v in enumerate(values)]}]}


def greenhouse(**more) -> dict:
    d = {"id": 1111111, "title": "Software Engineer", "education": "education_optional",
         "questions": [
             _q("First Name", "input_text"),
             _q("Email", "input_text"),
             {"label": "Resume/CV", "required": True,
              "fields": [{"name": "resume", "type": "input_file", "values": []},
                         {"name": "resume_text", "type": "textarea", "values": []}]},
             _q("Cover Letter", "input_file", required=False),
             _q(CLIP, "multi_value_single_select", values=["Red", "Blue"]),
             _q(TOOLS, "multi_value_multi_select", values=["Hammer", "Saw"]),
             _q("Privacy Notice", "multi_value_multi_select", values=["I acknowledge the privacy notice"]),
             _q(WHY, "textarea"),
             _q(AUTH, "multi_value_single_select", values=["Yes", "No"]),
             _q("Tracking code", "input_hidden"),
         ],
         "location_questions": [_q("Location", "input_text"), _q("Latitude", "input_hidden")],
         "demographic_questions": {"questions": [
             {"label": "Gender (optional)", "required": False, "type": "multi_value_single_select",
              "answer_options": [{"id": 1, "label": "Woman"}, {"id": 2, "label": "Man"}]}]},
         "compliance": [{"type": "eeoc", "questions": [
             _q("VeteranStatus", "multi_value_single_select", required=False, values=["I am not a protected veteran"])]}]}
    d.update(more)
    return d


def _card(label: str, field: str) -> str:
    return (f'<li class="application-question"><label><div class="application-label">{label}'
            f'<span class="required">✱</span></div><div class="application-field">{field}</div></label></li>')


def _choices(label: str, kind: str, name: str, options) -> str:
    items = "".join(f'<li><label><input type="{kind}" name="{name}" value="{o}">'
                    f'<span class="application-answer-alternative">{o}</span></label></li>' for o in options)
    return (f'<li class="application-question"><div class="application-label"><div class="text">{label}'
            f'<span class="required">✱</span></div></div><div class="application-field required-field">'
            f"<ul>{items}</ul></div></li>")


LEVER_PAGE = "<html><body><form id='application-form' method='post'><ul>" + "".join([
    '<input type="hidden" name="accountId" value="x">',
    _card("Resume/CV", '<input type="file" name="resume" id="resume-upload-input"><span>ATTACH</span>'),
    _card("Full name", '<input type="text" name="name" required>'),
    _card("Email", '<input type="email" name="email" required>'),
    _card("How did you hear about this job?",
          '<select name="cards[a][field0]" required><option value="">Select...</option><option>Job board</option>'
          "<option>A friend</option></select>"),
    _choices("Will you now or in the future require sponsorship?", "radio", "cards[a][field1]", ["Yes", "No"]),
    _choices("Language skills (check all that apply)", "checkbox", "cards[a][field2]", ["English", "French"]),
    _card(WHY, '<textarea name="cards[a][field3]" required></textarea>'),
    _card(CLIP, '<select name="cards[a][field4]" required><option value="">Select...</option><option>Red</option>'
                "<option>Blue</option></select>"),
    '<li class="application-question"><label><input type="checkbox" name="consent[marketing]">'
    "<span>Contact me about future job opportunities. I consent.</span></label></li>",
    '<li class="application-question"><label><div class="application-label">Name</div><div class="application-field">'
    '<input type="text" name="eeo[disabilitySignature]"></div></label></li>',
    '<div style="display: none"><input type="text" name="trap"></div>',
]) + "</ul><button type='submit'>Submit</button></form></body></html>"

GH_API = "https://boards-api.greenhouse.io/v1/boards/examplecorp/jobs/1111111"
ROUTES = {GH_API: greenhouse(), f"{LEVER_URL}/apply": LEVER_PAGE}


def reader(routes=None, seen=None, limit=formcheck.MAX_REQUESTS) -> formcheck.Reader:
    routes = ROUTES if routes is None else routes

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.host in formcheck.HOSTS, f"refused: {request.url}"
        if seen is not None:
            seen.append(str(request.url))
        for prefix, body in routes.items():
            if str(request.url).split("?")[0] == prefix:
                if isinstance(body, httpx.Response):
                    return body
                return httpx.Response(200, text=body) if isinstance(body, str) else httpx.Response(200, json=body)
        return httpx.Response(404)

    return formcheck.Reader(httpx.Client(transport=httpx.MockTransport(handler)), limit)


def add_answers(cfg, **lines) -> None:
    for question, answer in (lines or {}).items():
        save_answer(cfg, question.replace("_", " "), answer)


@pytest.fixture
def known(cfg):
    """The fixture answers plus an invented name, place and work authorization lines."""
    add_answers(cfg, Name="Pat Sample", Location="Springfield, CA", Sponsorship="No")
    save_answer(cfg, "How did you hear about us?", "Job board")
    return cfg


def prepare(cfg, jid: str, url: str, company: str, queued: bool = True):
    row = {"id": jid, "company": company, "role": "Software Engineer", "url": url,
           "location": "Testville, CA"}
    if queued:
        Store(cfg).add_to_queue(dict(row))
    job = open_job(Store(cfg), row)
    job.pdf.write_bytes(b"%PDF-1.4")
    job.mark("resume")
    job.save()
    return Store(cfg).find_job(jid)


def questions(items) -> list[str]:
    return [i["q"] for i in items]


# ------------------------------------------------------------------------------------------------ reading the forms
def test_greenhouse_answer_becomes_the_field_list():
    fields = formcheck.fields_of(GH_URL, reader=reader())
    by = {f["label"]: f for f in fields}
    assert by["First Name"] == {"id": "f0", "label": "First Name", "type": "text", "required": True}
    assert by["Resume/CV"]["type"] == "file" and by[WHY]["type"] == "textarea"
    assert by[CLIP]["type"] == "combobox" and by[CLIP]["options"] == ["Red", "Blue"]
    assert by[TOOLS]["type"] == "checkboxes"
    assert by["I acknowledge the privacy notice"]["type"] == "checkbox"  # one box: labelled with its own words
    assert by["Location (City)"]["required"] and by["School"]["type"] == "combobox" and not by["School"]["required"]
    assert by["Veteran Status"]["options"] == ["I am not a protected veteran"]
    assert "Tracking code" not in by and "Latitude" not in by
    assert len({f["id"] for f in fields}) == len(fields)


def test_lever_page_becomes_the_field_list():
    fields = formcheck.fields_of(LEVER_URL, reader=reader())
    by = {f["label"]: f for f in fields}
    assert by["Resume/CV"]["type"] == "file" and by["Full name"]["required"]
    heard = by["How did you hear about this job?"]
    assert heard["type"] == "select" and heard["options"] == ["Select...", "Job board", "A friend"]
    assert by["Will you now or in the future require sponsorship?"]["type"] == "radio"
    skills = by["Language skills (check all that apply)"]
    assert skills["type"] == "checkboxes" and skills["options"] == ["English", "French"] and skills["required"]
    assert by["Contact me about future job opportunities. I consent."]["type"] == "checkbox"
    assert by["Name"]["name"] == "eeo[disabilitySignature]"
    assert "trap" not in json.dumps(fields) and "accountId" not in json.dumps(fields)


@pytest.mark.parametrize("url", [
    "https://jobs.ashbyhq.com/examplecorp/" + LEVER_ID,
    "https://jobs.eu.lever.co/samplesoft/" + LEVER_ID,  # the userscript doesn't run there either
    "https://examplecorp.wd5.myworkdayjobs.com/careers/job/1",
    "https://careers.example.com/openings/17",
    "",
])
def test_a_site_that_cannot_be_read_is_named_and_not_asked(url):
    seen: list[str] = []
    with pytest.raises(formcheck.NotReadable, match=formcheck.NOT_READABLE):
        formcheck.fields_of(url, reader=reader(seen=seen))
    assert seen == []


@pytest.mark.parametrize("url, board", [
    ("https://boards.greenhouse.io/examplecorp/jobs/1111111", "examplecorp"),
    ("https://job-boards.eu.greenhouse.io/examplecorp/jobs/1111111?gh_src=x", "examplecorp"),
    ("https://boards.greenhouse.io/embed/job_app?for=examplecorp&token=1111111", "examplecorp"),
    ("https://www.example.com/careers?gh_jid=1111111", "exco"),  # the board list knows this company's board
    ("https://careers.examplecorp.com/job?gh_jid=1111111", "examplecorp"),  # else the domain's name
])
def test_greenhouse_addresses_go_to_the_public_job_board_api(url, board):
    seen: list[str] = []
    known = [("greenhouse", "exco", "Example Co")]
    company = "Example Co" if board == "exco" else "Unlisted"
    api = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/1111111"
    formcheck.fields_of(url, company, known, reader({api: greenhouse()}, seen))
    assert seen == [api + "?questions=true"]


def test_only_the_two_public_hosts_are_ever_asked():
    r = reader()
    for url in ("https://example.com/x", "http://jobs.lever.co/x", "https://jobs.lever.co.example.com/x"):
        with pytest.raises(formcheck.NotReadable):
            r.get(url)
    assert r.sent == 0
    seen: list[str] = []
    away = {f"{LEVER_URL}/apply": httpx.Response(302, headers={"Location": "https://example.com/apply"})}
    with pytest.raises(formcheck.NotReadable):
        formcheck.fields_of(LEVER_URL, reader=reader(away, seen))
    assert seen == [f"{LEVER_URL}/apply"]
    assert formcheck._client().follow_redirects is False


def test_requests_pause_and_stop_at_the_limit(monkeypatch):
    pauses: list[float] = []
    monkeypatch.setattr(formcheck, "_sleep", pauses.append)
    r = reader(limit=2)
    formcheck.fields_of(GH_URL, reader=r)
    formcheck.fields_of(LEVER_URL, reader=r)
    with pytest.raises(formcheck.Skipped, match="limit of 2"):
        formcheck.fields_of(GH_URL, reader=r)
    assert r.sent == 2 and pauses == [formcheck.PAUSE]
    assert formcheck.MAX_REQUESTS == 60


def test_told_to_slow_down_nothing_more_is_asked():
    r = reader({f"{LEVER_URL}/apply": httpx.Response(429)})
    for _ in range(2):
        with pytest.raises(formcheck.Skipped):
            formcheck.fields_of(LEVER_URL, reader=r)
    assert r.sent == 1


# ------------------------------------------------------------------------------------------------ what is open
def test_every_field_type_and_a_required_unknown_question(known):
    types = ("text", "textarea", "select", "radio", "buttons", "checkboxes", "combobox", "listbox")
    fields = [{"id": t, "label": f"What is your {t} zorblax?", "type": t, "required": True,
               **({"options": ["Aa", "Bb"]} if t in formcheck.CHOICES else {})} for t in types]
    fields += [{"id": "file", "label": "Resume/CV", "type": "file", "required": True},
               {"id": "box", "label": "I acknowledge the privacy notice", "type": "checkbox", "required": True},
               {"id": "mail", "label": "Email", "type": "text", "required": True},
               {"id": "free", "label": "Favorite zorblax number", "type": "text", "required": False}]
    res = formcheck.compare(known, None, fields)
    assert res["answered"] == 3 and res["required"] == len(types) + 3
    assert questions(res["open"]) == [f"What is your {t} zorblax?" for t in types]
    kinds = {i["type"]: i["kind"] for i in res["open"]}
    assert kinds.pop("textarea") == "written" and set(kinds.values()) == {"save"}
    assert res["optional"] == []


@pytest.mark.parametrize("typ", ["select", "radio", "buttons", "checkboxes", "combobox", "listbox"])
def test_a_saved_answer_that_is_none_of_the_choices_is_reported(cfg, typ):
    save_answer(cfg, CLIP, "Green")
    field = {"id": "f", "label": CLIP, "type": typ, "required": True, "options": ["Red", "Blue"]}
    [item] = formcheck.compare(cfg, None, [field])["open"]
    assert item["no_match"] and item["kind"] == "save"
    assert "none of the choices" in "\n".join(formcheck.report(
        [{"company": "Examplecorp", "role": "SWE", "result": {"open": [item], "optional": []}}]))
    save_answer(cfg, CLIP, "Blue")
    assert formcheck.compare(cfg, None, [field])["open"] == []


def test_an_answer_a_rule_owns_is_not_offered_as_a_new_line(cfg):
    save_answer(cfg, "Sponsorship", "No")
    field = {"id": "f", "label": "Will you require visa sponsorship to work in the United States?",
             "type": "radio", "required": True,
             "options": ["I will", "I will not"]}
    [item] = formcheck.compare(cfg, None, [field])["open"]
    assert item["kind"] == "manual" and item["no_match"] and item["his"]


def test_a_written_question_drafted_or_drafted_at_night_is_not_open(known):
    job = prepare(known, "j1", GH_URL, "Examplecorp")
    fields = [{"id": "f", "label": WHY, "type": "textarea", "required": True}]
    assert questions(formcheck.compare(known, job, fields)["open"]) == [WHY]
    (job.folder / "form_questions.md").write_text(f"- [required] {WHY} (long text)\n", encoding="utf-8")
    res = formcheck.compare(known, job, fields)
    assert res["open"] == [] and res["tonight"] == 1
    (job.folder / "notes.md").write_text(f"## Draft form answers\n### {WHY}\nBecause.\n", encoding="utf-8")
    res = formcheck.compare(known, job, fields)
    assert res["open"] == [] and res["drafted"] == 1 and res["answered"] == 1


def test_a_bare_box_is_judged_by_its_question_in_the_form_check(cfg):
    asked = ("Privacy Notice", "Mutual Arbitration Agreement")
    d = greenhouse(questions=[_q(a, "multi_value_multi_select", values=["Acknowledge"]) for a in asked],
                   location_questions=[], demographic_questions=None, compliance=[], education=None)
    lever = "<form id='application-form'><ul>" + "".join(
        f'<li class="application-question"><div class="application-label">{a}<span>✱</span></div><div class='
        f'"application-field"><label><input type="checkbox" name="c{i}" required><span>Acknowledge</span></label>'
        "</div></li>" for i, a in enumerate(asked)) + "</ul></form>"
    for fields in (formcheck.greenhouse_fields(d), formcheck.lever_fields(lever)):
        assert [f["q"] for f in fields] == list(asked)
        res = formcheck.compare(cfg, None, fields)
        assert res["answered"] == 1 and questions(res["open"]) == ["Mutual Arbitration Agreement"]


def test_signature_and_future_contact_boxes_are_left_to_ryan(known):
    job = prepare(known, "j1", LEVER_URL, "Samplesoft")
    fields = [{"id": "sig", "label": "Name", "type": "text", "required": True, "name": "eeo[disabilitySignature]"},
              {"id": "later", "label": "I consent to hear about future job opportunities", "type": "checkbox",
               "required": False},
              {"id": "stay", "label": "I agree to stay an additional two years", "type": "checkbox", "required": False}]
    plan = autofill.build_plan(known, job, fields, None, {})
    assert plan["fills"] == [] and plan["missing"] == ["sig"]


# ------------------------------------------------------------------------------------------------ prepared jobs
def test_prepared_jobs_are_checked_saved_and_grouped(known):
    gh = prepare(known, "j1", GH_URL, "Examplecorp")
    lever = prepare(known, "j2", LEVER_URL, "Samplesoft")
    seen: list[str] = []
    results = formcheck.run(known, reader=reader(seen=seen))
    assert [r["company"] for r in results] == ["Examplecorp", "Samplesoft"] and len(seen) == 2
    stored = json.loads((gh.folder / "form_check.json").read_text(encoding="utf-8"))
    assert stored["url"] == GH_URL and stored["form"] and questions(stored["open"]) == [CLIP, TOOLS, WHY, AUTH]
    assert questions(results[1]["result"]["open"]) == ["Language skills (check all that apply)", WHY, CLIP]

    first = formcheck.grouped(results)[0]
    assert first["jobs"] == 2  # the most frequent first
    report = formcheck.report(results)
    assert "Examplecorp | Software Engineer: 4 open" in report and "Samplesoft | Software Engineer: 3 open" in report
    assert f"- {CLIP}: " in report and f"- {AUTH}: " in report and f"- {WHY}: " not in report
    yours = report.index("Yours to decide (never guessed):")
    assert AUTH in report[yours + 1] and f"  2 job(s): {CLIP}  (choices: Red / Blue)" in report[:yours]
    assert not (known.data_dir / "application_answers.md").read_text(encoding="utf-8").count("paperclip")

    # One saved answer fixes the question for both forms, from the fields already read.
    assert formcheck.note(known, lever) == "3 questions to answer"
    save_answer(known, "Which paperclip color do you like best?", "Blue")
    assert formcheck.note(known, lever) == "2 questions to answer"
    again = formcheck.run(known, reader=reader(seen=seen))
    assert len(seen) == 2 and CLIP not in questions(again[0]["result"]["open"] + again[1]["result"]["open"])


def test_a_form_is_read_again_after_a_week(known):
    job = prepare(known, "j1", GH_URL, "Examplecorp")
    seen: list[str] = []
    formcheck.check(known, job, reader(seen=seen))
    path = job.folder / "form_check.json"
    old = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**old, "checked": "2000-01-01"}), encoding="utf-8")
    formcheck.check(known, job, reader(seen=seen))
    assert len(seen) == 2


def test_all_also_reads_queued_jobs_without_a_resume(known):
    prepare(known, "j1", GH_URL, "Examplecorp")
    Store(known).add_to_queue({"id": "j2", "company": "Samplesoft", "role": "SWE", "url": LEVER_URL})
    Store(known).add_to_queue({"id": "j3", "company": "Otherco", "role": "SWE",
                               "url": "https://jobs.ashbyhq.com/otherco/" + LEVER_ID})
    assert [r["company"] for r in formcheck.run(known, reader=reader())] == ["Examplecorp"]
    results = formcheck.run(known, True, reader())
    assert [r["company"] for r in results] == ["Examplecorp", "Samplesoft", "Otherco"]
    assert f"Otherco | SWE: {formcheck.NOT_READABLE}" in formcheck.report(results)
    assert not list(known.resumes_dir.glob("Samplesoft*"))  # a list row gets no folder


def test_answering_saves_what_he_types_and_skips_the_rest(known):
    prepare(known, "j1", GH_URL, "Examplecorp")
    results = formcheck.run(known, reader=reader())
    said: list[str] = []
    replies = iter(["Purple", "2",  # the paperclip: not a choice, then the second one by number
                    "",             # tools: skipped
                    "Yes"])
    n = formcheck.answer(results, lambda prompt: next(replies),
                         lambda q, a: save_answer(known, q, a), said.append)
    assert n == 2
    saved = dict(saved_answers(known))
    assert saved[CLIP] == "Blue" and saved[AUTH] == "Yes" and TOOLS not in saved
    assert any("[yours to decide]" in line for line in said)
    left = formcheck.run(known, reader=reader())[0]["result"]["open"]
    assert questions(left) == [TOOLS, WHY]


def test_answering_stops_quietly_when_the_input_ends(known):
    prepare(known, "j1", GH_URL, "Examplecorp")
    results = formcheck.run(known, reader=reader())

    def closed(prompt):
        raise EOFError

    assert formcheck.answer(results, closed, lambda q, a: pytest.fail("nothing to save"), lambda s: None) == 0


def test_the_command_status_kit_and_night_job_say_how_many(known, monkeypatch, capsys):
    job = prepare(known, "j1", GH_URL, "Examplecorp")
    monkeypatch.setattr(formcheck, "_client", lambda: reader().client)
    agent.main(["formcheck"])
    assert "Examplecorp | Software Engineer: 4 open" in capsys.readouterr().out
    agent.main(["status"])
    assert "Examplecorp | Software Engineer: 4 questions to answer" in capsys.readouterr().out
    kit = agent.write_kit(known, job, copied=False).read_text(encoding="utf-8")
    assert "## 4 questions to answer" in kit and f"- {CLIP}" in kit
    (job.folder / "form_check.json").unlink()
    agent._prep_forms(known)
    assert (job.folder / "form_check.json").exists()
    night = (known.jobs_dir / "overnight.md").read_text(encoding="utf-8")
    assert "1 prepared job(s) have form questions to answer" in night


def test_the_answer_flag_reads_the_terminal(known, monkeypatch, capsys):
    prepare(known, "j1", GH_URL, "Examplecorp")
    monkeypatch.setattr(formcheck, "_client", lambda: reader().client)
    replies = iter(["Red", "", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(replies))
    agent.main(["formcheck", "--answer"])
    assert "1 answer(s) saved" in capsys.readouterr().out
    assert dict(saved_answers(known))[CLIP] == "Red"


def test_a_failing_check_never_stops_the_night_job(cfg, monkeypatch, capsys):
    monkeypatch.setattr(formcheck, "run", lambda *a, **k: 1 / 0)
    agent._prep_forms(cfg)
    assert "Form check skipped" in capsys.readouterr().out


# ------------------------------------------------------------------------------------------------ rules found by the trial
ANSWERS = [("Name", "Pat Sample"), ("Phone", "(555) 010-4477"), ("Sponsorship needed", "No"),
           ("Authorized to work in the US", "Yes")]


def rule(label: str) -> str:
    return autofill.value_for(label, autofill.profile(None, ANSWERS), ANSWERS, True)


def test_an_sms_consent_question_never_gets_the_phone_number():
    assert rule("By selecting YES, I consent to receive SMS messages at the phone number provided above.") == "No"
    assert rule("Would you like to receive text messages on your phone?") == "No"
    assert rule("Phone") == "(555) 010-4477"


def test_a_graduation_date_or_a_subject_is_not_the_degree():
    assert rule("What is your expected graduation date for your highest level of education?") == "May 2027"
    assert rule("What is your degree subject or field of study?") == "Computer Science"
    assert rule("What is your highest level of education?") == "Bachelor's"


def test_post_graduate_work_experience_is_not_a_graduation_date():
    assert rule("Please specify how many years of post-graduate work experience you have:") == ""


def test_sponsorship_in_another_country_is_left_for_him():
    assert rule("Do you now or will you in the future require sponsorship to work in Korea?") == ""
    assert rule("Do you now or will you in the future require sponsorship to work in the US?") == "No"


@pytest.mark.parametrize("label", ["What is your current salary (please explain the breakdown)?",
                                   "Export control: list any countries of which you are a citizen."])
def test_a_pay_or_legal_text_box_is_never_written_for_him(cfg, monkeypatch, label):
    monkeypatch.setattr(agent, "write_for_job", lambda *a, **k: pytest.fail("sent to the writer"))
    job = prepare(cfg, "j1", GH_URL, "Examplecorp")
    field = {"id": "a", "label": label, "type": "textarea", "options": [], "required": True}
    plan = autofill.build_plan(cfg, job, [field], "claude", {}, log=lambda *_: None)
    assert plan["missing"] == ["a"] and not plan["fills"]
    item = formcheck.compare(cfg, job, [field])["open"][0]
    assert item["kind"] == "save" and item["his"]
    agent.save_answer(cfg, formcheck.answer_key(label), "My own words")
    plan = autofill.build_plan(cfg, job, [field], "claude", {}, log=lambda *_: None)
    assert plan["fills"] == [{"id": "a", "value": "My own words"}]


def test_the_night_writer_skips_an_export_control_box():
    from resume_tools.writer import essay_questions
    listed = "- [required] Export control: list any countries of which you are a citizen (long text)"
    assert essay_questions(listed) == []


# ------------------------------------------------------------------------------------------------ userscript
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_lever_label_is_the_question_without_the_dropdowns_options():
    source = (Path(autofill.__file__).parent / "data" / "autofill.user.js").read_text(encoding="utf-8")
    functions = [re.search(rf"  function {name}\(el\) \{{.*?\n  \}}\n", source, re.S).group(0)
                 for name in ("labelNodes", "rawLabelOf")]
    script = "".join(functions) + """
    const question = { innerText: 'Gender' };
    const wrapped = { innerText: 'Gender Select Female Male', querySelector: s => s === '.application-label' ? question : null };
    const plain = { innerText: 'Email', querySelector: () => null };
    console.log(JSON.stringify([rawLabelOf({ labels: [wrapped] }), rawLabelOf({ labels: [plain] })]));
    """
    res = subprocess.run([shutil.which("node"), "-"], input=script, capture_output=True, text=True, encoding="utf-8",
                         timeout=60)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == ["Gender", "Email"]


def test_topics_are_listed_once_and_a_graduation_list_names_the_nearest(cfg):
    add_answers(cfg, Name="Pat Sample", Location="Springfield, CA", Sponsorship="No")
    routes = {
        GH_API: greenhouse(questions=[
            _q("How did you hear about us?", "multi_value_single_select", values=["Job board", "A friend"]),
            _q("When do you graduate?", "multi_value_single_select", values=["December 2026", "June 2027"])]),
        f"{LEVER_URL}/apply": LEVER_PAGE.replace("How did you hear about this job?", "Where did you find this job?"),
    }
    prepare(cfg, "j1", GH_URL, "Examplecorp")
    prepare(cfg, "j2", LEVER_URL, "Samplesoft")
    results = formcheck.run(cfg, reader=reader(routes))
    report = formcheck.report(results)
    heard = [g for g in formcheck.grouped(results) if autofill.topic_of(g["q"]) == "heard"]
    assert len(heard) == 1 and heard[0]["jobs"] == 2 and heard[0]["options"] == ["Job board", "A friend"]
    assert 'no choice includes May 2027; the nearest was "June 2027"' in "\n".join(report)


def test_where_he_will_work_is_listed_once_and_not_as_a_written_question(cfg):
    add_answers(cfg, Name="Pat Sample", Location="Springfield, CA", Sponsorship="No")
    routes = {
        GH_API: greenhouse(questions=[_q("Where do you plan on working from?", "textarea"),
                                      _q("Are you located in the US?", "multi_value_single_select", values=["Yes", "No"])]),
        f"{LEVER_URL}/apply": LEVER_PAGE.replace("How did you hear about this job?", "Where will you be working from?"),
    }
    prepare(cfg, "j1", GH_URL, "Examplecorp")
    prepare(cfg, "j2", LEVER_URL, "Samplesoft")
    groups = formcheck.grouped(formcheck.run(cfg, reader=reader(routes)))
    work = [g for g in groups if autofill.topic_of(g["q"]) == "work_from"]
    assert len(work) == 1 and work[0]["jobs"] == 2 and work[0]["kind"] == "save"
    assert [g["kind"] for g in groups if autofill.topic_of(g["q"]) == "located_us"] == ["save"]
