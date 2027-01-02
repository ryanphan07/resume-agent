"""The Apply board: one page on this PC for everything between "a job is open" and "an offer is signed".

What it is: a small web server on 127.0.0.1 that reads the same files as the commands (jobs/, resumes/, data/) and
calls the same functions, so the board and PowerShell never disagree. It takes kitpilot's place: it serves the form
filler (autofill.py), opens each form, hears from the page that Ryan submitted it, records it and opens the next one.

How the work is split:
- Reading and small changes happen right here (state(), the act_ functions).
- One job's work (posting, resume, answers) runs as `board --step` in its own process (prepare.py).
- Every other command runs as the command itself (TOOLS), with its output shown on the page.
- What needs a conversation (a mock interview, Claude in the browser) gets a window of its own (--window).

Who may use it: only this PC (127.0.0.1 and a checked Host), only a browser that was opened with the key (kept in
jobs/board_key.txt, then in a cookie), and only the board's own page can press a button (a header no other site can
send). The page can only name an action or a tool from the lists below; it never sends a command.

It never clicks Submit, sends a message or an email, or changes the bank, the base resumes or a posting.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import queue
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from collections import deque
from datetime import date, datetime, timedelta
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import added, chats, people, prepare, story
from .data import ROOT, Config, load_config, load_project, parse_rules, same_company
from .sheet import STATUSES, Sheet, SheetError
from .store import Job, Store, effective_score, job_id, posting_key, write_atomic

PAGE = Path(__file__).parent / "data" / "board.html"
LAUNCHER = ROOT / "tools" / "apply_board.py"  # its command line does not say resume_tools: updates wait for those
NAME = "apply-board"
COOKIE = "apply_board"
MAX_BODY = 12 * 1024 * 1024  # LinkedIn's Connections.csv is the biggest thing the page sends
CLOSED = {"rejected", "withdrawn", "accepted"}
IN_TALKS = {"online assessment", "recruiter screen", "technical interview", "final round", "offer"}
FOLLOW_FROM, FOLLOW_TO, NUDGE_REST = 7, 21, 10  # days: when a quiet application is worth a nudge, and how long one counts
NEW_DAYS = 3  # a posting this young counts as just posted
CROWD, CROWD_DAYS = 2, 14  # after this many applications to one company in so many days, others go first
SILENT_AFTER = 45  # days: an application nobody answered by then is as good as closed


def sheet_only(row: dict, mine: list[dict]) -> str:
    """What he or the inbox check wrote in the Sheet's own columns, without the lines the board sent there itself."""
    ours = {n["text"].strip() for n in mine}
    lines = [x.strip() for x in str(row.get("notes") or "").splitlines()]
    kept = [x for x in lines if x and not any(o and x.endswith(o) for o in ours)]
    more = [f"{name}: {row[key]}" for key, name in (("step", "Next step"), ("contact", "Contact")) if row.get(key)]
    return "\n".join(kept + more)


class Refuse(Exception):
    """Why something was not done, in words for the page."""


# ------------------------------------------------------------------------------------------------ small helpers
def _read(p: Path, limit: int = 200_000) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def _json(p: Path, default):
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return d if isinstance(d, type(default)) else default


def _mtime(p: Path | str) -> float:
    try:
        return os.stat(p).st_mtime
    except OSError:
        return 0.0


def _days(d: str) -> int | None:
    try:
        return (date.today() - date.fromisoformat((d or "")[:10])).days
    except ValueError:
        return None


def is_new(row: dict) -> bool:
    """Posted (not only found) in the last days. The page's "Just posted" uses the same rule."""
    age = _days(row["posted"])
    return age is not None and age <= NEW_DAYS


def _text(data: dict, key: str, limit: int = 4000, need: str = "") -> str:
    """A text field of a request. need: what to call it when it must not be empty."""
    v = data.get(key)
    v = v.strip()[:limit] if isinstance(v, str) else ""
    if need and not v:
        raise Refuse(f"Fill in {need} first.")
    return v


def _line(data: dict, key: str, limit: int = 300, need: str = "") -> str:
    """The same on one line, and never something a command could take for an option."""
    return " ".join(_text(data, key, limit, need).split()).lstrip("-").strip()


SITES = [("greenhouse", r"greenhouse\.io|gh_jid="), ("ashby", r"ashbyhq\.com"), ("lever", r"lever\.co"),
         ("workday", r"myworkday(jobs|site)?\.com"), ("handshake", r"joinhandshake\.com")]


def site(url: str) -> str:
    """The application system behind a link, or the site's own name."""
    for name, pat in SITES:
        if re.search(pat, url or "", re.I):
            return name
    host = (urlparse(url or "").hostname or "").removeprefix("www.")
    return host


def fills_itself(url: str) -> bool:
    from .autofill import supported
    return supported(url)


# ------------------------------------------------------------------------------------------------ what runs in the background
class Task:
    """A command of the agent running in its own process, with the lines it printed."""

    def __init__(self, name: str, title: str, argv: list[str], stdin: str = "", jid: str = "", opens: bool = False,
                 done=None):
        self.id, self.name, self.title, self.jid = secrets.token_hex(4), name, title, jid
        self.argv, self.stdin, self.opens, self.done = argv, stdin, opens, done
        self.started, self.ended, self.code, self.result = time.time(), 0.0, None, {}
        self.lines: deque[str] = deque(maxlen=600)
        self.stopped, self.proc = False, None
        self.taken = False  # stopped so this job could be got ready on screen, not because Ryan stopped it

    def start(self) -> "Task":
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
        for k in ("ANTHROPIC_API_KEY", "RESUME_AGENT_POINTER"):
            env.pop(k, None)
        if not self.opens:
            env["RESUME_AGENT_NO_OPEN"] = "1"
        self.proc = subprocess.Popen([sys.executable, "-m", "resume_tools", *self.argv], cwd=ROOT, env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace")
        threading.Thread(target=self._follow, daemon=True).start()
        return self

    def _follow(self) -> None:
        try:
            self.proc.stdin.write(self.stdin)
            self.proc.stdin.close()
        except OSError:
            pass
        for line in self.proc.stdout:
            line = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", line.rstrip("\r\n"))
            if line.startswith(prepare.RESULT):
                try:
                    self.result = json.loads(line[len(prepare.RESULT):])
                except ValueError:
                    pass
            else:
                self.lines.append(line)
        self.code = self.proc.wait()
        self.ended = time.time()
        if self.done:
            self.done(self)

    def stop(self) -> None:
        from .cli import _kill_tree
        self.stopped = True
        if self.proc:
            _kill_tree(self.proc)

    @property
    def running(self) -> bool:
        return not self.ended

    @property
    def last(self) -> str:
        return next((x.strip() for x in reversed(self.lines) if x.strip()), "")

    def brief(self) -> dict:
        return {"id": self.id, "name": self.name, "title": self.title, "job": self.jid, "running": self.running,
                "ok": self.code == 0 and not self.stopped and self.result.get("state") not in ("failed", "limit"),
                "stopped": self.stopped, "started": self.started, "ended": self.ended,
                "last": self.result.get("why") or self.last[:300]}


NONE, SMALL, YES = "no Claude", "a little Claude", "Claude"
# name -> (title, what it does, the command, Claude usage, group). The page can start these and nothing else.
TOOLS = {
    "refill": ("Find more jobs", "Adds the best 10 matches from the job lists and the last sweep",
               ["findjobs", "--auto", "10"], NONE, "Finding jobs"),
    "sweep": ("Sweep company boards", "Reads company job boards and career sites now, then fills the list. A few minutes",
              ["sweep", "--add"], NONE, "Finding jobs"),
    "handshake": ("Open Handshake searches", "Opens your searches. The jobs you click there join the list",
                  ["handshake"], NONE, "Finding jobs"),
    "discover": ("Find startups", "Job boards of hiring YC startups in California. Runs by itself every week",
                 ["discover"], NONE, "Finding jobs"),
    "hourly": ("Run the hourly check", "New matches, their resumes, reply drafts, reminders", ["fresh"], SMALL, "Finding jobs"),
    "night": ("Run the night job", "Prepares every job on the list and tailors the next ones with Claude. Can take hours",
              ["prep", "--refill"], YES, "Getting ready"),
    "fast": ("Make missing resumes", "Reads postings and builds resumes for every job that has none",
             ["prep", "--count", "0", "--no-write"], NONE, "Getting ready"),
    "forms": ("Read the forms again", "Which required questions your saved answers don't cover yet",
              ["formcheck"], NONE, "Getting ready"),
    "inbox": ("Check my inbox", "Reads job emails, updates statuses, lists what it can't place", ["inbox"], NONE, "Tracking"),
    "replies": ("Draft replies", "Looks for recruiter emails that need an answer and drafts one", ["replies", "--check"], SMALL, "Tracking"),
    "sync": ("Send changes to the Sheet", "Sends what could not reach the Google Sheet earlier", ["sheet", "sync"], NONE, "Tracking"),
    "strategy": ("What is working", "Reads all applications and their outcomes. Useful after about 30",
                 ["strategy"], SMALL, "Looking back"),
    "usage": ("Claude usage", "By stage and per application, last 7 days", ["usage"], NONE, "Looking back"),
    "github": ("Review my GitHub", "What a recruiter sees there, and what to fix", ["githubreview"], NONE, "Looking back"),
    "stories": ("Build interview stories", "STAR stories from your bank, matched to common questions",
                ["stories"], SMALL, "Looking back"),
    "linkedin": ("Write my LinkedIn", "Headline, About and entries that match your resumes", ["linkedin"], SMALL, "Looking back"),
    "style": ("Learn my writing style", "From your samples and your edits to drafted answers", ["writingstyle"], SMALL, "Looking back"),
    "selfcheck": ("Check for problems", "Settings, resumes, job list, interview times, form filler", ["selfcheck"], NONE, "Upkeep"),
    "doctor": ("Check the setup", "Python, LaTeX, Claude Code, the Sheet", ["doctor"], NONE, "Upkeep"),
    "model": ("Local model status", "Which model on this PC would be used", ["localllm", "status"], NONE, "Upkeep"),
}

# Settings the page may change: name -> (label, kind, group). Everything else stays in config.toml.
SETTINGS = {
    "daily_goal": ("Applications a day", "int", "Applying"),
    "unsupported_forms": ("Forms the filler can't fill", ["kit", "claude"], "Applying"),
    "show_resume": ("Open the resume PDF with each form", "bool", "Applying"),
    "check_open": ("Skip postings that have closed", "bool", "Applying"),
    "auto_skip_dealbreakers": ("Skip jobs with a deal-breaker (2+ years, MS/PhD, clearance)", "bool", "Applying"),
    "skip_while_interviewing": ("No second application while interviewing at a company", "bool", "Applying"),
    "custom_companies": ("Top-choice companies (always a tailored resume)", "list", "Resumes"),
    "preferred_companies": ("Preferred companies (ranked higher, tailored too)", "list", "Resumes"),
    "custom_model": ("Model for top choices", ["opus", "sonnet"], "Resumes"),
    "gap_model": ("Model for resumes that miss skills", ["opus", "sonnet"], "Resumes"),
    "night_custom": ("Tailored resumes a night", "int", "Resumes"),
    "chat_model": ("Chat about one application", ["sonnet", "opus"], "AI models"),
    "consult_model": ("Career advice chat", ["sonnet", "opus"], "AI models"),
    "board_model": ("Chat that changes this board", ["sonnet", "opus"], "AI models"),
    "fact_model": ("Adding a fact to your bank", ["sonnet", "opus"], "AI models"),
    "gemini_account": ("Google account for Gemini (the school one has Neon)", "text", "AI models"),
    "night_ahead": ("Claude works for this many jobs at the front (0 = all)", "int", "Resumes"),
    "reuse_custom": ("Reuse a tailored resume for a nearly identical posting", "bool", "Resumes"),
    "auto_referral": ("Draft referral messages for top choices at night", "bool", "Resumes"),
    "fresh_min_score": ("Score a new posting needs to jump the line", "float", "Finding jobs"),
    "min_fit": ("Lowest fit that enters the list (0 to 10)", "float", "Finding jobs"),
    "queue_target": ("Refill the list up to about", "int", "Finding jobs"),
    "queue_low": ("Call the list low under", "int", "Finding jobs"),
    "max_age_days": ("Oldest posting, in days", "int", "Finding jobs"),
    "use_alerts": ("Use job-alert emails", "bool", "Finding jobs"),
    "use_handshake": ("Use Handshake jobs you looked at", "bool", "Finding jobs"),
    "availability": ("Interview times to offer, like Mon-Fri 13:00-17:00", "list", "Interviews"),
    "auto_interviewprep": ("Write prep guides by itself", "bool", "Interviews"),
    "practice_push": ("Send two practice problems to your phone each morning", "bool", "Interviews"),
}


# Which AI does what, as the Tools tab shows it: (the work, who does it, why). {name} is a setting's value.
MODELS = [
    ("Finding, scoring and sorting jobs, most resumes, all checks, filling forms", "Scripts on this PC", "Free and instant. No AI is needed for it"),
    ("Reading job emails, checking postings for deal-breakers", "The model on this PC", "Free and private, so it can run every hour. It uses no plan"),
    ("Written answers, cover letters, referral and recruiter messages", "Claude Sonnet", "One short call each. Good writing at half the price of Opus"),
    ("Tailoring for your top choices", "Claude {custom_model}", "Few and important, so the stronger model plans the edits and Sonnet reviews them. A call gets the part of your bank that fits the job"),
    ("Tailoring when a resume misses skills", "Claude {gap_model}", "Many of these, so the cheaper one"),
    ("Changing one application with you", "Claude {chat_model}", "It can edit the files. Small edits, checked by script"),
    ("Talking over an application or your search for a long time", "Gemini, school account, Neon", "Uses none of your Claude plan. Google does not train on chats of a school account"),
    ("Career advice that needs your files or the web", "Claude {consult_model}", "It reads your bank, tracker and stats by itself"),
    ("Changing this board", "Claude {board_model}", "Longer code work"),
    ("General questions with nothing private in them", "Gemini, personal account (AI Plus)", "A second free allowance with longer chats. Google may use these chats, so no resumes there"),
]


def _toml(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, list):
        return "[" + ", ".join(json.dumps(x, ensure_ascii=False) for x in v) + "]"
    return json.dumps(v, ensure_ascii=False)


def set_in_toml(text: str, key: str, value) -> str:
    """config.toml with one setting changed: its other lines and comments stay. Raises ValueError rather than return
    a file that reads back differently."""
    lines, out, i, found = text.splitlines(), [], 0, False
    while i < len(lines):
        if not re.match(rf"\s*{re.escape(key)}\s*=", lines[i]):
            out.append(lines[i])
            i += 1
            continue
        end = i + 1
        while end <= len(lines):  # a list can run over several lines
            try:
                tomllib.loads("\n".join(lines[i:end]))
                break
            except tomllib.TOMLDecodeError:
                end += 1
        else:
            raise ValueError(f"the line for {key} in config.toml can't be read")
        note = re.search(r"\s+#[^\"\]]*$", lines[end - 1])
        out.append(f"{key} = {_toml(value)}" + (note.group(0) if note else ""))
        found, i = True, end
    if not found:
        out.insert(0, f"{key} = {_toml(value)}")
    new = "\n".join(out) + "\n"

    def flat(t: str) -> dict:
        d = tomllib.loads(t)
        return {**{k: v for k, v in d.items() if not isinstance(v, dict)},
                **{k: v for s in d.values() if isinstance(s, dict) for k, v in s.items()}}
    if flat(new) != {**flat(text), key: value}:
        raise ValueError("config.toml would not read back the same, so it was left alone")
    return new


# ------------------------------------------------------------------------------------------------ the board
class Board:
    """Everything the page shows and does. One per process; `turn` guards what is only in memory."""

    def __init__(self, cfg: Config, open_=None):
        from .cli import _open
        self.cfg, self.cfg_read = cfg, self._cfg_time()
        self.open = open_ or _open
        self.key = self._key()
        self.born = secrets.token_hex(4)
        self.code_time = code_time()
        self.turn = threading.RLock()
        self.bumps = 0
        self.tasks: list[Task] = []
        self.toasts: deque[dict] = deque(maxlen=30)
        self.toast_n = 0
        self.apply: dict = {}  # the application on screen: {id, stage, ...}
        self.session: dict = {"on": False, "mode": "best", "goal": 0, "done": 0, "skipped": 0, "ids": []}
        self.filler = "off"  # on | busy (kitpilot has it) | off
        self.inbox: dict = {"rows": [], "read": 0.0, "error": "", "busy": False}
        self.sheet_error = ""
        self._jobs: dict[str, tuple[float, Job | None]] = {}
        self._forms: dict[str, tuple[tuple, dict]] = {}
        self._facts: dict[str, list] = _json(cfg.jobs_dir / "board_facts.json", {})  # job id -> [files' times, facts]
        self._terms: tuple = (None, None)
        self._gaps: tuple[str, dict] = ("", {})
        self._pictures: dict[tuple, list[bytes]] = {}  # (PDF, its time) -> its pages as PNG
        self._drawing = threading.Lock()
        self._last_seen = time.time()
        self._records: queue.Queue = queue.Queue()
        self._sending = threading.Lock()
        self.quit = threading.Event()
        self.behind = 0  # commits on GitHub that this copy does not have yet
        self.updater = None  # the window that is installing them

    # ---------------- files of its own
    def _key(self) -> str:
        p = self.cfg.jobs_dir / "board_key.txt"
        key = _read(p).strip()
        if len(key) < 20:
            key = secrets.token_urlsafe(24)
            write_atomic(p, key)
        return key

    @property
    def notes_p(self) -> Path:
        return self.cfg.jobs_dir / "board.json"

    def notes(self) -> dict:
        """What only the board keeps: notes and next dates per application, and its own two switches."""
        d = _json(self.notes_p, {})
        return {"apps": d.get("apps") or {}, "write": d.get("write", True), "mode": d.get("mode") or "best",
                "fair": d.get("fair") or {}, "hn_gone": d.get("hn_gone") or []}

    def change_notes(self, change) -> None:
        with Store(self.cfg).locked():
            d = self.notes()
            change(d)
            write_atomic(self.notes_p, json.dumps(d, indent=1, ensure_ascii=False))
        self.bump()

    @staticmethod
    def _cfg_path() -> Path:
        return Path(os.environ.get("RESUME_AGENT_CONFIG", ROOT / "config.toml"))

    def _cfg_time(self) -> float:
        return _mtime(self._cfg_path())

    def fresh_cfg(self) -> Config:
        """The settings, read again when config.toml changed. A file with a mistake keeps the last good ones."""
        now = self._cfg_time()
        if now != self.cfg_read:
            self.cfg_read = now
            try:
                self.cfg = load_config()
            except SystemExit as e:
                self.toast(f"config.toml has a mistake, so the old settings stay: {e}", "fix")
        return self.cfg

    # ---------------- telling the page
    def bump(self) -> None:
        self.bumps += 1

    def toast(self, text: str, tone: str = "go", undo: dict | None = None) -> None:
        with self.turn:
            self.toast_n += 1
            self.toasts.append({"n": self.toast_n, "text": text, "tone": tone, "undo": undo})
        self.bump()

    # ---------------- reading
    def jobs(self) -> dict[str, Job]:
        """id -> job of every folder. job.json is read again only when it changed."""
        store, seen, out = Store(self.cfg), set(), {}
        try:
            entries = [e for e in os.scandir(self.cfg.resumes_dir) if e.is_dir()]
        except OSError:
            entries = []
        for e in entries:
            t = _mtime(os.path.join(e.path, "job.json"))
            if not t:
                continue
            seen.add(e.path)
            have = self._jobs.get(e.path)
            if not have or have[0] != t:
                have = (t, store.load_job(Path(e.path)))
                self._jobs[e.path] = have
            if have[1]:
                out[have[1].id] = have[1]
        for gone in set(self._jobs) - seen:
            self._jobs.pop(gone, None)
        return out

    def version(self) -> str:
        """Changes whenever something the page shows did."""
        j, d = self.cfg.jobs_dir, self.cfg.data_dir
        files = [j / n for n in ("queue.csv", "applied.csv", "history.jsonl", "current.json", "prep.json", "interviews.json",
                                 "contacts.csv", "practice.json", "overnight.md", "overnight_shown.md", "fresh_new.md",
                                 "selfcheck.json", "sheet_outbox.jsonl", "push.json", "board.json", "interview_log.md",
                                 "userscript.json", "whoishiring.json", "replies")]
        files += [d / "application_answers.md", d / "company_rules.md", self._cfg_path()]
        times = [_mtime(p) for p in files]
        try:
            with os.scandir(self.cfg.resumes_dir) as it:
                times += [_mtime(os.path.join(e.path, "job.json")) for e in it]
        except OSError:
            pass  # no folder yet, or it can't be read right now: jobs() shows none then
        seen = [self.bumps, date.today().isoformat(), datetime.now().hour, times]
        return hashlib.sha1(json.dumps(seen).encode()).hexdigest()[:16]

    def _form_sig(self, job: Job) -> tuple:
        return tuple(_mtime(p) for p in (job.folder / "form_check.json", job.folder / "job.json", job.folder / "notes.md",
                                         self.cfg.data_dir / "application_answers.md"))

    def forms(self, jobs: list[Job]) -> bool:
        """Compare the forms already read with today's saved answers (no network). True when something changed."""
        from . import formcheck
        changed = False
        for job in jobs:
            sig = self._form_sig(job)
            if self._forms.get(job.id, (None,))[0] == sig:
                continue
            try:
                res = formcheck.current(self.cfg, job) or {}
            except Exception:  # noqa: BLE001 - one odd form must not empty the page
                res = {}
            slim = {"open": res.get("open") or [], "optional": res.get("optional") or [], "read": "form" in res,
                    "unreadable": res.get("unreadable", "")}
            self._forms[job.id] = (sig, slim)
            changed = True
        return changed

    def facts(self, jobs: list[Job], budget: float = 0.6) -> bool:
        """Pay and skills of each posting. A posting takes some hundredths of a second, so this stops after `budget`
        seconds, keeps what it has on disk, and goes on the next time. True when something changed."""
        from .cli import job_skills, skill_terms
        from .screen import pay_range
        bank, changed = _mtime(self.cfg.data_dir / "experience_bank.md"), False
        if self._terms[0] != bank:
            self._terms = (bank, skill_terms(load_project(self.cfg)))
        until = time.time() + budget
        for job in jobs:
            tex = next(iter(sorted(job.folder.glob("*_Resume_*.tex"))), None)
            sig = [_mtime(job.folder / "posting.md"), _mtime(tex) if tex else 0, bank]
            if not sig[0] or self._facts.get(job.id, (None,))[0] == sig:
                continue
            if time.time() > until:
                break
            text = _read(job.folder / "posting.md")
            skills = job_skills(text, _read(tex) if tex else "", self._terms[1])
            self._facts[job.id] = [sig, {"pay": pay_range(text), "skills": skills, "resume": bool(tex)}]
            changed = True
        if changed:
            write_atomic(self.cfg.jobs_dir / "board_facts.json", json.dumps(self._facts, ensure_ascii=False))
        return changed

    def prepared(self) -> list[Job]:
        """Jobs on the list with a resume and an unfilled form, in list order (formcheck.prepared, from the cache)."""
        jobs = self.jobs()
        rows = [jobs.get(r["id"]) for r in Store(self.cfg).queue()]
        return [j for j in rows if j and "resume" in j.steps and "application" not in j.steps
                and j.status not in ("applied", "skipped")]

    def rows(self) -> list[dict]:
        """The job list, best first, with what decides whether to open a job now."""
        cfg, store = self.cfg, Store(self.cfg)
        jobs, pf, applied = self.jobs(), load_project(cfg), store.applied()
        from . import contacts as C
        from . import handshake
        people = C.load(cfg)
        alumni = [v.get("company", k) for k, v in handshake._load(handshake._paths(cfg)[2], {}).items()]
        ruled = [n for r in parse_rules(pf.rules) for n in r.names]
        done = {r["id"] for r in applied}
        top = cfg.custom_companies + cfg.preferred_companies
        cache: dict[str, dict] = {}

        def about(company: str) -> dict:
            if company not in cache:
                notes = store.rule_blocks(company, pf.rules) if any(same_company(company, n) for n in ruled) else []
                cache[company] = {
                    "rule": next((n for n in notes if n.startswith(("BLOCKED", "CAP REACHED", "LIMIT REACHED"))), ""),
                    "people": sum(same_company(p.get("company", ""), company) for p in people),
                    "alumni": any(same_company(a, company) for a in alumni),
                    "top": any(same_company(company, c) for c in top),
                    "before": [{"role": a.get("role", ""), "status": a.get("status") or "Applied",
                                "date": a.get("date_applied", "")} for a in applied
                               if same_company(a.get("company", ""), company)]}
                cache[company]["lately"] = sum((_days(b["date"]) or 0) <= CROWD_DAYS for b in cache[company]["before"] if b["date"])
            return cache[company]
        out = []
        for r in store.queue():
            if r["id"] in done:
                continue
            job = jobs.get(r["id"])
            job = job if job and job.status in ("in_progress", "parked") else None
            steps = job.steps if job else {}
            form = self._forms.get(r["id"], (None, {}))[1]
            facts = self._facts.get(r["id"], (None, {}))[1]
            skills = facts.get("skills") or {}
            flags = [f.strip() for f in (r.get("flags") or "").split(";") if f.strip()]
            out.append({
                "id": r["id"], "company": job.company if job else r["company"], "role": job.role if job else r["role"],
                "location": r.get("location", ""), "url": r.get("url", ""), "score": round(effective_score(r), 1),
                "base": (job.base if job and job.base else r.get("base_hint", "")).split(" ")[0], "source": r.get("source", ""),
                "posted": (r.get("date_posted") or "")[:10], "added": (r.get("date_added") or "")[:10], "flags": flags,
                "reason": r.get("reason", ""), "site": site(r.get("url", "")), "auto": fills_itself(r.get("url", "")),
                "resume": "" if "resume" not in steps else "tailored" if "+custom" in (job.mode or "") else "fast",
                "posting": "posting" in steps, "filled": "application" in steps, "read": bool(form.get("read")),
                "open": len(form.get("open") or []), "named": added.known(r["company"]) or bool(job and added.known(job.company)),
                "marked": "custom" in flags, "pay": facts.get("pay", ""), "asked": sum(map(len, skills.values())),
                "has": len(skills.get("shown") or []) + len(skills.get("hidden") or []), **about(r["company"])})
        return out

    def applications(self) -> list[dict]:
        kept, jobs, out = self.notes()["apps"], self.jobs(), []
        sheet = _json(self.cfg.jobs_dir / "sheet_notes.json", {})
        for r in Store(self.cfg).applied():
            mine, status = kept.get(r["id"], {}), (r.get("status") or "Applied").strip() or "Applied"
            age, nudged = _days(r.get("date_applied", "")), _days(mine.get("nudged", ""))
            quiet = (age is not None and FOLLOW_FROM <= age <= FOLLOW_TO and status.lower() in ("applied", "no response")
                     and (nudged is None or nudged >= NUDGE_REST))
            job = jobs.get(r["id"])
            out.append({"id": r["id"], "company": r.get("company", ""), "role": r.get("role", ""), "status": status,
                        "date": (r.get("date_applied") or "")[:10], "age": age, "location": r.get("location", ""),
                        "url": r.get("url", ""), "base": r.get("base", ""), "source": r.get("source", ""),
                        "mode": r.get("mode", ""), "follow": quiet, "next": mine["next"] if "next" in mine else sheet.get(r["id"], {}).get("day", "")[:10],
                        "notes": mine.get("notes") or [], "sheet": sheet_only(sheet.get(r["id"], {}), mine.get("notes") or []),
                        "folder": bool(job)})
        out.sort(key=lambda a: a["date"], reverse=True)
        return out

    def interviews(self) -> list[dict]:
        from . import interview as I
        out = []
        for e in I.load(self.cfg):
            at, up = I.due_at(e), e["status"] == "upcoming"
            guide = self._inside(e.get("guide"))
            out.append({"n": e["n"], "company": e["company"], "role": e.get("role", ""), "stage": e["stage"], "kind": e["kind"],
                        "platform": e.get("platform", ""), "at": at.isoformat(timespec="minutes") if at else "",
                        "guess": bool(e.get("deadline_guess")) and e["kind"] == "oa", "status": e["status"],
                        "doubt": I.doubt(e) if up else "", "guide": bool(guide), "debrief": bool(e.get("debrief")),
                        "job": e.get("job_id", ""), "over": bool(up and at and at < datetime.now()),
                        "email": (e.get("email") or "")[:3000]})
        out.sort(key=lambda e: (e["status"] != "upcoming", e["at"] or "9999"))
        return out

    def _inside(self, path: str | None) -> Path | None:
        """A file the agent wrote, or None: a path in a file is not a reason to read the rest of the disk."""
        if not path:
            return None
        p = Path(path)
        p = (p if p.is_absolute() else ROOT / p).resolve()
        ours = (self.cfg.jobs_dir.resolve(), self.cfg.resumes_dir.resolve())
        return p if p.is_file() and any(p.is_relative_to(d) for d in ours) else None

    def reply_drafts(self) -> list[dict]:
        from . import replies
        out = []
        for f in replies.pending_files(self.cfg):
            text = _read(f)
            m = re.match(r"# Reply to (.*?)(?:\s*\(([^()]*(?:\([^()]*\))?[^()]*)\))?\s*\nTheir email: \"(.*)\"\s*\n", text)
            body = text[m.end():].strip() if m else text
            to = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", m.group(1)) if m else None
            company, _, stage = (m.group(2) or "").rpartition(", ") if m else ("", "", "")
            out.append({"name": f.name, "to": to.group(0) if to else "", "who": m.group(1) if m else f.stem,
                        "company": company or f.stem.split("_", 1)[-1], "stage": stage,
                        "subject": "Re: " + re.sub(r"^(re:\s*)+", "", m.group(3), flags=re.I) if m else "",
                        "body": body, "date": f.name[:10], "days": _days(f.name[:10])})
        return out

    def questions(self) -> list[dict]:
        """Open form questions over all prepared jobs, the most asked first (formcheck.grouped)."""
        from . import formcheck
        from .autofill import job_in_us
        results, names, in_us = [], [], []
        for job in self.prepared():
            form = self._forms.get(job.id, (None, {}))[1]
            if form.get("read"):
                results.append({"company": job.company, "role": job.role, "result": form})
                names.append(job.company)
                in_us.append(job_in_us(job.location))
        out = []
        for g in formcheck.grouped(results):
            who = [i for i, r in enumerate(results)
                   if any(x["q"] == g["q"] for x in r["result"]["open"] + r["result"]["optional"])]
            asked, options = [names[i] for i in who], [o for o in g["options"] if o][:60]
            alike = formcheck.alike(g["q"], tuple(asked), all(in_us[i] for i in who)) if g["kind"] == "save" else ""
            if alike and not options:
                alike += " (typed)"  # a choice from a dropdown is never written into a text box
            out.append({"q": g["q"], "type": g["type"], "options": options, "kind": g["kind"],
                        "required": g["required"], "jobs": g["jobs"], "his": g["his"], "no_match": g["no_match"],
                        "why": g.get("why", ""), "alike": alike, "companies": list(dict.fromkeys(asked))[:6]})
        return out

    def skipped(self, jobs_listed: set[str]) -> list[dict]:
        out, seen, applied = [], set(), {a["id"] for a in Store(self.cfg).applied()}
        jobs = self.jobs()
        for h in reversed(Store(self.cfg).history()):
            jid = h.get("id", "")
            if h.get("event") != "skipped" or not jid or jid in seen:
                continue
            seen.add(jid)
            if jid in jobs_listed or jid in applied:
                continue
            job = jobs.get(jid)
            out.append({"id": jid, "company": h.get("company") or (job.company if job else ""), "role": h.get("role") or (job.role if job else ""),
                        "reason": h.get("reason", ""), "url": h.get("url") or (job.url if job else ""), "time": h.get("time", "")[:10]})
            if len(out) == 150:
                break
        return out

    def funnel(self, rows: list[dict]) -> dict:
        """How far applications got (the furthest stage each one reached, not where it ended), and the days until a
        first answer, where the day is known."""
        from . import interview as I
        rank = {"online assessment": 1, "recruiter screen": 2, "technical interview": 3, "final round": 4, "offer": 5, "accepted": 5}
        far = {r["id"]: rank.get((r.get("status") or "").strip().lower(), 0) for r in rows}
        sent, first = {r["id"]: r.get("date_applied", "") for r in rows}, {}
        for h in Store(self.cfg).history():
            jid = h.get("id")
            if h.get("event") == "status" and jid in far:
                status = str(h.get("status", "")).lower()
                far[jid] = max(far[jid], rank.get(status, 0))
                if status not in ("applied", "no response", "withdrawn"):
                    first.setdefault(jid, h.get("time", ""))
        for e in I.load(self.cfg):
            if e.get("job_id") in far and e["status"] != "cancelled":
                far[e["job_id"]] = max(far[e["job_id"]], rank.get(e["stage"].lower(), 0))
        waits = sorted(a - b for jid, t in first.items() if (a := _days(sent[jid])) is not None and (b := _days(t)) is not None and a >= b)
        names = ["Applied", "Any step forward", "Recruiter screen or further", "Technical interview or further", "Final round or further", "Offer"]
        return {"steps": [{"name": n, "n": sum(v >= k for v in far.values())} for k, n in enumerate(names)],
                "answers": len(waits), "median": waits[len(waits) // 2] if waits else None}

    def insights(self) -> dict:
        from .cli import outcome, outcome_tables
        rows, today = Store(self.cfg).applied(), date.today()
        per_day = {(today - timedelta(days=n)).isoformat(): 0 for n in range(59, -1, -1)}
        for r in rows:
            d = (r.get("date_applied") or "")[:10]
            if d in per_day:
                per_day[d] += 1
        count = lambda bs: {k: bs.count(k) for k in ("positive", "rejected", "silent", "waiting")}
        from . import contacts as C
        inside = [c["company"] for c in C.load(self.cfg) if c.get("status") in ("replied", "referred")]
        tables = outcome_tables(rows, today) if rows else []
        if rows and inside:
            split: dict[str, list] = {"Someone there answered you": [], "Nobody inside": []}
            for r in rows:
                split["Someone there answered you" if any(same_company(r.get("company", ""), x) for x in inside) else "Nobody inside"].append(outcome(r, today))
            tables.insert(0, ("With and without a person inside", sorted(split.items(), key=lambda kv: -len(kv[1]))))
        return {"days": list(per_day.items()), "total": len(rows), "outcomes": count([outcome(r, today) for r in rows]),
                "tables": [{"title": t, "rows": [{"name": g, **count(bs), "all": len(bs)} for g, bs in groups]}
                           for t, groups in tables],
                "gaps": self._gaps[1], "funnel": self.funnel(rows)}

    def find_gaps(self) -> None:
        """Skill gaps over the last 100 postings: a few seconds of reading, so once a day and in the background."""
        today = date.today().isoformat()
        if self._gaps[0] == today:
            return
        from .cli import skill_gaps
        n, lack, hidden = skill_gaps(self.cfg)
        self._gaps = (today, {"n": n, "lack": lack, "hidden": hidden})
        self.bump()

    def look_at_hn(self, force: bool = False) -> None:
        """Hacker News' hiring thread, once a day while the page is open. Without internet the last copy stays."""
        before = people.hn_load(self.cfg.jobs_dir).get("read")
        try:
            if people.hn_refresh(self.cfg.jobs_dir, force).get("read") != before:
                self.bump()
        except Exception as e:  # noqa: BLE001
            if force:
                raise Refuse(f"Hacker News did not answer ({type(e).__name__}). Try again later.") from None

    def startups(self, rows: list[dict], apps: list[dict], contacts: list[dict]) -> dict:
        """The hiring thread's posts, without companies he ruled out, wrote to or put away."""
        d, gone = people.hn_load(self.cfg.jobs_dir), set(self.notes()["hn_gone"])
        ruled = [n for r in parse_rules(_read(self.cfg.data_dir / "company_rules.md")) for n in r.names]
        met = [c["company"] for c in contacts if (c.get("status") or "new") != "new"] + [a["company"] for a in apps]
        out = [r for r in d.get("rows") or [] if r["id"] not in gone and not any(same_company(r["company"], x) for x in ruled + met)]
        return {"title": d.get("title", ""), "of": d.get("of", 0), "read": d.get("read", 0), "rows": out[:60]}

    def fair(self, rows: list[dict], apps: list[dict], contacts: list[dict]) -> dict:
        f = self.notes()["fair"]
        return {"name": f.get("name", ""), "date": f.get("date", ""), "of": len(f.get("names") or []),
                "rows": people.fair(f.get("names") or [], rows, apps, contacts)} if f else {}

    def problems(self) -> list[dict]:
        """What is wrong right now, with what to do about it."""
        from . import selfcheck
        out = []
        for p in _json(self.cfg.jobs_dir / "selfcheck.json", {}).get("problems") or []:
            out.append({"what": p.get("what", ""), "fix": p.get("fix", "")})
        sh = Sheet(Store(self.cfg))
        if not sh.connected:
            out.append({"what": "The Google Sheet is not connected. Everything is saved on this PC until it is", "fix": "HOW_TO_USE.md, section 8"})
        elif self.sheet_error:
            out.append({"what": f"The Google Sheet did not take the last change: {self.sheet_error}", "fix": "", "tool": "sync"})
        for p in selfcheck.userscript(self.cfg):
            out.append({"what": p["what"], "fix": "", "act": "install_filler"})
        return out

    def todo(self, rows: list[dict], state: dict) -> list[dict]:
        """What needs Ryan besides applying, the most urgent first. Each has one button."""
        out = []
        add = lambda tone, what, why, button, **go: out.append({"tone": tone, "what": what, "why": why, "button": button, **go})
        now = datetime.now()
        for r in state["replies"]:
            old = (r["days"] or 0) > 3
            add("fix" if r["days"] else "you", f"{'Look at' if old else 'Send'} your reply to {r['company']}",
                f"{r['stage'] or 'Recruiter email'}. " + (f"The draft is {r['days']} days old: check its dates before you send it, or put it away"
                                                          if old else "The draft is ready; answer within a day"), "Read it", view="messages")
        for e in state["interviews"]:
            if e["status"] != "upcoming":
                continue
            at = datetime.fromisoformat(e["at"]) if e["at"] else None
            oa = e["kind"] == "oa"
            if e["over"]:
                add("you", f"How did {e['company']} go?", f"{e['stage']}. Five minutes now makes the next guide better",
                    "Write it down", view="interviews", n=e["n"])
            elif not at:
                add("you", f"{e['company']}: {'when is the assessment due' if oa else 'when is the interview'}?",
                    "Without a time there are no reminders", "Set it", view="interviews", n=e["n"])
            elif at - now < timedelta(days=14):
                left = at - now
                add("fix" if left < timedelta(days=2) else "you", f"{e['company']}: {e['stage']}",
                    ("Due " if oa else "") + ("in " + (f"{int(left.total_seconds() // 3600)} hours" if left < timedelta(days=2) else f"{left.days} days"))
                    + (". The prep guide is ready" if e["guide"] else ". The prep guide is still to be written"),
                    "Prepare", view="interviews", n=e["n"])
        if n := len(state["inbox"]["rows"]):
            add("you", f"{n} job email{'s' if n > 1 else ''} to place", "The inbox check could not tell what they mean", "Look", view="messages")
        ask = [q for q in state["questions"] if q["kind"] == "save" and q["required"]]
        if n := len(state["typed"]):
            add("you", f"Keep {n} answer{'s' if n > 1 else ''} you typed on a form?", "Later forms can fill them in for you", "Look", view="answers")
        held = sum(1 for r in rows if r["open"])
        if ask and held:
            add("you", f"Answer {len(ask)} form question{'s' if len(ask) > 1 else ''}",
                f"{held} prepared application{'s' if held > 1 else ''} ask them. Each answer is saved for every later form", "Answer", view="answers")
        if n := sum(1 for r in rows if not r["named"]):
            add("you", f"{n} job{'s' if n > 1 else ''} without a company name", "No resume is made until it has one", "Name", view="jobs", filter="unnamed")
        due = [a for a in state["apps"] if a["follow"]]
        if due:
            add("idle", f"{len(due)} application{'s' if len(due) > 1 else ''} worth a nudge",
                "Quiet for one to three weeks: " + ", ".join(dict.fromkeys(a["company"] for a in due[:4])), "Follow up", view="tracker", filter="follow")
        old = [a for a in state["apps"] if a["status"] == "Applied" and (a["age"] or 0) >= SILENT_AFTER]
        if old:
            add("idle", f"{len(old)} application{'s' if len(old) > 1 else ''} silent for {SILENT_AFTER} days",
                "Few answers come after that. Close them, so the tracker shows what is still alive", "Look", view="tracker", filter="silent")
        from . import contacts as C
        for c in C.due(self.cfg)[:3]:
            add("idle", f"No answer from {c['name']}", f"You asked about {c['company']} {c['age']} days ago. One short nudge, then let it go",
                "Open", view="people")
        fair = state["fair"]
        if fair and (left := -(_days(fair["date"]) if _days(fair["date"]) is not None else 99)) in range(15):
            n = sum(1 for f in fair["rows"] if f["points"] >= 1)
            add("fix" if left < 2 else "you", f"{fair['name'] or 'Career fair'} " + ("today" if not left else "tomorrow" if left == 1 else f"in {left} days"),
                f"{n} of {fair['of']} employers match your list. Bring printed resumes" if fair["of"] else "Paste the employer list to see where to go first",
                "Plan it", view="people")
        plan = state["plan"]
        if plan["today"]:
            add("idle", f"Write to {len(plan['today'])} {'more ' if plan['done'] else ''}{'person' if len(plan['today']) == 1 else 'people'} today",
                "Referred people get far more interviews than online applicants: " + ", ".join(p["company"] for p in plan["today"]), "See who", view="people")
        for a in state["apps"]:
            if a["next"] and a["next"] <= date.today().isoformat() and a["status"].lower() not in CLOSED:
                add("you", f"{a['company']}: you set today as the next step", a["notes"][-1]["text"][:90] if a["notes"] else a["role"],
                    "Open", view="tracker", id=a["id"])
        return out

    def practice(self) -> dict:
        from . import practice as P
        from .cli import practice_focus
        focus = practice_focus(self.cfg)
        picks, log = P.today(self.cfg, focus), P._state(self.cfg).get("log", {})
        today = date.today().isoformat()
        items = []
        for slug in picks:
            pat, title, diff = P._all().get(slug, ("other", slug.replace("-", " ").title(), "M"))
            done = next((h for h in reversed(log.get(slug, {}).get("history") or []) if h.get("date") == today), None)
            items.append({"slug": slug, "title": title, "level": {"E": "easy", "M": "medium", "H": "hard"}[diff],
                          "pattern": pat, "link": P.link(slug), "done": done["result"] if done else ""})
        return {"today": items, "focus": focus[:5], "stats": [{"name": p, "tried": a, "clean": c, "of": t} for p, a, c, t in P.stats(self.cfg)]}

    def settings(self) -> list[dict]:
        return [{"key": k, "label": label, "kind": "pick" if isinstance(kind, list) else kind,
                 "options": kind if isinstance(kind, list) else [], "group": group, "value": getattr(self.cfg, k)}
                for k, (label, kind, group) in SETTINGS.items()]

    def state(self) -> dict:
        """Everything the page shows, in one answer."""
        from . import contacts as C
        from . import interview as I
        from . import notify, typed
        from .cli import app_email, saved_answers, today_count
        cfg = self.fresh_cfg()
        store, notes = Store(cfg), self.notes()
        sh, j = Sheet(store), cfg.jobs_dir
        v = self.version()  # before reading: a change while reading shows up in the next pulse
        rows = self.rows()
        s = {"v": v, "today": date.today().isoformat(), "goal": cfg.daily_goal, "done": today_count(store), "jobs": rows,
             "skipped": self.skipped({r["id"] for r in rows}), "apps": self.applications(), "interviews": self.interviews(),
             "replies": self.reply_drafts(), "inbox": {k: self.inbox[k] for k in ("rows", "read", "error", "busy")},
             "contacts": C.load(cfg), "contact_states": C.STATUSES, "answers": [{"q": q, "a": a} for q, a in saved_answers(cfg)], "places": self.places(),
             "typed": typed.offers(cfg), "questions": self.questions(), "practice": self.practice(), "insights": self.insights(), "statuses": STATUSES,
             "stages": ["Online Assessment", "Recruiter Screen", "Technical Interview", "Final Round"],
             "asked": [{"company": c, "stage": st, "date": d, "q": q} for c, st, d, q in I.question_log(cfg)][-200:],
             "overnight": (_read(j / "overnight.md") or _read(j / "overnight_shown.md")).strip(),
             "fresh": [x[2:] for x in _read(j / "fresh_new.md").splitlines() if x.startswith("- ")][-12:],
             "problems": self.problems(), "settings": self.settings(), "write": notes["write"], "mode": notes["mode"],
             "sheet": {"on": sh.connected, "url": sh.sheet_url, "waiting": sum(x.get("action") != "queue" for x in sh.pending())},
             "email": app_email(cfg), "phone": bool(notify.conf(cfg).get("topic")), "claude": bool(shutil.which("claude")),
             "rules": [{"kind": r.kind, "names": r.names, "reason": r.reason, "until": r.until.isoformat() if r.until else ""}
                       for r in parse_rules(_read(cfg.data_dir / "company_rules.md"))],
             "runs": {"hour": _mtime(j / "fresh.log"), "night": _mtime(j / "prep.log")},
             "tools": [{"name": k, "title": t, "about": d, "claude": c, "group": g} for k, (t, d, _, c, g) in TOOLS.items()],
             "models": [{"work": w, "who": who.format(**{k: str(getattr(cfg, k)).capitalize() for k in ("custom_model", "gap_model", "chat_model", "consult_model", "board_model")}),
                         "why": why} for w, who, why in MODELS],
             "gemini": cfg.gemini_account, "startup": startup_link().exists() if os.name == "nt" else False, "goal_low": len(rows) < cfg.queue_low}
        name = re.sub(r"\s*\(.*$", "", next((a["a"] for a in s["answers"] if a["q"].lower() in ("name", "full name")), ""))
        s["plan"] = people.plan(rows, s["apps"], s["contacts"], name)
        s["startups"], s["fair"] = self.startups(rows, s["apps"], s["contacts"]), self.fair(rows, s["apps"], s["contacts"])
        s["todo"] = self.todo(rows, s)
        return s

    def pulse(self) -> dict:
        """The small answer the page asks for every two seconds."""
        self._last_seen = time.time()
        self.fresh_cfg()
        with self.turn:
            view = dict(self.apply)
            task = next((t for t in self.tasks if t.id == view.get("task")), None)
            if task:
                view.update(line=task.last[:200], since=task.started)
            return {"v": self.version(), "born": self.born, "apply": view, "session": {k: v for k, v in self.session.items() if k not in ("ids", "passed")},
                    "tasks": [t.brief() for t in self.tasks[-25:]], "toasts": list(self.toasts), "filler": self.filler,
                    "update": code_time() > self.code_time, "newer": self.behind > 0, "updating": self.updater is not None}

    def job_view(self, jid: str) -> dict:
        """One job in full: posting, checks, answers for its form, everything written for it."""
        from . import contacts as C
        from . import formcheck
        from .autofill import STATE, build_plan
        from .cli import match_answer, outdated_resume, saved_answers
        from .handshake import alumni_at
        from .screen import pay_range
        cfg, store = self.cfg, Store(self.cfg)
        job = self.jobs().get(jid)
        row = next((r for r in store.queue() if r["id"] == jid), None)
        done = next((a for a in store.applied() if a["id"] == jid), None)
        if not (job or row or done):
            raise Refuse("That job is not on the list any more.")
        base = row or done or {}
        company = job.company if job else base.get("company", "")
        out = {"id": jid, "company": company, "role": job.role if job else base.get("role", ""), "url": (job.url if job else "") or base.get("url", ""),
               "location": (job.location if job else "") or base.get("location", ""), "listed": bool(row), "applied": bool(done),
               "status": (done or {}).get("status", ""), "docs": [], "form": [], "unreadable": "", "check": [], "pay": "",
               "people": [{k: c.get(k, "") for k in ("n", "name", "role", "how", "status", "link", "email")} for c in C.at(cfg, company)],
               "alumni": alumni_at(cfg, company)[:8], "rules": store.rule_blocks(company, load_project(cfg).rules),
               "history": [{"time": h.get("time", "")[:16], "event": h.get("event", ""), "why": h.get("reason") or h.get("why") or ""}
                           for h in store.history() if h.get("id") == jid][-12:]}
        if not job:
            return out
        f = job.folder
        posting, live = _read(f / "posting.md"), self.apply if self.apply.get("id") == jid else {}
        out.update(posting=posting, pay=pay_range(posting) if posting else "", resume=job.pdf.exists(), cover=job.cover_pdf.exists(),
                   resume_name=job.pdf.name, resume_path=str(job.pdf), cover_path=str(job.cover_pdf), mode=job.mode, base=job.base,
                   skills=self._skills(job), sent=_json(f / "sent_answers.json", {}), old=outdated_resume(cfg, job), notes=job.notes, step=job.next_step,
                   check=[x[2:] for x in _read(f / "screen.md").splitlines() if x.startswith("- ")])
        titles = {"notes.md": "Resume notes", "cover_letter.txt": "Cover letter", "referral.md": "Referral messages",
                  "thank_you.md": "Thank-you notes", "negotiation.md": "Negotiation plan", "asked.md": "Questions you asked",
                  "form_questions.md": "The form's questions"}
        for p in sorted(f.glob("*.*")):
            title = titles.get(p.name) or (p.stem.replace("_", " ").capitalize() if re.match(
                r"(outreach|thank_you|debrief|prep_guide|mock_feedback)_.*\.md$", p.name) else "")
            if title:
                out["docs"].append({"name": p.name, "title": title, "text": _read(p, 80_000)})
        saved = formcheck.saved(job) or {}
        if saved.get("url") == job.url and saved.get("form"):
            try:
                plan = build_plan(cfg, job, saved["form"], None, {}, log=lambda *_: None)
            except Exception:  # noqa: BLE001 - the page still shows the rest
                plan = {"fills": []}
            fills = {x["id"]: x for x in plan["fills"]}
            for q in saved["form"]:
                x = fills.get(q["id"], {})
                a = x.get("value") or x.get("option") or x.get("type_text") or ("Checked" if x.get("check") else "") or (
                    {"resume": "Your resume", "cover": "Your cover letter"}.get(x.get("file"), "") if x.get("file") else "")
                out["form"].append({"q": q.get("q") or q.get("label", ""), "a": a if isinstance(a, str) else str(a), "required": bool(q.get("required")),
                                    "draft": bool(x.get("draft"))})
        else:
            answers = saved_answers(cfg)
            for line in _read(f / "form_questions.md").splitlines():
                if line.startswith("- "):
                    out["form"].append({"q": line[2:], "a": match_answer(line, answers), "required": True, "draft": False})
            out["unreadable"] = saved.get("unreadable", "")
        put = STATE.given.get(jid) if live.get("stage") == "filled" else None
        if put:  # what the filler really put on the page, and what it left
            asked = {x["q"]: x for x in out["form"]}
            out["form"] = [{"q": q, "a": a, "required": asked.get(q, {}).get("required", False), "draft": asked.get(q, {}).get("draft", False)}
                           for q, a in put.items()] + [x for q, x in asked.items() if q not in put]
        notes = _read(f / "notes.md")
        out.update(checked=out["resume"] and "resume" in job.steps, fills=fills_itself(job.url), resume_time=_mtime(job.pdf), cover_time=_mtime(job.cover_pdf),
                   pages=self.pages(job.pdf), cover_pages=self.pages(job.cover_pdf))
        out["story"] = story.tell(out, notes, next((a for a in self.applications() if a["id"] == jid), None) if done else None, live)
        return out

    def pages(self, pdf: Path) -> int:
        return len(self.pictures(pdf)) if pdf.exists() else 0

    def pictures(self, pdf: Path) -> list[bytes]:
        """Each page of a PDF as a PNG: a picture shows at once and stays put while the page around it changes."""
        key = (str(pdf), _mtime(pdf))
        if key not in self._pictures:
            pages: list[bytes] = []
            try:
                import io

                import pypdfium2
                with self._drawing:  # pdfium works for one thread at a time
                    doc = pypdfium2.PdfDocument(pdf.read_bytes())
                    try:
                        for i in range(min(len(doc), 3)):
                            buf = io.BytesIO()
                            doc[i].render(scale=1.9).to_pil().convert("L").save(buf, "PNG", compress_level=2)
                            pages.append(buf.getvalue())
                    finally:
                        doc.close()
            except Exception:  # noqa: BLE001 - no picture: the page links the PDF instead
                pages = []
            while len(self._pictures) > 40:
                self._pictures.pop(next(iter(self._pictures)))
            self._pictures[key] = pages
        return self._pictures[key]

    def _skills(self, job: Job) -> dict:
        self.facts([job])
        got = self._facts.get(job.id, (None, {}))[1]
        return {**got.get("skills", {}), "resume": got.get("resume", False)} if got else {}

    def doc(self, kind: str, n: str) -> dict:
        """A longer text the page opens: a prep guide, the interview stories, the latest strategy."""
        from . import interview as I
        if kind == "guide":
            e = I.get(self.cfg, n) if n.isdigit() else None
            p = self._inside((e or {}).get("guide"))
            if not p:
                raise Refuse("That guide is not written yet.")
            return {"title": f"{e['company']}: {e['stage']}", "text": _read(p, 400_000)}
        if kind == "stories":
            text = _read(self.cfg.data_dir / "story_bank.md", 400_000)
        elif kind == "strategy":
            newest = max(self.cfg.jobs_dir.glob("strategy_*.md"), default=None)
            text = _read(newest) if newest else ""
        elif kind == "task":
            t = next((t for t in self.tasks if t.id == n), None)
            if not t:
                raise Refuse("That run is no longer kept.")
            return {"title": t.title, "text": "\n".join(t.lines), "plain": True, "running": t.running}
        else:
            raise Refuse("There is no such page.")
        if not text:
            raise Refuse("Nothing has been written there yet.")
        return {"title": {"stories": "Interview stories", "strategy": "What is working"}[kind], "text": text}

    def pdf(self, jid: str, which: str) -> Path | None:
        job = self.jobs().get(jid)
        p = {"resume": job.pdf, "cover": job.cover_pdf}.get(which) if job else None
        return self._inside(str(p)) if p else None

    # ---------------- chats
    def chat_text(self, who: str, kind: str, jid: str = "", wish: str = "") -> str:
        """The background a chat starts with (chats.py)."""
        if kind == "job":
            view, job = self.job_view(jid), self.jobs().get(jid)
            if not job:
                raise Refuse("That job has no folder yet. Press Prepare or Apply first.")
            resume, notes = self._pdf_text(job.pdf), _read(job.folder / "notes.md")
            return (chats.job_for_gemini(view, resume, notes) if who == "gemini" else
                    chats.job_for_claude(view, resume, notes, job.folder, job.tex, wish))
        if kind == "consult":
            s = self.state()
            return (chats.consult_for_gemini(s, {k: self._pdf_text(self.cfg.data_dir / f"ryan_resume_{k}.pdf") for k in ("SWE", "data", "AI")}) if who == "gemini" else
                    chats.consult_for_claude(s, self.cfg.data_dir))
        raise Refuse("There is no such chat.")

    def _pdf_text(self, pdf: Path) -> str:
        if not pdf.exists():
            return ""
        import pdfplumber
        try:
            with self._drawing, pdfplumber.open(str(pdf)) as doc:
                return "\n".join((pg.extract_text() or "") for pg in doc.pages)
        except Exception:  # noqa: BLE001 - a PDF that can't be read: the chat still opens, without its text
            return ""

    def gemini(self, kind: str, jid: str = "") -> dict:
        """What Ryan pastes into Gemini, and the page to paste it in. No program types there: Google's terms forbid it."""
        who = self.cfg.gemini_account.strip()
        return {"text": self.chat_text("gemini", kind, jid), "url": "https://gemini.google.com/app" + (f"?authuser={quote(who)}" if who else ""), "account": who}

    # ---------------- background work
    def run(self, name: str, title: str, argv: list[str], data: dict | None = None, jid: str = "", opens: bool = False, done=None) -> Task:
        with self.turn:
            if any(t.running and t.name == name and t.jid == jid for t in self.tasks):
                raise Refuse(f"{title} is already running.")
            task = Task(name, title, argv, json.dumps(data) if data is not None else "", jid, opens, self._after(done))
            self.tasks = [t for t in self.tasks if t.running or t.ended > time.time() - 86400][-40:] + [task]
            task.start()
        self.bump()
        return task

    def _after(self, done):
        def after(task: Task) -> None:
            try:
                if done:
                    done(task)
                elif not task.stopped:
                    ok = task.brief()["ok"]
                    self.toast(f"{task.title}: {'done' if ok else 'did not work'}." + ("" if ok else f" {task.brief()['last'][:160]}"), "go" if ok else "fix")
            except Exception as e:  # noqa: BLE001
                self.toast(f"{task.title}: {type(e).__name__}: {e}", "fix")
            self.bump()
        return after

    def step(self, name: str, title: str, jid: str, data: dict | None = None, done=None) -> Task:
        return self.run(name, title, ["board", "--step", name], {**(data or {}), "id": jid}, jid, done=done)

    def window(self, title: str, argv: list[str]) -> None:
        """A command that talks with Ryan, in a console window of its own."""
        packed = base64.urlsafe_b64encode(json.dumps({"title": title, "argv": argv}).encode()).decode()
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "RESUME_AGENT_POINTER", "RESUME_AGENT_NO_OPEN")}
        subprocess.Popen([sys.executable, "-m", "resume_tools", "board", f"--window={packed}"], cwd=ROOT, env=env,
                         creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))

    def in_background(self, fn, *args) -> None:
        def go():
            try:
                fn(*args)
            except (Refuse, SheetError, SystemExit) as e:
                self.toast(str(e)[:400], "fix")
            except Exception as e:  # noqa: BLE001 - the board stays up and says what went wrong
                self.toast(f"That did not work ({type(e).__name__}: {str(e)[:200]}).", "fix")
        threading.Thread(target=go, daemon=True).start()

    def send_sheet(self) -> None:
        """Send waiting changes to the Google Sheet, one sender at a time. They stay on this PC until it took them."""
        with self._sending:
            sh = Sheet(Store(self.cfg))
            if not sh.connected:
                return
            _, err = sh.flush()
            self.sheet_error = err
        self.bump()

    def pull(self) -> None:
        """Statuses changed in the Sheet (by Ryan or by the inbox check). Only after ours were sent, or they'd be undone."""
        from .cli import pull_sheet
        self.send_sheet()
        if not self.sheet_error:
            store = Store(self.cfg)
            before = {r["id"]: r.get("status") or "Applied" for r in store.applied()}
            pull_sheet(store)
            for r in store.applied():
                now = r.get("status") or "Applied"
                if r["id"] in before and before[r["id"]] != now:  # with its day, for "days until an answer"
                    store.log("status", id=r["id"], company=r["company"], role=r.get("role", ""), status=now)
            self.bump()

    def read_inbox(self) -> None:
        sh = Sheet(Store(self.cfg))
        if not sh.connected or self.inbox["busy"]:
            return
        self.inbox["busy"] = True
        try:
            rows = sh.inbox_list()
            self.inbox.update(rows=[{"id": str(r.get("Message ID", "")), "date": str(r.get("Date", ""))[:10], "from": str(r.get("From", "")),
                                     "subject": str(r.get("Subject", "")), "text": str(r.get("Snippet", ""))[:1200],
                                     "guess": str(r.get("Guessed Company", ""))} for r in rows], error="")
        except SheetError as e:
            self.inbox["error"] = str(e)
        finally:
            self.inbox.update(read=time.time(), busy=False)
        self.bump()

    def start_filler(self) -> bool:
        """The form filler's server. False while kitpilot (or another run) has it."""
        from . import autofill
        if not self.cfg.autofill:
            self.filler = "off"
            return True
        claude, env = prepare.claude_env()
        was = self.filler
        self.filler = "on" if autofill.start(self.cfg, claude if self.notes()["write"] else None, env) else "busy"
        if was != self.filler:
            self.bump()
        return self.filler == "on"

    def begin(self) -> None:
        """Start everything that runs beside the server."""
        cur = Store(self.cfg).current()
        if cur:  # where he left off
            self.apply = {"id": cur.id, "company": cur.company, "role": cur.role, "stage": "open" if "resume" in cur.steps else "paused"}
            from . import autofill
            autofill.STATE.current = cur
        self.start_filler()
        for loop in (self._listen, self._recorder, self._caretaker):
            threading.Thread(target=loop, daemon=True).start()

    def _caretaker(self) -> None:
        """What has to be looked at now and then: forms against saved answers, the filler, the Sheet, the inbox."""
        pulled = 0.0
        while not self.quit.is_set():
            try:
                ready = self.prepared()
                jobs = self.jobs()
                listed = [jobs[r["id"]] for r in Store(self.cfg).queue() if r["id"] in jobs]
                if self.forms(ready) | self.facts(listed):
                    self.bump()
                if self.filler != "on":
                    self.start_filler()
                watched = time.time() - self._last_seen < 120
                if watched and time.time() - pulled > 900:
                    pulled = time.time()
                    self.pull()
                    self.read_inbox()
                    self.find_gaps()
                    self.look_at_hn()
            except Exception as e:  # noqa: BLE001
                print(f"(board: {type(e).__name__}: {e})", file=sys.stderr)
            self.quit.wait(4)

    # ---------------- applying
    def make_current(self, jid: str) -> Job:
        """This job is the open one now. Another open one goes back to the list as it is, in its old place."""
        store = Store(self.cfg)
        with store.locked():
            if prepare.night_has(store, jid):
                raise Refuse("The hourly check is working on this job right now. Try again in a minute.")
            job = prepare.adopt(store, jid)
            if not job:
                raise Refuse("That job is not on the list any more.")
            cur = store.current()
            if cur and cur.id != jid:
                cur.status = "parked"
                cur.save()
            job.status = "in_progress"
            job.save()
            store.set_current(job)
        return job

    def get_ready(self, jid: str, anyway: bool = False, fast: bool = False) -> None:
        """First half of an application: everything until the form can open."""
        if not self.start_filler():
            raise Refuse("kitpilot is open in a PowerShell window and is filling forms. Close that window, then try again.")
        with self.turn:
            waiting = self.apply.get("task")
            same = next((t for t in self.tasks if t.running and t.name == "ready" and t.jid == jid), None)
            if same and same.id == waiting:
                return  # this screen is already getting it ready
            busy = next((t for t in self.tasks if t.running and t.name == "ready" and t.id == waiting), None)
            if busy:
                busy.stop()
            if same:  # started for later, or by "Prepare": one job is never prepared twice at once
                same.taken = True
                if not self._stop(same):
                    raise Refuse("This job is still being prepared in the background. Try again in a few seconds.")
            job = self.make_current(jid)
            title = f"Get {job.company} ready"
            self.apply = {"id": jid, "company": job.company, "role": job.role, "stage": "ready", "url": job.url, "anyway": anyway}
            task = self.step("ready", title, jid, {"anyway": anyway, "fast": fast, "write": self.notes()["write"]}, self._is_ready)
            self.apply["task"] = task.id

    @staticmethod
    def _stop(task: Task) -> bool:
        """Stop a task and wait for it to end. False when it has not ended after 5 seconds."""
        task.stop()
        for _ in range(50):
            if not task.running:
                break
            time.sleep(0.1)
        return not task.running

    def _is_ready(self, task: Task) -> None:
        """Second half: open the form, or say what is in the way."""
        with self.turn:
            if self.apply.get("task") != task.id or self.apply.get("id") != task.jid:
                return  # he moved on to another job meanwhile
            res = task.result
            state = res.get("state") or "failed"
            if task.stopped:
                self.apply.update(stage="paused", why="")
                return
            if state == "ok":
                self.open_form(task.jid, res)
                return
            why = res.get("why") or task.last or "It stopped without saying why"
            if state == "blocked" and self.session["on"] and not self.apply.get("anyway"):
                job = Store(self.cfg).find_job(task.jid)
                self.session["skipped"] += 1
                self._skip(task.jid, f"auto: {why}")
                self.toast(f"Skipped {job.company if job else 'a job'}: {why[:180]}", "idle", {"do": "unskip", "id": task.jid})
                self.next_one()
                return
            if state in ("busy", "gone"):
                why = "The hourly check is working on it right now" if state == "busy" else "It is no longer on the list"
            stage = state if state in ("blocked", "posting", "company") else "failed"
            self.apply.update(stage=stage, why=why)
            if stage == "posting":
                self.open(self.apply.get("url"))

    def open_form(self, jid: str, res: dict | None = None) -> None:
        from . import autofill
        from .cli import _clipboard_set, write_kit
        store = Store(self.cfg)
        job = store.find_job(jid)
        if not job:
            raise Refuse("That job has no folder yet.")
        autofill.STATE.cfg, autofill.STATE.current = self.cfg, job
        copied = _clipboard_set(str(job.pdf))
        write_kit(self.cfg, job, copied)
        auto = self.filler == "on" and fills_itself(job.url)
        self.apply = {"id": jid, "company": job.company, "role": job.role, "url": job.url, "stage": "open", "auto": auto, "copied": copied,
                      "site": site(job.url), "check": (res or {}).get("check") or [], "limited": bool((res or {}).get("limited")), "opened": time.time()}
        if self.cfg.show_resume and job.pdf.exists():
            self.open(job.pdf)  # before the form, so the form ends up in front
        if not auto and self.cfg.unsupported_forms == "claude" and shutil.which("claude"):
            self.window(f"Claude fills in {job.company}", ["fill", jid])
            self.apply["agent"] = True
        else:
            self.open(job.url)
        self.bump()
        if self.session["on"]:
            self._warm_up(jid)

    def _warm_up(self, jid: str) -> None:
        """While he reviews this form, prepare the next job without Claude, so it opens at once."""
        row = self.pick(skip={jid})
        if row and not row["resume"]:
            try:
                self.step("ready", f"Get {row['company']} ready for later", row["id"], {"fast": True, "write": False}, done=lambda t: None)
            except Refuse:
                pass

    def pick(self, skip: set[str] = frozenset()) -> dict | None:
        """The session's next job. best: list order. quick: the form fills itself and nothing is left to answer.
        top: top-choice companies. new: posted in the last days. chosen: the ones he ticked. A company he just applied
        to twice waits behind the others: many applications to one company get fewer interviews each."""
        mode = self.session["mode"]
        rows = self.rows()
        if mode != "chosen":
            rows.sort(key=lambda r: r["lately"] >= CROWD)
        for r in rows:
            if r["id"] in skip or r["id"] in self.session.get("passed", set()):
                continue
            if mode == "quick" and not (r["auto"] and r["site"] != "workday" and r["resume"] and not r["open"] and r["named"]):
                continue
            if mode == "top" and not (r["top"] or r["marked"]):
                continue
            if mode == "new" and not is_new(r):
                continue
            if mode == "chosen" and r["id"] not in self.session["ids"]:
                continue
            return r
        return None

    def next_one(self) -> None:
        """The session's next step: open another job, or stop because the goal is reached or nothing fits."""
        with self.turn:
            s = self.session
            if not s["on"]:
                return
            if s["goal"] and s["done"] >= s["goal"]:
                s["on"] = False
                self.apply = {}
                self.toast(f"That was {s['done']} application{'s' if s['done'] != 1 else ''}. Session finished.")
                return
            row = self.pick()
            if not row:
                s["on"] = False
                self.apply = {}
                self.toast({"quick": "No more quick ones. Switch to best first, or answer the open form questions.",
                            "top": "No more top choices on the list.", "new": "Nothing else was posted in the last days.", "chosen": "That was the last one you picked."}.get(
                    s["mode"], "The list is empty. Find more jobs under Tools."), "you")
                return
            try:
                self.get_ready(row["id"])
            except Refuse as e:
                s["on"] = False
                self.toast(str(e), "fix")

    def _listen(self) -> None:
        """What the form filler reports from the application page."""
        from . import autofill
        while not self.quit.is_set():
            try:
                ev = autofill.EVENTS.get(timeout=1)
            except queue.Empty:
                continue
            try:
                self.heard(ev)
            except Exception as e:  # noqa: BLE001 - one odd event must not stop the listening
                self.toast(f"A page reported something that could not be read ({type(e).__name__}).", "fix")

    def heard(self, ev: dict) -> None:
        from . import autofill
        kind, url = ev.get("type"), ev.get("url") or ""
        if kind == "handshake":
            self.toast(f"Handshake: {ev.get('new', 0)} new jobs saved.")
            return
        ids = autofill._ids(url)
        cur = autofill.STATE.current
        job = None
        if cur and (ids & autofill._ids(cur.url) or (not ids and (kind == "filled" or cur.id in autofill.STATE.filled))):
            job = cur  # kitpilot's rule: a page that names no job counts only when this job's form was filled
        elif ids:
            job = next((j for j in self.jobs().values() if ids & autofill._ids(j.url)), None)
        if kind == "filled":
            if job and self.apply.get("id") == job.id:
                with self.turn:
                    self.apply.update(stage="filled", missing=ev.get("missing") or 0, filled=time.time())
                self.bump()
        elif kind == "submitted":
            if not job:
                self.toast("A page said an application was submitted, but it matches no job here, so nothing was recorded. "
                           "If it was the open one, press I submitted it.", "fix")
            elif job.status == "applied" or Store(self.cfg).is_applied(job.id):
                return  # the confirmation page was loaded again
            else:
                self.record(job.id, "autofill")

    def record(self, jid: str, how: str) -> None:
        with self.turn:
            if self.apply.get("id") == jid:
                self.apply.update(stage="recording")
        self._records.put((jid, how))

    def _recorder(self) -> None:
        """One application is written down at a time."""
        while not self.quit.is_set():
            try:
                jid, how = self._records.get(timeout=1)
            except queue.Empty:
                continue
            self.write_down(jid, how)

    def write_down(self, jid: str, how: str) -> None:
        from .cli import record_applied, today_count
        store = Store(self.cfg)
        job = store.find_job(jid)
        mine = self.apply.get("id") == jid
        if job and job.status == "applied":  # reported twice, or recorded somewhere else: never written or counted again
            if mine:
                with self.turn:
                    self.apply = {}
                    self.toast(f"{job.company} was already recorded.")
                    self.next_one()
            return
        try:
            if not job or not added.known(job.company):
                raise Refuse("Nothing was recorded: this job has no company name yet.")
            record_applied(self.cfg, store, load_project(self.cfg), job, how, send=False)
        except (Refuse, SystemExit, OSError) as e:
            with self.turn:
                if mine:
                    self.apply.update(stage="open")
            self.toast(str(e).replace("then run done again (in kitpilot: press Enter)", "then press I submitted it again"), "fix")
            return
        from .autofill import STATE
        from . import typed
        his = list(STATE.typed.pop(jid, {}).values())
        if given := {**STATE.given.pop(jid, {}), **{x["q"]: x["a"] for x in his}}:
            write_atomic(job.folder / "sent_answers.json", json.dumps(given, indent=1, ensure_ascii=False))
        try:
            kept = typed.keep(self.cfg, job, his)
        except Exception:  # noqa: BLE001 - an extra: the application is recorded whatever happens here
            kept = 0
        n, goal = today_count(store), self.cfg.daily_goal
        self.toast(f"Recorded {job.company}. Today: {n}{f' of {goal}' if goal else ''}."
                   + (f" You typed {kept} answer{'s' if kept > 1 else ''} that later forms could use: see Answers." if kept else ""))
        self.in_background(self.send_sheet)
        with self.turn:
            if self.session["on"]:
                self.session["done"] += 1
            if mine:
                self.apply = {}
                self.next_one()

    def _skip(self, jid: str, reason: str, later: bool = False) -> str:
        """Take a job off the list, or put it last. Returns what to call it."""
        from .cli import push_queue, skip_job
        store = Store(self.cfg)
        job = store.find_job(jid)
        if job and job.status in ("in_progress", "parked"):
            skip_job(store, job, reason, later, send=False)
            return job.company
        if later:
            with store.edit_queue() as rows:
                row = next((r for r in rows if r["id"] == jid), None)
                if not row:
                    raise Refuse("That job is not on the list any more.")
                row["score"] = str(round(min(effective_score(r) for r in rows) - 1, 2))
                row["reason"] = f"deferred: {reason}"
        else:
            row = store.remove_from_queue(jid)
            if not row:
                raise Refuse("That job is not on the list any more.")
            store.log("skipped", id=jid, company=row["company"], role=row["role"], url=row.get("url", ""), reason=reason)
        push_queue(store)
        return row["company"]

    # ------------------------------------------------------------------------------------------ what the page can press
    # act_<name>(data) returns a sentence for the page (or {"said": ..., more}); Refuse says why not.
    def act_start(self, d: dict) -> str:
        mode = d.get("mode") if d.get("mode") in ("best", "quick", "top", "new", "chosen") else "best"
        ids = [str(i) for i in d.get("ids") or []][:200]
        goal = d.get("goal") if isinstance(d.get("goal"), int) and 0 <= d["goal"] <= 200 else 0
        with self.turn:
            self.session = {"on": True, "mode": mode, "goal": goal, "done": 0, "skipped": 0, "ids": ids, "passed": set()}
            cur = Store(self.cfg).current()
            if mode == "best" and cur:  # finish the open one first
                try:
                    self.get_ready(cur.id)
                except Refuse:
                    self.session["on"] = False
                    raise
            else:
                self.next_one()
            if not self.session["on"]:
                raise Refuse(self.toasts[-1]["text"] if self.toasts else "There is nothing to open.")
        if mode in ("best", "quick", "top", "new"):
            self.change_notes(lambda n: n.update(mode=mode))
        return "Started."

    def act_stop(self, d: dict) -> str:
        with self.turn:
            self.session["on"] = False
        self.bump()
        return "The session stops here. The open application stays open."

    def act_apply(self, d: dict) -> str:
        self.get_ready(_line(d, "id", need="a job"), bool(d.get("anyway")), bool(d.get("fast")))
        return ""

    def act_fast_now(self, d: dict) -> str:
        """Stop the tailoring that is running and open the form with the resume made on this PC."""
        jid = self.apply.get("id")
        task = next((t for t in self.tasks if t.running and t.id == self.apply.get("task")), None)
        if not jid or not task:
            raise Refuse("Nothing is being prepared.")
        with self.turn:
            self.apply["task"] = ""  # its end is not the answer any more
        if not self._stop(task):
            self.apply["task"] = task.id
            raise Refuse("It has not stopped yet. Try again in a few seconds.")
        self.get_ready(jid, True, True)
        return "Using the fast resume."

    def act_reopen(self, d: dict) -> str:
        jid = _line(d, "id", need="a job")
        self.make_current(jid)
        self.open_form(jid, {"check": self.apply.get("check")})
        return "Opened the form again."

    def act_submitted(self, d: dict) -> str:
        jid = _line(d, "id", need="a job")
        if Store(self.cfg).is_applied(jid):
            raise Refuse("That one is already recorded.")
        self.record(jid, "recorded in the board")
        return ""

    def act_close(self, d: dict) -> str:
        """Put the open application away; the job stays on the list with everything done for it."""
        store = Store(self.cfg)
        with self.turn:
            for t in self.tasks:
                if t.running and t.id == self.apply.get("task"):
                    t.stop()
            self.apply, self.session["on"] = {}, False
            with store.locked():
                cur = store.current()
                if cur:
                    cur.status = "parked"
                    cur.save()
                    store.set_current(None)
        self.bump()
        return "Put back on the list."

    def act_skip(self, d: dict) -> dict:
        ids = [str(i) for i in (d.get("ids") or [d.get("id")]) if i][:300]
        reason, later = _line(d, "reason", 200) or "skipped in the board", bool(d.get("later"))
        names = []
        for jid in ids:
            with self.turn:
                mine = self.apply.get("id") == jid
                if mine:
                    for t in self.tasks:
                        if t.running and t.id == self.apply.get("task"):
                            t.stop()
                    self.session.setdefault("passed", set()).add(jid)
                    self.apply = {}
                names.append(self._skip(jid, reason, later))
                if mine:
                    self.next_one()
        self.in_background(self.send_sheet)
        self.bump()
        what = names[0] if len(names) == 1 else f"{len(names)} jobs"
        return {"said": f"Moved {what} to the end." if later else f"Skipped {what}.",
                "undo": None if later else {"do": "unskip", "ids": ids}}

    def act_unskip(self, d: dict) -> str:
        """Back on the list, in front. A job skipped for a deal-breaker is then prepared without asking again."""
        from .cli import push_queue
        ids = [str(i) for i in (d.get("ids") or [d.get("id")]) if i][:300]
        store, n = Store(self.cfg), 0
        for jid in ids:
            job = store.find_job(jid)
            past = next((h for h in reversed(store.history()) if h.get("id") == jid and h.get("event") == "skipped"), {})
            company, role = (job.company, job.role) if job else (past.get("company", ""), past.get("role", ""))
            url = job.url if job else past.get("url", "")
            if not (company or url) or store.is_applied(jid, url):
                continue
            # "added by Ryan": today's rules leave a job alone that he put there himself
            row = {"id": jid, "company": company or "?", "role": role or "?", "url": url, "location": job.location if job else "",
                   "base_hint": job.base if job else "", "source": (job.source if job else "") or "added by Ryan",
                   "reason": f"added by Ryan again (it was skipped: {past.get('reason', '')[:80]})"}
            if store.add_to_queue(row, top=True):
                n += 1
                if job and job.status == "skipped":
                    job.status = "parked"
                    job.save()
                store.log("unskipped", id=jid, company=company, role=role, url=url)
        if not n:
            raise Refuse("It is already on the list, or you applied to it.")
        push_queue(store)
        self.in_background(self.send_sheet)
        self.bump()
        return "Back at the top of the list." if n == 1 else f"{n} jobs are back at the top of the list."

    def act_still_open(self, d: dict) -> str:
        """Ask the job boards which postings on the list have closed, and take those off."""
        def done(task: Task) -> None:
            res = task.result
            closed = [i for i in res.get("closed") or {} if i != self.apply.get("id")]
            if res.get("state") != "ok":
                self.toast(f"The check did not finish. {task.last[:160]}", "fix")
                return
            gone = []
            for jid in closed:
                try:
                    self._skip(jid, f"closed: {res['closed'][jid]}")
                    gone.append(jid)
                except Refuse:  # he took it off meanwhile
                    pass
            self.in_background(self.send_sheet)
            left = f" {res['unknown']} could not be read and stay." if res.get("unknown") else ""
            self.toast((f"{len(gone)} of {res['checked']} postings have closed and left the list." if gone else
                        f"No posting of the {res['checked']} is known to have closed.") + left, "go", {"do": "unskip", "ids": gone} if gone else None)
        self.run("still_open", "Check which postings are still open", ["board", "--step", "still_open"], {"id": ""}, done=done)
        return "Asking the job boards. About a minute."

    def act_backup(self, d: dict) -> str:
        def done(task: Task) -> None:
            path = task.result.get("path")
            self.toast(f"Saved a backup of {task.result['files']} files: {path}" if path else f"No backup was made. {task.last[:160]}", "go" if path else "fix")
        self.run("backup", "Save a backup", ["board", "--step", "backup"], {"id": ""}, done=done)
        return "Packing your files."

    def act_top(self, d: dict) -> str:
        from .cli import push_queue
        jid, store = _line(d, "id", need="a job"), Store(self.cfg)
        with store.edit_queue() as rows:
            row = next((r for r in rows if r["id"] == jid), None)
            if not row:
                raise Refuse("That job is not on the list any more.")
            store.put_on_top(row, rows)
        push_queue(store)
        return f"{row['company']} is first now."

    def act_mark(self, d: dict) -> str:
        """Tailored by Claude the next time it is prepared, or not."""
        jid, store = _line(d, "id", need="a job"), Store(self.cfg)
        with store.edit_queue() as rows:
            row = next((r for r in rows if r["id"] == jid), None)
            if not row:
                raise Refuse("That job is not on the list any more.")
            flags = [f.strip() for f in (row.get("flags") or "").split(";") if f.strip()]
            on = "custom" not in flags
            row["flags"] = "; ".join(flags + ["custom"] if on else [f for f in flags if f != "custom"])
        return f"{row['company']} {'gets a tailored resume tonight' if on else 'keeps the fast resume'}."

    def act_add(self, d: dict) -> str:
        """A job he found, by its link. The site is asked for company, title and place."""
        url = _text(d, "url", 2000, "the link")
        if not re.match(r"https?://[^\s]+$", url):
            raise Refuse("That does not look like a link. It should start with https://")
        argv = ["queue", "add", url, "--top"]
        argv += [f"--{k}={v}" for k in ("company", "role") if (v := _line(d, k))]
        go, jid = bool(d.get("apply")), ""

        def done(task: Task) -> None:
            store = Store(self.cfg)
            jid = store.stored_id(url) or job_id(url)
            if store.is_applied(jid, url):
                self.toast("You already applied to that one.", "you")
                return
            row = next((r for r in store.queue() if r["id"] == jid or (posting_key(url) and posting_key(r.get("url", "")) == posting_key(url))), None)
            self.toast(task.last.split("\n")[0][:200] or "Added.", "go" if row else "fix")
            if row and go:
                self.get_ready(row["id"])
        self.run("add", "Add a job", argv, jid=jid, done=done)
        return "Reading the posting..."

    def act_prepare(self, d: dict) -> str:
        """Resume and answers for jobs he ticked, one after the other, without opening anything."""
        ids = [str(i) for i in (d.get("ids") or [d.get("id")]) if i][:60]
        if not ids:
            raise Refuse("Tick a job first.")

        def one(rest: list[str], done_n: int, total: int):
            def after(task: Task) -> None:
                n = done_n + (task.result.get("state") == "ok")
                with self.turn:
                    # A job he opened meanwhile is got ready there; the others are still prepared here.
                    busy = {t.jid for t in self.tasks if t.running and t.name == "ready"}
                    left = [j for j in rest if j not in busy]
                    of = total - (len(rest) - len(left)) - task.taken
                    if left and (task.taken or not task.stopped):
                        self.step("ready", f"Prepare ({len(ids) - len(left) + 1} of {len(ids)})", left[0], {"write": False}, one(left[1:], n, of))
                    elif of:
                        why = "" if n == of else f" {task.result.get('why', '')[:160]}"
                        self.toast(f"{n} of {of} prepared.{why}", "go" if n == of else "you")
            return after
        self.step("ready", f"Prepare (1 of {len(ids)})", ids[0], {"write": False}, one(ids[1:], 0, len(ids)))
        return "Preparing."

    def act_tailor(self, d: dict) -> str:
        jid = _line(d, "id", need="a job")

        def done(task: Task) -> None:
            state = task.result.get("state")
            self.toast({"ok": "The tailored resume is ready.", "limit": "Claude's usage limit is reached; the fast resume stays."}.get(
                state, f"Tailoring did not pass the checks; the fast resume stays. {task.result.get('why', '')}"), "go" if state == "ok" else "you")
        self.step("custom", "Tailor the resume", jid, {"deep": bool(d.get("deep"))}, done)
        return "Claude is tailoring it. A few minutes."

    def act_posting(self, d: dict) -> str:
        """The posting's text, pasted by him because the site would not give it."""
        jid, text = _line(d, "id", need="a job"), _text(d, "text", 60_000)
        if len(text) < 300:
            raise Refuse("That is too short for a job description. Copy the whole posting.")
        job = prepare.adopt(Store(self.cfg), jid)
        if not job:
            raise Refuse("That job is not on the list any more.")
        write_atomic(job.folder / "posting.md", f"Source: {job.url}\n\n{text}\n")
        job.mark("posting")
        job.save()
        if self.apply.get("id") == jid:
            self.get_ready(jid, bool(self.apply.get("anyway")))
        return "Saved the posting."

    def act_name(self, d: dict) -> str:
        """Company and title of a job whose posting did not say."""
        jid, company, role = _line(d, "id", need="a job"), _line(d, "company", 100, "the company"), _line(d, "role", 200)
        store = Store(self.cfg)
        job = store.find_job(jid)
        if job:
            added.change_job(store, job, {"company": company, "role": role}, typed=True)
        with store.edit_queue() as rows:
            for r in rows:
                if r["id"] == jid:
                    r.update({k: v for k, v in (("company", company), ("role", role)) if v})
        if self.apply.get("id") == jid and self.apply.get("stage") == "company":
            self.get_ready(jid)
        return f"Saved: {company}."

    def act_write(self, d: dict) -> str:
        """Answers to pasted questions, or a cover letter, by Claude and through kitpilot's checks."""
        jid, cover = _line(d, "id", need="a job"), bool(d.get("cover"))
        questions = [] if cover else [q for q in re.split(r"\n\s*\n", _text(d, "text", 6000, "the question")) if q.strip()]

        def done(task: Task) -> None:
            r = task.result
            why = {"policy": "The posting asks for answers without AI, so this one is yours to write.", "limit": "Claude's usage limit is reached."}.get(r.get("state"))
            bad = [a["why"] for a in r.get("answers") or [] if a["why"]]
            if why or r.get("state") not in ("ok",):
                self.toast(why or f"Not written. {r.get('why', '')}", "you")
            elif cover:
                self.toast("The cover letter is ready." if r.get("cover") else f"The letter did not pass its checks: {r.get('cover_failed', '')[:200]}", "go" if r.get("cover") else "you")
            else:
                self.toast("The answer is under Form answers, ready to copy." if not bad else f"Not saved, it failed a check: {bad[0][:200]}", "you" if bad else "go")
        self.step("write", "Write a cover letter" if cover else "Write an answer", jid, {"questions": questions, "cover": cover}, done)
        return "Claude is writing. About half a minute."

    def act_ask(self, d: dict) -> str:
        def done(task: Task) -> None:
            ok = task.result.get("state") == "ok"
            self.toast("Claude answered your question about the job." if ok else f"No answer: {task.result.get('why') or task.last}", "go" if ok else "fix")
        self.step("ask", "Ask about a job", _line(d, "id", need="a job"), {"question": _text(d, "text", 2000, "your question")}, done)
        return "Asking Claude."

    def act_referral(self, d: dict) -> str:
        self.run("referral", "Write referral messages", ["referral", self._known_job(d).id], jid=_line(d, "id"))
        return "Claude is writing them."

    def act_outreach(self, d: dict) -> str:
        """A cold email to one person at a company. He sends it."""
        company = _line(d, "company", 100, "the company")
        argv = ["outreach", company] + ([n] if (n := _line(d, "name", 100)) else [])
        argv += [f"--{k}={v}" for k in ("title", "notes", "email") if (v := _line(d, k, 600))]
        self.run("outreach", f"Write to {_line(d, 'name', 100) or 'a manager'} at {company}", argv)
        return "Claude is writing it. It opens under Runs when it is done."

    def _known_job(self, d: dict) -> Job:
        job = Store(self.cfg).find_job(_line(d, "id", need="a job"))
        if not job:
            raise Refuse("Prepare this job first, so there is a posting to work from.")
        return job

    def act_claude_fills(self, d: dict) -> str:
        """Claude in Chrome fills the open form, in a window of its own."""
        job = self._known_job(d)
        self.make_current(job.id)
        self.window(f"Claude fills in {job.company}", ["fill", job.id])
        return "Claude opens in a new window and fills in the form. You still click Submit."

    def act_open(self, d: dict) -> str:
        """Open something on this PC: a job's page, its folder or its resume."""
        what = d.get("what")
        if what == "sheet":
            url = Sheet(Store(self.cfg)).sheet_url
            if not url:
                raise Refuse("The Google Sheet is not connected.")
            self.open(url)
            return ""
        job = self._known_job(d)
        self.open({"folder": job.folder, "resume": job.pdf, "cover": job.cover_pdf, "form": job.url}.get(what) or job.url)
        return ""

    def act_block(self, d: dict) -> str:
        """A line in company_rules.md: no applications there. The jobs on the list from it go."""
        company = re.sub(r"[|,:<>]", " ", _line(d, "company", 80, "the company")).strip()
        why = re.sub(r"[|<>]", " ", _line(d, "reason", 160)) or "blocked in the board"
        p = self.cfg.data_dir / "company_rules.md"
        store = Store(self.cfg)
        with store.locked():
            text = _read(p)
            line = f"- block: {company} | until: always | {why}"
            head = re.search(r"^## Machine-readable rules[^\n]*\n(?:<!--.*?-->\n)*", text, re.M | re.S)
            at = head.end() if head else len(text)
            new = text[:at] + ("" if not at or text[:at].endswith("\n") else "\n") + line + "\n" + text[at:]
            if not any(r.kind == "block" and r.names == [company] for r in parse_rules(new)):
                raise Refuse("That name can't be written as a rule. Add it to company_rules.md by hand.")
            write_atomic(p, new)
        gone = [r["id"] for r in store.queue() if same_company(r["company"], company)]
        if gone:
            self.act_skip({"ids": gone, "reason": f"company blocked: {why}"})
        return f"{company} is blocked" + (f", and {len(gone)} job{'s' if len(gone) > 1 else ''} left the list." if gone else ".")

    # ---------------- tracking
    def act_status(self, d: dict) -> str:
        """An application's status: here, in the Sheet, and an interview stage in the calendar."""
        from . import interview as I
        jid, status = _line(d, "id", need="an application"), d.get("status")
        if status not in STATUSES:
            raise Refuse("That is not a status.")
        store = Store(self.cfg)
        with store.locked():
            rows = store.applied()
            row = next((r for r in rows if r["id"] == jid), None)
            if not row:
                raise Refuse("That application is not on the list.")
            old, row["status"] = row.get("status") or "Applied", status
            store.replace_applied(rows)
        Sheet(store).update_status(company=row["company"], jid=jid, status=status, note=f"{old} -> {status}")
        store.log("status", id=jid, company=row["company"], role=row.get("role", ""), status=status)
        self.in_background(self.send_sheet)
        if status.lower() in I.KINDS:
            e, made = I.add(self.cfg, row["company"], status, role=row.get("role", ""), job=store.find_job(jid))
            if made:
                self.bump()
                return f"{row['company']}: {status}. It is in Interviews now: set the time there."
        self.bump()
        return f"{row['company']}: {status}."

    def act_close_silent(self, d: dict) -> str:
        """Every application without an answer for SILENT_AFTER days becomes No Response, here and in the Sheet."""
        old = [a for a in self.applications() if a["status"] == "Applied" and (a["age"] or 0) >= SILENT_AFTER]
        if not old:
            raise Refuse("There is none.")
        for a in old:
            self.act_status({"id": a["id"], "status": "No Response"})
        return f"{len(old)} set to No Response. An answer that still comes changes it back."

    def act_app_note(self, d: dict) -> str:
        """A note, a next date or a sent nudge on an application. Notes go to the Sheet too."""
        jid, text, day = _line(d, "id", need="an application"), _text(d, "text", 1000), d.get("next")
        row = next((r for r in Store(self.cfg).applied() if r["id"] == jid), None)
        if not row:
            raise Refuse("That application is not on the list.")
        if day:
            try:
                date.fromisoformat(str(day))
            except ValueError:
                raise Refuse("That is not a date.") from None

        def change(n: dict) -> None:
            mine = n["apps"].setdefault(jid, {})
            if text:
                mine.setdefault("notes", []).append({"time": datetime.now().isoformat(timespec="minutes"), "text": text})
            if day is not None:
                mine["next"] = str(day)
            if d.get("nudged"):
                mine["nudged"] = date.today().isoformat()
        self.change_notes(change)
        if text or day:
            Sheet(Store(self.cfg)).update_status(company=row["company"], jid=jid, note=text, next_date=day or "")
            self.in_background(self.send_sheet)
        return "Marked as followed up." if d.get("nudged") else "Saved."

    def act_add_app(self, d: dict) -> str:
        """An application he made without the agent."""
        company, role, url = _line(d, "company", 100, "the company"), _line(d, "role", 200, "the role"), _text(d, "url", 2000)
        day = _line(d, "date") or date.today().isoformat()
        try:
            date.fromisoformat(day)
        except ValueError:
            raise Refuse("That is not a date.") from None
        store = Store(self.cfg)
        row = {"id": job_id(url, company, role), "date_applied": day, "company": company, "role": role, "location": _line(d, "location"),
               "url": url, "base": "", "cover_letter": "", "folder": "", "source": "manual", "status": "Applied"}
        if store.is_applied(row["id"], url) or not store.add_applied(row):
            raise Refuse("That one is already recorded.")
        store.remove_from_queue(row["id"])
        Sheet(store).record_application({**row, "notes": _text(d, "notes", 500)})
        store.log("applied", id=row["id"], company=company, role=role, manual=True)
        self.in_background(self.send_sheet)
        self.bump()
        return f"Recorded {company}."

    def act_pull(self, d: dict) -> str:
        if not Sheet(Store(self.cfg)).connected:
            raise Refuse("The Google Sheet is not connected.")
        self.in_background(lambda: (self.pull(), self.read_inbox(), self.toast(self.sheet_error or "Up to date with the Sheet.", "fix" if self.sheet_error else "go")))
        return "Asking the Sheet..."

    def act_email(self, d: dict) -> str:
        """Place an email the inbox check could not: a status for one application, or nothing to do."""
        mid = _line(d, "mail", 200, "an email")
        mail = next((m for m in self.inbox["rows"] if m["id"] == mid), None)
        if not mail:
            raise Refuse("That email is no longer waiting.")
        if d.get("status"):
            row = next((r for r in Store(self.cfg).applied() if r["id"] == d.get("id")), None)
            if not row:
                raise Refuse("Pick the application it is about.")
            self.act_status({"id": row["id"], "status": d["status"]})
        self.inbox["rows"] = [m for m in self.inbox["rows"] if m["id"] != mid]

        def tell() -> None:
            try:
                Sheet(Store(self.cfg)).inbox_done([mid], "you" if d.get("status") else "dismissed")
            except SheetError:
                self.inbox["rows"].append(mail)  # it would come back anyway
                raise
        self.in_background(tell)
        self.bump()
        return "Done."

    # ---------------- interviews
    def _entry(self, d: dict) -> dict:
        from . import interview as I
        e = I.get(self.cfg, str(d.get("n"))) if isinstance(d.get("n"), int) else None
        if not e:
            raise Refuse("That interview is not in the calendar.")
        return e

    def act_interview(self, d: dict) -> str:
        """Add an interview or assessment, or change its time, platform or state."""
        from . import interview as I
        from .cli import _job_for
        if d.get("n") is None:
            company, stage = _line(d, "company", 100, "the company"), _line(d, "stage", 60) or "Technical Interview"
            job = _job_for(Store(self.cfg), company)
            e, _ = I.add(self.cfg, job.company if job else company, stage, job=job, role=_line(d, "role", 200))
        else:
            e = self._entry(d)
        when = _line(d, "when", 60)
        if when:
            at = I.parse_when(when)
            if not at:
                raise Refuse(f'"{when}" can\'t be read as a time.')
            e["when" if e["kind"] == "interview" else "deadline"] = at.isoformat(timespec="minutes")
            e["deadline_guess"], e["by_hand"] = False, True
            if at > datetime.now():
                e["reminded"] = []  # a new time: the reminders start over
        if "platform" in d:
            e["platform"] = _line(d, "platform", 80)
        if d.get("status") in ("upcoming", "cancelled", "done"):
            e["status"] = d["status"]
        I.update(self.cfg, e)
        self.bump()
        return f"{e['company']}: {'saved' if e['status'] == 'upcoming' else e['status']}."

    def act_guide(self, d: dict) -> str:
        e = self._entry(d)
        self.run("guide", f"Prep guide for {e['company']}", ["interviewprep", str(e["n"])])
        return "Claude is researching and writing it. A few minutes."

    def act_debrief(self, d: dict) -> str:
        """What happened, from the page's form, into the same file and log as the debrief command."""
        from . import interview as I
        from .cli import stage_slug
        e = self._entry(d)
        parts = {k: _text(d, k, 6000) for k in ("who", "questions", "well", "hard", "told", "felt")}
        if not any(parts.values()):
            raise Refuse("Write at least one thing down first.")
        asked = "\n".join(f"- {q.strip(' -*')}" for q in parts["questions"].splitlines() if q.strip(" -*"))
        text = (f"# Debrief: {e['company']} | {e['stage']} ({date.today().isoformat()})\n\n## Who you talked to (names and roles)\n{parts['who']}\n\n"
                f"## Questions they asked (one per line; coding problems in your own words)\n{asked}\n\n## What went well\n{parts['well']}\n\n"
                f"## What was hard, and what you'd do differently\n{parts['hard']}\n\n## What they told you (team, next steps, timeline)\n{parts['told']}\n\n"
                f"## How it felt (1-5)\n{parts['felt']}\n")
        p = I.folder(self.cfg, e) / f"debrief_{stage_slug(e['stage'])}_{date.today().isoformat()}.md"
        write_atomic(p, text)
        I.save_debrief(self.cfg, e, text)
        e["debrief"], e["status"] = str(p), "done"
        e["reminded"] = list(dict.fromkeys(e.get("reminded", []) + ["debrief"]))
        I.update(self.cfg, e)
        self.bump()
        job = Store(self.cfg).find_job(e.get("job_id") or "")
        if d.get("thanks") and job and e["kind"] == "interview":
            self.run("thankyou", f"Thank-you notes for {e['company']}", ["thankyou", job.id, f"--stage={e['stage']}"])
            return "Saved. Claude is drafting the thank-you notes."
        return "Saved. The next round's guide uses it."

    def act_thanks(self, d: dict) -> str:
        job = self._known_job(d)
        self.run("thankyou", f"Thank-you notes for {job.company}", ["thankyou", job.id] + ([n] if (n := _line(d, "text", 2000)) else []))
        return "Claude is drafting them."

    def act_negotiate(self, d: dict) -> str:
        job = self._known_job(d)
        self.run("negotiate", f"Negotiation plan for {job.company}", ["negotiate", job.id, _line(d, "text", 2000, "the offer")])
        return "Claude is planning it."

    def act_mock(self, d: dict) -> str:
        kind = d.get("type") if d.get("type") in ("oa", "coding", "project", "behavioral", "system", "recruiter") else ""
        company = _line(d, "company", 100)
        self.window("Mock interview", ["mock"] + ([company] if company else []) + ([f"--type={kind}"] if kind else []))
        return "The interviewer is waiting in a new window."

    def act_practice(self, d: dict) -> str:
        from . import practice as P
        res = d.get("result") if d.get("result") in ("solved", "hint", "failed") else "solved"
        mins = d.get("mins") if isinstance(d.get("mins"), int) and 0 < d["mins"] < 600 else None
        slug = P.find(_line(d, "slug", 200, "the problem"))
        r = P.log(self.cfg, slug, res, mins)
        return f"Logged. It comes back in {r['next_days']} days."

    # ---------------- messages and people
    def _draft(self, d: dict) -> Path:
        from . import replies
        name = d.get("name")
        p = next((f for f in replies.pending_files(self.cfg) if f.name == name), None)
        if not p:
            raise Refuse("That draft is no longer waiting.")
        return p

    def act_reply_save(self, d: dict) -> str:
        p, body = self._draft(d), _text(d, "body", 10_000, "the reply")
        old = _read(p)
        head = re.match(r"# Reply to .*\nTheir email: .*\n", old)
        write_atomic(p, (head.group(0) + "\n" if head else "") + body + "\n")
        self.bump()
        return "Saved."

    def act_reply_sent(self, d: dict) -> dict:
        p = self._draft(d)
        p.replace(p.with_name("sent_" + p.name))
        self.bump()
        return {"said": "Marked as sent.", "undo": {"do": "reply_unsent", "name": p.name}}

    def act_reply_unsent(self, d: dict) -> str:
        from . import replies
        name = str(d.get("name"))
        p = next((f for f in replies.folder(self.cfg).glob("sent_*.md") if f.name == "sent_" + name), None)
        if not p:
            raise Refuse("That draft is gone.")
        p.replace(p.with_name(name))
        self.bump()
        return "Back under Messages."

    def act_contact(self, d: dict) -> str:
        """Add someone, or change where things stand with them."""
        from . import contacts as C
        if d.get("n") is None:
            C.add(self.cfg, _line(d, "name", 100, "the name"), _line(d, "company", 100, "the company"), _line(d, "how", 60),
                  _line(d, "role", 120), _text(d, "link", 500), _line(d, "email", 200), _line(d, "notes", 500))
            self.bump()
            return "Added."
        status = d.get("status")
        if status not in C.STATUSES:
            raise Refuse("That is not a state.")
        n = int(d["n"]) if str(d["n"]).isdigit() else 0
        row = next((r for r in C.load(self.cfg) if str(r.get("n")) == str(n)), None)
        if not row or row["name"] != d.get("name"):  # the numbers move when someone is added
            raise Refuse("The list changed. Try again.")
        C.set_status(self.cfg, n, status, _line(d, "notes", 500))
        self.bump()
        return f"{row['name']}: {status}."

    def act_wrote(self, d: dict) -> str:
        """He wrote to someone: keep who and when, so the answer is chased in five days and nobody is asked twice."""
        from . import contacts as C
        name, company = _line(d, "name", 100, "their name"), _line(d, "company", 100, "the company")
        with Store(self.cfg).locked():
            rows = C.load(self.cfg)
            n = next((i for i, r in enumerate(rows, 1) if r["name"].lower() == name.lower() and same_company(r["company"], company)), 0)
            if not n:
                C.add(self.cfg, name, company, _line(d, "how", 60), _line(d, "role", 120), _text(d, "link", 500), _line(d, "email", 200))
                n = len(rows) + 1
            C.set_status(self.cfg, n, "asked")
        self.bump()
        return f"Noted: {name} at {company}. The board reminds you in five days."

    def act_hn(self, d: dict) -> str:
        if gone := _line(d, "gone", 20):
            self.change_notes(lambda n: n.update(hn_gone=(n["hn_gone"] + [gone])[-400:]))
            return "Put away."
        self.look_at_hn(force=True)
        return f"{len(people.hn_load(self.cfg.jobs_dir).get('rows') or [])} openings that could fit you."

    def act_fair(self, d: dict) -> str:
        """The career fair he plans for: a name, a day and the employers that come. Empty clears it."""
        name, day, names = _line(d, "name", 100), _line(d, "date", 10), people.employers(_text(d, "list", 60_000))
        if day:
            try:
                date.fromisoformat(day)
            except ValueError:
                raise Refuse("That is not a date.") from None
        clear = not (name or day or names)
        self.change_notes(lambda n: n.update(fair={} if clear else {"name": name, "date": day, "names": names or n["fair"].get("names") or []}))
        return "The fair is off the board." if clear else f"{len(names)} employers sorted." if names else "Saved."

    def act_import_contacts(self, d: dict) -> str:
        from . import contacts as C
        text = d.get("text") if isinstance(d.get("text"), str) else ""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "Connections.csv"
            p.write_text(text, encoding="utf-8")
            try:
                new, had = C.import_linkedin(self.cfg, p)
            except ValueError as e:
                raise Refuse(str(e)) from None
        self.bump()
        return f"{new} people added, {had} were already there."

    # ---------------- answers and settings
    def act_answer(self, d: dict) -> str:
        """Save the answer to a question the forms ask, if it would pick one of their choices."""
        from . import formcheck
        from .autofill import answer_key
        from .cli import save_answer, saved_answers
        q, value = _line(d, "q", 3000, "the question"), _line(d, "a", 2000, "the answer")
        g = next((g for g in self.questions() if g["q"] == q), None)
        if g:
            value = formcheck.pick(g, value)
            if not value:
                raise Refuse("The form would not find that among its choices. Pick one of them.")
        key = answer_key(q)
        if not key:
            raise Refuse("That question is too short to save.")
        old = next((v for k, v in saved_answers(self.cfg) if k.lower() == key.lower()), "")
        if old and old != value:  # other forms are filled from that line
            raise Refuse(f"You already saved \"{old[:80]}\" for that, and other forms use it. Change it under Saved answers, or choose "
                         "this one on the form itself.")
        save_answer(self.cfg, key, value)
        self.bump()
        return "Saved for every later form."

    def act_keep_typed(self, d: dict) -> str:
        """Save something he typed on a form for later forms. He may correct it first."""
        from . import formcheck, typed
        from .autofill import answer_key
        from .cli import save_answer
        q = _line(d, "q", 1000, "the question")
        o = next((o for o in typed.offers(self.cfg) if o["q"] == q), None)
        if not o:
            raise Refuse("That one is saved or put away already.")
        value = formcheck.pick(o, _line(d, "a", 2000, "the answer"))
        if not value:
            raise Refuse("The form would not find that among its choices. Pick one of them.")
        save_answer(self.cfg, answer_key(q), value)
        typed.drop(self.cfg, q)
        self.bump()
        return "Saved for every later form."

    def act_drop_typed(self, d: dict) -> str:
        from . import typed
        if d.get("all"):
            typed.write(self.cfg, [])
        else:
            typed.drop(self.cfg, _line(d, "q", 1000, "the question"))
        self.bump()
        return "Put away. Your saved answers stay as they are."

    def act_try_answer(self, d: dict) -> str:
        """What a form would get for a question in these words. Nothing is saved."""
        from .autofill import profile, value_for
        from .cli import saved_answers
        q = _line(d, "q", 1000, "the question")
        prof = {**profile(self.cfg), "job_in_us": True, "job_in_ca": True, "job_company": _line(d, "company", 100)}
        got = value_for(q, prof, saved_answers(self.cfg), True)
        return f"A form in California would get: {got}" if got else "Nothing saved answers that. The form would leave it for you."

    def act_answer_alike(self, d: dict) -> str:
        """One reply to a group of questions that ask the same thing. Each is saved by itself, and only where the form offers it."""
        from . import formcheck
        from .autofill import answer_key
        from .cli import saved_answers
        group, value = _line(d, "group", 200, "the group"), _line(d, "a", 2000, "the answer")
        mine = [g for g in self.questions() if g["alike"] == group]
        if not mine:
            raise Refuse("Those questions are answered already. Reload the page.")
        have = {k.lower() for k, _ in saved_answers(self.cfg)}
        fit = [g for g in mine if formcheck.pick(g, value) and answer_key(g["q"]).lower() not in have]
        if not fit:
            raise Refuse("None of these forms offers that answer, or you saved another one for it.")
        for g in fit:
            self.act_answer({"q": g["q"], "a": value})
        left = len(mine) - len(fit)
        return f"Saved for {len(fit)} questions." + (f" {left} word their choices differently: choose again for the rest." if left else "")

    def places(self) -> list[str]:
        """The entries of the bank a fact can go under."""
        from .bankview import places
        return places(_read(self.cfg.data_dir / "experience_bank.md", 10**7))

    def act_add_fact(self, d: dict) -> str:
        """A fact in his own words goes into the bank as it is. No AI: the resumes change the next time they are updated."""
        from .bankview import add_fact
        text, place = _line(d, "text", 2000, "what you did"), _line(d, "place", 300, "where it belongs")
        p = self.cfg.data_dir / "experience_bank.md"
        with Store(self.cfg).locked():
            try:
                new = add_fact(p.read_text(encoding="utf-8"), place, text, date.today().isoformat())
            except (OSError, ValueError):
                raise Refuse("That entry is not in your bank any more. Reload the page.") from None
            write_atomic(p, new)
        self.bump()
        return "It is in your bank. New answers and tailored resumes can use it now. Your base resumes stay as they are."

    def act_edit_answer(self, d: dict) -> str:
        """Change or delete one saved line, in its place."""
        from .cli import saved_answers
        q, new = _text(d, "q", 400, "the question"), " ".join(_text(d, "a", 4000).split())
        p, store = self.cfg.data_dir / "application_answers.md", Store(self.cfg)
        with store.locked():
            if not any(k == q for k, _ in saved_answers(self.cfg)):
                raise Refuse("That line changed meanwhile. Reload the page.")
            lines, out = _read(p, 10**7).splitlines(), []
            for line in lines:
                if line.strip().startswith(f"- {q}:"):
                    if new:
                        out.append(f"- {q}: {new}")
                    continue
                out.append(line)
            write_atomic(p, "\n".join(out).rstrip() + "\n")
        self.bump()
        return "Saved." if new else "Deleted."

    def act_setting(self, d: dict) -> str:
        key, v = d.get("key"), d.get("value")
        if key == "write":
            self.change_notes(lambda n: n.update(write=bool(v)))
            self.start_filler()
            return "Claude writes the forms' longer answers." if v else "The longer answers are left for you."
        if key not in SETTINGS:
            raise Refuse("That setting is not changed here.")
        kind = SETTINGS[key][1]
        ok = {"bool": lambda: isinstance(v, bool), "int": lambda: isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 1000,
              "float": lambda: isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1000,
              "text": lambda: isinstance(v, str) and len(v) <= 200 and "\n" not in v,
              "list": lambda: isinstance(v, list) and all(isinstance(x, str) and x.strip() and "\n" not in x for x in v)}
        if not (v in kind if isinstance(kind, list) else ok[kind]()):
            raise Refuse("That value does not fit this setting.")
        if key == "gemini_account" and v.strip() and not re.fullmatch(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", v.strip()):
            raise Refuse("Write the account's email address, or leave it empty.")
        if key == "availability":
            from .replies import parse_availability
            if unread := parse_availability(v)[1]:
                raise Refuse(f"\"{unread[0]}\" can't be read. Write it like Mon-Fri 13:00-17:00.")
        p = self._cfg_path()
        try:
            write_atomic(p, set_in_toml(_read(p), key, v))
        except ValueError as e:
            raise Refuse(str(e)) from None
        self.fresh_cfg()
        self.bump()
        return "Saved."

    # ---------------- tools and the board itself
    def act_tool(self, d: dict) -> str:
        tool = TOOLS.get(d.get("name"))
        if not tool:
            raise Refuse("There is no such tool.")
        name, done = d["name"], None
        if name in ("inbox", "replies", "sync"):
            def done(task: Task) -> None:
                ok = task.brief()["ok"]
                self.toast(f"{tool[0]}: {'done' if ok else 'did not work. ' + task.last[:160]}.", "go" if ok else "fix")
                self.sheet_error = "" if ok else self.sheet_error
                self.pull()
                self.read_inbox()
        self.run(name, tool[0], tool[2], opens=name == "handshake", done=done)
        return f"{tool[0]}: started."

    def act_stop_task(self, d: dict) -> str:
        task = next((t for t in self.tasks if t.id == d.get("task") and t.running), None)
        if not task:
            raise Refuse("That is not running any more.")
        task.stop()
        return "Stopped."

    def act_fact(self, d: dict) -> str:
        """Something new he did: Claude Code adds it to the bank and asks him before it changes a file."""
        text = _line(d, "text", 2000, "what you did")
        self.window("Add to my experience bank", ["update-resume", text])
        return "Claude opens in a new window and asks before it changes anything."

    def act_chat(self, d: dict) -> str:
        """Claude in a window of its own, with the background of this job, of the whole search, or of the board."""
        kind = d.get("kind")
        if kind not in chats.KINDS:
            raise Refuse("There is no such chat.")
        if not shutil.which("claude"):
            raise Refuse("Claude Code is not on this PC's PATH.")
        if kind == "board":
            self.window("Chat about the Apply board", ["chat", "board"])
            return "Claude opens in a new window. Ask how something works, or say what should change."
        if kind == "consult":
            chats.background(self.cfg, "consult", self.chat_text("claude", "consult"))
            self.window("Career advice", ["chat", "consult"])
            return "Claude opens in a new window and has your numbers, your applications and your list."
        wish = _text(d, "text", 20_000)
        job = self._known_job(d)
        text = self.chat_text("claude", "job", job.id, wish)
        if job.tex.exists() and not Store(self.cfg).is_applied(job.id):
            shutil.copy2(job.tex, job.folder / "resume_before_chat.tex")
        chats.background(self.cfg, job.id, text)
        self.window(f"{job.company}: {job.role}", ["chat", "wish" if wish else "job", job.id])
        return "Claude opens in a new window and makes the changes with you." if wish else "Claude opens in a new window and knows this application."

    def act_install_filler(self, d: dict) -> str:
        if not self.start_filler() or self.filler != "on":
            raise Refuse("The form filler is off, or kitpilot has it.")
        self.open(f"http://127.0.0.1:{self.cfg.autofill_port}/resume-agent.user.js")
        return "Tampermonkey shows an install page: click Install or Update."

    def act_phone(self, d: dict) -> str:
        self.window("Phone alerts", ["pushsetup"])
        return "A new window shows what to do on your phone."

    def act_startup(self, d: dict) -> str:
        make_link(startup_link(), "--no-open") if d.get("on") else startup_link().unlink(missing_ok=True)
        self.bump()
        return "The board starts when you log in." if d.get("on") else "The board starts only from its icon."

    def act_icon(self, d: dict) -> str:
        make_link(desktop_link())
        return "The icon is on your desktop."

    def act_restart(self, d: dict) -> str:
        if any(t.running for t in self.tasks):
            raise Refuse("Something is still running. Wait for it, or stop it under Tools.")
        start_again()
        self.quit.set()
        return "Starting again..."

    def look_for_update(self) -> None:
        behind = commits_behind()
        if behind != self.behind:
            self.behind = behind
            self.bump()

    def watch_updates(self) -> None:
        """Beside the server: asks GitHub every ten minutes whether there is a newer version."""
        self.look_for_update()
        while not self.quit.wait(600):
            self.look_for_update()

    def act_update(self, d: dict) -> str:
        if self.updater is not None:
            raise Refuse("The update is already being installed. Look for its window.")
        if any(t.running for t in self.tasks):
            raise Refuse("Something is still running. Wait for it, or stop it under Tools.")
        self.updater = update_window()
        self.bump()
        return "A new window installs it. The board then comes back by itself."

    def finish_update(self) -> None:
        """Called every second: once the update window is done, a board with the new code takes over."""
        if self.updater is None or self.updater.poll() is None:
            return
        if code_time() <= self.code_time:  # the board's own files did not change, or nothing was installed
            if self.updater.poll() == 0:
                self.toast("The update is installed. The board does not need a restart.")
            else:
                self.toast("Nothing was installed. The update window says why; agentupdate in PowerShell shows it again.", "fix")
            self.updater = None
            self.look_for_update()
        elif not any(t.running for t in self.tasks):  # else try again next second
            self.updater = None
            start_again()
            self.quit.set()

    def act_quit(self, d: dict) -> str:
        if any(t.running for t in self.tasks):
            raise Refuse("Something is still running. Wait for it, or stop it under Tools.")
        self.quit.set()
        return "The board is closed. The icon opens it again."


# ------------------------------------------------------------------------------------------------ the server
class Page(BaseHTTPRequestHandler):
    board: Board

    def log_message(self, *a):  # quiet
        pass

    def _send(self, code: int, body: bytes | str | dict, ctype: str = "application/json; charset=utf-8", **headers) -> None:
        data = json.dumps(body, default=str).encode() if isinstance(body, dict) else body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", headers.pop("Cache_Control", "no-store"))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:  # the tab was closed
            pass

    def _host_ok(self) -> bool:  # a site pointed at this address by DNS still sends its own name
        port = self.server.server_address[1]
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _is_key(self, given: str) -> bool:
        return hmac.compare_digest(given.encode("utf-8", "replace"), self.board.key.encode())

    def _known(self) -> bool:
        try:
            c = SimpleCookie(self.headers.get("Cookie") or "").get(COOKIE)
        except CookieError:
            return False
        return bool(c) and self._is_key(c.value)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"ok": False})
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/ping":
            return self._send(200, {"app": NAME})
        if u.path == "/" and "key" in q:
            if not self._is_key(q["key"]):
                return self._send(403, LOCKED, "text/html; charset=utf-8")
            return self._send(303, "", "text/plain", Location="/",
                              Set_Cookie=f"{COOKIE}={self.board.key}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict")
        if not self._known():
            if u.path == "/" and "in" not in q:
                # The browser holds the cookie back when another site opened this page ("Save to Apply board" does).
                # The page then opens itself once more, and that time the cookie comes along.
                nonce = secrets.token_urlsafe(16)
                return self._send(200, f'<!doctype html><title>Apply board</title><script nonce="{nonce}">location.replace("/?in=1" + location.hash)</script>',
                                  "text/html; charset=utf-8", Content_Security_Policy=f"default-src 'none'; script-src 'nonce-{nonce}'; frame-ancestors 'none'")
            return self._send(403, LOCKED if u.path == "/" else {"ok": False, "key": False},
                              "text/html; charset=utf-8" if u.path == "/" else "application/json; charset=utf-8")
        try:
            if u.path == "/":
                nonce = secrets.token_urlsafe(16)
                return self._send(200, PAGE.read_text(encoding="utf-8").replace("__NONCE__", nonce), "text/html; charset=utf-8",
                                  X_Frame_Options="DENY", Content_Security_Policy=(
                                      f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; img-src 'self' data:; "
                                      "connect-src 'self'; frame-src 'self'; object-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"))
            if u.path == "/api/pulse":
                return self._send(200, self.board.pulse())
            if u.path == "/api/state":
                return self._send(200, self.board.state())
            if u.path == "/api/job":
                return self._send(200, {"ok": True, **self.board.job_view(q.get("id", ""))})
            if u.path == "/api/gemini":
                return self._send(200, {"ok": True, **self.board.gemini(q.get("kind", ""), q.get("id", ""))})
            if u.path == "/api/doc":
                return self._send(200, {"ok": True, **self.board.doc(q.get("kind", ""), q.get("n", ""))})
            if u.path == "/file/applications.csv":
                return self._send(200, _read(self.board.cfg.jobs_dir / "applied.csv", 10**7).encode("utf-8-sig"), "text/csv; charset=utf-8",
                                  Content_Disposition="attachment; filename=applications.csv")
            m = re.fullmatch(r"/file/([0-9a-f]{4,40})/(resume|cover)-([1-3])\.png", u.path)
            p = self.board.pdf(m[1], m[2]) if m else None
            if p and len(shots := self.board.pictures(p)) >= int(m[3]):
                return self._send(200, shots[int(m[3]) - 1], "image/png", Cache_Control="private, max-age=86400")  # its address has the PDF's time
            m = re.fullmatch(r"/file/([0-9a-f]{4,40})/(resume|cover)\.pdf", u.path)
            p = self.board.pdf(m[1], m[2]) if m else None
            if p:
                return self._send(200, p.read_bytes(), "application/pdf",
                                  Content_Disposition=f"inline; filename*=UTF-8''{quote(p.name)}")
        except Refuse as e:
            return self._send(200, {"ok": False, "error": str(e)})
        except (Exception, SystemExit) as e:  # noqa: BLE001 - say it on the page, keep the server up
            return self._send(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})
        self._send(404, {"ok": False})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            return self._send(413, {"ok": False})
        body = self.rfile.read(length)
        # X-Board: a browser lets no other site send it without asking this server first, which never agrees.
        if not self._host_ok() or not self._known() or self.headers.get("X-Board") != "1":
            return self._send(403, {"ok": False, "key": False})
        try:
            d = json.loads(body.decode("utf-8") or "{}")
        except (ValueError, RecursionError):
            d = None
        act = getattr(self.board, f"act_{d['do']}", None) if isinstance(d, dict) and re.fullmatch(r"[a-z_]{1,30}", str(d.get("do"))) else None
        if self.path != "/api/do" or not act:
            return self._send(400, {"ok": False, "error": "There is no such button."})
        try:
            said = act(d)
        except (Refuse, SheetError, SystemExit) as e:
            return self._send(200, {"ok": False, "error": str(e)})
        except Exception as e:  # noqa: BLE001
            return self._send(200, {"ok": False, "error": f"That did not work ({type(e).__name__}: {e})."})
        self._send(200, {"ok": True, **(said if isinstance(said, dict) else {"said": said})})


LOCKED = """<!doctype html><meta charset="utf-8"><title>Apply board</title>
<body style="font:17px/1.6 'Segoe UI',system-ui,sans-serif;max-width:34em;margin:15vh auto;padding:0 24px">
<h1 style="font-size:24px">This window does not have the board's key</h1>
<p>Open the board with the <b>Apply board</b> icon on your desktop, or type <code>applyboard</code> in PowerShell.</p>"""


def serve(board: Board, port: int) -> ThreadingHTTPServer:
    handler = type("BoardPage", (Page,), {"board": board})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    return server


def running(cfg: Config) -> str:
    """The address (with the key) of a board that is already open, or ''."""
    import httpx
    try:
        r = httpx.get(f"http://127.0.0.1:{cfg.board_port}/ping", timeout=1.5)
        if r.json().get("app") != NAME:
            return ""
    except (httpx.HTTPError, ValueError, AttributeError):
        return ""
    return address(cfg)


def address(cfg: Config) -> str:
    return f"http://127.0.0.1:{cfg.board_port}/?key={_read(cfg.jobs_dir / 'board_key.txt').strip()}"


# ------------------------------------------------------------------------------------------------ starting it
def code_time() -> float:
    """When the agent's code last changed: later than at the start means an update waits for a restart."""
    here = Path(__file__).parent
    return max(_mtime(p) for p in [*here.glob("*.py"), PAGE])


def commits_behind(root: Path = ROOT) -> int:
    """How many commits GitHub's main has that this copy lacks. 0 on another branch, without git, or offline."""
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=60, check=True,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
    try:
        if git("branch", "--show-current") != "main":
            return 0
        git("fetch", "--quiet", "origin", "main")
        return int(git("rev-list", "--count", "HEAD..FETCH_HEAD"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


# agentupdate, as he would type it: it waits for runs that are going, and stays open if it did not work.
UPDATE = """
while (@(Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'py*' -and $_.CommandLine -like '*resume_tools*' }).Count) {
  Write-Host 'Waiting for the resume-agent run that is going to finish...'; Start-Sleep 5 }
if (-not (Get-Command agentupdate -ErrorAction SilentlyContinue)) { Read-Host 'agentupdate is not set up. Run setup.ps1 once. Press Enter to close'; exit 1 }
agentupdate
if ($LASTEXITCODE) { Read-Host 'The update did not finish. Press Enter to close'; exit 1 }
"""


def update_window() -> subprocess.Popen:
    """A window of its own, because setup may ask him something."""
    if os.name != "nt":
        raise Refuse("The board updates itself on Windows only. Run git pull.")
    packed = base64.b64encode(UPDATE.encode("utf-16-le")).decode()
    return subprocess.Popen(["powershell", "-ExecutionPolicy", "Bypass", "-EncodedCommand", packed], cwd=ROOT,
                            creationflags=subprocess.CREATE_NEW_CONSOLE)


def desktop_link() -> Path:
    return _shell_folder("Desktop") / "Apply board.lnk"


def startup_link() -> Path:
    return Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft/Windows/Start Menu/Programs/Startup/Apply board.lnk"


def _shell_folder(name: str) -> Path:
    """The real desktop, which OneDrive may have moved."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            return Path(os.path.expandvars(winreg.QueryValueEx(k, name)[0]))
    except (ImportError, OSError):
        return Path.home() / name


def make_link(at: Path, args: str = "") -> None:
    """A Windows shortcut that starts the board in a minimized window. Paths travel in the environment, unquoted."""
    if os.name != "nt":
        raise Refuse("Icons are made on Windows only.")
    script = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:AB_LINK); $s.TargetPath = $env:AB_PY; "
              "$s.Arguments = $env:AB_ARGS; $s.WorkingDirectory = $env:AB_ROOT; $s.WindowStyle = 7; $s.IconLocation = $env:AB_ICON; "
              "$s.Description = 'Apply board: jobs, applications and interviews'; $s.Save()")
    env = {**os.environ, "AB_LINK": str(at), "AB_PY": sys.executable, "AB_ARGS": f'"{LAUNCHER}" {args}'.strip(), "AB_ROOT": str(ROOT),
           "AB_ICON": str(PAGE.with_name("board.ico"))}
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=env, capture_output=True, text=True)
    if r.returncode or not at.exists():
        raise Refuse(f"The icon could not be made. {(r.stderr or '').strip()[:200]}")


def start_again() -> None:
    """A new board in a new minimized window; it waits until this one let go of the address."""
    info = None
    if os.name == "nt":
        info = subprocess.STARTUPINFO()
        info.dwFlags, info.wShowWindow = subprocess.STARTF_USESHOWWINDOW, 7
    subprocess.Popen([sys.executable, str(LAUNCHER), "--no-open"], cwd=ROOT, startupinfo=info,
                     env={**os.environ, "APPLY_BOARD_WAIT": "15"}, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


def talk_window(cfg: Config, packed: str) -> None:
    """`board --window`: one command that needs Ryan at the keyboard. Only the kinds listed here."""
    from . import cli
    d = json.loads(base64.urlsafe_b64decode(packed))
    argv = [str(x) for x in d["argv"]]
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetConsoleTitleW(str(d.get("title") or "resume-agent"))
    claude, env = prepare.claude_env()
    try:
        if argv[0] == "fill":
            import argparse
            job = Store(cfg).find_job(argv[1])
            if job and claude:
                cli.run_form_session(cfg, argparse.Namespace(form_model="sonnet", form_effort="low"), claude, job, env, True)
                return
            print("Claude Code isn't on PATH." if job else "That job is gone.")
        elif argv[0] == "chat" and claude:
            kind = argv[1]
            where, model = ROOT, {"board": cfg.board_model, "consult": cfg.consult_model}.get(kind, cfg.chat_model)
            if kind == "board":
                where = chats.workshop()
                about = chats.background(cfg, "board", chats.board_for_claude(ROOT, where, cfg.board_port))
            else:
                about = cfg.jobs_dir / "chats" / f"{'consult' if kind == 'consult' else argv[2]}.md"
            subprocess.call([claude, "--model", model, "--append-system-prompt-file", str(about), chats.FIRST[kind]], cwd=where, env=env)
            return
        elif argv[0] == "update-resume" and claude:
            subprocess.call([claude, "--model", cfg.fact_model, f"/update-resume {argv[1]}"], cwd=ROOT, env=env)
            return
        elif argv[0] in ("chat", "update-resume"):
            print("Claude Code isn't on PATH.")
        elif argv[0] in ("mock", "pushsetup"):
            cli.main(argv)
    except SystemExit as e:
        if e.code:
            print(e.code)
    except (RuntimeError, OSError, subprocess.CalledProcessError) as e:  # the window must not close before he read it
        print(f"That did not work: {e}")
    input("\nPress Enter to close this window.")


def cmd_board(a, cfg: Config) -> None:
    """The Apply board: http://127.0.0.1:8767, opened with its icon or `applyboard`."""
    if a.step:
        return prepare.run_step(cfg, a.step)
    if a.window:
        return talk_window(cfg, a.window)
    if a.icon:
        try:
            make_link(desktop_link())
        except Refuse as e:
            sys.exit(str(e))
        print(f"The Apply board icon is on your desktop: {desktop_link()}")
        return
    from .cli import _open, folder_trusted, migrate
    if at := running(cfg):
        if not os.environ.get("APPLY_BOARD_WAIT"):
            print("The Apply board is already open.")
            return None if a.no_open else _open(at)
    board, server, until = Board(cfg), None, time.time() + float(os.environ.pop("APPLY_BOARD_WAIT", "0") or 0)
    while server is None:
        try:
            if running(cfg):
                raise OSError("the old one is still closing")
            server = serve(board, cfg.board_port)
        except OSError as e:
            if time.time() >= until:
                sys.exit(f"The Apply board can't use its address, port {cfg.board_port} ({e}). Close what uses it, or set "
                         "board_port in config.toml.")
            time.sleep(0.3)
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetConsoleTitleW("Apply board - keep this window open")
    if shutil.which("claude") and folder_trusted() is False:
        print("Open this folder in Claude Code once (run `claude` here and accept the trust prompt), or Claude can't fill forms.")
    migrate(cfg, quiet=True)
    board.begin()
    threading.Thread(target=board.watch_updates, daemon=True).start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"The Apply board is open at http://127.0.0.1:{cfg.board_port}. Keep this window open; close it to stop the board.")
    if not a.no_open:
        _open(address(cfg))
    try:
        while not board.quit.wait(1):
            board.finish_update()
        time.sleep(0.6)  # the last answer goes out
    except KeyboardInterrupt:
        pass
    server.shutdown()
    server.server_close()  # the address is free for the next one
