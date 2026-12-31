"""What Claude gets to see of the experience bank: a small part that is the same for every call, plus the facts that fit.

The bank grows with every finished project (63,000 tokens on Dec 22, 106,000 on Dec 30, 2026), and every call carried all
of it. Now one system prompt file serves every one-shot task, so a night pays for it once per model and not once per
kind of task. It holds the short entries whole and, of the long ones, what a call always needs: what it is, the approved
bullets, the tools, and every "Do not claim". The other facts and stories of long entries are picked per job by a script
(`facts_for`) and go into the task. The checks on this PC still read the whole bank, so nothing true is refused.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path

from .data import Config

LONG = 18_000  # characters: an entry above this keeps only the parts in ALWAYS
ROOM = 14_000  # characters of picked facts in one task
ALWAYS = re.compile(r"\*\*(What it|How I built|Why I had|Dates|Status|Public repo|Tools|Scale|Use rule|Parked work|Ideas discussed|"
                    r"Bullet variants|Tailoring rules|Do not claim|Keyword angles|TODO)", re.I)
DROP = re.compile(r"## (Demographics/Misc|Resume Agent config)", re.I)
OFF_RESUMES = re.compile(r"\*\*Use rule:\*\*\s*(record|background) only", re.I)
WORD = re.compile(r"[a-z][a-z0-9+#.]*[a-z0-9+#]|\bc\b")
PLAIN = set("the and for with that this from are was were has have had not but you your our their they who what when which will would "
            "can could into over than then them its out all any one two more most also about after before each other only just "
            "work working team teams role experience years job company using used use build built new including across well strong "
            "ability skills engineer engineering software help join looking".split())


def _blocks(text: str) -> list[str]:
    """The bank cut at its ## and ### headings."""
    return re.split(r"\n(?=##{1,2} )", text)


def _parts(block: str) -> list[str]:
    """One entry cut at its bold labels (**Facts / Metrics: ...**)."""
    return re.split(r"\n(?=\*\*[A-Z])", block)


def split(text: str) -> tuple[str, list[tuple[str, str, str]]]:
    """(the part every call gets, [(entry, label, one fact or story)] of what was left out)."""
    keep, rest, dropped = [], [], False
    for block in _blocks(text):
        if block.startswith("## "):  # its ### subsections go with it
            dropped = bool(DROP.match(block))
        if dropped:
            continue
        parts, title = _parts(block), block.split("\n", 1)[0].strip("# ").split(" | ")[0]
        if OFF_RESUMES.search(block):  # never on a resume: its rule stays, its facts are for forms he fills himself
            keep.append("\n".join([parts[0], *[p for p in parts[1:] if re.match(r"\*\*(Use rule|What it is|Do not claim)", p)]])
                        if len(block) > 4000 else block)
            continue
        kept = [parts[0]]
        for part in parts[1:]:
            story = re.match(r"\*\*Interview stor", part)
            if ALWAYS.match(part) or not story and len(block) <= LONG:
                kept.append(part)
                continue
            head, _, body = part.partition("\n")
            label = head.strip("* ").split(":**")[0].rstrip("*: ")
            if ":**" in head or "** " in head:
                body = head.split("**", 2)[-1] + "\n" + body
            rest += [(title, label, one.strip()) for one in re.split(r"\n(?=[-*] )", body) if one.strip()]
        if len(kept) < len(parts):
            kept.append("(More facts about this one are in the task when they fit the job.)")
        keep.append("\n".join(kept))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(keep)), rest


def _words(text: str) -> set[str]:
    return {w for w in WORD.findall(text.lower()) if w not in PLAIN and len(w) > 1 or w == "c"}


def facts_for(text: str, about: str, room: int = ROOM) -> str:
    """The left-out facts that share the most telling words with `about` (a posting, a form's questions), in the bank's
    order. Rare words count more, and a long story is not preferred only for being long."""
    _, rest = split(text)
    if not rest:
        return ""
    has = [_words(f"{label} {fact}") for _, label, fact in rest]
    often, want = Counter(w for words in has for w in words), _words(about)
    score = [sum(math.log(1 + len(rest) / often[w]) for w in words & want) / math.sqrt(8 + len(words)) for words in has]
    chosen, size = set(), 0
    for i in sorted(range(len(rest)), key=lambda i: (-score[i], i)):
        if not score[i]:
            break
        if size + len(rest[i][2]) <= room:
            chosen.add(i)
            size += len(rest[i][2])
    out, last = [], None
    for i in sorted(chosen):
        title, label, fact = rest[i]
        if (title, label) != last:
            out.append(f"[{title}: {label}]")
            last = (title, label)
        out.append(fact)
    return "\n".join(out)


def section(cfg: Config, about: str, room: int = ROOM) -> str:
    """The picked facts as a part of a task, or ''."""
    p = cfg.data_dir / "experience_bank.md"
    found = facts_for(p.read_text(encoding="utf-8"), about, room) if p.exists() else ""
    return f"=== MORE FROM THE EXPERIENCE BANK (true facts that fit this job; the same rules hold) ===\n{found}\n" if found else ""


def system_text(cfg: Config) -> str:
    from . import coach, style, tailor, writer
    core, _ = split((cfg.data_dir / "experience_bank.md").read_text(encoding="utf-8"))
    return "\n\n".join([
        "You do one task at a time for Ryan Phan's job applications. The first word of the task names it. Follow only the rules "
        "of that task below. In them, EXPERIENCE BANK means the bank at the end and the part of it that the task quotes. "
        "Ryan's writing style, when it is given, also holds for every task that writes words he sends (WRITE-TASK, emails, "
        "messages), but not for resumes.",
        "=== RULES FOR TAILOR-TASK, FIX-TASK AND REVIEW-TASK ===\n" + tailor.RULES + "\n" + tailor.playbook(),
        "=== RULES FOR WRITE-TASK ===\n" + writer.RULES,
        "=== RULES FOR EVERY OTHER TASK ===\n" + coach.RULES,
        *([style.block(cfg).strip()] if style.block(cfg) else []),
        "=== EXPERIENCE BANK (the only source of facts) ===\n" + core])


def system_file(cfg: Config) -> Path:
    """One file for every one-shot task, so they all share one prompt cache."""
    from . import oneshot
    return oneshot.write_system(cfg.jobs_dir / "claude_system.md", system_text(cfg))


def outline(text: str) -> str:
    """Every heading and label of the bank with its line numbers and size, so a session reads only what it changes."""
    lines = text.split("\n")
    marks = [i for i, line in enumerate(lines) if re.match(r"##{1,2} |\*\*[A-Z]", line)]
    out = []
    for i, end in zip(marks, marks[1:] + [len(lines)]):
        name = lines[i].strip() if lines[i].startswith("#") else "    " + re.match(r"\*\*([^*]*)", lines[i]).group(1)
        out.append(f"{i + 1:5}-{end:<5} {len(chr(10).join(lines[i:end])):6}  {name[:110]}")
    return "lines       chars\n" + "\n".join(out)


def places(text: str) -> list[str]:
    """The entries a fact can go under, by name."""
    return [b.split("\n", 1)[0][4:].strip() for b in _blocks(text) if b.startswith("### ")]


def add_fact(text: str, place: str, fact: str, day: str) -> str:
    """The bank with one more fact under this entry, in his words, at the end of its first list of facts."""
    fact = " ".join(fact.split())
    lines = text.split("\n")
    start = next((i for i, line in enumerate(lines) if line.startswith("### ") and line[4:].strip() == place), None)
    if start is None or not fact:
        raise ValueError("no such entry" if fact else "nothing to add")
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"##{1,2} |---", lines[i])), len(lines))
    head = next((i for i in range(start + 1, end) if lines[i].startswith("**Facts")), None)
    stop = next((i for i in range((head or end) + 1, end) if lines[i].startswith("**")), end)
    new = f"- {fact} (Ryan, {day})"
    while stop > start + 1 and not lines[stop - 1].strip():
        stop -= 1
    return "\n".join(lines[:stop] + ([new] if head is not None else ["", "**Facts / Metrics**", new]) + lines[stop:])
