"""Find jobs straight from company job boards and career sites (no Claude), before they reach the GitHub lists.

Three sweeps, each reading public JSON APIs (no browser, no account, no scraping of LinkedIn/Indeed):
- boards:  every Greenhouse / Ashby / Lever board in resume_tools/data/ats_boards.tsv (seeded from
           alecswang/please-hire-me, MIT) plus every board that has posted a new-grad role on the GitHub lists in
           the last 6 months (learned automatically into jobs/ats_boards_learned.tsv).
- portals: big-company career sites: Amazon, Nvidia / Salesforce / Intel (Workday), Microsoft / Qualcomm / Netflix
           (Eightfold), AMD, Uber, Apple, Google. These need an account to apply; you apply yourself.
- vc:      VC portfolio job boards (a16z, Sequoia, Lightspeed, Kleiner Perkins, GV, Bessemer), which publish the
           minimum years of experience and pay.

Postings with a generic title ("Software Engineer") are kept only if their description passes the deal-breaker
scan and shows no seniority language. Results go to jobs/sweep_listings.json in the same format as the GitHub
lists, so `findjobs` scores, filters, and de-duplicates them with everything else.

A source that doesn't answer is noted in jobs/sweep_late.json with the time it still has to be read from, and the
next sweep reads it from there.

Portal and board code adapted from alecswang/please-hire-me (MIT): scripts/delta_sweep.py, portal_sweep.py,
list_sweep.py.
"""

from __future__ import annotations

import html as _html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FutTimeout
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from .screen import scan
from .store import locked, norm_url, write_atomic

UTC = timezone.utc
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128 Safari/537.36",
      "Accept": "application/json"}
SEED = Path(__file__).parent / "data" / "ats_boards.tsv"

NEWGRAD = re.compile(r"new grad|new college|university|graduate|early career|entry|campus|20(26|27)|\b(I|1)\b|"
                     r"associate software|junior", re.I)
SOFT = re.compile(r"software|developer|engineer|machine learning|\bml\b|\bai\b|data|backend|full.?stack|platform|"
                  r"infrastructure|forward.?deployed", re.I)
BAD = re.compile(r"senior|\bsr\b|\bsr\.|staff|principal|\blead\b|manager|director|head of|\bvp\b|architect|\bII\b|"
                 r"\bIII\b|\bIV\b|\bintern(?:ship)?s?\b|recruit|sales|account exec|designer|marketing|counsel|legal|finance|"
                 r"hardware|mechanical|electrical|firmware|\brf\b|analog|asic|fpga|verification|manufactur|technician|"
                 r"solutions engineer|support engineer|customer success|ph\.?d", re.I)
SENIOR_BODY = re.compile(r"senior[, ]+production|staff[- ]level|proven track record|track record of|at \w+ scale|"
                         r"\bexpert (in|level)|led (a )?team|mentor(ing)? (junior|other) engineers|"
                         r"not (a role )?for (interns|internships|new grad)", re.I)
CA_US = re.compile(r"california|\bCA\b|san francisco|\bsf\b|bay area|palo alto|mountain view|menlo park|sunnyvale|"
                   r"san jose|redwood city|oakland|berkeley|san mateo|santa clara|cupertino|emeryville|foster city|"
                   r"burlingame|san bruno|south san francisco|los angeles|santa monica|irvine|san diego|pasadena|"
                   r"sacramento|remote|united states|\bus\b|\busa\b", re.I)
ABROAD = re.compile(r"london|toronto|canada|india|bangalore|bengaluru|berlin|paris|singapore|sydney|tokyo|europe|"
                    r"emea|apac|mexico|brazil|israel|dublin|amsterdam|zurich|poland|hong kong", re.I)


def _ts(s) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=UTC)
    except ValueError:
        return None


def _text(h: str) -> str:
    h = _html.unescape(h or "")
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", _html.unescape(h)))


def listing(company, title, locs, url, posted: datetime, source: str, **extra) -> dict:
    """A row in the GitHub lists' format, so findjobs handles it like any other listing."""
    return {"company_name": company, "title": title.strip(), "locations": [l for l in locs if l] or ["United States"],
            "url": url, "date_posted": int(posted.timestamp()), "active": True, "is_visible": True,
            "sponsorship": "", "_source": source, **extra}


def _keep(title: str, locs: str, body: str = "", need_newgrad: bool = False) -> bool:
    if not SOFT.search(title) or BAD.search(title):
        return False
    if locs and ABROAD.search(locs) and not CA_US.search(locs):
        return False
    if locs and not CA_US.search(locs):
        return False
    grad = bool(NEWGRAD.search(title))
    if need_newgrad and not grad:
        return False
    if body:
        if scan(body, title).hard:
            return False
        if not grad and SENIOR_BODY.search(body):
            return False
    return True


def _refused(r: httpx.Response) -> None:
    """Response hook: a 4xx or 5xx answer is an error, not an empty result. Redirects are still followed."""
    if r.is_error:
        r.raise_for_status()


class Late:
    """What past sweeps missed, per source ("ashby:acme", "portal:Amazon", "vc:a16z"), and what this one did."""

    def __init__(self, entries: dict, floor: datetime):
        self.entries, self.floor = entries, floor
        self.changes: dict[str, str | None] = {}  # key -> time still to read from, or None once it answered
        self.answered = 0

    def since(self, key: str, since: datetime) -> datetime:
        """The time to read this source from: earlier if it was missed, never before the 30 days that are kept."""
        missed = _ts(self.entries.get(key, ""))
        return max(min(since, missed or since), self.floor)

    def done(self, key: str, since: datetime, answered: bool) -> None:
        self.changes[key] = None if answered else since.isoformat()
        self.answered += answered


def _read_late(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


# ---------------------------------------------------------------------------------------------------- boards
ATS_URL = re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_app\?for=)?([A-Za-z0-9_-]+)|"
                     r"jobs\.ashbyhq\.com/([A-Za-z0-9._-]+)|jobs\.lever\.co/([A-Za-z0-9._-]+)", re.I)


def board_of(url: str) -> tuple[str, str] | None:
    m = ATS_URL.search(url or "")
    if not m:
        return None
    if m.group(1) and m.group(1).lower() not in ("embed",):
        return "greenhouse", m.group(1).lower()
    if m.group(2):
        return "ashby", m.group(2)
    if m.group(3):
        return "lever", m.group(3).lower()
    return None


def boards(jobs_dir: Path, listings: list[dict]) -> list[tuple[str, str, str]]:
    """(ats, slug, company name) for the seed boards, learned boards, and boards seen in the job lists in the last
    6 months (those are added to jobs/ats_boards_learned.tsv)."""
    names: dict[tuple[str, str], str] = {}
    for f in (SEED, jobs_dir / "ats_boards_learned.tsv"):
        if f.exists():
            for line in f.read_text(encoding="utf-8").splitlines():
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 2 and not line.startswith("#"):
                    names.setdefault((parts[0], parts[1]), parts[2] if len(parts) > 2 else "")
    cutoff = time.time() - 180 * 86400
    new = {}
    for x in listings:
        b = board_of(x.get("url", ""))
        if b and (x.get("date_posted") or 0) > cutoff and b not in names:
            new[b] = x.get("company_name", "")
    if new:
        names.update(new)
        with open(jobs_dir / "ats_boards_learned.tsv", "a", encoding="utf-8") as f:
            f.write("".join(f"{a}\t{s}\t{n}\n" for (a, s), n in sorted(new.items())))
    return sorted((a, s, n) for (a, s), n in names.items())


def _board(c: httpx.Client, ats: str, slug: str, name: str, since: datetime) -> list[dict]:
    out, fallback = [], name or slug.replace("-", " ").title()
    time.sleep(0.2)  # boards read as dead when hit too fast

    def get(url: str, closed):
        r = c.get(url)
        if r.status_code in (404, 410):  # the board is gone: that is an answer, don't retry it forever
            return closed
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        return r.json()

    if ats == "ashby":
        d = get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true", {})
        company = (d.get("organization") or {}).get("name") if isinstance(d, dict) else None
        for j in (d.get("jobs") or []) if isinstance(d, dict) else []:
            t = _ts(j.get("publishedAt") or "")
            if not t or t < since or not j.get("isListed", True):
                continue
            locs = [j.get("location") or ""] + [x.get("location", "") for x in (j.get("secondaryLocations") or [])]
            if j.get("isRemote") and not any("remote" in l.lower() for l in locs):
                locs.append("Remote")
            if _keep(j.get("title", ""), "; ".join(locs), j.get("descriptionPlain") or ""):
                comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
                out.append(listing(company or fallback, j.get("title", ""), locs,
                                   j.get("jobUrl", ""), t, "company boards", pay=comp))
    elif ats == "greenhouse":
        d = get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", {})
        for j in (d.get("jobs") or []) if isinstance(d, dict) else []:
            t = _ts(j.get("first_published") or j.get("updated_at") or "")
            if not t or t < since:
                continue
            loc = (j.get("location") or {}).get("name", "")
            if _keep(j.get("title", ""), loc, _text(j.get("content", ""))):
                out.append(listing(name or j.get("company_name") or fallback, j.get("title", ""), [loc],
                                   j.get("absolute_url", ""), t, "company boards"))
    elif ats == "lever":
        d = get(f"https://api.lever.co/v0/postings/{slug}?mode=json", [])
        for j in d if isinstance(d, list) else []:
            t = datetime.fromtimestamp((j.get("createdAt") or 0) / 1000, UTC)
            if t < since:
                continue
            cat = j.get("categories") or {}
            locs = [cat.get("location") or ""] + (cat.get("allLocations") or [])
            body = (j.get("descriptionPlain") or "") + " " + " ".join(_text(x.get("content", "")) for x in j.get("lists") or [])
            if _keep(j.get("text", ""), "; ".join(locs), body):
                out.append(listing(fallback, j.get("text", ""), locs, j.get("hostedUrl", ""), t,
                                   "company boards"))
    return out


def sweep_boards(jobs_dir: Path, listings: list[dict], since: datetime, deadline: float, late: Late,
                 log=print) -> list[dict]:
    pairs = boards(jobs_dir, listings)
    pairs.sort(key=lambda p: f"{p[0]}:{p[1]}" not in late.entries)  # boards missed last time go first
    log(f"   Company boards: reading {len(pairs)} Greenhouse / Ashby / Lever boards...")
    out, missed = [], 0
    c = httpx.Client(timeout=20, headers=UA, follow_redirects=True)
    ex = ThreadPoolExecutor(8)
    futs = {}
    try:
        for a, s, n in pairs:
            key = f"{a}:{s}"
            frm = late.since(key, since)
            futs[ex.submit(_board, c, a, s, n, frm)] = key, frm
        for f in as_completed(list(futs), timeout=max(5, deadline - time.time())):
            key, frm = futs.pop(f)
            try:
                out += f.result()
                late.done(key, frm, True)
            except Exception:  # noqa: BLE001 - a dead or throttled board is normal
                late.done(key, frm, False)
                missed += 1
    except FutTimeout:
        log("   (stopped at the time limit)")
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    for key, frm in futs.values():  # no result in time
        late.done(key, frm, False)
        missed += 1
    log(f"   Company boards: {len(out)} matching posting(s)"
        + (f"; {missed} board(s) didn't answer, the next sweep reads them again" if missed else ""))
    return out


# ---------------------------------------------------------------------------------------------------- portals
WORKDAY = [("Nvidia", "nvidia", "wd5", "NVIDIAExternalCareerSite"), ("Salesforce", "salesforce", "wd12", "External_Career_Site"),
           ("Intel", "intel", "wd1", "External")]
WD_QUERIES = ["new college grad software", "new college graduate software engineer", "university graduate engineer"]
REL = re.compile(r"Posted (Today|Yesterday|(\d+)\+? Days? Ago)", re.I)


def sweep_portals(since: datetime, late: Late, log=print) -> list[dict]:
    rows, now = [], datetime.now(UTC)

    def guard(name, fn, *args):
        key = f"portal:{name}"
        frm, n0 = late.since(key, since), len(rows)
        try:
            fn(frm, *args)
            late.done(key, frm, True)
            log(f"   {name}: {len(rows) - n0}")
        except Exception as e:  # noqa: BLE001 - one site changing its API shouldn't stop the rest
            late.done(key, frm, False)
            log(f"   {name}: skipped ({type(e).__name__}), the next sweep reads it again")

    with httpx.Client(timeout=25, headers=UA, follow_redirects=True,
                      event_hooks={"response": [_refused]}) as c:
        def amazon(since):
            for q in ["software development engineer", "software engineer university", "sde new grad"]:
                d = c.get("https://www.amazon.jobs/en/search.json", params={
                    "base_query": q, "country[]": "USA", "result_limit": 100, "sort": "recent",
                    "category[]": "software-development"}).json()
                for j in d.get("jobs") or []:
                    try:
                        posted = datetime.strptime(j.get("posted_date", ""), "%B %d, %Y").replace(tzinfo=UTC)
                    except ValueError:
                        continue
                    if posted >= since and _keep(j.get("title", ""), j.get("location", ""), need_newgrad=True):
                        rows.append(listing("Amazon", j["title"], [j.get("location", "")],
                                            "https://www.amazon.jobs" + j.get("job_path", ""), posted, "company sites"))
                time.sleep(1)

        def workday(since, label, tenant, wd, site):
            seen = set()
            for q in WD_QUERIES:
                d = c.post(f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs",
                           json={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": q}).json()
                for j in d.get("jobPostings") or []:
                    m = REL.search(j.get("postedOn") or "")
                    if not m:
                        continue
                    days = 0 if m.group(1).lower() == "today" else 1 if m.group(1).lower() == "yesterday" else int(m.group(2))
                    posted, path = now - timedelta(days=days), j.get("externalPath", "")
                    loc = j.get("locationsText", "") or ""
                    if path in seen or posted < since:
                        continue
                    seen.add(path)
                    if "Locations" in loc and path.startswith("/job/US"):
                        loc = "United States"
                    if _keep(j.get("title", ""), loc, need_newgrad=True):
                        rows.append(listing(label, j["title"], [loc],
                                            f"https://{tenant}.{wd}.myworkdayjobs.com/en-US/{site}{path}", posted,
                                            "company sites"))
                time.sleep(1)

        def eightfold(since, label, host, domain):
            for q in ["university", "college graduate", "new grad"]:
                d = c.get(f"https://{host}/api/pcsx/search",
                          params={"domain": domain, "query": q, "location": "United States", "start": 0}).json()
                for p in ((d or {}).get("data") or {}).get("positions") or []:
                    posted = datetime.fromtimestamp(int(p.get("postedTs") or 0), UTC)
                    loc = "; ".join(p.get("locations") or [])
                    if posted >= since and _keep(p.get("name", ""), loc, need_newgrad=True):
                        rows.append(listing(label, p["name"].lstrip("#"), p.get("locations") or [],
                                            f"https://{host}{p.get('positionUrl') or '/careers/job/' + str(p['id'])}",
                                            posted, "company sites"))
                time.sleep(3)

        def netflix(since):
            d = c.get("https://explore.jobs.netflix.net/api/apply/v2/jobs", params={
                "domain": "netflix.com", "query": "software engineer", "location": "United States", "num": 100,
                "sort_by": "timestamp"}).json()
            for p in (d or {}).get("positions") or []:
                posted = datetime.fromtimestamp(int(p.get("t_create") or 0), UTC)
                if posted >= since and _keep(p.get("name", ""), p.get("location", ""), need_newgrad=True):
                    rows.append(listing("Netflix", p["name"], [p.get("location", "")],
                                        f"https://explore.jobs.netflix.net/careers/apply?pid={p['id']}&domain=netflix.com",
                                        posted, "company sites"))

        def amd(since):
            for q in ["software engineer new college grad", "software engineer university"]:
                d = c.get("https://careers.amd.com/api/jobs", params={"keywords": q, "location": "United States",
                                                                    "limit": 50, "sortBy": "posted_date",
                                                                    "descending": "true"}).json()
                for j in (d or {}).get("jobs") or []:
                    j = j.get("data", {})
                    posted = _ts(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", j.get("posted_date", "") or ""))
                    if posted and posted >= since and _keep(j.get("title", ""), j.get("full_location", ""), need_newgrad=True):
                        rows.append(listing("AMD", j["title"], [j.get("full_location", "")],
                                            f"https://careers.amd.com/careers-home/jobs/{j['req_id']}", posted, "company sites"))
                time.sleep(1)

        def uber(since):
            for q in ["software engineer", "new grad"]:
                u = ("https://iaziqy.fa.ocs.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
                     "?onlyData=true&expand=requisitionList&finder=findReqs;siteNumber=UberCareers,"
                     f"keyword=%22{q.replace(' ', '%20')}%22,limit=50,sortBy=POSTING_DATES_DESC")
                d = c.get(u).json()
                for x in (((d or {}).get("items") or [{}])[0].get("requisitionList") or []):
                    posted = _ts((x.get("PostedDate") or "") + "T00:00:00Z")
                    if posted and posted >= since and _keep(x.get("Title", ""), x.get("PrimaryLocation", ""), need_newgrad=True):
                        rows.append(listing("Uber", x["Title"], [x.get("PrimaryLocation", "")],
                                            f"https://jobs.uber.com/en/jobs/{x['Id']}/", posted, "company sites"))
                time.sleep(1)

        def google(since):
            for q in ['"software engineer" "university graduate"', '"software engineer" "early career"']:
                page = c.get("https://www.google.com/about/careers/applications/jobs/results/",
                             params={"q": q, "location": "California, USA", "sort_by": "date"},
                             headers={**UA, "Accept": "text/html"}).text
                for chunk in re.split(r'<li class="lLd3Je"', page)[1:]:
                    jid = re.search(r"ssk='\d+:(\d+)'", chunk)
                    title = re.search(r'<h3 class="QJPWVe">([^<]+)</h3>', chunk)
                    if jid and title and _keep(_html.unescape(title.group(1)), "", need_newgrad=True):
                        rows.append(listing("Google", _html.unescape(title.group(1)), ["California, USA"],
                                            f"https://www.google.com/about/careers/applications/jobs/results/{jid.group(1)}",
                                            now, "company sites"))
                time.sleep(1)

        guard("Amazon", amazon)
        for label, tenant, wd, site in WORKDAY:
            guard(label, workday, label, tenant, wd, site)
        for label, host, domain in [("Microsoft", "apply.careers.microsoft.com", "microsoft.com"),
                                    ("Qualcomm", "careers.qualcomm.com", "qualcomm.com")]:
            guard(label, eightfold, label, host, domain)
        for name, fn in [("Netflix", netflix), ("AMD", amd), ("Uber", uber), ("Google", google)]:
            guard(name, fn)
    return rows


# ---------------------------------------------------------------------------------------------------- VC boards
CONSIDER = [("a16z", "portfoliojobs.a16z.com", "andreessen-horowitz"), ("Sequoia", "jobs.sequoiacap.com", "sequoia-capital"),
            ("Lightspeed", "jobs.lsvp.com", "lightspeed"), ("Kleiner Perkins", "jobs.kleinerperkins.com", "kleiner-perkins"),
            ("GV", "jobs.gv.com", "gv"), ("Bessemer", "jobs.bvp.com", "bessemer-ventures")]


def sweep_vc(since: datetime, late: Late, log=print) -> list[dict]:
    rows = []
    for label, host, board in CONSIDER:
        key = f"vc:{label}"
        frm = late.since(key, since)
        try:
            with httpx.Client(timeout=25, headers={**UA, "Accept": "text/html"}, follow_redirects=True,
                              event_hooks={"response": [_refused]}) as c:
                tok = re.search(r'"csrfToken":"([^"]+)"', c.get(f"https://{host}/jobs").text)
                if not tok:
                    late.done(key, frm, False)
                    log(f"   {label}: skipped (no token), the next sweep reads it again")
                    continue
                seq, n0 = None, len(rows)
                for _ in range(10):
                    body = {"meta": {"size": 100, **({"sequence": seq} if seq else {})},
                            "board": {"id": board, "isParent": True}, "query": {}, "grouped": False}
                    d = c.post(f"https://{host}/api-boards/search-jobs", json=body,
                               headers={"x-csrf-token": tok.group(1), "Content-Type": "application/json"}).json()
                    jobs = d.get("jobs") or []
                    old = 0
                    for j in jobs:
                        posted = _ts(j.get("timeStamp", ""))
                        if not posted or posted < frm:
                            old += 1
                            continue
                        yrs = j.get("minYearsExp")
                        if yrs is not None and yrs > 1:
                            continue
                        locs = list(j.get("locations") or [])
                        if j.get("remote"):
                            locs.append("Remote")
                        if not _keep(j.get("title", ""), "; ".join(locs)):
                            continue
                        sal = j.get("salary") or {}
                        pay = (f"${(sal.get('minValue') or 0) // 1000}K-${(sal.get('maxValue') or 0) // 1000}K"
                               if sal.get("maxValue") else "")
                        rows.append(listing(j.get("companyName", ""), j.get("title", ""), locs,
                                            j.get("applyUrl") or j.get("url", ""), posted, f"{label} portfolio", pay=pay,
                                            min_years=yrs))
                    seq = (d.get("meta") or {}).get("sequence")
                    if not jobs or old == len(jobs) or not seq:
                        break
                    time.sleep(1)
                late.done(key, frm, True)
                log(f"   {label} portfolio: {len(rows) - n0}")
        except Exception as e:  # noqa: BLE001
            late.done(key, frm, False)
            log(f"   {label} portfolio: skipped ({type(e).__name__}), the next sweep reads it again")
    return rows


# ---------------------------------------------------------------------------------------------------- driver
def run(jobs_dir: Path, listings: list[dict], only: list[str] | None = None, days: int | None = None,
        minutes: float = 8, log=print) -> dict:
    """Run the sweeps and merge new rows into jobs/sweep_listings.json (rows older than 30 days are dropped)."""
    state_p, out_p = jobs_dir / "sweep_state.json", jobs_dir / "sweep_listings.json"
    try:
        state = json.loads(state_p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        state = {}
    try:
        kept = json.loads(out_p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        kept = []
    start, deadline = datetime.now(UTC), time.time() + minutes * 60
    late_p = jobs_dir / "sweep_late.json"
    late = Late(_read_late(late_p), start - timedelta(days=30))
    counts = {}
    for name, fn in [("boards", lambda s: sweep_boards(jobs_dir, listings, s, deadline, late, log)),
                     ("portals", lambda s: sweep_portals(s, late, log)), ("vc", lambda s: sweep_vc(s, late, log))]:
        if only and name not in only:
            continue
        since = start - timedelta(days=days) if days else (_ts(state.get(name, "")) or start - timedelta(days=10))
        answered = late.answered
        rows = fn(since - timedelta(hours=1))
        counts[name] = len(rows)
        kept += rows
        if late.answered > answered:  # what didn't answer is remembered in sweep_late.json
            state[name] = start.isoformat()
    cutoff = time.time() - 30 * 86400
    seen, merged = set(), []
    with locked(jobs_dir):
        try:  # the sweeps took minutes: another run may have added rows since
            kept += json.loads(out_p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
        for r in sorted(kept, key=lambda r: -(r.get("date_posted") or 0)):
            k = norm_url(r.get("url") or "").lower()
            if k and k not in seen and (r.get("date_posted") or 0) > cutoff:
                seen.add(k)
                merged.append(r)
        write_atomic(out_p, json.dumps(merged))
        entries = _read_late(late_p)  # re-read: another run may have changed other sources
        for key, frm in late.changes.items():
            if frm:
                entries[key] = frm
            else:
                entries.pop(key, None)
        write_atomic(late_p, json.dumps(entries, indent=1))
        write_atomic(state_p, json.dumps(state))
    return {"new": counts, "total": len(merged)}


def load(jobs_dir: Path) -> list[dict]:
    try:
        return json.loads((jobs_dir / "sweep_listings.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
