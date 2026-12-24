"""The checks Ryan would otherwise do by hand after an update (v9.60): settings and rules, the base and archetype
resumes, the job list, interview times, and the userscript. No Claude, no web.

It runs at the end of the night job and writes jobs/selfcheck.json. `selfcheck`, kitpilot, jobstatus and doctor print
a line for each thing that is wrong, with the command for it, and nothing when all is well. Every rule here is another
module's: this one only asks them.
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime

from .data import Config, listening, load_config, load_project, parse_rules
from .store import Store, job_id, write_atomic

AGAIN = "python -m resume_tools selfcheck"


def _problem(what: str, fix: str) -> dict:
    return {"what": " ".join(what.split()), "fix": fix}


def settings(cfg: Config) -> list[dict]:
    """What load_config and parse_rules can't use in config.toml and company_rules.md."""
    with listening() as heard:
        parse_rules(load_project(load_config()).rules)
    return [_problem(msg, "notepad config.toml" if msg.startswith("config.toml") else r"notepad data\company_rules.md")
            for msg in heard]


def resumes(cfg: Config) -> list[dict]:
    """The resume check on the three bases and every archetype, on a copy, so nothing in data/ changes."""
    from .importdata import check_resumes
    if not shutil.which(cfg.latex_cmd):
        return [_problem(f"No resume could be checked: '{cfg.latex_cmd}' (LaTeX) isn't found", r".\setup.ps1")]
    return [_problem(f"data/{rel} fails its check: {error[:200]}",
                     "python -m resume_tools check data\\" + str(rel).replace("/", "\\"))
            for rel, (error, _) in check_resumes(cfg, {}).items() if error]


def _misfit(cfg: Config, store: Store, row: dict, job) -> str:
    """Why today's rules would not keep this row ('' = they would). Reads only what is saved."""
    from . import findjobs
    from .screen import scan
    if "<" in row.get("company", ""):
        return ""  # a piece of an email's HTML: findjobs.drop_misfits takes it off and the real name comes back
    if not findjobs._fits(row):
        places = [x.strip() for x in row.get("location", "").replace("|", ";").split(";") if x.strip()]
        if places and not findjobs._loc_score(places)[0]:
            return f"not in California or remote ({row['location']})"
        return "not a software job"
    if not cfg.auto_skip_dealbreakers:
        return ""
    saved = [job.folder / "posting.md"] if job else []
    if row.get("url"):
        saved.append(store.postings_dir / f"{job_id(row['url'])}.md")
    posting = next((p for p in saved if p.exists()), None)
    if not posting:
        return ""
    res = scan(posting.read_text(encoding="utf-8", errors="replace"), job.role if job else row.get("role", ""))
    return res.hard[0][0] if res.hard else ""


def listing(cfg: Config) -> list[dict]:
    """Queued jobs that today's rules would drop: taken off like the night run's skips. One that is open or prepared
    is only reported; one added by hand is left alone."""
    from .findjobs import _by_hand
    store = Store(cfg)
    current = store.current()
    held = {current.id if current else "", store.busy_elsewhere()}
    jobs = {j.id: j for j in (store.load_job(m.parent) for m in cfg.resumes_dir.glob("*/job.json")) if j}
    out, drop = [], {}
    for row in store.queue():
        if _by_hand(row):
            continue
        job = jobs.get(row["id"])
        why = _misfit(cfg, store, row, job)
        if not why:
            continue
        name = f"{row.get('company', '')} | {row.get('role', '')}"
        url = row.get("url", "")
        if row["id"] in held or (job and ("resume" in job.steps or "application" in job.steps)):
            state = "open" if row["id"] in held else "prepared"
            fix = "python -m resume_tools skip" if current and row["id"] == current.id \
                else f"python -m resume_tools skip --url \"{url}\""
            out.append(_problem(f"{name}: {why}. It is {state}, so it stays on your list", fix))
        else:
            drop[row["id"]] = (row, job, why)
    if not drop:
        return out
    with store.edit_queue() as rows:
        gone = [r["id"] for r in rows if r["id"] in drop]
        rows[:] = [r for r in rows if r["id"] not in drop]
    for jid in gone:
        row, job, why = drop[jid]
        if job:
            job.status = "skipped"
            job.save()
        store.log("skipped", id=jid, company=row.get("company", ""), role=row.get("role", ""), url=row.get("url", ""),
                  reason=f"auto-screen: {why}")
        out.append({**_problem(f"Took {row.get('company', '')} | {row.get('role', '')} off your list: {why}. "
                               "To apply anyway", f"applyto {row.get('url', '')}"), "dropped": True})
    return out


def interviews(cfg: Config) -> list[dict]:
    from . import interview as I
    out = []
    for e in I.upcoming(cfg):
        said = I.doubt(e)
        if said:
            out.append(_problem(f"{e['company']} {e['stage']}: check the time, {I.fmt(I.due_at(e))} is not what the "
                                f"email says (\"{said}\")",
                                f"python -m resume_tools interview set {e['n']} --when \"Dec 3 2pm\""))
    return out


def userscript(cfg: Config) -> list[dict]:
    """The script that last called the local server is older than the one it serves. None has called: nothing to say."""
    from . import autofill
    try:
        version = json.loads(autofill.seen_path(cfg).read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    if not autofill.older(str(version), autofill.script_version()):
        return []
    return [_problem("The autofill script in your browser is older than this version (the line goes at the next form "
                     "it fills)", "python -m resume_tools autofill install")]


CHECKS = {"settings": settings, "resume": resumes, "job list": listing, "interview time": interviews,
          "userscript": userscript}


def _path(cfg: Config):
    return cfg.jobs_dir / "selfcheck.json"


def run(cfg: Config) -> list[dict]:
    """Every check; the result is kept in jobs/selfcheck.json and returned. A check that breaks says so."""
    problems = []
    for name, check in CHECKS.items():
        try:
            problems += check(cfg)
        except Exception as e:  # noqa: BLE001 - one broken check must not hide what the others found
            problems.append(_problem(f"The {name} check didn't run ({type(e).__name__}: {e})", AGAIN))
    write_atomic(_path(cfg), json.dumps({"checked": datetime.now().isoformat(timespec="minutes"),
                                         "problems": problems}, indent=1))
    return problems


def lines(cfg: Config) -> list[str]:
    """One line for each thing the last run found. Empty when all was well, or it never ran."""
    try:
        problems = json.loads(_path(cfg).read_text(encoding="utf-8"))["problems"]
        return [f"Selfcheck: {p['what']}  ->  {p['fix']}" for p in problems]
    except (OSError, ValueError, KeyError, TypeError):
        return []
