"""Which saved answer goes into which form field. A wrong match goes straight to an employer, so every wording here
is pinned: it gets exactly this answer, or it is left for Ryan (LEFT). Made-up applicant, not a real person."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from resume_tools import autofill

LEFT = None

ANSWERS = """# Application answers (made-up applicant)

- Name: Jordan Quinn Rivera (first: Jordan, last: Rivera)
- Email: jordan.rivera@example.org
- Phone: (555) 010-4477
- Location: Testville, CA
- LinkedIn: https://www.linkedin.com/in/jordan-example
- GitHub: https://github.com/jordan-example
- School: Example State University
- GPA: 3.42
- Earliest start date: June 2027
- Authorized to work in the US: Yes
- Sponsorship required: No
- Gender: Female
- Race: Asian
- Veteran status: I am not a protected veteran
- Disability: No, I do not have a disability
- SMS updates: No
- Previously worked at the company: No

## Learned answers
- ZIP code: 00000 (saved 2026-01-05)
- Street address: 1 Test Lane (saved 2026-01-05)
- Are you willing to relocate?: Yes (saved 2026-01-05)
- Salary expectations: 100000 (saved 2026-01-05)
- Do you have 2+ years of Java experience?: Yes (saved 2026-01-05)
- Experience with R: Yes (saved 2026-01-05)
- Signature: I'll do it myself (saved 2026-01-05)
- Pronouns: leave blank (saved 2026-01-05)
- How did you hear about us?: Job board (saved 2026-01-05)
"""

NAME, FIRST, LAST = "Jordan Quinn Rivera", "Jordan", "Rivera"
EMAIL, PHONE, CITY = "jordan.rivera@example.org", "(555) 010-4477", "Testville, CA"
LINKEDIN, GITHUB = "https://www.linkedin.com/in/jordan-example", "https://github.com/jordan-example"
SCHOOL, DEGREE, MAJOR = "Example State University", "Bachelor's", "Computer Science"
GRAD, START = "May 2027", "June 2027"

WORDINGS: list[tuple[str, str | None]] = [
    # names
    ("First Name", FIRST), ("Legal First Name", FIRST), ("Given name", FIRST), ("Preferred First Name", FIRST),
    ("Preferred name", FIRST), ("Last Name", LAST), ("Family name", LAST), ("Surname", LAST), ("Full name", NAME),
    ("Name", NAME), ("Your name", NAME), ("Legal name", NAME), ("First and last name", NAME),
    ("Middle name", LEFT), ("Name of your university", SCHOOL), ("Preferred name pronunciation", LEFT),
    ("Emergency contact first name", LEFT), ("Name of the employee who referred you", LEFT),
    ("Referrer email", LEFT), ("Reference phone number", LEFT), ("Current company name", LEFT),
    ("Legal name of your current employer", LEFT), ("Type your full name as your electronic signature", LEFT),
    # contact
    ("Email", EMAIL), ("Email Address", EMAIL), ("E-mail", EMAIL), ("Phone", PHONE), ("Phone Number", PHONE),
    ("Mobile number", PHONE), ("Telephone", PHONE), ("Phone Extension", LEFT), ("Phone Device Type", LEFT),
    ("Country Phone Code", LEFT), ("Years of mobile development experience", LEFT),
    ("Do you have experience building email infrastructure?", LEFT),
    # where
    ("Location", CITY), ("Location (City)", CITY), ("Current location", CITY), ("City", "Testville"),
    ("City, State", CITY), ("Where are you currently located?", CITY), ("What city do you live in?", CITY),
    ("Where are you based?", CITY), ("Street address", "1 Test Lane"), ("ZIP code", "00000"),
    ("Address", LEFT), ("Address Line 2", LEFT), ("Preferred office location", LEFT),
    ("Which location are you applying for?", LEFT), ("Are you located in the Bay Area?", LEFT),
    # relocation
    ("Are you willing to relocate?", "Yes"), ("Are you open to relocation?", LEFT),
    ("Are you willing to relocate to London?", LEFT), ("Do you require relocation assistance?", LEFT),
    ("Are you able to work from our San Francisco location three days a week?", LEFT),
    # links
    ("LinkedIn Profile", LINKEDIN), ("LinkedIn URL", LINKEDIN), ("GitHub", GITHUB), ("GitHub URL", GITHUB),
    ("Website", GITHUB), ("Portfolio URL", GITHUB), ("Personal website", GITHUB), ("Other links", GITHUB),
    ("Portfolio password", LEFT), ("How many years of experience do you have building websites?", LEFT),
    # work authorization and sponsorship, both polarities
    ("Are you legally authorized to work in the United States?", "Yes"),
    ("Are you authorized to work in the country in which you are applying?", "Yes"),
    ("Are you currently eligible to work in the U.S.?", "Yes"), ("Work authorization", "Yes"),
    ("Do you have the right to work in the US?", "Yes"),
    ("Will you now or in the future require sponsorship for employment visa status (e.g. H-1B)?", "No"),
    ("Do you require visa sponsorship?", "No"), ("Will you need sponsorship to work for us?", "No"),
    ("Sponsorship", "No"), ("Do you require sponsorship to be authorized to work in the US?", "No"),
    ("Are you authorized to work in the US without sponsorship?", "Yes"),
    ("Are you legally authorized to work in the United States without requiring sponsorship?", "Yes"),
    ("Can you work in the US without visa sponsorship?", "Yes"),
    ("Are you able to work in the United States and will not require sponsorship?", "Yes"),
    ("Are you authorized to work in the US without restriction?", "Yes"),
    ("Do you require sponsorship? Answer No if you can work without restriction.", LEFT),
    ("Are you authorized to work in Canada?", LEFT), ("Do you require sponsorship to work in the UK?", LEFT),
    ("What is your current visa status?", LEFT), ("Which visa do you hold?", LEFT),
    ("Are you currently on an F-1 visa?", LEFT), ("Immigration status", LEFT),
    ("Are you a U.S. citizen or permanent resident?", LEFT),
    ("Are there any restrictions on your work authorization?", LEFT),
    ("Will your work authorization expire within a year?", LEFT),
    # start date and availability
    ("Start date", START), ("Earliest start date", START), ("What is your earliest possible start date?", START),
    ("When can you start?", START), ("If hired, when could you start?", START),
    ("When are you available to start?", START), ("Desired start date", START), ("Availability", START),
    ("Start date month", LEFT), ("Start date year", LEFT), ("End date year", LEFT),
    ("Education start date", LEFT), ("What is your availability for a phone screen next week?", LEFT),
    ("Do you have experience with high availability systems?", LEFT), ("Notice period", LEFT),
    # salary
    ("Salary expectations", "100000"), ("What are your salary expectations?", "100000"),
    ("Desired salary", "100000"), ("What is your current salary?", LEFT), ("Current compensation", LEFT),
    ("What are your hourly salary expectations?", LEFT),
    # years of experience and skills
    ("Years of experience", LEFT), ("How many years of professional software experience do you have?", LEFT),
    ("Do you have 2+ years of Java experience?", "Yes"), ("Do you have 5+ years of Java experience?", LEFT),
    ("Experience with R", "Yes"), ("Experience with C", LEFT), ("Experience with C++", LEFT),
    ("Which programming languages are you proficient in?", LEFT), ("Coding languages", LEFT),
    ("Have you ever worked with Kubernetes?", LEFT), ("Have you debugged a race condition?", LEFT),
    ("What data sources have you worked with?", LEFT), ("Have you contributed to open source projects?", LEFT),
    ("Do you have experience with distributed mechanisms?", LEFT), ("How did you learn Python?", LEFT),
    ("Languages", "English"), ("What languages do you speak?", "English"), ("Spoken languages", "English"),
    # school, degree, graduation
    ("School", SCHOOL), ("University", SCHOOL), ("College or University", SCHOOL), ("School Name", SCHOOL),
    ("Which university are you currently attending?", SCHOOL), ("What school do you attend?", SCHOOL),
    ("High school name", LEFT), ("Will you be returning to school after this internship?", LEFT),
    ("Are you currently enrolled in an accredited university?", LEFT),
    ("Have you worked at a financial institution?", LEFT),
    ("Degree", DEGREE), ("Highest degree", DEGREE), ("Which degree are you pursuing?", DEGREE),
    ("Degree type", DEGREE), ("Do you have a Master's degree?", LEFT), ("Do you have a college degree?", LEFT),
    ("To what degree are you comfortable with ambiguity?", LEFT),
    ("Discipline", MAJOR), ("Major", MAJOR), ("What is your major?", MAJOR), ("Field of study", MAJOR),
    ("College major", MAJOR), ("What is your degree in?", MAJOR),
    ("What was your major accomplishment last year?", LEFT),
    ("Do you have a degree in a related field of study?", LEFT),
    ("Graduation date", GRAD), ("Expected graduation date", GRAD), ("When do you expect to graduate?", GRAD),
    ("Expected graduation month and year", GRAD), ("Graduation month", "May"), ("Graduation year", "2027"),
    ("What year did you graduate from your most recent degree program?", "2027"),  # the year, not the degree
    ("What year will you graduate?", "2027"), ("Will you graduate before June 2027?", LEFT),
    ("Have you graduated?", LEFT), ("Are you a graduate student?", LEFT), ("High school graduation year", LEFT),
    # GPA (the field is optional here; required GPA fields are tested below)
    ("GPA", LEFT), ("Undergraduate GPA", LEFT), ("College GPA", LEFT), ("What was your GPA at graduation?", LEFT),
    # demographics
    ("Gender", "Female"), ("Gender identity", "Female"), ("Sex", "Female"), ("Race", "Asian"),
    ("Race / Ethnicity", "Asian"), ("Veteran Status", "I am not a protected veteran"),
    ("Are you a protected veteran?", "I am not a protected veteran"),
    ("Disability Status", "No, I do not have a disability"),
    ("Pronouns", LEFT), ("Preferred gender pronouns", LEFT), ("Do you identify as transgender?", LEFT),
    ("Sexual orientation", LEFT), ("Are you the spouse of a veteran?", LEFT),
    ("Do you need a disability accommodation for your interview?", LEFT),
    ("Are you comfortable calculating risk under pressure?", LEFT),
    # how did you hear
    ("How did you hear about us?", "Job board"), ("How did you hear about this job?", "Job board"),
    ("Where did you find this position?", "Job board"), ("Source", "Job board"),
    ("How did you hear about us? (e.g. LinkedIn, GitHub, a friend)", "Job board"),
    # previous employment
    ("Have you previously worked at Acme?", "No"), ("Have you previously been employed by Acme?", "No"),
    ("Have you ever worked for Acme or its subsidiaries?", "No"),
    ("Are you a current or former employee of Acme?", "No"), ("Have you worked at Visa before?", "No"),
    ("Have you previously applied to Acme?", LEFT), ("Have you previously worked at a startup?", LEFT),
    ("Are you a current or former government employee?", LEFT), ("Have you ever been employed?", LEFT),
    # age, clearance, agreements
    ("Are you at least 18 years of age?", "Yes"), ("Are you 18 years or older?", "Yes"),
    ("Are you under 18 years of age?", LEFT), ("Do you have at least 18 months of experience?", LEFT),
    ("Do you have an active security clearance?", "No"), ("Are you able to obtain a security clearance?", LEFT),
    ("What level of security clearance do you hold?", LEFT),
    ("Are you currently subject to a non-compete agreement?", "No"),
    ("Are you willing to sign a non-compete agreement?", LEFT),
    ("Do you agree to our arbitration agreement?", LEFT), ("Do you consent to a background check?", LEFT),
    ("Would you like to receive SMS text messages about your application?", "No"),
    # other wordings of the above, and their look-alikes
    ("Phone number (including country code)", PHONE), ("Phone Country Code", LEFT), ("Name of School", SCHOOL),
    ("Level of degree", DEGREE), ("Most recent degree obtained", LEFT), ("School city", LEFT), ("School year", LEFT),
    ("What date are you available to begin employment?", START), ("Start date at your current job", LEFT),
    ("Desired annual salary", "100000"), ("Have you worked for Acme before?", "No"),
    ("How did you first hear about this opportunity?", "Job board"), ("Please tell us how you heard about this opportunity.", "Job board"),
    ("Where do you currently reside?", CITY),
    ("Are you eligible to work in the US without the need for employer sponsorship?", "Yes"),
    ("Can you provide proof of eligibility to work in the US?", "Yes"),
    ("Are you authorized to work in Toronto?", LEFT), ("Is your work authorization temporary?", LEFT),
    ("Are you authorized to work in the US on a permanent basis?", LEFT),
    ("Have you ever been sponsored for a visa?", LEFT),
    ("Do you have experience building accessibility software for people with disabilities?", LEFT),
    # negations and two-part questions
    ("Are you legally authorized to work in the US and not in need of sponsorship?", "Yes"),
    ("Are you authorized to work in the US and don't require sponsorship?", "Yes"),
    ("Are you authorized to work in the US, not requiring sponsorship?", "Yes"),
    ("Are you authorized to work in the US with no sponsorship?", "Yes"),
    ("Will you now or in the future require sponsorship, including but not limited to H-1B?", "No"),
    ("Do you require sponsorship for work authorization?", "No"),
    ("Are you authorized to work in the US and will not now or in the future require sponsorship?", LEFT),
    ("Are you legally authorized to work in the US and will you require sponsorship?", LEFT),
    ("Are you authorized to work in the US or do you need sponsorship?", LEFT),
    ("Is it true that you will never need visa sponsorship?", LEFT), ("You won't require sponsorship, correct?", LEFT),
    ("Are you not legally authorized to work in the US?", LEFT),
    # country (the phone field's)
    ("Country", "United States"), ("Country*", "United States"),
    # real Greenhouse questions that look like one with a built-in answer and ask something else
    ("Do you know any current or former employee or consultant of Point72 or any of its affiliates?", LEFT),
    ('What is your current salary (AUD)? If you are a recent graduate or not currently employed full-time, please write "N/A"',
     LEFT),
    ("How do you pronounce your name? (e.g., 'An-na' or 'Ah-na')", LEFT),
    ("We care about addressing everyone correctly. To help us get it right, please write out how your name is "
     "pronounced phonetically to share with the hiring team.", LEFT),
    ("Non-compete length (in months)", LEFT), ("Non-compete/Notice period comments", LEFT),
    ("Current degree start date", LEFT), ("Current degree end date", LEFT), ("Website UID", LEFT),
    ("Graduation year and month for your highest education.", GRAD),
    # made-up wordings of the same
    ("Do you have an active security clearance or are you a U.S. citizen?", LEFT),
    ("This role requires a security clearance. Are you a US citizen?", LEFT),
    ("Can you get a security clearance?", LEFT), ("Would you be comfortable applying for a security clearance?", LEFT),
    ("Is your security clearance currently inactive?", LEFT), ("Are you free of any non-compete agreements?", LEFT),
    ("Are you bound by any agreement (non-compete, NDA) that would not prevent you from working here?", LEFT),
    ("If you are not at least 18 years of age, can you provide a work permit?", LEFT),
    ("Is anyone in your family a current or former Acme employee?", LEFT),
    # and the plain questions next to them, still answered
    ("Are you currently subject to any non-compete or non-solicitation agreement that would impact your ability to "
     "work at Airbnb or prevent you from accepting a job offer from Airbnb?", "No"),
    ("Are you currently subject to any agreement with a former employer/third party (such as a non-solicitation or "
     "non-compete agreement) that may potentially limit your ability to perform the duties of the position you are "
     "applying for", "No"),
    ("Do you have a security clearance?", "No"), ("Do you currently hold an active US security clearance?", "No"),
    ("Have you ever worked for the Acme family of companies?", "No"),
    ("Are you a current or former employee of Acme or a related company?", "No"),
    ("Are you a current security clearance holder?", "No"), ("Have you signed a non-compete agreement?", "No"),
    ("Month and year of graduation", GRAD),
    ("How do you pronounce your first name?", LEFT), ("Last name pronunciation", LEFT),
    ("What degree will you have by your start date?", DEGREE), ("Start date of your current degree", LEFT),
    # must be left blank
    ("Signature", LEFT), ("Today's date", LEFT), ("Social Security Number", LEFT), ("Date of birth", LEFT),
    ("Country of citizenship", LEFT), ("Nickname", LEFT), ("Twitter handle", LEFT), ("References", LEFT),
    ("Are you related to anyone who works here?", LEFT), ("Have you ever been terminated from a job?", LEFT),
    ("What is your favorite programming language?", LEFT), ("Are you comfortable working weekends?", LEFT),
    ("Tell us about a time you disagreed with a teammate about gender diversity goals", LEFT),
    ("Why do you want to work at our university lab?", LEFT), ("Describe your experience with GitHub Actions", LEFT),
    ("", LEFT),
]

CHECKBOXES: list[tuple[str, bool]] = [
    ("I acknowledge that I have read the privacy policy", True),
    ("I consent to the processing of my data as described in the Privacy Notice", True),
    ("I have read and agree to the Terms of Service", True), ("I understand and agree", True),
    ("I agree to the mutual arbitration agreement", False), ("I agree to the non-compete terms", False),
    ("I consent to a background check", False), ("I consent to receive SMS text messages", False),
    ("I agree to receive marketing emails", False),
    ("I consent to being contacted about future opportunities", False),
    ("I acknowledge that I will not be offered visa sponsorship", False),
    ("I understand that this role requires me to relocate", False), ("Subscribe to our newsletter", False),
]


@pytest.fixture
def answers_cfg(cfg):
    (cfg.data_dir / "application_answers.md").write_text(ANSWERS, encoding="utf-8")
    return cfg


def fill(cfg, label: str, typ: str = "text", options: list[str] | None = None, required: bool = False,
         location: str = "Testville, CA", company: str = "Examplecorp"):
    """What the form gets for one field: the value, the option or True for a ticked box; LEFT when it is Ryan's."""
    field = {"id": "f", "label": label, "type": typ, "options": options or [], "required": required}
    job = SimpleNamespace(location=location, company=company, cover_pdf=cfg.jobs_dir / "no_cover.pdf",
                          folder=cfg.jobs_dir)
    plan = autofill.build_plan(cfg, job, [field], None, None)
    if not plan["fills"]:
        return LEFT
    got = plan["fills"][0]
    return got.get("value", got.get("option", got.get("type_text", got.get("check"))))


def test_table_is_large_and_has_no_repeats():
    labels = [w for w, _ in WORDINGS]
    assert len(labels) >= 120
    assert len(labels) == len(set(labels))


@pytest.mark.parametrize("label,expected", WORDINGS, ids=[w or "(no label)" for w, _ in WORDINGS])
def test_wording(answers_cfg, label, expected):
    assert fill(answers_cfg, label) == expected


@pytest.mark.parametrize("label,ticked", CHECKBOXES, ids=[w for w, _ in CHECKBOXES])
def test_checkbox(answers_cfg, label, ticked):
    assert fill(answers_cfg, label, "checkbox") == (True if ticked else LEFT)


BARE = ["Acknowledge", "Acknowledge/Confirm", "I agree", "I understand and agree"]
HARMFUL = ["Mutual Arbitration Agreement", "I agree to a background check and drug test",
           "Are you willing to relocate?", "Non-compete"]


def box(cfg, label: str, required: bool = True, **around) -> str:
    """"ticked", "missing" (outlined for Ryan) or "left"."""
    field = {"id": "f", "label": label, "type": "checkbox", "required": required, **around}
    plan = autofill.build_plan(cfg, None, [field], None, None)
    return "ticked" if plan["fills"] else "missing" if plan["missing"] else "left"


@pytest.mark.parametrize("question", HARMFUL)
@pytest.mark.parametrize("label", BARE)
def test_a_bare_box_under_a_harmful_question_is_left(answers_cfg, label, question):
    for around in ({"sections": [question]}, {"q": question}):
        assert box(answers_cfg, label, **around) == "missing"
        assert box(answers_cfg, label, required=False, **around) == "left"


@pytest.mark.parametrize("label", BARE + ["Acknowledged*", "I acknowledge.", "I consent", "I understand"])
def test_a_bare_box_needs_a_privacy_or_terms_question(answers_cfg, label):
    for question in ("Privacy Notice", "Review our Notice at Collection", "Point of Data Transfer", "Terms of Use"):
        assert box(answers_cfg, label, q=question) == "ticked"
        assert box(answers_cfg, label, sections=[question]) == "ticked"
    assert box(answers_cfg, label, q="Weekend shifts are part of this job") == "missing"
    assert box(answers_cfg, label, sections=["Weekend shifts are part of this job"]) == "missing"
    assert box(answers_cfg, label, q=label, sections=[]) == "ticked"  # nothing else is said


def test_a_full_consent_label_needs_no_privacy_question(answers_cfg):
    label = "I acknowledge that I have read the privacy policy"
    assert box(answers_cfg, label, sections=["Weekend shifts are part of this job"]) == "ticked"
    assert box(answers_cfg, label, sections=["Mutual Arbitration Agreement"]) == "missing"


@pytest.mark.parametrize("label,expected", [
    ("GPA", "3.42"), ("Undergraduate GPA", "3.42"), ("Cumulative GPA", "3.42"), ("College GPA", "3.42"),
    ("What was your GPA at graduation?", "3.42"), ("High school GPA", LEFT), ("Major GPA", LEFT),
    ("GPA (Graduate)", LEFT), ("GPA (Doctorate)", LEFT), ("Graduate GPA", LEFT), ("Master's GPA", LEFT),
    ("What is your graduate degree GPA?", LEFT), ("What was your GPA in your graduate program?", LEFT)])
def test_required_gpa(answers_cfg, label, expected):
    assert fill(answers_cfg, label, required=True) == expected


@pytest.mark.parametrize("label,options,expected", [
    ("Are you authorized to work in the US?", ["Yes", "No"], "Yes"),
    ("Do you require sponsorship?", ["Yes", "No"], "No"),
    ("Gender", ["Male", "Female", "Decline to self-identify"], "Female"),
    ("School", ["Example State University", "Other"], SCHOOL),
    ("Do you require sponsorship?", ["Not sure", "Yes"], LEFT),
    ("Do you require sponsorship?", ["None of the above", "Yes"], LEFT),
    ("Degree", ["Bachelor's Degree", "Master's Degree"], "Bachelor's Degree"),
    ("Favorite color", ["Red", "Blue"], LEFT),
    ("Are you authorized to work in the US?", ["Yes, with sponsorship", "Yes, without sponsorship", "No"], LEFT),
    ("Are you authorized to work in the US?", ["Yes, with sponsorship", "Yes"], "Yes"),
    ("Are you authorized to work in the US?", ["No", "Yes, I am authorized"], "Yes, I am authorized"),
    ("Are you authorized to work in the US?", ["I am", "I am not"], LEFT),
    ("Do you require sponsorship?", ["Yes", "No, not now or later", "No, but I will later"], LEFT),
    ("Do you require sponsorship?", ["Yes", "No, I do not"], "No, I do not"),
    # never the neighbouring or opposite answer
    ("Veteran Status", ["I am a protected veteran", "I am not a veteran"], LEFT),
    ("Veteran Status", ["I am a veteran", "I am not a veteran", "Decline to self-identify"], LEFT),
])
def test_dropdown(answers_cfg, label, options, expected):
    assert fill(answers_cfg, label, "select", options) == expected


@pytest.mark.parametrize("want,options,expected", [
    ("I am not a protected veteran", ["I am a protected veteran", "I am not a veteran"], LEFT),
    ("University of California, Berkeley",
     ["University of California, Davis", "University of California, Los Angeles", "Other"], LEFT),
    ("San Francisco, CA", ["San Jose, CA", "Oakland, CA"], LEFT),
    ("I do not wish to answer", ["I do", "I do not"], LEFT),
    ("Computer Science", ["Computer Science and Engineering", "Computer Science (Theory)"], LEFT),
    ("I am not a protected veteran", ["I am a veteran", "I am not a veteran", "Decline to self-identify"], LEFT),
    ("Prefer not to say", ["Male", "Decline to self-identify"], "Decline to self-identify"),
    ("Prefer not to say", ["I don't wish to answer", "Decline to self-identify"], LEFT),
    ("I do not wish to answer", ["Yes", "I don't wish to answer"], "I don't wish to answer"),
    ("Berkeley, University of California", ["University of California, Berkeley", "Other"],
     "University of California, Berkeley"),
    ("University of California, Berkeley",
     ["University of California - Davis", "University of California - Berkeley"],
     "University of California - Berkeley"),
    ("Bachelor's", ["Bachelor's Degree", "Master's Degree"], "Bachelor's Degree"),
    ("Asian", ["Asian (Not Hispanic or Latino)", "White"], "Asian (Not Hispanic or Latino)"),
    ("May 2027", ["May 2027 - August 2027", "December 2027"], "May 2027 - August 2027"),
    ("Job board", ["Job Board (Indeed, etc)", "Referral"], "Job Board (Indeed, etc)"),
    ("Job board", ["Job board (online)", "Job Board (online)"], "Job Board (online)"),
    ("San Francisco, CA", ["San Francisco", "San Jose"], "San Francisco"),
    ("Veteran, not protected", ["Veteran", "Other"], LEFT),
    ("Veteran who isn't protected", ["Veteran", "Other"], LEFT),
])
def test_choose(want, options, expected):
    assert autofill.choose(options, want) == expected


@pytest.mark.parametrize("label,saved,expected", [
    ("Do you have an active security clearance?", "Yes", "Yes"),
    ("Are you at least 18 years of age?", "No", "No"),
    ("Are you currently subject to a non-compete agreement?", "Yes", "Yes"),
    ("Non-compete length (in months)", "6", "6"),
    ("Do you have an active security clearance?", "leave blank", LEFT),
])
def test_a_saved_answer_beats_the_built_in_one(cfg, label, saved, expected):
    (cfg.data_dir / "application_answers.md").write_text(f"{ANSWERS}- {label}: {saved}\n", encoding="utf-8")
    assert fill(cfg, label) == expected


def test_an_unmatched_known_answer_is_left_for_ryan(answers_cfg):
    options = ["I am a protected veteran", "I am not a veteran"]
    assert fill(answers_cfg, "Veteran Status", "select", options) == LEFT
    field = {"id": "f", "label": "Veteran Status", "type": "select", "options": options, "required": False}
    assert autofill.build_plan(answers_cfg, None, [field], None, None)["missing"] == ["f"]


@pytest.mark.parametrize("kind", ["select", "radio", "buttons", "checkboxes"])
def test_two_yes_options_are_marked_for_ryan(answers_cfg, kind):
    field = {"id": "f", "label": "Are you authorized to work in the US?", "type": kind, "options": ["Yes, with sponsorship", "Yes, without sponsorship"]}
    for required in (True, False):
        plan = autofill.build_plan(answers_cfg, None, [{**field, "required": required}], None, None)
        assert (plan["fills"], plan["missing"]) == ([], ["f"])


@pytest.mark.parametrize("authorized,sponsorship,expected", [
    ("Yes", "No", "Yes"), ("Yes", "Yes", "No"), ("No", "Yes", "No"), ("Yes", "It depends", LEFT)])
def test_without_sponsorship_follows_both_answers(cfg, authorized, sponsorship, expected):
    text = ANSWERS.replace("in the US: Yes", f"in the US: {authorized}").replace(
        "Sponsorship required: No", f"Sponsorship required: {sponsorship}")
    (cfg.data_dir / "application_answers.md").write_text(text, encoding="utf-8")
    assert fill(cfg, "Are you authorized to work in the US without sponsorship?") == expected


def test_a_without_sponsorship_key_is_not_read_as_the_sponsorship_answer(cfg):
    text = ANSWERS.replace("- Sponsorship required: No",
                           "- Authorized without sponsorship: Yes\n- Sponsorship required: No")
    (cfg.data_dir / "application_answers.md").write_text(text, encoding="utf-8")
    assert fill(cfg, "Do you require sponsorship?") == "No"


def test_a_relocation_key_is_not_read_as_the_location(cfg):
    text = ANSWERS.replace("- Location:", "- Relocation: Yes\n- Location:")
    (cfg.data_dir / "application_answers.md").write_text(text, encoding="utf-8")
    assert fill(cfg, "Current location") == CITY


def test_two_saved_answers_for_the_same_question_are_left(cfg):
    (cfg.data_dir / "application_answers.md").write_text(
        ANSWERS + "- Favorite editor: vim\n- Your favorite editor?: emacs\n", encoding="utf-8")
    assert fill(cfg, "Favorite editor") == LEFT


@pytest.mark.parametrize("label,expected", [
    ("Why Acme?", "Because."), ("Why Acme? (200 words)", "Because."), ("", LEFT), ("Acme?", LEFT)])
def test_draft_needs_its_own_question(cfg, monkeypatch, label, expected):
    from types import SimpleNamespace
    (cfg.data_dir / "application_answers.md").write_text(ANSWERS, encoding="utf-8")
    monkeypatch.setattr("resume_tools.writer.drafted", lambda _: "### Why Acme?\nBecause.\n")
    job = SimpleNamespace(cover_pdf=cfg.jobs_dir / "none.pdf", location="", company="Acme")
    plan = autofill.build_plan(cfg, job, [{"id": "f", "label": label, "type": "textarea"}], None, None)
    assert (plan["fills"][0]["value"] if plan["fills"] else LEFT) == expected


PERMITTED, SPONSORED = "Are you legally authorized to work {}?", "Will you now or in the future require sponsorship {}?"


@pytest.mark.parametrize("where", [
    "in Korea", "in korea", "in Nigeria", "in Kenya", "in the EU", "in the region", "in North America",
    "in California", "in the US or Korea", "in the United States or Canada", "in the US, Norway, or Chile",
    "in Mexico City", "in México", "at our Nairobi office"])
@pytest.mark.parametrize("question,location", [(PERMITTED, "Testville, CA"), (SPONSORED, "Testville, CA")])
def test_work_permission_anywhere_else_is_left(answers_cfg, question, location, where):
    if where == "in the region":
        location = "Seoul, South Korea"
    assert fill(answers_cfg, question.format(where), location=location) == LEFT


@pytest.mark.parametrize("where", ["in the US", "in the U.S.", "in the U.S.A.", "in the USA", "in the United States",
                                   "in the United States of America", "in the us"])
@pytest.mark.parametrize("location", ["Testville, CA", "Toronto, ON, Canada", ""])
def test_a_question_naming_the_united_states_is_answered(answers_cfg, where, location):
    assert fill(answers_cfg, PERMITTED.format(where), location=location) == "Yes"
    assert fill(answers_cfg, SPONSORED.format("to work " + where), location=location) == "No"


@pytest.mark.parametrize("location", [
    "San Francisco, CA", "SF", "New York, NY", "NYC", "Seattle, Washington", "Remote in USA", "United States",
    "Dublin, CA", "Washington, D.C.", "San Jose, CA; Austin, TX", "Mountain View, CA or Remote - US"])
def test_no_place_named_and_a_us_job_is_answered(answers_cfg, location):
    assert fill(answers_cfg, PERMITTED.format("for Examplecorp"), location=location) == "Yes"
    assert fill(answers_cfg, "Do you require visa sponsorship?", location=location) == "No"


@pytest.mark.parametrize("location", [
    "", "Remote", "Multiple locations", "London, UK", "Seoul, South Korea", "Toronto, ON, Canada", "Toronto, CA",
    "Berlin, DE", "Bengaluru, IN", "San Francisco, CA; Singapore", "San Francisco, CA or Nairobi"])
def test_no_place_named_and_a_job_not_surely_in_the_us_is_left(answers_cfg, location):
    assert fill(answers_cfg, PERMITTED.format("for us"), location=location) == LEFT
    assert fill(answers_cfg, "Do you require visa sponsorship?", location=location) == LEFT


def test_the_company_name_is_not_read_as_a_place(answers_cfg):
    question = "Do you require sponsorship to work at Acme Robotics?"
    assert fill(answers_cfg, question, company="Acme Robotics") == "No"
    assert fill(answers_cfg, question) == LEFT


def test_with_no_job_only_a_question_naming_the_us_is_answered(answers_cfg):
    for label, expected in [("Work authorization", []), ("Are you authorized to work in the US?", ["Yes"])]:
        plan = autofill.build_plan(answers_cfg, None, [{"id": "f", "label": label}], None, None)
        assert [f["value"] for f in plan["fills"]] == expected
