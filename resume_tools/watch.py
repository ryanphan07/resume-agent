"""Watched companies: say when one of them posts a job he could get, and never put it on the apply list.

For companies he wants to hear about and may be holding back (a "block" line in company_rules.md, while he waits
for a referral). The hourly check runs this. No Claude.
"""

from __future__ import annotations

import html
import json
import re
from datetime import datetime

import httpx

from .data import Config, same_company
from .store import job_id, locked, posting_key, write_atomic

NEW_GRAD = re.compile(r"new grad|new college|university grad|early career|entry.level|campus|\b202[67]\b", re.I)
TECH = re.compile(r"software|developer|engineer|machine learning|\bml\b|\bai\b|data|research scientist", re.I)
NOT_FOR_HIM = re.compile(r"senior|\bsr\b|\bsr\.|staff|principal|\blead\b|manager|director|head of|\bII\b|\bIII\b|\bIV\b|"
                        r"\bintern(?:ship)?s?\b|sales|hardware|mechanical|electrical|technician|ph\.?d|postdoc|\(master|"
                        r"\basic\b|verification|\bdft\b|silicon|circuit|optical|low power|cell model|physical design|\brtl\b", re.I)
ADVANCED = re.compile(r"((pursuing|completed|have|hold)[^.\n]{0,60}|^\W*(an? )?(advanced degree.{0,20})?)"  # or a line that opens with it
                      r"(\bmaster|\bM\.?S\b|\bph\.?d)", re.I | re.M)
BACHELORS = re.compile(r"bachelor|\bB\.?[SA]\b", re.I)
# The page itself answered 404. Not just "404" anywhere: a link or a character count can hold those digits.
GONE = re.compile(r"'404\b|\b404 not found\b", re.I)


def advanced_degree_only(text: str) -> bool:
    return bool(ADVANCED.search(text)) and not BACHELORS.search(text)


PER_RUN = 25  # postings read in one hour; the rest wait for the next


def google_early(client: httpx.Client) -> list[tuple[str, str]]:
    """(title, link) of every early-career opening Google lists in California, whatever its title says."""
    found = []
    for page in range(1, 6):
        text = client.get("https://www.google.com/about/careers/applications/jobs/results/",
                          params={"target_level": "EARLY", "location": "California, USA", "sort_by": "date",
                                  "page": page}).raise_for_status().text
        rows = []
        for chunk in re.split(r'<li class="lLd3Je"', text)[1:]:
            jid = re.search(r"ssk='\d+:(\d+)'", chunk)
            title = re.search(r'<h3 class="QJPWVe">([^<]+)</h3>', chunk)
            if jid and title:
                rows.append((html.unescape(title.group(1)),
                             f"https://www.google.com/about/careers/applications/jobs/results/{jid.group(1)}"))
        found += rows
        if len(rows) < 20:
            break
    return found


def openings(cfg: Config, listings: list[dict], log=print) -> list[tuple[str, str, str]]:
    """(company, title, link) of what the watched companies have now that a new grad could take, by title."""
    from .findjobs import _loc_score
    rows = []
    for x in listings:
        company = next((w for w in cfg.watch_companies if same_company(x.get("company_name", ""), w)), None)
        title = x.get("title", "")
        degrees = set(x.get("degrees") or [])
        if (company and x.get("active") and x.get("is_visible", True) and x.get("url") and NEW_GRAD.search(title)
                and (not degrees or "Bachelor's" in degrees) and _loc_score(x.get("locations") or [])[0]):
            rows.append((company, title, x["url"]))
    google = next((w for w in cfg.watch_companies if same_company("Google", w)), None)
    if google:
        try:
            with httpx.Client(timeout=25, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as c:
                rows += [(google, t, u) for t, u in google_early(c)]
        except httpx.HTTPError as e:
            log(f"(Google's early-career page skipped: {type(e).__name__})")
    return [(c, t, u) for c, t, u in rows if TECH.search(t) and not NOT_FOR_HIM.search(t)]


def _seen(path) -> set[str]:
    try:
        return set(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def check(cfg: Config, listings: list[dict], log=print) -> list[str]:
    """Report the openings not reported before: jobs/watch.md, and one phone alert. Returns the new lines."""
    if not cfg.watch_companies:
        return []
    from .fetch import FetchError, check_open, fetch_posting, resolve_url
    from .screen import scan
    seen_p = cfg.jobs_dir / "watch_seen.json"
    seen = _seen(seen_p)
    new, read = [], 0
    for company, title, url in openings(cfg, listings, log):
        first = job_id(url)
        if first in seen or read >= PER_RUN:
            continue
        read += 1
        seen.add(first)
        url = resolve_url(url)  # a short link and the direct one are the same posting
        key = posting_key(url) or job_id(url)
        if key != first and key in seen:
            continue
        seen.add(key)
        if check_open(url)[0] == "closed":  # job lists keep links to postings that are gone
            continue
        try:
            text = fetch_posting(url).text
        except (FetchError, httpx.HTTPError, ValueError) as e:
            if not GONE.search(str(e)):
                new.append((company, title, url, " (couldn't read it: check the requirements)", {first, key}))
            continue
        if not scan(text, title).hard and not advanced_degree_only(text):
            new.append((company, title, url, "", {first, key}))
    with locked(cfg.jobs_dir):  # not held while reading postings: another run may have reported some meanwhile
        reported = _seen(seen_p)
        new = [x for x in new if not x[4] & reported]
        write_atomic(seen_p, json.dumps(sorted(seen | reported)))
        lines = [f"- {datetime.now():%Y-%m-%d} | {c} | {t}{n}: {u}" for c, t, u, n, _ in new]
        if lines:
            with open(cfg.jobs_dir / "watch.md", "a", encoding="utf-8") as f:
                f.write("".join(line + "\n" for line in lines))
    if not new:
        return []
    from . import notify
    notify.push(cfg, f"{len(new)} opening(s) at companies you watch", "\n".join(f"{c}: {t}" for c, t, *_ in new[:8]),
                url=new[0][2], priority="high", tags="eyes")
    return lines
