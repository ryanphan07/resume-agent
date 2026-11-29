"""Check that everything git tracks is safe to publish.

Personal values (email, phone, GPA, address, ZIP) are read from data/application_answers.md at run time, so they never
have to be written into the repo themselves. Used by tools/go_public.ps1 and `python -m resume_tools publiccheck`.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

PERSONAL_PATHS = re.compile(r"^(data/|jobs/|resumes/|config\.toml$|google/clasp_project/|\.env$)")
SECRETS = [
    (re.compile(r"script\.google\.com/macros/s/AKfy[A-Za-z0-9_-]{20,}"), "a Google Sheet web-app URL"),
    (re.compile(r"\"token\"\s*:\s*\"[A-Za-z0-9_-]{16,}\""), "a saved token"),
    (re.compile(r"\bghp_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"), "a GitHub token"),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_-]{10,}"), "an Anthropic API key"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"), "a Google API key"),
    (re.compile(r"docs\.google\.com/spreadsheets/d/[A-Za-z0-9_-]{25,}"), "a Google Sheet link"),
    (re.compile(r"ntfy\.sh/(?!\{|<)[A-Za-z0-9_-]{12,}"), "a phone-alert topic"),
    (re.compile(r"[A-Za-z]:\\+Users\\+(?![<%$`{])[A-Za-z0-9._-]+"), "a Windows user folder path"),
]
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def personal_values(answers: Path) -> list[tuple[str, str, str]]:
    """(kind, value, how to match) from the answers file. Matching: 'text' (case-insensitive), 'digits', 'gpa'."""
    if not answers.exists():
        return []
    vals: list[tuple[str, str, str]] = []
    for line in answers.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^-\s*([^:]{2,80}):\s*(.+)$", line.strip())
        if not m:
            continue
        key, val = m.group(1).lower(), m.group(2)
        for e in EMAIL.findall(val):
            vals.append(("your email", e, "text"))
        if "phone" in key:
            d = re.sub(r"\D", "", val)[-10:]
            if len(d) == 10:
                vals.append(("your phone number", d, "digits"))
        if re.search(r"\bgpa\b", key):
            g = re.search(r"\d\.\d{1,2}", val)
            if g:
                vals.append(("your GPA", g.group(0), "gpa"))
        if re.search(r"street|address", key) and re.search(r"\d+\s+\w+", val):
            vals.append(("your address", re.split(r",|\(", val)[0].strip(), "text"))
        if re.search(r"\bzip\b|postal", key):
            z = re.search(r"\b\d{5}\b", val)
            if z:
                vals.append(("your ZIP code", z.group(0), "zip"))
    seen, out = set(), []
    for v in vals:
        if v[1].lower() not in seen:
            seen.add(v[1].lower())
            out.append(v)
    return out


def scan_text(name: str, text: str, personal) -> list[str]:
    found = []
    for i, line in enumerate(text.splitlines(), 1):
        low = line.lower()
        for rx, what in SECRETS:
            if rx.search(line):
                found.append(f"{name}:{i}: {what}")
        for kind, val, how in personal:
            hit = (how == "text" and val.lower() in low
                   or how == "digits" and val in re.sub(r"\D", "", line)
                   or how == "gpa" and "gpa" in low and re.search(rf"(?<![\d.]){re.escape(val)}(?![\d])", line)
                   or how == "zip" and re.search(rf"\b{val}\b", line) and re.search(r"zip|postal|address", low))
            if hit:
                found.append(f"{name}:{i}: {kind}")
    return found


def run(root: Path, answers: Path, staged: bool = False) -> list[str]:
    git = lambda *a: subprocess.run(["git", *a], cwd=root, capture_output=True, text=True, encoding="utf-8",
                                    errors="replace").stdout
    personal = personal_values(answers)
    problems: list[str] = []
    if staged:
        files = git("diff", "--cached", "--name-only", "--diff-filter=ACMR").split("\n")
        problems += [f"{f}: personal file (never commit it)" for f in files if f and PERSONAL_PATHS.search(f)]
        cur, added = "", {}
        for line in git("diff", "--cached", "-U0").splitlines():
            if line.startswith("+++ "):
                cur = line[6:] if line.startswith("+++ b/") else line[4:]
            elif line.startswith("+") and not line.startswith("+++"):
                added.setdefault(cur, []).append(line[1:])
        for f, lines in added.items():
            problems += [f"{f} (staged change): " + x.split(": ", 1)[1] for x in scan_text(f, "\n".join(lines), personal)]
        return problems
    for f in git("ls-files").split("\n"):
        if not f:
            continue
        if PERSONAL_PATHS.search(f):
            problems.append(f"{f}: personal file is tracked by git")
            continue
        p = root / f
        if p.suffix.lower() in {".pdf", ".png", ".jpg", ".gguf", ".zip"} or not p.is_file():
            continue
        problems += scan_text(f, p.read_text(encoding="utf-8", errors="replace"), personal)
    return problems


def cmd_publiccheck(a, cfg) -> int:
    root = Path(__file__).resolve().parent.parent
    answers = cfg.data_dir / "application_answers.md"
    probs = run(root, answers, staged=a.staged)
    if not answers.exists():
        print(f"(No {answers}: only secrets and paths were checked, not your email, phone, or GPA.)")
    if probs:
        print("Not safe to publish:")
        for p in probs:
            print("  " + p)
        raise SystemExit(1)
    print("Safe to publish: no personal files, contact details, GPA, or secrets in what git tracks"
          + (" (staged changes)." if a.staged else "."))
    return 0
