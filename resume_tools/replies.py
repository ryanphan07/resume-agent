"""Fast, good replies to recruiters.

The Sheet's inbox check (now hourly) puts emails that need an answer (interview requests, online assessments,
recruiter questions, offers) in its 'Replies' tab and sends a phone alert. `replies` drafts an answer for each one
(one short Claude call) with real time windows from `availability` in config.toml, and saves it to
jobs/replies/. You read it, adjust, and send it from Gmail yourself. Nothing is ever sent for you.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path

from .data import Config

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

REPLY_TASK = """REPLY-TASK from Ryan to a recruiter at {company} (stage: {stage})

Their email:
From: {sender}
Subject: {subject}
---
{body}
---

Write Ryan's reply: short (under 110 words), warm, specific, plain text, in Ryan's voice.
- Interview / screen / scheduling request: thank them in one line, say he's glad to talk, and offer these windows
  (copy them exactly; they're in his time zone): {windows}. If they sent a scheduling link, say he's booked (or will
  book) a time through it instead of listing windows.
- Online assessment: confirm he'll complete it, and by when: {oa_by} (or before their deadline if it's sooner).
  Never say he's already done it.
- Questions (availability, start date, location, work authorization, salary expectations): answer only from the bank
  and application answers below. Start date: June 2027 or the earliest date in the bank. For salary, say he's flexible
  and would like to learn more about the role and range first. If something isn't known, say he'll confirm shortly.
- Offer: thank them, say he's excited, ask for the written offer details and the decision timeline. Don't accept or
  negotiate in this email.
- Rejection or automated note that needs no answer: output exactly NO-REPLY-NEEDED.
Output only the email body (no subject line), signed "Best,\\nRyan Phan\\n{phone}"."""


def windows(cfg: Config, n: int = 3, now: datetime | None = None) -> list[str]:
    """Next n time windows from `availability` (e.g. "Mon-Fri 13:00-17:00"), starting the day after tomorrow."""
    now = now or datetime.now()
    spec = []
    for item in cfg.availability or ["Mon-Fri 13:00-17:00"]:
        m = re.match(r"\s*(\w{3})(?:-(\w{3}))?\s+(\d{1,2}):?(\d{2})?\s*-\s*(\d{1,2}):?(\d{2})?", item, re.I)
        if not m:
            continue
        a = DAYS.index(m.group(1).lower()[:3])
        b = DAYS.index((m.group(2) or m.group(1)).lower()[:3])
        days = set(range(a, b + 1)) if a <= b else set(range(a, 7)) | set(range(0, b + 1))
        spec.append((days, int(m.group(3)), int(m.group(4) or 0), int(m.group(5)), int(m.group(6) or 0)))
    out, d = [], now.date() + timedelta(days=2)
    while len(out) < n and d < now.date() + timedelta(days=21):
        for days, h1, m1, h2, m2 in spec:
            if d.weekday() in days:
                fmt = lambda h, m: f"{(h - 1) % 12 + 1}" + (f":{m:02d}" if m else "") + ("am" if h < 12 else "pm")
                out.append(f"{d:%a %b} {d.day}, {fmt(h1, m1)}-{fmt(h2, m2)} {cfg.timezone_label}")
                break
        d += timedelta(days=1)
    return out[:n]


def oa_by(now: datetime | None = None) -> str:
    d = (now or datetime.now()).date() + timedelta(days=3)
    return f"{d:%A, %b} {d.day}"


def folder(cfg: Config) -> Path:
    p = cfg.jobs_dir / "replies"
    p.mkdir(parents=True, exist_ok=True)
    return p


def draft(cfg: Config, claude: str, env: dict, row: dict, phone: str = "") -> str:
    from .coach import run
    task = REPLY_TASK.format(company=row.get("Company", ""), stage=row.get("Stage", "") or "recruiter email",
                             sender=row.get("From", ""), subject=row.get("Subject", ""),
                             body=str(row.get("Body", ""))[:2500], windows="; ".join(windows(cfg)), oa_by=oa_by(),
                             phone=phone)
    return run(cfg, claude, task, env, "sonnet")


def pending_files(cfg: Config) -> list[Path]:
    return sorted(p for p in folder(cfg).glob("*.md") if not p.name.startswith("sent_"))
