"""Fetch job postings as plain text.

Most applicant tracking systems render the posting with JavaScript, so a plain
GET returns an empty shell. Each ATS below has a public JSON endpoint that
returns the full description; we try those first and fall back to schema.org
JobPosting JSON-LD, then to the page's visible text.
"""

from __future__ import annotations

import html
import json
import re
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from bs4 import BeautifulSoup

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
MIN_CHARS = 600  # anything shorter is almost certainly an empty JS shell
MAX_CHARS = 20_000
SIGN_IN_CHARS = 2_000  # a page headed "Sign in" with less other text than this is a sign-in page, not a posting
# A title part or heading that is about signing in: "Sign in", "Log In to your account", "Please login to apply".
SIGN_IN_RE = re.compile(r"^\s*(please )?(sign|log)[\s-]?(in|on)\b(\s+(to|with|here)\b.*)?[\s.!:]*$", re.I)

# Paragraphs with these phrases are legal boilerplate that doesn't change tailoring (pay ranges are kept).
BOILERPLATE = re.compile(
    r"equal (employment )?opportunity|without regard to (race|sex)|reasonable accommodation|e-verify|"
    r"know your rights|(applicant|candidate|recruitment|job applicant) privacy|privacy notice|fair chance|arrest (and|or) conviction|"
    r"pay transparency (nondiscrimination|policy)|recruitment (agencies|agency)|unsolicited resumes|"
    r"protected veteran|affirmative action|beware of (recruitment )?(fraud|scams)", re.I)
PAY = re.compile(r"\$\s?\d|salary|compensation|pay range|base pay", re.I)


def trim_boilerplate(text: str) -> str:
    keep = [p for p in re.split(r"\n\s*\n", text) if PAY.search(p) or not BOILERPLATE.search(p)]
    return "\n\n".join(keep)


@dataclass
class Posting:
    url: str
    text: str
    source: str  # which strategy worked
    title: str = ""
    company: str = ""
    location: str = ""
    questions: str = ""  # the application form's questions, when the ATS publishes them (Greenhouse)


class FetchError(Exception):
    pass


def _client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
        follow_redirects=True,
        timeout=25,
    )


def html_to_text(raw: str) -> str:
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "header", "form"]):
        tag.decompose()
    # Break on both sides of block elements. Breaking only after them glued a list's last item to the heading
    # that followed it ("...projectsPreferred qualifications"), which hid keywords and put a "Preferred" section's
    # lines under the required one, so a preferred "3+ years" was screened as a hard requirement.
    for li in soup.find_all("li"):
        li.insert_before("\n- ")
    for el in soup.find_all(["ul", "ol", "p", "div", "table", "h1", "h2", "h3", "h4", "h5", "h6"]):
        el.insert_before("\n\n")
        el.insert_after("\n\n")
    for el in soup.find_all(["br", "tr"]):
        el.insert_after("\n")
    for el in soup.find_all(["td", "th"]):
        el.insert_after(" ")
    text = soup.get_text()
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def _finish(url: str, text: str, source: str, **kw) -> Posting:
    # The length floor detects empty JS shells, so it applies to the page as fetched, before boilerplate is trimmed
    # (a short real posting followed by a long legal footer is still a real posting).
    raw = text.strip()
    if len(raw) < MIN_CHARS:
        raise FetchError(f"{source}: only {len(raw)} chars")
    text = trim_boilerplate(raw)
    return Posting(url=url, text=text[:MAX_CHARS], source=source, **kw)


# ---------------------------------------------------------------- Greenhouse
STANDARD_FIELDS = {"first name", "last name", "preferred first name", "email", "phone", "resume/cv", "resume",
                   "cover letter", "linkedin profile", "website", "location (city)"}


def format_gh_questions(d: dict) -> str:
    """Compact list of a Greenhouse form's questions (standard contact fields left out, cover letter noted)."""
    lines, cover = [], False
    for q in d.get("questions") or []:
        label = html_to_text(q.get("label") or "").strip() or "?"
        fields = q.get("fields") or []
        types = {f.get("type", "") for f in fields}
        if label.lower().startswith("cover letter"):
            cover = True
            continue
        if label.lower() in STANDARD_FIELDS:
            continue
        opts = [v.get("label", "") for f in fields for v in (f.get("values") or [])]
        kind = ("long text" if "textarea" in types else "file" if types == {"input_file"} else
                "choose many" if "multi_value_multi_select" in types else "choose one" if opts else "short text")
        line = f"- {'[required] ' if q.get('required') else ''}{label} ({kind}"
        if opts:
            line += ": " + " / ".join(o for o in opts[:12]) + (" / ..." if len(opts) > 12 else "")
        lines.append(line + ")")
    for block in ("compliance", "demographic_questions"):
        if d.get(block):
            lines.append(f"- (voluntary {block.replace('_', ' ')} section: fill from application_answers.md)")
            break
    if not lines and not cover:
        return ""
    head = "Cover letter field: " + ("YES" if cover else "no") + "\nCustom questions:\n"
    return head + ("\n".join(lines) if lines else "- none")


def _greenhouse(url: str, c: httpx.Client) -> Posting | None:
    u = urlparse(url)
    q = parse_qs(u.query)
    job_id, boards = None, []
    m = re.search(r"greenhouse\.io/(?:embed/job_app\?for=)?([\w-]+)/jobs/(\d+)", url)
    if m:
        boards, job_id = [m.group(1)], m.group(2)
    elif "gh_jid" in q:
        job_id = q["gh_jid"][0]
        boards += q.get("board", []) + q.get("for", [])
    elif "greenhouse.io" in u.netloc and "token" in q and "for" in q:
        boards, job_id = [q["for"][0]], q["token"][0]
    if not job_id:
        return None

    seen: set[str] = set()

    def try_boards(cands: list[str]) -> Posting | None:
        for board in cands:
            if not board or board in seen or board in {"embed", "jobs", "js"}:
                continue
            seen.add(board)
            r = c.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}?questions=true")
            if r.status_code == 200:
                d = r.json()
                body = html_to_text(html.unescape(d.get("content", "")))
                loc = (d.get("location") or {}).get("name", "")
                head = f"{d.get('title', '')}\nCompany: {d.get('company_name', '')}\nLocation: {loc}\n\n"
                return _finish(url, head + body, f"greenhouse:{board}", title=d.get("title", ""),
                               company=d.get("company_name") or "", location=loc,
                               questions=format_gh_questions(d))
        return None

    found = try_boards(boards)
    if found:
        return found
    # Board token unknown: look for it in the company's page, then guess from the domain.
    extra: list[str] = []
    try:
        page = c.get(url).text
        extra += re.findall(r"greenhouse\.io/(?:embed/job_board/js\?for=|embed/job_app\?for=|v1/boards/)([\w-]+)", page)
        extra += re.findall(r"job-boards\.greenhouse\.io/([\w-]+)", page)
    except httpx.HTTPError:
        pass
    host = u.netloc.lower().removeprefix("www.").split(".")[0]
    extra += [host, host.removeprefix("weare"), host + "inc", host + "systems", host + "ai"]
    return try_boards(extra)


# ---------------------------------------------------------------- Ashby
def _ashby(url: str, c: httpx.Client) -> Posting | None:
    m = re.search(r"jobs\.ashbyhq\.com/([^/]+)/([0-9a-f-]{36})", url)
    if not m:
        return None
    org, jid = m.groups()
    r = c.get(f"https://api.ashbyhq.com/posting-api/job-board/{org}?includeCompensation=true")
    r.raise_for_status()
    for j in r.json().get("jobs", []):
        if j.get("id") == jid:
            comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
            head = f"{j.get('title', '')}\nLocation: {j.get('location', '')}\nWorkplace: {j.get('workplaceType', '')}\nCompensation: {comp}\n\n"
            body = j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", ""))
            return _finish(url, head + body, "ashby", title=j.get("title", ""), location=j.get("location", ""))
    return None


# ---------------------------------------------------------------- Lever
def _lever(url: str, c: httpx.Client) -> Posting | None:
    m = re.search(r"jobs\.lever\.co/([^/]+)/([0-9a-f-]{36})", url)
    if not m:
        return None
    co, jid = m.groups()
    r = c.get(f"https://api.lever.co/v0/postings/{co}/{jid}")
    r.raise_for_status()
    d = r.json()
    parts = [d.get("text", ""), f"Location: {d.get('categories', {}).get('location', '')}", "",
             d.get("descriptionPlain", "")]
    for lst in d.get("lists", []):
        parts += ["", lst.get("text", ""), html_to_text(lst.get("content", ""))]
    parts += ["", d.get("additionalPlain", "")]
    return _finish(url, "\n".join(parts), "lever", title=d.get("text", ""),
                   location=(d.get("categories") or {}).get("location") or "")


# ---------------------------------------------------------------- Workday
# Some Workday tenants (BMO, Exelixis) answer a cold API call with 429 Too Many Requests even on the first request.
# A browser gets through because it loads the job page first and carries that page's cookies and Referer into the
# API call. So on 429/403: load the page once, wait (Retry-After, capped), retry the API with those headers, and if
# the API still refuses, use the JobPosting JSON-LD that the page itself carries.
WORKDAY_RETRY_STATUS = {403, 429}
WORKDAY_WAITS = (2.0, 6.0)  # seconds before each retry, unless Retry-After says otherwise (capped at 20s)
_sleep = time.sleep  # tests replace this


def _retry_after(r: httpx.Response, default: float) -> float:
    try:
        return min(max(float(r.headers.get("Retry-After", "")), 0.0), 20.0)
    except ValueError:
        return default


def _workday_api(url: str) -> str | None:
    """The API address of a Workday posting (None = not a Workday posting's link)."""
    locale = r"(?:[a-z]{2}-[A-Za-z]{2}/)?"
    m = re.search(rf"https?://(([\w-]+)\.wd\d+\.myworkdayjobs\.com)/{locale}([^/?#]+)/job/([^?#]+)", url)
    if m:
        host, tenant, site, rest = m.groups()
    else:  # the other host: the company is in the path, not the host name
        m = re.search(rf"https?://(wd\d+\.myworkdaysite\.com)/{locale}recruiting/([\w-]+)/([^/?#]+)/job/([^?#]+)", url)
        if not m:
            return None
        host, tenant, site, rest = m.groups()
    rest = re.sub(r"/apply(/.*)?$", "", rest.rstrip("/"))  # the form's address: the API answers it with 406
    return f"https://{host}/wday/cxs/{tenant}/{site}/job/{rest}"


def _workday(url: str, c: httpx.Client) -> Posting | None:
    api = _workday_api(url)
    if not api:
        return None
    u = urlparse(api)
    origin = f"https://{u.netloc}"
    r = c.get(api, headers={"Accept": "application/json"})
    page = ""
    if r.status_code in WORKDAY_RETRY_STATUS:
        try:
            pr = c.get(url, headers={"Accept": "text/html,application/xhtml+xml"})
            if pr.status_code == 200:
                page = pr.text
        except httpx.HTTPError:
            pass
        browser_like = {"Accept": "application/json", "Referer": url, "Origin": origin}
        for wait in WORKDAY_WAITS:
            _sleep(_retry_after(r, wait))
            r = c.get(api, headers=browser_like)
            if r.status_code not in WORKDAY_RETRY_STATUS:
                break
        if r.status_code in WORKDAY_RETRY_STATUS and page:
            p = _jsonld_posting(url, page, "workday-page")
            if p:
                return p
    r.raise_for_status()
    data = r.json()
    info = data.get("jobPostingInfo", {})
    # "2100 NVIDIA USA" is Workday's number for the employing unit, then its name.
    company = re.sub(r"^\d{2,}\s+", "", (data.get("hiringOrganization") or {}).get("name") or "")
    head = f"{info.get('title', '')}\nLocation: {info.get('location', '')}\nTime type: {info.get('timeType', '')}\n\n"
    return _finish(url, head + html_to_text(info.get("jobDescription", "")), "workday",
                   title=info.get("title", ""), company=company, location=info.get("location", ""))


# ---------------------------------------------------------------- Oracle HCM
def _oracle_api(url: str) -> str | None:
    """The API address of an Oracle posting (None = not an Oracle posting's link)."""
    m = re.search(r"https?://([\w.-]+\.oraclecloud\.com)/hcmUI/CandidateExperience/[^/]+/sites/([^/]+)/job/(\d+)", url)
    if not m:
        return None
    host, site, jid = m.groups()
    return (f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
            f'?expand=all&onlyData=true&finder=ById;Id="{jid}",siteNumber={site}')


def _oracle(url: str, c: httpx.Client) -> Posting | None:
    api = _oracle_api(url)
    if not api:
        return None
    r = c.get(api, headers={"Accept": "application/json"})
    r.raise_for_status()
    items = r.json().get("items", [])
    if not items:
        return None
    d = items[0]
    body = "\n\n".join(html_to_text(d.get(k) or "") for k in
                       ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr", "CorporateDescriptionStr"))
    head = f"{d.get('Title', '')}\nLocation: {d.get('PrimaryLocation', '')}\n\n"
    return _finish(url, head + body, "oracle-hcm", title=d.get("Title", ""), location=d.get("PrimaryLocation", ""))


# ---------------------------------------------------------------- SmartRecruiters
def _smartrecruiters(url: str, c: httpx.Client) -> Posting | None:
    m = re.search(r"smartrecruiters\.com/([^/]+)/(\d+)", url)
    if not m:
        return None
    co, jid = m.groups()
    r = c.get(f"https://api.smartrecruiters.com/v1/companies/{co}/postings/{jid}")
    r.raise_for_status()
    d = r.json()
    secs = d.get("jobAd", {}).get("sections", {})
    body = "\n\n".join(f"{s.get('title', '')}\n{html_to_text(s.get('text', ''))}" for s in secs.values() if isinstance(s, dict))
    loc = d.get("location", {})
    head = f"{d.get('name', '')}\nLocation: {loc.get('city', '')}, {loc.get('region', '')}\n\n"
    return _finish(url, head + body, "smartrecruiters", title=d.get("name", ""),
                   company=(d.get("company") or {}).get("name") or "",
                   location=", ".join(x for x in (loc.get("city"), loc.get("region")) if x))


# ---------------------------------------------------------------- generic
def _jsonld_jobs(raw: str):
    """(the schema.org JobPosting data a page embeds, the employer it names)."""
    for blob in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', raw, re.S | re.I):
        try:
            data = json.loads(blob.strip())
        except json.JSONDecodeError:
            continue
        for d in data if isinstance(data, list) else data.get("@graph", [data]):
            if isinstance(d, dict) and d.get("@type") == "JobPosting":
                org = d.get("hiringOrganization") or {}
                yield d, str(org.get("name") or "") if isinstance(org, dict) else ""


def employer_name(url: str) -> str:
    """The employer a job page's own data names, or ""."""
    try:
        with _client() as c:
            r = c.get(url)
            r.raise_for_status()
    except httpx.HTTPError:
        return ""
    return next((name.strip() for _, name in _jsonld_jobs(r.text) if name.strip()), "")


def _jsonld_posting(url: str, raw: str, source: str = "json-ld") -> Posting | None:
    """The schema.org JobPosting a page embeds (Google Careers, Amazon, Workday job pages and many company sites)."""
    for d, company in _jsonld_jobs(raw):
        loc = d.get("jobLocation") or {}
        if isinstance(loc, list):
            loc = loc[0] if loc else {}
        addr = loc.get("address", {}) if isinstance(loc, dict) else {}
        where = ", ".join(x for x in (addr.get("addressLocality", ""), addr.get("addressRegion", ""))
                          if isinstance(x, str) and x) if isinstance(addr, dict) else ""
        head = f"{d.get('title', '')}\nCompany: {company}\n" + (f"Location: {where}\n" if where else "") + "\n"
        try:
            return _finish(url, head + html_to_text(html.unescape(d.get("description", ""))), source,
                           title=d.get("title", ""), company=company, location=where)
        except FetchError:
            pass
    return None


def asks_sign_in(raw: str) -> bool:
    """A password field on the page itself (a login box in the header or menu doesn't count), or a title or heading
    such as "Sign in" with little other text."""
    soup = BeautifulSoup(raw, "html.parser")
    for field in soup.find_all("input"):
        if str(field.get("type", "")).lower() == "password" and not field.find_parent(["header", "nav", "footer"]):
            return True
    heads = [h.get_text(" ", strip=True) for h in soup.find_all(["h1", "h2"])]
    if soup.title:
        heads += re.split(r"\s+[|\u2013\u2014-]\s+|\s*\|\s*", soup.title.get_text(" ", strip=True))
    return any(SIGN_IN_RE.match(h) for h in heads) and len(html_to_text(raw)) < SIGN_IN_CHARS


def _generic(url: str, c: httpx.Client) -> Posting | None:
    r = c.get(url)
    r.raise_for_status()
    raw = r.text
    found = _jsonld_posting(url, raw)  # the posting's own data, whatever else the page holds
    if found:
        return found
    if asks_sign_in(raw):
        raise FetchError("the page asks for a sign-in, so this isn't the posting (open it in the browser, signed in)")
    return _finish(url, html_to_text(raw), "html")


STRATEGIES = [_greenhouse, _ashby, _lever, _workday, _oracle, _smartrecruiters, _generic]


SHORTENER = re.compile(r"//(go\.vansh\.nyc|bit\.ly|tinyurl\.com|t\.co|lnkd\.in|simplify\.jobs/p)/", re.I)


def resolve_url(url: str, c: httpx.Client | None = None) -> str:
    """Follow a short link (some job lists use them) to the real application page; other URLs are returned as is."""
    if not url or not SHORTENER.search(url):
        return url
    try:
        if c is None:
            with _client() as c2:
                return str(c2.get(url).url)
        return str(c.get(url).url)
    except httpx.HTTPError:
        return url


def fetch_posting(url: str) -> Posting:
    errors = []
    with _client() as c:
        url = resolve_url(url, c)
        for strat in STRATEGIES:
            try:
                p = strat(url, c)
                if p:
                    return p
            except (httpx.HTTPError, FetchError, ValueError, KeyError) as e:
                errors.append(f"{strat.__name__.strip('_')}: {e}")
    raise FetchError("; ".join(errors) or "no strategy matched")


CLOSED_RE = re.compile(
    r"no longer accepting applications|(job|position|posting|role|requisition|opening) (is no longer|has been|was) "
    r"(available|filled|closed|removed)|job (not found|has expired|is closed|is no longer)|position (has been )?filled|"
    r"posting (has )?(expired|closed)|couldn'?t find (this|that|the) job|this job (has been|was) (removed|closed)|"
    r"page you('re| are) looking for (doesn'?t|does not|no longer) exist|no longer open|applications? (are|is) closed",
    re.I)


SENTENCE_END = re.compile(r"[.!?]+(?=\s|$)|\n")


def closed_phrase(page: str) -> str:
    """The words on a page that say this posting is closed ('' = none). The same words inside a question, or after
    "when", "if" or "once" in their sentence (an FAQ), say nothing about this posting."""
    # Line breaks in the HTML source aren't ends of sentences; html_to_text puts its own between blocks.
    text = html_to_text(re.sub(r"\s+", " ", page))[:20000]
    for m in CLOSED_RE.finditer(text):
        before = SENTENCE_END.split(text[:m.start()])[-1]
        end = SENTENCE_END.search(text, m.end())
        if not (end and "?" in end.group(0)) and not re.search(r"\b(when|if|once)\b", before, re.I):
            return m.group(0)
    return ""


# Where a job board sends a link whose posting is gone: its list of jobs, a search page, or the site's front page.
LIST_PAGES = {"", "jobs", "careers", "search", "search-results", "results", "openings", "positions", "opportunities",
              "job-search", "jobsearch"}
ID_PARAMS = {"gh_jid", "jid", "id", "pid", "job", "req", "jobid", "reqid", "requisitionid"}
PATH_ID = re.compile(r"^(\d{5,})(?:-|$)|([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})|"
                     r"_((?:[a-z]+-?)?\d{4,}(?:-\d+)?)$", re.I)


def job_ids(url: str) -> set[str]:
    """The IDs a URL names a posting by (empty = it names none)."""
    u = urlparse(url)
    params = ID_PARAMS | ({"token"} if u.netloc.lower().endswith("greenhouse.io") else set())
    ids = {v.lower() for k, vs in parse_qs(u.query).items() if k.lower() in params
           for v in vs if len(v) >= 4 and any(ch.isdigit() for ch in v)}
    for part in u.path.split("/"):
        m = PATH_ID.search(part)
        if m:
            ids.add(next(g for g in m.groups() if g).lower())
    return ids


def is_list_page(url: str) -> bool:
    """A job-board, search or front page, going by its address."""
    u = urlparse(url)
    if parse_qs(u.query).get("error") == ["true"]:  # Greenhouse's "that job is gone"
        return True
    if job_ids(url):
        return False
    parts = [p.lower() for p in u.path.split("/") if p]
    if parts and re.fullmatch(r"[a-z]{2}(-[a-z]{2})?", parts[0]):  # /en/, /en-US/
        parts = parts[1:]
    host = u.netloc.lower()
    if host.startswith(("boards.", "job-boards.")) and host.endswith("greenhouse.io") and len(parts) == 1:
        return True  # a company's board: job-boards.greenhouse.io/<company>
    return (parts[-1] if parts else "") in LIST_PAGES


def redirected_to_list(url: str, r: httpx.Response) -> bool:
    """Was a link to one posting sent on to a list of jobs? Only when the posting's ID is gone from the final URL and
    that page is neither a sign-in page nor a posting itself. A redirect anywhere else doesn't count: skipping an open
    job costs more than opening a closed one."""
    ids, final = job_ids(url), str(r.url)
    if not r.history or not ids or any(i in unquote(final).lower() for i in ids):
        return False
    return is_list_page(final) and not asks_sign_in(r.text) and not _jsonld_posting(final, r.text)


def _ask(c: httpx.Client, api: str) -> tuple[httpx.Response | None, dict]:
    """A job-board API's reply and its JSON object. No reply is (None, {}); a body that isn't an object is {}."""
    try:
        r = c.get(api, headers={"Accept": "application/json"})
    except httpx.HTTPError:
        return None, {}
    try:
        data = r.json()
    except ValueError:
        data = {}
    return r, data if isinstance(data, dict) else {}


def _asked_open(url: str, c: httpx.Client) -> tuple[str, str] | None:
    """Workday, Oracle and Workable serve an almost empty page with status 200 for a job that is gone, so their APIs
    are asked. None = no clear answer, so the page decides: skipping an open job costs more than opening a closed one."""
    if api := _workday_api(url):
        r, d = _ask(c, api)
        if r is not None and r.status_code == 429:
            _sleep(_retry_after(r, 2.0))
            r, d = _ask(c, api)
        if r is None:
            return None
        if r.status_code == 200 and d.get("jobPostingInfo"):
            return "open", "workday"
        # Only the codes seen on closed jobs: a site that blocks robots answers 403 too.
        if r.status_code in (403, 404) and d.get("errorCode") in ("S21", "S22"):
            return "closed", "no longer on the company's Workday site"
    elif api := _oracle_api(url):
        r, d = _ask(c, api)
        items = d.get("items")
        if r is not None and r.status_code == 200 and isinstance(items, list):
            return ("open", "oracle") if items else ("closed", "no longer on the company's Oracle site")
    elif m := re.search(r"https?://apply\.workable\.com/([^/?#]+)/j/([^/?#]+)", url):
        r, d = _ask(c, f"https://apply.workable.com/api/v2/accounts/{m.group(1)}/jobs/{m.group(2)}")
        if r is not None and r.status_code == 200 and d.get("state") == "published":
            return "open", "workable"
        if r is not None and r.status_code == 404 and "Job not found" in r.text:
            return "closed", "no longer on the company's Workable site"
    return None


# Career sites on Eightfold: a removed posting's page still loads (a blank careers page), so its API is asked.
EIGHTFOLD = {"jobs.nvidia.com": "nvidia.com", "apply.careers.microsoft.com": "microsoft.com",
             "careers.qualcomm.com": "qualcomm.com"}


def check_open(url: str) -> tuple[str, str]:
    """Is the posting still open? ('open' | 'closed' | 'unknown', why). Job-board APIs where possible, else the page."""
    try:
        with _client() as c:
            url = resolve_url(url, c)
            m = re.search(r"greenhouse\.io/(?:embed/job_app\?for=)?([\w-]+)/jobs/(\d+)", url)
            q = parse_qs(urlparse(url).query)
            if m or ("gh_jid" in q and (q.get("for") or q.get("board"))):
                board, jid = (m.group(1), m.group(2)) if m else ((q.get("for") or q.get("board"))[0], q["gh_jid"][0])
                r = c.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}")
                if r.status_code == 200:
                    return "open", "greenhouse"
                if r.status_code == 404 and c.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs").status_code == 200:
                    return "closed", "no longer on the company's Greenhouse board"
                return "unknown", f"greenhouse {r.status_code}"
            m = re.search(r"jobs\.ashbyhq\.com/([^/]+)/([0-9a-f-]{36})", url)
            if m:
                r = c.get(f"https://api.ashbyhq.com/posting-api/job-board/{m.group(1)}")
                if r.status_code == 200 and isinstance(r.json(), dict) and r.json().get("jobs") is not None:
                    found = any(j.get("id") == m.group(2) for j in r.json()["jobs"])
                    return ("open", "ashby") if found else ("closed", "no longer on the company's Ashby board")
                return "unknown", f"ashby {r.status_code}"
            m = re.search(r"jobs\.lever\.co/([^/]+)/([0-9a-f-]{36})", url)
            if m:
                r = c.get(f"https://api.lever.co/v0/postings/{m.group(1)}/{m.group(2)}")
                if r.status_code == 200:
                    return "open", "lever"
                return ("closed", "no longer on the company's Lever board") if r.status_code == 404 else ("unknown", f"lever {r.status_code}")
            m = re.search(r"//([\w.-]+)/careers/job/(\d+)", url)
            if m and m.group(1) in EIGHTFOLD:
                r = c.get(f"https://{m.group(1)}/api/pcsx/position_details",
                          params={"position_id": m.group(2), "domain": EIGHTFOLD[m.group(1)]})
                if r.status_code == 200:
                    return "open", "company site"
                if r.status_code == 404 and "Position not found" in r.text:
                    return "closed", "the company's site no longer has this position"
                return "unknown", f"company site {r.status_code}"
            if answer := _asked_open(url, c):
                return answer
            r = c.get(url)
            if r.status_code in (404, 410):
                return "closed", f"the page returns {r.status_code}"
            if r.status_code >= 400:
                return "unknown", f"HTTP {r.status_code}"
            if redirected_to_list(url, r):
                return "closed", f"the link now goes to a job list ({str(r.url)[:100]})"
            said = closed_phrase(r.text)
            return ("closed", f'the page says "{said}"') if said else ("open", "page")
    except (httpx.HTTPError, ValueError) as e:
        return "unknown", type(e).__name__


def fetch_page_text(url: str) -> str:
    """Plain fetch for the agent's fetch_url tool (company pages, team pages)."""
    try:
        return fetch_posting(url).text
    except FetchError as e:
        return f"[fetch failed: {e}]"
