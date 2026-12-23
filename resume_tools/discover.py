"""Find job boards of hiring startups (no Claude).

Recently funded startups hire new grads, and most post on Ashby, Greenhouse, or Lever, which the sweep already
reads. Weekly, this reads the public YC company directory (yc-oss/api: companies marked as hiring), keeps active
companies in California with 10-2,000 people, guesses their board name from the company name and website, checks
whether that board exists, and adds the ones that do to jobs/ats_boards_learned.tsv. The next sweep reads them.
"""

from __future__ import annotations

import json
import re
import threading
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
STATE_VERSION = 2  # a state without it mixes real answers with bad nights in `tried`
NO_BOARD = ""  # all three sites answered: none has a board by this name
NO_ANSWER = None  # at least one site did not answer, and none of the others has the board
NOT_FOUND = (400, 404, 410)
GIVE_UP_AFTER = 20  # companies in a row that no site answered for


def _slugs(c: dict) -> list[str]:
    name = (c.get("name") or "").lower()
    host = urlparse(c.get("website") or "").netloc.lower().removeprefix("www.")
    base = host.split(".")[0] if host else ""
    cands = [c.get("slug") or "", re.sub(r"[^a-z0-9]", "", name), re.sub(r"[^a-z0-9]+", "-", name).strip("-"), base]
    return list(dict.fromkeys(s for s in cands if s and len(s) >= 2))


def _probe(cl: httpx.Client, slug: str) -> tuple[str | None, bool]:
    """Returns (the site that has the board, NO_BOARD or NO_ANSWER; whether any site answered at all)."""
    missed = heard = False
    for ats, url in (("ashby", f"https://api.ashbyhq.com/posting-api/job-board/{slug}"),
                     ("greenhouse", f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"),
                     ("lever", f"https://api.lever.co/v0/postings/{slug}?mode=json&limit=1")):
        try:
            r = cl.get(url)
        except httpx.HTTPError:
            missed = True
            continue
        if r.status_code == 200:
            try:
                d = r.json()
            except ValueError:
                d = None
            if (ats == "ashby" and isinstance(d, dict) and d.get("jobs") is not None) or \
                    (ats == "greenhouse" and isinstance(d, dict) and "jobs" in d) or \
                    (ats == "lever" and isinstance(d, list)):
                return ats, True
            heard = True
        elif r.status_code in NOT_FOUND:
            heard = True
        else:
            missed = True
        time.sleep(0.1)
    return (NO_ANSWER if missed else NO_BOARD), heard


def state_path(jobs_dir: Path) -> Path:
    return jobs_dir / "discover_state.json"


def _load_state(jobs_dir: Path) -> dict:
    """{"time": last run, "tried": company slugs not to ask again}. A missing, damaged or wrongly shaped file
    counts as empty, and so does the `tried` list of a state from before STATE_VERSION."""
    try:
        d = json.loads(state_path(jobs_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = None
    if not isinstance(d, dict):
        d = {}
    last, tried = d.get("time"), d.get("tried")
    if d.get("version") != STATE_VERSION or not isinstance(tried, list):
        tried = []
    return {"time": last if isinstance(last, (int, float)) else 0,
            "tried": [s for s in tried if isinstance(s, str)]}


def due(jobs_dir: Path, days: float = 7) -> bool:
    return time.time() - _load_state(jobs_dir)["time"] > days * 86400


def run(jobs_dir: Path, known: set[tuple[str, str]], limit: int = 250, log=print) -> list[tuple[str, str, str]]:
    """Returns (ats, slug, name) for newly found boards (also appended to ats_boards_learned.tsv)."""
    with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": "resume-agent"}) as cl:
        try:
            cos = cl.get(YC_HIRING).json()
        except (httpx.HTTPError, ValueError) as e:
            log(f"(Startup discovery: couldn't read the YC directory: {e})")
            return []
        tried = _load_state(jobs_dir)["tried"]
        tried_set = set(tried)
        keep = [c for c in cos if c.get("isHiring") and (c.get("status") or "Active") == "Active"
                and 10 <= (c.get("team_size") or 0) <= 2000 and CA.search(c.get("all_locations") or "")
                and c.get("slug") not in tried_set]
        keep.sort(key=lambda c: (not c.get("top_company"), -(c.get("launched_at") or 0)))
        keep = keep[:limit]
        known_slugs = {s for _, s in known}
        lock = threading.Lock()
        silent = 0  # companies in a row that no site answered for
        give_up = threading.Event()

        def one(c):
            """(settled: don't ask again, new board or None)."""
            nonlocal silent
            slugs = _slugs(c)
            if known_slugs.intersection(slugs):
                return True, None
            if give_up.is_set():
                return False, None
            missed = heard = False
            board = None
            for s in slugs:
                ats, answered = _probe(cl, s)
                heard = heard or answered
                if ats:
                    board = (ats, s, c.get("name") or s)
                    break
                missed = missed or ats == NO_ANSWER
            with lock:
                silent = 0 if heard or not slugs else silent + 1
                if silent >= GIVE_UP_AFTER:
                    give_up.set()
            return bool(board) or not missed, board

        with ThreadPoolExecutor(8) as ex:
            results = list(ex.map(one, keep))
    found = [board for _, board in results if board]
    if found:
        with open(jobs_dir / "ats_boards_learned.tsv", "a", encoding="utf-8") as f:
            f.write("".join(f"{a}\t{s}\t{n}\n" for a, s, n in found))
    settled = [c.get("slug") for c, (done, _) in zip(keep, results) if done]
    unanswered = len(keep) - len(settled)
    # Companies with a known board were never asked about, so they say nothing about the connection.
    asked = sum(1 for c in keep if not known_slugs.intersection(_slugs(c)))
    bad_run = (asked - unanswered) * 2 < asked
    # A bad run is saved as 6 days old, so it is due again in about a day (not at every hourly check).
    write_atomic(state_path(jobs_dir), json.dumps({"version": STATE_VERSION,
                                                "time": time.time() - (6 * 86400 if bad_run else 0),
                                                "tried": tried + settled}))
    retry = f" {unanswered} did not answer and will be tried again." if unanswered else ""
    log(f"Startup discovery: checked {len(keep)} hiring YC companies in California; "
        f"added {len(found)} job board(s).{retry}")
    return found
