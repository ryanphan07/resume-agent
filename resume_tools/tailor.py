"""Custom tailoring in a few short Claude calls instead of a long agentic session.

1. TAILOR-TASK: Claude reads the posting, the fast resume as numbered bullets, and the fast tier's keyword notes,
   and returns an edit plan (JSON): which bullets to keep, reorder, rewrite, or swap for bank variants, and the new
   Technical Skills lines. It never writes LaTeX.
2. This PC applies the plan (texedit.py), compiles, and runs every check (one page, no orphan lines, numbers and
   skills in the bank, no "Do not claim" terms, keyword coverage).
3. FIX-TASK (only on failure, at most twice): Claude gets just the check errors and the current bullets.
4. REVIEW-TASK: a recruiter + hiring-manager read of the finished page; its edits go through the same apply/check
   loop, and are dropped if they can't pass.
The system prompt (rules, playbook, the core of the experience bank) is one file for every kind of call, so all of them
reuse one cache; the facts that fit this posting go into the plan's task (bankview.py).
If anything can't be made to pass, the fast resume stays: a job never ends up without a checked resume.
"""

from __future__ import annotations

import json
import re

from pathlib import Path

from . import bankview, oneshot, texedit
from .data import ROOT, Config, load_project
from .store import write_atomic

RULES = """You tailor Ryan Phan's one-page resume (Jake's template) to one job posting, and you review tailored
resumes as a recruiter would. The task says which. You never write LaTeX: you return a JSON edit plan in plain text
and code on Ryan's PC applies it, compiles it, and checks it.

Ryan: UC Berkeley B.A. Computer Science, graduating May 2027, applying to new-grad SWE, data, and AI engineering roles.

Hard rules (a plan that breaks one is rejected by the checker):
- Only facts in the EXPERIENCE BANK below. Never invent experience, tools, metrics, titles, dates, users, or outcomes.
  Every number must appear in the bank. Obey every "Do not claim", "Not true for me", and TODO note (a TODO is unknown).
- Never add a skill or tool the bank doesn't list, even in Technical Skills. Use the posting's exact wording only
  through the bank's Keyword Synonym Map, where the underlying fact supports it.
- GoFundMe stays the first Experience entry and its first bullet is the headline: it carries the posting's #1 theme.
- One page. Each bullet fills one or two full lines: about 115 characters per line, so aim for 105-115 (one line)
  or 200-228 (two lines). Never 116-190 (that leaves a short orphan second line) and never over 230.
- Every bullet: strong action verb + what Ryan built + how + measurable result. Vary opening verbs.
- Say why it mattered: when the bank states the problem, constraint, or what broke (false access denials, a
  release-blocking failure, a crash on a second PC, chat exports with no message IDs), keep a few words of that
  context in the bullet so a reader sees the stakes, not just the tools. Never invent stakes, users, or impact.
- No GPA. Write "about", never "~". No em dashes. No buzzwords (results-driven, passionate, leverage, spearheaded,
  utilize, seamless, innovative, cutting-edge, team player). A keyword appears at most 2-3 times in bullets.
- Prefer the bank's approved bullet variants; reword only to bring in the posting's wording or to fit length.
- CS 161 is a class project with a partner ("Co-designed"); never imply a public repo.
- Keep entries and their order; you may reorder, replace, rewrite, drop, or add bullets inside an entry (3-5 bullets
  for GoFundMe, 1-4 for projects; Mindbloom 1 bullet unless the role is frontend/full-stack/React/CI-CD).

Edit plan format (JSON only, in one ```json block):
{
  "keywords": ["10-15 posting terms Ryan really has, in the posting's wording"],
  "entries": {"E1": ["E1.1", "new or rewritten bullet text", "E1.3"]},   // only entries you change; the full
                      // new bullet list in order; an id keeps that bullet exactly as it is
  "skills": {"Languages": "Python, Go, SQL"},     // only lines you change; full item list; existing labels only
  "notes": {"changes": ["one line per change"],
            "gaps": [{"keyword": "...", "severity": "dealbreaker or nice-to-have", "note": "..."}],
            "talking_points": ["2-3 points tying Ryan's work to this role"],
            "questions": ["up to 3 questions about bank TODOs that would strengthen this resume"]}
}
For a REVIEW-TASK, also include "verdict" ("advance", "maybe", or "pass"), "six_second" (what a recruiter takes
from the top third), and "comments" (interview risks, AI-sounding lines); put only fixes worth making in
"entries"/"skills" (empty objects if none).
"""


def playbook() -> str:
    text = (ROOT / "guide" / "resume_playbook.md").read_text(encoding="utf-8")
    return "=== RESUME PLAYBOOK ===\n" + re.sub(r"\s*\[\d+\](\[\d+\])*", "", text)  # citation markers aren't needed here


def system_file(cfg: Config) -> Path:
    return bankview.system_file(cfg)  # the same file for every kind of task


def _coverage_notes(job) -> str:
    n = job.folder / "notes.md"
    if not n.exists():
        return ""
    m = re.search(r"^## Keyword coverage\s*$(.*?)(?=^## |\Z)", n.read_text(encoding="utf-8"), re.M | re.S)
    return m.group(1).strip() if m else ""


def _posting(job) -> str:
    p = job.folder / "posting.md"
    return p.read_text(encoding="utf-8", errors="replace")[:9000] if p.exists() else ""


def _task(kind: str, job, tex: str, extra: str = "") -> str:
    return "\n".join([f"{kind} for {job.company} | {job.role}", "", "=== POSTING ===", _posting(job), "",
                      "=== FAST-TIER KEYWORD NOTES ===", _coverage_notes(job) or "none", "",
                      "=== CURRENT RESUME (ids for your plan; skills lines at the end) ===", texedit.outline(tex),
                      "", extra])


def _as_list(value) -> list:
    if isinstance(value, str):
        return [value]
    return value if isinstance(value, list) else []


def clean_plan(plan) -> dict | None:
    """A parsed reply made safe to use, or None ("unparsable") when what would edit the resume has the wrong shape.
    Wrong shapes in what only feeds Ryan's notes are repaired."""
    if not isinstance(plan, dict):
        return None
    plan = dict(plan)
    for key in ("entries", "skills"):
        if plan.get(key) is None:
            plan[key] = {}
        elif not isinstance(plan[key], dict):
            return None
    if "keywords" in plan:  # a missing key stays missing: tailor() fills it in on a review
        terms = plan["keywords"]
        if isinstance(terms, str):
            plan["keywords"] = [t.strip() for t in terms.split(",") if t.strip()]
        elif not isinstance(terms, list):
            del plan["keywords"]
    notes = dict(plan["notes"]) if isinstance(plan.get("notes"), dict) else {}
    for key in ("changes", "gaps", "talking_points", "questions"):
        notes[key] = _as_list(notes.get(key))
    plan["notes"] = notes
    plan["comments"] = _as_list(plan.get("comments"))
    return plan


def apply_plan(tex: str, plan: dict) -> tuple[str, list[str]]:
    problems = []
    if plan.get("entries"):
        tex, p = texedit.set_bullets(tex, {k: v for k, v in plan["entries"].items() if isinstance(v, list)})
        problems += p
    if plan.get("skills"):
        tex, p = texedit.set_skills(tex, {k: v for k, v in plan["skills"].items() if isinstance(v, str)})
        problems += p
    return tex, problems


def _errors(rep) -> str:
    return "\n".join(f"- {e}" for e in rep.errors) or "none"


def _bullet_lengths(tex: str) -> str:
    out = []
    for e in texedit.entries(tex):
        for bid, b in e.bullets:
            n = len(texedit.plain(b))
            if 116 <= n <= 190 or n > 230:
                out.append(f"- {bid} is {n} characters (needs 105-115 or 200-228)")
    return "\n".join(out)


def tailor(cfg: Config, claude: str, job, env: dict, run_check, model: str = "sonnet", review_model: str = "sonnet",
           effort: str | None = None, deep: bool = False, review: bool = True, reason: str = "", log=print) -> str:
    """Returns 'ok', 'limit', or 'failed'. job.tex must hold the checked fast resume: it's restored on failure, and
    when anything raises (Ctrl+C too), before the exception goes on."""
    system = system_file(cfg)
    fast_tex = job.tex.read_text(encoding="utf-8")
    style = ("DEEP: rewrite boldly around this role (lead with the most relevant work, rewrite bullets in the posting's "
             "language where the bank supports it)." if deep else
             "STANDARD: change what moves the needle for this posting (headline bullet, missing must-haves, order, "
             "1-3 rewrites or variant swaps); leave strong lines alone.")
    why = f"Why this job gets custom tailoring: {reason}\n" if reason else ""
    more = bankview.section(cfg, f"{job.role}\n{_posting(job)}")

    def run(kind, tex, extra, mdl, eff):
        # A review judges the page and a fix repairs it: only the plan needs more facts to choose from.
        facts = f"{more}\n" if more and kind == "TAILOR-TASK" else ""
        text = oneshot.call(claude, system, _task(kind, job, tex, facts + extra), mdl, eff, env)
        msg = oneshot.limit_message(text)
        if msg:
            log(f"   Claude Code says: {msg}")
            return None, "limit"
        plan = clean_plan(oneshot.json_from(text))
        return plan, ("ok" if plan is not None else "unparsable")

    def settle(tex, plan, mdl, eff, label):
        """Apply a plan, check, and fix up to twice. Returns (tex, report, keywords) or (None, None, msg)."""
        keywords = [k for k in (plan.get("keywords") or []) if isinstance(k, str)][:15] or None
        for attempt in range(3):
            new, problems = apply_plan(tex, plan)
            write_atomic(job.tex, new)
            rep = run_check(cfg, job.tex, keywords)
            if rep.ok and not problems:
                return new, rep, keywords
            if attempt == 2:
                break
            log(f"   {label}: fixing {len(rep.errors) + len(problems)} check problem(s)...")
            extra = ("=== FIX-TASK: the plan below was applied and failed these checks. Return a corrected plan in "
                     "the same format that fixes every problem; keep everything else as is. ===\n"
                     f"Check errors:\n{_errors(rep)}\nPlan problems: {problems or 'none'}\n"
                     f"Bullet lengths to fix:\n{_bullet_lengths(new) or 'none'}\n"
                     f"Your previous plan:\n{json.dumps(plan)[:6000]}")
            fixed, status = run("FIX-TASK", tex, extra, mdl, eff)
            if status == "limit":
                return None, None, "limit"
            if status != "ok":
                break
            plan = {**plan,
                    "entries": {**(plan.get("entries") or {}), **(fixed.get("entries") or {})},
                    "skills": {**(plan.get("skills") or {}), **(fixed.get("skills") or {})},
                    "keywords": fixed.get("keywords") or plan.get("keywords")}
        return None, None, "failed"

    try:
        log(f"   Tailoring ({model}, one call)...")
        plan, status = run("TAILOR-TASK", fast_tex, style + "\n" + why, model, effort)
        if status != "ok":
            write_atomic(job.tex, fast_tex)
            return "limit" if status == "limit" else "failed"
        tex, rep, keywords = settle(fast_tex, plan, model, effort, "tailor")
        if tex is None:
            write_atomic(job.tex, fast_tex)
            run_check(cfg, job.tex, None)
            return "limit" if keywords == "limit" else "failed"
        notes = plan["notes"]
        verdict = {}
        if review:
            log(f"   Recruiter review ({review_model}, one call)...")
            rplan, rstatus = run("REVIEW-TASK", tex, "Review this resume for this posting as a university tech recruiter "
                                 "(6-second scan of the top third) and then the team's hiring manager (30-60 seconds on "
                                 "the bullets: does each one show why it mattered, not just the tools?). Return the plan "
                                 "JSON with verdict, six_second, comments, and only the fixes worth making.\n=== RESUME AS AN ATS READS IT ===\n" + (rep.text or ""),
                                 review_model, None)
            if rstatus == "ok" and (rplan.get("entries") or rplan.get("skills")):
                rplan.setdefault("keywords", keywords)
                t2, rep2, _ = settle(tex, rplan, model, effort, "review fixes")
                if t2 is not None:
                    tex, rep = t2, rep2
                    notes["changes"].append("Applied recruiter-review fixes")
                else:
                    write_atomic(job.tex, tex)
                    rep = run_check(cfg, job.tex, keywords)
            if rstatus == "ok":
                verdict = {k: rplan.get(k) for k in ("verdict", "six_second", "comments")}
            elif rstatus == "limit":
                log("   Usage limit during review: keeping the tailored resume without review.")
        write_atomic(job.tex, tex)
        write_atomic(job.folder / "keywords.json", json.dumps(keywords or []))
        write_notes(job, rep, keywords, notes, verdict, model, review_model if review else "")
        return "ok"
    except BaseException:  # never leave an unchecked draft behind
        write_atomic(job.tex, fast_tex)
        raise


def write_notes(job, rep, keywords, notes: dict, verdict: dict, model: str, review_model: str) -> None:
    old = job.folder / "notes.md"
    keep = ""
    if old.exists():  # keep drafted form answers and the fast tier's coverage section
        t = old.read_text(encoding="utf-8")
        for head in ("Draft form answers", "Keyword coverage"):
            m = re.search(rf"^## {head}\s*$.*?(?=^## |\Z)", t, re.M | re.S)
            if m:
                keep += "\n" + m.group(0).strip() + "\n"
    cov = f"{rep.coverage[0]}/{rep.coverage[1]}" if getattr(rep, "coverage", None) else "n/a"
    lines = [f"# {job.company}: {job.role}", "",
             f"**Tier:** custom (Claude {model}, edit plan + checks on this PC"
             + (f"; review {review_model})" if review_model else ")"),
             f"**Keyword coverage:** {cov}; targets: {', '.join(keywords or [])}", "", "## Changes"]
    lines += [f"- {c}" for c in notes.get("changes") or []] or ["- (none listed)"]
    lines += ["", "## Gaps"]
    for g in notes.get("gaps") or []:
        if isinstance(g, dict):
            lines.append(f"- **{g.get('keyword', '?')}** ({g.get('severity', '?')}): {g.get('note', '')}")
        else:
            lines.append(f"- {g}")
    lines += ["", "## Talking points"] + [f"- {t}" for t in notes.get("talking_points") or []]
    lines += ["", "## Questions that would strengthen this resume"] + [f"- {q}" for q in notes.get("questions") or []]
    if verdict.get("verdict"):
        lines += ["", "## Recruiter review", f"- Verdict: {verdict.get('verdict')}",
                  f"- 6-second read: {verdict.get('six_second') or ''}"]
        lines += [f"- {c}" for c in (verdict.get("comments") or []) if isinstance(c, str)]
    write_atomic(old, "\n".join(lines) + "\n" + keep)
