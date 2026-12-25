"""ATS posting parsers against recorded-style API responses (synthetic postings in tests/fixtures/ats).

Every request goes through httpx.MockTransport, so the tests never touch the network. Each fixture has the shape
the real public endpoint returns, which is what the parsers depend on.
"""

from __future__ import annotations

import json

import httpx
import pytest

from resume_tools import fetch

from conftest import FIXTURES

ATS = FIXTURES / "ats"


def load(name: str):
    raw = (ATS / name).read_text(encoding="utf-8")
    return raw if name.endswith(".html") else json.loads(raw)


def client(routes: dict[str, object], seen: list[str] | None = None) -> httpx.Client:
    """routes: URL prefix -> JSON body, HTML string, int status code, or a Response. Unknown URLs get 404."""
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if seen is not None:
            seen.append(url)
        for prefix, body in routes.items():
            if url.startswith(prefix):
                if isinstance(body, httpx.Response):
                    return body
                if isinstance(body, int):
                    return httpx.Response(body)
                if isinstance(body, str):
                    return httpx.Response(200, text=body, headers={"content-type": "text/html"})
                return httpx.Response(200, json=body)
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


@pytest.fixture
def no_network(monkeypatch):
    """Route fetch's own client through a mock too, for functions that build their own."""
    def use(routes, seen=None):
        monkeypatch.setattr(fetch, "_client", lambda: client(routes, seen))
    return use


# ------------------------------------------------------------------ Greenhouse
def test_greenhouse_board_url(no_network):
    seen: list[str] = []
    c = client({"https://boards-api.greenhouse.io/v1/boards/examplecorp/jobs/4012345": load("greenhouse_job.json")}, seen)
    p = fetch._greenhouse("https://job-boards.greenhouse.io/examplecorp/jobs/4012345", c)
    assert p.source == "greenhouse:examplecorp"
    assert p.title == "Software Engineer, New Grad 2027" and p.company == "Examplecorp"
    assert p.location == "San Francisco, CA"
    assert "- Bachelor's degree in Computer Science or equivalent" in p.text
    assert "$130,000 - $160,000" in p.text          # pay kept
    assert "equal opportunity" not in p.text        # legal boilerplate trimmed
    assert seen == ["https://boards-api.greenhouse.io/v1/boards/examplecorp/jobs/4012345?questions=true"]


def test_greenhouse_form_questions():
    q = fetch.format_gh_questions(load("greenhouse_job.json"))
    lines = q.splitlines()
    assert lines[0] == "Cover letter field: YES"
    assert "- [required] Why do you want to work at Examplecorp? (long text)" in lines
    assert "- [required] Will you now or in the future require sponsorship? (choose one: Yes / No)" in lines
    assert "- Which languages do you use? (choose many: Python / Go)" in lines
    assert "- Portfolio link (short text)" in lines
    assert not any("First Name" in l or "Resume/CV" in l for l in lines)   # standard fields left out
    assert lines[-1].startswith("- (voluntary demographic questions section")


def test_greenhouse_company_site_with_gh_jid_finds_the_board_in_the_page():
    page = '<script src="https://boards.greenhouse.io/embed/job_board/js?for=examplecorp"></script>'
    c = client({"https://boards-api.greenhouse.io/v1/boards/examplecorp/jobs/4012345": load("greenhouse_job.json"),
                "https://careers.example.com/": page})
    p = fetch._greenhouse("https://careers.example.com/jobs?gh_jid=4012345", c)
    assert p and p.company == "Examplecorp"


def test_greenhouse_ignores_urls_without_a_job_id():
    assert fetch._greenhouse("https://example.com/careers", client({})) is None


# ------------------------------------------------------------------ the other ATSs
def test_ashby_picks_the_right_job_from_the_board():
    url = "https://jobs.ashbyhq.com/exampleco/0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
    c = client({"https://api.ashbyhq.com/posting-api/job-board/exampleco": load("ashby_board.json")})
    p = fetch._ashby(url, c)
    assert p.title == "Software Engineer, New Grad" and p.company == ""  # the board's address name is no employer name
    assert "Compensation: $140K – $170K" in p.text and "Workplace: Hybrid" in p.text


def test_ashby_job_missing_from_board_returns_none():
    url = "https://jobs.ashbyhq.com/exampleco/99999999-9999-9999-9999-999999999999"
    c = client({"https://api.ashbyhq.com/posting-api/job-board/exampleco": load("ashby_board.json")})
    assert fetch._ashby(url, c) is None


def test_lever():
    url = "https://jobs.lever.co/exampleco/0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
    c = client({"https://api.lever.co/v0/postings/exampleco/0f1e2d3c": load("lever_posting.json")})
    p = fetch._lever(url, c)
    assert p.title == "Backend Engineer, University Grad"
    assert "Location: Oakland, CA" in p.text and "- Python" in p.text and "$120,000 - $150,000" in p.text


def test_workday():
    url = "https://example.wd5.myworkdayjobs.com/en-US/External/job/Santa-Clara-CA/Associate-Software-Engineer_R123"
    c = client({"https://example.wd5.myworkdayjobs.com/wday/cxs/example/External/job/Santa-Clara-CA/"
                "Associate-Software-Engineer_R123": load("workday_job.json")})
    p = fetch._workday(url, c)
    assert p.company == "Example Systems" and p.location == "Santa Clara, CA"
    assert "Time type: Full time" in p.text


WD_URL = "https://bmoish.wd3.myworkdayjobs.com/External/job/Oakland-CA/Software-Developer_R1"
WD_API = "https://bmoish.wd3.myworkdayjobs.com/wday/cxs/bmoish/External/job/Oakland-CA/Software-Developer_R1"


def workday_client(api_statuses: list[int], page: str | int = 404, retry_after: str | None = None):
    """The API answers with api_statuses in order (200 = the fixture); the job page answers with `page`."""
    calls: list[httpx.Request] = []
    statuses = iter(api_statuses)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if str(request.url).startswith(WD_API):
            code = next(statuses)
            if code == 200:
                return httpx.Response(200, json=load("workday_job.json"))
            return httpx.Response(code, headers={"Retry-After": retry_after} if retry_after else {})
        if str(request.url) == WD_URL:
            if isinstance(page, int):
                return httpx.Response(page)
            return httpx.Response(200, text=page, headers={"content-type": "text/html", "set-cookie": "wd=1; Path=/"})
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True), calls


@pytest.fixture
def waits(monkeypatch):
    slept: list[float] = []
    monkeypatch.setattr(fetch, "_sleep", slept.append)
    return slept


def test_workday_429_loads_the_page_then_retries_like_a_browser(waits):
    c, calls = workday_client([429, 200], page="<html><body>shell</body></html>")
    p = fetch._workday(WD_URL, c)
    assert p.source == "workday" and p.company == "Example Systems"
    assert [str(r.url) for r in calls] == [WD_API, WD_URL, WD_API]
    retry = calls[-1]
    assert retry.headers["Referer"] == WD_URL and retry.headers["Origin"] == "https://bmoish.wd3.myworkdayjobs.com"
    assert "wd=1" in retry.headers.get("cookie", "")  # the page's cookie rides along
    assert waits == [2.0]


def test_workday_honors_retry_after_but_caps_it(waits):
    c, _ = workday_client([429, 429, 200], retry_after="120")
    fetch._workday(WD_URL, c)
    assert waits == [20.0, 20.0]


def test_workday_falls_back_to_the_pages_json_ld(waits):
    c, _ = workday_client([429, 429, 429], page=load("jsonld_page.html"))
    p = fetch._workday(WD_URL, c)
    assert p.source == "workday-page" and p.title == "Software Engineer, Early Career"
    assert p.company == "Example Careers Inc"
    assert waits == [2.0, 6.0]


def test_workday_still_429_with_no_usable_page_reports_the_error(waits):
    c, calls = workday_client([429, 429, 429], page=503)
    with pytest.raises(httpx.HTTPStatusError, match="429"):
        fetch._workday(WD_URL, c)
    assert len(calls) == 4  # first try, page, two retries: bounded, never a loop


def test_workday_other_errors_are_not_retried(waits):
    c, calls = workday_client([404])
    with pytest.raises(httpx.HTTPStatusError, match="404"):
        fetch._workday(WD_URL, c)
    assert len(calls) == 1 and waits == []


def test_smartrecruiters():
    url = "https://jobs.smartrecruiters.com/ExampleCo/744000012345678"
    c = client({"https://api.smartrecruiters.com/v1/companies/ExampleCo/postings/744000012345678":
                load("smartrecruiters_posting.json")})
    p = fetch._smartrecruiters(url, c)
    assert p.title == "Data Engineer I" and "Location: San Jose, CA" in p.text and "Qualifications" in p.text


def test_oracle_hcm():
    url = "https://abcd.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/12345"
    c = client({"https://abcd.fa.us2.oraclecloud.com/hcmRestApi/": load("oracle_job.json")})
    p = fetch._oracle(url, c)
    assert p.title == "Software Developer 1" and "Build services." in p.text


def test_json_ld_fallback():
    c = client({"https://careers.example.com/": load("jsonld_page.html")})
    p = fetch._generic("https://careers.example.com/job/42", c)
    assert p.source == "json-ld" and p.title == "Software Engineer, Early Career"
    assert "Company: Example Careers Inc" in p.text


def test_json_ld_reads_location_from_a_job_location_list():
    body = "<p>" + "Build backend services in Python and Go for our payments platform. " * 12 + "</p>"
    ld = {"@type": "JobPosting", "title": "Software Engineer", "hiringOrganization": {"name": "Example Bank"},
          "jobLocation": [{"address": {"addressLocality": "Oakland", "addressRegion": "CA"}}], "description": body}
    page = f'<html><head><script type="application/ld+json">{json.dumps(ld)}</script></head><body></body></html>'
    p = fetch._jsonld_posting("https://x.example/job/1", page)
    assert p.location == "Oakland, CA" and "Location: Oakland, CA" in p.text and p.company == "Example Bank"


def test_empty_js_shell_is_rejected():
    c = client({"https://careers.example.com/": "<html><body><div id='root'></div></body></html>"})
    with pytest.raises(fetch.FetchError, match="only"):
        fetch._generic("https://careers.example.com/job/42", c)


# ------------------------------------------------------------------ fetch_posting dispatch
def test_fetch_posting_tries_strategies_in_order_and_reports_every_failure(no_network):
    no_network({})  # everything 404s
    with pytest.raises(fetch.FetchError) as e:
        fetch.fetch_posting("https://jobs.lever.co/exampleco/0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0")
    assert "lever:" in str(e.value) and "generic:" in str(e.value)


def test_fetch_posting_uses_the_ats_api(no_network):
    no_network({"https://api.lever.co/v0/postings/exampleco/": load("lever_posting.json")})
    p = fetch.fetch_posting("https://jobs.lever.co/exampleco/0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0")
    assert p.source == "lever"


def test_long_postings_are_capped(no_network):
    body = "<p>" + ("Python and SQL. " * 3000) + "</p>"
    no_network({"https://careers.example.com/": f"<html><body>{body}</body></html>"})
    p = fetch.fetch_posting("https://careers.example.com/job/1")
    assert p.source == "html" and len(p.text) == fetch.MAX_CHARS


# ------------------------------------------------------------------ open / closed
def test_check_open_greenhouse(no_network):
    no_network({"https://boards-api.greenhouse.io/v1/boards/examplecorp/jobs/1": {"id": 1}})
    assert fetch.check_open("https://boards.greenhouse.io/examplecorp/jobs/1") == ("open", "greenhouse")
    no_network({"https://boards-api.greenhouse.io/v1/boards/examplecorp/jobs?": {"jobs": []},
                "https://boards-api.greenhouse.io/v1/boards/examplecorp/jobs/1": 404,
                "https://boards-api.greenhouse.io/v1/boards/examplecorp/jobs": {"jobs": []}})
    assert fetch.check_open("https://boards.greenhouse.io/examplecorp/jobs/1")[0] == "closed"


def test_check_open_ashby_and_page_text(no_network):
    no_network({"https://api.ashbyhq.com/posting-api/job-board/exampleco": load("ashby_board.json")})
    assert fetch.check_open("https://jobs.ashbyhq.com/exampleco/0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0")[0] == "open"
    assert fetch.check_open("https://jobs.ashbyhq.com/exampleco/99999999-9999-9999-9999-999999999999")[0] == "closed"
    no_network({"https://careers.example.com/": "<p>This position has been filled. Thanks for your interest.</p>"})
    assert fetch.check_open("https://careers.example.com/job/1")[0] == "closed"
    no_network({"https://careers.example.com/": 410})
    assert fetch.check_open("https://careers.example.com/job/1") == ("closed", "the page returns 410")


def moved(to: str) -> httpx.Response:
    return httpx.Response(302, headers={"Location": to})


@pytest.mark.parametrize("url, final", [
    # Greenhouse: the embedded form, and a company's own site that names the job in gh_jid
    ("https://boards.greenhouse.io/embed/job_app?for=examplecorp&token=4012345",
     "https://job-boards.greenhouse.io/examplecorp?error=true"),
    ("https://careers.example.com/jobs/listing?gh_jid=4012345", "https://careers.example.com/careers"),
    ("https://careers.example.com/open-roles/4012345", "https://job-boards.greenhouse.io/examplecorp"),
    # Amazon Jobs
    ("https://www.amazon.jobs/en/jobs/2801234/software-development-engineer", "https://www.amazon.jobs/en/search"),
    ("https://www.amazon.jobs/en/jobs/2801234/software-development-engineer", "https://www.amazon.jobs/en/"),
])
def test_a_redirect_to_a_job_list_means_closed(no_network, url, final):
    no_network({url: moved(final), final: "<title>Search jobs</title><p>All openings</p>"})
    state, why = fetch.check_open(url)
    assert state == "closed" and final in why


@pytest.mark.parametrize("final, html", [
    ("https://www.amazon.jobs/en/jobs/2801234/new-title", "<p>Build things.</p>"),        # same ID, new slug
    ("https://www.amazon.jobs/en/jobs/software-engineer", "<p>Build things.</p>"),        # no ID, but not a list
    ("https://careers.example.com/jobs?jobId=9990001", "<p>Build things.</p>"),           # moved to a new ID
    ("https://www.amazon.jobs/en/login?next=%2Fjobs%2F2801234", "<p>Sign in</p>"),
    ("https://www.amazon.jobs/", "<h1>Sign in</h1><form><input type='password'></form>"),
    ("https://careers.example.com/careers",
     '<script type="application/ld+json">{"@type": "JobPosting", "title": "Engineer", "description": "'
     + "Design and build APIs. " * 40 + '"}</script>'),
])
def test_other_redirects_stay_open(no_network, final, html):
    url = "https://www.amazon.jobs/en/jobs/2801234/software-development-engineer"
    no_network({url: moved(final), final: html})
    assert fetch.check_open(url) == ("open", "page")


def test_a_list_page_that_was_not_redirected_to_is_not_closed(no_network):
    no_network({"https://careers.example.com/careers": "<p>All openings</p>"})
    assert fetch.check_open("https://careers.example.com/careers?gh_jid=4012345") == ("open", "page")


@pytest.mark.parametrize("url, ids", [
    ("https://x.wd5.myworkdayjobs.com/Site/job/Austin/Engineer_R0012345", {"r0012345"}),
    ("https://jobs.example.com/job/987654-engineer", {"987654"}),
    ("https://example.com/2027/new-grad", set()),
    ("https://example.com/apply?token=abc12345", set()),
])
def test_job_ids(url, ids):
    assert fetch.job_ids(url) == ids


# ------------------------------------------------------------------ text helpers
def test_html_to_text_keeps_list_structure_and_drops_scripts():
    t = fetch.html_to_text("<script>x()</script><h2>Need</h2><ul><li>Python</li><li>SQL</li></ul><p>A&nbsp;b</p>")
    assert "x()" not in t and "- Python" in t and "- SQL" in t and "A b" in t


def test_trim_boilerplate_keeps_pay_paragraphs():
    text = ("Build things.\n\nWe are an equal opportunity employer.\n\n"
            "Pay transparency policy: the salary range is $1 - $2.")
    out = fetch.trim_boilerplate(text)
    assert "Build things." in out and "equal opportunity" not in out and "salary range" in out


def test_short_links_are_left_alone_unless_known():
    assert fetch.resolve_url("https://jobs.lever.co/a/b") == "https://jobs.lever.co/a/b"


# ------------------------------------------------------------------ regressions (v9.7)
def test_list_end_is_not_glued_to_the_next_heading():
    t = fetch.html_to_text("<ul><li>Python</li><li>coursework or projects</li></ul><h3>Preferred qualifications</h3>"
                           "<ul><li>React</li></ul><p>The base pay is $1.</p>")
    assert "projectsPreferred" not in t and "ReactThe" not in t
    assert "\nPreferred qualifications\n" in t


def test_preferred_years_in_html_are_not_a_hard_skip():
    # Before v9.7 the "Preferred" heading was glued to the previous list item, so its lines were read as required
    # and autopilot would have skipped this posting.
    from resume_tools.screen import scan
    html = ("<h3>Minimum qualifications</h3><ul><li>Bachelor's degree in Computer Science</li></ul>"
            "<h3>Preferred qualifications</h3><ul><li>3+ years of professional experience with Kubernetes</li></ul>")
    s = scan(fetch.html_to_text(html), "Software Engineer")
    assert s.hard == []
    assert [l for l, _ in s.soft] == ["3+ years of experience (preferred)"]


def test_paragraphs_are_separated_so_boilerplate_trims():
    t = fetch.trim_boilerplate(fetch.html_to_text(
        "<p>Build services in Go.</p><p>We are an equal opportunity employer.</p><p>Pay: $100,000 - $120,000.</p>"))
    assert t == "Build services in Go.\n\nPay: $100,000 - $120,000."


def test_table_cells_keep_a_space():
    assert "Python Go" in fetch.html_to_text("<table><tr><td>Python</td><td>Go</td></tr></table>")


def test_short_posting_with_a_long_legal_footer_still_fetches():
    body = "Build services in Go and Python. " * 8
    footer = "We are an equal opportunity employer without regard to race or sex. " * 10
    p = fetch._finish("u", body + "\n\n" + footer, "test")
    assert "equal opportunity" not in p.text and p.text.startswith("Build services")


# ------------------------------------------------------------------ sign-in pages and closed wording (v9.21)
PAGES = FIXTURES / "pages"
JOB_URL = "https://careers.example.com/job/1"


def page(name: str) -> str:
    return (PAGES / name).read_text(encoding="utf-8")


def test_a_sign_in_page_is_never_taken_for_the_posting(no_network):
    assert len(fetch.html_to_text(page("sign_in.html"))) >= fetch.MIN_CHARS  # the length check alone would pass it
    no_network({"https://careers.example.com/": page("sign_in.html")})
    with pytest.raises(fetch.FetchError, match="sign-in"):
        fetch.fetch_posting(JOB_URL)


@pytest.mark.parametrize("html", [
    "<h1>Log in to your account</h1><p>Continue with your work email.</p>",
    "<title>Examplecorp - Please sign in to apply</title><p>Single sign-on only.</p>",
    "<h2>Welcome back</h2><form><input type='PASSWORD'></form>",
])
def test_asks_sign_in(html):
    assert fetch.asks_sign_in(html)


def test_a_posting_with_a_login_box_in_its_header_is_still_read(no_network):
    html = page("faq_closed.html").replace(
        "<body>", "<body><header><a>Sign in</a><form><input type='password'></form></header>")
    assert not fetch.asks_sign_in(html)
    no_network({"https://careers.example.com/": html})
    assert "Design and build APIs" in fetch.fetch_posting(JOB_URL).text


def test_a_long_posting_with_a_sign_in_heading_is_still_read():
    assert not fetch.asks_sign_in("<h2>Sign in</h2><p>" + "Build and run our services. " * 100 + "</p>")


def test_closed_wording_in_an_faq_does_not_close_the_posting(no_network):
    no_network({"https://careers.example.com/": page("faq_closed.html")})
    assert fetch.check_open(JOB_URL) == ("open", "page")


def test_a_page_that_says_the_posting_is_closed(no_network):
    no_network({"https://careers.example.com/": page("closed.html")})
    state, why = fetch.check_open(JOB_URL)
    assert state == "closed" and "Applications are closed" in why


@pytest.mark.parametrize("html, closed", [
    ("<p>If the position has been filled, we will tell you.</p>", False),
    ("<p>Once applications are closed we review them.</p>", False),
    ("<p>Is this job no longer open?</p>", False),
    ("<p>Applications\nare closed</p>", True),
    ("<p>When can you start?</p><p>This job has been closed.</p>", True),
    ("<p>Once a year we hire.</p><p>This position has been filled.</p>", True),
])
def test_closed_phrase_counts_only_statements_about_this_posting(html, closed):
    assert bool(fetch.closed_phrase(html)) is closed


# ------------------------------------------------------------------ open / closed on Workday, Oracle, Workable (v9.65)
SHELL = "<html><body><div id='root'></div></body></html>"  # what these sites serve whether the job exists or not

WD_JOB = "https://exampleco.wd5.myworkdayjobs.com/en-US/External/job/Oakland-CA/Engineer_R1"
WD_JOB_API = "https://exampleco.wd5.myworkdayjobs.com/wday/cxs/exampleco/External/job/Oakland-CA/Engineer_R1"
OR_JOB = "https://abcd.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/12345"
OR_API = "https://abcd.fa.us2.oraclecloud.com/hcmRestApi/"
WK_JOB = "https://apply.workable.com/exampleco/j/ABC123DEF4"
WK_API = "https://apply.workable.com/api/v2/accounts/exampleco/jobs/ABC123DEF4"


def reply(status: int, body=None) -> httpx.Response:
    if isinstance(body, str):
        return httpx.Response(status, text=body)
    return httpx.Response(status) if body is None else httpx.Response(status, json=body)


@pytest.mark.parametrize("url, api, answer, expected", [
    (WD_JOB, WD_JOB_API, reply(200, {"jobPostingInfo": {"title": "Engineer"}}), ("open", "workday")),
    (WD_JOB, WD_JOB_API, reply(403, {"errorCode": "S22"}), ("closed", "no longer on the company's Workday site")),
    (WD_JOB, WD_JOB_API, reply(404, {"errorCode": "S21"}), ("closed", "no longer on the company's Workday site")),
    (OR_JOB, OR_API, reply(200, {"items": [{"Title": "Engineer"}]}), ("open", "oracle")),
    (OR_JOB, OR_API, reply(200, {"items": []}), ("closed", "no longer on the company's Oracle site")),
    (WK_JOB, WK_API, reply(200, {"state": "published"}), ("open", "workable")),
    (WK_JOB, WK_API, reply(404, {"error": "Job not found"}), ("closed", "no longer on the company's Workable site")),
])
def test_check_open_asks_the_sites_api(no_network, url, api, answer, expected):
    seen: list[str] = []
    no_network({api: answer, url: SHELL}, seen)
    assert fetch.check_open(url) == expected
    assert len(seen) == 1 and seen[0].startswith(api)  # a clear answer needs no page


@pytest.mark.parametrize("url, api, answer", [
    (WD_JOB, WD_JOB_API, reply(404, {"errorCode": "HTTP_404"})),
    (WD_JOB, WD_JOB_API, reply(403, {"errorCode": "S99"})),
    (WD_JOB, WD_JOB_API, reply(403, "<html>Access denied</html>")),
    (WD_JOB, WD_JOB_API, reply(404)),
    (WD_JOB, WD_JOB_API, reply(403, ["S22"])),
    (WD_JOB, WD_JOB_API, reply(500, {"errorCode": "S22"})),
    (WD_JOB, WD_JOB_API, reply(200, "<html>maintenance</html>")),
    (WD_JOB, WD_JOB_API, reply(200, {"jobPostingInfo": {}})),
    (OR_JOB, OR_API, reply(200, {})),
    (OR_JOB, OR_API, reply(200, {"items": None})),
    (OR_JOB, OR_API, reply(503, {"items": []})),
    (OR_JOB, OR_API, reply(200, "<html>maintenance</html>")),
    (WK_JOB, WK_API, reply(404, "<html>Not here</html>")),
    (WK_JOB, WK_API, reply(403, {"error": "Job not found"})),
    (WK_JOB, WK_API, reply(429)),
    (WK_JOB, WK_API, reply(200, {"state": "draft"})),
])
def test_an_unclear_api_answer_leaves_it_to_the_page(no_network, url, api, answer):
    seen: list[str] = []
    no_network({api: answer, url: SHELL}, seen)
    assert fetch.check_open(url) == ("open", "page")
    assert seen[-1] == url


@pytest.mark.parametrize("url", [WD_JOB, OR_JOB, WK_JOB])
def test_an_api_that_cannot_be_reached_leaves_it_to_the_page(monkeypatch, url):
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == url:
            return httpx.Response(200, text=SHELL)
        raise httpx.ConnectTimeout("slow", request=request)
    monkeypatch.setattr(fetch, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    assert fetch.check_open(url) == ("open", "page")


@pytest.mark.parametrize("second, expected", [
    (reply(403, {"errorCode": "S22"}), "closed"),
    (reply(200, {"jobPostingInfo": {"title": "Engineer"}}), "open"),
    (reply(429), "open"),  # still busy: the page decides, after one wait and no more
])
def test_check_open_workday_waits_once_on_429(monkeypatch, waits, second, expected):
    answers = iter([reply(429), second])

    def handler(request: httpx.Request) -> httpx.Response:
        return next(answers) if str(request.url) == WD_JOB_API else httpx.Response(200, text=SHELL)
    monkeypatch.setattr(fetch, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    assert fetch.check_open(WD_JOB)[0] == expected
    assert waits == [2.0] and next(answers, None) is None


SITE_URL = "https://wd1.myworkdaysite.com/recruiting/exampleco/External/job/Oakland-CA/Engineer_R1"
SITE_API = "https://wd1.myworkdaysite.com/wday/cxs/exampleco/External/job/Oakland-CA/Engineer_R1"


@pytest.mark.parametrize("url, api", [
    (WD_JOB, WD_JOB_API),
    (WD_JOB.replace("en-US", "en-us"), WD_JOB_API),
    (WD_JOB.replace("en-US/", ""), WD_JOB_API),
    (WD_JOB + "?source=list#top", WD_JOB_API),
    (WD_JOB + "/", WD_JOB_API),
    (WD_JOB + "/apply", WD_JOB_API),
    (WD_JOB + "/apply/", WD_JOB_API),
    (WD_JOB + "/apply/applyManually?source=list", WD_JOB_API),
    (SITE_URL, SITE_API),
    (SITE_URL.replace(".com/", ".com/en-US/"), SITE_API),
    (SITE_URL.replace(".com/", ".com/en-us/") + "/apply", SITE_API),
])
def test_workday_address_forms(url, api):
    assert fetch._workday_api(url) == api
    seen: list[str] = []
    p = fetch._workday(url, client({api: load("workday_job.json")}, seen))
    assert p.source == "workday" and seen == [api]


@pytest.mark.parametrize("url", [
    "https://exampleco.wd5.myworkdayjobs.com/External",
    "https://wd1.myworkdaysite.com/recruiting/exampleco/External",
    "https://careers.example.com/job/1",
])
def test_not_a_workday_posting(url):
    assert fetch._workday_api(url) is None
