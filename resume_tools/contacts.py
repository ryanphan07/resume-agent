"""People who can refer Ryan or answer questions: the highest-return part of a job search (a referred application
gets an interview far more often than a cold one). Kept in jobs/contacts.csv on this PC; no Claude."""

from __future__ import annotations

import csv
import io
from datetime import date
from pathlib import Path

from .data import Config, same_company
from .store import locks_jobs, write_atomic

FIELDS = ["n", "name", "company", "role", "how", "link", "email", "status", "last_contact", "notes"]
STATUSES = ["new", "asked", "replied", "referred", "declined", "no-reply"]


def path(cfg: Config) -> Path:
    return cfg.jobs_dir / "contacts.csv"


def load(cfg: Config) -> list[dict]:
    p = path(cfg)
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save(cfg: Config, rows: list[dict]) -> None:
    f = io.StringIO()
    w = csv.DictWriter(f, fieldnames=FIELDS)
    w.writeheader()
    for i, r in enumerate(rows, 1):
        w.writerow({**{k: r.get(k, "") for k in FIELDS}, "n": str(i)})
    write_atomic(path(cfg), f.getvalue(), newline="")


def at(cfg: Config, company: str) -> list[dict]:
    return [r for r in load(cfg) if same_company(r.get("company", ""), company)]


@locks_jobs
def add(cfg: Config, name: str, company: str, how: str = "", role: str = "", link: str = "", email: str = "",
        notes: str = "") -> dict:
    rows = load(cfg)
    row = {"name": name, "company": company, "role": role, "how": how, "link": link, "email": email, "status": "new",
           "last_contact": "", "notes": notes}
    rows.append(row)
    save(cfg, rows)
    return row


@locks_jobs
def set_status(cfg: Config, n: int, status: str, notes: str = "") -> dict | None:
    rows = load(cfg)
    if not 1 <= n <= len(rows):
        return None
    r = rows[n - 1]
    r["status"] = status
    if status in ("asked", "replied", "referred"):
        r["last_contact"] = date.today().isoformat()
    if notes:
        r["notes"] = (r.get("notes", "") + "; " if r.get("notes") else "") + notes
    save(cfg, rows)
    return r


def due(cfg: Config, days: int = 5) -> list[dict]:
    """Asked for a referral this many days ago or more, and no reply yet."""
    out = []
    for r in load(cfg):
        try:
            age = (date.today() - date.fromisoformat(r.get("last_contact") or "")).days
        except ValueError:
            continue
        if r.get("status") == "asked" and age >= days:
            out.append({**r, "age": age})
    return out


def describe(r: dict) -> str:
    bits = [r.get("how", ""), r.get("role", "")]
    return f"{r['name']} ({', '.join(b for b in bits if b) or 'contact'}; {r.get('status') or 'new'})"


@locks_jobs
def import_linkedin(cfg: Config, csv_path: Path) -> tuple[int, int]:
    """Import LinkedIn's Connections.csv (Settings > Data privacy > Get a copy of your data > Connections).
    Your own data export, so nothing is scraped. Returns (added, already there)."""
    text = Path(csv_path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
    start = next((i for i, l in enumerate(text) if l.startswith("First Name")), None)
    if start is None:
        raise ValueError("That doesn't look like LinkedIn's Connections.csv (no 'First Name' header).")
    rows = load(cfg)
    have = {r.get("link", "").rstrip("/").lower() for r in rows if r.get("link")}
    have_names = {(r.get("name", "").lower(), r.get("company", "").lower()) for r in rows}
    added = dup = 0
    for r in csv.DictReader(text[start:]):
        name = f"{r.get('First Name', '').strip()} {r.get('Last Name', '').strip()}".strip()
        company = (r.get("Company") or "").strip()
        link = (r.get("URL") or "").strip()
        if not name or not company:
            continue
        if (link and link.rstrip("/").lower() in have) or (name.lower(), company.lower()) in have_names:
            dup += 1
            continue
        rows.append({"name": name, "company": company, "role": (r.get("Position") or "").strip(),
                     "how": "LinkedIn 1st-degree", "link": link, "email": (r.get("Email Address") or "").strip(),
                     "status": "new", "last_contact": "", "notes": f"connected {r.get('Connected On', '').strip()}"})
        added += 1
    save(cfg, rows)
    return added, dup


def matches(cfg: Config, companies: list[str]) -> dict[str, list[dict]]:
    """Company -> your contacts there, for the companies given (e.g. everything in the job list)."""
    people = load(cfg)
    out: dict[str, list[dict]] = {}
    for c in companies:
        hits = [r for r in people if same_company(r.get("company", ""), c)]
        if hits:
            out[c] = hits
    return out
