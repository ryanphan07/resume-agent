"""Job queue, applied list, per-job state, and event history. All plain files in jobs/ and resumes/,
so every step can be resumed after an interruption."""

from __future__ import annotations

import codecs
import csv
import hashlib
import io
import json
import os
import re
import sys
import threading
import time
from contextlib import contextmanager
from functools import wraps
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .data import Config, company_key, parse_rules, same_company

QUEUE_FIELDS = ["id", "score", "company", "role", "location", "url", "base_hint", "source", "date_posted",
                "date_added", "flags", "reason"]
APPLIED_FIELDS = ["id", "date_applied", "company", "role", "location", "url", "base", "cover_letter", "folder",
                  "source", "status", "mode", "date_posted", "lag_days"]
STEPS = ["posting", "resume", "application", "submitted"]


# ------------------------------------------------------------------ one writer at a time
# The night job, autopilot and a typed command can all run at once. Whoever reads a file under jobs/, changes it and
# writes it back does so inside locked(), and every rewrite goes through write_atomic(). The lock is for that short
# step only: never hold it while Claude, the network or a form is running.
LOCK_NAME = ".lock"
LOCK_TIMEOUT = 20.0
REPLACE_TIMEOUT = 5.0  # Windows refuses to replace a file another program has open; readers let go quickly

if os.name == "nt":
    import msvcrt

    def _try_lock(f) -> bool:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(f) -> bool:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def _unlock(f) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


class LockTimeout(SystemExit):
    """A SystemExit, so it stops the command with its message and no "skip this step" handler swallows it."""

    def __init__(self, path: Path):
        super().__init__(f"Another run has been holding {path} for {LOCK_TIMEOUT:g} seconds, so nothing was "
                         "changed. Let it finish (or close it), then run this again.")


_threads = threading.RLock()  # threads of this process take turns here; the file lock is between processes
_depth: dict[str, int] = {}  # lock path -> how many locked() blocks this process is inside


@contextmanager
def locked(jobs_dir: Path):
    """Hold the one lock for everything under jobs/. Safe to nest inside itself."""
    path = Path(jobs_dir) / LOCK_NAME
    deadline = time.monotonic() + LOCK_TIMEOUT
    if not _threads.acquire(timeout=LOCK_TIMEOUT):
        raise LockTimeout(path)
    try:
        key = os.path.abspath(path)
        if _depth.get(key):
            _depth[key] += 1
            try:
                yield
            finally:
                _depth[key] -= 1
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a+b") as f:
            while not _try_lock(f):
                if time.monotonic() >= deadline:
                    raise LockTimeout(path)
                time.sleep(0.02)
            _depth[key] = 1
            try:
                yield
            finally:
                del _depth[key]
                _unlock(f)
    finally:
        _threads.release()


def locks_jobs(fn):
    """For fn(cfg, ...) that reads a file under jobs/, changes it and writes it back, with nothing slow in between."""
    @wraps(fn)
    def run(cfg, *args, **kwargs):
        with locked(cfg.jobs_dir):
            return fn(cfg, *args, **kwargs)
    return run


@contextmanager
def try_locked(path: Path):
    """Yield True while holding `path`, or False at once if another run holds it. The system lets go of it when a
    run dies, so it also tells whether that run is still alive. Nothing ever waits on it."""
    with open(path, "a+b") as f:
        got = _try_lock(f)
        try:
            yield got
        finally:
            if got:
                _unlock(f)


def replace_file(src: Path, dst: Path) -> None:
    """os.replace, waiting out a reader that has the file open (Windows)."""
    deadline = time.monotonic() + REPLACE_TIMEOUT
    while True:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


def write_atomic(p: Path, text: str, newline: str | None = None) -> None:
    """Write a temporary file beside p, then replace p with it: a crash never leaves a half-written file."""
    p = Path(os.path.realpath(p))
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")  # two runs never share one
    try:
        with open(tmp, "w", encoding="utf-8", newline=newline) as f:
            f.write(text)
        replace_file(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


# ------------------------------------------------------------------ ids
AGE_FREE_DAYS, AGE_RATE, AGE_CAP = 7, 0.1, 3.0  # queue rows lose 0.1 points a day after a week, at most 3


def _score(r: dict) -> float:
    try:
        return float(r.get("score") or 0)
    except ValueError:
        return 0.0


TOP_DAYS = 3  # how long a new posting keeps the front spot it got for being new


def _front_spot(r: dict) -> set[str]:
    """Why a row was put in front by itself: "fresh" (a strong match, hours old) or "priority" (a top-choice company)."""
    return {f.strip() for f in (r.get("flags") or "").split(";")} & {"fresh", "priority"}


def _front_spot_over(r: dict) -> bool:
    try:
        return bool(_front_spot(r)) and (date.today() - date.fromisoformat((r.get("date_added") or "")[:10])).days > TOP_DAYS
    except ValueError:
        return False


def _without_front_spot(r: dict) -> None:
    r["flags"] = "; ".join(f.strip() for f in (r.get("flags") or "").split(";") if f.strip() and f.strip() not in ("fresh", "priority"))
    r["reason"] = re.sub(r", posted (in the last few hours|today)", "", r.get("reason") or "")


def age_penalty(r: dict) -> float:
    """Points a queue row loses for age: counted from the posting date (or the day it was queued)."""
    d = (r.get("date_posted") or "")[:10] or (r.get("date_added") or "")[:10]
    try:
        age = (date.today() - date.fromisoformat(d)).days
    except ValueError:
        return 0.0
    return min(AGE_CAP, max(0, age - AGE_FREE_DAYS) * AGE_RATE)


def effective_score(r: dict) -> float:
    return _score(r) - age_penalty(r)


JOB_PARAMS = ("pid", "job", "req", "jobid", "reqid", "requisitionid")  # name the job on some sites; any case


def norm_url(url: str) -> str:
    u = urlparse(url.strip())
    q = parse_qs(u.query)
    keep = {k: v for k, v in q.items() if k in ("gh_jid", "jobId", "jid", "id", "token") or k.lower() in JOB_PARAMS}
    path = re.sub(r"/(application|apply)/?$", "", u.path.rstrip("/"))
    return f"{u.netloc.lower().removeprefix('www.')}{path}" + ("?" + "&".join(f"{k}={v[0]}" for k, v in sorted(keep.items())) if keep else "")


def posting_key(url: str) -> str:
    """The posting by the site's own number, or "" for any other site. Job lists write one posting with different
    links, which norm_url keeps apart. Only known sites: some put one board or customer id in every link, so
    "any long number in the link" would merge all their jobs. Ids are never made from this."""
    u = urlparse((url or "").strip())
    host = (u.hostname or "").removeprefix("www.")
    path = u.path.rstrip("/")
    on = lambda *sites: any(host == s or host.endswith("." + s) for s in sites)
    gh_jid = parse_qs(u.query).get("gh_jid", [""])[0]
    if gh_jid.isdecimal():
        return f"greenhouse:{gh_jid}"
    if on("greenhouse.io"):
        m = re.search(r"/jobs/(\d+)(?=/|$)", path)
        return f"greenhouse:{m[1]}" if m else ""
    if on("myworkdayjobs.com"):
        last = re.sub(r"/(apply|application)(/[^/]*)?$", "", path).rsplit("/", 1)[-1]
        if "_" not in last:
            return ""
        req = re.sub(r"-\d{1,2}$", "", last.rsplit("_", 1)[1])  # -1, -2: the same requisition, another location
        # R-12345 keeps its number: only one or two digits are a location mark. No 3 digits, no requisition number.
        return f"workday:{host.split('.')[0]}:{req.upper()}" if re.search(r"\d{3}", req) else ""
    if on("amazon.jobs"):
        m = re.search(r"/jobs/(\d+)(?=/|$)", path)
        return f"amazon:{m[1]}" if m else ""
    if on("bytedance.com", "joinbytedance.com", "lifeattiktok.com"):
        m = re.search(r"/(\d{15,})(?=/|$)", path)
        return f"bytedance:{m[1]}" if m else ""
    return ""


def job_id(url: str = "", company: str = "", role: str = "") -> str:
    key = norm_url(url) if url else f"{company_key(company)}|{role.lower().strip()}"
    return hashlib.sha1(key.encode()).hexdigest()[:10]


def slug(s: str, n: int = 40) -> str:
    return (re.sub(r"[^A-Za-z0-9]+", "", s) or "Company")[:n]


# ------------------------------------------------------------------ csv helpers
DATE_COLUMNS = ("date_applied", "date_posted", "date_added", "last_contact")
# M/D/YYYY or M/D/YY, as Excel writes a date back, with the time it may put after it
_SLASH_DATE = re.compile(r"([0-9]{1,2})/([0-9]{1,2})/([0-9]{4}|[0-9]{2})"
                         r"(?: +[0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?(?: *[AaPp][Mm])?)?")


def _iso_date(value: str) -> str:
    """A month-first slash date as YYYY-MM-DD. Anything else, impossible dates included, comes back as it was."""
    m = _SLASH_DATE.fullmatch(value)
    if not m:
        return value
    month, day, year = (int(g) for g in m.groups())
    try:
        return date(year + 2000 if len(m[3]) == 2 else year, month, day).isoformat()
    except ValueError:
        return value


def read_csv_rows(p: Path) -> list[dict]:
    """The rows of one of the lists in jobs/, which Excel may have saved: UTF-8 with or without its invisible
    first mark, or else Windows' own encoding, and slash dates. Only reads; the next save writes it back clean."""
    if not p.exists():
        return []
    raw = p.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.removeprefix(codecs.BOM_UTF8).decode("cp1252", errors="replace")
    rows = list(csv.DictReader(io.StringIO(text, newline="")))
    for r in rows:
        for k in DATE_COLUMNS:
            if r.get(k):
                r[k] = _iso_date(r[k])
    return rows


def _write_csv(p: Path, fields: list[str], rows: list[dict]) -> None:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k, "") for k in fields})
    write_atomic(p, buf.getvalue(), newline="")


def _applied_since(value: str | None, since: date) -> bool:
    """Whether an application dated `value` counts in a window starting at `since`. A date that can't be read
    counts: a job skipped by mistake costs one job, an application over a company's limit can't be taken back."""
    if not value:
        return False
    try:
        return date.fromisoformat(value[:10]) >= since
    except ValueError:
        return True


# ------------------------------------------------------------------ job.json
def _read_job(p: Path) -> dict | None:
    """job.json as a dict, or None if it's damaged (cut off, not JSON, or missing what a job needs)."""
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and all(k in d for k in ("id", "company", "role")) else None


def with_link(line: str, url: str) -> str:
    """A printed line about a job that leaves the list keeps its posting link, so it can still be opened."""
    return f"{line}\n      {url}" if url else line


class Store:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.dir = cfg.jobs_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        cfg.resumes_dir.mkdir(parents=True, exist_ok=True)

    # paths
    queue_p = property(lambda s: s.dir / "queue.csv")
    applied_p = property(lambda s: s.dir / "applied.csv")
    history_p = property(lambda s: s.dir / "history.jsonl")
    # Interactive runs use jobs/current.json; overnight prep runs set RESUME_AGENT_POINTER=prep so the
    # two never collide.
    current_p = property(lambda s: s.dir / f"{os.environ.get('RESUME_AGENT_POINTER', 'current')}.json")
    other_pointer_p = property(lambda s: s.dir / ("current.json" if os.environ.get("RESUME_AGENT_POINTER", "current") != "current" else "prep.json"))
    postings_dir = property(lambda s: s.dir / "postings")

    def locked(self):
        return locked(self.dir)

    # ---------------- history
    def log(self, event: str, **rec) -> None:
        rec = {"time": datetime.now().isoformat(timespec="seconds"), "event": event, **rec}
        with self.locked(), open(self.history_p, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    def history(self) -> list[dict]:
        if not self.history_p.exists():
            return []
        out = []
        for line in self.history_p.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        return out

    def skipped_ids(self) -> set[str]:
        return {h["id"] for h in self.history() if h.get("event") == "skipped" and h.get("id")}

    def skipped_urls(self) -> set[str]:
        """norm_url of every skipped link (matches a job whose id was made before norm_url kept pid=, job=, req=)."""
        return {norm_url(h["url"]) for h in self.history() if h.get("event") == "skipped" and h.get("url")}

    def skipped_postings(self) -> set[str]:
        """posting_key of every skipped link that has one."""
        return {k for h in self.history() if h.get("event") == "skipped" and (k := posting_key(h.get("url", "")))}

    def merged_urls(self) -> list[str]:
        """Links of rows that left the list as a second row of one posting (doubles.py). Not skipped by Ryan: they
        are only never offered again."""
        return [h["url"] for h in self.history() if h.get("event") == "merged" and h.get("url")]

    def stored_id(self, url: str) -> str:
        """The id this link is already stored under (queue, applied list or a job folder), or ''. Ids are never
        recomputed: a link with pid=, job= or req= saved before norm_url kept those keeps the id it got then."""
        if not url:
            return ""
        n = norm_url(url)
        rows = self.queue() + self.applied()
        rows += [d for meta in self.cfg.resumes_dir.glob("*/job.json") if (d := _read_job(meta))]
        return next((r["id"] for r in rows if r.get("id") and r.get("url") and norm_url(r["url"]) == n), "")

    # ---------------- queue
    def queue(self) -> list[dict]:
        """Queue rows, best first by effective score (score minus an age penalty, so stale jobs sink)."""
        rows = read_csv_rows(self.queue_p)
        if any(_score(r) > 50 or _front_spot_over(r) for r in rows):
            with self.locked():
                rows = self._rescale(read_csv_rows(self.queue_p))
        rows.sort(key=lambda r: -effective_score(r))
        return rows

    def _rescale(self, rows: list[dict]) -> list[dict]:
        """Put rows back on the findjobs scale when their high score no longer means anything: the old hand-ranked
        shortlist (100, 99, 98...), and postings that went to the front for being new. Each of those got one point more
        than the best row, so without this last month's "fresh" jobs stay above this week's for good."""
        from .findjobs import rescore_row
        for r in rows:
            if _front_spot_over(r):
                _without_front_spot(r)
            elif _score(r) <= 50 or _front_spot(r):
                continue
            r["score"] = str(rescore_row(self.cfg, r))
        # Those still in front keep their order there, right above the rest instead of 40 points above it.
        front = sorted((r for r in rows if _front_spot(r) and _score(r) > 20), key=effective_score)
        for n, r in enumerate(front):
            best = max([effective_score(x) for x in rows if not any(x is f for f in front[n:])] + [0])
            r["score"] = str(round(best + 1 + age_penalty(r), 2))
        self.save_queue(rows)
        return rows

    def save_queue(self, rows: list[dict]) -> None:
        """Replace the whole list. To change what's there, use edit_queue() so no other run's change is lost."""
        with self.locked():
            _write_csv(self.queue_p, QUEUE_FIELDS, rows)

    @contextmanager
    def edit_queue(self):
        """The queue rows, read inside the lock; the list as the block leaves it is saved."""
        with self.locked():
            rows = self.queue()
            yield rows
            self.save_queue(rows)

    @staticmethod
    def put_on_top(row: dict, rows: list[dict]) -> None:
        """One point above the best effective score, plus the row's own age penalty. By hand, so it doesn't wear off."""
        _without_front_spot(row)
        row["score"] = str(round(max(effective_score(r) for r in rows) + 1 + age_penalty(row), 2))

    def add_to_queue(self, row: dict, top: bool = False) -> bool:
        with self.locked():
            rows = self.queue()
            url = row.get("url", "")
            row.setdefault("id", job_id(url, row.get("company", ""), row.get("role", "")))
            n = norm_url(url) if url else None
            k = posting_key(url)
            if any(r["id"] == row["id"] or (n and r.get("url") and norm_url(r["url"]) == n)
                   or (k and posting_key(r.get("url", "")) == k) for r in rows) \
                    or self.is_applied(row["id"], url):
                return False
            row.setdefault("date_added", date.today().isoformat())
            if top:
                row["score"] = str(round(max([effective_score(r) for r in rows] + [0]) + 1 + age_penalty(row), 2))
            rows.append(row)
            self.save_queue(rows)
            return True

    def remove_from_queue(self, jid: str) -> dict | None:
        with self.locked():
            rows = self.queue()
            hit = next((r for r in rows if r["id"] == jid), None)
            if hit:
                self.save_queue([r for r in rows if r["id"] != jid])
            return hit

    # ---------------- applied
    def applied(self) -> list[dict]:
        return read_csv_rows(self.applied_p)

    def is_applied(self, jid: str, url: str = "") -> bool:
        n = norm_url(url) if url else None
        k = posting_key(url)
        return any(r["id"] == jid or (n and r.get("url") and norm_url(r["url"]) == n)
                   or (k and posting_key(r.get("url", "")) == k) for r in self.applied())

    def company_names(self) -> list[str]:
        """Every company on the job list or the applied list."""
        return sorted({r["company"] for r in self.queue() + self.applied() if r.get("company") not in (None, "", "?")})

    def add_applied(self, row: dict) -> bool:
        with self.locked():
            rows = self.applied()
            if any(r["id"] == row["id"] for r in rows):
                return False
            rows.append(row)
            _write_csv(self.applied_p, APPLIED_FIELDS, rows)
            return True

    def replace_applied(self, rows: list[dict]) -> None:
        """Save changed rows. Nothing ever removes an application, so one another run recorded since `rows` was
        read is kept."""
        with self.locked():
            have = {r["id"] for r in rows}
            _write_csv(self.applied_p, APPLIED_FIELDS, rows + [r for r in self.applied() if r["id"] not in have])

    def prior_applications(self, company: str) -> list[dict]:
        return [r for r in self.applied() if same_company(r.get("company", ""), company)]

    # ---------------- company rules
    def rule_blocks(self, company: str, rules_text: str) -> list[str]:
        out = []
        for r in parse_rules(rules_text):
            if not any(same_company(company, n) for n in r.names):
                continue
            if r.kind == "block" and (r.until is None or date.today() < r.until):
                out.append(f"BLOCKED until {r.until or 'further notice'}: {r.reason}")
            if r.kind == "limit":
                since = date.today() - timedelta(days=r.days or 365)
                used = [a for a in self.applied() if any(same_company(a.get("company", ""), n) for n in r.names)
                        and _applied_since(a.get("date_applied"), since)]
                if len(used) >= r.max:
                    out.append(f"LIMIT REACHED ({len(used)}/{r.max} in {r.days} days): {r.reason}")
                elif used:
                    out.append(f"LIMIT NOTE ({len(used)}/{r.max} in {r.days} days): {r.reason}")
            if r.kind == "cap":
                used = [a for a in self.applied() if any(same_company(a.get("company", ""), n) for n in r.names)]
                if len(used) >= r.max:
                    out.append(f"CAP REACHED ({len(used)}/{r.max}): {r.reason}")
                else:
                    out.append(f"CAP NOTE ({len(used)}/{r.max} used): {r.reason}")
        return out

    # ---------------- current job + job folders
    def current(self) -> "Job | None":
        if not self.current_p.exists():
            return None
        try:
            cur = json.loads(self.current_p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None
        job = self.load_job(Path(cur["folder"]))  # a damaged job.json: it says so, and there's no current job
        return job if job and job.status == "in_progress" else None

    def busy_elsewhere(self) -> str:
        """Job id held by the other pointer (interactive vs overnight prep), if any."""
        p = self.other_pointer_p
        try:
            return json.loads(p.read_text(encoding="utf-8")).get("id", "") if p.exists() else ""
        except json.JSONDecodeError:
            return ""

    def set_current(self, job: "Job | None") -> None:
        if job is None:
            self.current_p.unlink(missing_ok=True)
        else:
            write_atomic(self.current_p, json.dumps({"id": job.id, "folder": str(job.folder)}))

    def job_folder(self, company: str, role: str, jid: str) -> Path:
        base = self.cfg.resumes_dir / slug(company)
        for cand in (base, self.cfg.resumes_dir / f"{slug(company)}_{slug(role, 30)}",
                     self.cfg.resumes_dir / f"{slug(company)}_{slug(role, 30)}_{jid[:4]}"):
            meta = cand / "job.json"
            if not cand.exists() or not meta.exists() or (_read_job(meta) or {}).get("id") == jid:
                return cand
        if (base / "job.json").exists() and _read_job(base / "job.json") is None:
            return self.cfg.resumes_dir / f"{slug(company)}_{slug(role, 30)}_{jid}"  # never over a damaged one
        return base

    def load_job(self, folder: Path) -> "Job | None":
        p = folder / "job.json"
        if not p.exists():
            return None
        d = _read_job(p)
        if d is None:
            print(f"WARNING: {p} is damaged and can't be read, so that job is ignored. The file is left as it is; "
                  "fix or delete it.", file=sys.stderr)
            return None
        d["folder"] = folder
        return Job(**{k: v for k, v in d.items() if k in Job.__dataclass_fields__})

    def find_job(self, jid: str) -> "Job | None":
        for meta in self.cfg.resumes_dir.glob("*/job.json"):
            if (_read_job(meta) or {}).get("id") == jid:
                return self.load_job(meta.parent)
        return None


@dataclass
class Job:
    id: str
    company: str
    role: str
    folder: Path
    url: str = ""
    location: str = ""
    source: str = ""
    base: str = ""
    status: str = "in_progress"  # in_progress | parked | applied | skipped
    created: float = field(default_factory=time.time)
    steps: dict = field(default_factory=dict)  # step -> ISO time done (or "n/a")
    cover_letter: str = ""  # "", "uploaded", "pasted", "not offered"
    notes: str = ""
    retailor: str = ""  # custom tailoring a usage limit interrupted (its `why`); the next run does it
    mode: str = ""  # how the resume was made: fresh | reused, plus "+deep" (for jobstats)

    @property
    def tex(self) -> Path:
        return self.folder / f"Ryan_Phan_Resume_{slug(self.company)}.tex"

    @property
    def pdf(self) -> Path:
        return self.tex.with_suffix(".pdf")

    @property
    def cover_pdf(self) -> Path:
        return self.folder / f"Ryan_Phan_CoverLetter_{slug(self.company)}.pdf"

    @property
    def next_step(self) -> str:
        return next((s for s in STEPS if s not in self.steps), "done")

    def mark(self, step: str, value: str | None = None) -> None:
        self.steps[step] = value or datetime.now().isoformat(timespec="seconds")

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        d = asdict(self)
        d["folder"] = str(self.folder)
        write_atomic(self.folder / "job.json", json.dumps(d, indent=1))
