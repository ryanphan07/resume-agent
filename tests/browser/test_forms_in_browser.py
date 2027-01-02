"""The real userscript in a real browser, on one invented application page per site, against the real local server.

Nothing leaves the PC: the pages are served from tests/browser/pages/ under made-up job addresses (every other request
is refused), and the applicant, job, resume and cover letter are invented. Needs Playwright, which is for development
only: `pip install -r requirements-browser.txt`, then `python -m playwright install chromium`. CI sets
REQUIRE_BROWSER=1, so a missing browser fails there instead of skipping.

What a test reads is the page's own `window.state` (pages/widgets.js), which changes the way a React form's does: a
value that is only on screen does not count. Every page also records anything that would send the application, and
every test ends by checking that nothing did."""

from __future__ import annotations

import os
import queue
import re
import threading
import time
from dataclasses import dataclass
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from resume_tools import autofill
from resume_tools.store import Job

REQUIRED = bool(os.environ.get("REQUIRE_BROWSER"))
SETUP = "pip install -r requirements-browser.txt, then python -m playwright install chromium"
if REQUIRED:
    from playwright import sync_api
else:
    sync_api = pytest.importorskip("playwright.sync_api", reason=f"Playwright is not installed ({SETUP})")

pytestmark = pytest.mark.browser

PAGES = Path(__file__).parent / "pages"
TIMEOUT = 30_000  # ms; a broken script fails a test instead of hanging it

# site -> (the current job's address, another job's address on the same site)
SITES = {
    "greenhouse": ("https://boards.greenhouse.io/examplecorp/jobs/1111111",
                   "https://boards.greenhouse.io/examplecorp/jobs/2222222"),
    "lever": ("https://jobs.lever.co/examplecorp/11111111-aaaa-bbbb-cccc-111111111111/apply",
              "https://jobs.lever.co/examplecorp/22222222-aaaa-bbbb-cccc-222222222222/apply"),
    "ashby": ("https://jobs.ashbyhq.com/examplecorp/33333333-aaaa-bbbb-cccc-333333333333/application",
              "https://jobs.ashbyhq.com/examplecorp/44444444-aaaa-bbbb-cccc-444444444444/application"),
    "workday": ("https://examplecorp.wd1.myworkdayjobs.com/en-US/careers/job/Testville/Engineer_JR-0012345/apply",
                "https://examplecorp.wd1.myworkdayjobs.com/en-US/careers/job/Testville/Engineer_JR-0099999/apply"),
}

# An invented applicant.
CONTACT = """- Name: Jordan Quinn Rivera (first: Jordan, last: Rivera)
- Email: jordan.rivera@example.org
- Phone: (555) 010-4477
- Location: Testville, CA
- LinkedIn: https://www.linkedin.com/in/jordan-example
- School: Example State University, Testville
- Authorized to work in the US: Yes
- Sponsorship required: No
- Languages: English
- How did you hear about us?: Job board
"""
SELF_ID = """- Gender: Female
- Race: Asian (Hispanic or Latino: No)
- Veteran status: I am not a protected veteran
- Disability: No, I do not have a disability
- Do you agree to a background check?: Yes
"""
DRAFT = "I like building small, careful tools, and this team builds them."
RESUME = "%PDF-1.4 invented resume"
COVER = "%PDF-1.4 invented cover letter"
RESUME_NAME, COVER_NAME = "Ryan_Phan_Resume_Examplecorp.pdf", "Ryan_Phan_CoverLetter_Examplecorp.pdf"


@dataclass
class Agent:
    """The local server as kitpilot runs it, with one job in progress."""
    server: ThreadingHTTPServer
    job: Job
    cfg: object

    def answers(self, text: str) -> None:
        (self.cfg.data_dir / "application_answers.md").write_text("# Invented answers\n\n" + text, encoding="utf-8")

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def agent(cfg, monkeypatch, request):
    spec = getattr(request.node, "callspec", None)
    site = spec.params.get("site", "greenhouse") if spec else "greenhouse"
    job = Job(id="a1", company="Examplecorp", role="Software Engineer", folder=cfg.resumes_dir / "Examplecorp",
              url=SITES[site][0], location="Testville, CA")
    job.save()
    job.pdf.write_bytes(RESUME.encode())
    job.cover_pdf.write_bytes(COVER.encode())
    (job.folder / "notes.md").write_text(
        f"# Notes\n\n## Draft form answers\n\n### Why do you want to work here?\n{DRAFT}\n", encoding="utf-8")

    server = ThreadingHTTPServer(("127.0.0.1", 0), autofill.Handler)
    cfg.autofill_port = server.server_address[1]  # what the served userscript connects to
    for name, value in (("cfg", cfg), ("claude", None), ("env", None), ("token", "browser-test-token"),
                        ("current", job), ("filled", set()), ("edits", {}), ("typed", {})):
        monkeypatch.setattr(autofill.STATE, name, value)
    monkeypatch.setattr(autofill, "EVENTS", queue.Queue())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    agent = Agent(server, job, cfg)
    agent.answers(CONTACT + SELF_ID)
    yield agent
    agent.stop()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            chromium = p.chromium.launch()
        except sync_api.Error as e:
            if REQUIRED:
                raise
            pytest.skip(f"Chromium did not start ({SETUP}; on Linux also --with-deps): {str(e).splitlines()[0]}")
        yield chromium
        chromium.close()


def gm_request(req: dict) -> dict:
    """GM_xmlhttpRequest's way out of the page: like Tampermonkey, not bound by the page's origin."""
    url = urlsplit(req["url"])
    assert url.hostname == "127.0.0.1", f"the script may only talk to this PC, not {url.hostname}"
    conn = HTTPConnection(url.hostname, url.port, timeout=30)
    try:
        conn.request(req["method"], url.path, body=req["data"].encode(), headers=req["headers"])
        res = conn.getresponse()
        return {"status": res.status, "text": res.read().decode("utf-8")}
    except OSError:
        return {"status": 0}
    finally:
        conn.close()


GM = """
const __store = {};
const GM_getValue = (key, other) => key in __store ? __store[key] : other;
const GM_setValue = (key, value) => { __store[key] = value; };
const GM_xmlhttpRequest = o => {
  window.__gmRequest({ url: o.url, method: o.method, headers: o.headers, data: o.data })
    .then(r => r.status ? o.onload({ status: r.status, responseText: r.text }) : o.onerror());
};
"""


class Form:
    """One application page, as Ryan sees it."""

    def __init__(self, page, site: str):
        self.page, self.site = page, site

    def open(self, url: str) -> "Form":
        self.page.goto(url)
        return self

    def run_script(self, script: str) -> None:
        self.page.add_script_tag(content="(() => {" + GM + script + "\n})();")

    def panel(self, text: str) -> None:
        self.page.get_by_text(text).wait_for(timeout=TIMEOUT)

    def filled(self) -> None:
        self.panel("Review everything, then click Submit.")

    def fill_again(self) -> None:
        self.page.get_by_role("button", name="Fill again").click()
        self.filled()

    def next_step(self) -> None:
        """Ryan clicks Workday's "Save and Continue"; the script fills the new step by itself."""
        self.page.get_by_role("button", name="Hide").click()
        self.page.get_by_role("button", name="Save and Continue").click()
        self.filled()

    def state(self) -> dict:
        return self.page.evaluate("window.state")

    def file_text(self, key: str) -> str:
        self.page.wait_for_function("key => window.fileText[key] !== undefined", arg=key, timeout=TIMEOUT)
        return self.page.evaluate("key => window.fileText[key]", key)

    def marked(self) -> set[str]:
        """The fields with a yellow outline that can be seen (an outline around a sliver does not count)."""
        return set(self.page.evaluate("""() => Object.keys(window.state).filter(key => {
            const el = document.getElementById(key) || document.querySelector(`[name="${key}"], [data-yesno="${key}"]`);
            const box = el && el.closest('[style*="outline"]');
            if (!box) return false;
            const r = box.getBoundingClientRect();
            return r.width >= 40 && r.height >= 10;
        })"""))


@pytest.fixture
def open_form(browser, agent):
    """open_form(site) -> the current job's page with the userscript (as the server hands it out) running in it."""
    contexts, forms, errors = [], [], []

    def build(site: str, url: str = "", before=None) -> Form:
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        context.set_default_timeout(TIMEOUT)
        contexts.append(context)

        def serve(route):
            path = urlsplit(route.request.url).path
            if route.request.resource_type == "document":
                route.fulfill(path=PAGES / f"{site}.html", content_type="text/html; charset=utf-8")
            elif path == "/widgets.js":
                route.fulfill(path=PAGES / "widgets.js", content_type="text/javascript; charset=utf-8")
            else:
                route.abort()

        context.route("**/*", serve)
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.expose_function("__gmRequest", gm_request)
        form = Form(page, site).open(url or SITES[site][0])
        script = autofill.userscript()
        if before:
            before(form)
        form.run_script(script)
        forms.append(form)
        return form

    yield build
    try:
        for form in forms:
            assert form.page.evaluate("window.submits") == [], f"{form.site}: something tried to send the application"
        assert not errors, errors
        events = []
        while not autofill.EVENTS.empty():
            events.append(autofill.EVENTS.get()["type"])
        assert "submitted" not in events
    finally:
        for context in contexts:
            context.close()


# ------------------------------------------------------------------------------------------------ what belongs where
EVERY = {
    "email": "jordan.rivera@example.org", "phone": "(555) 010-4477",
    "linkedin": "https://www.linkedin.com/in/jordan-example", "why": DRAFT, "bug": "", "sandwich": "",
    "heard": "Job board", "shift": "", "office": "", "auth": "Yes", "relative": "",
    "languages": ["English"], "tools": [], "consent": True, "arbitration": False, "sms": False,
    "background": "Yes", "gender": "Female", "veteran": "I am not a protected veteran", "race": "Asian",
    "disability": "No, I do not have a disability",
    "resume": RESUME_NAME, "cover": COVER_NAME, "sample": "",
}
NAMES = {"first_name": "Jordan", "last_name": "Rivera"}
FULL_NAME = {"full_name": "Jordan Quinn Rivera"}
ONLY = {
    "greenhouse": {**NAMES, "sponsor": "No", "country": "United States +1",
                   "candidate-location": "Testville, California, United States",
                   "school": "Example State University - Testville", "degree": "Bachelor's Degree", "eligible": "Yes",
                   "visa": "No", "graduating": "May - Aug 2027", "hispanic_ethnicity": "No", "race_detail": "Asian"},
    "lever": {**FULL_NAME, "location": "Testville, CA, USA", "sponsor": "No",
              "university": "Example State University - Testville", "decoy": ""},
    "ashby": {**FULL_NAME, "location": "Testville, California, United States", "sponsor": "No", "weekends": "",
              "grad": "May 2027",
              "": ""},  # the "Autofill from resume" input, which has no id or name
    "workday": {**NAMES, "country": "United States", "source": "Job board", "sponsor": "No"},
}
# Required, and nothing saved answers it.
UNANSWERED = {"sandwich", "bug", "shift", "office", "relative", "tools", "arbitration", "sample"}
SELF_ID_KEYS = ("gender", "veteran", "race", "disability")
# Workday: what is on its first page. The rest arrives with the second.
FIRST_STEP = {"first_name", "last_name", "email", "phone", "sandwich", "country", "source", "office", "auth", "relative"}


def expected(site: str) -> dict:
    want = {**EVERY, **ONLY[site]}
    if site == "greenhouse":
        want["heard"] = "2"  # its options carry numbers
    return want


def unanswered(site: str) -> set[str]:
    return UNANSWERED | {"ashby": {"weekends"}}.get(site, set())


def check(form: Form, want: dict, marked: set[str]) -> None:
    assert form.state() == want
    assert form.marked() == marked


def fill_all(open_form, site: str, **kw) -> Form:
    """Opens the page and lets the script fill all of it (both steps on Workday)."""
    form = open_form(site, **kw)
    form.filled()
    if site == "workday":
        form.next_step()
    return form


# ------------------------------------------------------------------------------------------------ the cases
@pytest.mark.parametrize("site", SITES)
def test_every_field_is_filled_or_left_and_marked(open_form, site):
    form = open_form(site)
    form.filled()
    if site == "workday":
        check(form, {k: v for k, v in expected(site).items() if k in FIRST_STEP}, unanswered(site) & FIRST_STEP)
        assert form.page.evaluate("window.continued") == 0, "Save and Continue is Ryan's to click"
        form.next_step()
        check(form, expected(site), unanswered(site) - FIRST_STEP)
        assert form.page.evaluate("window.continued") == 1
    else:
        check(form, expected(site), unanswered(site))
    assert form.file_text("resume") == RESUME
    assert form.file_text("cover") == COVER


@pytest.mark.parametrize("site", SITES)
def test_legal_and_self_identification_stay_untouched_unless_saved(open_form, agent, site):
    agent.answers(CONTACT)
    form = fill_all(open_form, site)
    want = expected(site) | {k: "" for k in SELF_ID_KEYS} | {"background": ""}
    if site == "greenhouse":
        want["hispanic_ethnicity"] = ""
        del want["race_detail"]  # that question appears only once the one above is answered
    assert form.state() == want
    marked = unanswered(site) | {"background"}
    assert form.marked() == (marked - FIRST_STEP if site == "workday" else marked)


def ryan_changes(form: Form) -> dict:
    """Ryan overrules the script on one field of each kind, by hand. Returns what the page should then hold."""
    page, site = form.page, form.site
    mine = Path(__file__)  # any real file will do as "another resume"
    changed = {"linkedin": "my own link", "why": "My own words.", "languages": ["Spanish"], "consent": False,
               "resume": mine.name, "sponsor": "Yes", "race": "White"}
    page.fill("#linkedin", changed["linkedin"])
    page.fill("#why", changed["why"])
    page.set_input_files("#resume", mine)
    page.uncheck('input[name="languages"][value="English"]')
    page.check('input[name="languages"][value="Spanish"]')
    page.uncheck("#consent")
    page.check('input[name="race"][value="White"]')
    if site == "ashby":
        page.locator('[data-yesno="sponsor"] button', has_text="Yes").click()
    else:
        page.check('input[name="sponsor"][value="Yes"]')
    page.select_option("#gender", label="Male")
    changed["gender"] = "Male"
    if site == "greenhouse":
        page.click("#school >> xpath=ancestor::div[contains(@class,'select__control')]")
        page.get_by_role("option", name="Testville College").click()
        changed["school"] = "Testville College"
    elif site == "lever":
        page.fill("#location", "")
        page.locator("#location").press_sequentially("Elsewhere")
        page.locator(".dropdown-location", has_text="Elsewhere").click()
        changed["location"] = "Elsewhere, CA, USA"
    elif site == "ashby":
        page.fill("#location", "Elsewhere")
        page.get_by_role("option", name="Elsewhere, California").click()
        changed["location"] = "Elsewhere, California, United States"
    return changed


@pytest.mark.parametrize("site", SITES)
def test_a_field_changed_by_hand_is_not_overwritten(open_form, site):
    form = fill_all(open_form, site)
    changed = ryan_changes(form)
    want = expected(site) | changed
    assert form.state() == want, "the page did not take Ryan's own changes"
    form.fill_again()
    assert form.state() == want


@pytest.mark.parametrize("site", ["workday"])  # the parameter tells `agent` which job is current
def test_workday_dropdown_chosen_by_hand_stays(open_form, site):
    form = open_form(site)
    form.filled()
    form.page.click("#source")
    form.page.get_by_role("option", name="Friend").click()
    form.fill_again()
    assert form.state()["source"] == "Friend"


@pytest.mark.parametrize("site", ["greenhouse", "lever"])
def test_what_was_typed_before_the_script_ran_stays(open_form, site):
    form = open_form(site, before=lambda f: f.page.fill("#email", "other@example.org"))
    form.filled()
    assert form.state()["email"] == "other@example.org"


def test_fill_again_fills_a_field_that_was_emptied(open_form):
    form = fill_all(open_form, "greenhouse")
    form.page.fill("#email", "")
    form.fill_again()
    assert form.state() == expected("greenhouse")


@pytest.mark.parametrize("site", SITES)
def test_another_jobs_form_is_not_filled(open_form, site):
    form = open_form(site, url=SITES[site][1])
    form.panel("This page isn't a job on your list, so nothing was filled.")
    assert not any(form.state().values())
    assert not form.marked()
    assert not autofill.STATE.filled


@pytest.mark.parametrize("site", SITES)
def test_server_not_running_is_said_and_the_page_stays_usable(open_form, agent, site):
    form = open_form(site, before=lambda f: agent.stop())
    form.panel("Not connected: is kitpilot running?")
    assert not any(form.state().values())
    form.page.fill("#email", "typed@example.org")
    assert form.state()["email"] == "typed@example.org"
    form.page.get_by_role("button", name="Hide").click()
    assert form.page.get_by_text("Not connected").count() == 0


def test_a_dropdown_without_a_clear_match_is_emptied_and_marked(open_form, agent):
    """Another campus and a town in another state are wrong answers: an empty box is better."""
    agent.answers((CONTACT + SELF_ID).replace("University, Testville", "University, Nowhere")
                  .replace("Testville, CA", "Testville, TX"))
    form = open_form("greenhouse")
    form.filled()
    for key in ("candidate-location", "school"):
        assert form.state()[key] == "", key
        assert form.page.input_value(f"#{key}") == "", f"{key}: typed text left looking like a choice"
        assert key in form.marked()


def need_lines(form: Form) -> list[str]:
    return form.page.locator(".ra-need").all_inner_texts()


@pytest.mark.parametrize("site", ["lever"])  # the parameter tells `agent` which job is current
def test_levers_university_list_takes_the_saved_school_and_shows_it(open_form, site):
    form = fill_all(open_form, "lever")
    assert form.state()["university"] == "Example State University - Testville"
    assert form.page.locator(".select2-selection__rendered").inner_text() == "Example State University - Testville"
    assert "university" not in form.marked()
    assert not any("university" in line for line in need_lines(form))
    assert form.state()["decoy"] == "", "an input hidden from screen readers was filled"
    assert "School" not in need_lines(form)


@pytest.mark.parametrize("site", ["lever"])
@pytest.mark.parametrize("school", ["University, Nowhere", "Berkeley", ""])
def test_levers_university_list_without_the_saved_school_is_left_and_marked(open_form, agent, site, school):
    """"Berkeley" must not become "Berkeley College"."""
    answers = CONTACT + SELF_ID
    agent.answers(answers.replace("Example State University, Testville", school))
    form = fill_all(open_form, "lever")
    assert form.state()["university"] == ""
    assert "university" in form.marked()  # an outline around the box he sees, not the one-pixel list
    assert "What university did you attend?" in need_lines(form)
    assert "School" not in need_lines(form)


@pytest.mark.parametrize("site", ["lever"])
def test_levers_university_chosen_by_hand_stays(open_form, site):
    form = fill_all(open_form, "lever")
    form.page.select_option("#university", label="Other")
    form.fill_again()
    assert form.state()["university"] == "Other"


@pytest.mark.parametrize("site", ["lever"])
def test_levers_university_is_marked_when_its_box_does_not_show_the_choice(open_form, site):
    def deaf(form):  # a search box that no longer redraws from its list
        form.page.evaluate("""() => { const s = document.getElementById('university'), copy = s.cloneNode(true);
                             s.replaceWith(copy); }""")

    form = open_form("lever", before=deaf)
    form.filled()
    assert form.page.input_value("#university") == ""
    assert "university" in form.marked()


def add_dropdown(form: Form, key: str, label: str, options: list[str]) -> None:
    """One more of Greenhouse's typed dropdowns, in place of the one with the same id if the page has it."""
    form.page.evaluate("""([key, label, options]) => {
        const old = document.getElementById(key);
        if (old) { old.closest('.select__container').remove(); delete window.state[key]; }
        const box = document.createElement('div');
        box.className = 'select__container';
        box.innerHTML = `<label class="select__label" for="${key}">${label}</label><div data-rs>
          <div class="select__control"><div class="select__value-container"><div class="select__placeholder">Select...</div>
          <div class="select__input-container"><input class="select__input" id="${key}" role="combobox" type="text"
          aria-required="true"></div></div></div></div>`;
        document.querySelector('button[type="submit"]').before(box);
        const root = box.querySelector('[data-rs]');
        root.dataset.options = options.join('|');
        reactSelect(root);
    }""", [key, label, options])


@pytest.mark.parametrize("wording", ["I don't wish to answer", "Prefer not to say", "I do not want to answer"])
def test_a_saved_decline_picks_the_forms_own_way_of_saying_it(open_form, agent, wording):
    agent.answers((CONTACT + SELF_ID).replace("Gender: Female", "Gender: Decline to self-identify"))
    form = open_form("greenhouse", before=lambda f: add_dropdown(
        f, "gender_identity", "Gender identity*", ["Man", "Woman", wording]))
    form.filled()
    assert form.state()["gender_identity"] == wording


@pytest.mark.parametrize("options,picked", [
    (["Fall 2026", "Spring 2027", "Fall 2027"], "Spring 2027"),
    (["December 2026", "June 2027"], ""),
    (["May 2028", "May 2026"], ""),
])
def test_the_graduation_choice_is_the_one_that_holds_the_month(open_form, options, picked):
    form = open_form("greenhouse", before=lambda f: add_dropdown(f, "graduating", "When do you graduate?*", options))
    form.filled()
    assert form.state()["graduating"] == picked
    assert ("graduating" in form.marked()) == (not picked)
    if not picked:
        assert form.page.input_value("#graduating") == ""
        form.panel("no choice includes May 2027; the nearest was")


@pytest.mark.parametrize("site", ["workday"])  # the parameter tells `agent` which job is current
def test_a_list_that_is_already_open_is_not_the_fields_own(open_form, site):
    def stray(form: Form) -> None:
        form.page.evaluate("""() => {
            const old = document.getElementById('source'), own = old.cloneNode(true);  // unwired, with other options
            own.dataset.lb = 'Friend|Other';
            old.replaceWith(own);
            listbox(own);
            const list = document.createElement('ul');
            list.setAttribute('role', 'listbox');
            list.innerHTML = '<li role="option">Job board</li>';
            list.onclick = () => { window.strayClicked = true; };
            document.body.prepend(list);
        }""")

    form = open_form(site, before=stray)
    form.filled()
    assert not form.page.evaluate("window.strayClicked || false")
    assert form.state()["source"] == "" and "source" in form.marked()


def test_a_question_a_dropdown_reveals_is_filled_as_part_of_the_same_fill(open_form):
    form = fill_all(open_form, "greenhouse")
    assert form.state()["race_detail"] == "Asian"
    assert [e["type"] for e in autofill.EVENTS.queue].count("filled") == 1  # autopilot announces one fill, not two


@pytest.mark.parametrize("site", ["workday"])  # the parameter tells `agent` which job is current
def test_a_step_that_arrives_while_filling_is_still_filled(open_form, monkeypatch, site):
    plan, slow = autofill.build_plan, [5.0]

    def slow_once(*args, **kw):
        time.sleep(slow.pop() if slow else 0)  # the server thread, not the page
        return plan(*args, **kw)

    monkeypatch.setattr(autofill, "build_plan", slow_once)
    form = open_form(site)
    form.panel("Asking the resume agent")
    form.page.get_by_role("button", name="Save and Continue").dispatch_event("click")  # before the first fill is done
    form.page.wait_for_function("window.state.gender === 'Female'", timeout=TIMEOUT)


BARE_BOX = '<input type="checkbox" id="{0}" name="{0}" required>'
BARE_BOXES = {  # a lone "Acknowledge" box as each site puts it under its question
    "greenhouse": '<fieldset><legend>{1}*</legend><div>' + BARE_BOX +
                  '<label for="{0}">Acknowledge</label></div></fieldset>',
    "ashby": '<fieldset class="_fieldEntry_a1 ashby-application-form-input-checkbox-group">'
             '<label class="ashby-application-form-question-title">{1}</label><div>' + BARE_BOX +
             '<label for="{0}">Acknowledge</label></div></fieldset>',
    "lever": '<li class="application-question"><div class="application-label">{1}</div><div class="application-field">'
             '<label>' + BARE_BOX + '<span>Acknowledge</span></label></div></li>',
}


@pytest.mark.parametrize("site", BARE_BOXES)
def test_a_bare_acknowledge_box_is_ticked_by_what_its_question_asks(open_form, site):
    html = "".join(BARE_BOXES[site].format(*box) for box in
                   (("bare_arbitration", "Mutual Arbitration Agreement"), ("bare_privacy", "Privacy Notice")))

    def add(form):
        form.page.evaluate("""html => {
            document.querySelector('form button[type="submit"]').insertAdjacentHTML('beforebegin', html);
            wire(document.querySelector('form'));
        }""", html)

    form = open_form(site, before=add)
    form.filled()
    assert form.page.is_checked("#bare_privacy") and not form.page.is_checked("#bare_arbitration")
    outlined = """id => !!document.getElementById(id).closest('[style*="outline"]')"""
    assert form.page.evaluate(outlined, "bare_arbitration") and not form.page.evaluate(outlined, "bare_privacy")


# ------------------------------------------------------------------------------------------------ the pages themselves
def test_the_dropdowns_open_only_the_way_the_real_ones_do(open_form):
    """Without this, a script that opens them with a mousedown would pass every test above, as it did before."""
    form = open_form("greenhouse", url=SITES["greenhouse"][1])
    form.panel("nothing was filled")
    form.page.evaluate("""() => {
        const el = document.getElementById('eligible'), box = el.closest('.select__control');
        box.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
        el.value = 'Yes';
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, key: 'ArrowDown' }));
        el.dispatchEvent(new Event('blur', { bubbles: true }));
    }""")
    assert form.page.locator(".select__option").count() == 0
    assert form.page.input_value("#eligible") == "Yes" and form.state()["eligible"] == ""


def test_the_page_ignores_a_value_it_did_not_see_typed(open_form, agent):
    """Without this, a script that only wrote `el.value =` would pass every test above."""
    form = open_form("greenhouse", url=SITES["greenhouse"][1])
    form.panel("nothing was filled")
    form.page.evaluate("""() => {
        const el = document.getElementById('email');
        el.value = 'ghost@example.org';
        el.dispatchEvent(new Event('input', { bubbles: true }));
    }""")
    assert form.page.input_value("#email") == "ghost@example.org" and form.state()["email"] == ""


def test_the_page_notices_a_submit(browser):
    """Without this, "nothing is ever submitted" could be true because nothing is watched."""
    page = browser.new_page()
    try:
        page.route("**/*", lambda route: route.fulfill(
            path=PAGES / ("widgets.js" if route.request.url.endswith(".js") else "greenhouse.html"),
            content_type="text/javascript" if route.request.url.endswith(".js") else "text/html; charset=utf-8"))
        page.goto(SITES["greenhouse"][0])
        page.evaluate("""() => document.querySelectorAll('[required], [aria-required="true"]')
            .forEach(el => { el.required = false; })""")
        page.get_by_role("button", name="Submit application").click()
        assert page.evaluate("window.submits") == ["submit click", "submit event"]
    finally:
        page.close()


# ------------------------------------------------------------------------------------------------ required marks
# Each shows that it is required in one way only: (markup, the keys that stay empty).
MARKS = {
    "ashby": ("""
<style>._required_ab1::after { content: "*"; }</style>
<div class="_fieldEntry_a1"><label class="_heading_ab _required_ab1 _label_a1">Which badge color?</label>
  <div><input type="text" id="badge"></div></div>
<div class="_fieldEntry_a1"><label class="_required_ab1 _label_a1">Which desk side?</label>
  <div><input type="radio" id="left" name="desk" value="Left"><label for="left">Left</label></div>
  <div><input type="radio" id="right" name="desk" value="Right"><label for="right">Right</label></div></div>
<div class="_fieldEntry_a1"><label class="_required_ab1 _label_a1">Do you own a bicycle?</label>
  <div class="_container_a1 _yesno_a1" data-yesno="bicycle"><button type="button">Yes</button><button type="button">No</button>
    <input type="checkbox" tabindex="-1" name="hidden_bicycle"></div></div>
<div class="_fieldEntry_a1"><label class="_label_a1" for="extra">Anything optional?</label><input type="text" id="extra"></div>
""", {"badge", "desk", "bicycle"}),
    "lever": ("""
<div class="application-question"><div class="application-label">Which shirt sizes fit?<span class="required">✱</span></div>
  <div class="application-field"><label><input type="checkbox" name="shirts" value="Small"><span>Small</span></label>
  <label><input type="checkbox" name="shirts" value="Large"><span>Large</span></label></div></div>
<div class="application-question"><label><div class="application-label">Favorite stapler ✱</div>
  <div class="application-field"><input type="text" id="stapler"></div></label></div>
""", {"shirts", "stapler"}),
    "greenhouse": ("""
<div class="field"><label for="mug">Mug size<span style="position:absolute;width:1px;height:1px;overflow:hidden">required</span></label>
  <input type="text" id="mug"></div>
<div class="field" role="group" aria-required="true"><label for="chair">Chair model</label><input type="text" id="chair"></div>
<div class="field"><label for="lamp" title="Required">Lamp model</label><input type="text" id="lamp"></div>
<div class="field"><label for="rug" class="label not-required">Rug model</label><input type="text" id="rug"></div>
""", {"mug", "chair", "lamp"}),
    "workday": ("""
<div><label>Commute mode</label><button type="button" id="commute" aria-haspopup="listbox"
  aria-label="Commute mode Select One Required">Select One</button></div>
""", {"commute"}),
}


def add_markup(form: Form, html: str) -> None:
    form.page.evaluate("""html => {
        const box = document.createElement('div');
        box.innerHTML = html;
        (document.querySelector('form') || document.body).prepend(box);
        box.querySelectorAll('[data-yesno]').forEach(yesNoButtons);
        box.querySelectorAll('input:not([tabindex]), [aria-haspopup="listbox"]').forEach(el => {
            if (el.tagName === 'BUTTON') window.state[el.id] = ''; else field(el);
        });
    }""", html)


@pytest.mark.parametrize("site", MARKS)
def test_a_required_mark_is_read_the_way_each_site_shows_it(open_form, site):
    html, keys = MARKS[site]
    form = open_form(site, before=lambda f: add_markup(f, html))
    form.filled()
    added = keys | ({"extra"} if site == "ashby" else {"rug"} if site == "greenhouse" else set())
    assert form.marked() & added == keys
    assert "hidden_bicycle" not in form.state() or not form.state()["hidden_bicycle"]


BLOCKS = """
<div role="group" aria-labelledby="work-h"><h3 id="work-h">Work Experience</h3>
  <div role="group" aria-labelledby="work1-h"><h4 id="work1-h">Work Experience 1</h4>
    <div><label for="job_location">Location*</label><input id="job_location" type="text" aria-required="true"></div>
    <div><label for="job_country">Country*</label><button type="button" id="job_country" aria-haspopup="listbox"
      aria-required="true" data-lb="Canada|United States">Select One</button></div></div></div>
<fieldset><legend>References</legend>
  <div><label for="ref_name">Name*</label><input id="ref_name" type="text" aria-required="true"></div></fieldset>
<div role="region" aria-label="Emergency Contact">
  <div><label for="sos_email">Email Address*</label><input id="sos_email" type="email" aria-required="true"></div></div>
<div role="group" aria-labelledby="edu-h"><h4 id="edu-h">Education 1</h4>
  <div><label for="edu_school">School or University*</label><input id="edu_school" type="text" aria-required="true"></div></div>
<div><label for="home_location">Location*</label><input id="home_location" type="text" aria-required="true"></div>
"""


@pytest.mark.parametrize("site", ["workday"])  # the parameter tells `agent` which job is in progress
def test_a_past_jobs_and_another_persons_fields_stay_empty_and_marked(open_form, site):
    form = open_form(site, before=lambda f: add_markup(f, BLOCKS))
    form.filled()
    state, left = form.state(), {"job_location", "job_country", "ref_name", "sos_email"}
    assert {key: state[key] for key in left} == dict.fromkeys(left, "")
    assert left <= form.marked()
    assert state["edu_school"] == "Example State University, Testville"
    assert state["home_location"] == "Testville, CA"
    assert not {"edu_school", "home_location"} & form.marked()


# ------------------------------------------------------------------------------------------------ as the real sites do it
def ashby_boxes(prefix: str, question: str, options: list[str], required: bool) -> str:
    """Ashby's "select all that apply": every box is named after its own option."""
    boxes = "".join(
        f'<div class="_option_x ashby-application-form-input-checkbox-group-option"><span><input type="checkbox" '
        f'id="{prefix}-labeled-checkbox-{i}" name="{o}"></span><label for="{prefix}-labeled-checkbox-{i}">{o}</label></div>'
        for i, o in enumerate(options))
    mark = " _required_ab1" if required else ""
    return ('<fieldset class="_container_x _fieldEntry_y ashby-application-form-input-checkbox-group">'
            f'<label class="_heading_x _label_y{mark} ashby-application-form-question-title" for="{prefix}">{question}</label>'
            f"{boxes}</fieldset>")


OFFICES, VISITS = "Which offices could you work in?", "Which offices have you visited?"
LIFT, NOTICE = "Can you lift a small box?", "I've read the Applicant Privacy Notice"
GROUPS = ('<style>._required_ab1::after { content: "*"; }</style>'
          + ashby_boxes("A", OFFICES, ["San Diego, California", "Otherton"], True)
          + ashby_boxes("B", VISITS, ["San Diego, California", "Elsewhere"], False)
          + ashby_boxes("C", LIFT, ["Yes, I can"], True)
          + ashby_boxes("D", "Privacy", [NOTICE], True))


def ticked(form: Form) -> list[str]:
    return form.page.evaluate("""() => [...document.querySelectorAll('[class*="checkbox-group"] input:checked')]
        .map(el => el.id)""")


def outlines(form: Form, inside: str) -> int:
    return form.page.evaluate("""css => [...document.querySelectorAll(css)]
        .flatMap(n => [n, ...n.querySelectorAll('*')]).filter(n => n.style.outline).length""", inside)


@pytest.mark.parametrize("site", ["ashby"])  # the parameter tells `agent` which job is current
def test_ashbys_checkbox_groups_are_read_by_their_box(open_form, agent, site):
    form = open_form(site, before=lambda f: add_markup(f, GROUPS))
    form.filled()
    groups = "fieldset.ashby-application-form-input-checkbox-group"
    needs = form.page.locator("#ra-panel .ra-need")
    assert ticked(form) == ["D-labeled-checkbox-0"]  # the privacy notice is ticked as before
    for question, count in ((OFFICES, 1), ("Yes, I can", 1), (VISITS, 0), ("San Diego", 0), ("Name", 0)):
        assert needs.get_by_text(question, exact=True).count() == count, question
    assert outlines(form, f"{groups}:nth-of-type(1)") == 1
    assert outlines(form, groups) == 2  # the offices and the single required box
    agent.answers(CONTACT + SELF_ID + f"- {OFFICES}: San Diego, California\n")
    form.fill_again()
    assert ticked(form) == ["A-labeled-checkbox-0", "D-labeled-checkbox-0"]
    assert needs.get_by_text(OFFICES, exact=True).count() == 0


# Greenhouse's style sheet takes the outline off its dropdowns, and each option of a question sits in its own box.
NO_OUTLINE = "<style>*, .select__control { outline: 0px !important; }</style>"
WRAPPED = ('<fieldset><legend>Which shift can you work?*</legend>'
           '<div><input type="radio" id="early" name="shift" required><label for="early">Early</label></div>'
           '<div><input type="radio" id="late" name="shift"><label for="late">Late</label></div></fieldset>')


def outlined_boxes(form: Form) -> list[dict]:
    """The marked boxes, as the browser draws them."""
    return form.page.evaluate("""() => [...document.querySelectorAll('[data-ra-marked]')].map(b => ({
        style: getComputedStyle(b).outlineStyle, width: getComputedStyle(b).outlineWidth,
        ids: [...b.querySelectorAll('input, select, textarea')].map(i => i.id) }))""")


@pytest.mark.parametrize("site", ["greenhouse"])
def test_the_outline_shows_over_the_sites_css_and_goes_again(open_form, site):
    form = open_form(site, before=lambda f: add_markup(f, NO_OUTLINE + WRAPPED))
    form.filled()
    boxes = outlined_boxes(form)
    assert boxes and all((b["style"], b["width"]) == ("solid", "3px") for b in boxes), boxes
    group = [b for b in boxes if "early" in b["ids"]]
    assert len(group) == 1 and group[0]["ids"] == ["early", "late"]  # the whole question, not its first option
    form.page.locator("#late").check()
    form.fill_again()
    assert not [b for b in outlined_boxes(form) if "late" in b["ids"]]
    assert form.page.evaluate("() => document.querySelector('#late').closest('fieldset').style.outline") == ""


def ashby_date(label: str) -> str:
    months = "".join(f"<option>{m}</option>" for m in ("Month...", "May", "June"))
    years = "".join(f"<option>{y}</option>" for y in ("Year...", "2026", "2027"))
    return f'<div><label>{label}</label><div><select>{months}</select><select>{years}</select></div></div>'


EDUCATION = ('<div class="ashby-application-form-input-education-entry">'
             '<div class="ashby-application-form-input-education-entry-header"><span>Education</span>'
             '<button type="button">Delete</button></div>'
             + ashby_date("Start Date") + ashby_date("End Date") + "</div>")


@pytest.mark.parametrize("site", ["ashby"])
def test_ashbys_education_dates_are_not_the_job_start_date(open_form, site):
    form = open_form(site, before=lambda f: add_markup(f, EDUCATION))
    form.filled()
    values = form.page.evaluate("""() => [...document.querySelectorAll(
        '.ashby-application-form-input-education-entry select')].map(s => s.value)""")
    assert values == ["Month...", "Year...", "May", "2027"]


def lever_upload(question: str, key: str) -> str:
    return ('<ul><li class="application-question custom-question"><div><div class="application-label full-width file-upload">'
            f'<div class="text">{question}<span class="required">✱</span></div></div>'
            '<div class="application-field full-width"><a href="#" class="upload-file-overlay"><span class="filename"></span>'
            '<span class="default-label">Upload file</span>'
            f'<input type="file" class="application-file-input" name="cards[23031ce5][{key}]"></a></div></div></li></ul>')


@pytest.mark.parametrize("site", ["lever"])
def test_levers_custom_uploads_go_by_their_question(open_form, site):
    transcript = "Please upload your most recent transcript:"
    markup = lever_upload(transcript, "field0") + lever_upload("Please upload your cover letter:", "field1")
    form = open_form(site, before=lambda f: add_markup(f, markup))
    form.filled()
    assert form.page.locator("#ra-panel .ra-need").get_by_text(transcript, exact=True).count() == 1
    files = form.page.evaluate("""() => [...document.querySelectorAll('.application-file-input')]
        .map(el => el.files.length ? el.files[0].name : '')""")
    assert files == ["", COVER_NAME]
    assert form.state()["resume"] == RESUME_NAME


# ------------------------------------------------------------------------------------------------ saved answers only
PLACES = """
<div class="_fieldEntry_a1"><label class="_label_a1">Where do you plan on working from (for payroll tax purposes)?</label>
  <div><input type="text" role="combobox" id="from" autocomplete="off" aria-required="true"
    data-ac="Otherton, California, United States|Testville, California, United States"></div></div>
<div class="_fieldEntry_a1"><label class="_label_a1">Are you located in the US?</label>
  <div class="_yesno_a1" data-yesno="in_us"><button type="button">Yes</button><button type="button">No</button></div></div>
<div class="_fieldEntry_a1"><label class="_label_a1">Are you open to relocating to Otherton?</label>
  <div class="_yesno_a1" data-yesno="move"><button type="button">Yes</button><button type="button">No</button></div></div>
"""


def add_places(form: Form) -> None:
    form.page.evaluate("""html => {
        const box = document.createElement('div');
        box.innerHTML = html;
        document.querySelector('form').prepend(box);
        wire(box);
    }""", PLACES.replace('class="_label_a1"', 'class="_label_a1 _required_ab1"'))


@pytest.mark.parametrize("site", ["ashby"])
def test_where_he_will_work_is_answered_only_from_a_saved_line(open_form, agent, site):
    agent.answers(CONTACT + SELF_ID + "- Are you open to relocating to Elsewhere?: Yes\n")
    form = open_form(site, before=add_places)
    form.filled()
    state = form.state()
    assert [state["from"], state["in_us"], state["move"]] == ["", "", ""]  # a yes for another town is no answer
    assert {"from", "in_us", "move"} <= form.marked()
    agent.answers(CONTACT + SELF_ID + "- Where will you be working from?: Otherton, CA\n"
                  "- Do you currently reside in the United States?: Yes\n"
                  "- Would you be willing to relocate to Otherton?: No\n")
    form.fill_again()
    state = form.state()
    assert [state["from"], state["in_us"], state["move"]] == ["Otherton, California, United States", "Yes", "No"]
    assert not {"from", "in_us", "move"} & form.marked()


# ------------------------------------------------------------------------------------------------ Ashby's own extras
@pytest.mark.parametrize("site", ["ashby"])  # the parameter tells `agent` which job is current
def test_ashbys_autofill_from_resume_box_is_left_alone(open_form, site):
    form = open_form(site)
    form.filled()
    box = ".ashby-application-form-autofill-input-root"
    assert form.page.eval_on_selector(f"{box} input", "el => el.files.length") == 0
    assert outlines(form, box) == 0
    assert form.file_text("resume") == RESUME


@pytest.mark.parametrize("site", ["ashby"])
def test_ashbys_calendar_is_closed_once_the_date_is_in(open_form, site):
    form = open_form(site)
    form.filled()
    assert form.page.locator(".react-datepicker").count() == 0
    assert form.page.input_value("#grad") == "May 2027" and form.state()["grad"] == "May 2027"
    form.page.locator("#grad").focus()  # the stand-in does open, and a blur does not close it
    form.page.locator("#grad").blur()
    assert form.page.locator(".react-datepicker").count() == 1


# ------------------------------------------------------------------------------------------------ graduation by typing
@pytest.mark.parametrize("terms, want", [
    (["Winter 2026", "Spring 2027", "Summer 2027", "Fall 2027"], "Spring 2027"),
    (["January 2027", "December 2027"], ""),
])
@pytest.mark.parametrize("site", ["ashby"])  # the parameter tells `agent` which job is current
def test_a_graduation_list_that_opens_only_when_typed_in(open_form, site, terms, want):
    def add(form):
        form.page.evaluate("""terms => {
            const box = document.createElement('div');
            box.innerHTML = '<div class="_fieldEntry_a1"><label class="_label_a1">When do you graduate?</label>' +
                '<div><input type="text" role="combobox" id="when" autocomplete="off" aria-required="true"></div></div>';
            box.querySelector('input').dataset.ac = terms.join('|');
            document.querySelector('form').prepend(box);
            wire(box);
        }""", terms)

    form = open_form("ashby", before=add)
    form.filled()
    assert form.state()["when"] == want
    assert ("when" in form.marked()) == (not want)


# ------------------------------------------------------------------------------------------------ the panel
def counts(form: Form) -> tuple[int, int]:
    text = form.page.locator("#ra-panel").inner_text()
    filled = re.search(r"Filled (\d+) fields?\.", text)
    need = re.search(r"(\d+) needs? you", text)
    return int(filled[1]), int(need[1]) if need else 0


@pytest.mark.parametrize("site", SITES)
def test_the_panel_counts_what_the_page_holds(open_form, site):
    form = open_form(site)
    form.filled()
    held = sum(bool(v) for v in form.state().values())
    needs = form.page.locator("#ra-panel .ra-need")
    assert counts(form) == (held, len(form.marked()))
    assert needs.count() == len(form.marked())
    form.fill_again()
    assert counts(form) == (held, len(form.marked())), "a second fill counts what is still there"


# As Discord's and Databricks' own style sheets do to every button on the page.
DARK_BUTTONS = "button { background: transparent !important; color: #111 !important; border: 0 !important }"


def test_the_panels_buttons_keep_their_look_over_the_sites_css(open_form, monkeypatch):
    served = autofill.userscript  # an old copy of the script, so that the panel offers the install button too
    monkeypatch.setattr(autofill, "userscript", lambda: re.sub(r"const VERSION = '[^']*'", "const VERSION = '1.0'", served()))
    form = open_form("greenhouse", before=lambda f: f.page.add_style_tag(content=DARK_BUTTONS))
    form.filled()
    looks = form.page.eval_on_selector_all("#ra-panel button", """buttons => buttons.map(b => {
        const s = getComputedStyle(b);
        return [b.id || b.className, s.color, s.backgroundColor, s.borderTopStyle];
    })""")
    white, yellow, dark = "rgb(255, 255, 255)", "rgb(255, 204, 0)", "rgb(34, 34, 34)"
    assert {name for name, *_ in looks} == {"ra-fill", "ra-hide", "ra-update", "ra-need"}
    for name, color, background, border in looks:
        assert (color, background, border) == (yellow if name == "ra-need" else white, dark, "solid"), name


def test_a_click_in_the_panel_goes_to_the_field(open_form):
    form = open_form("greenhouse")
    form.filled()
    needs = form.page.locator("#ra-panel .ra-need")
    for label, key in (("favorite sandwich", "sandwich"), ("Writing sample", "sample")):
        form.page.evaluate("window.scrollTo(0, 0)")
        needs.filter(has_text=label).click()
        form.page.wait_for_function("""key => {
            const r = document.getElementById(key).closest('[style*="outline"]').getBoundingClientRect();
            return r.top >= 0 && r.bottom <= window.innerHeight;
        }""", arg=key)
    form.page.fill("#sandwich", "Rye")
    before = counts(form)
    form.fill_again()
    assert counts(form) == (before[0], before[1] - 1)
    assert needs.filter(has_text="sandwich").count() == 0


# ------------------------------------------------------------------------------------------------ what he typed himself
@pytest.mark.parametrize("site", ["greenhouse", "lever", "ashby"])
def test_only_what_he_typed_is_sent_when_he_goes_on(open_form, agent, site):
    form = open_form(site)
    form.filled()
    add_markup(form, """<div class="field"><label for="ssn">Social Security Number</label><input type="text" id="ssn"></div>
        <div class="field"><label for="signer">Name</label><input type="text" id="signer" name="signature"></div>
        <div class="field"><label>Type it here to finish <input type="text" name="eeo[disabilitySignature]"></label></div>
        <button type="button">Save and Continue</button>""")
    form.page.get_by_role("button", name="Hide").click()
    assert autofill.STATE.typed == {}, "nothing is sent before he goes on"
    form.page.locator("#sandwich").fill("Grilled cheese")
    form.page.locator("#ssn").fill("000-00-0000")
    form.page.locator("#signer").fill("Jordan Rivera")
    form.page.locator('[name="eeo[disabilitySignature]"]').fill("Jordan Rivera")
    form.page.locator("#shift").select_option("Night")
    form.page.locator('[name="relative"][value="No"]').check()
    form.page.get_by_role("button", name="Save and Continue").click()
    for _ in range(50):
        if autofill.STATE.typed:
            break
        form.page.wait_for_timeout(100)
    got = {q: x["a"] for q, x in autofill.STATE.typed["a1"].items()}
    assert got == {"What is your favorite sandwich?": "Grilled cheese", "Preferred shift": "Night",
                   "Do you have a relative who works here?": "No"}
