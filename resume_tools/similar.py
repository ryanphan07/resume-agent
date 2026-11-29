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


def terms_in(text: str, vocab: list[str]) -> set[str]:
    low = text.lower()
    found = set()
    for t in vocab:
        if re.search(r"(?<![\w+#])" + re.escape(t.lower()) + r"(?![\w+#])", low):
            found.add(t.lower())
    return found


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
