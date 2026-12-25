"""Find new-grad SWE / Data / AI roles in California that fit Ryan, from public listing feeds.

Sources: the SimplifyJobs New-Grad-Positions listings plus any extra lists in the same format (config
job_sources + more_job_sources), merged and de-duplicated by company + role.
Filtering and scoring are deterministic; Claude then reviews the shortlist for fit (see the
/findjobs skill) before anything is added to the queue.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import date, datetime

import httpx

from .data import Config, company_key, parse_rules, same_company
from .fetch import SHORTENER
from .store import Store, job_id, locked, norm_url, posting_key, with_link, write_atomic

BAY_AREA = [
    "SF", "San Francisco", "South SF", "South San Francisco", "Oakland", "Berkeley", "Emeryville", "Alameda",
    "San Jose", "Santa Clara", "Sunnyvale", "Mountain View", "Palo Alto", "East Palo Alto", "Menlo Park",
    "Redwood City", "San Mateo", "Foster City", "Cupertino", "Milpitas", "Fremont", "Newark", "Hayward",
    "Burlingame", "San Carlos", "San Bruno", "Belmont", "Brisbane", "Los Altos", "Los Gatos", "Campbell",
    "Pleasanton", "Livermore", "Walnut Creek", "San Ramon", "Dublin", "Bay Area", "Santa Cruz",
]
OTHER_CA = ["Los Angeles", "LA", "San Diego", "Irvine", "Sacramento", "Santa Monica", "Pasadena", "El Segundo",
            "Culver City", "Long Beach", "Torrance", "Carlsbad", "Davis", "Santa Barbara", "Riverside", "Fresno",
            "Folsom", "Roseville", "Rancho Cordova", "McClellan Park", "California"]

# These count whatever follows them ("SF, NY"). Other names don't when the region next to them is somewhere else.
ALWAYS_CA = {"SF", "San Francisco", "South SF", "South San Francisco", "Bay Area", "Los Angeles", "San Diego"}
_PROVINCES = "AB BC MB NB NL NS NT NU ON PE QC SK YT"
_CODES = ("AL AK AZ AR CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR "
          "PA RI SC SD TN TX UT VT VA WA WV WI WY DC " + _PROVINCES).replace(" ", "|")
# New York and Washington are left out on purpose: "Oakland, New York" is more often a list of two cities.
_REGIONS = ("Alabama|Alaska|Arizona|Arkansas|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|Illinois|"
            "Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|"
            "Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|North Carolina|North Dakota|Ohio|"
            "Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|"
            "Virginia|West Virginia|Wisconsin|Wyoming|Australia|Queensland|Costa Rica|Canada|Mexico|Ireland|India|"
            "Philippines|United Kingdom|UK|England")
_NO_LETTER_BEFORE, _NO_LETTER_AFTER = r"(?<![^\W\d_])", r"(?![^\W\d_])"
# One more word may belong to the name: Berkeley Heights, NJ is not Berkeley.
ELSEWHERE_AFTER = re.compile(rf"(?:\s+[A-Z][a-z]+)?\s*[,(]\s*(?:{_CODES}|{_REGIONS}){_NO_LETTER_AFTER}")
ELSEWHERE_BEFORE = re.compile(rf"{_NO_LETTER_BEFORE}USA?[\s,\-]+(?:{_CODES})[\s,\-]+$")
# "CA" on its own is California, except right after a Canadian province ("Toronto, ON, CA" is Canada).
CA_CODE = re.compile(rf"{_NO_LETTER_BEFORE}CA{_NO_LETTER_AFTER}")
CANADA_BEFORE = re.compile(rf"{_NO_LETTER_BEFORE}(?:{_PROVINCES.replace(' ', '|')})[\s,\-]+$")

TITLE_OK = re.compile(r"\b(software|swe|sde|developer|engineer|engineering|data|machine learning|ml|ai|backend|"
                      r"back-end|full[- ]?stack|platform|infrastructure|cloud|systems|devops|sre|reliability|"
                      r"applied scientist|forward deployed)\b", re.I)
TITLE_ROLE = re.compile(r"\b(engineer|developer|sde|swe|programmer|scientist)\b", re.I)
TITLE_BAD = re.compile(
    r"\b(senior|sr\.?|staff|principal|lead|manager|director|head of|phd|postdoc|intern|internship|co-?op|"
    r"hardware|mechanical|electrical|firmware|asic|fpga|rf|analog|silicon|chip|verification|manufacturing|"
    r"technician|operator|sales|account|support specialist|recruit|marketing|quality associate|clearance|"
    r"ts/sci|secret|polygraph|nurse|clinical|civil|chemical|process engineer|field service|"
    r"solutions consultant|teacher|tutor|research scientist|master'?s|ms/phd|"
    r"(engineer|developer|scientist|sde)\s*(ii|iii|iv|2|3)|level\s*(ii|iii|2|3)|job developer|job placement|"
    r"placement specialist)\b", re.I)
TITLE_NEWGRAD = re.compile(r"new grad|new college grad|university grad|graduate|early career|entry|associate|"
                           r"junior|\bI\b|\b1\b|20(26|27)", re.I)
TITLE_STRENGTH = re.compile(r"backend|back-end|platform|infrastructure|distributed|data|ai\b|ml\b|machine learning|"
                            r"llm|inference|agent|cloud|api|full[- ]?stack|systems|security|reliability", re.I)
TITLE_WEAK = re.compile(r"ios|android|mobile|embedded|robotics|game|graphics|frontend|front-end|ui\b|test|qa\b|"
                        r"automation engineer|salesforce|sap\b|servicenow developer|mainframe|cobol", re.I)

# "Engineer" alone says nothing about software: company boards list aerodynamics, propulsion and quality engineers too.
SOFTWARE = re.compile(
    r"\b(software|sw|swe|sde|sdet|developer|programmer|full[- ]?stack|back[- ]?end|front[- ]?end|web|data(?! ?cent(er|re))|"
    r"database|analytics|business intelligence|bi|etl|sql|machine learning|deep learning|ml|mlops|ai|genai|llms?|nlp|"
    r"agent(s|ic)?|computer vision|inference|devops|devsecops|sre|site reliability|cloud|kubernetes|apis?|compilers?|"
    r"quant|python|java(script)?|typescript|golang|react|ruby|rust|scala|salesforce|servicenow)\b", re.I)
# Software at a software company, something else at a rocket company: these need a title without a PHYSICAL word.
MAYBE_SOFTWARE = re.compile(
    r"\b(platform|infrastructure|systems?|security|applications?|products?|founding|deploy(ed|ment)?|network(ing)?|"
    r"automation|performance|distributed|solutions?|research|kernels?|models?|perception|release|gtm|growth|identity|iam|privacy|payments|"
    r"observability|search|implementation|integrations|customer|qa|ios|android|mobile)\b", re.I)
PHYSICAL = re.compile(
    r"\b(aero\w*|air(frame|craft)\w*|avionics?|propulsion|structur(es|al)|thermal|payloads?|missions?|radar|antennas?|"
    r"satellites?|spacecraft|launch|flight|vehicles?|battery|power|rtl|signal|photonics?|optic(s|al)|lasers?|"
    r"materials?|welding|machining|mechatronics?|hydraulics?|hvac|plant|facilit(y|ies)|construction|industrial|quality|"
    r"hitl?|pcb|circuits?|soc|cad|gnc|controls?|assembly|supply chain|sourcing|fluids?|space|ground|sigint|cabin|"
    r"energetics|robotics?|product design)\b", re.I)

CATEGORIES = {"Software", "AI/ML/Data", "Software Engineering", "Data Science, AI & Machine Learning"}


@dataclass
class Candidate:
    id: str
    company: str
    role: str
    location: str
    url: str
    posted: str
    score: float
    flags: list[str]
    base_hint: str
    source: str = "Simplify new-grad list"
    posted_ts: float = 0.0


def _names_city(city: str, place: str) -> bool:
    """Whether this one place names that California city, and not its namesake somewhere else."""
    pattern = _NO_LETTER_BEFORE + re.escape(city) + _NO_LETTER_AFTER
    if city == "Dublin":  # Ireland and Ohio have one too, so it has to say California
        pattern += rf"(?=\s*[,(]?\s*(?:CA|California){_NO_LETTER_AFTER})"
    for m in re.finditer(pattern, place):
        if city in ALWAYS_CA:
            return True
        if city == "LA" and m.start():  # after a comma it is Louisiana
            continue
        if not (ELSEWHERE_AFTER.match(place, m.end()) or ELSEWHERE_BEFORE.search(place[:m.start()])):
            return True
    return False


def _place_score(place: str) -> float:
    if any(_names_city(c, place) for c in BAY_AREA):
        return 3.0
    if any(_names_city(c, place) for c in OTHER_CA):
        return 1.5
    if any(not CANADA_BEFORE.search(place[:m.start()]) for m in CA_CODE.finditer(place)):
        return 1.5
    return 0.0


def is_software(title: str, listed_as_software: bool = False) -> bool:
    """Whether a title names software, data or AI work. A bare "Engineer I" counts only on a list sorted by category."""
    if SOFTWARE.search(title):
        return True
    return (listed_as_software or bool(MAYBE_SOFTWARE.search(title))) and not PHYSICAL.search(title)


def drop_misfits(store: Store, keep: str = "") -> list[str]:
    """Take jobs off the list that an older version let through: not software, neither in California nor remote, or a
    company name that is a piece of an email's HTML (those come back under their real name). Jobs added by hand and the
    job `keep` stay."""
    dropped = []
    if all(_fits(r) or r["id"] == keep for r in store.queue()):
        return dropped
    with store.edit_queue() as rows:
        for r in [r for r in rows if not _fits(r) and r["id"] != keep]:
            rows.remove(r)
            dropped.append(r)
    for r in dropped:  # not "skipped": one with a broken company name may come back under its real one
        store.log("misfit_dropped", id=r["id"], company=r["company"], role=r["role"], url=r.get("url", ""))
    return [with_link(f"{r['company'] if '<' not in r['company'] else '(no company name)'} | {r['role']}", r.get("url", ""))
            for r in dropped]


def _by_hand(row: dict) -> bool:
    return bool(re.search(r"added by ryan|shortlist|hand-picked|manual", row.get("source", "") + " " + row.get("reason", ""), re.I))


def _fits(row: dict) -> bool:
    if _by_hand(row):
        return True
    places = [x.strip() for x in re.split(r"[;|]", row.get("location", "")) if x.strip()]
    if places and not _loc_score(places)[0]:
        return False
    return "<" not in row.get("company", "") and is_software(row.get("role", ""), row.get("source", "").startswith("Simplify"))


def _loc_score(locs: list[str]) -> tuple[float, str]:
    """The best score of any one place, and the locations joined as they are shown."""
    joined = "; ".join(locs)
    best = max(_place_score(p.strip()) for p in re.split(r"[;|/]", joined))
    if best:
        return best, joined
    if re.search(r"remote", joined, re.I) and re.search(r"US|United States|USA", joined):
        return 0.5, joined
    return 0.0, joined


def _base_hint(title: str) -> str:
    t = title.lower()
    if re.search(r"\b(ml|ai|machine learning|llm|inference|applied scientist|agent|genai|nlp|model)\b", t):
        return "AI"
    if re.search(r"\b(data engineer|data scientist|analytics|data platform engineer|etl|warehouse|bi\b|data infrastructure)", t):
        return "Data" if "platform" not in t else "SWE"
    return "SWE"


def title_score(cfg: Config, company: str, title: str) -> float:
    score = 0.0
    if TITLE_NEWGRAD.search(title):
        score += 2
    if TITLE_STRENGTH.search(title):
        score += 1.5
    if TITLE_WEAK.search(title):
        score -= 2
    if re.search(r"scientist", title, re.I):
        score -= 1  # Ryan targets engineering roles; data science is a weaker fit
    if any(same_company(company, p) for p in cfg.preferred_companies):
        score += 1
    return score


# Flags from the posting's own text, and what they are worth in the ranking.
WELCOME, ASKS_YEARS, LAST_CLASS = "new grads welcome", "asks for 2+ years", "for 2026 graduates"
FLAG_POINTS = {WELCOME: 1.5, ASKS_YEARS: -1.5, LAST_CLASS: -1.5}


def check_postings(cfg: Config, store: Store, keep: str = "") -> list[str]:
    """Read the saved postings of queued jobs again when the deal-breaker scan has become better (no web, no AI).

    A job the scan rules out leaves the list like any skipped one. The others get a flag and a better or worse place
    from what their posting says. Each posting is read once per version. Jobs added by hand, `keep` and jobs whose form
    is filled stay as they are.
    """
    from .screen import SCREEN_VERSION, for_new_grads, scan
    done_p = store.dir / "screened.json"
    try:
        saved = json.loads(done_p.read_text(encoding="utf-8"))
        done = set(saved["ids"]) if saved["version"] == SCREEN_VERSION else set()
    except (OSError, ValueError, KeyError, TypeError):
        done = set()
    todo = {r["id"]: r for r in store.queue() if r["id"] not in done and r["id"] != keep}
    if not todo:
        return []
    out, flags, known = {}, {}, len(done)
    for meta in cfg.resumes_dir.glob("*/job.json"):
        posting = meta.parent / "posting.md"
        job = store.load_job(meta.parent) if posting.exists() else None
        if not job or job.id not in todo or "application" in job.steps:
            continue
        text, row = posting.read_text(encoding="utf-8", errors="replace"), todo[job.id]
        res = scan(text, job.role)
        done.add(job.id)
        if res.hard and cfg.auto_skip_dealbreakers and not _by_hand(row):
            out[job.id] = (job, *res.hard[0])
        elif any(re.match(r"([2-9]|1\d)\+ years.*mentioned", label) for label, _ in res.soft):
            flags[job.id] = ASKS_YEARS
        elif "2026" in job.role and "2027" not in job.role + text:
            flags[job.id] = LAST_CLASS
        elif for_new_grads(text) and not TITLE_NEWGRAD.search(job.role):
            flags[job.id] = WELCOME
    if len(done) == known:
        return []
    with store.edit_queue() as rows:
        for r in [r for r in rows if r["id"] in out]:
            rows.remove(r)
        for r in rows:
            flag, has = flags.get(r["id"]), (r.get("flags") or "").split("; ")
            if flag and flag not in has:
                r["flags"] = "; ".join([f for f in has if f] + [flag])
                r["score"] = str(round(float(r.get("score") or 0) + FLAG_POINTS[flag], 2))
    for job, label, _ in out.values():
        job.status = "skipped"
        job.save()
        store.log("skipped", id=job.id, company=job.company, role=job.role, url=job.url, reason=f"auto-screen: {label}")
    write_atomic(done_p, json.dumps({"version": SCREEN_VERSION, "ids": sorted(done)}))
    return [with_link(f"{job.company} | {job.role}: {label} (\"{line[:90]}\")", job.url) for job, label, line in out.values()]


def rescore_row(cfg: Config, row: dict) -> float:
    """Score a queue row on the same scale as findjobs (used for rows migrated from the old shortlist)."""
    loc, _ = _loc_score([x.strip() for x in re.split(r"[;|]", row.get("location", "")) if x.strip()])
    score = loc + title_score(cfg, row.get("company", ""), row.get("role", ""))
    if re.search(r"greenhouse\.io|gh_jid=|ashbyhq\.com|lever\.co", row.get("url", ""), re.I):
        score += 1
    if re.search(r"shortlist|hand-picked|manual", (row.get("source", "") + " " + row.get("reason", "")), re.I):
        score += 1  # picked by hand: a small edge over an automatic pick
    score += sum(FLAG_POINTS.get(f.strip(), 0) for f in (row.get("flags") or "").split(";"))
    return round(score, 2)


_YEAR = r"(?:20[23]\d|['’]\d\d)"
_NEW_GRAD = r"(?:new(?:\s+college)?\s+grad(?:uate)?|university\s+grad(?:uate)?|early\s+career|entry[- ]level)"
_LEVEL = rf"(?:(?:{_YEAR}\s+)?{_NEW_GRAD}(?:\s+{_YEAR})?)"
_BRACKETED = rf"[\[(]\s*(?:{_LEVEL}|{_YEAR})\s*[\])]"
TITLE_FRONT = re.compile(rf"^\s*(?:{_BRACKETED}|{_LEVEL}\b|20[23]\d\b)[\s:\-–—|,]*", re.I)
TITLE_END = re.compile(rf"[\s,:\-–—|]*(?:{_BRACKETED}|(?<!\w)(?:{_LEVEL}|20[23]\d))\s*$", re.I)


def norm_title(t: str) -> str:
    """'New Grad 2027: Software Engineer 🛂', 'Software Engineer - New College Grad 2027' and '[2027] Software
    Engineer, Early Career' are the same role in three lists. Only the year and the new-grad wording are dropped."""
    t, before = t or "", None
    while t != before:
        before = t
        t = re.sub(r"[^\w\])+#]+$", "", t)  # a list's emoji
        for part in (TITLE_FRONT, TITLE_END):
            shorter = part.sub("", t)
            if re.search(r"[A-Za-z]", shorter):  # "New Grad" alone is still a title
                t = shorter
    return re.sub(r"[^a-z0-9]", "", t.lower())


def source_name(url: str) -> str:
    m = re.search(r"githubusercontent\.com/([^/]+)/([^/]+)/", url)
    if not m:
        return "job list"
    return {"SimplifyJobs": "Simplify new-grad list"}.get(m.group(1), f"{m.group(1)}/{m.group(2)} list")


_AGE = re.compile(r"(\d+)\s*(mo|h|d|w|y)\b", re.I)


def _clean_cell(c: str) -> str:
    c = re.sub(r"<[^>]+>", " ", c)
    c = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", c)
    return re.sub(r"\s+", " ", c.replace("**", "").replace("&amp;", "&")).strip()


def parse_md_table(text: str, source: str) -> list[dict]:
    """Rows from a GitHub README job table (Company | Position/Role | Location | ... | Apply/Posting | Age/Posted),
    in the same shape as the JSON lists. A row starting with an arrow continues the company above."""
    now, out, header, company = time.time(), [], None, ""
    for line in text.splitlines():
        if not line.startswith("|"):
            header = None if not line.strip() else header
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        low = [_clean_cell(c).lower() for c in cells]
        if "company" in low and any(k in low for k in ("position", "role")):
            header = {name: i for i, name in enumerate(low)}
            continue
        if header is None or set(line.replace("|", "").strip()) <= set("-: "):
            continue
        get = lambda *names: next((cells[header[n]] for n in names if n in header and header[n] < len(cells)), "")
        comp = _clean_cell(get("company"))
        company = company if comp in ("↳", "") else comp
        title = _clean_cell(get("position", "role"))
        link_cell = get("posting", "apply", "application", "application/link", "link")
        m = re.search(r'href="([^"]+)"|\]\((https?://[^)\s]+)\)', link_cell)
        url = (m.group(1) or m.group(2)) if m else ""
        if not (company and title and url) or "🔒" in line:
            continue
        age = _AGE.search(_clean_cell(get("age", "posted", "date posted")))
        mult = {"h": 3600, "d": 86400, "w": 7 * 86400, "mo": 30 * 86400, "y": 365 * 86400}
        posted = now - int(age.group(1)) * mult[age.group(2).lower()] if age else now
        out.append({"title": title, "company_name": company, "url": url, "active": True, "is_visible": True,
                    "locations": [l.strip() for l in re.split(r"<br\s*/?>|;", get("location")) if l.strip()]
                    or [_clean_cell(get("location"))], "date_posted": posted, "_source": source})
    return out


def fetch_listings(cfg: Config, log=print, include_sweeps: bool = True) -> list[dict]:
    """All configured lists, newest first per role. A list that fails to download is skipped (unless all fail)."""
    out, errors = [], []
    srcs = list(dict.fromkeys(cfg.job_sources + cfg.more_job_sources))
    with httpx.Client(timeout=60, follow_redirects=True) as c:
        for src in srcs:
            try:
                r = c.get(src)
                r.raise_for_status()
                data = r.json()
            except Exception as e:  # noqa: BLE001 - one bad list shouldn't stop the refill
                errors.append(f"{source_name(src)}: {e}")
                continue
            rows = data if isinstance(data, list) else data.get("listings", [])
            for x in rows:
                if isinstance(x, dict):
                    x["_source"] = source_name(src)
                    out.append(x)
        for src in getattr(cfg, "md_job_sources", []) or []:
            try:
                r = c.get(src)
                r.raise_for_status()
                name = "/".join(src.split("/")[3:5])
                out += parse_md_table(r.text, name)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{src.split('/')[4] if src.count('/') > 4 else src}: {e}")
    if errors and not out:
        raise RuntimeError("; ".join(errors))
    for e in errors:
        log(f"(Skipped a job list that didn't download: {e})")
    if include_sweeps and cfg.use_sweeps:
        from .sweep import load
        swept = load(cfg.jobs_dir)
        if swept:
            out += swept  # straight from company boards and career sites (python -m resume_tools sweep)
    if include_sweeps and getattr(cfg, "use_alerts", False):
        from .alerts import load as load_alerts, merge_into
        out = merge_into(out, load_alerts(cfg))  # job-alert emails, only roles the other sources don't have
    if include_sweeps and getattr(cfg, "use_handshake", True):
        from .alerts import merge_into as _merge
        from .handshake import listings as hs_listings
        out = _merge(out, hs_listings(cfg))  # Handshake pages you looked at; direct board links win on duplicates
    return out


def candidates(cfg: Config, store: Store, rules_text: str, listings: list[dict]) -> tuple[list[Candidate], dict]:
    now = time.time()
    applied = store.applied()
    applied_urls = {norm_url(a["url"]) for a in applied if a.get("url")}
    applied_keys = {(a.get("company", "").lower(), a.get("role", "").lower()) for a in applied}
    queue = store.queue()
    queued = {r["id"] for r in queue}
    # The same links compared as links too: an id stored by an older version can differ from today's job_id(url).
    merged = store.merged_urls()  # the second link of a posting that is, or was, on the list
    seen_urls = {norm_url(r["url"]) for r in queue if r.get("url")} | store.skipped_urls() | {norm_url(u) for u in merged}
    # And by the site's own posting number: another source may give the same posting another link and title.
    seen_postings = {posting_key(r.get("url", "")) for r in queue + applied} | store.skipped_postings()
    seen_postings |= {posting_key(u) for u in merged}
    seen_postings.discard("")
    role_key = lambda c, t: (company_key(c), norm_title(t))
    queued_roles = {role_key(r["company"], r["role"]) for r in queue}
    applied_roles = {role_key(a.get("company", ""), a.get("role", "")) for a in applied}
    skipped = store.skipped_ids()
    rules = parse_rules(rules_text)
    stats = {"listings": len(listings), "active": 0, "fit": 0}
    seen, out = set(), []
    # A role listed in several lists: keep the copy with a direct link (short links hide the ATS and need a redirect).
    direct_roles = {role_key(x.get("company_name", ""), x.get("title", "")) for x in listings
                    if x.get("active") and x.get("url") and not SHORTENER.search(x["url"])}
    for x in listings:
        if not x.get("active") or not x.get("is_visible", True):
            continue
        stats["active"] += 1
        title, company, url = x.get("title", ""), x.get("company_name", ""), x.get("url", "")
        if x.get("category") and x["category"] not in CATEGORIES:
            continue
        if SHORTENER.search(url or "") and role_key(company, title) in direct_roles:
            continue
        if not url or not TITLE_OK.search(title) or not TITLE_ROLE.search(title) or TITLE_BAD.search(title):
            continue
        if not is_software(title, bool(x.get("category"))):
            continue
        degrees = set(x.get("degrees") or [])
        if degrees and "Bachelor's" not in degrees:
            continue  # PhD- or Master's-only
        posted = x.get("date_posted") or x.get("date_updated") or now
        if now - posted > cfg.max_age_days * 86400:
            continue
        loc_score, loc = _loc_score(x.get("locations") or [])
        if loc_score == 0:
            continue
        jid = job_id(url)
        if (jid in queued or jid in skipped or norm_url(url) in seen_urls or norm_url(url) in applied_urls
                or posting_key(url) in seen_postings or (company.lower(), title.lower()) in applied_keys
                or role_key(company, title) in queued_roles or role_key(company, title) in applied_roles):
            continue
        dedup = (company_key(company), norm_title(title), tuple(sorted(x.get("locations") or [])))
        if jid in seen or dedup in seen:
            continue
        seen.update({jid, dedup})
        flags = []
        score = loc_score + title_score(cfg, company, title)
        age_days = (now - posted) / 86400
        score += 1.5 if age_days < 2 else 1 if age_days < 7 else 0.5 if age_days < 14 else 0  # day-one applications do best
        spons = x.get("sponsorship", "")
        if "Citizenship" in spons:
            flags.append("US citizenship required")
        for note in store.rule_blocks(company, rules_text):
            if note.startswith(("BLOCKED", "CAP REACHED", "LIMIT REACHED")):
                flags.append("company cap reached")
                score -= 10
            else:
                flags.append(note.split(":")[0].lower())
        if x.get("_login"):
            score -= 1  # a LinkedIn/Handshake link with no saved description: you paste the posting at apply time
            flags.append("posting needs paste")
        if store.prior_applications(company):
            flags.append("applied to this company before")
        if re.search(r"greenhouse\.io|gh_jid=|ashbyhq\.com|lever\.co", url, re.I):
            score += 1  # no account needed: the agent can fill these end to end
            flags.append("no account needed")
        elif re.search(r"myworkdayjobs|oraclecloud|taleo|icims|successfactors|amazon\.jobs|google\.com/about/careers|"
                       r"careers\.microsoft|jobs\.apple|bytedance|tiktok", url, re.I):
            flags.append("needs an account")
        if any(f.startswith("blocked") or f == "company cap reached" for f in flags):
            stats["blocked"] = stats.get("blocked", 0) + 1
            continue
        out.append(Candidate(jid, company, title, loc, url,
                             datetime.fromtimestamp(posted).strftime("%Y-%m-%d"), round(score, 2), flags,
                             _base_hint(title), x.get("_source") or "Simplify new-grad list", float(posted)))
    out.sort(key=lambda c: (-c.score, c.posted), reverse=False)
    out.sort(key=lambda c: c.posted, reverse=True)
    out.sort(key=lambda c: -c.score)  # stable sorts: score first, newest first within a score
    # The same role is often listed more than once (one listing per location set): keep the best-scored one.
    # So is one posting under two links or titles.
    kept, roles, postings = [], set(), set()
    for c in out:
        k, p = role_key(c.company, c.role), posting_key(c.url)
        if k not in roles and p not in postings:
            roles.add(k)
            if p:
                postings.add(p)
            kept.append(c)
    out = kept
    stats["fit"] = len(out)
    with locked(store.dir):
        _mark_reposts(store, out, now)
    return out, stats


def _mark_reposts(store: Store, cands: list, now: float) -> None:
    """Ghost-job guard: remember when each role was first seen; a role still (or again) listed 45+ days later is
    probably a repost or an evergreen req, so it ranks lower."""
    p = store.dir / "seen_postings.json"
    try:
        seen = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    for c in cands:
        k = f"{company_key(c.company)}|{norm_title(c.role)}"
        first = seen.setdefault(k, now)
        age = (now - first) / 86400
        if age >= 45:
            c.score = round(c.score - 1.5, 2)
            c.flags.append(f"listed for {int(age)}+ days (repost or evergreen?)")
    if len(seen) > 20000:
        seen = dict(sorted(seen.items(), key=lambda kv: kv[1])[-15000:])
    write_atomic(p, json.dumps(seen))


BAY = re.compile(r"san francisco|bay area|oakland|berkeley|emeryville|palo alto|mountain view|menlo park|"
                 r"sunnyvale|san jose|santa clara|redwood city|san mateo|foster city|cupertino|fremont|south san", re.I)


def why_line(c: dict) -> str:
    """One plain line on why a job made the list, when the local model gave no reason. It is saved with the job and
    read days later, so it gives the posting's date, not its age."""
    if c.get("fit_reason"):
        return str(c["fit_reason"])
    parts = [{"SWE": "general SWE", "Data": "data engineering", "AI": "AI engineering"}.get(c.get("base_hint", ""),
                                                                                         c.get("base_hint", "")) + " role"]
    loc = c.get("location", "")
    parts.append("Bay Area" if BAY.search(loc) else ("remote" if re.search(r"remote", loc, re.I) else "California"))
    ts = c.get("posted_ts") or 0
    if ts:
        parts.append(f"posted {datetime.fromtimestamp(ts):%b %d}")
    good = [f for f in c.get("flags") or [] if re.search(r"new grad|priority|bachelor|2027", f, re.I)]
    if good:
        parts.append(good[0])
    parts.append(f"score {c.get('score')}")
    return ", ".join(p for p in parts if p)


def gate(c: dict, min_fit: float) -> str:
    """Why a candidate fails the fit gate ("" = passes)."""
    flags = " ".join(c.get("flags") or []).lower()
    m = re.search(r"\d+\+ yrs required|ms required|phd required|clearance", flags)
    if m:
        return m.group(0)
    if isinstance(c.get("fit"), (int, float)) and c["fit"] < min_fit:
        return f"local fit {c['fit']}/10 is under {min_fit}"
    return ""
