"""Find job boards of hiring startups (no Claude).

Recently funded startups hire new grads, and most post on Ashby, Greenhouse, or Lever, which the sweep already
reads. Weekly, this reads the public YC company directory (yc-oss/api: companies marked as hiring), keeps active
companies in California with 10-2,000 people, guesses their board name from the company name and website, checks
whether that board exists, and adds the ones that do to jobs/ats_boards_learned.tsv. The next sweep reads them.
"""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .store import write_atomic

YC_HIRING = "https://yc-oss.github.io/api/companies/hiring.json"
CA = re.compile(r"san francisco|bay area|palo alto|mountain view|menlo park|redwood city|san mateo|oakland|berkeley|"
                r"san jose|sunnyvale|santa clara|cupertino|los angeles|santa monica|san diego|irvine|california|, ca\b",
                re.I)


def _slugs(c: dict) -> list[str]:
    name = (c.get("name") or "").lower()
    host = urlparse(c.get("website") or "").netloc.lower().removeprefix("www.")
    base = host.split(".")[0] if host else ""
    cands = [c.get("slug") or "", re.sub(r"[^a-z0-9]", "", name), re.sub(r"[^a-z0-9]+", "-", name).strip("-"), base]
    return list(dict.fromkeys(s for s in cands if s and len(s) >= 2))


def _probe(cl: httpx.Client, slug: str) -> str | None:
    for ats, url in (("ashby", f"https://api.ashbyhq.com/posting-api/job-board/{slug}"),
                     ("greenhouse", f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"),
                     ("lever", f"https://api.lever.co/v0/postings/{slug}?mode=json&limit=1")):
        try:
            r = cl.get(url)
        except httpx.HTTPError:
            continue
        if r.status_code == 200:
            try:
                d = r.json()
            except ValueError:
                continue
            if (ats == "ashby" and d.get("jobs") is not None) or (ats == "greenhouse" and "jobs" in d) or \
                    (ats == "lever" and isinstance(d, list)):
                return ats
        time.sleep(0.1)
    return None


def state_path(jobs_dir: Path) -> Path:
    return jobs_dir / "discover_state.json"


def due(jobs_dir: Path, days: float = 7) -> bool:
    try:
        last = json.loads(state_path(jobs_dir).read_text(encoding="utf-8")).get("time", 0)
    except (OSError, json.JSONDecodeError):
        last = 0
    return time.time() - last > days * 86400


def run(jobs_dir: Path, known: set[tuple[str, str]], limit: int = 250, log=print) -> list[tuple[str, str, str]]:
    """Returns (ats, slug, name) for newly found boards (also appended to ats_boards_learned.tsv)."""
    with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": "resume-agent"}) as cl:
        try:
            cos = cl.get(YC_HIRING).json()
        except (httpx.HTTPError, ValueError) as e:
            log(f"(Startup discovery: couldn't read the YC directory: {e})")
            return []
        tried = json.loads(state_path(jobs_dir).read_text(encoding="utf-8")).get("tried", []) \
            if state_path(jobs_dir).exists() else []
        tried_set = set(tried)
        keep = [c for c in cos if c.get("isHiring") and (c.get("status") or "Active") == "Active"
                and 10 <= (c.get("team_size") or 0) <= 2000 and CA.search(c.get("all_locations") or "")
                and c.get("slug") not in tried_set]
        keep.sort(key=lambda c: (not c.get("top_company"), -(c.get("launched_at") or 0)))
        keep = keep[:limit]
        known_slugs = {s for _, s in known}
        found = []

        def one(c):
            for s in _slugs(c):
                if s in known_slugs:
                    return None
                ats = _probe(cl, s)
                if ats:
                    return (ats, s, c.get("name") or s)
            return None

        with ThreadPoolExecutor(8) as ex:
            for r in ex.map(one, keep):
                if r:
                    found.append(r)
    if found:
        with open(jobs_dir / "ats_boards_learned.tsv", "a", encoding="utf-8") as f:
            f.write("".join(f"{a}\t{s}\t{n}\n" for a, s, n in found))
    write_atomic(state_path(jobs_dir), json.dumps({"time": time.time(),
                                                "tried": tried + [c.get("slug") for c in keep]}))
    log(f"Startup discovery: checked {len(keep)} hiring YC companies in California; added {len(found)} job board(s).")
    return found
