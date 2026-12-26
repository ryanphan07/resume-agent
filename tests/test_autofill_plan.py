"""What autofill may put on a page: only this page's own job, and only drafted answers that passed their checks.
Claude is stubbed. The userscript's two marked rules are run with node when it is installed."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from resume_tools import autofill, cli, writer
from resume_tools.store import Job
from resume_tools.cli import open_job
from resume_tools.store import Store

USERSCRIPT = Path(autofill.__file__).parent / "data" / "autofill.user.js"
QUESTION = "Why do you want to work at Examplecorp?"
FIELDS = [{"id": "f1", "label": "Email", "type": "text", "required": True},
          {"id": "f2", "label": QUESTION, "type": "textarea", "required": True}]


def make_job(cfg, jid: str, url: str, company: str = "Examplecorp"):
    job = open_job(Store(cfg), {"id": jid, "company": company, "role": "Software Engineer", "url": url})
    job.pdf.write_bytes(b"%PDF-1.4")
    return job


def stub_claude(monkeypatch, text: str) -> None:
    monkeypatch.setattr(writer, "_task", lambda *a: "task")  # it reads the resume PDF, which needs LaTeX
    monkeypatch.setattr(writer, "_call", lambda *a, **k: text)


def test_form_with_an_undrafted_essay_is_filled(cfg, monkeypatch):
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    stub_claude(monkeypatch, "=== ANSWER 1 ===\nExamplecorp builds tools I would like to help build.\n")
    plan = autofill.build_plan(cfg, job, FIELDS, "claude", {})
    values = {f["id"]: f["value"] for f in plan["fills"]}
    assert values["f1"] == "planted.person@example.org"
    assert values["f2"].startswith("Examplecorp builds")
    assert plan["missing"] == []


def test_answer_with_an_invented_number_is_neither_filled_nor_saved(cfg, monkeypatch, capsys):
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    stub_claude(monkeypatch, "=== ANSWER 1 ===\nAt Examplecorp I would repeat my 9731% speedup.\n")
    plan = autofill.build_plan(cfg, job, FIELDS, "claude", {})
    assert [f["id"] for f in plan["fills"]] == ["f1"]
    assert plan["missing"] == ["f2"]
    assert any("failed its checks" in n and "9731" in n for n in plan["notes"])
    assert "9731" not in writer.drafted(job)
    assert "Not saved" in capsys.readouterr().out
    # The next load of the same form must not find it as a saved draft either.
    assert [f["id"] for f in autofill.build_plan(cfg, job, FIELDS, "claude", {})["fills"]] == ["f1"]


def test_only_the_failed_answer_is_dropped(cfg, monkeypatch):
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    stub_claude(monkeypatch, "=== ANSWER 1 ===\nExamplecorp builds useful tools.\n"
                             "=== ANSWER 2 ===\nI used Kafka at scale.\n")
    fields = FIELDS + [{"id": "f3", "label": "Describe a system you built.", "type": "textarea", "required": False}]
    plan = autofill.build_plan(cfg, job, fields, "claude", {})
    assert {f["id"] for f in plan["fills"]} == {"f1", "f2"}
    assert plan["missing"] == ["f3"]
    assert "Kafka" not in writer.drafted(job)


def test_cover_letter_that_failed_the_writers_checks_is_not_attached(cfg, monkeypatch):
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    stub_claude(monkeypatch, "=== COVER LETTER ===\nI would like to join you — my work fits.\n")
    fields = [{"id": "c", "label": "Cover Letter", "type": "file", "required": False}]
    plan = autofill.build_plan(cfg, job, fields, "claude", {})
    assert plan["fills"] == [] and plan["missing"] == ["c"]
    assert any("Cover letter left for you" in n for n in plan["notes"])
    assert not job.cover_pdf.exists()
    assert (job.folder / "cover_letter_draft.txt").exists()


def test_job_for_returns_only_the_pages_own_job(cfg, monkeypatch):
    other = make_job(cfg, "b2", "https://jobs.lever.co/other/22222222-2222-2222-2222-222222222222", "Otherco")
    cur = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    monkeypatch.setattr(autofill.STATE, "cfg", cfg)
    monkeypatch.setattr(autofill.STATE, "current", cur)
    assert autofill.job_for("https://boards.greenhouse.io/examplecorp/jobs/1111111#app").id == cur.id
    assert autofill.job_for("https://example.org/careers/apply").id == cur.id  # no ids: the current job
    assert autofill.job_for(other.url + "/apply").id == other.id
    assert autofill.job_for("https://boards.greenhouse.io/stranger/jobs/9999999") is None
    monkeypatch.setattr(cur, "url", "https://example.org/careers/apply")  # the job's own URL has no ids
    assert autofill.job_for("https://boards.greenhouse.io/stranger/jobs/9999999").id == cur.id


def test_another_jobs_page_gets_no_plan(cfg, monkeypatch):
    cur = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    for name, value in (("cfg", cfg), ("current", cur), ("token", "t"), ("claude", None), ("filled", set())):
        monkeypatch.setattr(autofill.STATE, name, value)
    server = ThreadingHTTPServer(("127.0.0.1", 0), autofill.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def plan(url: str) -> dict:
        body = json.dumps({"token": "t", "url": url, "fields": FIELDS}).encode()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{server.server_port}/plan", body, timeout=10) as r:
            return json.loads(r.read())

    try:
        res = plan("https://boards.greenhouse.io/stranger/jobs/9999999")
        assert res["ok"] is False and "isn't a job on your list" in res["error"]
        assert "fills" not in res and "resume" not in res and not autofill.STATE.filled
        assert plan(cur.url)["ok"] is True
        assert autofill.STATE.filled == {cur.id}
    finally:
        server.shutdown()
        server.server_close()
        while not autofill.EVENTS.empty():
            autofill.EVENTS.get_nowait()


def run_userscript_rules(script: str) -> object:
    """Run the userscript's "// [tested]" blocks plus `script` (which prints JSON) in node."""
    source = autofill.with_decline(USERSCRIPT.read_text(encoding="utf-8"))
    blocks = [part.split("// [/tested]")[0] for part in source.split("// [tested]")[1:]]
    assert len(blocks) == 2
    code = "".join("// " + b for b in blocks) + script
    res = subprocess.run([shutil.which("node"), "-"], input=code, capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


@needs_node
def test_best_option_never_guesses():
    cases = [
        (["Yes", "No, not now", "Not at this time"], "No", "No, not now"),
        (["Yes", "I am available now", "Now or later"], "No", None),  # "now" is not the word "no"
        (["Male", "Female"], "male", "Male"),
        (["Decline to self-identify.", "Asian"], "Decline to self identify", "Decline to self-identify."),
        (["University of California - Berkeley", "University of California - Davis"],
         "University of California, Berkeley", "University of California - Berkeley"),
        (["No, I am not a veteran", "No, I do not wish to answer"], "No", None),  # two options start with it
        (["United States of America", "United Kingdom"], "United States", "United States of America"),
        (["Berkeley, California"], "Berkeley, CA", None),
        (["Yes", "No"], "", None),
    ]
    got = run_userscript_rules(
        f"console.log(JSON.stringify({json.dumps([c[:2] for c in cases])}.map(([opts, want]) => {{"
        " const p = bestOption(opts.map(innerText => ({ innerText })), want); return p ? p.innerText : null; })));")
    assert got == [c[2] for c in cases]


def run_pick(cases):
    """pickOption for (options, wanted, kind, state code): the text it takes, or None."""
    return run_userscript_rules(
        f"console.log(JSON.stringify({json.dumps(cases)}.map(([opts, ...how]) => {{"
        " const p = pickOption(opts.map(innerText => ({ innerText })), ...how); return p ? p.innerText : null; })));")


@needs_node
def test_a_town_is_taken_only_with_its_state():
    town = "Testville, California"
    cases = [
        (["West Testville, California, United States", "Testville, California, United States"],
         "Testville, California, United States"),
        (["Testville, California, Example County, United States"], None),  # a village inside a county, not the city
        (["Testville, Texas, United States", "Testville, CA, USA"], "Testville, CA, USA"),
        (["Testville, California, United States of America"], "Testville, California, United States of America"),
        (["Testville, Minas Gerais, Brazil", "Testville, Texas, United States"], None),
        (["Testville, CA, BRA"], None),  # the right code in another country
        (["Testville, California, United States", "Testville, CA, USA"], None),  # two that fit: his call
        ([town, "Testville, California, United States"], None),
        ([town], town),
        (["Testville"], None),
    ]
    assert run_pick([[c[0], town, "location", "CA"] for c in cases]) == [c[1] for c in cases]
    # A state that is not a US one has no code to check, so only the exact words will do.
    assert run_pick([[["Testville, ZZ, Zedland"], "Testville, ZZ", "location", ""],
                     [["Testville, ZZ"], "Testville, ZZ", "location", ""]]) == [None, "Testville, ZZ"]


@needs_node
def test_a_school_is_never_another_campus_or_a_longer_name():
    saved = "University of Testville, Berkeley"
    cases = [
        (["University of Testville - Berkeley", "Berkeley College"], "University of Testville - Berkeley"),
        (["University of Testville, Berkeley"], "University of Testville, Berkeley"),
        (["University of Testville - Berkeley Extension"], None),  # one option that starts with it is still not it
        (["Berkeley", "Berkeley College"], None),
    ]
    assert run_pick([[c[0], saved, "school"] for c in cases]) == [c[1] for c in cases]


@needs_node
def test_search_terms_and_dialing_codes():
    got = run_userscript_rules(
        "console.log(JSON.stringify({"
        " school: searchTerms('school', 'University of Testville, Berkeley'),"
        " dashed: searchTerms('school', 'University of Testville - Berkeley'),"
        " one: searchTerms('school', 'Testville College'),"
        " town: searchTerms('location', 'Testville, California'),"
        " other: searchTerms(undefined, 'No, not now'),"
        " code: bestOption([{ innerText: 'United States Minor Outlying Islands +1' },"
        " { innerText: 'United States +1' }], 'United States').innerText }));")
    assert got == {
        "school": ["University of Testville, Berkeley", "University of Testville - Berkeley", "Berkeley"],
        "dashed": ["University of Testville - Berkeley", "Berkeley"],
        "one": ["Testville College"],
        "town": ["Testville", "Testville, California"],
        "other": ["No, not now"],
        "code": "United States +1",
    }


@needs_node
def test_submit_is_proven_only_by_a_filled_page_or_a_confirmation_path():
    thanks = "Thank you for applying!"
    cases = [
        (thanks, "/examplecorp/jobs/1111111", True, True),
        (thanks, "/examplecorp/jobs/1111111", False, False),  # just a page with that wording
        (thanks, "/examplecorp/jobs/1111111/confirmation", False, True),
        (thanks, "/examplecorp/22222222/thanks", False, True),
        (thanks, "/blog/how-confirmation-works", False, False),
        ("Thank you for your interest in Examplecorp.", "/jobs/1111111/confirmation", True, False),
        ("Apply for this job", "/jobs/1111111/confirmation", True, False),
    ]
    got = run_userscript_rules(
        f"console.log(JSON.stringify({json.dumps([c[:3] for c in cases])}.map(c => provesSubmit(...c))));")
    assert got == [c[3] for c in cases]


@needs_node
def test_userscript_parses():
    res = subprocess.run([shutil.which("node"), "--check", str(USERSCRIPT)], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr


@needs_node
def test_only_a_star_at_either_end_or_a_closing_required_marks_a_label():
    cases = [("Email*", True), ("Email *\n ", True), ("* Email", True), ("\n*Email", True),
             ("GPA (required)", True), ("GPA (Required) \n", True), ("Rate C* search", False),
             ("Email", False), ("(required) documents", False), ("", False), (None, False)]
    got = run_userscript_rules(f"console.log(JSON.stringify({json.dumps([c[0] for c in cases])}.map(starred)));")
    assert got == [c[1] for c in cases]


@needs_node
def test_a_choice_is_open_only_while_unanswered():
    def select(text, value="v"):
        return ("select", {"text": text, "value": value})

    def buttons(clicked=False, **b):
        return ("buttons", {"buttons": [{}, b], "clicked": clicked})

    cases = [
        (select(""), True), (select("Select..."), True), (select("Select one"), True), (select("Choose"), True),
        (select("Please select"), True), (select("-- Select --"), True), (select("--", ""), True),
        (select("Yes"), False), (select("Select Medical"), False),
        (("group", {"checked": False}), True), (("group", {"checked": True}), False),
        (("combobox", {"input": "", "shown": ""}), True), (("combobox", {"input": "Berk", "shown": ""}), False),
        (("combobox", {"input": "", "shown": "United States"}), False),
        (("listbox", {"text": ""}), True), (("listbox", {"text": "Select One"}), True),
        (("listbox", {"text": "Bachelor's"}), False),
        (buttons(), True), (buttons(cls="option inactive unselected"), True), (buttons(pressed="false"), True),
        (buttons(pressed="true"), False), (buttons(checked="true"), False), (buttons(cls="_selected_1x"), False),
        (buttons(cls="btn active"), False), (buttons(clicked=True), False),
    ]
    got = run_userscript_rules(
        f"console.log(JSON.stringify({json.dumps([c[0] for c in cases])}.map(c => choiceOpen(...c))));")
    assert got == [c[1] for c in cases]


def test_a_saved_draft_is_tracked_like_a_fresh_one(cfg):
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    writer.save_answers(job, [(QUESTION, "Examplecorp builds useful tools.")])
    plan = autofill.build_plan(cfg, job, FIELDS, None, {})
    fill = next(f for f in plan["fills"] if f["id"] == "f2")
    assert fill == {"id": "f2", "value": "Examplecorp builds useful tools.", "draft": True, "q": QUESTION}


def test_a_required_gpa_without_a_saved_one_is_left_for_ryan(cfg):
    answers = cfg.data_dir / "application_answers.md"
    answers.write_text(answers.read_text(encoding="utf-8").replace("- GPA: 3.14\n", ""), encoding="utf-8")
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    plan = autofill.build_plan(cfg, job, [{"id": "g", "label": "GPA", "type": "text", "required": True}], None, {})
    assert plan["missing"] == ["g"] and plan["fills"] == []


def test_greenhouse_uploads_get_the_files_and_an_unnamed_one_is_never_silent(cfg):
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    job.cover_pdf.write_bytes(b"%PDF-1.4")
    fields = [{"id": i, "label": label, "type": "file", "required": req} for i, label, req in (
        ("r", "Resume/CV", True), ("c", "Cover Letter", False), ("t", "Unofficial Transcript", True),
        ("g", "Graduate Transcript", False), ("a", "Attach", False), ("e", "", False))]
    plan = autofill.build_plan(cfg, job, fields, None, {})
    assert plan["fills"] == [{"id": "r", "file": "resume"}, {"id": "c", "file": "cover"}]
    assert plan["missing"] == ["t", "a", "e"]


@pytest.mark.parametrize("saved,typed,code", [("Testville, CA", "Testville, California", "CA"),
                                              ("Testville, California", "Testville, California", "CA"),
                                              ("Testville, ZZ", "Testville, ZZ", "")])
def test_location_dropdown_gets_the_state_spelled_out(cfg, saved, typed, code):
    (cfg.data_dir / "application_answers.md").write_text(f"- Location: {saved}\n", encoding="utf-8")
    fields = [{"id": "d", "label": "Location (City)", "type": "combobox", "name": "candidate-location"},
              {"id": "c", "label": "City", "type": "combobox"},
              {"id": "t", "label": "Location (City)", "type": "text"}]
    fills = autofill.build_plan(cfg, None, fields, None, {})["fills"]
    how = {"type_text": typed, "kind": "location", "state": code}
    assert fills == [{"id": "d", **how}, {"id": "c", **how}, {"id": "t", "value": saved}]


def test_a_school_dropdown_is_marked_so_only_the_school_itself_is_taken(cfg):
    (cfg.data_dir / "application_answers.md").write_text("- School: Example State University\n", encoding="utf-8")
    fields = [{"id": "s", "label": "School", "type": "combobox"}]
    assert autofill.build_plan(cfg, None, fields, None, {})["fills"] == [
        {"id": "s", "type_text": "Example State University", "kind": "school"}]


@pytest.mark.parametrize("location,country", [
    ("Testville, CA", "United States"), ("Testville, New York", "United States"), ("Testville, ZZ", ""),
    ("Testville, United Kingdom", ""), ("", "")])
def test_country_follows_the_saved_location(cfg, location, country):
    (cfg.data_dir / "application_answers.md").write_text(f"- Location: {location}\n", encoding="utf-8")
    assert autofill.profile(cfg)["country"] == country


def test_only_the_education_blocks_end_date_gets_the_graduation_date(cfg):
    def plan(month_name, year_name):
        fields = [{"id": "m", "label": "End date month", "type": "combobox", "name": month_name},
                  {"id": "y", "label": "End date year", "type": "text", "name": year_name}]
        return autofill.build_plan(cfg, None, fields, None, {})["fills"]

    assert plan("end-month--0", "end-year--0") == [{"id": "m", "type_text": "May"}, {"id": "y", "value": "2027"}]
    assert plan("end-date-month-0", "end-date-year-0") == []
    assert plan(None, None) == []


@needs_node
def test_upload_label_prefers_the_groups_heading():
    cases = [(("Attach", "Resume/CV*", "resume"), "Resume/CV*"), (("Attach", "", "cover_letter"), "cover letter"),
             (("Transcript", "", "file-1"), "Transcript"), (("Upload file", "Attach", "cover-letter"), "cover letter"),
             (("Drag and drop", "", ""), ""), (("", None, "resume"), "resume")]
    got = run_userscript_rules(
        f"console.log(JSON.stringify({json.dumps([c[0] for c in cases])}.map(c => uploadLabel(...c))));")
    assert got == [c[1] for c in cases]


@needs_node
def test_best_option_on_greenhouses_country_and_location_suggestions():
    city = "Testville, California, United States"
    cases = [
        (["United States +1", "United Kingdom +44"], "United States", "United States +1"),
        ([city, "Testville, Oregon, United States"], "Testville, California", city),
        ([city, "Testville, California, Example County, United States"], "Testville, California", None),
    ]
    got = run_userscript_rules(
        f"console.log(JSON.stringify({json.dumps([c[:2] for c in cases])}.map(([opts, want]) => {{"
        " const p = bestOption(opts.map(innerText => ({ innerText })), want); return p ? p.innerText : null; })));")
    assert got == [c[2] for c in cases]


def test_a_topic_is_read_from_the_question_and_relocating_keeps_the_place():
    for label, topic in [
        ("Where do you plan on working from?", "work_from"),
        ("Where do you plan on working from (for payroll tax purposes)?", "work_from"),
        ("Where will you be working from?", "work_from"),
        ("Are you located in the US?", "located_us"),
        ("Are you currently located in the United States?", "located_us"),
        ("Are you open to relocating to Otherton?", "relocate: otherton"),
        ("Would you be willing to relocate to Otherton for this role?", "relocate: otherton"),
        ("Are you willing to relocate?", "relocate:"),
        ("Are you located in the US or Canada?", ""),
        ("Do you require relocation assistance?", ""),
        ("Are you open to relocation?", ""),
        ("Are you able to work in Otherton without relocating?", ""),
        ("Where did you work from 2024 to 2025?", ""),
    ]:
        assert autofill.topic_of(label) == topic, label


def test_a_saved_yes_for_one_city_answers_no_other(cfg):
    prof = {"location": "Testville, CA"}
    saved = [("Are you open to relocating to Otherton?", "Yes")]
    assert autofill.value_for("Would you be willing to relocate to Otherton?", prof, saved, True) == "Yes"
    for other in ("Are you open to relocating to Elsewhere?", "Are you willing to relocate?"):
        assert autofill.value_for(other, prof, saved, True) == ""


def test_a_question_only_a_saved_line_answers_is_never_drafted(cfg, monkeypatch):
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1")
    stub_claude(monkeypatch, "not to be used")
    monkeypatch.setattr(writer, "_call", lambda *a, **k: pytest.fail("the writer was asked"))
    fields = [{"id": "f1", "label": "Are you open to relocating to Otherton?", "type": "textarea", "required": True},
              {"id": "f2", "label": "Where do you plan on working from?", "type": "textarea", "required": True}]
    plan = autofill.build_plan(cfg, job, fields, "claude", {})
    assert plan["fills"] == [] and plan["missing"] == ["f1", "f2"]


@needs_node
def test_a_required_mark_in_a_class_a_style_or_a_screen_readers_words():
    got = run_userscript_rules("""console.log(JSON.stringify([
      ['_heading_f7 _required_f7cvd_91 _label_1', 'required', 'is-required', 'not-required', 'requirements'].map(requiredClass),
      ['"*"', '"✱"', '"(required)"', 'none', 'normal', '""', '"Required fields"'].map(drawnMark),
      ['required', '*required', '(Required)', 'This field is required', ''].map(saysRequired),
      ['Email ✱', '✱ Email'].map(starred)]));""")
    assert got == [[True, True, True, False, False], [True, True, True, False, False, False, False],
                   [True, True, True, False, False], [True, True]]


def block_field(label: str, sections=None, **kw) -> dict:
    field = {"id": "b1", "label": label, "type": "text", "required": True, **kw}
    return field if sections is None else {**field, "sections": sections}


def plan_for(cfg, field: dict) -> dict:
    return autofill.build_plan(cfg, None, [field], None, {})


@pytest.mark.parametrize("label, sections", [
    ("Location", ["Work Experience", "Work Experience 1"]),
    ("Location", ["Work Experience 1", "My Experience"]),
    ("Name", ["References"]),
    ("Email Address", ["References"]),
    ("Name", ["Emergency Contact"]),
    ("Email Address", ["Emergency Contact"]),
    ("Phone Number", ["Professional References 2"]),
    ("Start Date", ["EMPLOYMENT HISTORY"]),
])
def test_a_past_jobs_or_another_persons_fields_are_left(cfg, label, sections):
    assert plan_for(cfg, block_field(label, sections)) == {"fills": [], "missing": ["b1"], "notes": []}
    assert plan_for(cfg, block_field(label, sections, required=False))["missing"] == []
    assert plan_for(cfg, block_field(label, sections, required=False))["fills"] == []


def test_a_role_description_in_a_past_job_is_not_drafted(cfg, monkeypatch):
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    monkeypatch.setattr(writer, "_call", lambda *a, **k: pytest.fail("the writer was called"))
    monkeypatch.setattr(writer, "_task", lambda *a: "task")
    field = block_field("Role Description", ["Work Experience 1"], type="textarea")
    plan = autofill.build_plan(cfg, job, [field], "claude", {})
    assert (plan["fills"], plan["missing"]) == ([], ["b1"])


@pytest.mark.parametrize("label, sections", [
    ("Location", None),
    ("Location", ["My Information"]),
    ("Location", ["Experience"]),
    ("School or University", ["My Experience", "Education 1"]),
])
def test_fields_in_other_blocks_are_filled_as_before(cfg, monkeypatch, label, sections):
    saved = [("Location", "Testville, CA"), ("School", "Example State University")]
    monkeypatch.setattr(cli, "saved_answers", lambda _: saved)
    plan = plan_for(cfg, block_field(label, sections))
    assert plan["fills"] == plan_for(cfg, block_field(label))["fills"]
    assert plan["fills"][0]["value"] and plan["missing"] == []


def test_a_resume_upload_in_a_work_block_still_gets_the_resume(cfg):
    plan = plan_for(cfg, block_field("Resume/CV", ["Work Experience"], type="file"))
    assert plan["fills"] == [{"id": "b1", "file": "resume"}]


MONTHS, YEARS = ["Month...", "May", "June"], ["Year...", "2026", "2027"]


@pytest.mark.parametrize("sections", [["Education"], ["education 2"]])
def test_an_education_blocks_dates_are_when_he_studied(cfg, sections):
    def plan(label, **kw):
        return plan_for(cfg, block_field(label, sections, **kw))

    for typ, opts in (("select", MONTHS), ("select", YEARS), ("text", [])):
        assert plan("Start Date", type=typ, options=opts) == {"fills": [], "missing": ["b1"], "notes": []}
        assert plan("Start date", type=typ, options=opts, required=False)["missing"] == []
    assert plan("End Date", type="select", options=MONTHS)["fills"] == [{"id": "b1", "option": "May"}]
    assert plan("End Date", type="select", options=YEARS)["fills"] == [{"id": "b1", "option": "2027"}]


def test_a_start_date_outside_an_education_block_is_the_jobs(cfg):
    for sections in (None, ["My Information"]):
        fill = plan_for(cfg, block_field("Start date", sections, type="select", options=MONTHS))["fills"]
        assert fill == [{"id": "b1", "option": "June"}]


@pytest.mark.parametrize("label, answer", [
    ("Will you now or in the future require sponsorship for employment visa status (e.g., H-1B, etc.)?", "No"),
    ("Do you now, or will you in the future, need sponsorship from an employer in order to obtain, extend, or renew "
     "your authorization to work in the United States?", "No"),
    ("Will you require sponsorship from Examplecorp for employment now or in the future (e.g, H1B visa)?", "No"),
    ("Will you require sponsorship from Germany?", ""),
    ("Are you currently on an F1 student visa?", ""),
    ("Are you an F1 visa holder?", ""),
])
def test_harmless_words_leave_a_sponsorship_question_answered(label, answer):
    prof = {"sponsorship": "No", "job_in_us": True, "job_company": "Examplecorp"}
    assert autofill.value_for(label, prof, [], True) == answer


PERMIT = {"authorized": "Yes", "sponsorship": "No", "job_in_us": True, "job_company": "Examplecorp"}


@pytest.mark.parametrize("label, answer", [
    ("Will you now or in the future require company sponsorship to retain or extend your work authorization in the "
     "country where the job is located?", "No"),
    ("Will you require sponsorship to maintain your work authorization?", "No"),
    ("Will you now or in the future require Examplecorp to commence (\u201csponsor\u201d) an immigration case in order "
     "to employ you?", "No"),
    ("Will you require sponsorship for the location where you applied?", "No"),
    ("Will you require sponsorship for the location stated in the job posting?", "No"),
    ("Please indicate if you\u2019re requiring visa sponsorship now or in the future.", "No"),
    ("Will you require visa sponsorship (ie, H-1B) now or in the future?", "No"),
    ("Are you authorized to work in the country for which you applied?", "Yes"),
    ("Do you have the required work authorization?", "Yes"),
    ("Are you legally authorized to work in the United States?", "Yes"),
    ("Do you have authorization to work in the United States without the need for sponsorship?", "Yes"),
    ("Will you require sponsorship to maintain your authorization to work in Germany?", ""),
    ("Will you require sponsorship to maintain your current work authorization?", ""),
    ("Do you require work authorization?", ""),
    ("Will you now or in the future require work authorization?", ""),
    ("Will you require support to obtain work authorization?", ""),
    ("Would you need work authorization to work in the United States?", ""),
])
def test_a_permission_question_is_answered_only_when_yes_and_no_are_clear(label, answer):
    assert autofill.value_for(label, PERMIT, [], True) == answer


@pytest.mark.parametrize("label", ["Do you require work authorization?",
                                   "Will you now or in the future require work authorization?",
                                   "Will you require support to obtain work authorization?"])
def test_asking_whether_he_needs_a_permit_is_left_for_him(cfg, label):
    (cfg.data_dir / "application_answers.md").write_text(
        "- Authorized to work in the US: Yes\n- Sponsorship required: No\n", encoding="utf-8")
    job = Job(id="a1", company="Examplecorp", role="Engineer", folder=cfg.resumes_dir / "Examplecorp",
              location="Testville, CA")
    field = {"id": "b1", "label": label, "type": "radio", "required": True, "options": ["Yes", "No", "Unknown"]}
    plan = autofill.build_plan(cfg, job, [field], None, {})
    assert plan["fills"] == [] and plan["missing"] == ["b1"]


@pytest.mark.parametrize("when", ["following", "after"])
def test_a_later_date_than_graduation_does_not_get_the_graduation_date(when):
    label = (f"If you are an undergraduate considering a master's degree {when} graduation, "
             "when is your possible start of that program?")
    assert autofill.value_for(label, {"grad": "May 2027"}, [], True) == ""
    assert autofill.value_for("Expected graduation date", {"grad": "May 2027"}, [], True) == "May 2027"
