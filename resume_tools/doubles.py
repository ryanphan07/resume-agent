"""One posting is one row on the job list (v9.70). No web, no Claude.

`add_to_queue` and `findjobs.candidates` refuse a second row, but rows from before that are still there, and one
company may show a posting on two of its sites under links that share nothing. Two rows are the same posting when:
- they have the same link (`norm_url`) or the same posting number (`posting_key`), or
- they are on two different sites, at one company, with the same title, and their saved postings ask for the same
  skills, by the night job's own measure for reusing a resume.
The row that is kept takes over what the other knew; the other leaves the list (history event `merged`, not a skip).
"""

from __future__ import annotations

import json
from urllib.parse import urlparse

from .data import Config, load_project, same_company
from .findjobs import FLAG_POINTS, _by_hand, norm_title
from .similar import MIN_TERMS, terms_in, vocabulary
from .store import Store, _front_spot, _read_job, effective_score, job_id, norm_url, posting_key, with_link

# Flags that describe a row's link, not the job: they stay with the link they were written for.
LINK_FLAGS = ("no account needed", "needs an account", "posting needs paste")
NO_ACCOUNT = ("greenhouse.io", "gh_jid=", "ashbyhq.com", "lever.co")


def _number(url: str) -> str:
    """What tells a posting from the others on its site."""
    return posting_key(url) or norm_url(url)


def _site(url: str) -> str:
    key = posting_key(url)
    return key.rsplit(":", 1)[0] if key else (urlparse(url.strip()).hostname or "").removeprefix("www.")


def _flags(row: dict) -> list[str]:
    return [f.strip() for f in (row.get("flags") or "").split(";") if f.strip()]


def _number_of(value) -> float:
    try:
        return float(value or 0)
    except ValueError:
        return 0.0


class _Work:
    """What has been done for the rows: their folders, resumes and saved postings."""

    def __init__(self, cfg: Config, store: Store):
        self.cfg, self.store = cfg, store
        self.jobs = {d["id"]: (meta.parent, d) for meta in cfg.resumes_dir.glob("*/job.json") if (d := _read_job(meta))}
        self._vocab = None
        self._terms: dict[str, set[str]] = {}

    def rank(self, row: dict, held: set[str]) -> tuple:
        """Which row of one posting stays: the highest."""
        folder, d = self.jobs.get(row["id"], (None, {}))
        resumes = list(folder.glob("Ryan_Phan_Resume_*.tex")) if folder else []
        newest = max((p.stat().st_mtime for p in resumes), default=_number_of(d.get("created")))
        url = row.get("url", "").lower()
        free = "no account needed" in _flags(row) or any(s in url for s in NO_ACCOUNT)
        return (row["id"] in held, "application" in d.get("steps", {}), bool(resumes), bool(folder), newest,
                free, effective_score(row))

    def terms(self, row: dict) -> set[str]:
        """The skills the row's saved posting asks for; empty when no posting is saved."""
        if row["id"] not in self._terms:
            folder = self.jobs.get(row["id"], (None, {}))[0]
            saved = [folder / "posting.md"] if folder else []
            saved.append(self.store.postings_dir / f"{job_id(row['url'])}.md")
            post = next((p for p in saved if p.exists()), None)
            if post and self._vocab is None:
                self._vocab = vocabulary(load_project(self.cfg).bank)
            self._terms[row["id"]] = terms_in(post.read_text(encoding="utf-8", errors="replace"), self._vocab or []) \
                if post else set()
        return self._terms[row["id"]]

    def alike(self, a: dict, b: dict) -> bool:
        mine, theirs = self.terms(a), self.terms(b)
        if min(len(mine), len(theirs)) < MIN_TERMS:
            return False
        return len(mine & theirs) / len(mine | theirs) >= self.cfg.reuse_min_overlap


def groups(work: _Work, rows: list[dict]) -> list[list[dict]]:
    """The rows of each posting that is on the list more than once."""
    group = list(range(len(rows)))

    def join(i: int, j: int) -> None:
        old, new = group[j], group[i]
        group[:] = [new if g == old else g for g in group]

    linked = [i for i, r in enumerate(rows) if r.get("url")]
    for key in (norm_url, posting_key):
        first: dict[str, int] = {}
        for i in linked:
            if k := key(rows[i]["url"]):
                join(first.setdefault(k, i), i)

    roles = {i: norm_title(rows[i].get("role", "")) for i in linked
             if rows[i].get("company") not in (None, "", "?") and rows[i].get("role") not in (None, "", "?")}
    same_role = lambda i, j: roles[i] == roles[j] and same_company(rows[i]["company"], rows[j]["company"])
    # A site that shows several postings under one title gives no way to tell which of them another site's is.
    several = {i for i in roles if len({_number(rows[j]["url"]) for j in roles
                                        if same_role(i, j) and _site(rows[j]["url"]) == _site(rows[i]["url"])}) > 1}

    def apart(i: int, j: int) -> bool:
        """Whether joining their groups would put two numbers of one site together."""
        ours = [rows[n]["url"] for n in linked if group[n] == group[i]]
        theirs = [rows[n]["url"] for n in linked if group[n] == group[j]]
        return any(_site(a) == _site(b) and _number(a) != _number(b) for a in ours for b in theirs)

    for i in roles:
        for j in roles:
            if (i < j and group[i] != group[j] and i not in several and j not in several and same_role(i, j)
                    and _site(rows[i]["url"]) != _site(rows[j]["url"]) and not apart(i, j)
                    and work.alike(rows[i], rows[j])):
                join(i, j)
    found: dict[int, list[dict]] = {}
    for g, r in zip(group, rows):
        found.setdefault(g, []).append(r)
    return [g for g in found.values() if len(g) > 1]


def _take_over(keep: dict, other: dict) -> None:
    if _number_of(other.get("score")) > _number_of(keep.get("score")):
        keep["score"] = other["score"]
    dates = [d for d in (keep.get("date_posted"), other.get("date_posted")) if d]
    keep["date_posted"] = min(dates, default="")
    if _front_spot(other) and not _front_spot(keep):
        keep["date_added"] = other.get("date_added", "")  # the front spot is counted from the day it was given
    have = _flags(keep)
    new = [f for f in _flags(other) if f not in have and f not in LINK_FLAGS]
    # The posting's own verdict is already in the score that was taken over, so it is only noted here.
    keep["flags"] = "; ".join(have + [f for f in new if f not in FLAG_POINTS or not set(have) & set(FLAG_POINTS)])
    if _by_hand(other) and not _by_hand(keep):  # a job Ryan added is never dropped by a rule
        keep["reason"] = f"{keep.get('reason', '')}; added by Ryan".lstrip("; ")


def _held(store: Store, own: str) -> set[str]:
    """Jobs open right now, by Ryan or the night job: they never leave the list."""
    held = set()
    for p in (store.current_p, store.other_pointer_p):
        try:
            held.add(json.loads(p.read_text(encoding="utf-8")).get("id", ""))
        except (OSError, ValueError):
            pass
    return held - {own, ""}


def merge(cfg: Config, store: Store, own: str = "") -> list[str]:
    """Make every posting one row. `own`: the job the caller has open itself and may let go of.
    Returns one line for each row that left."""
    gone: list[tuple[dict, dict]] = []
    with store.locked():
        rows = store.queue()
        work = _Work(cfg, store)
        held = _held(store, own)
        for group in groups(work, rows):
            keep, *others = sorted(group, key=lambda r: work.rank(r, held), reverse=True)
            for other in others:
                if other["id"] in held:
                    continue
                _take_over(keep, other)
                gone.append((keep, other))
                rows = [r for r in rows if r is not other]
        if not gone:
            return []
        store.save_queue(rows)
        for keep, other in gone:
            store.log("merged", id=other["id"], into=keep["id"], company=other.get("company", ""),
                      role=other.get("role", ""), url=other.get("url", ""))
    return [with_link(f"{other.get('company', '')} | {other.get('role', '')}: same posting as "
                      f"\"{keep.get('role', '')}\", which stays", other.get("url", "")) for keep, other in gone]
