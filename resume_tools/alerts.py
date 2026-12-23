"""Job-alert emails as a job source (no Claude).

The Sheet's daily inbox check (Apps Script, read-only Gmail) copies job links from LinkedIn, Handshake, Berkeley
career-list, and similar alert emails into its 'Job Alerts' tab. pull() turns those rows into listings in the same
format as the GitHub lists, saved to jobs/alert_listings.json, so findjobs scores and filters them like everything
else. A link that needs a login (LinkedIn, Handshake) is never scraped: when the same role is also on a company
board or a GitHub list, that direct link wins; otherwise the posting is pasted at apply time like any unreadable one.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime

from .data import Config, company_key
from .store import locked, write_atomic

LOGIN_SITES = re.compile(r"linkedin\.com|joinhandshake\.com|handshake", re.I)


def path(cfg: Config):
    return cfg.jobs_dir / "alert_listings.json"


def load(cfg: Config) -> list[dict]:
    try:
        return json.loads(path(cfg).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _company_from_title(title: str) -> tuple[str, str]:
    """LinkedIn subjects/anchors like 'Software Engineer job at Cisco' or 'Cisco is hiring a Data Engineer'."""
    m = re.match(r"(.+?)\s+(?:job )?at\s+(.+)$", title)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    m = re.match(r"(.+?)\s+is hiring (?:a |an )?(.+)$", title)
    if m:
        return m.group(2).strip(), m.group(1).strip()
    return title, ""


def to_listing(row: dict) -> dict | None:
    title, company = str(row.get("Title", "")).strip(), str(row.get("Company", "")).strip()
    url = str(row.get("URL", "")).strip()
    if not title or not url or title.startswith("("):
        return None
    t2, c2 = _company_from_title(title)
    if not company and c2:
        title, company = t2, c2
    if not company:
        return None
    loc = str(row.get("Location", "")).strip()
    try:
        posted = datetime.strptime(str(row.get("Date", ""))[:10], "%Y-%m-%d").timestamp()
    except ValueError:
        posted = time.time()
    return {"title": title[:120], "company_name": company[:80], "url": url, "active": True, "is_visible": True,
            # Alerts are set up for California; an alert with no location text is treated as California.
            "locations": [loc] if loc else ["California"], "date_posted": posted,
            "_source": f"job alert ({row.get('Source') or 'email'})", "_login": bool(LOGIN_SITES.search(url))}


def pull(cfg: Config, store, log=print) -> int:
    """Read new alert rows from the Sheet into jobs/alert_listings.json and mark them used. Returns rows added."""
    from .sheet import Sheet, SheetError
    if not cfg.use_alerts:
        return 0
    sh = Sheet(store)
    if not sh.connected:
        return 0
    try:
        rows = sh.alerts_list()
    except SheetError as e:
        log(f"(Job alerts: {e}. Run updatesheet once after this update.)")
        return 0
    with locked(cfg.jobs_dir):
        have = load(cfg)
        urls = {x["url"] for x in have}
        new = [l for l in (to_listing(r) for r in rows) if l and l["url"] not in urls]
        cutoff = time.time() - 30 * 86400
        merged = [x for x in have + new if (x.get("date_posted") or 0) > cutoff]
        write_atomic(path(cfg), json.dumps(merged))
    try:
        sh.alerts_done([str(r.get("URL")) for r in rows if r.get("URL")], "read by PC")
    except SheetError:
        pass
    return len(new)


def merge_into(listings: list[dict], alert_rows: list[dict]) -> list[dict]:
    """Add alert listings, dropping any whose role is already in the other sources (their links are direct)."""
    from .findjobs import norm_title
    known = {(company_key(x.get("company_name", "")), norm_title(x.get("title", ""))) for x in listings}
    return listings + [a for a in alert_rows
                       if (company_key(a["company_name"]), norm_title(a["title"])) not in known]
