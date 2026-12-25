"""A job added by its link: its company, title and place come from the posting.

`queue add <link>` without --company or --role writes "?" there. A "?" must never reach a file name or a letter
(it would read "Company"), so whatever makes one asks `known` first and says `need_company` instead.
"""

from __future__ import annotations

from . import fetch, sweep
from .store import Job, Store, norm_url, slug

PLACEHOLDER = slug("?")  # what a file or folder is called when the company isn't known


def known(value: str | None) -> bool:
    return (value or "").strip() not in ("", "?")


def need_company(url: str) -> str:
    """The one sentence said when a job is stopped because its company isn't known."""
    return ("The company for this job isn't known, so no resume or letter is made or sent for it until you type: "
            f"python -m resume_tools queue add \"{url or '<link>'}\" --company \"<Company>\" --role \"<Role>\"")


def read(cfg, url: str, post: fetch.Posting | None = None) -> dict:
    """{company, role, location} as the posting gives them, each "" when it doesn't say."""
    found = {"company": "", "role": "", "location": ""}
    if not (url or "").lower().startswith(("http://", "https://")):
        return found
    if post is None:
        try:
            post = fetch.fetch_posting(url)
        except fetch.FetchError:
            return found
    found.update(role=post.title.strip(), location=post.location.strip(), company=post.company.strip())
    if not found["company"]:  # Lever, Ashby and Oracle answers don't name the employer
        found["company"] = _board_name(cfg, post.url) or fetch.employer_name(post.url)
    return found


def _board_name(cfg, url: str) -> str:
    """The company's name in the list of job boards `sweep` reads."""
    board = sweep.board_of(url)
    if not board:
        return ""
    return next((name for ats, board_slug, name in sweep.boards(cfg.jobs_dir, [])
                 if ats == board[0] and board_slug.lower() == board[1].lower() and name), "")


def fill_row(row: dict, found: dict) -> bool:
    """Put what was read into a queue row wherever it has nothing. What is there already (typed) stays."""
    changed = False
    for key in ("company", "role", "location"):
        if found.get(key) and not known(row.get(key)):
            row[key] = found[key]
            changed = True
    return changed


def change_job(store: Store, job: Job, values: dict, typed: bool = False) -> None:
    """Give a started job its company, title and place. Read values only fill gaps; typed ones replace."""
    had_company = job.company
    for key in ("company", "role", "location"):
        if values.get(key) and (typed or not known(getattr(job, key))):
            setattr(job, key, values[key])
    with store.locked():
        if not known(had_company) and known(job.company):
            _rename(store, job)
        job.save()


def name_job(cfg, store: Store, job: Job) -> None:
    """A job that still says "?" (added before the posting could be read, or before this was done) is filled from
    its posting when its turn comes."""
    if known(job.company) and known(job.role):
        return
    found = read(cfg, job.url)
    change_job(store, job, found)
    with store.edit_queue() as rows:
        for row in rows:
            if row.get("id") == job.id:
                fill_row(row, {"company": job.company if known(job.company) else "",
                               "role": job.role if known(job.role) else "", "location": job.location})


def _rename(store: Store, job: Job) -> None:
    """Move a folder and drafts named "Company" to the company's name."""
    old = job.folder
    if old.name != PLACEHOLDER and not old.name.startswith(PLACEHOLDER + "_"):
        return
    new = store.job_folder(job.company, job.role, job.id)
    if new == old or new.exists():
        return
    current = store.current()
    is_current = bool(current and current.id == job.id)
    if old.exists():
        old.rename(new)
    job.folder = new
    for stem in ("Ryan_Phan_Resume_", "Ryan_Phan_CoverLetter_"):
        for f in list(new.glob(f"{stem}{PLACEHOLDER}.*")):
            if "Resume" in stem:
                f.replace(new / f"{stem}{slug(job.company)}{f.suffix}")
            else:  # the letter itself says "Company" or "?": kept, never sent
                f.replace(new / f"cover_letter_before_name{f.suffix}")
    if (new / "cover_letter.txt").exists():
        (new / "cover_letter.txt").replace(new / "cover_letter_before_name.txt")
    if job.cover_letter == "ready":
        job.cover_letter = ""
    if is_current:
        job.save()  # current() reads the folder's job.json
        store.set_current(job)


def same_link(row: dict, url: str) -> bool:
    return bool(row.get("url")) and norm_url(row["url"]) == norm_url(url)
