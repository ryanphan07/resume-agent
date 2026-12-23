"""Job queue, applied list, per-job state, and event history. All plain files in jobs/ and resumes/,
so every step can be resumed after an interruption."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import time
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


# ------------------------------------------------------------------ ids
AGE_FREE_DAYS, AGE_RATE, AGE_CAP = 7, 0.1, 3.0  # queue rows lose 0.1 points a day after a week, at most 3


def _score(r: dict) -> float:
    try:
        return float(r.get("score") or 0)
    except ValueError:
        return 0.0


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


def norm_url(url: str) -> str:
    u = urlparse(url.strip())
    q = parse_qs(u.query)
    keep = {k: q[k] for k in ("gh_jid", "jobId", "jid", "id", "token") if k in q}
    path = re.sub(r"/(application|apply)/?$", "", u.path.rstrip("/"))
    return f"{u.netloc.lower().removeprefix('www.')}{path}" + ("?" + "&".join(f"{k}={v[0]}" for k, v in sorted(keep.items())) if keep else "")


def job_id(url: str = "", company: str = "", role: str = "") -> str:
    key = norm_url(url) if url else f"{company_key(company)}|{role.lower().strip()}"
    return hashlib.sha1(key.encode()).hexdigest()[:10]


def slug(s: str, n: int = 40) -> str:
    return (re.sub(r"[^A-Za-z0-9]+", "", s) or "Company")[:n]


# ------------------------------------------------------------------ csv helpers
def _read_csv(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _write_csv(p: Path, fields: list[str], rows: list[dict]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})
    tmp.replace(p)  # atomic: a crash never leaves a half-written file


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

    # ---------------- history
    def log(self, event: str, **rec) -> None:
        rec = {"time": datetime.now().isoformat(timespec="seconds"), "event": event, **rec}
        with open(self.history_p, "a", encoding="utf-8") as f:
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

    # ---------------- queue
    def queue(self) -> list[dict]:
        """Queue rows, best first by effective score (score minus an age penalty, so stale jobs sink)."""
        rows = _read_csv(self.queue_p)
        if any(_score(r) > 50 for r in rows):
            rows = self._rescale(rows)
        rows.sort(key=lambda r: -effective_score(r))
        return rows

    def _rescale(self, rows: list[dict]) -> list[dict]:
        """Rows from the old hand-ranked shortlist had scores 100, 99, 98... that sat above every new find.
        Re-score them on the findjobs scale (one time; scores stay under 50 afterwards)."""
        from .findjobs import rescore_row
        for r in rows:
            if _score(r) > 50:
                r["score"] = str(rescore_row(self.cfg, r))
        self.save_queue(rows)
        return rows

    def save_queue(self, rows: list[dict]) -> None:
        _write_csv(self.queue_p, QUEUE_FIELDS, rows)

    def add_to_queue(self, row: dict, top: bool = False) -> bool:
        rows = self.queue()
        row.setdefault("id", job_id(row.get("url", ""), row.get("company", ""), row.get("role", "")))
        if any(r["id"] == row["id"] for r in rows) or self.is_applied(row["id"], row.get("url", "")):
            return False
        row.setdefault("date_added", date.today().isoformat())
        if top:
            row["score"] = str(round(max([effective_score(r) for r in rows] + [0]) + 1 + age_penalty(row), 2))
        rows.append(row)
        self.save_queue(rows)
        return True

    def remove_from_queue(self, jid: str) -> dict | None:
        rows = self.queue()
        hit = next((r for r in rows if r["id"] == jid), None)
        if hit:
            self.save_queue([r for r in rows if r["id"] != jid])
        return hit

    # ---------------- applied
    def applied(self) -> list[dict]:
        return _read_csv(self.applied_p)

    def is_applied(self, jid: str, url: str = "") -> bool:
        n = norm_url(url) if url else None
        return any(r["id"] == jid or (n and r.get("url") and norm_url(r["url"]) == n) for r in self.applied())

    def company_names(self) -> list[str]:
        """Every company on the job list or the applied list."""
        return sorted({r["company"] for r in self.queue() + self.applied() if r.get("company")})

    def add_applied(self, row: dict) -> bool:
        rows = self.applied()
        if any(r["id"] == row["id"] for r in rows):
            return False
        rows.append(row)
        _write_csv(self.applied_p, APPLIED_FIELDS, rows)
        return True

    def replace_applied(self, rows: list[dict]) -> None:
        _write_csv(self.applied_p, APPLIED_FIELDS, rows)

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
                since = (date.today() - timedelta(days=r.days or 365)).isoformat()
                used = [a for a in self.applied() if any(same_company(a.get("company", ""), n) for n in r.names)
                        and (a.get("date_applied") or "")[:10] >= since]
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
    def current(self) -> dict | None:
        if not self.current_p.exists():
            return None
        try:
            cur = json.loads(self.current_p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None
        job = self.load_job(Path(cur["folder"]))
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
            self.current_p.write_text(json.dumps({"id": job.id, "folder": str(job.folder)}), encoding="utf-8")

    def job_folder(self, company: str, role: str, jid: str) -> Path:
        base = self.cfg.resumes_dir / slug(company)
        for cand in (base, self.cfg.resumes_dir / f"{slug(company)}_{slug(role, 30)}",
                     self.cfg.resumes_dir / f"{slug(company)}_{slug(role, 30)}_{jid[:4]}"):
            meta = cand / "job.json"
            if not cand.exists() or not meta.exists() or json.loads(meta.read_text(encoding="utf-8")).get("id") == jid:
                return cand
        return base

    def load_job(self, folder: Path) -> "Job | None":
        p = folder / "job.json"
        if not p.exists():
            return None
        d = json.loads(p.read_text(encoding="utf-8"))
        d["folder"] = folder
        return Job(**{k: v for k, v in d.items() if k in Job.__dataclass_fields__})

    def find_job(self, jid: str) -> "Job | None":
        for meta in self.cfg.resumes_dir.glob("*/job.json"):
            try:
                if json.loads(meta.read_text(encoding="utf-8")).get("id") == jid:
                    return self.load_job(meta.parent)
            except json.JSONDecodeError:
                continue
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
        (self.folder / "job.json").write_text(json.dumps(d, indent=1), encoding="utf-8")
