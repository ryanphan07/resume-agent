"""Fresh postings from top-choice companies jump the line.

Big-tech new-grad roles open on a calendar and close once the class is full, so a day-one application to one of
them is worth more than anything else in the queue. After each sweep (night job and the 4-hourly priority check),
any posting no older than `priority_days` from a company in custom_companies / preferred_companies goes to the top
of the job list, flagged "priority", and kitpilot announces it when it starts. No Claude.
"""

from __future__ import annotations

import time
from datetime import datetime

from .data import Config, company_key
from .store import locked

HARD = ("yrs required", "ms required", "phd required", "clearance", "company cap reached")


def top_companies(cfg: Config) -> set[str]:
    return {company_key(c) for c in (cfg.custom_companies + cfg.preferred_companies) if c}


def notice_path(cfg: Config):
    return cfg.jobs_dir / "priority_new.md"


def add_priority(cfg: Config, store, rules_text: str, listings: list[dict], log=print) -> list[dict]:
    """Queue fresh top-choice postings at the top. Returns the rows added."""
    from .fetch import resolve_url
    from .findjobs import candidates
    tops = top_companies(cfg)
    if not tops or not cfg.priority_days:
        return []
    cands, _ = candidates(cfg, store, rules_text, listings)
    cutoff = time.time() - cfg.priority_days * 86400
    added, per_co = [], {}
    for c in cands:
        if company_key(c.company) not in tops:
            continue
        try:
            posted = datetime.strptime(c.posted, "%Y-%m-%d").timestamp()
        except ValueError:
            continue
        flags = "; ".join(c.flags).lower()
        if posted < cutoff or any(h in flags for h in HARD):
            continue
        k = company_key(c.company)
        if per_co.get(k, 0) >= 3:
            continue
        row = {"id": c.id, "score": str(c.score), "company": c.company, "role": c.role, "location": c.location,
               "url": resolve_url(c.url), "base_hint": c.base_hint, "source": c.source, "date_posted": c.posted,
               "flags": "; ".join(["priority", "custom", *c.flags]),
               "reason": f"new posting from a top-choice company ({c.posted})"}
        if store.add_to_queue(row, top=True):
            per_co[k] = per_co.get(k, 0) + 1
            added.append(row)
            log(f"   PRIORITY: {c.company} | {c.role} (posted {c.posted}) moved to the front of the job list")
    if added:
        with locked(cfg.jobs_dir), open(notice_path(cfg), "a", encoding="utf-8") as f:
            for r in added:
                f.write(f"   - {r['company']} | {r['role']} (posted {r['date_posted']}): {r['url']}\n")
        store.log("priority_added", count=len(added), companies=sorted({r["company"] for r in added}))
    return added


def show(cfg: Config, out=print) -> None:
    p = notice_path(cfg)
    text = ""
    with locked(cfg.jobs_dir):  # a line added by another run is shown now or stays for next time
        if p.exists():
            text = p.read_text(encoding="utf-8").rstrip()
            if text:
                p.unlink()
    if text:
        out("New postings from your top-choice companies (now at the front of the job list; apply early):\n" + text)
