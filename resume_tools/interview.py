"""Interviews and online assessments: a calendar, prep guides, reminders, debriefs, and a log of questions asked.

Flow (all automatic except the parts only Ryan can do):
1. An employer email the Sheet's hourly inbox check files as Online Assessment / Recruiter Screen / Technical /
   Final (Replies tab), or a Sheet status changed by hand, becomes a calendar entry (jobs/interviews.json). The OA
   platform, deadline, and interview time are read from the email when they're there.
2. The hourly check writes a prep guide for each new entry (coach.prep_guide: one Opus call with web research on
   the company's process, reported questions, and the OA format) and pings Ryan's phone.
3. Reminders go to the phone before the deadline or interview, and a debrief prompt after it.
4. `debrief` saves what happened; the next round's guide, the thank-you note, and `questions` use it.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from .data import Config, same_company
from .store import locks_jobs, write_atomic

KINDS = {"online assessment": "oa", "recruiter screen": "interview", "technical interview": "interview",
         "final round": "interview"}

PLATFORMS = [
    (r"hackerrank", "HackerRank"), (r"codesignal", "CodeSignal"), (r"codility", "Codility"),
    (r"hackerearth", "HackerEarth"), (r"karat", "Karat (a live interview with a Karat engineer)"),
    (r"coderpad", "CoderPad"), (r"codesubmit", "CodeSubmit (take-home)"), (r"testgorilla", "TestGorilla"),
    (r"hirevue", "HireVue (recorded video and/or coding)"), (r"byteboard", "Byteboard (project-style)"),
    (r"qualified\.io", "Qualified"), (r"imocha", "iMocha"), (r"mettl", "Mercer Mettl"), (r"glider", "Glider AI"),
    (r"take[- ]home", "take-home project"),
]

MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10, "fourteen": 14}


# ---------------------------------------------------------------- dates
def parse_when(text: str, ref: datetime | None = None) -> datetime | None:
    """'Dec 3 2pm', 'Wed, December 3, 2026 at 2:00 PM', '12/3 14:00', '2026-12-03 14:00', 'tomorrow 3pm', 'Dec 3'."""
    ref = ref or datetime.now()
    t = (text or "").strip().lower()
    if not t:
        return None
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})(?:[ t](\d{1,2}):(\d{2}))?", t)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return datetime(y, mo, d, int(m.group(4) or 12), int(m.group(5) or 0))
    day = None
    if re.search(r"\btomorrow\b", t):
        day = (ref + timedelta(days=1)).date()
    elif re.search(r"\btoday\b", t):
        day = ref.date()
    if day is None:
        m = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?", t)
        if m:
            mo, d = MONTHS[m.group(1)], int(m.group(2))
            y = int(m.group(3)) if m.group(3) else ref.year
            try:
                day = date(y, mo, d)
            except ValueError:
                return None
            if not m.group(3) and day < ref.date() - timedelta(days=30):
                day = date(y + 1, mo, d)
    if day is None:
        m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", t)
        if m:
            y = int(m.group(3)) if m.group(3) else ref.year
            y = y + 2000 if y < 100 else y
            try:
                day = date(y, int(m.group(1)), int(m.group(2)))
            except ValueError:
                return None
    if day is None:
        return None
    hh, mm = 12, 0
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)", t)
    if m:
        hh, mm = int(m.group(1)) % 12, int(m.group(2) or 0)
        hh += 12 if m.group(3).startswith("p") else 0
    else:
        m = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", t)
        if m:
            hh, mm = int(m.group(1)), int(m.group(2))
    return datetime(day.year, day.month, day.day, hh, mm)


def read_email(body: str, subject: str = "", received: datetime | None = None) -> dict:
    """Platform, deadline (OAs) and time (interviews) from an employer email, when it states them."""
    text = f"{subject}\n{body or ''}"
    low = text.lower()
    received = received or datetime.now()
    out = {"platform": "", "deadline": "", "deadline_guess": False, "when": ""}
    for pat, name in PLATFORMS:
        if re.search(pat, low):
            out["platform"] = name
            break
    m = re.search(r"within\s+(\d+|" + "|".join(WORDNUM) + r")\s+(business\s+)?(days?|hours?)", low)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else WORDNUM[m.group(1)]
        if m.group(3).startswith("hour"):
            dl = received + timedelta(hours=n)
        else:
            dl, left = received, n
            while left:
                dl += timedelta(days=1)
                if not m.group(2) or dl.weekday() < 5:
                    left -= 1
        out["deadline"] = dl.isoformat(timespec="minutes")
    else:
        m = re.search(r"(?:by|before|deadline:?|due(?: by| on)?|expires?(?: on)?|complete (?:it |this )?by|no later than)\s+"
                      r"([^.\n]{3,60})", low)
        dl = parse_when(m.group(1), received) if m else None
        if dl:
            if dl.hour == 12 and dl.minute == 0 and not re.search(r"\d\s*(am|pm)|\d:\d\d", m.group(1)):
                dl = dl.replace(hour=23, minute=59)
            out["deadline"] = dl.isoformat(timespec="minutes")
    if not out["deadline"] and re.search(r"assessment|hackerrank|codesignal|codility|challenge|take[- ]home", low):
        out["deadline"] = (received + timedelta(days=7)).replace(hour=23, minute=59).isoformat(timespec="minutes")
        out["deadline_guess"] = True
    # an interview time: calendar invites ("Invitation: ... @ Wed Dec 3, 2026 2pm") or "scheduled for <date> at <time>"
    m = re.search(r"(?:@|scheduled for|confirmed for|see you on|on)\s+((?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+)?"
                  r"((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:,?\s+\d{4})?"
                  r"(?:,?\s+(?:at\s+)?\d{1,2}(?::\d{2})?\s*(?:am|pm)))", low)
    if m:
        w = parse_when(m.group(2), received)
        if w and w > received:
            out["when"] = w.isoformat(timespec="minutes")
    return out


# ---------------------------------------------------------------- calendar
def _path(cfg: Config) -> Path:
    return cfg.jobs_dir / "interviews.json"


def load(cfg: Config) -> list[dict]:
    try:
        return json.loads(_path(cfg).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def save(cfg: Config, rows: list[dict]) -> None:
    write_atomic(_path(cfg), json.dumps(rows, indent=1))


def kind_of(stage: str) -> str:
    return KINDS.get((stage or "").strip().lower(), "oa" if "assess" in (stage or "").lower() else "interview")


def folder(cfg: Config, e: dict) -> Path:
    """Where an entry's guide and debriefs go: the job's folder, or jobs/interviews/<company> when there's none."""
    if e.get("folder") and Path(e["folder"]).exists():
        return Path(e["folder"])
    d = cfg.jobs_dir / "interviews" / re.sub(r"[^a-z0-9]+", "_", e["company"].lower()).strip("_")
    d.mkdir(parents=True, exist_ok=True)
    return d


@locks_jobs
def add(cfg: Config, company: str, stage: str, role: str = "", job=None, email: dict | None = None,
        received: datetime | None = None, msg_id: str = "", note: str = "") -> tuple[dict, bool]:
    """The upcoming entry for this company and stage (created if new). Returns (entry, created)."""
    rows = load(cfg)
    stage = stage.strip() or "Interview"
    for e in rows:
        if e["status"] == "upcoming" and same_company(e["company"], company) and e["stage"].lower() == stage.lower():
            info = read_email(email.get("Body", ""), email.get("Subject", ""), received) if email else {}
            changed = False
            for k in ("when", "platform"):
                if info.get(k) and not e.get(k):
                    e[k], changed = info[k], True
            if info.get("deadline") and (not e.get("deadline") or e.get("deadline_guess")) and not info.get("deadline_guess"):
                e["deadline"], e["deadline_guess"], changed = info["deadline"], False, True
            if changed:
                save(cfg, rows)
            return e, False
    info = read_email(email.get("Body", ""), email.get("Subject", ""), received) if email else {}
    e = {"n": max([r["n"] for r in rows] or [0]) + 1, "company": company, "role": role or (job.role if job else ""),
         "stage": stage, "kind": kind_of(stage), "job_id": job.id if job else "",
         "folder": str(job.folder) if job else "", "platform": info.get("platform", ""),
         "deadline": info.get("deadline", "") if kind_of(stage) == "oa" else "",
         "deadline_guess": info.get("deadline_guess", False), "when": info.get("when", ""),
         "created": datetime.now().isoformat(timespec="minutes"), "msg_id": msg_id, "guide": "", "guide_tries": 0,
         "patterns": [], "reminded": [], "debrief": "", "status": "upcoming", "note": note,
         "email": ((email or {}).get("Subject", "") + "\n" + (email or {}).get("Body", ""))[:3000] if email else ""}
    rows.append(e)
    save(cfg, rows)
    return e, True


@locks_jobs
def update(cfg: Config, e: dict) -> None:
    rows = load(cfg)
    for i, r in enumerate(rows):
        if r["n"] == e["n"]:
            rows[i] = e
    save(cfg, rows)


def get(cfg: Config, key: str) -> dict | None:
    """An entry by number, or the latest upcoming (else latest) one for a company."""
    rows = load(cfg)
    if str(key).isdigit():
        return next((r for r in rows if r["n"] == int(key)), None)
    hits = [r for r in rows if same_company(r["company"], key)]
    up = [r for r in hits if r["status"] == "upcoming"]
    return (up or hits)[-1] if (up or hits) else None


def due_at(e: dict) -> datetime | None:
    v = e.get("when") if e["kind"] == "interview" else e.get("deadline")
    try:
        return datetime.fromisoformat(v) if v else None
    except ValueError:
        return None


def fmt(d: datetime) -> str:
    """'Wed Dec 3, 2pm' (no %-I: Windows strftime doesn't have it)."""
    h = (d.hour - 1) % 12 + 1
    return f"{d:%a %b} {d.day}, {h}" + (f":{d.minute:02d}" if d.minute else "") + ("am" if d.hour < 12 else "pm")


def label(e: dict, now: datetime | None = None) -> str:
    now = now or datetime.now()
    d = due_at(e)
    if e["kind"] == "oa":
        when = ("due " + fmt(d) if d else "no deadline found") \
            + (" (guessed: check the email)" if e.get("deadline_guess") else "")
    else:
        when = fmt(d) if d else f"time not set (interview set {e['n']} --when \"Dec 3 2pm\")"
    left = ""
    if d and d > now:
        h = (d - now).total_seconds() / 3600
        left = f" (in {int(h)}h)" if h < 48 else f" (in {int(h // 24)} days)"
    plat = f", {e['platform']}" if e.get("platform") else ""
    return f"{e['n']}. {e['company']} | {e['stage']}{plat}: {when}{left}"


def upcoming(cfg: Config) -> list[dict]:
    return sorted((e for e in load(cfg) if e["status"] == "upcoming"),
                  key=lambda e: (due_at(e) or datetime.max).isoformat())


# ---------------------------------------------------------------- reminders
@locks_jobs
def reminders(cfg: Config, now: datetime | None = None) -> list[tuple[str, str, str]]:
    """(key, title, message) for reminders due now; marks them sent. OA: 48h and 24h before the deadline.
    Interview: 24h and 1h before. After: a debrief prompt (2h after an interview, right after an OA deadline)."""
    now = now or datetime.now()
    rows, out = load(cfg), []
    for e in rows:
        if e["status"] != "upcoming":
            continue
        d = due_at(e)
        if not d:
            continue
        marks = [("48h", timedelta(hours=48)), ("24h", timedelta(hours=24))] if e["kind"] == "oa" else \
            [("24h", timedelta(hours=24)), ("1h", timedelta(hours=1))]
        for key, before in marks:
            if key not in e["reminded"] and d - before <= now < d:
                e["reminded"].append(key)
                guide = " The prep guide is in its folder (interviews --open)." if e.get("guide") else ""
                if e["kind"] == "oa":
                    msg = f"{e['company']} online assessment due in {key}{', on ' + e['platform'] if e.get('platform') else ''}.{guide} Pick a quiet 90-minute block and test your setup first."
                else:
                    msg = (f"{e['company']} {e['stage']} in {key}.{guide}" + (" Do a quick mock today: mock " + e['company'].split()[0]
                           if key == "24h" else " Water, quiet room, camera on, the guide's intro and questions open."))
                out.append((f"{e['n']}:{key}", f"{e['company']}: {e['stage']} in {key}", msg))
        after = d + (timedelta(hours=2) if e["kind"] == "interview" else timedelta(0))
        if "debrief" not in e["reminded"] and now >= after:
            e["reminded"].append("debrief")
            out.append((f"{e['n']}:debrief", f"How did {e['company']} go?",
                        f"Run: debrief {e['company'].split()[0]} (5 minutes while it's fresh; it also drafts the thank-you note)."))
        if now >= after + timedelta(days=5) and not e.get("debrief"):
            e["status"] = "done"
    save(cfg, rows)
    return out


# ---------------------------------------------------------------- debriefs and the question log
DEBRIEF_TEMPLATE = """# Debrief: {company} | {stage} ({day})

## Who you talked to (names and roles)


## Questions they asked (one per line; coding problems in your own words)
-

## What went well


## What was hard, and what you'd do differently


## What they told you (team, next steps, timeline)


## How it felt (1-5)

"""


def log_path(cfg: Config) -> Path:
    return cfg.jobs_dir / "interview_log.md"


def save_debrief(cfg: Config, e: dict, text: str) -> list[str]:
    """Append the debrief to the global log; return the questions listed."""
    qs = questions_in(text)
    with open(log_path(cfg), "a", encoding="utf-8") as f:
        f.write(f"\n\n<!-- {e['company']} | {e['stage']} | {date.today().isoformat()} -->\n{text.strip()}\n")
    return qs


def questions_in(text: str) -> list[str]:
    m = re.search(r"## Questions they asked[^\n]*\n(.*?)(?:\n## |\Z)", text, re.S)
    if not m:
        return []
    return [q.strip(" -*\t") for q in m.group(1).splitlines() if q.strip(" -*\t")]


def question_log(cfg: Config, company: str = "") -> list[tuple[str, str, str, str]]:
    """(company, stage, date, question) for every question in every debrief."""
    p = log_path(cfg)
    if not p.exists():
        return []
    out = []
    for m in re.finditer(r"<!-- (.*?) \| (.*?) \| (\d{4}-\d{2}-\d{2}) -->\n(.*?)(?=\n<!-- |\Z)", p.read_text(encoding="utf-8"), re.S):
        co, st, d, body = m.groups()
        if company and not same_company(co, company):
            continue
        out += [(co, st, d, q) for q in questions_in(body)]
    return out


def past_for(cfg: Config, company: str) -> str:
    """Earlier debriefs at this company (for the next round's guide and the thank-you note)."""
    p = log_path(cfg)
    if not p.exists():
        return ""
    parts = [m.group(0) for m in re.finditer(r"<!-- (.*?) \| .*?-->\n.*?(?=\n<!-- |\Z)", p.read_text(encoding="utf-8"), re.S)
             if same_company(m.group(1), company)]
    return "\n\n".join(parts)[-6000:]
