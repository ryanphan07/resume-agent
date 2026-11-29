"""GitHub profile review: what a recruiter or hiring manager sees when they open github.com/<you>.

Checks (no Claude): public course-project repos (Berkeley policy usually forbids publishing solutions, and CS 161
must never be public), pinned repos, missing descriptions / topics / READMEs, a missing profile README, old toy repos
that crowd out real work. With --write, one short Claude call drafts README improvements for the pinned projects
from the experience bank (facts only from the bank).
Uses GitHub's public API without a token (60 requests an hour is plenty).
"""

from __future__ import annotations

import base64
import re
from datetime import datetime, timezone

import httpx

COURSE = re.compile(r"\bcs\s?-?\d{2,3}[a-z]?\b|\b(sp|fa|su)\d{2}\b|proj(ect)?[-_ ]?\d|\bhw\d|homework|\blab\d|"
                    r"cs61|cs70|cs161|cs162|cs168|cs170|cs186|cs189|eecs\d+|data\d{3}", re.I)
API = "https://api.github.com"


def _get(c: httpx.Client, url: str):
    r = c.get(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "resume-agent"})
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def _readme(c: httpx.Client, user: str, repo: str) -> str:
    d = _get(c, f"{API}/repos/{user}/{repo}/readme")
    if not d or "content" not in d:
        return ""
    try:
        return base64.b64decode(d["content"]).decode("utf-8", errors="replace")
    except ValueError:
        return ""


def _pinned(c: httpx.Client, user: str) -> list[str]:
    try:
        html = c.get(f"https://github.com/{user}", headers={"User-Agent": "resume-agent"}).text
    except httpx.HTTPError:
        return []
    block = html.split("pinned-items-list", 1)[-1] if "pinned-items-list" in html else ""
    return list(dict.fromkeys(re.findall(rf'href="/{re.escape(user)}/([^"/]+)"', block)))[:6]


def review(user: str) -> dict:
    with httpx.Client(timeout=30, follow_redirects=True) as c:
        prof = _get(c, f"{API}/users/{user}") or {}
        repos = _get(c, f"{API}/users/{user}/repos?per_page=100&sort=pushed") or []
        pinned = _pinned(c, user)
        profile_readme = _readme(c, user, user)
        now = datetime.now(timezone.utc)
        rows = []
        for r in repos:
            if r.get("fork"):
                continue
            name = r["name"]
            age = (now - datetime.fromisoformat(r["pushed_at"].replace("Z", "+00:00"))).days if r.get("pushed_at") else 9999
            readme = _readme(c, user, name) if (name in pinned or age < 365) else ""
            rows.append({"name": name, "description": r.get("description") or "", "topics": r.get("topics") or [],
                         "homepage": r.get("homepage") or "", "language": r.get("language") or "",
                         "stars": r.get("stargazers_count", 0), "days_since_push": age, "archived": r.get("archived"),
                         "pinned": name in pinned, "readme_chars": len(readme), "readme": readme[:4000],
                         "course": bool(COURSE.search(name + " " + (r.get("description") or "")))})
    return {"user": user, "profile": prof, "repos": rows, "pinned": pinned, "profile_readme": profile_readme}


def findings(res: dict) -> list[str]:
    out, prof, repos = [], res["profile"], res["repos"]
    if not prof.get("name") or " " not in (prof.get("name") or ""):
        out.append("Set your full name on the profile (recruiters search by name).")
    if not prof.get("bio"):
        out.append("Add a one-line bio: school + graduation year + what you build.")
    if not res["profile_readme"]:
        out.append(f"Add a profile README (a public repo named {res['user']}/{res['user']} with a README.md).")
    for r in repos:
        if r["course"]:
            out.append(f"PUBLIC COURSE PROJECT: {r['name']}. Berkeley course policy usually forbids posting solutions; "
                       "make it private (Settings > Danger Zone > Change visibility).")
    if len(res["pinned"]) < 2:
        out.append("Pin 2-4 of your best repos (Customize your pins on your profile).")
    for r in repos:
        if not (r["pinned"] or r["days_since_push"] < 180):
            continue
        if not r["description"]:
            out.append(f"{r['name']}: add a one-line description (what it does + the main stack).")
        if not r["topics"]:
            out.append(f"{r['name']}: add 4-8 topics (languages, frameworks) so it shows up in searches.")
        if r["readme_chars"] < 600:
            out.append(f"{r['name']}: the README is short or missing; add what it does, a screenshot or demo, how to "
                       "run it, and the design decisions.")
    stale = [r["name"] for r in repos if r["days_since_push"] > 900 and not r["pinned"] and not r["course"]]
    if len(stale) >= 4:
        out.append(f"{len(stale)} old practice repos ({', '.join(stale[:5])}...) sit next to your real work. They're "
                   "fine to keep, but archive the ones you'd rather not discuss, and keep your pins on recent projects.")
    return out


WRITE_TASK = """GITHUB-TASK

Below are Ryan's pinned GitHub repos with their current READMEs. For each, write an improved README opening that a
recruiter reads in 30 seconds, using only facts from the EXPERIENCE BANK (never invent numbers, users, or
deployments; obey every "Do not claim"):
## <repo name>
- One-sentence summary (what it is, who it's for, main stack)
- "Highlights" (4-6 bullets with real numbers from the bank)
- "Design decisions" (3-5 bullets, each a decision + why, from the bank's interview stories and decision notes)
- What's missing that would help (a screenshot or GIF, a demo command, architecture diagram) as a short checklist
Keep Ryan's existing setup and usage sections; you are writing only the top part.

{repos}"""


def write_suggestions(cfg, claude, env, res: dict, model="sonnet") -> str:
    from .coach import run
    pinned = [r for r in res["repos"] if r["pinned"] and not r["course"]] or \
        sorted([r for r in res["repos"] if not r["course"]], key=lambda r: r["days_since_push"])[:3]
    body = "\n\n".join(f"=== {r['name']} ===\nDescription: {r['description']}\nTopics: {', '.join(r['topics'])}\n"
                       f"README:\n{r['readme'][:3500] or '(none)'}" for r in pinned)
    return run(cfg, claude, WRITE_TASK.format(repos=body), env, model)
