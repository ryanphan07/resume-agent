"""Who to write to: the people side of the job search, without Claude and without any contact to start from.

Referred applicants get an interview about 40% of the time, online applicants about 3% (Ashby, 38 million
applications, 2021 to 2024). So the Apply board names a few companies a day where one message is worth more than one
more form. Three parts:

- plan(): today's companies, from the job list and the newest applications, each with a search link and a short note.
- hn_refresh() and hn_rows(): "Ask HN: Who is hiring?", the monthly Hacker News thread where founders and engineers
  post their own openings, read over its public API and filtered for a new grad in California or remote.
- fair(): a career fair's employer list, sorted by what this job search already knows about each employer.

Nothing here sends a message or reads LinkedIn: the links open a search in Ryan's browser, and he writes.
"""

from __future__ import annotations

import html
import json
import re
import time
from datetime import date
from pathlib import Path

import httpx

from .data import same_company
from .screen import scan
from .store import write_atomic
from .sweep import ABROAD, BAD, SOFT

PER_DAY = 3
APPLIED_WITHIN = 14  # days after applying in which a person inside can still move the application
HN = "https://hn.algolia.com/api/v1"
HN_EVERY = 20 * 3600
NOTE_LIMIT = 300  # LinkedIn's limit for the note of a connection request

GRAD = re.compile(r"new[- ]?grad|recent grad|entry[- ]level|early[- ]career|junior|all levels|any level|university grad", re.I)
SENIOR = re.compile(r"\b(senior|sr\.?|staff|principal|lead|head of|director|manager|cto|vp)\b", re.I)
CALIFORNIA = re.compile(r"[Cc]alifornia|(?<!Toronto, )(?<!Vancouver, )(?<!Montreal, )\bCA\b|San Francisco|SAN FRANCISCO|\bSF\b|Bay Area|Palo Alto|Mountain View|Menlo Park|Sunnyvale|San Jose|"
                        r"Redwood City|Oakland|Berkeley|San Mateo|Santa Clara|Los Angeles|Santa Monica|San Diego|Irvine|El Segundo")
EMAIL = re.compile(r"([A-Za-z0-9._%+-]+)\s*(?:@|[\[({]\s*(?:at|@)\s*[\])}])\s*"
                   r"([A-Za-z0-9-]+(?:(?:\.|\s*[\[({]\s*(?:dot|\.)\s*[\])}]\s*)[A-Za-z0-9-]+)+)", re.I)
NOT_FOR_HIM = re.compile(r"seeking (work|freelancer)|\bcontract\b|part.?time|freelance|fractional|co-?founder|commission|"
                         r"\b([3-9]|1\d)\s*\+?\s*(yoe|years)|not remote", re.I)
JOB = re.compile(r"engineer|developer|scientist|\bswe\b|\bsre\b|administrator", re.I)
UNITED_STATES = re.compile(r"\b(US|USA|U\.S\.|United States|North America|worldwide|anywhere|global)\b", re.I)


# ---------------- who to write to today
def note(role: str, company: str, applied: bool, name: str) -> str:
    """A first message that asks for a conversation, not a referral: strangers answer those more often. {first} stays
    for the page to fill in. Always short enough for a connection request."""
    text = "Hi {first}, I'm a CS student at UC Berkeley, graduating in May 2027. I " + ("just applied" if applied else "am applying") + \
           " for the {role} role at " + company + ". Could I ask you one or two quick questions about your team? Thank you" + \
           (f", {name}" if name else "")
    room = NOTE_LIMIT - len(text.replace("{role}", "").replace("{first}", "")) - 14  # 14: a long first name
    role = role if len(role) <= room else role[:max(room, 0)].rsplit(" ", 1)[0].rstrip(" ,-(")
    return text.replace("{role} role", f"{role} role" if role else "open")


def plan(rows: list[dict], apps: list[dict], contacts: list[dict], name: str = "", per_day: int = PER_DAY) -> dict:
    """Today's companies, best first. rows and apps are the board's (Board.rows, Board.applications).

    A company where someone was already asked, or answered, stays away: chasing it is a follow-up, not a new contact."""
    today = date.today().isoformat()
    done = [c for c in contacts if c.get("last_contact") == today]
    busy = [c["company"] for c in contacts if (c.get("status") or "new") != "new"]
    picks: list[dict] = []
    seen: list[str] = []

    def add(r: dict, applied: bool, points: float, why: list[str]) -> None:
        if any(same_company(r["company"], x) for x in seen):
            return
        seen.append(r["company"])
        if any(same_company(r["company"], x) for x in busy):
            return
        known = [c for c in contacts if same_company(c.get("company", ""), r["company"])]
        if known:
            points, why = points + 8, [f"you know {known[0]['name']}"] + why
        picks.append({"id": r["id"], "company": r["company"], "role": r["role"], "applied": applied, "why": ", ".join(why),
                      "points": points, "note": note(r["role"], r["company"], applied, name),
                      "known": [{k: c.get(k, "") for k in ("n", "name", "role", "how", "link")} for c in known[:3]]})

    for a in apps:
        if a["status"] == "Applied" and a["age"] is not None and 0 <= a["age"] <= APPLIED_WITHIN:
            add(a, True, 14 - a["age"] / 2, ["you applied " + ("today" if not a["age"] else f"{a['age']} day{'s' if a['age'] > 1 else ''} ago")])
    for r in rows:
        if r["named"] and not r["rule"] and not r["before"]:
            why = (["top choice"] if r["top"] else []) + (["Berkeley alumni work there"] if r["alumni"] else []) + ["on your list"]
            add(r, False, r["score"] + 3 * r["top"] + 4 * r["alumni"], why)
    picks.sort(key=lambda p: -p["points"])
    return {"goal": per_day, "done": len(done), "today": picks[:max(per_day - len(done), 0)], "more": picks[max(per_day - len(done), 0):][:12]}


# ---------------- Hacker News: Who is hiring?
def _plain(text: str) -> str:
    text = re.sub(r"<a [^>]*href=\"([^\"]+)\"[^>]*>.*?</a>", r" \1 ", text or "", flags=re.S)
    text = re.sub(r"<p>|<br\s*/?>", "\n", text)
    return html.unescape(re.sub(r"<[^>]+>", "", text)).replace("\u00a0", " ").strip()


def _email(text: str) -> str:
    for m in EMAIL.finditer(text):
        host = re.sub(r"\s*[\[({]\s*(?:dot|\.)\s*[\])}]\s*", ".", m.group(2), flags=re.I)
        host = re.match(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,10}", host)
        if host:
            return f"{m.group(1)}@{host.group(0)}".lower()
    return ""


def hn_read(comment: dict) -> dict | None:
    """One post of the thread as a row, or None when it is no job Ryan could take."""
    text = _plain(comment.get("text") or "")
    head, _, body = text.partition("\n")
    head = re.sub(r"\s+", " ", head).strip()
    if "|" not in head[:400] or not SOFT.search(head + " " + body[:600]):
        return None
    if NOT_FOR_HIM.search(head) or re.search(r"\bintern", head, re.I) and not re.search(r"full.?time", head, re.I):
        return None
    grad = bool(GRAD.search(text))
    remote = bool(re.search(r"remote", head, re.I))
    cal = bool(CALIFORNIA.search(head if remote or CALIFORNIA.search(head) else head + " " + body[:300]))
    if not cal and (not remote or (ABROAD.search(head) or re.search(r"\bEU\b|German|\bUK\b", head)) and not UNITED_STATES.search(head)):
        return None
    parts = [p.strip() for p in head.split("|")]
    jobs = [p for p in parts[1:] if JOB.search(p) or SENIOR.search(p)]
    if not grad and jobs and all(SENIOR.search(j) or BAD.search(j) for j in jobs):
        return None
    if scan(text, head).hard:
        return None
    company = re.sub(r"\s*\(?\s*https?://\S+\s*\)?|\s*\([^)]*\)", "", parts[0]).strip(" -:,")
    links = [u.rstrip(".,)") for u in re.findall(r"https?://[^\s<>\"]+", text)]
    if not 2 <= len(company) <= 40 or JOB.search(company):  # no name in front: nobody to write to
        return None
    return {"id": str(comment["id"]), "company": company, "head": head[:260], "text": body.strip()[:900], "grad": grad, "ca": cal,
            "email": _email(text), "link": next((u for u in links if re.search(r"job|career|ashby|greenhouse|lever|workable", u, re.I)), links[0] if links else ""),
            "url": f"https://news.ycombinator.com/item?id={comment['id']}", "by": comment.get("author") or ""}


def hn_path(jobs_dir: Path) -> Path:
    return jobs_dir / "whoishiring.json"


def hn_load(jobs_dir: Path) -> dict:
    try:
        d = json.loads(hn_path(jobs_dir).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def hn_refresh(jobs_dir: Path, force: bool = False, get=None) -> dict:
    """The newest thread, read again when the last look is most of a day old. Two requests; the whole thread is 0.5 MB."""
    have = hn_load(jobs_dir)
    if not force and time.time() - have.get("read", 0) < HN_EVERY:
        return have
    get = get or (lambda url: httpx.get(url, timeout=30, follow_redirects=True).raise_for_status().json())
    hits = get(f"{HN}/search_by_date?tags=story,author_whoishiring&hitsPerPage=9")["hits"]
    thread = next(h for h in hits if "who is hiring" in h["title"].lower())
    posts = get(f"{HN}/items/{thread['objectID']}").get("children") or []
    rows = [r for c in posts if c.get("text") and (r := hn_read(c))]
    rows.sort(key=lambda r: (-r["grad"], -r["ca"], not r["email"]))
    d = {"read": time.time(), "title": thread["title"].replace("Ask HN: ", ""), "of": len(posts), "rows": rows}
    write_atomic(hn_path(jobs_dir), json.dumps(d, ensure_ascii=False, indent=1))
    return d


# ---------------- career fairs
def employers(text: str) -> list[str]:
    """Company names out of a pasted list: one per line, or separated by commas, bullets and numbers taken off."""
    lines = [x for x in (text or "").splitlines() if x.strip()]
    if len(lines) == 1:
        lines = re.split(r"[,;]", lines[0])
    out: dict[str, str] = {}
    for x in lines:
        x = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", x.split("\t")[0]).strip(" ,;")
        if 2 <= len(x) <= 80 and re.search(r"[A-Za-z]", x):
            out.setdefault(x.lower(), x)
    return list(out.values())[:400]


def fair(names: list[str], rows: list[dict], apps: list[dict], contacts: list[dict]) -> list[dict]:
    """The employers in the order to visit them: jobs on the list first, then applications a talk could still help."""
    def group(items: list[dict]) -> dict[str, list[dict]]:
        d: dict[str, list[dict]] = {}
        for i in items:
            d.setdefault(i.get("company", ""), []).append(i)
        return d
    groups = [group(x) for x in (rows, apps, contacts)]
    out = []
    for name in names:
        mine, sent, people = ([i for co, items in g.items() if same_company(co, name) for i in items] for g in groups)
        alive = [a for a in sent if a["status"].lower() not in ("rejected", "withdrawn")]
        why = []
        if mine:
            why.append(f"{len(mine)} job{'s' if len(mine) > 1 else ''} on your list: {mine[0]['role']}")
        if sent:
            why.append(f"applied, {sent[0]['status'].lower()}")
        if people:
            why.append(f"you know {people[0]['name']}")
        top = any(r["top"] for r in mine)
        out.append({"company": name, "why": ". ".join(why), "top": top, "id": mine[0]["id"] if mine else sent[0]["id"] if sent else "",
                    "points": 4 * bool(mine) + 3 * top + 2 * bool(alive) + bool(people) + min(max((r["score"] for r in mine), default=0), 30) / 40})
    return sorted(out, key=lambda x: (-x["points"], x["company"].lower()))
