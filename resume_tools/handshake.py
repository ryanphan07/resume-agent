"""Handshake as a job source, from the pages Ryan opens himself (no Claude, no scraping).

Handshake has no public job feed, its alert emails go to the Berkeley address (which the Sheet's inbox check can't
read), and crawling a logged-in account is against its terms. So the userscript (autofill.user.js, the same one
that fills forms) reads Handshake pages only while Ryan is looking at them:

- a search results page: every job card on it (company, title, pay and type, location, age);
- a job (the right-hand pane or /jobs/<id>): the full description (it clicks the page's own "More" to expand it),
  "At a glance" facts, and the "Alumni at this employer" names Handshake shows.

The userscript keeps what it read in Tampermonkey storage and hands it to the agent the next time the agent's local
server is running (kitpilot, `handshake`, or `autofill serve`). ingest() saves:

- jobs/handshake_listings.json: listings in the GitHub-list format, so findjobs scores and filters them like any
  other source (no login penalty once the description is saved);
- jobs/handshake_postings/<id>.md: the description, used as the posting (no paste at apply time);
- jobs/handshake_alumni.json: Berkeley alumni at each employer, shown by kitpilot and used by referral drafts.

Nothing is ever posted, saved, applied to, or messaged on Handshake.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .data import Config, company_key
from .store import locks_jobs, write_atomic

BASE = "https://app.joinhandshake.com"
JOB_URL = re.compile(r"joinhandshake\.com/(?:stu/)?(?:jobs|job-search)/(\d+)", re.I)
KEEP_DAYS = 45

# Searches the `handshake` command opens (full-time jobs, newest first). Edit freely.
SEARCHES = [
    f"{BASE}/job-search?jobType=9&sort=posted_date_desc&per_page=50&query=software%20engineer",
    f"{BASE}/job-search?jobType=9&sort=posted_date_desc&per_page=50&query=data%20engineer",
    f"{BASE}/job-search?jobType=9&sort=posted_date_desc&per_page=50&query=machine%20learning%20engineer",
]


def job_id(url: str) -> str:
    m = JOB_URL.search(url or "")
    return m.group(1) if m else ""


def canonical(jid: str) -> str:
    return f"{BASE}/jobs/{jid}"


def _paths(cfg: Config) -> tuple[Path, Path, Path]:
    d = cfg.jobs_dir / "handshake_postings"
    d.mkdir(parents=True, exist_ok=True)
    return cfg.jobs_dir / "handshake_listings.json", d, cfg.jobs_dir / "handshake_alumni.json"


def _load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


AGE = re.compile(r"(\d+)\s*(h|hr|hour|d|day|wk|w|week|mo|month|y|yr|year)s?\b", re.I)
UNIT = {"h": 3600, "hr": 3600, "hour": 3600, "d": 86400, "day": 86400, "w": 7 * 86400, "wk": 7 * 86400,
        "week": 7 * 86400, "mo": 30 * 86400, "month": 30 * 86400, "y": 365 * 86400, "yr": 365 * 86400,
        "year": 365 * 86400}


def posted_ts(text: str, now: float | None = None) -> float:
    """'New', 'Posted 2 days ago', '3wk ago', '4mo ago' -> a timestamp ('New' and unknown count as now)."""
    now = now or time.time()
    m = AGE.search(text or "")
    if not m:
        return now
    return now - int(m.group(1)) * UNIT[m.group(2).lower()]


def _location(item: dict) -> list[str]:
    loc = str(item.get("location") or "").strip()
    loc = re.sub(r"^(Onsite|Hybrid|Remote)\s*,\s*based in\s*", "", loc, flags=re.I)
    loc = re.sub(r"\s*\+\s*\d+\s*$", "", loc)  # 'San Francisco, CA + 1': the first location is enough to filter on
    return [loc] if loc else []


@locks_jobs
def ingest(cfg: Config, items: list[dict]) -> dict:
    """Save cards and job pages sent by the userscript. Returns counts."""
    lp, pdir, ap = _paths(cfg)
    listings = {x["_hs_id"]: x for x in _load(lp, []) if x.get("_hs_id")}
    alumni = _load(ap, {})
    now = time.time()
    new = described = 0
    for it in items[:500]:
        jid = str(it.get("id") or job_id(it.get("url", "")))
        title, company = str(it.get("title", "")).strip()[:160], str(it.get("company", "")).strip()[:100]
        if not jid.isdigit() or not title or not company:
            continue
        old = listings.get(jid, {})
        desc = str(it.get("description") or "").strip()
        if len(desc) >= 300:
            head = [f"# {title}", f"Company: {company}", f"Source: {canonical(jid)} (Handshake)"]
            for k in ("location", "pay", "type", "posted", "deadline", "workauth", "industry"):
                if it.get(k):
                    head.append(f"{k.title()}: {it[k]}")
            write_atomic(pdir / f"{jid}.md", "\n".join(head) + "\n\n" + desc[:20000] + "\n")
            described += 1
        has_desc = (pdir / f"{jid}.md").exists()
        ts = old.get("date_posted") or posted_ts(str(it.get("posted") or it.get("age") or ""), now)
        listings[jid] = {
            "title": title, "company_name": company, "url": canonical(jid), "active": True, "is_visible": True,
            "locations": _location(it) or old.get("locations") or ["California"], "date_posted": ts,
            "_source": "Handshake", "_hs_id": jid, "_login": not has_desc, "_seen": now,
            "_hs_type": it.get("type") or old.get("_hs_type", ""), "_hs_pay": it.get("pay") or old.get("_hs_pay", ""),
        }
        new += not old
        people = [p for p in (it.get("alumni") or []) if isinstance(p, dict) and p.get("name")]
        if people:
            key = company_key(company)
            have = {p["name"] for p in alumni.get(key, {}).get("people", [])}
            merged = alumni.get(key, {}).get("people", []) + [
                {"name": str(p["name"])[:80], "title": str(p.get("title", ""))[:120]} for p in people
                if p["name"] not in have]
            alumni[key] = {"company": company, "people": merged[:30], "job": canonical(jid), "seen": now}
    cutoff = now - KEEP_DAYS * 86400
    keep = [x for x in listings.values() if (x.get("date_posted") or 0) > cutoff or (x.get("_seen") or 0) > now - 7 * 86400]
    write_atomic(lp, json.dumps(keep))
    write_atomic(ap, json.dumps(alumni, indent=1))
    return {"new": new, "described": described, "total": len(keep)}


def listings(cfg: Config) -> list[dict]:
    """Handshake listings for findjobs. Internships and part-time roles are left out (new-grad full-time search)."""
    lp, pdir, _ = _paths(cfg)
    out = []
    for x in _load(lp, []):
        if re.search(r"internship|part-time|on campus|volunteer", str(x.get("_hs_type", "")), re.I):
            continue
        x = dict(x)
        x["_login"] = not (pdir / f"{x.get('_hs_id')}.md").exists()
        out.append(x)
    return out


def posting_for(cfg: Config, url: str) -> str:
    """The saved description for a Handshake job URL ('' if none)."""
    jid = job_id(url)
    if not jid:
        return ""
    p = _paths(cfg)[1] / f"{jid}.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def alumni_at(cfg: Config, company: str) -> list[dict]:
    from .data import same_company
    for key, v in _load(_paths(cfg)[2], {}).items():
        if same_company(v.get("company", key), company):
            return v.get("people", [])
    return []


def stats(cfg: Config) -> dict:
    lp, pdir, ap = _paths(cfg)
    rows = _load(lp, [])
    return {"listings": len(rows), "described": len(list(pdir.glob("*.md"))), "companies_with_alumni": len(_load(ap, {}))}
