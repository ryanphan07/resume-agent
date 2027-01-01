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
MONTH = (r"(?:january|february|march|april|may|june|july|august|september|october|november|december|"
         r"jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)\b")
WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10, "fourteen": 14}

# hours to add to reach Pacific time; None: a zone that isn't converted
ZONES = {**dict.fromkeys(["et", "est", "edt", "eastern"], -3), **dict.fromkeys(["ct", "cst", "cdt", "central"], -2),
         **dict.fromkeys(["mt", "mst", "mdt", "mountain"], -1), **dict.fromkeys(["pt", "pst", "pdt", "pacific"], 0),
         **dict.fromkeys(["utc", "gmt", "bst", "cet", "cest", "ist", "z"])}
# the zone directly after a clock time, past an end time ("2pm - 3pm EST") and an opening bracket
ZONE_AFTER = re.compile(r"(?:\s*(?:-|\u2013|\u2014|to\b|until\b)\s*\d{1,2}(?::\d{2})?\s*(?:am\b|pm\b)?)?"
                        r"\s*[(\[]?\s*(" + "|".join(ZONES) + r")\b")

CHANGE = re.compile(r"\b(?:reschedul\w*|moved|now\s+scheduled|new\s+time|new\s+deadline|extend\w*|extension|changed|updated)\b")
# a sentence about what the employer will do; "we ask that you reply by ..." is about Ryan, so "you" ends the match
THEIRS = re.compile(r"\b(?:we|our team|recruiter|you'll)\b(?:(?!\byou\b|\bplease\b).){0,40}?"
                    r"\b(?:repl(?:y|ies)|respond|get back|be in touch|reach out|follow up|contact you|review|hear (?:back|from))", re.S)
CUE = re.compile(r"\b(?:by|before|deadline|due(?:\s+(?:by|on))?|expires?(?:\s+on)?|no later than)\b:?")
WITHIN = re.compile(r"\bwithin\s+(\d+|" + "|".join(WORDNUM) + r")\s+(business\s+)?(days?|hours?)\b")


# ---------------------------------------------------------------- dates
def _ampm(text: str) -> str:
    """'p.m.' -> 'pm', keeping the period when it also ends the sentence."""
    def sub(m):
        ends = m.group(2) and re.match(
            r"\s+(?!(?:[ECMP][SD]?T|Eastern|Central|Mountain|Pacific|UTC|GMT|BST|CET|CEST|IST|Z|(?i:" + MONTH[3:-3]
            + r")|(?i:mon|tue|wed|thu|fri|sat|sun)\w*)\b)[A-Z]", m.string[m.end():])
        return m.group(1) + "m" + ("." if ends else "")
    return re.sub(r"\b([apAP])\.\s?[mM]\b(\.?)", sub, text)


def _parse(text: str, ref: datetime) -> tuple[datetime | None, bool, bool]:
    """(time in Pacific, whether a clock time was stated, whether its zone could be converted)."""
    none = (None, False, True)
    t = _ampm(text or "").strip().lower()
    if not t:
        return none
    day = clock = None
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})(?:[ t](\d{1,2}):(\d{2})(?::\d{2}(?:\.\d+)?)?)?", t)
    if m:
        try:
            day = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return none
        if m.group(4):
            clock = (int(m.group(4)), int(m.group(5)), m.end())
    elif re.search(r"\btomorrow\b", t):
        day = (ref + timedelta(days=1)).date()
    elif re.search(r"\btoday\b", t):
        day = ref.date()
    if day is None:
        m = re.search(r"\b(" + MONTH + r")\.?\s+(\d{1,2})(?!\d)(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?", t)
        year = m and m.group(3)
        md = m and (MONTHS[m.group(1)[:3]], int(m.group(2)))
        if not m:
            m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", t)
            if not m:
                return none
            year, md = m.group(3), (int(m.group(1)), int(m.group(2)))
        y = int(year) if year else ref.year
        try:
            day = date(y + 2000 if y < 100 else y, *md)
            if not year and day < ref.date() - timedelta(days=30):
                day = date(y + 1, *md)
        except ValueError:
            return none
    if clock is None:
        m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", t)
        if m:
            clock = (int(m.group(1)) % 12 + (12 if m.group(3) == "pm" else 0), int(m.group(2) or 0), m.end())
        else:
            m = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)(?!\d)", t)
            if m:
                clock = (int(m.group(1)), int(m.group(2)), m.end())
    try:
        d = datetime(day.year, day.month, day.day, *(clock[:2] if clock else (12, 0)))
    except ValueError:
        return none
    if not clock:
        return d, False, True
    z = ZONE_AFTER.match(t, clock[2])
    shift = ZONES[z.group(1)] if z else 0
    if shift is None:
        return d, True, False
    return d + timedelta(hours=shift), True, True


def parse_when(text: str, ref: datetime | None = None) -> datetime | None:
    """'Dec 3 2pm', 'Wed, December 3, 2026 at 2:00 PM', '12/3 14:00', '2026-12-03 14:00', 'tomorrow 3pm', 'Dec 3'.

    Returns Pacific time: ET, CT and MT are shifted by a fixed 3, 2 and 1 hours, because those zones change their
    clocks on the same days as California (and zoneinfo would need another package on Windows). Arizona is the known
    exception: "MST" from there is read an hour early for part of the year. UTC, GMT, BST, CET, CEST, IST and Z give
    None, as does an impossible date."""
    d, _, converted = _parse(text, ref or datetime.now())
    return d if converted else None


def _deadlines(text: str, received: datetime) -> list[tuple[datetime, bool]]:
    """Every deadline the email states, as (time, is a guess), from sentences about what Ryan has to do."""
    text = re.sub(r"(?i)\b(jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec|mon|tue|wed|thu|fri|sat|sun)\.(?=\s*\w*\s*\d)",
                  r"\1", text.replace("\u2019", "'"))
    found = []
    # a single line break is usually just wrapping, so only split there before a bullet or a "Label:" line
    for sentence in re.split(r"(?<=[.!?])\s+|\n\s*\n|\n(?=\s*(?:[-*\u2022]|[A-Z][A-Za-z ]{0,20}:))", text):
        s = sentence.lower()
        if THEIRS.search(s):
            continue
        for m in WITHIN.finditer(s):
            n = int(m.group(1)) if m.group(1).isdigit() else WORDNUM[m.group(1)]
            if n > 366:
                continue
            if m.group(3).startswith("hour"):
                dl = received + timedelta(hours=n)
            else:
                dl, left = received, n
                while left:
                    dl += timedelta(days=1)
                    if not m.group(2) or dl.weekday() < 5:
                        left -= 1
            found.append((dl, False))
        cues = list(CUE.finditer(s))
        for i, m in enumerate(cues):
            # stop at the next cue that brings its own date; one that only adds a time ("by 5pm") stays
            stop = next((c.start() for c in cues[i + 1:] if _parse(s[c.end():c.end() + 60], received)[0]), len(s))
            dl, timed, converted = _parse(s[m.end():min(stop, m.end() + 60)], received)
            if not dl or dl.date() < received.date():
                continue
            if not converted:
                found.append(((dl - timedelta(days=1)).replace(hour=9, minute=0), True))
            else:
                found.append((dl if timed else dl.replace(hour=23, minute=59), False))
    return found


def read_email(body: str, subject: str = "", received: datetime | None = None) -> dict:
    """Platform, deadline (OAs) and time (interviews) from an employer email, when it states them."""
    subject, body = _ampm(subject or ""), _ampm(body or "")
    low = f"{subject}\n{body}".lower()
    received = received or datetime.now()
    out = {"platform": "", "deadline": "", "deadline_guess": False, "deadline_stated": False, "when": ""}
    for pat, name in PLATFORMS:
        if re.search(pat, low):
            out["platform"] = name
            break
    found = _deadlines(f"{subject}\n\n{body}", received)
    if found:
        dl, out["deadline_guess"] = min(found)  # the earliest: a reminder too early costs less than one too late
        out["deadline"], out["deadline_stated"] = dl.isoformat(timespec="minutes"), True
    elif re.search(r"assessment|hackerrank|codesignal|codility|challenge|take[- ]home", low):
        out["deadline"] = (received + timedelta(days=7)).replace(hour=23, minute=59).isoformat(timespec="minutes")
        out["deadline_guess"] = True
    # an interview time: calendar invites ("Invitation: ... @ Wed Dec 3, 2026 2pm") or "scheduled for <date> at <time>";
    # a new time is looked for first, since a rescheduling email often repeats the old one before it
    for cue in (r"now scheduled for|rescheduled (?:to|for)|moved to|new time:?", r"@|scheduled for|confirmed for|see you on|on"):
        m = re.search(r"(?:" + cue + r")\s+((?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+)?"
                      r"(" + MONTH + r"\.?\s+\d{1,2}(?:,?\s+\d{4})?(?:,?\s+(?:at\s+)?\d{1,2}(?::\d{2})?\s*(?:am|pm)\b))", low)
        if m:
            zone = ZONE_AFTER.match(low, m.end())
            w = parse_when(low[m.start(2):(zone or m).end()], received)
            if w and w > received:
                out["when"] = w.isoformat(timespec="minutes")
            break
    return out


# ---------------------------------------------------------------- is the time the one in the email?
DATE = re.compile(r"\d{4}-\d{2}-\d{2}|\b" + MONTH + r"\.?\s+\d{1,2}(?!\d)(?:st|nd|rd|th)?(?:,?\s+\d{4})?"
                  r"|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\b(?:today|tomorrow)\b")
CLOCK = re.compile(r"(?<![\d:])(?:(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b|([01]?\d|2[0-3]):([0-5]\d)(?!\d))|\b(noon)\b")
# "2-3pm", "2:30 to 3pm": the start has no am or pm of its own
SPAN = re.compile(r"(?<![\d:/-])(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*(?:-|\u2013|\u2014|to\b)\s*(1[0-2]|0?[1-9])(?::[0-5]\d)?"
                  r"\s*(am|pm)\b")
ENDS_A_SPAN = re.compile(r"(?:am|pm|:\d\d)\s*(?:-|\u2013|\u2014|to|until)\s*$")


def _clocks(t: str) -> list[tuple[int, int, int | None]]:
    """(hour, minute, hours to Pacific; None: a zone that isn't converted) of every start time in lower-case text."""
    def shift(end: int) -> int | None:
        z = ZONE_AFTER.match(t, end)
        return ZONES[z.group(1)] if z else 0

    out, taken = [], set()
    for m in SPAN.finditer(t):
        first, last, half = int(m.group(1)) % 12, int(m.group(3)) % 12, m.group(4)
        if first > last:  # "11-1pm" starts in the morning
            half = "am" if half == "pm" else "pm"
        out.append((first + (12 if half == "pm" else 0), int(m.group(2) or 0), shift(m.end())))
        taken.add(m.start(3))
    for m in CLOCK.finditer(t):
        if m.start() in taken or ENDS_A_SPAN.search(t[:m.start()]):
            continue
        if m.group(6):
            h, mi = 12, 0
        elif m.group(3):
            h, mi = int(m.group(1)) % 12 + (12 if m.group(3) == "pm" else 0), int(m.group(2) or 0)
        else:
            h, mi = int(m.group(4)), int(m.group(5))
        if h < 24 and mi < 60:
            out.append((h, mi, shift(m.end())))
    return out


def doubt(e: dict) -> str:
    """The sentence of the email when the entry's date or time does not occur in it (Pacific time), else ''.

    '' too when there is nothing to compare: a time set by hand or guessed, no email, a deadline counted from when
    the email came ("within 5 days"), or a time zone that isn't converted."""
    d, text = due_at(e), e.get("time_email") or e.get("email") or ""
    if not d or not text or e.get("by_hand") or (e["kind"] == "oa" and e.get("deadline_guess")):
        return ""
    if (e.get("other") or {}).get("moved") and not e.get("time_email"):
        return ""  # moved by a later email that was not kept
    text = _ampm(text)
    t = text.lower()
    if e["kind"] == "oa" and WITHIN.search(t):
        return ""
    try:
        # an email from December that is read in January still means that December
        ref = min(datetime.fromisoformat(e.get("created") or ""), d - timedelta(days=1))
    except ValueError:
        ref = d
    days = {x.date() for x in (_parse(m.group(0), ref)[0] for m in DATE.finditer(t)) if x}
    clocks = _clocks(t)
    if (not days and not clocks) or any(c[2] is None for c in clocks):
        return ""
    if not clocks or (e["kind"] == "oa" and (d.hour, d.minute) == (23, 59)):
        if not days or d.date() in days:
            return ""
    elif not days:
        if any(((h + s) % 24, mi) == (d.hour, d.minute) for h, mi, s in clocks):
            return ""
    elif any(datetime(day.year, day.month, day.day, h, mi) + timedelta(hours=s) == d
             for day in days for h, mi, s in clocks):
        return ""
    parts = [" ".join(p.split()) for p in re.split(r"(?<=[.!?])\s+|\n", text)]
    found = next((p for p in parts if _clocks(p.lower())), "") or next((p for p in parts if DATE.search(p.lower())), "")
    return found[:160]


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
            key = "when" if e["kind"] == "interview" else "deadline"
            had = e.get(key)
            for k in ("when", "platform"):
                if info.get(k) and not e.get(k):
                    e[k], changed = info[k], True
            if info.get("deadline") and (not e.get("deadline") or e.get("deadline_guess")) and not info.get("deadline_guess"):
                e["deadline"], e["deadline_guess"], changed = info["deadline"], False, True
            # only an email not read before may move a time: the same one comes back every hour, and must not undo
            # a time set by hand
            seen = e.get("msg_ids") or ([e["msg_id"]] if e.get("msg_id") else [])
            if msg_id and msg_id not in seen:
                e["msg_ids"], changed = seen + [msg_id], True
                new = info.get(key) if key == "when" or info.get("deadline_stated") else ""
                if new and had and new != had and e[key] == had:  # e[key] != had: a guess was just replaced
                    if CHANGE.search(f"{email.get('Subject', '')}\n{email.get('Body', '')}".lower()):
                        e[key], e["reminded"] = new, []
                        if key == "deadline":
                            e["deadline_guess"] = info["deadline_guess"]
                        e["other"] = {"time": had, "used": new, "moved": True}
                    else:
                        e["other"] = {"time": new, "used": had, "moved": False}
            if email and e.get(key) != had:  # doubt() compares the time with the email it came from
                e["time_email"] = (email.get("Subject", "") + "\n" + email.get("Body", ""))[:3000]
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
         "msg_ids": [msg_id] if msg_id else [], "patterns": [], "reminded": [], "debrief": "", "status": "upcoming", "note": note,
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
    other = e.get("other")
    if other and other["used"] == e.get("when" if e["kind"] == "interview" else "deadline"):
        t = fmt(datetime.fromisoformat(other["time"]))
        when += f" (moved from {t})" if other["moved"] else f" (another email says {t}: check)"
    if doubt(e):
        when += " [check the time]"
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
