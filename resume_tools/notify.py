"""Phone notifications through ntfy (free, no account): install the ntfy app, subscribe to your private topic.

`pushsetup` makes a random topic (it acts like a password: anyone who knows it can read the alerts, so it's long and
random), sends a test, and gives it to the Sheet's script too, so recruiter emails alert you even when the PC is off.
Alerts carry only a company name, a role, and a short reason; never your resume or personal answers.
"""

from __future__ import annotations

import json
import secrets
from pathlib import Path

import httpx

from .data import Config
from .store import locks_jobs, write_atomic

SERVER = "https://ntfy.sh"


def path(cfg: Config) -> Path:
    return cfg.jobs_dir / "push.json"


def conf(cfg: Config) -> dict:
    try:
        return json.loads(path(cfg).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


@locks_jobs
def setup(cfg: Config) -> dict:
    c = conf(cfg)
    if not c.get("topic"):
        c = {"topic": "ra-" + secrets.token_urlsafe(18).replace("_", "x").replace("-", "y").lower(),
             "server": SERVER}
        write_atomic(path(cfg), json.dumps(c))
    return c


def push(cfg: Config, title: str, message: str, url: str = "", priority: str = "default", tags: str = "") -> bool:
    """Send one notification. False (never an exception) when push isn't set up or the network fails."""
    c = conf(cfg)
    if not c.get("topic"):
        return False
    headers = {"Title": title[:120].encode("ascii", "replace").decode(), "Priority": priority}
    if url:
        headers["Click"] = url
    if tags:
        headers["Tags"] = tags
    try:
        r = httpx.post(f"{c.get('server', SERVER)}/{c['topic']}", content=message[:1000].encode("utf-8"),
                       headers=headers, timeout=15)
        return r.status_code < 300
    except httpx.HTTPError:
        return False
