"""Find an earlier tailored resume worth starting from (saves tailoring work on repeat role types).

Deterministic and free: compares the skill terms (from the bank's Skills Inventory) that appear in two postings.
A previous resume is reused only if it was tailored from the same base, after that base was last changed (so it
never misses something new on the base), and it passed the checks (published).
"""

from __future__ import annotations

import re
from pathlib import Path

from .data import BASE_FILES, Config
from .store import Store

MIN_OVERLAP = 0.6   # Jaccard overlap of skill terms between the two postings
MIN_TERMS = 6       # postings with fewer recognizable skill terms are too vague to compare

# Skill names that are also everyday English words, mapped to the spelling the tool itself uses.
_AMBIGUOUS = {w.lower(): w for w in ("Go", "REST", "React", "Swift", "Spring", "Spark", "Rust", "Rails")}
# What may follow one of them where its capital letter proves nothing (the start of a sentence, line or list item).
_TOOL_NEXT = r"(?i:experience|developer|engineers?|services|framework|native|boot)\b"
_TOOL_FOLLOWS = re.compile(rf"[*_]*(?:[^\S\n]*(?:[,/;).]|\n|\Z)|[^\S\n]+{_TOOL_NEXT})")
_LINE_START = re.compile(r"(?:[\s*•‣▪●◦·–—>#|_\"'“‘(\[-]|\w{1,2}[.)]\s)*")
_SENTENCE_START = re.compile(r"(?:(?<!e\.g)(?<!i\.e)(?<!\bvs)[.!?…]|[•‣▪●◦])[\"'”’)\]\s*_]*\Z")
# "Label: React quickly ..." reads as a new sentence too: there, a lower-case word next makes it English.
_LABEL = re.compile(r":[\s*_]*\Z")
_ENGLISH_NEXT = re.compile(rf"[*_]*[^\S\n]+(?!{_TOOL_NEXT})(?!(?:and|or)\s+[A-Z])[a-z]")

_SEASON = r"(?i:summer|fall|autumn|winter)"
_YEAR = r"(?:(?:19|20)\d\d|['’]\d\d)"
_AND = r"(?:\s*(?:[/,&+|–—-]|(?i:or|and|to)\b))+\s*(?:(?i:early|late)\s+)?"
_SEASON_BEFORE = re.compile(rf"(?:\b{_SEASON}(?:\s*{_YEAR})?{_AND}|\b{_YEAR}\s+)\Z")
_SEASON_AFTER = re.compile(rf"[*_]*(?:\s*,?\s*(?:(?i:of)\s+)?{_YEAR}|[\s-]+(?i:semester|quarter|term|break)s?\b"
                           rf"|(?:\s*{_YEAR})?{_AND}{_SEASON}\b)")


def vocabulary(bank: str) -> list[str]:
    """Skill terms from the bank's Skills Inventory table (second column)."""
    terms: set[str] = set()
    in_table = False
    for line in bank.splitlines():
        if line.startswith("## Skills Inventory"):
            in_table = True
            continue
        if in_table and line.startswith("## "):
            break
        if in_table and line.startswith("|") and not line.startswith("|---") and "Category" not in line:
            cells = [c.strip() for c in line.strip("|").split("|")]
            if len(cells) >= 2:
                cell = re.sub(r"\([^)]*\)", "", cells[1])
                terms.update(t.strip() for t in cell.split(",") if 1 < len(t.strip()) < 40)
    return sorted(terms, key=len, reverse=True)


def _whole(pattern: str) -> str:
    return r"(?<![\w+#])" + pattern + r"(?![\w+#])"


def _means_tool(text: str, m: re.Match) -> bool:
    """Whether this capitalised everyday word is the tool. When unsure it is not: a missed skill only leaves a line's
    order as it was, a false one puts the wrong skill first."""
    before = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
    if m.group() == "Go" and re.match(r"[*_]*[\s-]+(?i:to)\b", text[m.end():]):
        return False
    if m.group() == "Spring" and (_SEASON_BEFORE.search(before) or _SEASON_AFTER.match(text, m.end())):
        return False
    if _LINE_START.fullmatch(before) or _SENTENCE_START.search(before):
        return bool(_TOOL_FOLLOWS.match(text, m.end()))
    return not (_LABEL.search(before) and _ENGLISH_NEXT.match(text, m.end()))


def names_term(text: str, term: str) -> bool:
    """Whether text (in its original case, with its line breaks) names the skill term."""
    key = " ".join(term.lower().split())
    tool = _AMBIGUOUS.get(key)
    if not tool:
        words = r"\s+".join(map(re.escape, key.split()))
        return re.search(_whole(words), text.lower()) is not None
    if tool == "Go" and re.search(_whole("golang"), text, re.I):
        return True
    return any(tool == "REST" or _means_tool(text, m) for m in re.finditer(_whole(tool), text))


def terms_in(text: str, vocab: list[str]) -> set[str]:
    return {t.lower() for t in vocab if names_term(text, t)}


def find_similar(cfg: Config, store: Store, job, base: str, bank: str, custom_only: bool = False,
                 min_overlap: float | None = None) -> tuple[Path, float, str] | None:
    """Best earlier tailored resume for this job, as (tex path, overlap, company), or None."""
    post = job.folder / "posting.md"
    if not post.exists():
        return None
    vocab = vocabulary(bank)
    mine = terms_in(post.read_text(encoding="utf-8", errors="replace"), vocab)
    if len(mine) < MIN_TERMS:
        return None
    base_file = cfg.data_dir / BASE_FILES[base]
    base_mtime = base_file.stat().st_mtime if base_file.exists() else 0
    best = None
    for meta in cfg.resumes_dir.glob("*/job.json"):
        other = store.load_job(meta.parent)
        if not other or other.id == job.id or (other.base or "") != base or "resume" not in other.steps:
            continue
        if custom_only and "+custom" not in (other.mode or ""):
            continue
        tex, opost = other.tex, other.folder / "posting.md"
        if not tex.exists() or not opost.exists() or tex.stat().st_mtime < base_mtime:
            continue
        theirs = terms_in(opost.read_text(encoding="utf-8", errors="replace"), vocab)
        if not theirs:
            continue
        overlap = len(mine & theirs) / len(mine | theirs)
        if overlap >= (min_overlap or MIN_OVERLAP) and (not best or overlap > best[1]):
            best = (tex, overlap, other.company)
    return best
