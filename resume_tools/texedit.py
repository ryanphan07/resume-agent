"""Structured, content-only edits to a Jake's-template resume.

The resume is read as entries (one per Experience / Projects / Leadership heading) with numbered bullets, plus the
Technical Skills lines. Edits come in as plain text and are escaped here, so neither Claude nor the fast tier ever
writes LaTeX or touches the preamble and macros.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .checks import latex_to_plain

SECTIONS = ("Experience", "Projects", "Leadership")
PREFIX = {"Experience": "E", "Projects": "P", "Leadership": "L"}


@dataclass
class Entry:
    id: str                 # E1, P2, L1
    section: str
    title: str              # plain heading text (company or project name and role/tech)
    start: int              # offset of the first character after "\resumeItemListStart\n"
    end: int                # offset of "\resumeItemListEnd" (start of its line's indentation)
    indent: str
    bullets: list[tuple[str, str]] = field(default_factory=list)  # (bullet id, raw LaTeX inside \resumeItem{...})


def _braced(s: str, i: int) -> tuple[str, int]:
    """s[i] == '{': return (inside, index after the closing brace)."""
    depth, j = 0, i
    while j < len(s):
        c = s[j]
        if c == "\\":
            j += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return s[i + 1:j], j + 1
        j += 1
    raise ValueError("unbalanced braces")


def _items(block: str) -> list[str]:
    out, i = [], 0
    while True:
        k = block.find("\\resumeItem{", i)
        if k < 0:
            return out
        inner, i = _braced(block, k + len("\\resumeItem"))
        out.append(inner)


def entries(tex: str) -> list[Entry]:
    out: list[Entry] = []
    heads = [(m.start(), m.group(1)) for m in re.finditer(r"\\section\{([^}]*)\}", tex)]
    for n, (pos, name) in enumerate(heads):
        if name not in SECTIONS:
            continue
        stop = heads[n + 1][0] if n + 1 < len(heads) else len(tex)
        k = 0
        for m in re.finditer(r"\\resumeItemListStart[ \t]*\n(.*?)^([ \t]*)\\resumeItemListEnd", tex[pos:stop], re.S | re.M):
            k += 1
            before = tex[pos:pos + m.start()]
            hm = list(re.finditer(r"\\resume(?:Subheading|ProjectHeading)", before))
            head = latex_to_plain(before[hm[-1].start():]) if hm else ""
            eid = f"{PREFIX[name]}{k}"
            e = Entry(eid, name, head.strip()[:160], pos + m.start(1), pos + m.start(2), m.group(2) + "  ")
            e.bullets = [(f"{eid}.{i}", b) for i, b in enumerate(_items(m.group(1)), 1)]
            out.append(e)
    return out


def plain_to_tex(s: str) -> str:
    """Plain text (as Claude or the bank writes it) to safe LaTeX for a \\resumeItem."""
    s = s.strip().replace("~", "about ").replace("about  ", "about ")
    s = re.sub(r"\s+", " ", s)
    s = s.replace("\\", "")
    for a, b in (("&", r"\&"), ("%", r"\%"), ("$", r"\$"), ("#", r"\#"), ("_", r"\_")):
        s = re.sub(r"(?<!\\)" + re.escape(a), lambda _m, b=b: b, s)
    s = s.replace("{", "").replace("}", "")
    s = re.sub(r'"([^"]+)"', r"``\1''", s)
    s = s.replace("\u201c", "``").replace("\u201d", "''").replace("\u2019", "'")
    s = re.sub(r"(\d)\s*[–-]\s*(\d)", r"\1--\2", s)
    s = s.replace("\u2014", ", ").replace("\u2013", "--")
    return s.rstrip(".")


def plain(raw_tex: str) -> str:
    return latex_to_plain(raw_tex).replace("``", '"').replace("''", '"').strip()


def outline(tex: str) -> str:
    """What Claude sees: entries with numbered bullets in plain text, then the skills lines."""
    lines = []
    for e in entries(tex):
        lines.append(f"[{e.id}] {e.section}: {e.title}")
        lines += [f"  {bid}: {plain(b)}" for bid, b in e.bullets]
    lines.append("[SKILLS]")
    lines += [f"  {k}: {v}" for k, v in skills(tex).items()]
    return "\n".join(lines)


def set_bullets(tex: str, plan: dict[str, list[str]]) -> tuple[str, list[str]]:
    """plan: {entry id: [item, ...]} where an item is an existing bullet id ("E1.3") or new plain text.
    Entries not in the plan are unchanged. An id works only in its own entry, once. Returns (tex, problems)."""
    ents = entries(tex)
    known = {e.id for e in ents}
    problems = [f"unknown entry {k}" for k in plan if k not in known]
    owner = {bid: e.id for e in ents for bid, _ in e.bullets}
    for e in sorted(ents, key=lambda x: -x.start):  # edit from the end so offsets stay valid
        if e.id not in plan:
            continue
        own, used = dict(e.bullets), set()
        new = []
        for item in plan[e.id] or []:
            item = str(item).strip()
            if re.fullmatch(r"[EPL]\d+\.\d+", item):
                if item not in owner:
                    problems.append(f"unknown bullet id {item}")
                elif item not in own:
                    problems.append(f"bullet {item} belongs to {owner[item]}, not {e.id}; left out")
                elif item in used:
                    problems.append(f"bullet {item} is used twice in {e.id}; second use left out")
                else:
                    used.add(item)
                    new.append(own[item])
            elif item:
                new.append(plain_to_tex(item))
        if not new:
            problems.append(f"{e.id} would have no bullets; kept as it was")
            continue
        body = "".join(f"{e.indent}\\resumeItem{{{b}}}\n" for b in new)
        tex = tex[:e.start] + body + tex[e.end:]
    return tex, problems


def skills(tex: str) -> dict[str, str]:
    sec = tex[tex.index("\\section{Technical Skills}"):] if "\\section{Technical Skills}" in tex else ""
    return {latex_to_plain(k).strip(): v.replace("\\&", "&").strip()
            for k, v in re.findall(r"\\textbf\{([^}]*)\}\{:\s*(.*?)\}\s*(?:\\\\)?\s*$", sec, re.M)}


def set_skills(tex: str, lines: dict[str, str]) -> tuple[str, list[str]]:
    """Replace the items of existing skills lines (labels can't be added or renamed)."""
    problems = []
    start = tex.index("\\section{Technical Skills}")
    sec = tex[start:]
    have = skills(tex)
    for label, items in (lines or {}).items():
        if label not in have:
            problems.append(f"unknown skills line {label!r}")
            continue
        body = re.sub(r"\s+", " ", str(items)).strip().rstrip(".")
        body = re.sub(r"(?<!\\)&", r"\\&", body).replace("%", r"\%").replace("~", "")
        lab = re.escape(label.replace("&", "\\&"))
        sec, n = re.subn(rf"(\\textbf\{{{lab}\}}\{{:\s*)(.*?)(\}}\s*(?:\\\\)?\s*$)",
                         lambda m: m.group(1) + body + m.group(3), sec, count=1, flags=re.M)
        if not n:
            problems.append(f"couldn't edit skills line {label!r}")
    return tex[:start] + sec, problems


# ------------------------------------------------------------------ the bank's approved bullet variants
def bank_variants(bank: str) -> dict[str, list[tuple[str, str]]]:
    """{bank entry heading: [(angle, variant text), ...]} from every '**Bullet variants...**' block."""
    out: dict[str, list[tuple[str, str]]] = {}
    for sec in re.split(r"\n(?=### )", bank):
        m = re.match(r"### ([^\n]+)", sec)
        if not m:
            continue
        head = m.group(1).split("|")[0].strip()
        for bm in re.finditer(r"\*\*Bullet variants:?\s*([^*\n]*)\*\*[^\n]*\n((?:[ \t]*- [^\n]*\n?)+)", sec):
            angle = bm.group(1).strip() or "general"
            for line in bm.group(2).splitlines():
                t = line.strip()[2:].strip()
                if t:
                    out.setdefault(head, []).append((angle, t))
    return out


def _sig(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if len(w) > 3}


def match_entry(title: str, heads: list[str]) -> str | None:
    """Bank heading for a resume entry title ("GoFundMe", "Maneframe: AI Lion Dance Commentator", ...)."""
    t = _sig(title)
    best, score = None, 0.0
    for h in heads:
        hs = _sig(h)
        if not hs:
            continue
        sc = len(t & hs) / len(hs)
        if sc > score:
            best, score = h, sc
    return best if score >= 0.5 else None


def overlap(a: str, b: str) -> float:
    sa, sb = _sig(a), _sig(b)
    return len(sa & sb) / max(1, min(len(sa), len(sb)))
