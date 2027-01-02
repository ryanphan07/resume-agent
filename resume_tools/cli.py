"""Deterministic helpers behind the Claude Code workflow. No AI calls; Claude Code is the model.

Everyday (usually run for you by the /commands):
  flow next                      resume the job in progress, or start the next one in the queue
  flow start <url|file> [--company C --role R]    start a specific job (not from the queue)
  flow posting | resume --base B | publish | cover <file>|--none | filled    advance the current job
  done [--notes N]               record the current job as applied (Google Sheet + local list)
  skip --reason R [--later]      drop the current job (or move it to the end of the queue)
  park                           pause the current job and keep it at the top of the queue
  status                         where everything stands
Job list:
  queue [list|add <url>|remove <n>|top <n>]      findjobs [--add picks.json | --auto N]
Google Sheet:
  sheet connect <web app URL> | sync | pull | open | update <Company> --status S [--round N] [--next T] [--date D] [--note X]
Other:
  check [file.tex] [--keywords "a, b"] [--text]   fetch <url|file>   doctor
  fast [--archetype X]           fast tier: adapt the best archetype resume to the current job on this PC (no Claude)
  screen [job]                   scan the posting for deal-breakers and warnings (no Claude)
  write [--clipboard|--cover]    written answers and/or cover letter for the current job (one short Claude call)
  sweep [--only boards,portals,vc] [--add N]   new roles from company boards and career sites (no Claude)
  inbox [--days N|--list]        Gmail updates via the Sheet's script + local model (no Claude)
  track <company> <words>        update the Sheet from plain words (no Claude)
  referral [company]             referral and recruiter messages for a job (one Claude call)
  contact add|list|set           people who can refer you (no Claude)
  autofill install|serve         forms fill themselves in your browser (userscript; no Claude for ordinary fields)
  linkedin                       LinkedIn profile text that matches your resumes (one Claude call)
  thankyou <company> "notes"     thank-you notes after an interview (one Claude call)
  negotiate <company> "offer"    plan an offer negotiation (one Claude call)
  followups | digest | skillgaps nudges due, this week at a glance, skills to learn or show (no Claude)
  interviewprep [company]        one-page interview brief (one Claude call)
  strategy                       what's working across all applications (one Claude call)
  packet [job]                   compact review packet (posting, resume text, keywords, bank facts) for the reviewer
  usage [--days N]               tokens per stage and per application, from Claude Code's session logs
  stats                          response rates by resume base, how it was made, source, cover letter
  autopilot [N] [deep] [quick]   apply job after job, one fresh Claude session per job (what `autopilot` runs)
  prep [--count N]               night job: fast resumes for every queued job (no Claude), then N custom resumes (Claude)
  apps [--all]                   list applications (for /checkinbox)   answers add "Q" "A"   wait --seconds N
  selfcheck                      what is wrong in your settings, resumes, job list, interview times (silent if nothing)
  formcheck [--all] [--answer]   questions on prepared jobs' forms that can't be answered yet (no Claude)
  localllm detect|status|test|use  optional local model: screens job fit (findjobs) and sorts unclear emails (inbox)
"""

from __future__ import annotations

import argparse
import hashlib
import queue
import threading
import json
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from datetime import date, datetime, timedelta
from pathlib import Path

from . import added, checks
from .data import company_key, same_company, BASE_FILES, ROOT, Config, listening, load_config, load_project, parse_rules
from .oneshot import UsageLimit
from .fetch import FetchError, fetch_posting
from .sheet import Sheet, SheetError
from .store import STEPS, Job, Store, effective_score, job_id, locked, posting_key, replace_file, with_link, write_atomic

STEP_HELP = {
    "posting": ("1/4 posting", "The posting couldn't be fetched automatically. Open the link in Chrome, read the full "
                "description, Write it to {folder}/posting.md, then run: python -m resume_tools flow posting"),
    "resume": ("2/4 resume", "Tailor the resume (guide/job_procedure.md, step 2). If the draft doesn't exist yet, run: "
               "python -m resume_tools flow resume --base <SWE|Data|AI>. Draft: {tex}"),
    "application": ("3/4 application", "Open {url} in Chrome and fill the whole application (see "
                    "guide/application_playbook.md). Upload {pdf}. Cover letter only if the form has a field for one. "
                    "Stop before Submit, then run: python -m resume_tools flow filled"),
    "submitted": ("4/4 waiting for Ryan", "The form is filled. Ryan reviews it, clicks Submit himself, then types /done."),
}


_TRACE = None  # the night job's own log file (jobs/prep_trace.log), written as it goes; see _start_trace


def out(msg: str = "") -> None:
    print(msg, flush=True)
    trace(msg)


def trace(msg: str) -> None:
    """Also write to the night job's trace file, when one is open. Never lets a logging error stop the run."""
    if _TRACE is not None:
        try:
            _TRACE.write(f"{datetime.now():%H:%M:%S} {msg}\n")
        except (OSError, ValueError):
            pass


def _start_trace(cfg) -> None:
    """The scheduled task appends prep's output to jobs/prep.log through PowerShell, and when the task is killed
    (exit code 0xC000013A: console closed, sign-out, shutdown) that output is lost with it. This file is written by
    Python itself, line by line, with a dated header, the job being worked on, and how the run ended (v9.10)."""
    global _TRACE
    import atexit
    import faulthandler
    import signal
    p = cfg.jobs_dir / "prep_trace.log"
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        if p.exists() and p.stat().st_size > 2_000_000:  # keep it small: start over past about 2 MB
            p.replace(p.with_suffix(".old.log"))
        _TRACE = open(p, "a", encoding="utf-8", buffering=1)
    except OSError:
        return
    _TRACE.write(f"\n=== prep started {datetime.now():%Y-%m-%d %H:%M:%S} (pid {os.getpid()}, "
                 f"{'console' if sys.stdout.isatty() else 'output redirected'}) ===\n")
    faulthandler.enable(file=_TRACE)  # a hard crash still leaves a traceback here
    state = {"ended": False}

    def ended(how: str) -> None:
        if not state["ended"]:
            state["ended"] = True
            trace(f"=== prep ended: {how} ===")

    atexit.register(lambda: ended("finished normally"))

    def on_signal(signum, _frame):
        name = {getattr(signal, "SIGBREAK", -1): "SIGBREAK (console closed, sign-out, shutdown, or Ctrl+Break)",
                signal.SIGTERM: "SIGTERM", signal.SIGINT: "SIGINT (Ctrl+C)"}.get(signum, str(signum))
        ended(f"stopped by {name}")
        raise SystemExit(128 + signum)  # unwinds, so the held job (prep.json) is released

    for sig in ("SIGBREAK", "SIGTERM", "SIGINT"):
        if hasattr(signal, sig):
            try:
                signal.signal(getattr(signal, sig), on_signal)
            except (OSError, ValueError):
                pass


def ctx(cfg: Config):
    return Store(cfg), load_project(cfg)


# ------------------------------------------------------------------ sheet helpers
def sync_sheet(store: Store, quiet: bool = False) -> str:
    sh = Sheet(store)
    sent, err = sh.flush()
    if not quiet and sent:
        out(f"Google Sheet: synced {sent} change(s).")
    if err and not quiet:
        out(f"Google Sheet: {err}")
    return err


SHEET_NOTES = {"notes": "Notes", "step": "Next Step", "day": "Next Step Date", "contact": "Referral / Contact"}


def pull_sheet(store: Store) -> int:
    """Bring rows Ryan added or edited in the sheet into jobs/applied.csv (for duplicate checks)."""
    sh = Sheet(store)
    if not sh.connected:
        return 0
    try:
        rows = sh.list_applications()
    except SheetError:
        return 0
    with store.locked():
        local = {r["id"]: r for r in store.applied()}
        added, written = 0, {}
        for r in rows:
            jid = str(r.get("Job ID") or job_id(company=r.get("Company", ""), role=r.get("Role", "")))
            said = {k: str(r.get(col) or "").strip() for k, col in SHEET_NOTES.items()}
            if any(said.values()):
                written[jid] = said
            if jid in local:
                local[jid]["status"] = r.get("Status", local[jid].get("status", ""))
                continue
            local[jid] = {"id": jid, "date_applied": r.get("Date Applied", ""), "company": r.get("Company", ""),
                          "role": r.get("Role", ""), "location": r.get("Location", ""), "url": r.get("Job Link", ""),
                          "base": r.get("Resume Base", ""), "cover_letter": r.get("Cover Letter", ""), "folder": "",
                          "source": "added in Google Sheet", "status": r.get("Status", "")}
            added += 1
        store.replace_applied(list(local.values()))
        write_atomic(store.dir / "sheet_notes.json", json.dumps(written, indent=1, ensure_ascii=False))  # the board shows them
    return added


def push_queue(store: Store) -> None:
    Sheet(store).push_queue(store.queue())


# ------------------------------------------------------------------ job helpers
def describe(store: Store, pf, job: Job) -> None:
    left = len(store.queue())
    out(f"JOB: {job.company} | {job.role} | {job.location or '?'}")
    out(f"LINK: {job.url or '(pasted posting)'}")
    out(f"FOLDER: {job.folder}")
    if job.base:
        out(f"BASE: {job.base}")
    for r in store.prior_applications(job.company):
        out(f"ALREADY APPLIED HERE: {r['company']} | {r['role']} | {r.get('date_applied', '')} | status {r.get('status', '')}")
    for note in store.rule_blocks(job.company, pf.rules):
        out(f"COMPANY RULE: {note}")
    step = job.next_step
    done = [f"{s} ({job.steps[s][:16]})" for s in STEPS if s in job.steps]
    if done:
        out("DONE SO FAR: " + ", ".join(done))
    if not added.known(job.company):
        out(f"\n{added.need_company(job.url)}")
    elif step in STEP_HELP:
        title, help_ = STEP_HELP[step]
        out(f"\nNEXT STEP {title}: " + help_.format(folder=job.folder, tex=job.tex, url=job.url or "the application page",
                                                     pdf=job.pdf))
    out(f"\nQUEUE: {left} job(s) left" + (" (LOW: run /findjobs soon)" if left < store.cfg.queue_low else ""))


def save_questions(job: Job, questions: str) -> None:
    """The form's questions, when the ATS publishes them: lets the tailoring session pre-write the cover letter and
    custom answers, so the form session only has to paste."""
    if questions:
        write_atomic(job.folder / "form_questions.md", questions + "\n")


def fetch_into(job: Job) -> bool:
    p = job.folder / "posting.md"
    if p.exists() and len(p.read_text(encoding="utf-8")) > 300:
        job.mark("posting", job.steps.get("posting"))
        return True
    if not job.url:
        return False
    from .handshake import posting_for
    hs = posting_for(load_config(), job.url)
    if hs:
        write_atomic(p, hs)
        job.mark("posting")
        return True
    try:
        post = fetch_posting(job.url)
    except FetchError as e:
        out(f"FETCH FAILED ({str(e)[:200]})")
        return False
    write_atomic(p, f"Source: {job.url}\n\n{post.text}")
    save_questions(job, post.questions)
    job.mark("posting")
    if not (added.known(job.company) and added.known(job.role)):
        added.change_job(Store(load_config()), job, added.read(load_config(), job.url, post))
    if not job.location and post.location:
        job.location = post.location
    return True


def open_job(store: Store, row: dict) -> Job:
    """Reuse the folder of a job started before (parked or interrupted), or create one."""
    with store.locked():
        job = store.find_job(row["id"])
        if job and job.status in ("in_progress", "parked"):
            job.status = "in_progress"
        else:
            job = Job(id=row["id"], company=row["company"], role=row["role"], url=row.get("url", ""),
                      location=row.get("location", ""), source=row.get("source", ""), base=row.get("base_hint", ""),
                      folder=store.job_folder(row["company"], row["role"], row["id"]))
        job.save()
        store.set_current(job)
    return job


def require_current(store: Store) -> Job:
    job = store.current()
    if not job:
        sys.exit("No job in progress. Run /nextjob (python -m resume_tools flow next) or /apply <link>.")
    return job


def run_check(cfg: Config, tex_path: Path, keywords: list[str] | None = None) -> checks.Report:
    pf = load_project(cfg)
    tex = tex_path.read_text(encoding="utf-8")
    m = re.search(r"Resume \((SWE|Data|AI)\)", tex, re.I)
    key = {"swe": "SWE", "data": "Data", "ai": "AI"}[m.group(1).lower()] if m else "SWE"
    rep = checks.check_resume(tex, pf.bases[key], pf.corpus, cfg.forbidden_terms,
                              tex_path.parent / "build", tex_path.stem, cfg.latex_cmd, keywords)
    if rep.pdf_path:
        dest = tex_path.with_suffix(".pdf")
        shutil.copy2(rep.pdf_path, dest)
        rep.pdf_path = dest
    return rep


def _keywords_file(job: Job) -> Path:
    return job.folder / "keywords.json"


# ------------------------------------------------------------------ flow commands
def cmd_flow(a, cfg):
    store, pf = ctx(cfg)
    sub = a.sub

    if sub == "next":
        sync_sheet(store, quiet=True)
        job = store.current()
        if job:
            added.name_job(cfg, store, job)
            out("RESUMING the job already in progress (nothing is lost; continue from the next step).\n")
            describe(store, pf, job)
            return
        pull_sheet(store)
        with store.locked():  # the night job picks under the same lock: a job is never taken twice
            while True:
                q = store.queue()
                if not q:
                    out("QUEUE EMPTY: run /findjobs to find more matching jobs.")
                    sys.exit(3)
                busy = store.busy_elsewhere()
                row = next((r for r in q if r["id"] != busy), None)
                if row is None:
                    out("The only queued job is being prepared by the overnight run. Try again in a few minutes, or /findjobs.")
                    sys.exit(3)
                if store.is_applied(row["id"], row.get("url", "")):
                    store.remove_from_queue(row["id"])
                    store.log("dropped", id=row["id"], company=row["company"], role=row["role"], url=row.get("url", ""),
                              reason="already applied")
                    out(with_link(f"(Removed {row['company']} | {row['role']} from the queue: already applied.)",
                                  row.get("url", "")))
                    continue
                break
            job = open_job(store, row)
        added.name_job(cfg, store, job)
        store.log("started", id=job.id, company=job.company, role=job.role, url=job.url)
        if row.get("flags"):
            out(f"FLAGS: {row['flags']}")
        if row.get("reason"):
            out(f"WHY IT'S ON THE LIST: {row['reason']}")
        if "posting" not in job.steps:
            fetch_into(job)
        job.save()
        if outdated_resume(cfg, job):
            renew_resume(cfg, store, job)
        describe(store, pf, job)
        return

    if sub == "start":
        cur = store.current()
        if cur:
            out(f"BUSY: {cur.company} | {cur.role} is in progress (step: {cur.next_step}). Ask Ryan whether to "
                "park it (python -m resume_tools park), skip it (skip --reason ...), or finish it first.")
            sys.exit(4)
        src = a.source
        questions = ""
        if Path(src).exists():
            url, text, title, company = a.url or "", Path(src).read_text(encoding="utf-8", errors="replace"), "", ""
        else:
            url = src
            cache = store.postings_dir / f"{job_id(url)}.md"
            if cache.exists():
                text, title, company = cache.read_text(encoding="utf-8"), "", ""
            else:
                try:
                    p = fetch_posting(url)
                    text, title, company = p.text, p.title, p.company
                    questions = p.questions
                except FetchError as e:
                    text, title, company = "", "", ""
                    out(f"FETCH FAILED ({str(e)[:200]}). Read the posting in Chrome instead; you can still start the "
                        "job with --company and --role and Write the text to posting.md in its folder.")
                if text:
                    store.postings_dir.mkdir(parents=True, exist_ok=True)
                    write_atomic(cache, text)
        company, role = a.company or "", a.role or ""
        if not (company and role):
            if text:
                out("POSTING TEXT (first 6000 chars):\n" + text[:6000] + "\n")
            out(f"NEED: the company and role. ATS guess: company={company or '?'} title={title or '?'}. Re-run:\n"
                f"python -m resume_tools flow start \"{src}\" --company \"<Company>\" --role \"<exact role title>\"")
            sys.exit(5)
        jid = store.stored_id(url) or job_id(url, company, role)
        if store.is_applied(jid, url) and not a.force:
            out(f"ALREADY APPLIED to {company} | {role}. Ask Ryan; if he still wants to, re-run with --force.")
            sys.exit(6)
        job = open_job(store, {"id": jid, "company": company, "role": role, "url": url, "location": a.location or "",
                               "source": "added by Ryan", "base_hint": ""})
        if text and not (job.folder / "posting.md").exists():
            write_atomic(job.folder / "posting.md", (f"Source: {url}\n\n" if url else "") + text)
            save_questions(job, questions if url else "")
        fetch_into(job)
        job.save()
        store.log("started", id=job.id, company=company, role=role, url=url, adhoc=True)
        describe(store, pf, job)
        return

    if getattr(a, "job", None):  # a chat about one application (chats.py): that one, whatever is open now
        job = store.find_job(a.job)
        if not job:
            sys.exit(f"No job with the id {a.job} has a folder.")
        if store.is_applied(job.id):
            sys.exit("That application was already sent. Its files stay as they were sent.")
        if sub == "publish":
            keep_if_bad = job.pdf.read_bytes() if job.pdf.exists() else None
    else:
        job = require_current(store)

    if sub in ("resume", "publish", "cover") and not added.known(job.company):
        sys.exit(added.need_company(job.url))
    if sub == "posting":
        if not fetch_into(job):
            sys.exit(f"No usable posting yet. Write the full description to {job.folder / 'posting.md'} first.")
        job.save()
        out(f"Posting saved: {job.folder / 'posting.md'}")
    elif sub == "resume":
        base = {"swe": "SWE", "data": "Data", "ai": "AI"}[(a.base or job.base or "SWE").lower()]
        from .similar import find_similar
        sim = None if a.no_reuse else find_similar(cfg, store, job, base, load_project(cfg).bank)
        if job.tex.exists() and not a.fresh:
            out(f"Draft already exists (pass --fresh to restart from the {base} base): {job.tex}")
        elif sim:
            shutil.copy2(sim[0], job.tex)
            job.mode = "reused"
            out(f"DRAFT: {job.tex} (REUSED from {sim[2]}'s tailored resume: {round(sim[1] * 100)}% skill overlap, "
                f"same {base} base, newer than the base). Adapt it to this posting: re-check every bullet's order and "
                f"wording against this posting's keywords; don't keep {sim[2]}-specific emphasis that doesn't fit. "
                f"(To start from the base instead: flow resume --fresh --no-reuse)")
        else:
            shutil.copy2(cfg.data_dir / BASE_FILES[base], job.tex)
            job.mode = "fresh"
            out(f"DRAFT: {job.tex} (copied from the {base} base)")
        job.base = base
        job.save()
        out(f"POSTING: {job.folder / 'posting.md'}\nNOTES: write them to {job.folder / 'notes.md'}")
    elif sub == "publish":
        if not job.tex.exists():
            sys.exit("No draft yet: run flow resume --base <SWE|Data|AI> first.")
        kw = json.loads(_keywords_file(job).read_text(encoding="utf-8")) if _keywords_file(job).exists() else []
        rep = run_check(cfg, job.tex, kw)
        if not rep.ok and not a.force:
            if getattr(a, "job", None):  # the check compiled over it
                if keep_if_bad is None:
                    job.pdf.unlink(missing_ok=True)
                else:
                    job.pdf.write_bytes(keep_if_bad)
            out(rep.render() + "\n\nNOT PUBLISHED: fix the errors first.")
            sys.exit(1)
        if not (job.folder / "notes.md").exists():
            out(f"Note: no notes.md yet in {job.folder}; write it before telling Ryan the resume is ready.")
        job.mark("resume")
        job.save()
        if cfg.also_copy_to:
            dest = Path(os.path.expandvars(cfg.also_copy_to)).expanduser()
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(job.pdf, dest / job.pdf.name)
        store.log("resume_ready", id=job.id, company=job.company, pdf=str(job.pdf))
        if rep.warnings:
            out("Published with warnings:\n" + "\n".join(f"  - {w}" for w in rep.warnings))
        out(f"RESUME READY: {job.pdf}")
    elif sub == "cover":
        if a.none:
            job.cover_letter = "not offered"
            job.save()
            out("No cover letter for this application.")
            return
        rep = publish_cover(cfg, job, Path(a.file).read_text(encoding="utf-8"))
        out(rep.render())
        if not rep.ok:
            sys.exit(1)
        out(f"COVER LETTER READY: {job.cover_pdf}\n(Plain text for paste-in boxes: {job.folder / 'cover_letter.txt'})")
    elif sub == "filled":
        if "resume" not in job.steps:
            sys.exit("The resume isn't published yet (flow publish). Fill the application only with a checked resume.")
        job.mark("application")
        if a.cover:
            job.cover_letter = a.cover
        if a.note:
            job.notes = (job.notes + "\n" + a.note).strip()
        job.save()
        store.log("form_filled", id=job.id, company=job.company)
        out(f"Marked as filled. Ryan: review the form in the browser, click Submit, then type done.\n"
            f"(Job: {job.company} | {job.role})")
    elif sub == "set":
        for k in ("role", "location", "base"):
            v = getattr(a, k)
            if v:
                setattr(job, k, v)
        job.save()
        out(f"Updated: {job.company} | {job.role} | {job.location} | base {job.base}")


def publish_cover(cfg, job, body: str):
    """Render the letter body with the template, check it, and publish the PDF + plain text when it passes."""
    if not added.known(job.company):
        sys.exit(added.need_company(job.url))
    pf = load_project(cfg)
    tmpl = (cfg.data_dir / "cover_letter_template.tex").read_text(encoding="utf-8")
    when = f"{date.today():%B} {date.today().day}, {date.today().year}"
    post = job.folder / "posting.md"
    rep = checks.check_cover(body, job.company, tmpl, pf.corpus, cfg.forbidden_terms, job.folder / "build",
                             job.cover_pdf.stem, cfg.latex_cmd, when,
                             post.read_text(encoding="utf-8", errors="replace") if post.exists() else "",
                             Store(cfg).company_names())
    if rep.ok:
        shutil.copy2(rep.pdf_path, job.cover_pdf)
        shutil.copy2(job.folder / "build" / f"{job.cover_pdf.stem}.tex", job.cover_pdf.with_suffix(".tex"))
        write_atomic(job.folder.joinpath("cover_letter.txt"), body.strip() + "\n")
        job.cover_letter = "ready"
        job.save()
    return rep


RANK = {"Applied": 0, "No Response": 0, "Online Assessment": 1, "Recruiter Screen": 2, "Technical Interview": 3,
        "Final Round": 4, "Offer": 5, "Accepted": 6, "Rejected": 9, "Withdrawn": 9}
LOCKED_STATUSES = {"Offer", "Accepted", "Rejected", "Withdrawn"}  # the local model never changes these by itself


def email_action(status: str, company: str, confidence: float, apps: dict[str, str]) -> str:
    """What checkinbox does with the local model's reading of one email: "dismiss" (no change, sure of it),
    "update" (a clear step forward, or a rejection, for an application that isn't settled yet), or "ask" (Ryan
    decides). An application that already has an offer, was accepted, rejected, or withdrawn is never changed
    automatically: a withdrawal confirmation read as a rejection must not overwrite "Withdrawn"."""
    from .sheet import STATUSES
    if status == "none":
        return "dismiss" if confidence >= 0.8 else "ask"
    if status not in STATUSES or company not in apps or confidence < 0.85:
        return "ask"
    current = apps.get(company) or "Applied"
    if current in LOCKED_STATUSES:
        return "ask"
    return "update" if status == "Rejected" or RANK.get(status, 0) > RANK.get(current, 0) else "ask"


def applications_for(store: Store, name: str) -> list[dict]:
    """The applications a status change for name (a company, or one application's Job ID) is about."""
    rows = store.applied()
    return ([r for r in rows if r.get("id") == name]
            or [r for r in rows if same_company(r.get("company", ""), name)])


def several_applications(rows: list[dict], again: str) -> str:
    return ("Several applications match, so nothing was changed:\n"
            + "\n".join(f"  {r.get('id')}  {r.get('company')} | {r.get('role')} ({r.get('status') or 'Applied'}, "
                        f"applied {r.get('date_applied') or '?'})" for r in rows)
            + f"\nRun it again for one of them, by its id: python -m resume_tools {again}")


def cmd_inbox(a, cfg):
    """Inbox tracking without Claude: the Sheet's script reads Gmail (read-only) and applies clear updates; the
    emails it couldn't classify are sorted here by the local model, or listed for Ryan."""
    from .sheet import STATUSES, Sheet, SheetError
    store = Store(cfg)
    sh = Sheet(store)
    if not sh.connected:
        sys.exit("Google Sheet not connected (python -m resume_tools sheet connect <URL>).")
    try:
        if a.resolve or a.dismiss:
            rows = sh.inbox_list()
            n = int((a.resolve or [a.dismiss])[0]) - 1
            if not 0 <= n < len(rows):
                sys.exit("No such number: run `python -m resume_tools inbox --list`.")
            row = rows[n]
            if a.resolve:
                status = next((x for x in STATUSES if x.lower().startswith(a.resolve[1].lower())), None)
                if not status:
                    sys.exit(f"Status must be one of: {', '.join(STATUSES)}")
                company = a.resolve[2] if len(a.resolve) > 2 else str(row.get("Guessed Company", "")).split(" / ")[0]
                match = applications_for(store, company)
                if len(match) > 1:
                    sys.exit(several_applications(match, f'inbox --resolve {n + 1} "{status}" <id>'))
                if match:
                    company = match[0]["company"]
                sh.update_status(company=company, jid=match[0]["id"] if match else "", status=status,
                                 note=f"email: {str(row.get('Subject', ''))[:80]}")
                _, err = sh.flush()
                if err.startswith("Sheet refused") and f"update {company}:" in err:
                    sys.exit(f"{err}\nThe email stays in the list.")
                if err.startswith("Another run is sending"):  # a refusal would be reported to that run, not this one
                    sys.exit(f"{err}\nThe email stays in the list. Once the sheet shows {status}, run: "
                             f"python -m resume_tools inbox --dismiss {n + 1}")
                out(f"{company}: {status}")
            sh.inbox_done([str(row["Message ID"])], "you" if a.resolve else "dismissed")
            return
        if not a.list:
            out("Checking your inbox (the Sheet's script reads Gmail read-only; no Claude)...")
            r = sh.inbox_scan(a.days)
            out(f"   Inbox of {r.get('account')}: {r.get('scanned', 0)} new email(s) read.")
            if r.get("stopped"):
                out(f"   Stopped early ({r['stopped'][:120]}); the next check continues from there.")
            for u in r.get("updated") or []:
                out(f"   Updated: {u}")
                if re.search(r"Screen|Interview|Final", u):
                    out(f"      Prepare: interviewprep {u.split(':')[0]}")
            if cfg.use_alerts:
                try:
                    ra = sh.alerts_scan(a.days)
                    from .alerts import pull
                    n = pull(cfg, store, log=out)
                    out(f"   Job-alert emails: {ra.get('alerts_read', 0)} read, {n} new posting link(s) for the job list.")
                except SheetError as e:
                    out(f"   (Job-alert emails: {e}. Run updatesheet once after this update.)")
            if r.get("account") and "@" in app_email(cfg) and app_email(cfg).lower() not in str(r.get("account")).lower():
                out(f"   Note: that isn't {app_email(cfg)}, where applications go. See HOW_TO_USE.md, 'Inbox tracking'.")
        rows = sh.inbox_list()
    except SheetError as e:
        sys.exit(f"Inbox check failed: {e}\nRun `updatesheet` once after this update, then setupInbox in the Apps "
                 "Script editor. The morning check runs in Google's cloud either way.")
    if not rows:
        out("Nothing needs a look.")
        return
    from .localllm import LocalLLM, classify_email, repair
    sheet_rows = sh.list_applications() or []
    apps = {x.get("Company", ""): x.get("Status", "Applied") for x in sheet_rows}
    left = rows
    if not a.list:
        repair(store, out)
    llm = LocalLLM(store, log=lambda m: out("   " + m))
    if llm.available and not a.list:
        out(f"Sorting {len(rows)} unclear email(s) with the local model...")
        left, done = [], set()
        try:
            with llm:
                fails = 0
                for row in rows:
                    if fails >= 3 or not llm.alive():
                        out("   The local model stopped answering; the rest are left for you.")
                        break
                    try:
                        c = classify_email(llm, str(row.get("From", "")), str(row.get("Subject", "")),
                                           str(row.get("Snippet", "")), list(apps))
                        fails = 0
                    except Exception:  # noqa: BLE001
                        fails += 1
                        left.append(row)
                        done.add(id(row))
                        continue
                    done.add(id(row))
                    st, co, conf = c["status"], c["company"], c["confidence"]
                    act = email_action(st, co, conf, apps)
                    mine = [x for x in sheet_rows if same_company(str(x.get("Company", "")), co)]
                    if act == "update" and len(mine) != 1:  # which application is the email about? Ryan decides
                        act = "ask"
                    if act == "dismiss":
                        sh.inbox_done([str(row["Message ID"])], "local model: no change")
                    elif act == "update":
                        sh.update_status(company=co, jid=str(mine[0].get("Job ID") or ""), status=st,
                                         note=f"email: {str(row.get('Subject', ''))[:80]}")
                        sh.inbox_done([str(row["Message ID"])], f"local model: {st}")
                        apps[co] = st
                        out(f"   Updated: {co} -> {st} ({c.get('reason', '')[:80]})")
                    else:
                        row["Guess"] = f"{st}{' / ' + co if co else ''} ({conf:.0%}): {c.get('reason', '')[:60]}"
                        left.append(row)
        except RuntimeError as e:  # no model could be loaded
            out(f"   Local model couldn't start ({e}).")
        left += [r for r in rows if id(r) not in done]
        sh.flush()
    if left:
        out(f"\n{len(left)} email(s) for you to look at:")
        for i, row in enumerate(rows, 1):
            if row in left:
                out(f"{i:>3}. {row.get('Date', '')}  {str(row.get('Guessed Company', ''))[:30]} | {str(row.get('Subject', ''))[:70]}"
                    + (f"\n       guess: {row.get('Guess')}" if row.get("Guess") else ""))
        out('\nSet a status:  python -m resume_tools inbox --resolve <n> "<Status>" ["<Company>"]\n'
            "Nothing to do: python -m resume_tools inbox --dismiss <n>")


TRACK_WORDS = [("Accepted", r"accepted (the |an |their )?offer|signed"), ("Offer", r"\boffer"), ("Rejected", r"reject|declin|no longer|not moving|ghost"),
               ("Withdrawn", r"withdr"),
               ("Online Assessment", r"\boa\b|assessment|hackerrank|codesignal|take[- ]home"),
               ("Final Round", r"final|onsite|on-site|superday"),
               ("Technical Interview", r"technical|coding|tech screen|interview round|round \d"),
               ("Recruiter Screen", r"recruiter|phone screen|screen|intro call|\bcall\b")]


def cmd_track(a, cfg):
    """`track Stripe moved to final round on 2026-12-03`: update the Sheet from plain words, on this PC (no Claude)."""
    from .sheet import Sheet
    text = " ".join(a.words).strip()
    store = Store(cfg)
    apps = store.applied()

    def named(company: str) -> bool:  # as whole words: "Block" is not named by "Blockchain.com"
        return bool(re.search(rf"(?<![\w.&-]){re.escape(company)}(?![\w&-]|\.\w)", text, re.I))

    words = re.findall(r"[A-Za-z][\w.&-]{2,}", text)
    hits = {r["company"] for r in apps if r.get("company")
            and (named(r["company"]) or any(same_company(r["company"], w) for w in words))}
    # "Scale AI rejected" names Scale AI, not the separate entry "Scale" inside it.
    hits = {h for h in hits if not any(o != h and named(o) and re.search(rf"\b{re.escape(h)}\b", o, re.I) for o in hits)}
    if not hits:
        sys.exit("Which company? Start with its name, e.g.: track Stripe final round Dec 3")
    rows = [r for r in apps if r.get("company") in hits]
    if len(rows) > 1:
        sys.exit(several_applications(rows, 'sheet update <id> --status "<Status>"'))
    company = rows[0]["company"]
    status = next((st for st, pat in TRACK_WORDS if re.search(pat, text, re.I)), None)
    rnd = re.search(r"round\s*(\d)", text, re.I)
    when = re.search(r"\b(20\d\d-\d\d-\d\d)\b", text)
    Sheet(store).update_status(company=company, jid=rows[0]["id"], status=status,
                               round=int(rnd.group(1)) if rnd else None, next_date=when.group(1) if when else None, note=text)
    sent, err = Sheet(store).flush()
    out(f"{company}: {status or 'note added'}" + (f" (round {rnd.group(1)})" if rnd else "")
        + (f", next {when.group(1)}" if when else "") + (f"  [{err}]" if err else ""))


def job_by_name(store, name: str | None):
    """The current job, or the most recent job folder for a company (or job id)."""
    if not name:
        return store.current()
    from .data import same_company
    j = store.find_job(name)
    if j:
        return j
    found = []
    for meta in store.cfg.resumes_dir.glob("*/job.json"):
        try:
            jj = store.load_job(meta.parent)
        except Exception:  # noqa: BLE001
            continue
        if jj and (same_company(jj.company, name) or name.lower() in (jj.company or "").lower()):
            found.append((meta.stat().st_mtime, jj))
    return max(found, key=lambda x: x[0])[1] if found else None


def _coach_env():
    claude = shutil.which("claude")
    if not claude:
        sys.exit("Claude Code isn't on PATH.")
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)
    return claude, env


def cmd_referral(a, cfg):
    from .coach import referral
    store = Store(cfg)
    job = job_by_name(store, a.company)
    if not job:
        sys.exit("No job found: give the company name (as in joblist / the Sheet), or start the job first.")
    claude, env = _coach_env()
    out(f"Writing referral and recruiter messages for {job.company} | {job.role} ({a.model}, one call)...")
    text = referral(cfg, claude, job, env, a.model)
    p = job.folder / "referral.md"
    write_atomic(p, text + "\n")
    out(text + f"\n\n(Saved to {p}. Send them yourself; log a referral with: track {job.company} referral from <name>)")


def cmd_interviewprep(a, cfg):
    """A researched prep guide now (normally automatic): the company's process, what people report being asked,
    the OA format, your answers, a day-by-day plan, and a day-of checklist."""
    from . import interview as I
    store = Store(cfg)
    if not a.company:
        sys.exit("Usage: interviewprep <Company> [--stage \"Technical Interview\"]")
    e = I.get(cfg, a.company)
    if a.stage and (not e or e["stage"].lower() != a.stage.lower()):
        e = None
    if not e:
        job = _job_for(store, a.company)
        stage = a.stage or (next((r.get("status") for r in store.applied() if job and r.get("id") == job.id), "")
                            if job else "") or "Technical Interview"
        if stage.lower() not in I.KINDS:
            stage = "Technical Interview"
        e, _ = I.add(cfg, job.company if job else a.company, stage, job=job, role=a.role or "")
    e["guide"], e["guide_tries"] = "", 0
    I.update(cfg, e)
    claude, env = _coach_env()
    made = ensure_guides(cfg, claude, env, limit=99)
    e = next((x for x in made if x["n"] == e["n"]), None)
    if not e:
        sys.exit("The guide didn't come back complete; try again (or later, if you're near your usage limit).")
    out(f"Saved: {e['guide']}")
    _open(Path(e["guide"]))


def cmd_strategy(a, cfg):
    import contextlib
    import io
    from .coach import strategy
    store = Store(cfg)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cmd_stats(a, cfg)
    rows = Store(cfg).applied()
    if len(rows) < 10:
        sys.exit(f"Only {len(rows)} application(s) so far: wait for about 30 (and a few weeks of replies) for a useful read.")
    claude, env = _coach_env()
    out(f"Reading {len(rows)} applications and their outcomes ({a.model}, one call)...")
    text = strategy(cfg, claude, rows, buf.getvalue(), env, a.model)
    p = store.dir / f"strategy_{date.today().isoformat()}.md"
    write_atomic(p, text + "\n")
    out(text + f"\n\n(Saved to {p}.)")


def cmd_contact(a, cfg):
    """People who can refer you: add, list, and track them (no Claude)."""
    from . import contacts as C
    if a.action == "add":
        if len(a.args) < 2:
            sys.exit('Usage: contact add "Name" "Company" [--how alum] [--role "SWE"] [--link URL] [--notes "..."]')
        r = C.add(cfg, a.args[0], a.args[1], a.how or "", a.role or "", a.link or "", a.email or "", a.notes or "")
        out(f"Added {C.describe(r)} at {r['company']}. Draft messages: referral {r['company']}")
    elif a.action == "set":
        if len(a.args) < 2 or a.args[1] not in C.STATUSES:
            sys.exit(f"Usage: contact set <n> <{'|'.join(C.STATUSES)}> [--notes ...]")
        r = C.set_status(cfg, int(a.args[0]), a.args[1], a.notes or "")
        out(f"{C.describe(r)} at {r['company']}" if r else "No such number: run `contact list`.")
    elif a.action == "import":
        if not a.args:
            sys.exit("Usage: contact import <path to LinkedIn's Connections.csv>\n"
                     "Get it at linkedin.com: Me > Settings & Privacy > Data privacy > Get a copy of your data > "
                     "Connections (arrives by email in about 10 minutes).")
        try:
            added, dup = C.import_linkedin(cfg, Path(a.args[0]))
        except (OSError, ValueError) as e:
            sys.exit(str(e))
        out(f"Imported {added} LinkedIn connection(s) ({dup} already there).")
        store = Store(cfg)
        m = C.matches(cfg, sorted({r["company"] for r in store.queue()}))
        if m:
            out(f"You know someone at {len(m)} compan(ies) in your job list:")
            for co, ppl in list(m.items())[:20]:
                out(f"   {co}: " + "; ".join(C.describe(p) for p in ppl[:3]))
            out("Referral drafts for those jobs now address these people (night job, or: referral <Company>).")
    elif a.action == "matches":
        store = Store(cfg)
        m = C.matches(cfg, sorted({r["company"] for r in store.queue()} | {r["company"] for r in store.applied()}))
        if not m:
            out("No contacts at companies in your job list or applications yet. Import your LinkedIn connections: "
                "contact import Connections.csv")
        for co, ppl in m.items():
            out(f"{co}: " + "; ".join(C.describe(p) for p in ppl[:4]))
    else:
        rows = C.load(cfg)
        if a.args:
            rows = [r for r in rows if C.same_company(r.get("company", ""), a.args[0])]
        if not rows:
            out('No contacts yet. Add the people you know at companies you want (alumni, friends, recruiters you met):\n'
                '  contact add "Ana Lee" "Stripe" --how alum --role "Software Engineer" --link https://linkedin.com/in/...')
        for r in rows:
            out(f"{r['n']:>3}. {r['company']:<18} {C.describe(r)}" + (f"  last contact {r['last_contact']}" if r.get("last_contact") else ""))


def cmd_linkedin(a, cfg):
    from .coach import linkedin
    claude, env = _coach_env()
    out(f"Writing your LinkedIn profile text from the bank ({a.model}, one call)...")
    text = linkedin(cfg, claude, env, a.model)
    p = Store(cfg).dir / "linkedin_profile.md"
    write_atomic(p, text + "\n")
    out(text + f"\n\n(Saved to {p}. Paste each part into LinkedIn yourself.)")
    _open(p)


MIGRATIONS = [  # (old, new) text fixes Ryan confirmed, applied once to his data files
    ("{Data Platform Engineering Intern}{Jun 2026 -- Aug 2026}", "{Data \\& Analytics Intern, Data Platform}{May 2026 -- Aug 2026}"),
    ("### GoFundMe | Data Platform Engineering Intern | San Francisco, CA | Jun 2026 – Aug 2026",
     "### GoFundMe | Data & Analytics Intern, Data Platform | San Francisco, CA | May 2026 – Aug 2026\n"
     "- Official title and dates confirmed 2026-11-25 (they match LinkedIn). Use this exact title on resumes and "
     "forms; never \"Data Platform Engineering Intern.\""),
]


NOW_TRUE_TERMS = ["pgvector", "RAG", "Stored Procedures"]  # became true (GC Wrapped, GoFundMe); confirmed 2026-11-28
NOW_FALSE_TERMS = ["C++", "HTML", "CSS", "Bash"]  # not resume skills for Ryan (confirmed 2026-11-29); "C" stays


def migrate_config(quiet: bool = False) -> bool:
    """Remove terms that became true from config.toml's forbidden_terms (idempotent)."""
    p = Path(__file__).resolve().parent.parent / "config.toml"
    if not p.exists():
        return False
    t = p.read_text(encoding="utf-8")
    m = re.search(r"(?ms)^forbidden_terms\s*=\s*\[(.*?)\]", t)
    if not m:
        return False
    body = m.group(1)
    new = body
    for term in NOW_TRUE_TERMS:
        new = re.sub(r'\s*"' + re.escape(term) + r'"\s*,?', "", new)
    new = re.sub(r",(\s*)\n", r",\n", new)
    added = [t for t in NOW_FALSE_TERMS if not re.search(r'"' + re.escape(t) + r'"', new)]
    if added:
        new = new.rstrip() + ("," if new.strip() and not new.rstrip().endswith(",") else "") + \
            "\n  " + ", ".join(f'"{t}"' for t in added) + ",\n"
    if new == body:
        return False
    write_atomic(p, t[:m.start(1)] + new + t[m.end(1):])
    if not quiet:
        out("config.toml: forbidden terms updated to match your bank (" + ", ".join(NOW_TRUE_TERMS) + " allowed; "
            + ", ".join(NOW_FALSE_TERMS) + " blocked).")
    return True


def migrate_local_llm(cfg, quiet: bool = False) -> None:
    """9.13: settings written before 9.13 (or pointing at deleted files) are re-detected once, so the agent moves to
    the newest llama-server and the best model on disk without a manual `localllm detect`."""
    from .localllm import CONFIG_VERSION, load, needs_redetect, repair
    store = Store(cfg)
    conf = load(store)
    if needs_redetect(conf):  # forced only for pre-9.13 settings; missing files are re-checked at most once a day
        repair(store, (lambda m: None) if quiet else out, force=conf.get("config_version") != CONFIG_VERSION)


def migrate(cfg, quiet: bool = False) -> int:
    """Apply MIGRATIONS to data/*.tex, data/archetypes/*.tex, the bank, and saved answers (idempotent, no Claude)."""
    migrate_config(quiet)
    try:
        migrate_local_llm(cfg, quiet)
    except Exception as e:  # noqa: BLE001  (optional feature: never block the rest of the update)
        if not quiet:
            out(f"Local model settings not updated ({e.__class__.__name__}: {e}); run python -m resume_tools localllm detect")
    files = [*cfg.data_dir.glob("*.tex"), *(cfg.data_dir / "archetypes").glob("*.tex"),
             cfg.data_dir / "experience_bank.md", cfg.data_dir / "application_answers.md"]
    changed = 0
    for f in files:
        if not f.exists():
            continue
        t = f.read_text(encoding="utf-8")
        new = t
        for old, rep in MIGRATIONS:
            if old in new and rep.split("\n")[0] not in new:
                new = new.replace(old, rep)
        if f.suffix == ".md":
            new = "\n".join(l if "never" in l else l.replace("Data Platform Engineering Intern",
                                                               "Data & Analytics Intern, Data Platform")
                            for l in new.split("\n"))
        if new != t:
            write_atomic(f, new)
            changed += 1
    if changed and not quiet:
        out(f"Updated {changed} data file(s): GoFundMe title is now \"Data & Analytics Intern, Data Platform\" "
            "(May 2026 - Aug 2026), as on LinkedIn.")
    return changed


def cmd_migrate(a, cfg):
    n = migrate(cfg)
    out("Nothing to update." if not n else "Done. Recompile check: python -m resume_tools check data\\ryan_resume_SWE.tex")


def cmd_outreach(a, cfg):
    """Cold email to a hiring manager (or engineer) on the team: email, follow-up, LinkedIn note (one Claude call)."""
    from . import contacts as C
    from .coach import outreach
    from .outreach import company_domain, email_guesses
    store = Store(cfg)
    job = job_by_name(store, a.company)
    company = job.company if job else a.company
    if not company:
        sys.exit('Usage: outreach <Company> "<Person Name>" [--title "Engineering Manager, Payments"] '
                 '[--notes "common ground"] [--email x@y.com]')
    posting = (job.folder / "posting.md").read_text(encoding="utf-8", errors="replace") \
        if job and (job.folder / "posting.md").exists() else ""
    domain, how = company_domain(company, posting, job.url if job else "")
    guesses = [a.email] if a.email else email_guesses(a.name or "", domain)
    applied = bool(job and any(r.get("id") == job.id for r in store.applied()))
    who = (a.name or "the hiring manager") + (f" ({a.title})" if a.title else "")
    claude, env = _coach_env()
    out(f"Writing a cold email to {who} at {company} ({a.model}, one call)...")
    text = outreach(cfg, claude, job, company, job.role if job else "", who, a.notes or "", applied, env, a.model)
    if a.name:
        mine = [r for r in C.at(cfg, company) if r.get("name", "").lower() == a.name.lower()]
        if not mine:
            C.add(cfg, a.name, company, "manager", a.title or "", "", guesses[0] if guesses else "", a.notes or "")
    folder = job.folder if job else (store.dir / "outreach")
    folder.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "_", (a.name or "manager").lower()).strip("_")
    p = folder / f"outreach_{slug}.md"
    addr = ""
    if guesses:
        addr = (f"\n\n## Address to try\n{guesses[0]}" + (f"  (domain from the {how})" if how != "guess" else
                "  (domain guessed from the company name: check it on the company website)")
                + ("\nIf it bounces, try in order: " + ", ".join(guesses[1:4]) if len(guesses) > 1 else ""))
    write_atomic(p, text + addr + "\n")
    out(text + addr + f"\n\n(Saved to {p}. Send it yourself, then: contact set <n> asked. "
        "followups reminds you after 5 days.)")


def cmd_writingstyle(a, cfg):
    """Build data/writing_style.md from your own writing and your edits to drafted answers (one Claude call)."""
    from . import style
    if a.show:
        out(style.text(cfg) or "No writing style yet.")
        return
    d = cfg.data_dir / "writing_samples"
    d.mkdir(exist_ok=True)
    for f in a.files or []:
        src = Path(f)
        if src.exists():
            shutil.copy(src, d / src.name)
    claude, env = _coach_env()
    task, n_s, n_e = style.material(cfg)
    out(f"Learning your writing style from {n_s} sample(s) and {n_e} edited answer(s) (sonnet, one call)...")
    try:
        text = style.build(cfg, claude, env)
    except RuntimeError as e:
        sys.exit(str(e))
    out(text + f"\n\n(Saved to {style.path(cfg)}. Every drafted answer, cover letter, and outreach email now follows "
        "it. Edit the file any time; it's yours.)")


def cmd_priority(a, cfg):
    """Sweep company boards, then move fresh top-choice postings to the front of the job list (no Claude)."""
    from .findjobs import fetch_listings
    from .priority import add_priority
    store, pf = ctx(cfg)
    if not a.no_sweep:
        maybe_sweep(cfg, None, hours=a.hours)
    try:
        listings = fetch_listings(cfg, log=out)
    except Exception as e:  # noqa: BLE001
        sys.exit(f"Couldn't read the job lists ({e}).")
    added = add_priority(cfg, Store(cfg), pf.rules, listings, log=out)
    merge_doubles(cfg)
    if added:
        push_queue(Store(cfg))
        sync_sheet(Store(cfg), quiet=True)
    out(f"{len(added)} new top-choice posting(s) moved to the front." if added else
        "No new postings from your top-choice companies.")


def cmd_githubreview(a, cfg):
    """What a recruiter sees on your GitHub, and what to fix (no Claude; --write drafts README tops, one call)."""
    from .github import findings, review, write_suggestions
    user = a.user or cfg.github_user
    out(f"Reading github.com/{user} (public API, no Claude)...")
    try:
        res = review(user)
    except Exception as e:  # noqa: BLE001
        sys.exit(f"Couldn't read GitHub ({e}).")
    lines = [f"# GitHub review: {user}", "", f"Pinned: {', '.join(res['pinned']) or '(none)'}", "", "## Fix these"]
    lines += [f"- {f}" for f in findings(res)] or ["- Nothing obvious. Nice."]
    if a.write:
        claude, env = _coach_env()
        out("Drafting README openings for your pinned repos (sonnet, one call)...")
        lines += ["", "## README drafts (paste the parts you like at the top of each README)", "",
                  write_suggestions(cfg, claude, env, res)]
    p = Store(cfg).dir / "github_review.md"
    write_atomic(p, "\n".join(lines) + "\n")
    out("\n".join(lines) + f"\n\n(Saved to {p}.)")


# ------------------------------------------------------------------ v9.0: apply fast, reply fast
def cmd_pushsetup(a, cfg):
    """Phone alerts through the free ntfy app: make a private topic, send a test, share it with the Sheet's script."""
    from . import notify
    c = notify.setup(cfg)
    ok = notify.push(cfg, "resume-agent is connected", "You'll get a ping here for fresh strong job matches and for "
                     "recruiter emails that need a reply.", tags="white_check_mark")
    sheet_ok = False
    try:
        sh = Sheet(Store(cfg))
        if sh.connected:
            sh.set_push(c["topic"])
            sheet_ok = True
    except Exception as e:  # noqa: BLE001
        out(f"(Couldn't give the topic to the Sheet's script: {e}. Run updatesheet, then pushsetup again.)")
    out(f"""Your private alert topic: {c['topic']}
(Treat it like a password: anyone with it can read your alerts. Alerts only ever carry a company, a role, and a
short reason; never your resume or answers.)

On your phone, once:
  1. Install "ntfy" (App Store or Google Play; free, no account).
  2. Tap +, "Subscribe to topic", paste the topic above, leave the server as ntfy.sh, Subscribe.
  3. iPhone: allow notifications when asked.
{"A test alert was just sent: you should see it within a few seconds." if ok else
 "The test alert couldn't be sent (no internet?). Run pushsetup again later; the topic stays the same."}
{"The Sheet's script has the topic too, so recruiter emails ping you within the hour even when this PC is off." if sheet_ok
 else "Connect the Sheet (and run updatesheet) so recruiter emails ping you even when this PC is off."}""")


def _reply_slug(row: dict) -> str:
    d = str(row.get("Date", ""))[:10] or date.today().isoformat()
    return f"{d}_{re.sub(r'[^a-z0-9]+', '_', str(row.get('Company', 'company')).lower()).strip('_')[:40]}"


def draft_replies(cfg, claude, env, log=out) -> list[str]:
    """Reply drafts for every employer email the Sheet's script flagged (interview requests, OAs, questions, offers).
    Saved to jobs/replies; Ryan sends them himself. Returns 'Company (stage)' for each draft."""
    from . import replies
    from .autofill import profile
    sh = Sheet(Store(cfg))
    if not sh.connected:
        return []
    try:
        rows = sh.replies_list()
    except Exception as e:  # noqa: BLE001
        log(f"(Recruiter replies skipped: {e})")
        return []
    register_interviews(cfg, rows, log)
    if not claude:
        return []
    phone = profile(cfg).get("phone", "")
    done, made = [], []
    for row in rows[:8]:
        try:
            text = replies.draft(cfg, claude, env, row, phone)
        except RuntimeError as e:
            out(f"(Reply drafts stopped: {e})")
            break
        mid = str(row.get("Message ID", ""))
        if "NO-REPLY-NEEDED" in text[:200]:
            done.append(mid)
            continue
        p = replies.folder(cfg) / f"{_reply_slug(row)}.md"
        write_atomic(p, f"# Reply to {row.get('From', '')} ({row.get('Company', '')}, {row.get('Stage', '')})\n"
                     f"Their email: \"{row.get('Subject', '')}\"\n\n{text}\n")
        done.append(mid)
        made.append(f"{row.get('Company', '')} ({row.get('Stage', '')})")
        log(f"   Reply draft ready: {row.get('Company', '')} ({row.get('Stage', '')}): {p}")
    if done:
        try:
            sh.replies_done(done, "drafted")
        except Exception:  # noqa: BLE001
            pass
    return made



# ------------------------------------------------------------------ v9.2: interviews and online assessments
def _job_for(store, company: str, job_id: str = ""):
    from .data import same_company
    j = store.find_job(job_id) if job_id else None
    if j:
        return j
    row = next((r for r in reversed(store.applied()) if same_company(r.get("company", ""), company)), None)
    j = store.find_job(row["id"]) if row else None
    return j or job_by_name(store, company)


def register_interviews(cfg, rows: list[dict], log=out) -> list[dict]:
    """Employer emails filed as Online Assessment / Recruiter Screen / Technical / Final become calendar entries."""
    from . import interview as I
    store, made = Store(cfg), []
    for row in rows:
        stage = str(row.get("Stage", "")).strip()
        if stage.lower() not in I.KINDS:
            continue
        company = str(row.get("Company", "")).strip()
        if not company:
            continue
        try:
            received = datetime.fromisoformat(str(row.get("Date", ""))[:19].replace("Z", ""))
        except ValueError:
            received = datetime.now()
        job = _job_for(store, company)
        e, created = I.add(cfg, company, stage, job=job, email=row, received=received, msg_id=str(row.get("Message ID", "")))
        if created:
            made.append(e)
            log(f"   New: {I.label(e)} (prep guide coming)")
    return made


def stage_slug(stage: str) -> str:
    return re.sub(r"[^a-z]+", "_", stage.lower()).strip("_")


def ensure_guides(cfg, claude, env, log=out, limit: int = 3) -> list[dict]:
    """A researched prep guide for every upcoming interview or OA that doesn't have one (one Opus call each)."""
    from . import interview as I
    from . import notify
    from .coach import prep_guide
    from .practice import to_patterns
    store, made = Store(cfg), []
    for e in I.upcoming(cfg):
        if len(made) >= limit:
            break
        if e.get("guide") or e.get("guide_tries", 0) >= 3:
            continue
        job = _job_for(store, e["company"], e.get("job_id", ""))
        if job and not e.get("folder"):
            e["folder"], e["job_id"], e["role"] = str(job.folder), job.id, e.get("role") or job.role
        log(f"   Writing the {e['stage']} prep guide for {e['company']} (Opus with web research; a few minutes)...")
        try:
            text = prep_guide(cfg, claude, job, e, env, I.past_for(cfg, e["company"]))
        except RuntimeError as ex:
            log(f"   ({ex}. The guide will be written in a later hourly check.)")
            break
        e["guide_tries"] = e.get("guide_tries", 0) + 1
        if len(text) < 800 or text.startswith("[timed out]"):
            I.update(cfg, e)
            log(f"   (The guide didn't come back complete; trying again next hour.)")
            continue
        m = re.search(r"^PATTERNS:\s*(.+)$", text, re.M)
        e["patterns"] = to_patterns(m.group(1)) if m else []
        path = I.folder(cfg, e) / f"prep_guide_{stage_slug(e['stage'])}.md"
        write_atomic(path, text.strip() + "\n")
        e["guide"] = str(path)
        I.update(cfg, e)
        made.append(e)
        log(f"   Prep guide ready: {path}")
        notify.push(cfg, f"Prep guide ready: {e['company']}", f"{I.label(e)}\nOpen it with: interviews --open {e['n']}",
                    tags="books")
    return made


def interview_reminders(cfg, log=out) -> int:
    from . import interview as I
    from . import notify
    sent = 0
    for key, title, msg in I.reminders(cfg):
        notify.push(cfg, title, msg, priority="high" if key.endswith(("1h", "24h")) else "default", tags="alarm_clock")
        log(f"   Reminder sent: {title}")
        sent += 1
    return sent


def practice_focus(cfg) -> list[str]:
    """Patterns from prep guides of interviews or OAs in the next two weeks."""
    from . import interview as I
    soon, pats = datetime.now() + timedelta(days=14), []
    for e in I.upcoming(cfg):
        d = I.due_at(e)
        if (d is None or d <= soon):
            pats += [p for p in e.get("patterns", []) if p not in pats]
    return pats


def daily_practice_push(cfg) -> None:
    """Once a day after 8am: today's two practice problems to the phone."""
    from . import notify
    from .practice import describe, today
    if not cfg.practice_push or datetime.now().hour < 8:
        return
    flag = cfg.jobs_dir / "practice_pushed.txt"
    if flag.exists() and flag.read_text().strip() == date.today().isoformat():
        return
    picks = today(cfg, practice_focus(cfg))
    if picks and notify.push(cfg, "Today's practice", "\n".join(describe(s) for s in picks)
                             + "\nLog each: practice done <n> --mins 25", tags="brain"):
        write_atomic(flag, date.today().isoformat())


def show_interviews(cfg, days: int = 14) -> None:
    """kitpilot start: interviews and OAs coming up, and today's practice."""
    from . import interview as I
    from .practice import describe, today
    soon = datetime.now() + timedelta(days=days)
    rows = [e for e in I.upcoming(cfg) if (I.due_at(e) or soon) <= soon]
    if rows:
        out("Coming up (prep guides: interviews --open <n>):")
        for e in rows:
            out("   " + I.label(e) + ("" if e.get("guide") else "  [guide pending]"))
    picks = today(cfg, practice_focus(cfg))
    if picks:
        out("Today's practice: " + " | ".join(describe(x).split(":")[0] for x in picks) + "  (practice)")

def cmd_replies(a, cfg):
    """Drafts of replies to recruiters (interview scheduling, OAs, questions, offers). You send them yourself."""
    from . import replies
    if a.auto or a.check:
        claude, env = _coach_env()
        out("Checking for employer emails that need a reply (sonnet, one short call per email)...")
        made = draft_replies(cfg, claude, env)
        if not made:
            out("Nothing new needs a reply.")
    files = replies.pending_files(cfg)
    if a.done is not None:
        if not 1 <= a.done <= len(files):
            sys.exit("No such number: run replies to see the list.")
        f = files[a.done - 1]
        f.rename(f.with_name("sent_" + f.name))
        out(f"Marked as sent: {f.stem}")
        return
    if not files:
        if not (a.auto or a.check):
            out("No reply drafts waiting. (They appear here within the hour after a recruiter emails, once the Sheet's "
                "inbox check and the hourly job are set up; or run: replies --check)")
        return
    out(f"{len(files)} reply draft(s) waiting (answer within 24 hours; send from {app_email(cfg)}):")
    for i, f in enumerate(files, 1):
        out(f"  {i}. {f.stem}")
    if a.open:
        for f in files:
            _open(f)
    out("Open one: replies --open. After you send it: replies --done <n>")


def show_fresh_and_replies(cfg) -> None:
    """kitpilot start: fresh strong matches waiting, and reply drafts not sent yet."""
    from . import replies
    p = cfg.jobs_dir / "fresh_new.md"
    text = ""
    with locked(cfg.jobs_dir):
        if p.exists():
            text = p.read_text(encoding="utf-8").rstrip()
            if text:
                p.unlink()
    if text:
        out("Fresh strong matches (posted in the last day; first in line, apply these first):\n" + text)
    files = replies.pending_files(cfg)
    if files:
        out(f"REPLY FIRST: {len(files)} recruiter email(s) have a reply draft waiting: "
            + ", ".join(f.stem.split("_", 1)[-1] for f in files[:5]) + ". Run: replies --open")


def cmd_discover(a, cfg):
    """Find job boards of hiring YC startups in California (no Claude); the next sweep reads them."""
    from .discover import run
    from .sweep import boards
    known = {(x, s) for x, s, _ in boards(cfg.jobs_dir, [])}
    found = run(cfg.jobs_dir, known, a.limit, log=out)
    for ats, slug, name in found[:40]:
        out(f"   {name}: {ats}/{slug}")
    if found:
        out("They're swept from now on (hourly check, night job, or: sweep).")


def cmd_stories(a, cfg):
    """Interview story bank (STAR stories mapped to common questions), built from the experience bank."""
    from .coach import stories
    p = cfg.data_dir / "story_bank.md"
    if a.show:
        out(p.read_text(encoding="utf-8") if p.exists() else "No story bank yet: run stories.")
        return
    claude, env = _coach_env()
    if p.exists():  # rebuild from the bank alone; the old file stays as a backup
        shutil.copy2(p, p.with_suffix(".bak.md"))
        p.unlink()
    out(f"Building your interview story bank from the experience bank ({a.model}, one call)...")
    try:
        text = stories(cfg, claude, env, a.model)
    except RuntimeError as e:
        sys.exit(str(e))
    write_atomic(p, text + "\n")
    out(text + f"\n\n(Saved to {p}. Fill any [ask Ryan: ...] gaps in the experience bank, then run stories again.\n"
        "Interview briefs, thank-you notes, and reply drafts use it from now on.)")


def drop_misfits(cfg) -> None:
    """Say which jobs an older version had let onto the list and that are gone now (findjobs.drop_misfits)."""
    from .findjobs import check_postings, drop_misfits as drop
    store = Store(cfg)
    job = store.current()
    gone = drop(store, keep=job.id if job else "")
    if gone:
        store.log("misfits_dropped", count=len(gone))
        out(f"Took {len(gone)} job(s) off your list that aren't software jobs, aren't in California or "
            "have no company name:")
        out("\n".join(f"   {line}" for line in gone))
    out_of_reach = check_postings(cfg, store, keep=job.id if job else "")
    if out_of_reach:
        push_queue(store)
        out(f"Took {len(out_of_reach)} job(s) off your list whose posting asks for more than a new grad has:")
        out("\n".join(f"   {line}" for line in out_of_reach))


def merge_doubles(cfg, own: str = "") -> None:
    """One posting is one row: say which second rows left the list (doubles.py; no web, no Claude)."""
    from .doubles import merge
    gone = merge(cfg, Store(cfg), own=own)
    if not gone:
        return
    out(f"Took {len(gone)} job(s) off your list that were on it twice:")
    out("\n".join(f"   {line}" for line in gone))
    push_queue(Store(cfg))


def cmd_fresh(a, cfg):
    """Hourly (no Claude except reply drafts): sweep when due, move fresh strong matches to the front and ping your
    phone, build their fast resumes, find startup boards weekly, and draft replies to recruiter emails."""
    from . import notify
    from .findjobs import candidates, fetch_listings, gate, why_line
    from .localllm import apply_fit
    store, pf = ctx(cfg)
    drop_misfits(cfg)
    if (store.dir / "prep.json").exists() and time.time() - (store.dir / "prep.json").stat().st_mtime < 3 * 3600:
        out("The night job is running; skipping this hour.")
        return
    if not a.no_sweep:
        maybe_sweep(cfg, None, hours=cfg.sweep_every_hours)
    try:
        from .alerts import pull
        pull(cfg, store, log=out)
    except Exception as e:  # noqa: BLE001
        out(f"(Job alerts skipped: {e})")
    try:
        listings = fetch_listings(cfg, log=out)
    except Exception as e:  # noqa: BLE001
        sys.exit(f"Couldn't read the job lists ({e}).")
    try:
        from . import watch
        for line in watch.check(cfg, listings, log=out):
            out(f"Watched company: {line[2:]}")
    except Exception as e:  # noqa: BLE001
        out(f"(Watched companies skipped: {e})")
    from .priority import add_priority
    prio = add_priority(cfg, Store(cfg), pf.rules, listings, log=out)
    store = Store(cfg)
    cand_objs, _ = candidates(cfg, store, pf.rules, listings)
    cands = [dict(c.__dict__) for c in cand_objs]
    fit_p = store.dir / "fit_cache.json"
    if fit_p.exists():
        apply_fit(cands, json.loads(fit_p.read_text(encoding="utf-8")))
    seen_p = store.dir / "fresh_seen.json"
    try:
        seen = set(json.loads(seen_p.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        seen = set()
    now = time.time()
    fresh = [c for c in cands if c["id"] not in seen and c.get("posted_ts")
             and now - c["posted_ts"] <= cfg.fresh_hours * 3600 and c["score"] >= cfg.fresh_min_score
             and not gate(c, cfg.min_fit)]
    fresh.sort(key=lambda c: -c["score"])
    per_co, added = {}, []
    from .fetch import resolve_url
    for c in fresh[: a.max]:
        k = c["company"].lower()
        if per_co.get(k, 0) >= 2:
            continue
        per_co[k] = per_co.get(k, 0) + 1
        why = why_line(c)
        row = {"id": c["id"], "score": str(c["score"]), "company": c["company"], "role": c["role"],
               "location": c["location"], "url": resolve_url(c["url"]), "base_hint": c["base_hint"],
               "source": c["source"], "date_posted": c["posted"], "flags": "; ".join(["fresh"] + c["flags"]),
               "reason": why}
        if store.add_to_queue(row, top=True):
            added.append(({**c, "url": row["url"]}, why))
        seen.add(c["id"])
    with locked(cfg.jobs_dir):
        try:  # another run may have marked more while this one worked
            seen |= set(json.loads(seen_p.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass
        write_atomic(seen_p, json.dumps(sorted(seen)[-5000:]))
    merge_doubles(cfg)
    if added:
        push_queue(Store(cfg))
        sync_sheet(Store(cfg), quiet=True)
        with locked(cfg.jobs_dir), open(cfg.jobs_dir / "fresh_new.md", "a", encoding="utf-8") as f:
            f.write("".join(f"- {c['company']} | {c['role']} ({why})\n" for c, why in added))
        for c, why in added[:3]:
            notify.push(cfg, f"Fresh match: {c['company']}", f"{c['role']}\n{why}\nResume is being built; "
                        "run kitpilot to apply.", url=c["url"], priority="high", tags="briefcase")
        if len(added) > 3:
            notify.push(cfg, f"{len(added) - 3} more fresh matches", ", ".join(c["company"] for c, _ in added[3:8]),
                        tags="briefcase")
        out(f"{len(added)} fresh strong match(es) moved to the front: " + ", ".join(c["company"] for c, _ in added))
    if added or prio:
        env = {**os.environ, "RESUME_AGENT_POINTER": "prep"}
        env.pop("ANTHROPIC_API_KEY", None)
        out("Building their fast resumes (no Claude)...")
        out(_cli("prep", "--count", "0", "--no-write", env=env)[-400:])
    if not added and not prio:
        out("No fresh strong matches this hour.")
    if cfg.discover_startups and not a.no_discover:
        from .discover import due
        if due(cfg.jobs_dir):
            try:
                cmd_discover(argparse.Namespace(limit=150), cfg)
            except Exception as e:  # noqa: BLE001
                out(f"(Startup discovery skipped: {e})")
    claude = shutil.which("claude")
    if claude and not a.no_replies:
        env = dict(os.environ)
        env.setdefault(*BURST)
        env.pop("ANTHROPIC_API_KEY", None)
        env.pop("RESUME_AGENT_POINTER", None)
        made = draft_replies(cfg, claude, env)
        if made:
            notify.push(cfg, "Reply draft ready", "Drafted: " + ", ".join(made) + ". Run replies --open on your PC.",
                        tags="email")
    elif not a.no_replies:
        draft_replies(cfg, None, {})  # still files new interviews and OAs in the calendar
    if claude and cfg.auto_interviewprep:
        env = dict(os.environ)
        env.pop("ANTHROPIC_API_KEY", None)
        env.pop("RESUME_AGENT_POINTER", None)
        try:
            ensure_guides(cfg, claude, env, limit=2)
        except Exception as e:  # noqa: BLE001
            out(f"(Prep guides skipped: {e})")
    interview_reminders(cfg)
    daily_practice_push(cfg)


def cmd_handshake(a, cfg):
    """Handshake as a job source: open your Handshake job searches; the userscript saves every job card you see and
    the full description of every job you click (no Claude, nothing sent or applied on Handshake)."""
    from . import autofill
    from .handshake import SEARCHES, stats
    if a.status:
        s = stats(cfg)
        out(f"Handshake: {s['listings']} job(s) saved, {s['described']} with full descriptions, alumni listed at "
            f"{s['companies_with_alumni']} employer(s).")
        return
    if not autofill.start(cfg, None, None):
        sys.exit(f"Port {cfg.autofill_port} is busy (is kitpilot running? Then just browse Handshake: it's already "
                 "listening).")
    before = stats(cfg)
    for u in (a.urls or SEARCHES[: a.searches]):
        _open(u)
        time.sleep(1.5)
    out("Your Handshake job searches are open (full-time, newest first). Scroll through the results and click any job\n"
        "that looks good: each card you see is saved, and each job you click is saved with its full description (so\n"
        "the agent never asks you to paste it). Jobs you saw earlier while this wasn't running are sent now too.\n"
        "Press Enter here when you're done.")
    _start_reader()
    while True:
        try:
            ev = autofill.EVENTS.get(timeout=1)
            if ev.get("type") == "handshake":
                out(f"   +{ev['new']} new job(s), {ev['described']} description(s) saved ({ev['total']} Handshake jobs total)")
        except queue.Empty:
            pass
        try:
            _LINES.get_nowait()
            break
        except queue.Empty:
            continue
    s = stats(cfg)
    out(f"Saved {s['listings'] - before['listings']} new Handshake job(s) this session; {s['listings']} total, "
        f"{s['described']} with descriptions.")
    if a.add:
        out(_cli("findjobs", "--auto", str(a.add)).strip().splitlines()[-1])
    else:
        out("They're part of every refill from now on (hourly check and night job). Add the best now: "
            "python -m resume_tools findjobs --auto 10")



def cmd_interviews(a, cfg):
    """Upcoming interviews and online assessments (no Claude)."""
    from . import interview as I
    rows = I.load(cfg) if a.all else I.upcoming(cfg)
    if a.open is not None:
        e = I.get(cfg, str(a.open)) if a.open else (I.upcoming(cfg) or [None])[0]
        if not e:
            sys.exit("No such entry: run interviews.")
        if not e.get("guide"):
            sys.exit(f"No prep guide yet for {e['company']} (it's written in the next hourly check, or now with: "
                     f"interviewprep {e['company'].split()[0]}).")
        _open(Path(e["guide"]))
        return
    if not rows:
        out("No interviews or online assessments on the calendar. They're added automatically when an employer emails"
            " (hourly inbox check), or: interview add <Company> --stage \"Technical Interview\" --when \"Dec 3 2pm\"")
        return
    for e in rows:
        extra = "" if e["status"] == "upcoming" else f"  [{e['status']}]"
        said = I.doubt(e) if e["status"] == "upcoming" else ""
        out(I.label(e) + extra + ("" if e.get("guide") else "  [guide pending]")
            + (f"\n     the email says: \"{said}\"" if said else "")
            + (f"\n     guide: {e['guide']}" if e.get("guide") and a.paths else ""))
    out("Open a guide: interviews --open <n>.  Set a time: interview set <n> --when \"Dec 3 2pm\".  After it: debrief <Company>")


def cmd_interview(a, cfg):
    """Add or change calendar entries by hand (they're normally added from employer emails)."""
    from . import interview as I
    if a.action == "add":
        if not a.target:
            sys.exit('Usage: interview add <Company> --stage "Technical Interview" [--when "Dec 3 2pm"] [--deadline ...]')
        store = Store(cfg)
        job = _job_for(store, a.target)
        stage = a.stage or "Technical Interview"
        e, created = I.add(cfg, job.company if job else a.target, stage, job=job, role=a.role or "")
    else:
        e = I.get(cfg, a.target or "")
        if not e:
            sys.exit("No such entry: run interviews.")
    if a.when:
        w = I.parse_when(a.when)
        if not w:
            sys.exit(f'Couldn\'t read "{a.when}". Try "Dec 3 2pm" or "2026-12-03 14:00".')
        e["when" if e["kind"] == "interview" else "deadline"] = w.isoformat(timespec="minutes")
        e["deadline_guess"] = False
        if w > datetime.now():
            e["reminded"] = []  # a new time: reminders start over
    if a.deadline:
        w = I.parse_when(a.deadline)
        if not w:
            sys.exit(f'Couldn\'t read "{a.deadline}".')
        e["deadline"], e["deadline_guess"] = w.isoformat(timespec="minutes"), False
    if a.when or a.deadline:
        e["by_hand"] = True  # his own time: nothing to compare with the email
    if a.platform:
        e["platform"] = a.platform
    if a.action in ("cancel", "done"):
        e["status"] = "cancelled" if a.action == "cancel" else "done"
    I.update(cfg, e)
    out(I.label(e) + ("" if e["status"] == "upcoming" else f"  [{e['status']}]"))
    if a.action == "add" and not e.get("guide"):
        out("Its prep guide is written in the next hourly check (or now: interviewprep " + e["company"].split()[0] + ").")


def cmd_debrief(a, cfg):
    """After an interview or OA: what they asked and how it went (no Claude), then the thank-you note drafts."""
    from . import interview as I
    e = I.get(cfg, a.company) if a.company else next(iter(sorted(
        (x for x in I.load(cfg) if x["status"] == "upcoming" and I.due_at(x) and I.due_at(x) <= datetime.now()),
        key=lambda x: I.due_at(x), reverse=True)), None)
    if not e:
        if not a.company:
            sys.exit("Usage: debrief <Company>")
        e, _ = I.add(cfg, a.company, a.stage or "Technical Interview", job=_job_for(Store(cfg), a.company))
    d = I.folder(cfg, e)
    path = d / f"debrief_{stage_slug(e['stage'])}_{date.today().isoformat()}.md"
    if not path.exists():
        write_atomic(path, I.DEBRIEF_TEMPLATE.format(company=e["company"], stage=e["stage"], day=date.today().isoformat()))
    _open(path)
    out(f"Fill in the debrief that just opened ({path.name}), save it, then press Enter here.")
    input()
    text = path.read_text(encoding="utf-8")
    qs = I.save_debrief(cfg, e, text)
    e["debrief"], e["status"] = str(path), "done"
    if "debrief" not in e.get("reminded", []):
        e.setdefault("reminded", []).append("debrief")
    I.update(cfg, e)
    out(f"Saved. {len(qs)} question(s) added to your question log (questions). The next round's guide uses this.")
    if e["kind"] == "interview" and not a.no_thankyou:
        store = Store(cfg)
        job = _job_for(store, e["company"], e.get("job_id", ""))
        if job:
            from .coach import thank_you
            claude, env = _coach_env()
            out("Drafting thank-you notes from your debrief (sonnet, one call)...")
            try:
                t = thank_you(cfg, claude, job, env, e["stage"], text[-2500:], "sonnet")
                tp = job.folder / f"thank_you_{stage_slug(e['stage'])}.md"
                write_atomic(tp, t + "\n")
                out(t + f"\n\n(Saved to {tp}. Send within a day, from {app_email(cfg)} or as a LinkedIn message.)")
            except RuntimeError as ex:
                out(f"(Thank-you skipped: {ex})")


def cmd_questions(a, cfg):
    """Every question you've been asked in interviews, from your debriefs (no Claude)."""
    from . import interview as I
    rows = I.question_log(cfg, a.company or "")
    if not rows:
        out("No debriefs yet. After each interview: debrief <Company>.")
        return
    for co, st, d, q in rows:
        out(f"{d}  {co} ({st}): {q}")


def cmd_practice(a, cfg):
    """Two coding problems a day by pattern, with spaced review (no Claude)."""
    from . import practice as P
    focus = practice_focus(cfg)
    if a.action == "stats":
        out("Pattern                      tried  clean  of")
        for p, att, clean, tot in P.stats(cfg):
            out(f"{p:28} {att:5} {clean:6} {tot:4}")
        return
    if a.action == "done":
        if not a.args:
            sys.exit("Usage: practice done <n | problem name | leetcode link> [--mins 25] [--hint | --failed]")
        slug = P.find(" ".join(a.args), P.today(cfg, focus, a.n))
        res = "failed" if a.failed else "hint" if a.hint else "solved"
        r = P.log(cfg, slug, res, a.mins)
        out(f"Logged {P.describe(slug).split(':')[0]}: {res}" + (f" in {a.mins} min" if a.mins else "")
            + f". Review again in {r['next_days']} days.")
        return
    picks = P.today(cfg, focus, a.n)
    if focus:
        out("Focused on your upcoming interviews: " + ", ".join(focus[:5]))
    out("Today's practice (" + date.today().strftime("%a %b ") + str(date.today().day) + "):")
    for i, slug in enumerate(picks, 1):
        out(f"  {i}. {P.describe(slug)}")
    out("Time yourself (about 15 min easy, 30 medium, 45 hard), then: practice done <n> --mins 25 [--hint | --failed]")


def cmd_mock(a, cfg):
    """A live mock interview with Claude as the interviewer (interactive; your Pro plan)."""
    from . import interview as I
    from .practice import _state
    store = Store(cfg)
    e = I.get(cfg, a.company) if a.company else (I.upcoming(cfg) or [None])[0]
    job = _job_for(store, e["company"] if e else a.company, (e or {}).get("job_id", "")) if (e or a.company) else None
    kind = a.type or ("oa" if e and e["kind"] == "oa" else "coding" if not e or re.search(r"tech|final", e["stage"], re.I)
                      else "recruiter" if re.search(r"recruit", e["stage"], re.I) else "behavioral")
    minutes = a.minutes or (70 if kind == "oa" else 45)
    claude = shutil.which("claude")
    if not claude:
        sys.exit("Claude Code isn't installed or not on PATH.")
    where = I.folder(cfg, e) if e else (job.folder if job else cfg.jobs_dir / "mocks")
    where.mkdir(parents=True, exist_ok=True)
    work = Path(os.environ.get("TEMP", "/tmp")) / "resume-agent-mock"
    work.mkdir(exist_ok=True)
    for f in work.glob("*"):
        if f.is_file():
            f.unlink()
    guide = Path(e["guide"]).read_text(encoding="utf-8") if e and e.get("guide") and Path(e["guide"]).exists() else ""
    history = "\n\n".join(p.read_text(encoding="utf-8")[-1500:] for p in sorted(where.glob("mock_feedback_*.md"))[-3:])
    history += ("\n\n" + I.past_for(cfg, e["company"])[-2500:]) if e else ""
    recent = ", ".join(list(_state(cfg).get("log", {}))[-25:])
    fb_name = f"mock_feedback_{kind}.md"
    if kind == "oa":
        write_atomic(work / "README.txt", "Problems: problem_N.md. Write answers in solution_N.py. Type \"submit N\" or "
                                         "\"done\" in the Claude window.\n")
    from .coach import mock_system
    from .oneshot import LEAN_SETTINGS
    sysp = work / "mock_system.md"
    write_atomic(sysp, mock_system(cfg, job, e, kind, minutes, guide, history, recent, fb_name))
    company = e["company"] if e else (job.company if job else "a company")
    if kind == "oa":
        out(f"Starting a timed {minutes}-minute online assessment simulation for {company} ({a.model}). Problems appear as\n"
            f"problem_1.md, problem_2.md, ... in {work}; write answers in solution_1.py, ... (open the folder in VS Code:\n"
            f"code \"{work}\"). No hints, like the real thing. Type \"submit 1\" as you finish each, \"done\" at the end to be\n"
            "scored against hidden tests, then /exit.")
    else:
        out(f"Starting a {minutes}-minute {kind} mock for {company} ({a.model}). Talk to the interviewer in the window;\n"
            "for coding, paste your code or write it in solution.py in " + str(work) + ". Say \"done\" to finish and get"
            " scored; then type /exit (or press Ctrl+C twice).")
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)
    subprocess.call([claude, "--system-prompt-file", str(sysp), "--tools", "Read,Write,Bash",
                     "--allowedTools", "Read", "Write", "Bash(date)", "Bash(date:*)",
                     *(["Bash(python:*)", "Bash(python3:*)", "Bash(py:*)"] if kind == "oa" else []), "--strict-mcp-config",
                     "--settings", str(LEAN_SETTINGS), "--model", a.model,
                     "Start the mock interview now."], cwd=work, env=env)
    fb = work / fb_name
    if fb.exists():
        dest = where / f"mock_feedback_{kind}_{datetime.now():%Y-%m-%d_%H%M}.md"
        shutil.copy2(fb, dest)
        with open(cfg.jobs_dir / "mock_log.md", "a", encoding="utf-8") as f:
            f.write(f"\n\n<!-- {company} | {kind} | {date.today().isoformat()} -->\n" + fb.read_text(encoding="utf-8"))
        out(f"Feedback saved: {dest}")
    else:
        out("No feedback file was written (say \"done\" before /exit next time to get scored).")

def auto_interview_briefs(cfg, claude, env, log=out) -> int:
    """Night job: every application whose Sheet status is an OA or interview stage gets a calendar entry and a
    researched prep guide (v9.2; one Opus call each)."""
    if not (cfg.auto_interviewprep and claude):
        return 0
    from . import interview as I
    store = Store(cfg)
    for r in store.applied():
        stage = (r.get("status") or "").strip()
        if stage.lower() in I.KINDS and not any(
                e["stage"].lower() == stage.lower() and e.get("job_id") == r.get("id") for e in I.load(cfg)):
            I.add(cfg, r.get("company", ""), stage, role=r.get("role", ""), job=store.find_job(r.get("id", "")))
    return len(ensure_guides(cfg, claude, env, log, limit=4))


def _old_interview_briefs(cfg, claude, env, log=out) -> int:
    """(v9.1 and earlier) One-page briefs; kept for reference, no longer called."""
    if not (cfg.auto_interviewprep and claude):
        return 0
    from .coach import interview_prep
    store, done = Store(cfg), 0
    for r in store.applied():
        stage = (r.get("status") or "").strip()
        if stage.lower() not in INTERVIEW_STAGES - {"offer"}:
            continue
        job = store.find_job(r.get("id", "")) or job_by_name(store, r.get("company"))
        if not job or not job.folder.exists():
            continue
        marker = job.folder / f"interview_prep_{re.sub(r'[^a-z]+', '_', stage.lower())}.md"
        if marker.exists():
            continue
        research = any(s.lower() in stage.lower() for s in cfg.research_stages)
        try:
            text = interview_prep(cfg, claude, job, env, stage, "opus", research)
        except RuntimeError as e:
            log(f"   (Interview briefs stopped: {e})")
            break
        write_atomic(marker, text + "\n")
        write_atomic(job.folder / "interview_prep.md", text + "\n")
        log(f"   Interview brief ready: {job.company} ({stage}{', with company research' if research else ''}): {marker}")
        done += 1
    return done


def cmd_autofill(a, cfg):
    """Install the userscript, or run the autofill server on its own (for applyto or a job you opened yourself)."""
    from . import autofill
    claude = shutil.which("claude")
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)
    if not autofill.start(cfg, claude, env):
        sys.exit(f"Port {cfg.autofill_port} is busy (is kitpilot already running? It serves autofill itself).")
    if a.action == "install":
        url = f"http://127.0.0.1:{cfg.autofill_port}/resume-agent.user.js"
        out("Opening the userscript in your browser. Tampermonkey shows an install page: click Install.\n"
            "(No Tampermonkey yet? Install it from the Edge Add-ons store first, turn on 'Allow user scripts' in its\n"
            "extension details if Edge asks, then run this again.)")
        _open(url)
        _ask("Press Enter here after you've clicked Install > ")
        return
    store = Store(cfg)
    autofill.STATE.current = store.current()
    out("Autofill server running for the job in progress"
        + (f" ({autofill.STATE.current.company})" if autofill.STATE.current else " (none: it matches pages to job folders)")
        + ". Open the application page; press Enter here to stop.")
    _ask("")


def cmd_thankyou(a, cfg):
    from .coach import thank_you
    store = Store(cfg)
    job = job_by_name(store, a.company)
    if not job:
        sys.exit("No job folder found for that company.")
    claude, env = _coach_env()
    stage = a.stage or next((r.get("status") for r in store.applied() if r.get("id") == job.id), "") or "interview"
    notes = " ".join(a.notes or [])
    if not notes:
        from .interview import past_for
        notes = past_for(cfg, job.company)[-2500:]  # the latest debrief: who you met and what came up
    out(f"Writing thank-you notes for {job.company} ({a.model}, one call)...")
    text = thank_you(cfg, claude, job, env, stage, notes, a.model)
    p = job.folder / "thank_you.md"
    write_atomic(p, text + "\n")
    out(text + f"\n\n(Saved to {p}. Send within a day of the interview.)")


def cmd_negotiate(a, cfg):
    from .coach import negotiate
    from .screen import pay_range
    store = Store(cfg)
    job = job_by_name(store, a.company)
    if not job:
        sys.exit("No job folder found for that company.")
    claude, env = _coach_env()
    post = job.folder / "posting.md"
    pay = pay_range(post.read_text(encoding="utf-8", errors="replace")) if post.exists() else ""
    out(f"Planning the negotiation for {job.company} ({a.model}, one call)...")
    text = negotiate(cfg, claude, job, env, " ".join(a.offer), pay, a.model)
    p = job.folder / "negotiation.md"
    write_atomic(p, text + "\n")
    out(text + f"\n\n(Saved to {p}.)")
    _open(p)


POSITIVE_STAGES = {"online assessment", "recruiter screen", "technical interview", "final round", "offer", "accepted"}


def _age(d: str) -> int | None:
    try:
        return (date.today() - date.fromisoformat((d or "")[:10])).days
    except ValueError:
        return None


def cmd_followups(a, cfg):
    """Applications worth a nudge, on this PC (no Claude): quiet after 7-21 days, top-choice ones first."""
    store = Store(cfg)
    pull_sheet(store)
    rows = store.applied()
    top = [company_key(c) for c in cfg.custom_companies + cfg.preferred_companies]
    due = []
    for r in rows:
        st, age = (r.get("status") or "Applied").strip(), _age(r.get("date_applied"))
        if age is None or st.lower() not in ("applied", "", "no response"):
            continue
        if 7 <= age <= 21:
            pri = 0 if company_key(r.get("company", "")) in top or "+custom" in (r.get("mode") or "") else 1
            due.append((pri, -age, r))
    if not due:
        out("No follow-ups due: nothing has sat 7-21 days without an answer.")
    else:
        out(f"{len(due)} application(s) quiet for 7-21 days (top choices first):")
        for pri, neg_age, r in sorted(due, key=lambda x: (x[0], x[1]))[: a.limit]:
            folder = Path(r.get("folder") or "")
            has_ref = (folder / "referral.md").exists() if r.get("folder") else False
            tip = "send the referral messages you drafted" if has_ref else f"referral {r['company']}"
            out(f"  {'*' if pri == 0 else ' '} {r['company']} | {r.get('role', '')[:50]} ({-neg_age} days): {tip}")
        out("\n* = top-choice company. A referral or a short note to a recruiter beats waiting; don't email the "
            "generic careers address.")
    from . import contacts as C
    waiting = C.due(cfg)
    if waiting:
        out("\nReferral asks with no reply after 5+ days (one short, polite nudge; then let it go):")
        for r in waiting:
            out(f"    {r['company']}: {r['name']} (asked {r['age']} days ago)  ->  contact set {r['n']} replied|referred|no-reply")
    stuck = [r for r in rows if (r.get("status") or "").strip().lower() in INTERVIEW_STAGES - {"offer"}]
    if stuck:
        out("\nIn interviews (thank-you notes: thankyou <Company> \"notes\"; prep: interviewprep <Company>):")
        for r in stuck:
            out(f"    {r['company']} | {r.get('role', '')[:50]}: {r.get('status')}")


NOT_A_SKILL = {"Make"}  # the build tool can't be told from the verb that starts half of all sentences


def skill_terms(pf) -> tuple[list[str], list[str]]:
    """(the bank's skills, common skills the bank doesn't name): what job_skills looks for, worked out once."""
    from .fast import COMMON_TERMS, _has, _norm
    from .similar import vocabulary
    known = _norm(pf.corpus)
    return [t for t in vocabulary(pf.bank) if t not in NOT_A_SKILL], [t for t in COMMON_TERMS if not _has(known, t)]


def job_skills(posting: str, resume: str, terms: tuple[list[str], list[str]]) -> dict[str, list[str]]:
    """The skills a posting names: shown on the resume, only in the bank ("hidden"), or in neither ("lack")."""
    from .fast import _has, _norm
    text, shown = _norm(posting), _norm(resume)
    mine = [t for t in terms[0] if _has(text, t)]
    here = {t for t in mine if _has(shown, t)}
    return {"shown": [t for t in mine if t in here], "hidden": [t for t in mine if t not in here],
            "lack": [t for t in terms[1] if _has(text, t)]}


def skill_gaps(cfg, last: int = 100) -> tuple[int, list[tuple[str, int]], list[tuple[str, int]]]:
    """(postings read, skills they ask for that aren't in the bank, skills in the bank that the resumes left out)."""
    from collections import Counter
    terms = skill_terms(load_project(cfg))
    posts = sorted(cfg.resumes_dir.glob("*/posting.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:last]
    lack, shown_missing = Counter(), Counter()
    for p in posts:
        tex = next(p.parent.glob("*.tex"), None)
        resume = tex.read_text(encoding="utf-8", errors="replace") if tex else ""
        found = job_skills(p.read_text(encoding="utf-8", errors="replace"), resume, terms)
        lack.update(found["lack"])
        if resume:
            shown_missing.update(found["hidden"])
    return len(posts), lack.most_common(12), shown_missing.most_common(10)


def cmd_skillgaps(a, cfg):
    """Which skills your target postings ask for that you don't have (or don't show), counted on this PC."""
    n, lack, shown_missing = skill_gaps(cfg, a.last)
    if n < 5:
        sys.exit("Fewer than 5 saved postings: apply to a few more first.")
    out(f"Across your last {n} postings:\n\nSkills they ask for that aren't in your bank (learn or build a project):")
    for t, c in lack:
        out(f"  {t:22} {c:>4} postings ({100 * c // n}%)")
    out("\nSkills you have that your resumes often leave out (worth a bullet or a skills-line spot):")
    for t, c in shown_missing:
        out(f"  {t:22} {c:>4} postings ({100 * c // n}%)")
    out("\nAdd a real new skill or project with: updateresume \"<what you built and with what>\"")


def cmd_digest(a, cfg):
    """This week at a glance (no Claude)."""
    store = Store(cfg)
    pull_sheet(store)
    rows = store.applied()
    week = [r for r in rows if (_age(r.get("date_applied")) or 999) < 7]
    pos = [r for r in rows if (r.get("status") or "").strip().lower() in POSITIVE_STAGES]
    rej = [r for r in rows if (r.get("status") or "").strip().lower() == "rejected"]
    out(f"Last 7 days: {len(week)} application(s). All time: {len(rows)}; {len(pos)} moved forward, {len(rej)} rejected.")
    if week:
        by = {}
        for r in week:
            k = "custom" if "+custom" in (r.get("mode") or "") else "fast"
            by[k] = by.get(k, 0) + 1
        out("   This week by tier: " + ", ".join(f"{k} {v}" for k, v in by.items()))
    for r in pos:
        out(f"   Moving: {r['company']} | {r.get('role', '')[:50]}: {r.get('status')}")
    out(f"   Job list: {len(store.queue())} waiting.")
    cmd_followups(argparse.Namespace(limit=5), cfg)


def cmd_check(a, cfg):
    store = Store(cfg)
    if a.file:
        tex, job = Path(a.file).resolve(), None
    else:
        job = require_current(store)
        tex = job.tex
    kws = [k.strip() for k in (a.keywords or "").split(",") if k.strip()]
    if job:
        kf = _keywords_file(job)
        if kws:
            write_atomic(kf, json.dumps(kws))
        elif kf.exists():
            kws = json.loads(kf.read_text(encoding="utf-8"))
    rep = run_check(cfg, tex, kws)
    out(rep.render())
    if rep.pdf_path:
        out(f"PDF: {rep.pdf_path}")
    if a.text and rep.text:
        out("\n----- TEXT AS AN ATS PARSER SEES IT -----\n" + rep.text)
    sys.exit(0 if rep.ok else 1)


def _add_applied(store: Store, row: dict) -> bool:
    try:
        return store.add_applied(row)
    except OSError as e:  # Windows: the file is open in Excel
        sys.exit(f"NOT RECORDED: {store.applied_p} couldn't be written ({e.strerror}). Close it if it's open in "
                 "Excel, then run done again (in kitpilot: press Enter).")


def cmd_done(a, cfg):
    store, pf = ctx(cfg)
    job = store.current()
    if job and a.company and added.known(job.company) and not same_company(a.company, job.company):
        sys.exit(f"Nothing recorded: the job in progress is {job.company} | {job.role}, not {a.company}.\n"
                 "If you submitted the open one: python -m resume_tools done\n"
                 f"To record {a.company}: python -m resume_tools park (keeps the open job's progress), then "
                 f"python -m resume_tools done --company \"{a.company}\" --role \"{a.role or '<role>'}\"")
    if not job and a.company:
        jid = job_id(a.url or "", a.company, a.role or "")
        row = {"id": jid, "date_applied": date.today().isoformat(), "company": a.company, "role": a.role or "",
               "location": "", "url": a.url or "", "base": "", "cover_letter": "", "folder": "", "source": "manual",
               "status": "Applied"}
        if not _add_applied(store, row):
            out("Already recorded.")
            return
        Sheet(store).record_application({**row, "notes": a.notes or ""})
        store.log("applied", id=jid, company=a.company, role=a.role, manual=True)
        out(f"Recorded: {a.company} | {a.role}")
        sync_sheet(store)
        return
    if not job:
        last = [h for h in store.history() if h.get("event") == "applied"]
        if last:
            out(f"No job in progress. The last one recorded was {last[-1].get('company')} | {last[-1].get('role')}.")
        out("To record an application you made yourself: python -m resume_tools done --company \"X\" --role \"Y\" [--url U]")
        sys.exit(1)
    if not added.known(job.company):
        added.name_job(cfg, store, job)
        if a.company:
            added.change_job(store, job, {"company": a.company, "role": a.role or ""}, typed=True)
        if not added.known(job.company):
            sys.exit("Nothing recorded: the company for this job isn't known. Type: "
                     "python -m resume_tools done --company \"<Company>\" --role \"<Role>\"")
    record_applied(cfg, store, pf, job, a.notes or "")


def record_applied(cfg, store: Store, pf, job: Job, notes: str = "", send: bool = True) -> bool:
    """Write down that Ryan submitted this job: applied.csv, its folder, the list, the Sheet. False: it already was.
    send=False leaves the Sheet's changes in the outbox for the caller to send."""
    if "application" not in job.steps:
        out("(The form wasn't marked as filled, but recording it as submitted since Ryan says it's done.)")
    qrow = next((r for r in store.queue() if r["id"] == job.id), {})
    posted, lag = (qrow.get("date_posted") or "")[:10], ""
    try:
        lag = str(max((date.today() - date.fromisoformat(posted)).days, 0)) if posted else ""
    except ValueError:
        pass
    row = {"id": job.id, "date_applied": date.today().isoformat(), "company": job.company, "role": job.role,
           "location": job.location, "url": job.url, "base": job.base,
           "cover_letter": {"ready": "yes"}.get(job.cover_letter, job.cover_letter or ""),
           "folder": str(job.folder.relative_to(ROOT)) if job.folder.is_relative_to(ROOT) else str(job.folder),
           "source": job.source, "status": "Applied", "mode": job.mode, "date_posted": posted, "lag_days": lag}
    fresh = _add_applied(store, row)  # first: if it fails, the job stays in progress
    job.mark("submitted")
    job.status = "applied"
    if notes:
        job.notes = (job.notes + "\n" + notes).strip()
    job.save()
    _let_go(store, job)
    store.log("applied", id=job.id, company=job.company, role=job.role, url=job.url)
    if fresh:
        Sheet(store).record_application({**row, "notes": job.notes})
    try:
        store.remove_from_queue(job.id)
    except OSError:
        out("(queue.csv couldn't be written; this job is dropped from it the next time the list is read.)")
    push_queue(store)
    out(f"APPLIED: {job.company} | {job.role}  ({date.today():%b} {date.today().day})"
        + (f"  ({lag} day(s) after it was posted)" if lag else ""))
    if send:
        sync_sheet(store)
    for note in store.rule_blocks(job.company, pf.rules):
        out(f"COMPANY RULE NOW: {note}")
    left = len(store.queue())
    out(f"QUEUE: {left} job(s) left" + (" (LOW: run /findjobs)" if left < cfg.queue_low else ""))
    return fresh


def _let_go(store: Store, job: Job) -> None:
    """The job is no longer the open one. Another job that is open stays open."""
    cur = store.current()
    if not cur or cur.id == job.id:
        store.set_current(None)


def cmd_skip(a, cfg):
    store = Store(cfg)
    job = store.current()
    named = (store.stored_id(a.url) or job_id(a.url)) if a.url else ""
    if not job or (named and named != job.id):
        if a.url:
            jid = named
            store.remove_from_queue(jid)
            store.log("skipped", id=jid, url=a.url, reason=a.reason)
            out(f"Skipped {a.url}: {a.reason}")
            return
        sys.exit("No job in progress to skip.")
    skip_job(store, job, a.reason, a.later)


def skip_job(store: Store, job: Job, reason: str, later: bool = False, send: bool = True) -> None:
    """Take a job off the list for good, or (later) move it to the end."""
    _let_go(store, job)
    if later:
        job.status = "parked"
        job.save()
        with store.locked():
            q = store.queue()
            low = str(round(min([effective_score(x) for x in q] + [0]) - 1, 2))
            if not any(r["id"] == job.id for r in q):
                q.append({"id": job.id, "company": job.company, "role": job.role, "location": job.location, "url": job.url,
                          "base_hint": job.base, "source": job.source, "reason": f"deferred: {reason}"})
            for r in q:
                if r["id"] == job.id:
                    r["score"] = low
            store.save_queue(q)
        store.log("deferred", id=job.id, company=job.company, reason=reason)
        out(f"Moved to the end of the queue: {job.company} | {job.role}")
    else:
        job.status = "skipped"
        job.save()
        store.remove_from_queue(job.id)
        store.log("skipped", id=job.id, company=job.company, role=job.role, url=job.url, reason=reason)
        out(with_link(f"Skipped: {job.company} | {job.role} ({reason})", job.url))
    push_queue(store)
    if send:
        sync_sheet(store, quiet=True)


def cmd_park(a, cfg):
    store = Store(cfg)
    job = require_current(store)
    job.status = "parked"
    job.save()
    store.set_current(None)
    with store.locked():
        q = store.queue()
        if not any(r["id"] == job.id for r in q):
            # The same posting queued under another link gives way to the parked job, which has the work done on it.
            if key := posting_key(job.url):
                for r in [r for r in q if posting_key(r.get("url", "")) == key]:
                    store.remove_from_queue(r["id"])
            store.add_to_queue({"id": job.id, "company": job.company, "role": job.role, "location": job.location,
                                "url": job.url, "base_hint": job.base, "source": job.source, "reason": "parked"}, top=True)
        else:
            # Only the parked job moves. (Before v9.7 this bumped every row, reversing the queue, or crashed.)
            for r in q:
                if r["id"] == job.id:
                    store.put_on_top(r, q)
            store.save_queue(q)
    store.log("parked", id=job.id, company=job.company)
    out(f"Parked {job.company} | {job.role} at the top of the queue; its progress is kept ({job.folder}).")


def show_unread_rules(cfg, pf) -> None:
    """The lines of company_rules.md that are not applied: a company he meant to block is not blocked."""
    from . import selfcheck
    with listening() as heard:
        parse_rules(pf.rules)
    said = selfcheck.lines(cfg)  # the night run may have listed the same line already
    for msg in heard:
        if not any(" ".join(msg.split()) in line for line in said):
            out(f"CHECK: {msg}")


def cmd_status(a, cfg):
    store, pf = ctx(cfg)
    err = sync_sheet(store, quiet=True)
    job = store.current()
    if job:
        out("IN PROGRESS")
        describe(store, pf, job)
    else:
        out("No job in progress.")
        q = store.queue()
        out(f"QUEUE: {len(q)} job(s)" + (" (LOW: run /findjobs)" if len(q) < cfg.queue_low else ""))
        for i, r in enumerate(q[:5], 1):
            out(f"  {i}. {r['company']} | {r['role']} | {r.get('location', '')}")
    from . import formcheck
    waiting = [(j, n) for j in formcheck.prepared(store) if (n := formcheck.note(cfg, j))]
    if waiting:
        out("FORMS (the questions: python -m resume_tools formcheck)")
        for j, n in waiting:
            out(f"  {j.company} | {j.role}: {n}")
    applied = store.applied()
    out(f"APPLIED: {len(applied)} total, {sum(1 for r in applied if r.get('date_applied', '') >= date.today().isoformat())} today")
    sh = Sheet(store)
    pending = len(sh.pending())
    out("GOOGLE SHEET: " + (f"connected ({sh.sheet_url})" if sh.connected else "not connected (see HOW_TO_USE.md, 'The Google Sheet')")
        + (f"; {pending} change(s) waiting to sync" if pending else "") + (f"; last error: {err}" if err else ""))
    show_unread_rules(cfg, pf)
    show_selfcheck(cfg)


def add_link(store: Store, a, found: dict) -> None:
    """`queue add <link>`. For a link already listed or started, what was typed (and what was missing) is filled in."""
    typed = {k: v.strip() for k, v in (("company", a.company), ("role", a.role)) if v and added.known(v)}
    row = {"id": store.stored_id(a.arg) or job_id(a.arg, a.company or "", a.role or ""),
           "company": typed.get("company", "?"), "role": typed.get("role", "?"),
           "url": a.arg, "base_hint": a.base or "", "source": "added by Ryan", "score": "50",
           "reason": "added by Ryan"}
    added.fill_row(row, found)
    if store.add_to_queue(row, top=a.top):
        out(f"Added: {row['company']} | {row['role']}" + (f" | {row['location']}" if row.get("location") else ""))
        if not added.known(row["company"]):
            out(added.need_company(a.arg))
        return
    changed = []
    job = None if store.is_applied(row["id"], a.arg) else store.find_job(row["id"])
    if job and job.status in ("in_progress", "parked"):
        before = (job.company, job.role, job.location)
        added.change_job(store, job, found)
        added.change_job(store, job, typed, typed=True)
        if before != (job.company, job.role, job.location):
            changed.append(job)
    rows = store.queue()
    for r in rows:
        if r.get("id") == row["id"] or added.same_link(r, a.arg):
            before = dict(r)
            r.update(typed)
            added.fill_row(r, found)
            if r != before:
                changed.append(r)
                store.save_queue(rows)
    if changed:
        c = changed[-1]
        c = c if isinstance(c, dict) else vars(c)
        out(f"Updated: {c['company']} | {c['role']}")
    else:
        out("Already in the queue or already applied.")


def cmd_queue(a, cfg):
    store = Store(cfg)
    if a.action in (None, "list"):
        q = store.queue()
        if not q:
            out("Queue is empty: run /findjobs.")
        for i, r in enumerate(q, 1):
            out(f"{i:>3}. [{effective_score(r):.1f}] {r['company']} | {r['role']} | {r.get('location', '')} | base {r.get('base_hint', '')}"
                + (f" | {r['flags']}" if r.get("flags") else "") + f"\n     {r.get('url', '')}")
        return
    found = {}
    if a.action == "add":
        if not a.arg:
            sys.exit("Usage: queue add <url> [--company C --role R --base B --top]")
        found = added.read(cfg, a.arg)  # outside the lock: it asks the job site
    with store.locked():  # read again inside, so a job added by another run stays
        q = store.queue()
        if a.action == "add":
            add_link(store, a, found)
        elif a.action == "custom":
            try:
                r = q[int(a.arg) - 1]
            except (TypeError, ValueError, IndexError):
                sys.exit("Give the job's number from `queue list`.")
            flags = [f for f in (r.get("flags") or "").split("; ") if f]
            if "custom" in flags:
                flags.remove("custom")
                msg = "fast tier (no Claude)"
            else:
                flags.append("custom")
                msg = "custom tier (Claude tailors it)"
            r["flags"] = "; ".join(flags)
            store.save_queue(q)
            out(f"{r['company']} | {r['role']}: {msg}")
        elif a.action in ("remove", "top"):
            try:
                r = q[int(a.arg) - 1]
            except (TypeError, ValueError, IndexError):
                sys.exit("Give the job's number from `queue list`.")
            if a.action == "remove":
                store.remove_from_queue(r["id"])
                store.log("skipped", id=r["id"], company=r["company"], role=r["role"], url=r.get("url", ""),
                          reason="removed from queue")
                out(with_link(f"Removed {r['company']} | {r['role']}", r.get("url", "")))
            else:
                store.put_on_top(r, q)
                store.save_queue(q)
                out(f"Moved to the top: {r['company']} | {r['role']}")
    push_queue(store)
    sync_sheet(store, quiet=True)


def cmd_findjobs(a, cfg):
    from .findjobs import candidates, fetch_listings, gate, why_line
    store, pf = ctx(cfg)
    cand_p = store.dir / "candidates.json"
    if a.add or a.auto or a.better:
        cands = json.loads(cand_p.read_text(encoding="utf-8")) if cand_p.exists() else []
        if a.add:
            picks = json.loads(Path(a.add).read_text(encoding="utf-8"))
        else:
            # No Claude review: skip clear disqualifiers and weak local-model fits, at most 2 per company.
            picks, per_co, bar = [], {}, None
            if a.better:  # only jobs that would stand among the first queue_target of the list
                q = store.queue()
                bar = effective_score(q[cfg.queue_target - 1]) if len(q) >= cfg.queue_target > 0 else None
            for i, c in enumerate(cands):
                if len(picks) >= (a.auto or a.better):
                    break
                # ranked as the list will rank it: an old posting loses points for its age there
                rank = effective_score({"score": c.get("score"), "date_posted": c.get("posted")})
                if gate(c, cfg.min_fit) or (bar is not None and rank <= bar):
                    continue
                key = c["company"].lower()
                if per_co.get(key, 0) >= 2:
                    continue
                per_co[key] = per_co.get(key, 0) + 1
                picks.append({"n": i + 1, "reason": why_line(c)})
        added = 0
        for p in picks:
            try:
                c = cands[int(p["n"]) - 1]
            except (KeyError, ValueError, IndexError):
                out(f"Skipping pick {p}: no such candidate number (run findjobs again to refresh the list).")
                continue
            from .fetch import resolve_url
            row = {"id": c["id"], "score": str(p.get("score", c["score"])), "company": c["company"], "role": c["role"],
                   "location": c["location"], "url": resolve_url(c["url"]), "base_hint": p.get("base", c["base_hint"]),
                   "source": c["source"], "date_posted": c["posted"], "flags": "; ".join(c["flags"]),
                   "reason": p.get("reason", "")}
            added += store.add_to_queue(row)
        merge_doubles(cfg)
        store.log("findjobs_added", count=added)
        push_queue(store)
        sync_sheet(store, quiet=True)
        out(f"Added {added} job(s). Queue now has {len(store.queue())}.")
        return
    pulled = pull_sheet(store)
    if pulled:
        out(f"(Picked up {pulled} application(s) you added in the Google Sheet.)")
    merge_doubles(cfg)
    try:
        listings = fetch_listings(cfg, log=out)
    except Exception as e:
        sys.exit(f"Couldn't download job listings ({e}). Check your internet connection and try again.")
    cand_objs, stats = candidates(cfg, store, pf.rules, listings)
    cands = [dict(c.__dict__) for c in cand_objs]
    from .localllm import apply_fit, screen_candidates
    if a.screen:
        screen_candidates(store, cands, a.screen, log=out)
    fit_p = store.dir / "fit_cache.json"
    if fit_p.exists():
        apply_fit(cands, json.loads(fit_p.read_text(encoding="utf-8")))
        cands.sort(key=lambda c: -c["score"])
    write_atomic(cand_p, json.dumps(cands, indent=1))
    out(f"{stats['active']} active new-grad listings -> {len(cands)} match (CA, SWE/Data/AI, Bachelor's, last "
        f"{cfg.max_age_days} days, not applied/queued/skipped). Queue has {len(store.queue())}; target {cfg.queue_target}.\n")
    for i, c in enumerate(cands[: a.show], 1):
        out(f"{i:>3}. [{c['score']:>5}] {c['company']} | {c['role']} | {c['location'][:60]} | posted {c['posted']} | "
            f"base {c['base_hint']}" + (f" | local fit {c['fit']}/10: {c['fit_reason']}" if "fit" in c else "")
            + (f" | {'; '.join(c['flags'])}" if c["flags"] else ""))
    out(f"\nCandidates saved to {cand_p}. Add picks with: python -m resume_tools findjobs --add <picks.json>")


def push_script(sh, only_if_changed: bool = False) -> None:
    """Update the Sheet's Apps Script (google/tracker.gs) in place with clasp: same web app URL, new code.

    only_if_changed: what agentupdate runs. It pushes nothing when the web app already has this version, opens the
    editor only for a new permission, and never ends the update: a push that fails is named and tried again next time.
    """
    clasp = shutil.which("clasp")
    google, proj = ROOT / "google", ROOT / "google" / "clasp_project"
    if not clasp or not (proj / ".clasp.json").exists():
        if only_if_changed:
            return  # the Sheet's script was set up by hand, or not at all
        sys.exit("clasp or google/clasp_project isn't set up (setup.ps1 creates both). Or paste google/tracker.gs into "
                 "the Apps Script editor (Extensions > Apps Script) and save.")
    files = {"tracker.js": google / "tracker.gs", "appsscript.json": google / "appsscript.json"}
    # Line ends don't count: git may write them differently on the next checkout.
    version = hashlib.sha256(b"\0".join(p.read_bytes().replace(b"\r\n", b"\n") for p in files.values())).hexdigest()
    pushed = proj / "pushed.txt"  # the version the web app has, written only once the new code is really live
    if only_if_changed and not sh.connected:
        return
    if only_if_changed and pushed.exists() and pushed.read_text(encoding="utf-8").strip() == version:
        out("The Sheet's script is up to date.")
        return
    old = proj / "appsscript.json"
    new_permission = _scopes(old) != _scopes(files["appsscript.json"])
    try:
        live = _push_with_clasp(sh, clasp, proj, files)
    except (SystemExit, OSError, subprocess.SubprocessError) as e:
        if not only_if_changed:
            raise
        live = False
        out(str(e))
    if live:
        write_atomic(pushed, version + "\n")
    if only_if_changed and not live:
        out("The Sheet's script was NOT updated (see above). Run `updatesheet` to fix it; the next agentupdate tries\n"
            "again too.")
        return
    if only_if_changed and not new_permission:
        out("The Sheet's script is updated.")
        return
    script_id = json.loads((proj / ".clasp.json").read_text(encoding="utf-8")).get("scriptId", "")
    url = f"https://script.google.com/home/projects/{script_id}/edit"
    out("\nOne last step, once: in the Apps Script editor that just opened, pick setupInbox in the function menu at\n"
        "the top, click Run, and allow the permissions (read-only Gmail). Use the Google account that receives your\n"
        f"application emails ({app_email(sh.store.cfg)}). After that the inbox is checked every hour automatically.\n"
        "(Updating from before v9.0? Run setupInbox once more anyway: it asks for one new permission, \"connect to an\n"
        "external service\", which only sends the short phone alerts to ntfy.sh.)")
    _open(url)


def _push_with_clasp(sh, clasp: str, proj: Path, files: dict[str, Path]) -> bool:
    """Send the files and point the web app at them. False when the web app may still run the old code."""
    manifest = proj / "appsscript.json"
    before = manifest.read_bytes() if manifest.exists() else b""
    for name, p in files.items():
        shutil.copy2(p, proj / name)
    run = lambda *args: subprocess.run([clasp, *args], cwd=proj, capture_output=True, text=True, encoding="utf-8",
                                       errors="replace", stdin=subprocess.DEVNULL, timeout=300)
    r = run("push", "-f")
    out((r.stdout + r.stderr).strip()[-600:])
    if r.returncode:
        manifest.write_bytes(before)  # so that the next try still sees a new permission
        sys.exit("clasp push failed (see above). If it says you're logged out: clasp login")
    m = re.search(r"/s/([\w-]+)/exec", sh.conf.get("url", ""))
    live = False
    if m:  # point the existing web app deployment at the new code, so the URL doesn't change
        r = run("update-deployment", m.group(1), "-d", "job tracker")
        if r.returncode:
            r = run("deploy", "-i", m.group(1), "-d", "job tracker")
        out((r.stdout + r.stderr).strip()[-400:])
        live = not r.returncode
        if r.returncode:
            manifest.write_bytes(before)
            out("Couldn't update the web app automatically. In the editor: Deploy > Manage deployments > pencil icon >\n"
                "Version: New version > Deploy (the URL stays the same).")
    try:  # v9.0: inbox check every hour (was daily), and phone alerts for recruiter emails
        sh.inbox_hourly()
        from . import notify
        if notify.conf(sh.store.cfg).get("topic"):
            sh.set_push(notify.conf(sh.store.cfg)["topic"])
    except Exception:  # noqa: BLE001 - setupInbox does the same once permissions are granted
        pass
    return live


def _scopes(manifest: Path) -> list[str]:
    """The permissions an appsscript.json asks for. Only a change in these needs a click in the Apps Script editor."""
    try:
        return sorted(json.loads(manifest.read_text(encoding="utf-8")).get("oauthScopes", []))
    except (OSError, ValueError, AttributeError):
        return []


def cmd_sheet(a, cfg):
    store = Store(cfg)
    sh = Sheet(store)
    if a.action == "connect":
        try:
            url = sh.connect(a.arg or "")
        except SheetError as e:
            sys.exit(f"Couldn't connect: {e}")
        out(f"Connected: {url}")
        notes_p = store.dir / "import_notes.json"
        notes = json.loads(notes_p.read_text(encoding="utf-8")) if notes_p.exists() else {}
        for r in store.applied():
            sh.record_application({**r, "notes": notes.get(r["id"], "")})
        push_queue(store)
        sent, err = sh.flush()
        out(f"Uploaded {len(store.applied())} existing application(s) and the job queue." if not err else err)
    elif a.action == "sync":
        push_queue(store)
        err = sync_sheet(store)
        added = pull_sheet(store)
        if not err:
            out("In sync.")
        if added:
            out(f"Picked up {added} application(s) added in the sheet.")
    elif a.action == "status":
        if not sh.connected:
            out("Google Sheet: not connected")
            sys.exit(1)
        try:
            sh._call({"action": "ping"}, timeout=20)
            out(f"Google Sheet: connected {sh.sheet_url}")
        except SheetError as e:
            out(f"Google Sheet: connected but not reachable ({e})")
            sys.exit(2)
    elif a.action == "pull":
        out(f"Picked up {pull_sheet(store)} new row(s) from the sheet.")
    elif a.action == "push-script":
        push_script(sh, a.if_changed)
    elif a.action == "open":
        if not sh.sheet_url:
            sys.exit("Not connected yet (see HOW_TO_USE.md, 'The Google Sheet').")
        webbrowser.open(sh.sheet_url)
        out(sh.sheet_url)
    elif a.action == "update":
        if not a.arg:
            sys.exit("Usage: sheet update <Company> --status \"Recruiter Screen\" [--round 1] [--next ...] [--date YYYY-MM-DD] [--note ...]")
        match = applications_for(store, a.arg)
        if not match:
            sys.exit(f"No application to '{a.arg}' found. Check the spelling (python -m resume_tools status), or "
                     "run `python -m resume_tools sheet pull` if you added it in the sheet yourself.")
        if len(match) > 1:
            sys.exit(several_applications(match, 'sheet update <id> --status "<Status>"'))
        one = match[0]
        try:
            sh.update_status(company=one["company"], jid=one["id"], status=a.status, round=a.round, next_step=a.next,
                             next_date=a.date, note=a.note)
        except SheetError as e:
            sys.exit(str(e))
        if a.status:
            with store.locked():
                store.replace_applied([{**r, "status": a.status} if r["id"] == one["id"] else r for r in store.applied()])
        err = sync_sheet(store, quiet=True)
        out("Updated." if not err else err if err.startswith("Sheet refused") else
            "Saved locally; it will sync to the sheet automatically.")
    else:
        sys.exit("Usage: sheet connect <url> | sync | pull | open | update <Company> --status ...")


def cmd_fetch(a, cfg):
    try:
        p = fetch_posting(a.source)
    except FetchError as e:
        sys.exit(f"FETCH FAILED: {e}")
    out(f"SOURCE: {p.source} | TITLE: {p.title} | COMPANY: {p.company}\n\n{p.text}")


def folder_trusted() -> bool | None:
    p = Path.home() / ".claude.json"
    if not p.exists():
        return None
    try:
        projects = json.loads(p.read_text(encoding="utf-8")).get("projects", {})
    except (json.JSONDecodeError, OSError):
        return None
    norm = lambda x: str(x).replace("\\", "/").rstrip("/").lower()
    # Trusting a parent folder (e.g. your home folder) also covers this one.
    targets = {norm(ROOT)} | {norm(x) for x in ROOT.parents}
    return any(bool(v.get("hasTrustDialogAccepted")) for k, v in projects.items() if norm(k) in targets)


def cmd_doctor(a, cfg):
    migrate(cfg)  # confirmed fact fixes and config updates (agentupdate runs doctor)
    ok = True

    def line(good, msg, fix=""):
        nonlocal ok
        ok &= bool(good)
        out(("  OK   " if good else "  FIX  ") + msg + ("" if good or not fix else f"\n         -> {fix}"))

    out("resume-agent checkup\n")
    line(sys.version_info >= (3, 11), f"Python {sys.version.split()[0]}", "Install Python 3.11+ (setup.ps1 does it)")
    for mod in ("httpx", "bs4", "pdfplumber"):
        try:
            __import__(mod)
            line(True, f"Python package {mod}")
        except ImportError:
            line(False, f"Python package {mod}", "python -m pip install --user -r requirements.txt")
    latex = shutil.which(cfg.latex_cmd)
    line(latex, f"LaTeX ({cfg.latex_cmd}): {latex or 'not found'}", "Install MiKTeX (setup.ps1 does it), then open a new PowerShell")
    claude = shutil.which("claude")
    line(claude, f"Claude Code: {claude or 'not found'}", "irm https://claude.ai/install.ps1 | iex")
    trusted = folder_trusted()
    line(trusted is not False, "Claude Code trusts this folder" if trusted else "Claude Code trust: unknown" if trusted is None
         else "Claude Code hasn't been opened in this folder yet", "Run `claude` in this folder once and accept the trust prompt")
    line(not os.environ.get("ANTHROPIC_API_KEY"), "No ANTHROPIC_API_KEY set (Claude Code uses your Pro plan)",
         "[Environment]::SetEnvironmentVariable('ANTHROPIC_API_KEY', $null, 'User')  then open a new PowerShell")
    for f in ["experience_bank.md", *BASE_FILES.values(), "application_answers.md", "company_rules.md",
              "cover_letter_template.tex"]:
        line((cfg.data_dir / f).exists(), f"data/{f}", "Restore it from the zip")
    store = Store(cfg)
    sh = Sheet(store)
    if sh.connected:
        try:
            sh._call({"action": "ping"}, timeout=20)
            line(True, f"Google Sheet connected: {sh.sheet_url}")
        except SheetError as e:
            line(False, f"Google Sheet: {e}", "Re-deploy the Apps Script web app and run sheet connect again")
    else:
        line(False, "Google Sheet not connected yet", "Run setup.ps1 again (it creates and connects the sheet), or HOW_TO_USE.md, 'The Google Sheet'")
    line(True, f"Job queue: {len(store.queue())} job(s); applied: {len(store.applied())}")
    from .localllm import LocalLLM, load as load_llm, needs_redetect
    llm_conf = load_llm(store)
    if llm_conf and llm_conf.get("enabled") and LocalLLM(store).available:
        fb = llm_conf.get("fallback_model")
        line(not needs_redetect(llm_conf), f"Local model (job screening, inbox sorting): {Path(llm_conf['model']).name}"
             + (f", fallback {Path(fb).name}" if fb else ""), "python -m resume_tools localllm detect")
    elif llm_conf:
        line(False, "Local model is set up but its files are missing", "python -m resume_tools localllm detect")
    else:
        out("  --   Local model not set up (optional; python -m resume_tools localllm detect)")
    if os.name == "nt":
        try:
            r = subprocess.run(["schtasks", "/Query", "/TN", "resume-agent nightly prep"], capture_output=True, text=True)
            out("  OK   Nightly resume prep scheduled" if r.returncode == 0 else
                "  --   Nightly resume prep not scheduled (optional; run setup.ps1 again)")
        except OSError:
            pass
    if latex:
        out("\nCompiling your three base resumes (the first MiKTeX run can take a few minutes)...")
        for base, f in BASE_FILES.items():
            work = cfg.jobs_dir / "base_check"
            tmp = work / f
            work.mkdir(parents=True, exist_ok=True)
            shutil.copy2(cfg.data_dir / f, tmp)
            rep = run_check(cfg, tmp)
            line(rep.ok, f"{base} base: pages={rep.pages} overfull={rep.overfull} errors={len(rep.errors)}",
                 rep.latex_error or "; ".join(rep.errors))
    show_selfcheck(cfg)
    out("\nAll set." if ok else "\nFix the FIX lines, then run this again.")
    sys.exit(0 if ok else 1)


POSITIVE = {"online assessment", "recruiter screen", "technical interview", "final round", "offer", "accepted"}


def outcome(r: dict, today: date) -> str:
    """positive, rejected, silent (21 days without an answer) or waiting."""
    st = (r.get("status") or "Applied").strip().lower()
    if st in POSITIVE:
        return "positive"
    if st == "rejected":
        return "rejected"
    try:
        age = (today - date.fromisoformat((r.get("date_applied") or "")[:10])).days
    except ValueError:
        age = 0
    return "silent" if age >= 21 or st == "no response" else "waiting"


def _lag_bucket(r: dict) -> str:
    try:
        d = int(r.get("lag_days") or "")
    except ValueError:
        return ""
    return "0-2 days" if d <= 2 else "3-7 days" if d <= 7 else "8-14 days" if d <= 14 else "15+ days"


def outcome_tables(rows: list[dict], today: date) -> list[tuple[str, list[tuple[str, list[str]]]]]:
    """(title, [(group, its outcomes)]) for each way of splitting the applications, the biggest group first."""
    keys = [("By resume base", lambda r: r.get("base", "").split(" (")[0]),
            ("By how the resume was made", lambda r: r.get("mode", "")),
            ("By source", lambda r: r.get("source", "")),
            ("By cover letter", lambda r: "yes" if (r.get("cover_letter") or "").lower() in (
                "yes", "uploaded", "pasted", "ready") else "no")]
    if any(r.get("lag_days") for r in rows):
        keys.append(("By days from posting to applying", _lag_bucket))
    out_ = []
    for title, key in keys:
        groups: dict[str, list] = {}
        for r in rows:
            groups.setdefault(key(r) or "(unknown)", []).append(outcome(r, today))
        out_.append((title, sorted(groups.items(), key=lambda kv: -len(kv[1]))))
    return out_


def cmd_stats(a, cfg):
    """Which kinds of applications get responses: by resume base, how the resume was made, source, cover letter."""
    store = Store(cfg)
    pulled = pull_sheet(store)  # bring in status changes made in the Sheet
    rows = store.applied()
    if not rows:
        out("No applications yet.")
        return
    out(f"{len(rows)} applications" + (f" ({pulled} new from the Sheet)" if pulled else "") +
        ". Positive = assessment, screen, interview, or offer. Positive % counts only decided applications "
        "(not those still under 21 days with no answer).")
    for title, groups in outcome_tables(rows, date.today()):
        out(f"\n{title}")
        out(f"  {'':24}{'apps':>5}{'positive':>10}{'rejected':>10}{'silent 21d+':>13}{'waiting':>9}{'positive %':>12}")
        for g, bs in groups:
            decided = len(bs) - bs.count("waiting")
            pct = f"{100 * bs.count('positive') / decided:.0f}%" if decided else "-"
            out(f"  {g[:24]:24}{len(bs):>5}{bs.count('positive'):>10}{bs.count('rejected'):>10}"
                f"{bs.count('silent'):>13}{bs.count('waiting'):>9}{pct:>12}")
    out("\nSmall numbers swing a lot: wait for about 10 decided applications per row before acting on a difference.")


def bank_view(text: str) -> str:
    """The bank without what tailoring never needs: interview stories and demographics (status notes stay)."""
    text = re.sub(r"\n\*\*Interview stories[^*]*\*\*.*?(?=\n\*\*[A-Z]|\n### |\n---|\n## |\Z)", "\n", text, flags=re.S)
    text = re.sub(r"\n## Demographics/Misc.*?(?=\n## |\Z)", "\n", text, flags=re.S)
    return re.sub(r"\n{3,}", "\n\n", text)


def cmd_bank(a, cfg):
    """Print the experience bank for tailoring (smaller than the full file; the file itself is unchanged)."""
    full = (cfg.data_dir / "experience_bank.md").read_text(encoding="utf-8")
    if a.outline:
        from .bankview import outline
        out(outline(full))
        return
    view = bank_view(full)
    out(view)
    out(f"\n(bank view: {len(view):,} of {len(full):,} characters; interview stories and demographics "
        "omitted. Read data/experience_bank.md only if you need one of those.)")


def cmd_usage(a, cfg):
    from .usage import report
    since = date.today() - timedelta(days=a.days)
    apps = sum(1 for r in Store(cfg).applied() if (r.get("date_applied") or "")[:10] >= since.isoformat())
    report(ROOT, a.days, apps, out=out)


def do_fast(cfg, store, job, archetype=None) -> dict:
    """Fast tier for the current job: archetype adapted on this PC, checked, published. No Claude."""
    if not added.known(job.company):
        sys.exit(added.need_company(job.url))
    from .fast import fast_tailor
    res = fast_tailor(cfg, job, run_check, archetype)
    job.base = res["family"]
    job.mode = f"fast:{res['archetype']}"
    job.mark("resume")
    job.save()
    if cfg.also_copy_to:
        dest = Path(os.path.expandvars(cfg.also_copy_to)).expanduser()
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(job.pdf, dest / job.pdf.name)
    store.log("resume_ready", id=job.id, company=job.company, pdf=str(job.pdf), tier="fast")
    return res


def cmd_fast(a, cfg):
    store = Store(cfg)
    job = store.current()
    if not job:
        sys.exit("No job in progress. Start one with: python -m resume_tools flow next")
    if not added.known(job.company):
        sys.exit(added.need_company(job.url))
    if not (job.folder / "posting.md").exists():
        sys.exit("No posting.md yet. Save the job description to " + str(job.folder / "posting.md"))
    if "posting" not in job.steps:
        job.mark("posting")
    res = do_fast(cfg, store, job, a.archetype)
    out(f"FAST RESUME READY: {job.pdf}\n  archetype {res['archetype']} ({res['label']}), {res['used']}\n"
        f"  shows {len(res['shown'])} posting terms; {len(res['missing'])} more you have but it doesn't show"
        + (f" ({', '.join(res['missing'][:8])})" if res["missing"] else "")
        + (f"\n  gaps: {', '.join(res['gaps'])}" if res["gaps"] else ""))


INTERVIEW_STAGES = {"recruiter screen", "technical interview", "final round", "offer"}


def pre_apply_skip(cfg, store, job, check_live: bool = True) -> str:
    """A reason not to spend anything on this job, or ''. No Claude: company rules (blocks, caps, rolling limits),
    an active interview loop at the same company, and whether the posting is still open."""
    pf = load_project(cfg)
    for note in store.rule_blocks(job.company, pf.rules):
        if note.startswith(("BLOCKED", "CAP REACHED", "LIMIT REACHED")):
            return f"company rule ({note})"
    if cfg.skip_while_interviewing:
        for a in store.prior_applications(job.company):
            if (a.get("status") or "").strip().lower() in INTERVIEW_STAGES and a.get("id") != job.id:
                return (f"you're already in {a.get('status')} with {job.company} ({a.get('role', '')}); "
                        "a second application there can wait (skip_while_interviewing)")
    if check_live and cfg.check_open:
        from .fetch import check_open
        state, why = check_open(job.url)
        if state == "closed":
            return f"the posting is closed ({why})"
    return ""


def custom_reason(cfg, store, job=None, row=None) -> str:
    """Why this job should get Claude tailoring automatically ('' = fast tier). No weekly limit."""
    company = (job.company if job else row.get("company", "")) or ""
    flags = ""
    jid = job.id if job else row.get("id")
    for r in store.queue():
        if r.get("id") == jid:
            flags = r.get("flags", "") or ""
    if "custom" in flags.lower():
        return "marked custom"
    key = company_key(company)
    if key and any(key == company_key(c) for c in (cfg.custom_companies + cfg.preferred_companies)):
        return "top-choice company"
    return ""


def gap_reason(cfg, store, res: dict) -> str:
    """Upgrade a fast resume to custom when it leaves out several of Ryan's skills that the posting asks for."""
    missing = res.get("missing") or []
    if len(missing) < cfg.custom_gap_min:
        return ""
    return f"the fast resume leaves out {len(missing)} of your skills this posting asks for ({', '.join(missing[:5])})"


def reopen_for_custom(store, job, why: str = ""):
    job.steps.pop("resume", None)
    job.mode = (job.mode or "") + "+custom"
    job.save()
    store.log("custom_tailored", id=job.id, company=job.company, why=why)


RENEW_A_NIGHT = 40  # resumes the night run makes again after the bases changed, about ten seconds each; the rest at their turn


def made_from(cfg, job) -> Path:
    """The resume file this one was built on: its archetype, or its base when that isn't recorded."""
    from .fast import BY_NAME
    m = re.match(r"fast:(\w+)", job.mode or "")
    name = BY_NAME[m.group(1)].path if m and m.group(1) in BY_NAME else BASE_FILES.get((job.base or "").split(" ")[0], BASE_FILES["SWE"])
    return cfg.data_dir / name


def outdated_resume(cfg, job) -> bool:
    """Was this prepared resume made before the last update of the resume it was built on? Then it can hold old facts."""
    if "resume" not in job.steps or "application" in job.steps:
        return False
    src, made = made_from(cfg, job), job.tex
    return (src.exists() and made.exists() and (job.folder / "posting.md").exists()
            and src.stat().st_mtime > made.stat().st_mtime)


def renew_resume(cfg, store, job) -> None:
    """Send an outdated resume back to the resume step. The old one stays in the folder; so does a letter with old numbers."""
    from .writer import claim_problems
    made = datetime.fromtimestamp(job.tex.stat().st_mtime)
    shutil.copy2(job.tex, job.folder / "resume_before_update.tex")
    letter = job.cover_pdf.with_suffix(".tex")
    if job.cover_pdf.exists() and letter.exists():
        text = re.sub(r"\\[a-zA-Z]+|[{}$]", " ", letter.read_text(encoding="utf-8").partition(r"\begin{document}")[2])
        post = (job.folder / "posting.md").read_text(encoding="utf-8", errors="replace")
        if claim_problems(text, load_project(cfg).corpus, post):
            job.cover_pdf.replace(job.folder / "cover_letter_before_update.pdf")
    job.steps.pop("resume", None)
    job.mode = ""
    job.save()
    store.log("resume_outdated", id=job.id, company=job.company, made=made.isoformat(timespec="seconds"))
    out(f"{job.company}: this resume is from {made:%b} {made.day}, and your resumes changed since. Making it again.")


def screen_job(cfg, job):
    """Deal-breaker scan of the saved posting (no Claude). Writes screen.md when anything is found."""
    from .screen import scan
    p = job.folder / "posting.md"
    if not p.exists():
        return None
    res = scan(p.read_text(encoding="utf-8", errors="replace"), job.role)
    f = job.folder / "screen.md"
    if res.hard or res.soft:
        write_atomic(f, "\n".join(f"- {l}" for l in res.lines()) + "\n")
    else:
        f.unlink(missing_ok=True)
    return res


def cmd_screen(a, cfg):
    store = Store(cfg)
    job = store.current()
    if a.job:
        job = store.find_job(a.job) or next((store.load_job(m.parent) for m in sorted(cfg.resumes_dir.glob("*/job.json"))
                                             if a.job.lower() in m.parent.name.lower()), None)
    if not job:
        sys.exit("No job in progress.")
    res = screen_job(cfg, job)
    if res is None:
        sys.exit("No posting.md for this job yet.")
    out("\n".join(res.lines()) or "No deal-breakers or warnings found.")


def facts_view(text: str) -> str:
    """The bank's facts and rules without bullet variants, keyword angles, interview stories, or demographics."""
    text = re.sub(r"\n\*\*(Bullet variants[^*]*|Keyword angles[^*]*|Interview stories[^*]*)\*\*.*?"
                  r"(?=\n\*\*[A-Z]|\n### |\n---|\n## |\Z)", "\n", text, flags=re.S)
    text = re.sub(r"\n## Demographics/Misc.*?(?=\n## |\Z)", "\n", text, flags=re.S)
    return re.sub(r"\n{3,}", "\n\n", text)


def cmd_packet(a, cfg):
    """Everything the recruiter reviewer needs, compactly: posting, resume text, keywords, bank facts."""
    store = Store(cfg)
    job = job_by_name(store, a.job) if a.job else store.current()
    if not job:
        sys.exit("No job in progress.")
    import pdfplumber
    post = (job.folder / "posting.md").read_text(encoding="utf-8", errors="replace") if (job.folder / "posting.md").exists() else ""
    text = ""
    if job.pdf.exists():
        with pdfplumber.open(str(job.pdf)) as pdf:
            text = "\n".join((pg.extract_text() or "") for pg in pdf.pages)
    kw = _keywords_file(job).read_text(encoding="utf-8") if _keywords_file(job).exists() else "[]"
    bank = facts_view((cfg.data_dir / "experience_bank.md").read_text(encoding="utf-8"))
    out(f"=== JOB: {job.company} | {job.role}\n\n=== POSTING\n{post[:12000]}\n\n=== RESUME (text as an ATS reads it)\n{text}"
        f"\n\n=== TARGET KEYWORDS\n{kw}\n\n=== WHAT IS TRUE ABOUT RYAN (experience bank: facts and rules)\n{bank}")


def cmd_wait(a, cfg):
    """Wait while Ryan reviews and submits. With --until-done, return as soon as he runs `done` (in any
    PowerShell window), so autopilot spends no usage while waiting."""
    secs = max(1, min(a.seconds, 540))
    if not a.until_done:
        time.sleep(min(secs, 110))
        out(f"waited {min(secs, 110)}s")
        return
    store = Store(cfg)
    job = store.current()
    if not job:
        out("SUBMITTED: no job in progress (already recorded). Start the next job: python -m resume_tools flow next")
        return
    start = time.time()
    while time.time() - start < secs:
        time.sleep(3)
        cur = Store(cfg).current()
        if not cur or cur.id != job.id:
            out(f"SUBMITTED: Ryan recorded {job.company} with done. Don't run done again; start the next job: "
                "python -m resume_tools flow next")
            return
    out(f"STILL WAITING after {secs}s: check the application tab once for a confirmation page (then run done), "
        f"otherwise run this wait again.")


def save_answer(cfg, question: str, answer: str) -> str:
    """Add (or replace) the line for this question in data/application_answers.md; returns the line."""
    p = cfg.data_dir / "application_answers.md"
    with locked(cfg.jobs_dir):
        text = p.read_text(encoding="utf-8")
        line = f"- {question.strip()}: {answer.strip()} (saved {date.today().isoformat()})"
        key = question.strip().lower()
        lines = [l for l in text.splitlines() if not l.lower().startswith(f"- {key}:")]
        write_atomic(p, "\n".join(lines).rstrip() + "\n" + line + "\n")
    return line


def cmd_answers(a, cfg):
    out(f"Saved: {save_answer(cfg, a.question, a.answer)}")


def cmd_formcheck(a, cfg):
    from . import formcheck
    results = formcheck.run(cfg, a.all)
    out("\n".join(formcheck.report(results, how_to=not a.answer)))
    if a.answer:
        n = formcheck.answer(results, input, lambda q, v: f"Saved: {save_answer(cfg, q, v)}", out)
        if n:
            out(f"\n{n} answer(s) saved to data/application_answers.md; every later form uses them.")


def cmd_apps(a, cfg):
    store = Store(cfg)
    pull_sheet(store)
    closed = {"Rejected", "Withdrawn", "Accepted"}
    rows = [r for r in store.applied() if a.all or r.get("status", "Applied") not in closed]
    for r in sorted(rows, key=lambda r: r.get("date_applied", "")):
        out(f"{r.get('date_applied', ''):10} | {r['company']} | {r['role']} | {r.get('status', 'Applied')}")


def cmd_localllm(a, cfg):
    from . import localllm as L
    store = Store(cfg)
    if a.action == "detect":
        out("Looking for llama-server and your models (up to 2 minutes)...")
        conf = L.detect(store)
        out(json.dumps(conf, indent=1))
        out(f"Local model ready: {Path(conf['model']).name}" + (f", fallback {Path(conf['fallback_model']).name}"
                                                                if conf.get("fallback_model") else "")
            if conf["enabled"] else
            "Not found. Set \"server\" and \"model\" in jobs/local_llm.json by hand (paths to llama-server.exe and a .gguf).")
    elif a.action == "use":
        conf = L.load(store) or {}
        if not a.model:
            out("Usage: python -m resume_tools localllm use <path to .gguf or file name>")
            sys.exit(1)
        p = Path(a.model).expanduser()
        if not p.is_file() and conf.get("model"):
            # A bare file name: look next to the current model (and one and two levels up).
            here = Path(conf["model"]).parent
            roots = [here, here.parent, here.parent.parent]
            hits = [h for root in roots if root.exists() for h in root.rglob(a.model)]
            p = hits[0] if hits else p
        if not p.is_file() or p.suffix.lower() != ".gguf":
            out(f"Not found: {a.model}. Give the full path to the .gguf file.")
            sys.exit(1)
        if not L.model_ok(p):
            missing = [x.name for x in L.model_parts(p) if not x.is_file()]
            out(f"{p.name} is part of a split model, and {', '.join(missing)} is missing next to it.")
            sys.exit(1)
        old = conf.get("model", "")
        conf["model"] = str(p.resolve())
        if conf.get("fallback_model") == conf["model"]:
            conf["fallback_model"] = old if old and L.model_ok(old) and not L.ram_hungry(old) else ""
        conf["enabled"] = bool(conf.get("server"))
        conf["config_version"] = L.CONFIG_VERSION
        conf.setdefault("detected", datetime.now().isoformat(timespec="seconds"))
        L.save(store, conf)
        fit_p = store.dir / "fit_cache.json"
        if fit_p.exists():  # scores from the old model: keep a copy, start fresh
            fit_p.replace(store.dir / "fit_cache.previous.json")
        out(f"Local model set to {p.name}. Test it with: python -m resume_tools localllm test")
    elif a.action == "status":
        conf = L.load(store)
        if not conf:
            out("Local model: disabled (not configured; run: python -m resume_tools localllm detect).")
            return
        llm = L.LocalLLM(store)
        out(f"Local model: {'enabled' if conf.get('enabled') and llm.available else 'disabled'}")
        for k, label in (("model", "model"), ("fallback_model", "fallback")):
            m = conf.get(k)
            if m:
                state = "ok" if L.model_ok(m) else "MISSING"
                out(f"  {label:9} {Path(m).name} ({L.model_bytes(m) / 1e9:.1f} GB, {state})")
        srv = conf.get("server") or "-"
        out(f"  server    {Path(srv).parent.name or srv} ({'ok' if Path(srv).is_file() else 'MISSING'})")
        free = L.avail_gb()
        if free is not None:
            out(f"  RAM       {free} GB available now (a large model needs {conf.get('min_free_gb', L.DEFAULT_MIN_FREE_GB)})")
        pick = llm.choose()
        out(f"  would use {Path(pick[0]).name if pick else 'nothing'}")
        if L.needs_redetect(conf):
            out("  Settings are out of date or point at missing files: run python -m resume_tools localllm detect")
    elif a.action == "test":
        L.repair(store, out)
        llm = L.LocalLLM(store, log=lambda m: out("  " + m))
        if not llm.available:
            sys.exit("Not configured or files missing (run: python -m resume_tools localllm detect).")
        sample = ("Software Engineer, New Grad (2027). San Francisco. Build backend services in Python and Go, "
                  "REST APIs, PostgreSQL, Kubernetes. BS in CS. 0-1 years of experience. No sponsorship needed.")
        try:
            with llm:
                out(f"Loaded {Path(llm.model).name}" + (f" in {llm.load_seconds} s" if llm.load_seconds else
                                                        " (already running)"))
                t0 = time.time()
                res = llm.screen(sample)
                out(f"Screening OK in {time.time() - t0:.1f}s: {json.dumps(res)}")
                t0 = time.time()
                em = L.classify_email(llm, "Acme Recruiting <jobs@acme.example>", "Your Acme application",
                                      "Thank you for applying. After careful review we have decided not to move "
                                      "forward with your application at this time.", ["Acme"])
                out(f"Email sorting OK in {time.time() - t0:.1f}s: {json.dumps(em)}")
        except RuntimeError as e:
            sys.exit(f"Local model couldn't start: {e}")
        bad = [] if res.get("years_required", 9) <= 1 and res.get("fit", 0) >= 6 else ["screening"]
        bad += [] if em.get("status") == "Rejected" else ["email sorting"]
        out("All good." if not bad else f"Loaded, but the answers look off for: {', '.join(bad)}.")


def overnight(cfg, line: str, reset: bool = False) -> None:
    """Append to jobs/overnight.md, which kitpilot shows once when you start."""
    p = cfg.jobs_dir / "overnight.md"
    with locked(cfg.jobs_dir):
        head = f"Night job, {datetime.now():%a %b %d %I:%M %p}:\n" if reset or not p.exists() else ""
        text = head + f"   - {line}\n"
        if reset:
            write_atomic(p, text)
        else:
            with open(p, "a", encoding="utf-8") as f:
                f.write(text)


def show_overnight(cfg) -> None:
    p = cfg.jobs_dir / "overnight.md"
    with locked(cfg.jobs_dir):
        if not p.exists():
            return
        text = p.read_text(encoding="utf-8").rstrip()
        replace_file(p, p.with_name("overnight_shown.md"))  # rename() fails on Windows once that file exists
    out(text)


def today_count(store) -> int:
    t = date.today().isoformat()
    return sum(1 for r in store.applied() if (r.get("date_applied") or "")[:10] == t)


def cmd_prep(a, cfg):
    _start_trace(cfg)
    hourly = a.count == 0  # asked for here: _prep fills a.count in from night_custom, which may be 0
    try:
        _prep(a, cfg)
    except Exception as e:  # noqa: BLE001
        import traceback
        trace("crashed:\n" + traceback.format_exc())
        raise
    finally:
        (Store(cfg).dir / "prep.json").unlink(missing_ok=True)  # never leave a job held by the night job
    _prep_forms(cfg)
    _prep_extras(cfg)
    if not hourly:  # the hourly pass skips it: checking every resume takes LaTeX a few minutes
        _selfcheck(cfg)


def _selfcheck(cfg) -> None:
    """The checks Ryan would do by hand after an update (selfcheck.py). Never stops the night job."""
    from . import selfcheck
    try:
        if any(p.get("dropped") for p in selfcheck.run(cfg)):
            push_queue(Store(cfg))
    except Exception as e:  # noqa: BLE001
        out(f"(Selfcheck skipped: {e})")


def show_selfcheck(cfg) -> None:
    from . import selfcheck
    for line in selfcheck.lines(cfg):
        out(line)


def cmd_selfcheck(a, cfg):
    """Check settings, rules, resumes, the job list, interview times and the userscript (no Claude)."""
    migrate(cfg, quiet=True)
    _selfcheck(cfg)
    show_selfcheck(cfg)


def _prep_forms(cfg) -> None:
    """Night job, after tailoring: which questions on the prepared jobs' forms can't be answered yet (no Claude)."""
    try:
        from . import formcheck
        results = formcheck.run(cfg)
        if not results:
            return
        out("Forms of the prepared jobs:")
        out("\n".join("   " + line for line in formcheck.report(results, how_to=False)))
        waiting = sum(bool(r["result"].get("open")) for r in results)
        if waiting:
            overnight(cfg, f"{waiting} prepared job(s) have form questions to answer (formcheck --answer)")
    except Exception as e:  # noqa: BLE001 - the check is a bonus; never stop the night job
        out(f"(Form check skipped: {e})")


def _alerts_and_priority(cfg, store) -> tuple[str, list]:
    """Night job, before pass 1 (no Claude): job-alert emails into the listings, then fresh top-choice postings to the
    front of the queue."""
    line, added = "", []
    try:
        from .alerts import pull
        n = pull(cfg, store, log=out)
        if n:
            line = f"Job-alert emails: {n} new posting link(s) added to the job sources"
            out("   " + line)
    except Exception as e:  # noqa: BLE001 - alerts are a bonus source; never stop the night job
        out(f"(Job alerts skipped: {e})")
    try:
        from .findjobs import fetch_listings
        from .priority import add_priority
        added = add_priority(cfg, Store(cfg), load_project(cfg).rules, fetch_listings(cfg, log=out), log=out)
        if added:
            push_queue(Store(cfg))
    except Exception as e:  # noqa: BLE001
        out(f"(Priority check skipped: {e})")
    return line, added


def _prep_extras(cfg) -> None:
    """Night job, after tailoring: interview briefs for new interview stages, and the writing-style refresh."""
    claude = shutil.which("claude")
    if not claude:
        return
    env = dict(os.environ)
    env.setdefault(*BURST)
    env.pop("ANTHROPIC_API_KEY", None)
    env.pop("RESUME_AGENT_POINTER", None)
    try:
        n = auto_interview_briefs(cfg, claude, env)
        if n:
            overnight(cfg, f"{n} interview prep guide(s) written (interviews --open <n>)")
    except Exception as e:  # noqa: BLE001
        out(f"(Interview briefs skipped: {e})")
    try:
        from .style import maybe_rebuild
        msg = maybe_rebuild(cfg, claude, env, cfg.style_rebuild_after)
        if msg:
            overnight(cfg, msg[0].upper() + msg[1:])
    except Exception as e:  # noqa: BLE001
        out(f"(Writing style skipped: {e})")


INTERRUPTED = "custom tailoring was interrupted by a usage limit"
# Night and hourly calls follow each other within seconds, so a cache kept five minutes is enough, and writing it costs 1.25
# times the input instead of 2 (https://code.claude.com/docs/en/prompt-caching). While Ryan applies, an hour stays right.
BURST = ("CLAUDE_CODE_PROMPT_CACHE_TTL", "5m")


def _prep(a, cfg):
    """Night job. Pass 1 (no Claude) for every queued job: read the posting, scan it for deal-breakers, build the
    fast resume. Pass 2 (Claude): custom-tailor up to --count of the jobs that need it, best first."""
    claude = shutil.which("claude")
    store = Store(cfg)
    env = {**os.environ, "RESUME_AGENT_POINTER": "prep"}
    env.pop("ANTHROPIC_API_KEY", None)  # always use the Pro plan login
    env.setdefault(*BURST)
    swept = ""
    if a.refill:
        trace("step: job-board sweep")
        swept = maybe_sweep(cfg, {k: v for k, v in env.items() if k != "RESUME_AGENT_POINTER"})
    alerts_line, prio = "", []
    if a.refill:
        trace("step: job-alert emails and top-choice postings")
        alerts_line, prio = _alerts_and_priority(cfg, store)
        store = Store(cfg)
    if a.refill:
        # Also when the list is long: a list full of so-so jobs used to keep better ones out.
        low = len(store.queue()) < cfg.queue_low
        out(f"Queue is low ({len(store.queue())}); refilling locally (no Claude usage)..." if low else
            "Looking for jobs that beat the ones at the front of your list (no Claude usage)...")
        out("   " + local_refill(cfg, {k: v for k, v in env.items() if k != "RESUME_AGENT_POINTER"}, better=not low))
        store = Store(cfg)

    def use_prep_pointer(fn, *args):
        os.environ["RESUME_AGENT_POINTER"] = "prep"
        try:
            return fn(*args)
        finally:
            os.environ["RESUME_AGENT_POINTER"] = "current"

    # ---- Pass 1: no Claude.
    trace("step: migrations and Google Sheet pull")
    migrate(cfg, quiet=True)
    pull_sheet(store)

    def ryans(jid: str) -> bool:
        """Is Ryan (or autopilot) on this job now? Asked again before every step that writes to it."""
        cur = Store(cfg).current()
        return bool(cur and cur.id == jid)

    def let_go() -> None:
        (Store(cfg).dir / "prep.json").unlink(missing_ok=True)

    def park(job) -> None:
        with locked(cfg.jobs_dir):
            if not ryans(job.id):
                job.status = "parked"
                job.save()

    ready, unreadable, skipped, renewed, needs, to_write = 0, 0, 0, 0, [], []
    merge_doubles(cfg)
    for r in Store(cfg).queue():
        store = Store(cfg)
        if ryans(r["id"]) or store.is_applied(r["id"], r.get("url", "")):
            continue
        j = store.find_job(r["id"])
        if j and "resume" in j.steps:
            # Prepared earlier: it may have closed or hit a company limit since.
            why = "" if "application" in j.steps else pre_apply_skip(cfg, Store(cfg), j)
            if why:
                with locked(cfg.jobs_dir):
                    j = Store(cfg).find_job(r["id"])
                    if (not j or ryans(j.id) or j.status in ("applied", "skipped") or "application" in j.steps
                            or not any(x["id"] == j.id for x in Store(cfg).queue())):
                        continue
                    j.status = "in_progress"
                    j.save()
                    use_prep_pointer(Store(cfg).set_current, j)
                out(f"Skipped {j.company} | {j.role}: {why}")
                _cli("skip", "--reason", f"auto: {why}", env=env)
                skipped += 1
                let_go()
                continue
            old = renewed < RENEW_A_NIGHT and outdated_resume(cfg, j)
            if old:
                with locked(cfg.jobs_dir):
                    j = Store(cfg).find_job(r["id"])
                    if not j or ryans(j.id) or j.status in ("applied", "skipped") or not outdated_resume(cfg, j):
                        continue
                    renew_resume(cfg, Store(cfg), j)
                renewed += 1  # and on to pass 1, like a new job
            elif j.retailor:
                needs.append((r["id"], INTERRUPTED))
            elif "+custom" not in (j.mode or "") and (a.all or custom_reason(cfg, store, row=r)):
                needs.append((r["id"], "custom-tier job with only a fast resume"))
            else:
                to_write.append(r["id"])
            if not old:
                continue
        let_go()
        trace(f"pass 1: {r.get('company')} | {r.get('role')} ({r.get('url', '')[:120]})")
        with locked(cfg.jobs_dir):  # `flow next` picks under the same lock
            if ryans(r["id"]) or not any(x["id"] == r["id"] for x in Store(cfg).queue()):
                continue  # he opened, skipped or removed it since the list was read
            job = use_prep_pointer(open_job, Store(cfg), r)
        use_prep_pointer(added.name_job, cfg, Store(cfg), job)
        why = pre_apply_skip(cfg, Store(cfg), job)
        if ryans(job.id):
            let_go()
            continue
        if why:
            out(f"Skipped {job.company} | {job.role}: {why}")
            _cli("skip", "--reason", f"auto: {why}", env=env)
            skipped += 1
            continue
        if not (job.folder / "posting.md").exists():
            fetch_into(job)
        if ryans(job.id):
            let_go()
            continue
        if not (job.folder / "posting.md").exists():
            park(job)
            unreadable += 1
            continue  # you'll paste it at apply time
        if "posting" not in job.steps:
            job.mark("posting")
        job.save()
        if not added.known(job.company):
            out(added.need_company(job.url))
            park(job)
            unreadable += 1
            continue
        scr = screen_job(cfg, job)
        if scr and scr.hard and cfg.auto_skip_dealbreakers:
            out(f"Skipped {job.company} | {job.role}: {scr.hard[0][0]} (\"{scr.hard[0][1][:100]}\")")
            _cli("skip", "--reason", f"auto-screen: {scr.hard[0][0]}", env=env)
            skipped += 1
            continue
        if ryans(job.id):
            let_go()
            continue
        merge_doubles(cfg, own=job.id)  # now that its posting is read: a second row gets no resume of its own
        if not any(x["id"] == job.id for x in Store(cfg).queue()):
            park(job)
            let_go()
            continue
        try:
            res = use_prep_pointer(do_fast, cfg, Store(cfg), job)
        except Exception as e:  # noqa: BLE001
            out(f"{job.company}: fast tier failed ({e}); it'll be tailored at apply time.")
            res = {}
        job = Store(cfg).find_job(r["id"]) or job
        if job.retailor:
            reason = INTERRUPTED
        else:
            reason = "every job (--all)" if a.all else (custom_reason(cfg, Store(cfg), row=r)
                                                        or (gap_reason(cfg, store, res) if res else ""))
        with locked(cfg.jobs_dir):
            job = Store(cfg).find_job(r["id"]) or job
            if ryans(job.id) or job.status != "in_progress":  # he has it, or has already dealt with it
                let_go()
                continue
            if reason:
                needs.append((job.id, reason))
                job.steps.pop("resume", None)  # not ready until Claude tailors it (here or at apply time)
            park(job)
        ready += 0 if reason else 1
        if not reason:
            to_write.append(job.id)
    let_go()
    overnight(cfg, f"{ready} fast resume(s) built, {skipped} job(s) skipped (deal-breakers, closed, limits), "
              f"{unreadable} posting(s) to paste", reset=True)
    if swept:
        overnight(cfg, "Job boards: " + swept[0].lower() + swept[1:])
    if alerts_line:
        overnight(cfg, alerts_line)
    if prio:
        overnight(cfg, f"{len(prio)} new top-choice posting(s) moved to the front: "
                  + ", ".join(f"{r['company']} | {r['role']}" for r in prio[:5]))
    if renewed:
        overnight(cfg, f"{renewed} prepared resume(s) were older than your last resume update and were made again")
    out(f"Pass 1 (no Claude): {ready} fast resume(s) ready, {len(needs)} need custom tailoring, "
        f"{skipped} skipped (deal-breakers, closed postings, company limits), {unreadable} posting(s) to paste at apply time.")

    listed = {r["id"] for r in Store(cfg).queue()}  # a job that turned out to be a second row has left
    needs = [(jid, reason) for jid, reason in needs if jid in listed]
    to_write = [jid for jid in to_write if jid in listed]

    # Claude works only for the jobs he would reach next. Without this, 40 of the first 44 custom resumes were made for
    # jobs that never came up. A number he gives himself (`prepjobs 15`) counts for the whole list.
    if cfg.night_ahead and a.count is None and not a.all:
        front = {r["id"] for r in Store(cfg).queue()[: cfg.night_ahead]}
        behind = [jid for jid, _ in needs if jid not in front]
        needs = [(jid, reason) for jid, reason in needs if jid in front]
        to_write = [jid for jid in to_write if jid in front]
        if behind:
            out(f"{len(behind)} job(s) further down the list get their custom resume when they come up "
                f"(night_ahead = {cfg.night_ahead}).")

    # ---- Written answers + cover letters for ready jobs (one short Claude call each, only when the form needs them).
    if claude and not a.no_write:
        for jid in to_write:
            if ryans(jid):
                continue
            j = Store(cfg).find_job(jid)
            trace(f"answers/cover letter: {j.company if j else jid}")
            if not j:
                continue
            try:
                written = write_for_job(cfg, claude, j, env, model="sonnet")
            except Exception as e:  # noqa: BLE001 - one bad job never stops the night run
                out(f"{j.company}: written answers failed ({type(e).__name__}: {' '.join(str(e).split())}).")
                continue
            if written.get("status") == "limit":
                out("Stopping: Claude Code reports a usage limit. Custom tailoring happens at apply time or next prep.")
                overnight(cfg, "Stopped at a Claude usage limit while writing answers; no custom resumes tailored")
                return

    # ---- Pass 2: Claude, best-ranked first.
    a.count = cfg.night_custom if a.count is None else a.count
    if not needs or a.count <= 0:
        return
    if not claude:
        out("Claude Code isn't on PATH: custom tailoring will happen at apply time.")
        return
    prepared, stopped = 0, False
    for jid, reason in needs[: a.count]:
        with locked(cfg.jobs_dir):
            job = Store(cfg).find_job(jid)
            if not job or ryans(jid) or job.status in ("applied", "skipped"):
                continue
            before = (dict(job.steps), job.mode)
            why = job.retailor or ("gap" if reason.startswith("the fast resume") else "prep")
            job.status = "in_progress"
            job.save()
            use_prep_pointer(Store(cfg).set_current, job)
        out(f"[{prepared + 1}/{min(a.count, len(needs))}] {job.company} | {job.role}: {reason}")
        try:
            status = run_custom(cfg, claude, job, env, why, a.model, None, False, True)
        except Exception as e:  # noqa: BLE001 - the rebuild failed too; one bad job never stops the night run
            out(f"{job.company}: custom tailoring failed ({type(e).__name__}: {' '.join(str(e).split())}).")
            with locked(cfg.jobs_dir):
                j = Store(cfg).find_job(job.id)
                if j and j.status == "in_progress":
                    park(j)  # its steps stay as they are now: the PDF may be the draft's
                let_go()
            Store(cfg).log("prep_failed", id=job.id, company=job.company)
            continue
        ok = status == "ok"
        with locked(cfg.jobs_dir):
            j = Store(cfg).find_job(job.id)
            if j and not ryans(job.id):
                if status == "limit":  # not an attempt: the job goes back exactly as it was
                    j.steps, j.mode = before
                    j.save()
                if j.status == "in_progress":
                    park(j)  # ready for autopilot, which continues at the application step
            let_go()
        if status == "limit":
            stopped = True
            out("Stopping: Claude Code reports a usage limit. The rest get custom tailoring at apply time or next prep.")
            break
        Store(cfg).log("prepped" if ok else "prep_failed", id=job.id, company=job.company)
        prepared += ok
        if ok and cfg.auto_referral and why != "gap" and \
                not (job.folder / "referral.md").exists():
            try:
                from .coach import referral
                write_atomic(job.folder / "referral.md", referral(cfg, claude, job, env, "sonnet") + "\n")
                out("   Referral and recruiter messages drafted (referral.md).")
            except RuntimeError as e:
                stopped = True
                out(f"Stopping: {e}")
                break
    if stopped:
        out(f"Pass 2 (Claude): {prepared} custom resume(s) ready before the usage limit.")
        overnight(cfg, f"{prepared} custom resume(s) tailored, then stopped at a Claude usage limit")
        return
    out(f"Pass 2 (Claude): {prepared} custom resume(s) ready. "
        f"{max(0, len(needs) - a.count)} more will be custom-tailored when autopilot reaches them.")
    overnight(cfg, f"{prepared} custom resume(s) tailored"
              + (f"; {max(0, len(needs) - a.count)} more custom ones happen as you reach them" if len(needs) > a.count else ""))


LEAN_SETTINGS = ROOT / ".claude" / "runner-settings.json"  # hides synced claude.ai skills/plugins in agent sessions
HEADLESS_TOOLS = ("Bash(python -m resume_tools *),Bash(py -m resume_tools *),PowerShell(python -m resume_tools *),"
                  "Read,Grep,Glob,Edit,Write,WebFetch,Agent")


def headless(claude: str, prompt: str, model: str | None = None, timeout_min: int = 40, env: dict | None = None,
             effort: str | None = None, progress=None) -> str:
    """Run one unattended Claude Code turn (Pro plan login, no browser, no extra MCP servers) and return its text.
    progress: optional function returning a short status string; changes are printed while Claude works."""
    env = dict(env or os.environ)
    env.pop("ANTHROPIC_API_KEY", None)
    cmd = [claude, "-p", prompt, "--permission-mode", "acceptEdits", "--output-format", "json",
           "--allowedTools", HEADLESS_TOOLS, "--strict-mcp-config", "--settings", str(LEAN_SETTINGS)]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", env=env)
    start, last, last_tick = time.time(), None, time.time()
    stdout = stderr = ""
    while True:
        try:
            stdout, stderr = proc.communicate(timeout=5)
            break
        except subprocess.TimeoutExpired:
            elapsed = time.time() - start
            if elapsed > timeout_min * 60:
                _kill_tree(proc)
                return "timed out"
            if progress:
                try:
                    status = progress()
                except Exception:
                    status = None
                if status and status != last:
                    out(f"   [{int(elapsed // 60)}:{int(elapsed % 60):02d}] {status}")
                    last, last_tick = status, time.time()
                elif time.time() - last_tick > 120:
                    out(f"   [{int(elapsed // 60)}:{int(elapsed % 60):02d}] still working...")
                    last_tick = time.time()
    try:
        return (json.loads(stdout).get("result") or "").strip()
    except (json.JSONDecodeError, AttributeError):
        return (stdout or stderr or "")[-500:].strip()


def job_progress(cfg: Config, job_id_: str):
    """Status of a job's tailoring, read from its folder (used for progress lines)."""
    def status() -> str | None:
        j = Store(cfg).find_job(job_id_)
        if not j:
            return None
        f = j.folder
        if "resume" in j.steps:
            return "resume published" + (" + cover letter" if j.cover_pdf.exists() else "")
        if (f / "notes.md").exists():
            return "notes written, running final checks"
        if (f / "build").exists():
            return "resume drafted, compiling and checking"
        if j.tex.exists():
            return "tailoring the resume"
        if (f / "posting.md").exists():
            return "posting read"
        return "reading the posting"
    return status


class _Console:
    """Save and restore the Windows console mode around an interactive child (Claude Code's TUI changes it)."""
    def __init__(self):
        self.modes = {}
        if os.name == "nt":
            import ctypes
            self.k = ctypes.windll.kernel32
            for h in (-10, -11):
                handle, mode = self.k.GetStdHandle(h), ctypes.c_uint()
                if self.k.GetConsoleMode(handle, ctypes.byref(mode)):
                    self.modes[handle] = mode.value

    def restore(self):
        for handle, mode in self.modes.items():
            self.k.SetConsoleMode(handle, mode)
        # show cursor, reset colors, turn off bracketed paste / focus events / kitty keyboard mode
        if sys.stdout.isatty():
            sys.stdout.write("\x1b[0m\x1b[?25h\x1b[?2004l\x1b[?1004l\x1b[<u")
        sys.stdout.write("\n")
        sys.stdout.flush()


def _kill_tree(proc):
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        proc.terminate()


def _open(target) -> None:
    """Open a URL, file, or folder with the default app (Edge for links once it's the default browser)."""
    if os.environ.get("RESUME_AGENT_NO_OPEN"):  # the Apply board shows the result itself
        return
    try:
        if os.name == "nt":
            os.startfile(str(target))
        elif shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def _clipboard_get() -> str:
    cmds = ([["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"]] if os.name == "nt" else
            [["xclip", "-o", "-selection", "clipboard"], ["pbpaste"]])
    for c in cmds:
        if shutil.which(c[0]):
            r = subprocess.run(c, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r.returncode == 0:
                return r.stdout
    return ""


def _clipboard_set(text: str) -> bool:
    c = ["clip"] if os.name == "nt" else (["xclip", "-selection", "clipboard"] if shutil.which("xclip") else None)
    if not c or not shutil.which(c[0]):
        return False
    subprocess.run(c, input=text, text=True)
    return True


def _cli(*args, env=None) -> str:
    r = subprocess.run([sys.executable, "-m", "resume_tools", *args], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env)
    return (r.stdout + r.stderr).strip()


def cmd_sweep(a, cfg):
    """Look for new-grad roles straight on company job boards and career sites (no Claude)."""
    from .findjobs import fetch_listings
    from .sweep import run
    out("Sweeping company job boards and career sites (no Claude; a few minutes)...")
    try:
        listings = fetch_listings(cfg, log=out, include_sweeps=False)
    except Exception as e:  # noqa: BLE001
        out(f"(Couldn't read the job lists for board discovery: {e})")
        listings = []
    only = [x.strip() for x in a.only.split(",")] if a.only else None
    r = run(cfg.jobs_dir, listings, only, a.days, a.minutes or cfg.sweep_minutes, log=out)
    out(f"Found {sum(r['new'].values())} new matching posting(s) ({', '.join(f'{k} {v}' for k, v in r['new'].items())}); "
        f"{r['total']} kept from the last 30 days.")
    if a.add:
        need = a.add if a.add > 0 else max(cfg.queue_target - len(Store(cfg).queue()), 0)
        if need:
            out(_cli("findjobs", "--auto", str(need)).strip().splitlines()[-1])
    else:
        out("They're now part of every refill. Add the best now: python -m resume_tools findjobs --auto 10")


def maybe_sweep(cfg, env=None, hours: float = 20) -> str:
    """Run the sweep if the last one is older than `hours` (the night job calls this)."""
    import json as _json
    if not cfg.use_sweeps:
        return ""
    try:
        st = _json.loads((cfg.jobs_dir / "sweep_state.json").read_text(encoding="utf-8"))
        last = max(datetime.fromisoformat(v) for v in st.values())
        if (datetime.now(last.tzinfo) - last).total_seconds() < hours * 3600:
            return ""
    except (OSError, ValueError, TypeError):
        pass
    text = _cli("sweep", env=env).strip()
    out(text[-600:])
    found = [l for l in text.splitlines() if l.startswith("Found ")]
    return found[-1] if found else ""


BETTER_PER_NIGHT = 10


def local_refill(cfg, env=None, better: bool = False) -> str:
    """Refill the job list with no Claude usage: listings + scoring (+ local model screening when set up).

    better: the list is long enough, so add only jobs that would stand among its first queue_target.
    """
    from .localllm import load as load_llm
    conf = load_llm(Store(cfg))
    screen = ["--screen", "25"] if conf and (conf.get("enabled") or conf.get("model")) else []  # findjobs repairs stale settings
    _cli("findjobs", "--show", "0", *screen, env=env)
    if better:
        return _cli("findjobs", "--better", str(BETTER_PER_NIGHT), env=env).splitlines()[-1]
    need = max(cfg.queue_target - len(Store(cfg).queue()), 0)
    return _cli("findjobs", "--auto", str(need), env=env).splitlines()[-1] if need else "Queue already full."


_LINES: "queue.Queue[str | None]" = queue.Queue()
_reader = None


def _start_reader():
    """One background thread reads the keyboard, so kitpilot can wait for a key OR a submission on the page."""
    global _reader
    if _reader:
        return

    def read():
        while True:
            try:
                _LINES.put(input())
            except (EOFError, KeyboardInterrupt):
                _LINES.put(None)
                return
    _reader = threading.Thread(target=read, daemon=True)
    _reader.start()


def _ask(prompt: str) -> str:
    print(prompt, end="", flush=True)
    _start_reader()
    try:
        line = _LINES.get()
    except KeyboardInterrupt:
        return "q"
    return "q" if line is None else line.strip().lower()


def _drop_waiting_keys() -> None:
    ended = False
    while not _LINES.empty():
        ended = _LINES.get_nowait() is None or ended
    if ended:  # end of input: keep it, or the next prompt waits forever
        _LINES.put(None)


def _ask_or_submitted(prompt: str, job) -> str:
    """A key from the keyboard, or "" when the autofill userscript reports this job's form was submitted."""
    from .autofill import EVENTS, STATE, _ids
    print(prompt, end="", flush=True)
    _start_reader()
    while True:
        try:
            line = _LINES.get(timeout=0.3)
            return "q" if line is None else line.strip().lower()
        except queue.Empty:
            pass
        except KeyboardInterrupt:
            return "q"
        try:
            ev = EVENTS.get_nowait()
        except queue.Empty:
            continue
        if ev.get("type") == "submitted":
            ids = _ids(ev.get("url"))
            if ids & _ids(job.url) or (not ids and job.id in STATE.filled):
                print("\n   The page confirmed your submission.")
                return ""
            print("\n   A page reported a submission that can't be matched to this job, so nothing was recorded.\n"
                  "   If you did submit this one, press Enter.\n" + prompt, end="", flush=True)
        if ev.get("type") == "filled":
            need = ev.get("missing") or 0
            print(f"\n   Form filled{f'; {need} field(s) need you (outlined in yellow)' if need else ''}. "
                  "Review it and click Submit.\n" + prompt, end="", flush=True)


def paste_posting(cfg, job, env=None) -> bool | None:
    """Ryan copies the posting text from the browser instead of a browser session reading it (no usage)."""
    from . import autofill
    from .handshake import job_id as hs_id, posting_for
    if hs_id(job.url) and autofill._server is not None:
        # Handshake: the userscript reads the description from the page as it opens; no copying needed.
        out("   Opening the Handshake posting; the userscript reads the description from the page...")
        _open(job.url)
        for _ in range(30):
            time.sleep(1)
            text = posting_for(cfg, job.url)
            if text:
                write_atomic(job.folder / "posting.md", text)
                _cli("flow", "posting", env=env)
                out(f"   Saved the posting from Handshake ({len(text):,} characters).")
                return True
        out("   The userscript didn't send it (is Tampermonkey on, with userscript 1.3+?). Copy it instead:")
    out(f"   The posting couldn't be read automatically. Opening it in your browser: select the job description\n"
        f"   (Ctrl+A works on most pages), copy it (Ctrl+C), then press Enter here.  s = skip this job   q = stop")
    _open(job.url)
    for _ in range(3):
        ans = _ask("   > ")
        if ans == "q":
            return None
        if ans == "s":
            _cli("skip", "--reason", "posting unreadable", env=env)
            return False
        text = _clipboard_get().strip()
        if len(text) >= 300:
            write_atomic(job.folder / "posting.md", f"Source: {job.url}\n\n{text}\n")
            _cli("flow", "posting", env=env)
            out(f"   Saved the posting ({len(text):,} characters).")
            return True
        out("   The clipboard doesn't hold the posting yet. Copy the job description and press Enter (s = skip, q = stop).")
    return None


STOP = set("a an the and or of to in for on at by with your you are is do does did will be this that what which "
           "please if any have has from as we our us it its can how".split())
SYNONYMS = {"visa": "sponsorship", "sponsor": "sponsorship", "sponsored": "sponsorship", "legally": "authorized",
            "authorization": "authorized", "eligible": "authorized", "relocation": "relocate", "pronoun": "pronouns",
            "hispanic": "latino", "ethnicity": "race", "veteran": "veteran", "disabled": "disability",
            "graduation": "graduate", "graduating": "graduate", "linkedin": "linkedin", "github": "github",
            "earliest": "start", "available": "start", "availability": "start", "salary": "compensation",
            "pay": "compensation", "hear": "heard", "referred": "referral"}


def _words(t: str) -> set[str]:
    w = re.findall(r"[a-z]+", t.lower())
    return {SYNONYMS.get(x, x.rstrip("s") if len(x) > 4 else x) for x in w if x not in STOP and len(x) > 1}


def app_email(cfg) -> str:
    """The application email, from data/application_answers.md (never hard-coded in the repo)."""
    for k, v in saved_answers(cfg):
        if "email" in k.lower():
            m = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", v)
            if m:
                return m.group(0)
    return "your application email"


def saved_answers(cfg) -> list[tuple[str, str]]:
    p = cfg.data_dir / "application_answers.md"
    if not p.exists():
        return []
    out_ = []
    for line in p.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^- ([^:]{3,160}):\s*(.+)$", line.strip())
        if m:
            out_.append((m.group(1).strip(), re.sub(r"\s*\(saved \d{4}-\d\d-\d\d\)$", "", m.group(2).strip())))
    return out_


def match_answer(question: str, answers: list[tuple[str, str]]) -> str:
    """Best saved answer for a form question by word overlap (no Claude). '' when nothing is close."""
    from .autofill import SHORT_REF, long_saved
    q = _words(re.sub(r"\((short text|long text|choose one|choose many|file).*$", "", question))
    long = long_saved(question, answers)
    if long:
        return long
    best, score = "", 0.0
    for k, v in ((k, v) for k, v in answers if not SHORT_REF.search(k)):
        kw = _words(k)
        if not kw or not q:
            continue
        sc = len(q & kw) / min(len(q), len(kw)) + 0.01 * len(q & kw)
        if sc > score:
            best, score = v, sc
    return best if score >= 0.5 else ""


def write_for_job(cfg, claude, job, env, questions=None, cover=None, model="sonnet") -> dict:
    """Written answers + cover letter for this job in one small Claude call (resume_tools/writer.py).
    questions=None: the form's essay questions (when the job board publishes them) not drafted yet.
    cover=None: only when the form has a cover letter field (or the posting asks for one) and none exists yet."""
    from .writer import drafted, essay_questions, save_answers, wants_cover, write
    if questions is None:
        qs = job.folder / "form_questions.md"
        questions = essay_questions(qs.read_text(encoding="utf-8") if qs.exists() else "", drafted(job))
    if cover is None:
        cover = wants_cover(job.folder) and not job.cover_pdf.exists()
    if not questions and not cover:
        return {"status": "nothing"}
    out(f"Writing {len(questions)} answer(s){' + a cover letter' if cover else ''} with Claude ({model}, one short call)...")
    res = write(cfg, claude, job, questions, cover, env, model=model, log=out)
    if res.get("policy"):
        out("   Not written: the posting asks for answers without AI (or plants words to catch AI-written ones). "
            "Write the free-text answers and any cover letter yourself for this one.")
        return {"status": "policy", **res}
    if res["limit"]:
        out(f"   Claude usage limit reached: write these yourself (the kit lists them).\n   {res['problems'][0]}")
        return {"status": "limit", **res}
    failed = res.get("failed") or {}  # never saved, so never typed into a form
    res["answers"] = [(q, "" if q in failed else a) for q, a in res["answers"]]
    save_answers(job, res["answers"])
    if cover and res["cover"]:
        bad = [p for p in res["problems"] if p.startswith("cover letter: ")]
        rep = None if bad else publish_cover(cfg, job, res["cover"])
        if rep and rep.ok:
            out(f"   Cover letter ready: {job.cover_pdf}")
        else:
            write_atomic(job.folder / "cover_letter_draft.txt", res["cover"] + "\n")
            res["cover_failed"] = "; ".join(bad or rep.errors)
            out(f"   Cover letter didn't pass its checks; draft saved to cover_letter_draft.txt:\n   "
                + res["cover_failed"][:300])
    for q, why in failed.items():
        out(f"   Not saved, write this one yourself ({why[:200]}): {q[:100]}")
    return {"status": "ok", **res}


def cmd_write(a, cfg):
    """Write answers to questions (from the form, the clipboard, or --question) and/or a cover letter."""
    claude = shutil.which("claude")
    if not claude:
        sys.exit("Claude Code isn't on PATH.")
    store = Store(cfg)
    job = store.current()
    if not job:
        sys.exit("No job in progress.")
    if not added.known(job.company):
        sys.exit(added.need_company(job.url))
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)
    questions = None
    if a.clipboard:
        text = _clipboard_get().strip()
        if not text:
            sys.exit("The clipboard is empty: copy the question from the form first.")
        questions = [q.strip()[:1500] for q in re.split(r"\n\s*\n", text) if q.strip()] or [text[:1500]]
    elif a.question:
        questions = a.question
    res = write_for_job(cfg, claude, job, env, questions, True if a.cover else (False if questions else None), a.model)
    pairs = [(q, ans) for q, ans in res.get("answers", []) if ans]
    for q, ans in pairs:
        out(f"\n--- {q[:120]}\n{ans}")
    if pairs and _clipboard_set("\n\n".join(ans for _, ans in pairs)):
        out("\n(Answer copied to your clipboard: paste it into the form.)")
    if res.get("status") == "nothing":
        out("Nothing to write: no essay questions known for this form and no cover letter field. "
            "Copy a question from the form and run: python -m resume_tools write --clipboard")


def write_kit(cfg, job, copied: bool = True) -> Path:
    """One page with everything Ryan needs to fill the form himself: files, saved answers, drafted answers."""
    notes = job.folder / "notes.md"
    drafts = ""
    if notes.exists():
        m = re.search(r"^## Draft form answers\s*$(.*?)(?=^## |\Z)", notes.read_text(encoding="utf-8"), re.M | re.S)
        drafts = m.group(1).strip() if m else ""
        tp = re.search(r"^## Talking points\s*$(.*?)(?=^## |\Z)", notes.read_text(encoding="utf-8"), re.M | re.S)
    lines = [f"# Apply: {job.company} | {job.role}", "", f"Link: {job.url}", ""]
    from .screen import pay_range
    post = job.folder / "posting.md"
    pay = pay_range(post.read_text(encoding="utf-8", errors="replace")) if post.exists() else ""
    if pay:
        lines += [f"Posted pay: {pay} (if the form asks for expected salary, an answer inside this range is safe)", ""]
    scr = job.folder / "screen.md"
    if scr.exists():
        lines += ["## Check before applying (from a scan of the posting)", scr.read_text(encoding="utf-8").strip(), ""]
    lines += ["## Upload",
             f"- Resume: {job.pdf}" + ("  (this path is on your clipboard: paste it into the file dialog)" if copied else "")]
    if job.cover_pdf.exists():
        lines.append(f"- Cover letter: {job.cover_pdf}")
    from . import formcheck
    waiting = formcheck.note(cfg, job)
    if waiting:
        lines += ["", f"## {waiting[0].upper() + waiting[1:]} (no saved answer covers them)"]
        lines += [f"- {i['q']}" for i in formcheck.current(cfg, job)["open"]]
        lines += ["", "Save an answer for every later form: python -m resume_tools formcheck --answer"]
    qs = job.folder / "form_questions.md"
    if qs.exists():
        answers = saved_answers(cfg)
        ql = []
        for l in qs.read_text(encoding="utf-8").strip().splitlines():
            ql.append(l)
            a_ = match_answer(l, answers) if l.startswith("- ") else ""
            if a_:
                ql.append(f"  -> saved answer: {a_}")
        lines += ["", "## The form's questions (from the job board; saved answers matched on this PC)", "\n".join(ql)]
    lines += ["", "## Drafted answers (paste as written)", drafts or "- none drafted: use the saved answers below"]
    if notes.exists() and tp:
        lines += ["", "## Talking points (for 'why you' style questions)", tp.group(1).strip()]
    lines += ["", "## Saved answers", f"Everything else (contact, education, work authorization, demographics, "
              f"salary...) is in {cfg.data_dir / 'application_answers.md'}. Edge autofill and MyGreenhouse cover most of it.",
              "", "New question you answered? Save it so the agent knows it next time:",
              '  python -m resume_tools answers add "<question>" "<answer>"']
    kit = job.folder / "APPLY_KIT.md"
    write_atomic(kit, "\n".join(lines) + "\n")
    return kit


def run_form_session(cfg, a, claude, job, env, quick) -> tuple[bool, str]:
    """Interactive Claude session that fills the form in the browser; closed when the job is recorded/skipped."""
    import signal
    import threading
    model = a.form_model
    prompt = "/nextjob autopilot runner" + (" quick" if quick else "")
    cmd = [claude, "--chrome", "--settings", str(LEAN_SETTINGS), prompt, "--model", model]
    if a.form_effort:
        cmd += ["--effort", a.form_effort]
    out(f"Opening Claude ({model}) to fill the form. After you click Submit, type `done` in another PowerShell "
        "window (or tell Claude). Type /exit in Claude to stop autopilot.")
    console = _Console()
    old = signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C belongs to Claude while it runs
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env)
    moved = threading.Event()

    def watch(job_id=job.id):
        while proc.poll() is None:
            time.sleep(2)
            cur = Store(cfg).current()
            if not cur or cur.id != job_id:
                moved.set()
                time.sleep(4)  # let Claude finish printing its last line
                _kill_tree(proc)
                return
    threading.Thread(target=watch, daemon=True).start()
    proc.wait()
    signal.signal(signal.SIGINT, old)
    console.restore()
    hist = [h for h in Store(cfg).history() if h.get("id") == job.id]
    return moved.is_set(), (hist[-1].get("event") if hist else "")


def run_kit(cfg, job, env, claude=None, writer_model="sonnet") -> str:
    """Kit mode: open the form, the kit, and the folder; Ryan fills and submits. Claude only writes the essay answers
    and cover letter (one short call, when the form needs them); no browser session."""
    from . import contacts as C
    qrow = next((r for r in Store(cfg).queue() if r["id"] == job.id), {})
    if qrow.get("reason"):
        out(f"   Why this one: {qrow['reason']}")
    from .handshake import alumni_at
    alums = alumni_at(cfg, job.company)
    if alums:
        out(f"   Berkeley alumni at {job.company} (from Handshake): " + "; ".join(
            f"{a['name']}" + (f" ({a['title']})" if a.get("title") else "") for a in alums[:4])
            + ". Message one on Handshake before or right after applying (referral " + job.company + " drafts it).")
    known = C.at(cfg, job.company)
    if known:
        out(f"   You know {len(known)} person(s) at {job.company}: " + "; ".join(C.describe(r) for r in known[:3]) +
            f".\n   A referral is worth far more than a cold application: consider asking first (referral {job.company}).")
    if claude:
        write_for_job(cfg, claude, job, env, model=writer_model)
    copied = _clipboard_set(str(job.pdf))
    kit = write_kit(cfg, job, copied)
    from . import autofill
    auto = cfg.autofill and autofill._server is not None and autofill.supported(job.url)
    autofill.STATE.current = job
    while not autofill.EVENTS.empty():
        autofill.EVENTS.get_nowait()
    if not auto and cfg.autofill and cfg.unsupported_forms == "claude" and claude:
        out("   This site isn't one autofill handles; Claude fills it in the browser (unsupported_forms = \"claude\").")
        return "agent"
    _open(job.url)
    if auto and re.search(r"myworkday", job.url or "", re.I):
        out("   Workday (beta): sign in or create the account yourself first. Each step (My Information, My Experience,\n"
            "   questions) then fills itself; check it, click Save and Continue, and Submit at the end yourself.")
    elif auto:
        out("   The application is open and fills itself (resume, answers, written questions). Review it, fix anything\n"
            "   outlined in yellow, and click Submit: this window records it and opens the next job on its own.")
    else:
        _open(kit)
        out(f"Kit ready: {kit}\n   The application is open in your browser{'; the resume path is on your clipboard' if copied else ''}.\n"
            "   This site isn't one autofill handles: fill it (the kit has your answers), click Submit, then press Enter here.")
    if claude:
        out("   Written question the kit doesn't have? Copy it from the form (Ctrl+C), then press w.\n"
            "   Cover letter field the kit doesn't mention? Press v.")
    if not _reader:  # keys typed before the reader existed are still waiting in the terminal: let it take them
        _start_reader()
        time.sleep(0.2)
    _drop_waiting_keys()  # an extra Enter from the last job must not record this one
    while True:
        ans = _ask_or_submitted("   Enter = submitted   w = write answer   v = cover letter   s = skip   l = later   "
                                "c = custom-tailor   a = Claude fills it   q = stop > " if claude else
                                "   Enter = submitted   s = skip   l = later   c = custom-tailor first   a = Claude fills it   q = stop > ",
                                job)
        if ans in ("w", "v") and claude:
            if ans == "w":
                text = _clipboard_get().strip()
                if not text or text == str(job.pdf):
                    out("   The clipboard doesn't hold a question yet: copy it from the form, then press w.")
                    continue
                qs = [q.strip()[:1500] for q in re.split(r"\n\s*\n", text) if q.strip()]
                res = write_for_job(cfg, claude, job, env, qs, False, writer_model)
                pairs = [(q, a_) for q, a_ in res.get("answers", []) if a_]
                for q, a_ in pairs:
                    out(f"\n   --- {q[:100]}\n{a_}\n")
                if pairs and _clipboard_set("\n\n".join(a_ for _, a_ in pairs)):
                    out("   Copied to your clipboard: paste it into the form.")
            else:
                res = write_for_job(cfg, claude, job, env, [], True, writer_model)
                if job.cover_pdf.exists():
                    _clipboard_set(str(job.cover_pdf))
                    out(f"   Cover letter path copied to your clipboard (upload it). Text for paste boxes: "
                        f"{job.folder / 'cover_letter.txt'}")
            write_kit(cfg, job, False)  # the kit now has the new drafts too
            continue
        if ans == "":
            said = _cli("done", "--notes", "autofill" if auto else "kit mode", env=env)
            current = Store(cfg).current()
            if current and current.id == job.id:  # not recorded: stay on this job
                out(said)
                continue
            return "applied"
        if ans == "s":
            _cli("skip", "--reason", "skipped in kit mode", env=env)
            out(f"   Skipped {job.company}.")
            return "skipped"
        if ans == "l":
            _cli("skip", "--later", "--reason", "later (kit mode)", env=env)
            out(f"   Moved {job.company} to the end of the list.")
            return "skipped"
        if ans == "a":
            return "agent"
        if ans == "c":
            return "custom"
        if ans == "q":
            return "stop"


def run_custom(cfg, claude, job, env, why="", model=None, effort=None, deep=False, review=True) -> str:
    """Custom tier: one-shot tailoring calls (resume_tools/tailor.py) on top of the fast resume, checked on this PC.
    Returns 'ok', 'limit', or 'failed'; on anything but 'ok' the job keeps a checked fast resume."""
    from .tailor import tailor
    store = Store(cfg)
    if not job.tex.exists():
        do_fast(cfg, store, job)
    model = "opus" if deep else (model or (cfg.gap_model if why == "gap" else cfg.custom_model))
    review_model = "opus" if deep else cfg.review_model
    if cfg.reuse_custom and not deep and why != "requested" and reuse_custom(cfg, store, job):
        job.retailor = ""
        job.save()
        return "ok"
    reopen_for_custom(store, job, why)
    out(f"Custom tailoring: {model} plans the edits, this PC checks them" + (f", {review_model} reviews." if review else "."))
    try:
        status = tailor(cfg, claude, job, env, run_check, model, review_model, "high" if deep else effort, deep,
                        review, why, log=out)
    except Exception as e:  # noqa: BLE001 - the checked fast resume is the way out; Ctrl+C still stops the run
        out(f"   Custom tailoring hit an error ({type(e).__name__}: {' '.join(str(e).split())}).")
        status = "failed"
    if status == "ok":
        job.retailor = ""
        job.mark("resume")
        job.save()
        if cfg.also_copy_to:
            dest = Path(os.path.expandvars(cfg.also_copy_to)).expanduser()
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(job.pdf, dest / job.pdf.name)
        store.log("resume_ready", id=job.id, company=job.company, pdf=str(job.pdf), tier="custom", model=model)
        out(f"   Custom resume ready: {job.pdf}")
    else:
        job.retailor = (why or "requested") if status == "limit" else ""
        do_fast(cfg, Store(cfg), job)
        out("   " + ("Claude usage limit reached" if status == "limit" else "Custom tailoring couldn't pass the checks")
            + ": using the fast resume for this job.")
    return status


def reuse_custom(cfg, store, job) -> bool:
    """No Claude: if an earlier custom resume was made for a near-identical posting (same base, mostly the same skills
    asked for) and it passes every check against this posting at least as well as the fast one, use it."""
    import json as _json
    from .similar import find_similar
    sim = find_similar(cfg, store, job, job.base or "SWE", load_project(cfg).bank, custom_only=True,
                       min_overlap=cfg.reuse_min_overlap)
    if not sim:
        return False
    src, overlap, company = sim
    try:
        keywords = _json.loads((job.folder / "keywords.json").read_text(encoding="utf-8")) or None
    except (OSError, ValueError):
        keywords = None
    fast_tex = job.tex.read_text(encoding="utf-8") if job.tex.exists() else ""
    fast_rep = run_check(cfg, job.tex, keywords) if fast_tex else None
    write_atomic(job.tex, src.read_text(encoding="utf-8"))
    rep = run_check(cfg, job.tex, keywords)
    if not rep.ok or (fast_rep and fast_rep.coverage and rep.coverage and rep.coverage[0] < fast_rep.coverage[0]):
        if fast_tex:
            write_atomic(job.tex, fast_tex)
            run_check(cfg, job.tex, keywords)
        return False
    job.mode = (job.mode or "") + "+custom+reused"
    job.mark("resume")
    job.save()
    notes = job.folder / "notes.md"
    with open(notes, "a", encoding="utf-8") as f:
        f.write(f"\n## Reused\n- Custom resume reused from {company} (postings {overlap:.0%} alike; passes every "
                "check here). No Claude usage.\n")
    store.log("resume_ready", id=job.id, company=job.company, pdf=str(job.pdf), tier="custom-reused", source=company)
    out(f"   Reused the custom resume from {company} (postings {overlap:.0%} alike, passes every check): no Claude usage.")
    return True


def custom_tailor(cfg, a, claude, job, env, deep, quick, kit, why="") -> str:
    return run_custom(cfg, claude, job, env, why, a.tailor_model, a.tailor_effort, deep, not quick)


def cmd_autopilot(a, cfg):
    """Apply job after job. Every job gets a fast-tier resume first (archetype adapted on this PC, no Claude);
    top-choice jobs (config [tiers]) or `custom`/`deep` get Claude tailoring on top. Then either Claude fills the
    form (default) or, in kit mode, Ryan fills it from a prepared kit (no Claude session at all)."""
    words = [w.lower() for w in a.words]
    count = next((int(w) for w in words if w.isdigit()), None)
    deep, quick, kit = "deep" in words, "quick" in words, "kit" in words
    force_custom, force_fast = "custom" in words or deep, "fast" in words
    claude = shutil.which("claude")
    if not claude and not (kit and force_fast):
        sys.exit("Claude Code isn't on PATH.")
    if claude and folder_trusted() is False:
        sys.exit("Open this folder in Claude Code once first (run `claude` here and accept the trust prompt).")
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)
    env.pop("RESUME_AGENT_POINTER", None)
    finished, limited = 0, False
    if kit and cfg.autofill:
        from . import autofill
        if autofill.start(cfg, None if force_fast else claude, env):
            out("Autofill is on: Greenhouse, Lever, Ashby, and Workday (beta) forms fill themselves in your browser "
                "(userscript not installed yet? python -m resume_tools autofill install).")
        else:
            from .board import running
            if running(cfg):
                out("The Apply board is open, and it is the one that fills forms and records them now. Opening it; "
                    "use Start applying there. (To use kitpilot instead, press Quit in the board under Tools first.)")
                _open(running(cfg))
                return
            out(f"(Autofill couldn't start: port {cfg.autofill_port} is busy. Forms won't fill themselves this run.)")
    pull_sheet(Store(cfg))  # statuses changed in the Sheet (interviews, rejections) inform the checks below
    migrate(cfg)
    drop_misfits(cfg)
    show_overnight(cfg)
    show_selfcheck(cfg)
    from .priority import show as show_priority
    show_priority(cfg, out)
    show_fresh_and_replies(cfg)
    try:
        show_interviews(cfg)
    except Exception as e:  # noqa: BLE001
        out(f"(Interview calendar unavailable: {e})")
    if cfg.daily_goal:
        out(f"Today so far: {today_count(Store(cfg))}/{cfg.daily_goal} applications.")
    while count is None or finished < count:
        store = Store(cfg)
        job = store.current()
        from_list = not job  # this pass takes it from the list
        if not job and len(store.queue()) < cfg.queue_low:
            out(f"Job list is low ({len(store.queue())}). Refilling locally (no Claude usage)...")
            out("   " + local_refill(cfg, env))
        if not job:
            r = _cli("flow", "next", env=env)
            job = Store(cfg).current()
            if not job:
                out(r[-400:] or "Job list is empty. Run findjobs.")
                break
        added.name_job(cfg, store, job)
        out(f"\n=== {job.company} | {job.role}  (next step: {job.next_step})")
        # 0. Before any work (no Claude): still open? company limits? already interviewing there?
        why = pre_apply_skip(cfg, Store(cfg), job)
        if why:
            # A job that was already open may have been submitted without being recorded: never skip it for him.
            if job.next_step not in ("posting", "resume") and not (from_list and "application" not in job.steps):
                out(f"Warning: {why}. If you haven't applied, run: python -m resume_tools skip")
            else:
                out(f"Skipping: {why}.")
                _cli("skip", "--reason", f"auto: {why}", env=env)
                cur = Store(cfg).current()
                if cur and cur.id == job.id:
                    out("Couldn't skip this job automatically; stopping so you can look (jobstatus).")
                    break
                continue
        if not added.known(job.company):  # no file or letter may hold "?" or "Company" in the employer's place
            out(added.need_company(job.url))
            break
        # 1. Posting: fetched by `flow next`; if that failed, Ryan pastes it (no browser session).
        if not (job.folder / "posting.md").exists():
            pasted = paste_posting(cfg, job, env)
            if pasted is None:
                out("Stopped. The job stays current: run kitpilot (or autopilot) again to continue.")
                break
            if not pasted:
                continue
            job = Store(cfg).current()
        elif "posting" not in job.steps:
            job.mark("posting")
            job.save()
        # 1b. Deal-breaker scan (pattern matching on this PC, no Claude): skip clear disqualifiers before any work.
        scr = screen_job(cfg, job)
        if scr and scr.hard and cfg.auto_skip_dealbreakers and job.next_step in ("posting", "resume"):
            label, ev = scr.hard[0]
            out(f"Skipping {job.company}: {label}.\n   Posting says: \"{ev}\"\n"
                f"   (Wrong call? Apply anyway with: applyto {job.url})")
            _cli("skip", "--reason", f"auto-screen: {label}", env=env)
            cur = Store(cfg).current()
            if cur and cur.id == job.id:
                out("Couldn't skip this job automatically; stopping so you can look (jobstatus).")
                break
            continue
        if scr and scr.soft:
            out("Before you submit, check:\n" + "\n".join(f"   - {l} -- \"{e}\"" for l, e in scr.soft))
        if outdated_resume(cfg, job):
            renew_resume(cfg, Store(cfg), job)
        # 2. Resume: fast tier always first; custom on top when this job deserves it.
        reason = "" if force_fast or limited else (
            "requested" if force_custom else (INTERRUPTED if job.retailor else custom_reason(cfg, store, job)))
        why = "requested" if force_custom else ((job.retailor or "company") if reason else "")
        # A fast resume kept after a usage limit still gets its custom tailoring.
        if job.next_step == "application" and job.retailor and claude and not force_fast and not limited:
            out(f"Custom tier: {INTERRUPTED}.")
            if custom_tailor(cfg, a, claude, job, env, deep, quick, kit, job.retailor) == "limit":
                limited = True
                out("Claude usage limit reached: continuing with fast-tier resumes only (no Claude) for this run.")
            job = Store(cfg).current()
        if job.next_step in ("posting", "resume"):
            res = {}
            try:
                res = do_fast(cfg, Store(cfg), job)
                out(f"Fast resume ready ({res['label']}): shows {len(res['shown'])} posting terms"
                    + (f"; gaps: {', '.join(res['gaps'][:6])}" if res["gaps"] else "") + ". No Claude usage.")
            except Exception as e:  # an archetype problem shouldn't stop the run
                out(f"Fast tier failed ({e}).")
                reason, why = reason or "fast tier failed", why or "fallback"
            if not reason and res and claude and not force_fast and not limited:
                reason = gap_reason(cfg, Store(cfg), res)
                why = "gap" if reason else ""
            job = Store(cfg).current()
            if reason and claude:
                out(f"Custom tier: {reason}.")
                status = custom_tailor(cfg, a, claude, job, env, deep, quick, kit, why)
                if status == "limit":
                    limited = True
                    out("Claude usage limit reached: continuing with fast-tier resumes only (no Claude) for this run.")
                job = Store(cfg).current()
        if not job or job.next_step in ("posting", "resume"):
            out("This job's resume isn't ready; stopping so you can look (jobstatus). Nothing is lost.")
            break
        # 3. Application.
        if kit or limited:
            while True:
                result = run_kit(cfg, job, env, None if (limited or force_fast) else claude, a.writer_model)
                if result == "custom" and claude:
                    status = custom_tailor(cfg, a, claude, job, env, deep, quick, True, "requested")
                    if status == "limit":
                        limited = True
                        out("Claude usage limit reached: keeping the fast resume.")
                    job = Store(cfg).current()
                    continue
                break
            if result == "stop":
                out("Stopped. The job stays current: run kitpilot (or autopilot) to continue.")
                break
            if result == "agent":
                moved, last = run_form_session(cfg, a, claude, job, env, quick)
                result = "applied" if moved and last == "applied" else ("skipped" if moved else "stop")
                if result == "stop":
                    out("Claude was closed before this job was recorded; stopping. Nothing is lost.")
                    break
            if result == "applied":
                finished += 1
                out(f"Recorded {job.company}. ({finished}{'/' + str(count) if count else ''} this run"
                    + (f"; today {today_count(Store(cfg))}/{cfg.daily_goal}" if cfg.daily_goal else "") + ")")
            continue
        # Claude in the browser pastes these. At a limit, a form session couldn't run either.
        if not force_fast and write_for_job(cfg, claude, job, env, model=a.writer_model).get("status") == "limit":
            limited = True
            out("Claude usage limit reached: continuing with fast-tier resumes only (no Claude) for this run.")
            continue
        moved, last = run_form_session(cfg, a, claude, job, env, quick)
        if moved and last == "applied":
            finished += 1
            out(f"Recorded {job.company}. ({finished}{'/' + str(count) if count else ''} this run"
                + (f"; today {today_count(Store(cfg))}/{cfg.daily_goal}" if cfg.daily_goal else "") + ")")
        elif moved:
            out(f"{job.company}: {last or 'moved on'}.")
        else:
            out("Claude was closed before this job was recorded, so autopilot stopped. "
                "Run autopilot (or nextjob) to pick up where you left off.")
            break
        if count is None or finished < count:
            out("Starting the next job in a fresh session in 5 seconds (Ctrl+C to stop)...")
            try:
                time.sleep(5)
            except KeyboardInterrupt:
                out("Stopped.")
                break
    out(f"Finished: {finished} application(s) recorded.")


# ------------------------------------------------------------------ main
def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except AttributeError:
            pass
    p = argparse.ArgumentParser(prog="python -m resume_tools", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("flow")
    fs = f.add_subparsers(dest="sub", required=True)
    fs.add_parser("next")
    st = fs.add_parser("start")
    st.add_argument("source")
    st.add_argument("--company")
    st.add_argument("--role")
    st.add_argument("--location")
    st.add_argument("--url", help="when source is a file")
    st.add_argument("--force", action="store_true")
    fs.add_parser("posting")
    r = fs.add_parser("resume")
    r.add_argument("--base", choices=["SWE", "Data", "AI", "swe", "data", "ai"])
    r.add_argument("--fresh", action="store_true")
    r.add_argument("--no-reuse", action="store_true", help="always start from the base, never from a similar job")
    pb = fs.add_parser("publish")
    pb.add_argument("--force", action="store_true")
    pb.add_argument("--job", help="the id of a prepared job, instead of the one in progress")
    cv = fs.add_parser("cover")
    cv.add_argument("file", nargs="?")
    cv.add_argument("--none", action="store_true")
    cv.add_argument("--job", help="the id of a prepared job, instead of the one in progress")
    fl = fs.add_parser("filled")
    fl.add_argument("--cover", choices=["uploaded", "pasted", "not offered", "skipped"])
    fl.add_argument("--note")
    se = fs.add_parser("set")
    se.add_argument("--role")
    se.add_argument("--location")
    se.add_argument("--base", choices=["SWE", "Data", "AI"])
    f.set_defaults(fn=cmd_flow)

    c = sub.add_parser("check")
    c.add_argument("file", nargs="?")
    c.add_argument("--keywords")
    c.add_argument("--text", action="store_true")
    c.set_defaults(fn=cmd_check)

    d = sub.add_parser("done")
    d.add_argument("--notes")
    d.add_argument("--company")
    d.add_argument("--role")
    d.add_argument("--url")
    d.set_defaults(fn=cmd_done)

    sk = sub.add_parser("skip")
    sk.add_argument("--reason", default="not a fit")
    sk.add_argument("--later", action="store_true")
    sk.add_argument("--url")
    sk.set_defaults(fn=cmd_skip)

    sub.add_parser("park").set_defaults(fn=cmd_park)
    sub.add_parser("status").set_defaults(fn=cmd_status)

    q = sub.add_parser("queue")
    q.add_argument("action", nargs="?", choices=["list", "add", "remove", "top", "custom"])
    q.add_argument("arg", nargs="?")
    q.add_argument("--company")
    q.add_argument("--role")
    q.add_argument("--base")
    q.add_argument("--top", action="store_true")
    q.set_defaults(fn=cmd_queue)

    fj = sub.add_parser("findjobs")
    fj.add_argument("--add", help="JSON list of picks: [{\"n\": 1, \"base\": \"AI\", \"reason\": \"...\"}]")
    fj.add_argument("--auto", type=int, help="add the top N by score without review")
    fj.add_argument("--better", type=int, help="add up to N without review, only those that beat the front of the list")
    fj.add_argument("--show", type=int, default=60)
    fj.add_argument("--screen", type=int, default=0, help="score the top N postings with the local model first")
    fj.set_defaults(fn=cmd_findjobs)

    sh = sub.add_parser("sheet")
    sh.add_argument("action", choices=["connect", "status", "sync", "pull", "open", "update", "push-script"])
    sh.add_argument("arg", nargs="?")
    sh.add_argument("--status")
    sh.add_argument("--round", type=int)
    sh.add_argument("--next")
    sh.add_argument("--date")
    sh.add_argument("--note")
    sh.add_argument("--if-changed", action="store_true", help="push-script: only when the web app has an older version")
    sh.set_defaults(fn=cmd_sheet)

    sw = sub.add_parser("sweep", help="new-grad roles straight from company boards and career sites (no Claude)")
    sw.add_argument("--only", help="boards, portals, vc (comma-separated)")
    sw.add_argument("--days", type=int, help="look back this many days instead of since the last sweep")
    sw.add_argument("--minutes", type=float, help="time limit (default: sweep_minutes in config.toml)")
    sw.add_argument("--add", type=int, nargs="?", const=-1, help="then add the best N to the job list (default: fill it)")
    sw.set_defaults(fn=cmd_sweep)

    ib = sub.add_parser("inbox", help="check Gmail for application updates (Sheet script + local model, no Claude)")
    ib.add_argument("--days", type=int, help="look back this many days instead of since the last check")
    ib.add_argument("--list", action="store_true", help="only list emails waiting for you")
    ib.add_argument("--resolve", nargs="+", metavar="N STATUS [COMPANY]")
    ib.add_argument("--dismiss", type=int, metavar="N")
    ib.set_defaults(fn=cmd_inbox)

    rf = sub.add_parser("referral", help="referral / recruiter messages for a job (one short Claude call)")
    rf.add_argument("company", nargs="?")
    rf.add_argument("--model", default="sonnet")
    rf.set_defaults(fn=cmd_referral)

    ip = sub.add_parser("interviewprep", help="researched prep guide for an interview or OA now (normally automatic)")
    ip.add_argument("company", nargs="?")
    ip.add_argument("--stage", help="e.g. 'Recruiter Screen', 'Technical Interview' (default: its Sheet status)")
    ip.add_argument("--role", help="role title, when there's no job folder for it")
    ip.set_defaults(fn=cmd_interviewprep)

    sg = sub.add_parser("strategy", help="what's working across all applications, and what to change (one Claude call)")
    sg.add_argument("--model", default="opus")
    sg.set_defaults(fn=cmd_strategy)

    ct = sub.add_parser("contact", help="people who can refer you: add, list, set status (no Claude)")
    ct.add_argument("action", choices=["add", "list", "set", "import", "matches"], nargs="?", default="list")
    ct.add_argument("args", nargs="*")
    ct.add_argument("--how", help="alum, friend, classmate, recruiter, coworker, met at event...")
    ct.add_argument("--role")
    ct.add_argument("--link")
    ct.add_argument("--email")
    ct.add_argument("--notes")
    ct.set_defaults(fn=cmd_contact)

    sub.add_parser("migrate", help="apply confirmed fact fixes to your data files (no Claude)").set_defaults(fn=cmd_migrate)

    ps = sub.add_parser("pushsetup", help="phone alerts for fresh matches and recruiter emails (free ntfy app)")
    ps.set_defaults(fn=cmd_pushsetup)

    rp = sub.add_parser("replies", help="reply drafts for recruiter emails: interviews, OAs, questions, offers")
    rp.add_argument("--check", action="store_true", help="look for new employer emails and draft replies now")
    rp.add_argument("--auto", action="store_true", help="same as --check (used by the hourly task)")
    rp.add_argument("--open", action="store_true", help="open every waiting draft")
    rp.add_argument("--done", type=int, help="mark draft <n> as sent")
    rp.set_defaults(fn=cmd_replies)

    fr = sub.add_parser("fresh", help="hourly: fresh strong matches jump the line and ping your phone (no Claude)")
    fr.add_argument("--max", type=int, default=6, help="most fresh jobs to add per run")
    fr.add_argument("--no-sweep", action="store_true")
    fr.add_argument("--no-discover", action="store_true")
    fr.add_argument("--no-replies", action="store_true")
    fr.set_defaults(fn=cmd_fresh)

    iv = sub.add_parser("interviews", help="upcoming interviews and online assessments, with their prep guides")
    iv.add_argument("--all", action="store_true", help="include past and cancelled ones")
    iv.add_argument("--open", nargs="?", const="", help="open the prep guide for entry <n> (default: the next one)")
    iv.add_argument("--paths", action="store_true")
    iv.set_defaults(fn=cmd_interviews)

    ie = sub.add_parser("interview", help="add or change an interview/OA by hand (normally added from emails)")
    ie.add_argument("action", choices=["add", "set", "cancel", "done"])
    ie.add_argument("target", nargs="?", help="company (add) or entry number / company (set, cancel, done)")
    ie.add_argument("--stage", help='"Online Assessment", "Recruiter Screen", "Technical Interview", "Final Round"')
    ie.add_argument("--when", help='interview time, e.g. "Dec 3 2pm"')
    ie.add_argument("--deadline", help='OA deadline, e.g. "Dec 5 11:59pm"')
    ie.add_argument("--platform")
    ie.add_argument("--role")
    ie.set_defaults(fn=cmd_interview)

    db = sub.add_parser("debrief", help="after an interview or OA: what they asked and how it went; drafts thank-yous")
    db.add_argument("company", nargs="?")
    db.add_argument("--stage")
    db.add_argument("--no-thankyou", action="store_true")
    db.set_defaults(fn=cmd_debrief)

    qq = sub.add_parser("questions", help="every interview question you've been asked, from your debriefs")
    qq.add_argument("company", nargs="?")
    qq.set_defaults(fn=cmd_questions)

    pc = sub.add_parser("practice", help="two coding problems a day by pattern, with spaced review (no Claude)")
    pc.add_argument("action", nargs="?", choices=["today", "done", "stats"], default="today")
    pc.add_argument("args", nargs="*")
    pc.add_argument("--mins", type=int)
    pc.add_argument("--hint", action="store_true", help="you needed a hint")
    pc.add_argument("--failed", action="store_true", help="you couldn't solve it")
    pc.add_argument("--n", type=int, default=2)
    pc.set_defaults(fn=cmd_practice)

    mk = sub.add_parser("mock", help="live mock interview with Claude as the interviewer (interactive)")
    mk.add_argument("company", nargs="?", help="default: your next interview")
    mk.add_argument("--type", choices=["oa", "coding", "project", "behavioral", "system", "recruiter"],
                    help="oa = timed assessment simulation with hidden tests; project = deep-dive on your own projects")
    mk.add_argument("--minutes", type=int, help="default 70 for oa, 45 otherwise")
    mk.add_argument("--model", default="opus")
    mk.set_defaults(fn=cmd_mock)

    hk = sub.add_parser("handshake", help="Handshake jobs as a source: open your searches; the userscript saves what you see")
    hk.add_argument("urls", nargs="*", help="Handshake search URLs to open (default: SWE, data, and ML searches)")
    hk.add_argument("--searches", type=int, default=3)
    hk.add_argument("--add", type=int, default=0, help="afterwards, add the top N new jobs to the job list")
    hk.add_argument("--status", action="store_true")
    hk.set_defaults(fn=cmd_handshake)

    from .importdata import cmd_importdata
    im = sub.add_parser("importdata", help="install a resume_update_*.zip from a Claude chat into data/ (backs up first)")
    im.add_argument("zip", nargs="?", help="path to the zip (default: the newest resume_update_*.zip in Downloads)")
    im.add_argument("--if-new", action="store_true", help="install only if that zip hasn't been installed (used by agentupdate)")
    im.set_defaults(fn=cmd_importdata)

    from .publiccheck import cmd_publiccheck
    pc = sub.add_parser("publiccheck", help="check that everything git tracks is safe to publish (no personal data)")
    pc.add_argument("--staged", action="store_true", help="check only the staged changes (used by the commit hook)")
    pc.set_defaults(fn=cmd_publiccheck)

    dc = sub.add_parser("discover", help="find job boards of hiring YC startups in California (no Claude)")
    dc.add_argument("--limit", type=int, default=250)
    dc.set_defaults(fn=cmd_discover)

    st = sub.add_parser("stories", help="interview story bank from your experience bank (one Claude call)")
    st.add_argument("--show", action="store_true")
    st.add_argument("--model", default="opus")
    st.set_defaults(fn=cmd_stories)

    ou = sub.add_parser("outreach", help="cold email to a hiring manager or engineer (one short Claude call)")
    ou.add_argument("company", nargs="?")
    ou.add_argument("name", nargs="?", help="the person's name")
    ou.add_argument("--title", help="their title, e.g. 'Engineering Manager, Payments'")
    ou.add_argument("--notes", help="common ground: shared school, a post they wrote, their team's work")
    ou.add_argument("--email", help="their address, if you know it")
    ou.add_argument("--model", default="sonnet")
    ou.set_defaults(fn=cmd_outreach)

    ws = sub.add_parser("writingstyle", help="learn your writing style from your own text (one Claude call)")
    ws.add_argument("files", nargs="*", help="text files you wrote (copied into data/writing_samples)")
    ws.add_argument("--show", action="store_true")
    ws.set_defaults(fn=cmd_writingstyle)

    pz = sub.add_parser("priority", help="fresh postings from top-choice companies jump the line (no Claude)")
    pz.add_argument("--hours", type=float, default=3.5, help="sweep only if the last sweep is older than this")
    pz.add_argument("--no-sweep", action="store_true")
    pz.set_defaults(fn=cmd_priority)

    gh = sub.add_parser("githubreview", help="what recruiters see on your GitHub, and what to fix")
    gh.add_argument("user", nargs="?")
    gh.add_argument("--write", action="store_true", help="also draft README openings for pinned repos (one call)")
    gh.set_defaults(fn=cmd_githubreview)

    af = sub.add_parser("autofill", help="install the form-filling userscript, or serve it on its own")
    af.add_argument("action", choices=["install", "serve"], nargs="?", default="install")
    af.set_defaults(fn=cmd_autofill)

    li = sub.add_parser("linkedin", help="LinkedIn headline, About, and entries from the bank (one Claude call)")
    li.add_argument("--model", default="sonnet")
    li.set_defaults(fn=cmd_linkedin)

    ty = sub.add_parser("thankyou", help="thank-you notes after an interview (one Claude call)")
    ty.add_argument("company")
    ty.add_argument("notes", nargs="*", help="who you met and what came up")
    ty.add_argument("--stage")
    ty.add_argument("--model", default="sonnet")
    ty.set_defaults(fn=cmd_thankyou)

    ng = sub.add_parser("negotiate", help="plan an offer negotiation (one Claude call)")
    ng.add_argument("company")
    ng.add_argument("offer", nargs="+", help="the offer in your words: base, bonus, equity, deadline, other offers")
    ng.add_argument("--model", default="opus")
    ng.set_defaults(fn=cmd_negotiate)

    fu = sub.add_parser("followups", help="applications worth a nudge (no Claude)")
    fu.add_argument("--limit", type=int, default=15)
    fu.set_defaults(fn=cmd_followups)

    sk = sub.add_parser("skillgaps", help="skills your target postings ask for most that you lack or don't show (no Claude)")
    sk.add_argument("--last", type=int, default=100, help="how many recent postings to count")
    sk.set_defaults(fn=cmd_skillgaps)

    dg = sub.add_parser("digest", help="this week at a glance (no Claude)")
    dg.set_defaults(fn=cmd_digest)

    tr = sub.add_parser("track", help="update an application in the Sheet from plain words (no Claude)")
    tr.add_argument("words", nargs="+")
    tr.set_defaults(fn=cmd_track)

    fe = sub.add_parser("fetch")
    fe.add_argument("source")
    fe.set_defaults(fn=cmd_fetch)

    sub.add_parser("doctor").set_defaults(fn=cmd_doctor)

    w = sub.add_parser("wait")
    w.add_argument("--seconds", type=int, default=30)
    w.add_argument("--until-done", action="store_true", help="return early when Ryan runs done")
    w.set_defaults(fn=cmd_wait)

    an = sub.add_parser("answers")
    an.add_argument("action", choices=["add"])
    an.add_argument("question")
    an.add_argument("answer")
    an.set_defaults(fn=cmd_answers)

    fc = sub.add_parser("formcheck", help="questions on prepared jobs' forms that can't be answered yet")
    fc.add_argument("--all", action="store_true", help="also read the next 30 jobs that have no resume yet")
    fc.add_argument("--answer", action="store_true", help="ask the open questions one by one and save what you type")
    fc.set_defaults(fn=cmd_formcheck)

    ap = sub.add_parser("apps")
    ap.add_argument("--all", action="store_true")
    ap.set_defaults(fn=cmd_apps)

    ll = sub.add_parser("localllm")
    ll.add_argument("action", choices=["detect", "status", "test", "use"])
    ll.add_argument("model", nargs="?", help="for use: a .gguf path, or a file name inside your models folder")
    ll.set_defaults(fn=cmd_localllm)

    sub.add_parser("stats").set_defaults(fn=cmd_stats)
    bk = sub.add_parser("bank")
    bk.add_argument("--outline", action="store_true", help="headings and labels with line numbers, to read only one part")
    bk.set_defaults(fn=cmd_bank)
    fa = sub.add_parser("fast")
    fa.add_argument("--archetype", choices=["swe_backend", "swe_infra", "swe_fullstack", "swe_security", "data",
                                            "ai_apps", "ai_infra"])
    fa.set_defaults(fn=cmd_fast)
    sc = sub.add_parser("screen", help="scan the current job's posting for deal-breakers (no Claude)")
    sc.add_argument("job", nargs="?")
    sc.set_defaults(fn=cmd_screen)
    pk = sub.add_parser("packet")
    pk.add_argument("job", nargs="?")
    pk.set_defaults(fn=cmd_packet)
    us = sub.add_parser("usage")
    us.add_argument("--days", type=int, default=7)
    us.set_defaults(fn=cmd_usage)

    ap = sub.add_parser("autopilot")
    ap.add_argument("words", nargs="*", help="optional: a number (stop after N), deep, quick, kit")
    ap.add_argument("--tailor-model", default=None,
                    help="model that plans custom resumes (default: custom_model / gap_model in config.toml; deep = opus)")
    ap.add_argument("--form-model", default="sonnet", help="model for filling forms (default: sonnet)")
    ap.add_argument("--light-model", default="sonnet", help="model for refilling the job list (default: sonnet)")
    ap.add_argument("--tailor-effort", default=None, help="effort for tailoring (default: the model's default; deep = high)")
    ap.add_argument("--form-effort", default="low", help="effort for form filling (default: low)")
    ap.add_argument("--writer-model", default="sonnet", help="model for written answers and cover letters (default: sonnet)")
    ap.set_defaults(fn=cmd_autopilot)

    wr = sub.add_parser("write", help="written answers / cover letter for the current job (one short Claude call)")
    wr.add_argument("--clipboard", action="store_true", help="answer the question(s) on the clipboard")
    wr.add_argument("--question", action="append", help="a question to answer (repeatable)")
    wr.add_argument("--cover", action="store_true", help="write a cover letter too")
    wr.add_argument("--model", default="sonnet")
    wr.set_defaults(fn=cmd_write)

    sub.add_parser("selfcheck", help="check settings, resumes, the job list and more; silent when all is well"
                   ).set_defaults(fn=cmd_selfcheck)

    from .board import cmd_board
    bd = sub.add_parser("board", help="the Apply board: a page on this PC to apply, track and prepare")
    bd.add_argument("--no-open", action="store_true", help="start it without opening the browser")
    bd.add_argument("--icon", action="store_true", help="put the Apply board icon on the desktop")
    bd.add_argument("--step", help=argparse.SUPPRESS)  # one job's work in a process of its own (prepare.py)
    bd.add_argument("--window", help=argparse.SUPPRESS)  # a command that needs a window of its own
    bd.set_defaults(fn=cmd_board)

    pr = sub.add_parser("prep")
    pr.add_argument("--count", type=int, default=None, help="custom resumes to tailor this run (default: night_custom in config.toml); fast ones: all")
    pr.add_argument("--model", default=None, help="model that plans custom resumes (default: custom_model / gap_model in config.toml)")
    pr.add_argument("--all", action="store_true", help="Claude-tailor every queued job, not only custom-tier ones")
    pr.add_argument("--refill", action="store_true", help="run /findjobs first if the queue is low")
    pr.add_argument("--timeout", type=int, default=40, help="minutes per job")
    pr.add_argument("--no-write", action="store_true", help="don't write essay answers / cover letters overnight")
    pr.set_defaults(fn=cmd_prep)

    a = p.parse_args(argv)
    try:
        a.fn(a, load_config())
    except UsageLimit as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
