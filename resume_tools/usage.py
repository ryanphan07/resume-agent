"""Token usage per stage, read from Claude Code's own session logs (projects/<this folder>/*.jsonl under
~/.claude, and under CLAUDE_CONFIG_DIR when that is set).

Each assistant message in those logs carries a usage block (input, cache writes, cache reads, output) and the model.
Sessions are grouped by what started them (tailoring, form filling, findjobs, ...), so you can see where the tokens
actually go and what one application costs.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

KINDS = [("answers + cover letters", r"WRITE-TASK"), ("custom tailoring (calls)", r"TAILOR-TASK|FIX-TASK"),
         ("recruiter review (call)", r"REVIEW-TASK"), ("referral / interview / strategy", r"REFERRAL-TASK|INTERVIEW-TASK|STRATEGY-TASK|THANKYOU-TASK|NEGOTIATE-TASK|LINKEDIN-TASK|STORIES-TASK|ASK-TASK"),
         ("outreach / style / github", r"OUTREACH-TASK|STYLE-TASK|GITHUB-TASK"), ("tailoring", r"/prepjob"), ("form filling", r"/nextjob|/apply"), ("findjobs", r"/findjobs"),
         ("recruiter replies (call)", r"REPLY-TASK"), ("checkinbox", r"/checkinbox"), ("track", r"/track"), ("updateresume", r"/update-resume")]


def log_folders() -> list[Path]:
    """Where Claude Code may have written logs. One project's sessions can be in both, depending on how it was started."""
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    bases = [Path(configured) / "projects"] if configured else []
    return bases + [Path.home() / ".claude" / "projects"]


def project_logs(root: Path) -> list[Path]:
    key = re.sub(r"[^A-Za-z0-9]", "-", str(root)).lower()
    dirs = [d for base in log_folders() if base.is_dir() for d in base.iterdir()
            if d.is_dir() and (d.name.lower() == key or d.name.lower().endswith(("resume-agent", "resume-agent-writer")))]
    return list({f.resolve(): f for d in dirs for f in d.rglob("*.jsonl")}.values())


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(c.get("text", "") for c in content if isinstance(c, dict))
    return ""


def read_session(path: Path) -> dict | None:
    msgs, first_user, start, sidechain = {}, "", None, False
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts = e.get("timestamp")
        if ts and not start:
            try:
                start = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            except ValueError:
                pass
        if e.get("isSidechain"):
            sidechain = True
        m = e.get("message") or {}
        if e.get("type") == "user" and not first_user:
            first_user = _text(m.get("content"))
        if e.get("type") == "assistant" and isinstance(m.get("usage"), dict) and m.get("model") != "<synthetic>":
            msgs[m.get("id") or e.get("uuid")] = (m.get("model", "?"), m["usage"])  # last chunk wins
    if not msgs:
        return None
    kind = "reviewer (subagent)" if sidechain or path.name.startswith("agent-") else "other (interactive)"
    for k, pat in KINDS:
        if re.search(pat, first_user):
            kind = k
            break
    return {"kind": kind, "start": start, "msgs": list(msgs.values())}


def family(model: str) -> str:
    m = model.lower()
    return "opus" if "opus" in m else "sonnet" if "sonnet" in m else "haiku" if "haiku" in m else model


def report(root: Path, days: int, applications: int, out=print) -> None:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    sessions = [s for s in (read_session(p) for p in project_logs(root)) if s and (not s["start"] or s["start"] >= since)]
    if not sessions:
        searched = " and ".join(dict.fromkeys(str(p) for p in log_folders()))
        out(f"No Claude Code session logs found for this folder in that period (searched {searched}).")
        return
    rows: dict[tuple[str, str], list[int]] = {}
    count: dict[str, int] = {}
    for s in sessions:
        count[s["kind"]] = count.get(s["kind"], 0) + 1
        for model, u in s["msgs"]:
            r = rows.setdefault((s["kind"], family(model)), [0, 0, 0, 0, 0])
            r[0] += u.get("input_tokens", 0) or 0
            r[1] += u.get("cache_creation_input_tokens", 0) or 0
            r[2] += u.get("cache_read_input_tokens", 0) or 0
            r[3] += u.get("output_tokens", 0) or 0
            r[4] += 1
    total = sum(sum(r[:4]) for r in rows.values()) or 1
    out(f"Claude Code usage in this folder, last {days} days ({len(sessions)} sessions, {applications} applications "
        f"recorded in that time). Tokens in thousands.\n")
    # Columns sized to the longest stage name, with a space before every column (v9.9: names over 22 characters
    # used to run into the model column, e.g. "referral / interview /opus").
    w = max(len("stage"), *(len(kind) for kind, _ in rows)) + 2
    out(f"  {'stage':{w}}{'model':8}{'sessions':>9}{'calls':>7}{'input':>9}{'cache wr':>10}{'cache rd':>10}{'output':>9}{'share':>7}")
    k = lambda n: f"{n / 1000:,.0f}"
    for (kind, fam), r in sorted(rows.items(), key=lambda kv: -sum(kv[1][:4])):
        out(f"  {kind:{w}}{fam[:7]:8}{count[kind]:>9}{r[4]:>7}{k(r[0]):>9}{k(r[1]):>10}{k(r[2]):>10}{k(r[3]):>9}"
            f"{100 * sum(r[:4]) / total:>6.0f}%")
    t = [sum(r[i] for r in rows.values()) for i in range(5)]
    out(f"  {'total':{w}}{'':8}{len(sessions):>9}{t[4]:>7}{k(t[0]):>9}{k(t[1]):>10}{k(t[2]):>10}{k(t[3]):>9}{100:>6}%")
    if applications:
        per = {}
        for (kind, fam), r in rows.items():
            per[fam] = per.get(fam, 0) + sum(r[:4])
        out("\n  Per application: " + ", ".join(f"{fam} {v / applications / 1000:,.0f}k" for fam, v in sorted(per.items())))
    else:
        out("\n  No applications were recorded in this window, so there is no per-application number. Run it again "
            "with --days covering a batch of applications (for example jobusage --days 14).")
    out("\nCache reads are the cheapest kind of input, but they still count toward plan limits, and Opus counts more "
        "than Sonnet, which counts more than Haiku. The biggest rows are where savings come from.")
