"""Fast, good replies to recruiters.

The Sheet's inbox check (now hourly) puts emails that need an answer (interview requests, online assessments,
recruiter questions, offers) in its 'Replies' tab and sends a phone alert. `replies` drafts an answer for each one
(one short Claude call) with real time windows from `availability` in config.toml, and saves it to
jobs/replies/. You read it, adjust, and send it from Gmail yourself. Nothing is ever sent for you.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .data import Config

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
FULL_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DEFAULT_AVAILABILITY = "Mon-Fri 13:00-17:00"
_SLOT = re.compile(r"(.*?)(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*-\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*")

REPLY_TASK = """REPLY-TASK from Ryan to a recruiter at {company} (stage: {stage})

Their email:
From: {sender}
Subject: {subject}
---
{body}
---

Write Ryan's reply: short (under 110 words), warm, specific, plain text, in Ryan's voice.
- Interview / screen / scheduling request: thank them in one line, say he's glad to talk, and {offer}.
  If they sent a scheduling link, say he's booked (or will book) a time through it instead of listing windows.
- Online assessment: confirm he'll complete it, and by when: {oa_by} (or before their deadline if it's sooner).
  Never say he's already done it.
- Questions (availability, start date, location, work authorization, salary expectations): answer only from the bank
  and application answers below. Start date: June 2027 or the earliest date in the bank. For salary, say he's flexible
  and would like to learn more about the role and range first. If something isn't known, say he'll confirm shortly.
- Offer: thank them, say he's excited, ask for the written offer details and the decision timeline. Don't accept or
  negotiate in this email.
- Rejection or automated note that needs no answer: output exactly NO-REPLY-NEEDED.
Output only the email body (no subject line), signed "Best,\\nRyan Phan\\n{phone}"."""


def _days(text: str) -> set[int] | None:
    """'mon-fri', 'sat-mon', 'monday,wed', 'weekdays', 'daily' -> weekday numbers; None if any part is unknown."""
    names = {name: i for group in (DAYS, FULL_DAYS) for i, name in enumerate(group)}
    days: set[int] = set()
    for part in re.sub(r"\s*([-,])\s*", r"\1", text.strip().lower()).split(","):
        if part == "weekdays":
            days |= set(range(5))
        elif part == "daily":
            days |= set(range(7))
        else:
            ends = part.split("-")
            if len(ends) > 2 or any(e not in names for e in ends):
                return None
            a, b = names[ends[0]], names[ends[-1]]
            days |= {(a + i) % 7 for i in range((b - a) % 7 + 1)}
    return days


def _minute(hour: int, minute: int, half: str) -> int | None:
    """Minutes after midnight, or None for a time that doesn't exist."""
    if minute > 59 or (not 1 <= hour <= 12 if half else hour > 23):
        return None
    if half:
        hour = hour % 12 + (12 if half == "pm" else 0)
    return hour * 60 + minute


def _slot(item: str) -> tuple[set[int], int, int] | None:
    m = _SLOT.fullmatch(item.strip().lower())
    if not m:
        return None
    text, h1, m1, half1, h2, m2, half2 = m.groups()
    if half1 and not half2:
        return None
    days = _days(text)
    end = _minute(int(h2), int(m2 or 0), half2)
    start = _minute(int(h1), int(m1 or 0), half1 or half2)
    if not days or start is None or end is None:
        return None
    if half2 and not half1 and start > end:  # "9-5pm": the start is in the morning
        start = _minute(int(h1), int(m1 or 0), "am")
    return (days, start, end) if end > start else None


def parse_availability(items) -> tuple[list, list[str]]:
    """The `availability` setting -> (slots of (weekdays, start minute, end minute), entries that can't be read)."""
    if isinstance(items, str):
        items = [items] if items.strip() else []
    slots, unread = [], []
    for item in items or [DEFAULT_AVAILABILITY]:
        slot = _slot(str(item))
        if slot:
            slots.append(slot)
        else:
            unread.append(str(item))
    return slots, unread


def _holiday(d: date) -> bool:
    thanksgiving = d.month == 11 and d.weekday() == 3 and 22 <= d.day <= 28
    return (d.month, d.day) in {(1, 1), (7, 4), (12, 25)} or thanksgiving


def _booked(cfg: Config) -> list[tuple[datetime, datetime]]:
    """Times taken by upcoming interviews in the calendar. It stores no length: assume an hour and a 30 minute buffer
    on each side. A final round takes its whole day."""
    from . import interview
    out = []
    for e in interview.load(cfg):
        if e.get("status") != "upcoming" or e.get("kind") != "interview":
            continue
        at = interview.due_at(e)
        if not at:
            continue
        at = at.replace(tzinfo=None)
        if str(e.get("stage", "")).strip().lower() == "final round":
            day = datetime.combine(at.date(), time())
            out.append((day, day + timedelta(days=1)))
        else:
            out.append((at - timedelta(minutes=30), at + timedelta(minutes=90)))
    return out


def _free(d: date, slots: list, booked: list) -> tuple[datetime, datetime] | None:
    """The longest free piece of at least an hour on day d (the earliest on a tie)."""
    midnight = datetime.combine(d, time())
    pieces: list[list[datetime]] = []
    for start, end in sorted((s, e) for days, s, e in slots if d.weekday() in days):
        a, b = midnight + timedelta(minutes=start), midnight + timedelta(minutes=end)
        if pieces and a <= pieces[-1][1]:
            pieces[-1][1] = max(pieces[-1][1], b)
        else:
            pieces.append([a, b])
    for taken_from, taken_to in booked:
        pieces = [[a, b] for p, q in pieces for a, b in ((p, min(q, taken_from)), (max(p, taken_to), q)) if a < b]
    pieces = [(a, b) for a, b in pieces if b - a >= timedelta(minutes=60)]
    return max(pieces, key=lambda p: p[1] - p[0]) if pieces else None


def _clock(t: datetime) -> str:
    return f"{(t.hour - 1) % 12 + 1}" + (f":{t.minute:02d}" if t.minute else "") + ("am" if t.hour < 12 else "pm")


def windows(cfg: Config, n: int = 3, now: datetime | None = None) -> list[str]:
    """Next n free time windows from `availability`, starting the day after tomorrow, at most one per day. Holidays
    and times booked in the interview calendar are left out."""
    now = now or datetime.now()
    slots, _ = parse_availability(cfg.availability)
    booked = _booked(cfg)
    out, d = [], now.date() + timedelta(days=2)
    while len(out) < n and d < now.date() + timedelta(days=21):
        piece = None if _holiday(d) else _free(d, slots, booked)
        if piece:
            out.append(f"{d:%a %b} {d.day}, {_clock(piece[0])}-{_clock(piece[1])} {cfg.timezone_label}")
        d += timedelta(days=1)
    return out


def oa_by(now: datetime | None = None) -> str:
    d = (now or datetime.now()).date() + timedelta(days=3)
    return f"{d:%A, %b} {d.day}"


def folder(cfg: Config) -> Path:
    p = cfg.jobs_dir / "replies"
    p.mkdir(parents=True, exist_ok=True)
    return p


def draft(cfg: Config, claude: str, env: dict, row: dict, phone: str = "") -> str:
    from .coach import run
    free = windows(cfg)
    offer = (f"offer these windows (copy them exactly; they're in his time zone): {'; '.join(free)}" if free
             else "ask which times work for them; name no day or time")
    task = REPLY_TASK.format(company=row.get("Company", ""), stage=row.get("Stage", "") or "recruiter email",
                             sender=row.get("From", ""), subject=row.get("Subject", ""),
                             body=str(row.get("Body", ""))[:2500], offer=offer, oa_by=oa_by(),
                             phone=phone)
    text = run(cfg, claude, task, env, "sonnet")
    unread = parse_availability(cfg.availability)[1]
    if unread and "NO-REPLY-NEEDED" not in text:
        notes = "\n".join(f'Not part of the reply: could not read "{item}" in availability (config.toml). '
                          f'Write it like "{DEFAULT_AVAILABILITY}".' for item in unread)
        text += f"\n\n---\n{notes}"
    return text


def pending_files(cfg: Config) -> list[Path]:
    return sorted(p for p in folder(cfg).glob("*.md") if not p.name.startswith("sent_"))
