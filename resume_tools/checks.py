"""Compile a resume and enforce the hard rules in code, not just in the prompt.

Every rule here comes from the project instructions. The agent gets the report
back after each compile and must reach zero errors before it can finish.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber

from .data import _SUFFIXES, same_company

ALLOWED_SECTIONS = ["Education", "Experience", "Projects", "Leadership", "Technical Skills"]
BEGIN = r"\begin{document}"


@dataclass
class Report:
    compiled: bool = False
    pages: int = 0
    overfull: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    latex_error: str = ""
    pdf_path: Path | None = None
    text: str = ""
    coverage: tuple[int, int] | None = None

    @property
    def ok(self) -> bool:
        return self.compiled and not self.errors

    def render(self) -> str:
        out = [f"COMPILED: {self.compiled} | pages: {self.pages} | Overfull warnings: {self.overfull}"
               + (f" | keyword coverage: {self.coverage[0]}/{self.coverage[1]}" if self.coverage else "")]
        if self.latex_error:
            out.append("LATEX ERROR:\n" + self.latex_error)
        if self.errors:
            out.append("ERRORS (must fix before finishing):")
            out += [f"  - {e}" for e in self.errors]
        if self.warnings:
            out.append("WARNINGS (fix if you can without hurting content):")
            out += [f"  - {w}" for w in self.warnings]
        out.append("RESULT: PASS" if self.ok else "RESULT: FAIL")
        return "\n".join(out)


# ------------------------------------------------------------------ helpers
def preamble(tex: str) -> str:
    """Everything between \\documentclass and \\begin{document}, comments stripped."""
    pre = tex.split(BEGIN, 1)[0]
    pre = pre[pre.find(r"\documentclass"):]
    return "\n".join(line.split("%", 1)[0].rstrip() for line in pre.splitlines() if line.split("%", 1)[0].strip())


def body(tex: str) -> str:
    return tex.split(BEGIN, 1)[1] if BEGIN in tex else tex


def strip_comments(s: str) -> str:
    return re.sub(r"(?<!\\)%.*", "", s)


def latex_to_plain(s: str) -> str:
    s = strip_comments(s)
    s = s.replace(r"\%", "%").replace(r"\$", "$").replace(r"\&", "&").replace("--", "-")
    s = re.sub(r"\\[a-zA-Z]+\*?", " ", s)
    s = re.sub(r"[{}$|\\]", " ", s)
    return re.sub(r"\s+", " ", s)


def norm(s: str) -> str:
    s = s.lower().replace(r"\&", "&").replace(r"\#", "#")
    return re.sub(r"[^a-z0-9+#&./ -]", " ", s)


def skill_text(corpus: str) -> str:
    """The corpus as skills are looked up in it: without the base resumes' preambles and comment lines, whose LaTeX
    (column specs such as {l r}) would otherwise count as skills."""
    s = re.sub(r"\\documentclass.*?\\begin\{document\}", " ", corpus, flags=re.S)
    return norm(re.sub(r"(?m)^\s*%.*$", " ", s))


def has_term(term: str, text: str) -> bool:
    """term as whole words in text (both already normalised): "Java" isn't in "javascript", "C" isn't in "c++",
    "JS" isn't in "node.js", and a one-letter skill such as "R" isn't in "r-squared" either."""
    words = term.split()
    if not words:
        return True
    edge = "a-z0-9+#&" + ("-" if len(term.strip()) == 1 else "")
    pat = (rf"(?<![{edge}])(?<![a-z0-9]\.)" + r"\s+".join(map(re.escape, words)) + rf"(?![{edge}])(?!\.[a-z0-9])")
    return bool(re.search(pat, text))


# "Spring 2026" and "spring semester" are a season, not the Spring framework. Only "spring" is read this way.
SPRING_SEASON = re.compile(r"(?<![\w+#.-])spring(?=\s+(?:(?:of\s+)?20\d\d|semester|quarter|term)(?![\w-]))")


def unknown_tools(text: str, truth: str) -> list[str]:
    """Common tools (fast.COMMON_TERMS) that text names and truth (normalised) doesn't have."""
    from .fast import COMMON_TERMS
    low = SPRING_SEASON.sub(" ", " " + text.lower() + " ")
    truth = SPRING_SEASON.sub(" ", truth)  # a season in the bank doesn't back the framework either
    pats = [(t, re.compile(r"(?<![\w+#.])" + re.escape(t) + r"(?![\w+#])")) for t in COMMON_TERMS]
    return [t for t, pat in pats if pat.search(low) and not pat.search(truth)]


# What may stand directly before a year the bank lacks: a month (short or long, with or without a dot) or a season.
DATE_WORD = re.compile(r"\b(?:(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
                       r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
                       r"|spring|summer|fall|autumn|winter)\s+$", re.I)


def unsupported_numbers(text: str, truth: str) -> list[str]:
    """The numbers in text that truth (the bank and base resumes) doesn't have. A year (20xx) that truth lacks is
    accepted only as part of a date, directly after a month or season."""
    have = set(re.findall(r"\d+(?:\.\d+)?", truth.replace(",", "")))
    plain = re.sub(r"(?<=\d),(?=\d)", "", text)  # "2,048" is one number; "May, 2000 users" keeps its comma
    new = {m.group(0) for m in re.finditer(r"\d+(?:\.\d+)?", plain)
           if m.group(0) not in have
           and not (re.fullmatch(r"20\d\d", m.group(0)) and DATE_WORD.search(plain[:m.start()]))}
    return sorted(new)


def _brace_args(s: str, pos: int, n: int) -> list[str] | None:
    """The n {...} arguments starting at pos (braces may nest), or None when they aren't all there."""
    args = []
    for _ in range(n):
        m = re.compile(r"\s*\{").match(s, pos)
        if not m:
            return None
        depth, pos = 1, m.end()
        while pos < len(s) and depth:
            if s[pos - 1] != "\\":
                depth += {"{": 1, "}": -1}.get(s[pos], 0)
            pos += 1
        if depth:
            return None
        args.append(s[m.end():pos - 1])
    return args


def headings(tex: str) -> list[tuple[str, tuple[str, str, str] | None]]:
    """[(section, (title, employer, dates))] for each entry under Experience and Education; None for one that can't
    be read. Argument order is the template's: Experience {title}{dates}{employer}{location}, Education
    {school}{location}{degree}{dates}."""
    out: list[tuple[str, tuple[str, str, str] | None]] = []
    parts = re.split(r"\\section\{([^}]*)\}", strip_comments(tex))

    def clean(x: str) -> str:
        return re.sub(r"\s*[-\u2013\u2014]\s*", "-", latex_to_plain(x)).strip()

    for sec, content in zip(parts[1::2], parts[2::2]):
        if sec not in ("Experience", "Education"):
            continue
        employer = ""
        for m in re.finditer(r"\\resume(SubSub|Sub)heading(?![A-Za-z])", content):
            sub = m.group(1) == "SubSub"  # a second role at the employer above: {title}{dates}
            args = _brace_args(content, m.end(), 2 if sub else 4)
            if args is None:
                out.append((sec, None))
                continue
            if sub:
                title, dates = args
            elif sec == "Experience":
                title, dates, employer = args[:3]
            else:
                employer, title, dates = args[0], args[2], args[3]
            out.append((sec, (clean(title), clean(employer), clean(dates))))
    return out


def heading_problems(tex: str, truth: str) -> list[str]:
    """Each Experience and Education entry of tex must have the title, employer and dates of an entry in truth
    (the base resumes)."""
    base: dict[str, list[tuple[str, str, str]]] = {}
    for sec, entry in headings(truth):
        if entry:
            base.setdefault(sec, []).append(entry)

    def show(e: tuple[str, str, str]) -> str:
        return '"' + " | ".join(e) + '"'

    def fold(e) -> list[str]:
        return [x.casefold() for x in e]

    problems = []
    for sec, entry in headings(tex):
        known = base.get(sec, [])
        if entry is None:
            problems.append(f"Couldn't read a heading under {sec}, so it can't be compared with the base resumes. "
                            "Copy the heading from a base resume.")
        elif not any(fold(entry) == fold(k) for k in known):
            near = max(known, key=lambda k: sum(a == b for a, b in zip(fold(entry), fold(k))), default=None)
            problems.append(f"{sec} title, employer or dates differ from the base resumes. This resume: {show(entry)}; "
                            f"closest base entry: {show(near) if near else 'none'}. Use the base resume's wording.")
    return problems


def split_top(s: str) -> list[str]:
    """Split on commas that are not inside parentheses."""
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [x.strip() for x in out if x.strip()]


def skill_terms(tex: str) -> list[str]:
    sec = re.search(r"\\section\{Technical Skills\}(.*?)\\end\{itemize\}", tex, re.S)
    if not sec:
        return []
    terms = []
    for _, items in re.findall(r"\\textbf\{([^}]*)\}\{:\s*(.*?)\}\s*(?:\\\\|\n\s*\}\})", sec.group(1), re.S):
        for item in split_top(items):
            m = re.match(r"(.*?)\((.*)\)\s*$", item)
            if m:
                terms.append(m.group(1).strip())
                terms += split_top(m.group(2))
            else:
                terms.append(item)
    return [t.replace(r"\&", "&").strip() for t in terms if t.strip()]


# ------------------------------------------------------------------ compile
def compile_tex(tex: str, workdir: Path, jobname: str, latex_cmd: str = "pdflatex") -> Report:
    workdir.mkdir(parents=True, exist_ok=True)
    src = workdir / f"{jobname}.tex"
    src.write_text(tex, encoding="utf-8")
    rep = Report()
    exe = shutil.which(latex_cmd)
    if not exe:
        rep.latex_error = f"'{latex_cmd}' not found on PATH. Install MiKTeX or TeX Live (setup.ps1 installs MiKTeX)."
        return rep
    if Path(exe).stem.lower() == "tectonic":
        cmd = [exe, "--keep-logs", "--chatter", "minimal", src.name]
    else:
        cmd = [exe, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", src.name]
    try:
        proc = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, timeout=180,
                              encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        rep.latex_error = "LaTeX timed out (180 s). On MiKTeX, the first run may be installing packages: run it once by hand."
        return rep
    log_path = workdir / f"{jobname}.log"
    log = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else proc.stdout
    pdf = workdir / f"{jobname}.pdf"
    if proc.returncode != 0 or not pdf.exists():
        errs = [ln for ln in log.splitlines() if ln.startswith("!") or ".tex:" in ln]
        rep.latex_error = "\n".join(errs[:12]) or (proc.stdout + proc.stderr)[-1500:]
        return rep
    rep.compiled, rep.pdf_path = True, pdf
    rep.overfull = len(re.findall(r"Overfull \\hbox", log))
    return rep


# ------------------------------------------------------------------ PDF checks
def pdf_checks(rep: Report) -> None:
    with pdfplumber.open(rep.pdf_path) as pdf:
        rep.pages = len(pdf.pages)
        rep.text = "\n".join(p.extract_text(x_tolerance=1.5) or "" for p in pdf.pages)
        page = pdf.pages[0]
        lines = page.extract_text_lines(strip=True, x_tolerance=1.5)
        tight = page.extract_text_lines(strip=True, x_tolerance=3)

    if rep.pages != 1:
        rep.errors.append(f"Resume is {rep.pages} pages; it must be exactly 1. Cut or tighten the weakest content.")
    if rep.overfull:
        rep.errors.append(f"{rep.overfull} Overfull \\hbox warning(s): a line runs past the margin. Reword that line.")

    # Group lines into bullets: a line starting with a bullet glyph opens one; a
    # following line indented to the bullet's text column continues it.
    bullets: list[list[dict]] = []
    cur: list[dict] | None = None
    for ln in lines:
        t = ln["text"]
        if t.startswith("•"):
            cur = [ln]
            bullets.append(cur)
        elif cur is not None and abs(ln["x0"] - (cur[0]["x0"] + 8.6)) < 3 and ln["top"] - cur[-1]["top"] < 14:
            cur.append(ln)
        else:
            cur = None
    for b in bullets:
        first = b[0]["text"].lstrip("• ")[:60]
        if len(b) >= 3:
            rep.errors.append(f"Bullet runs {len(b)} lines (max 2): \"{first}...\"")
        if len(b) >= 2:
            last_words = b[-1]["text"].split()
            if len(last_words) <= 2:
                rep.errors.append(f"Orphan line (last line has only {len(last_words)} word(s): \"{b[-1]['text']}\") in bullet \"{first}...\". "
                                  "Lengthen the bullet to fill the second line or trim it to one line.")
            elif len(last_words) <= 4:
                rep.warnings.append(f"Short last line ({len(last_words)} words: \"{b[-1]['text']}\") in \"{first}...\"")
    # Lines packed so tightly that a parser at default spacing (pdfplumber's x_tolerance=3, like many ATS
    # extractors) glues words together, hiding them from recruiter keyword search.
    glued = [w for ln in tight for w in ln["text"].split()
             if len(w) >= 28 and not re.search(r"https?://|github\.com|linkedin\.com|@", w)]
    for w in glued[:3]:
        rep.errors.append(f"ATS: words run together at default parser spacing (\"{w[:60]}\"). That line is packed "
                          "too tightly; shorten it a little so the spaces survive extraction.")
    # A Technical Skills line that wraps leaves a short tail (no "Label:") on its own line.
    if "Technical Skills" in rep.text:
        for ln in rep.text.split("Technical Skills", 1)[1].splitlines():
            t = ln.strip()
            if t and ":" not in t and len(t.split()) <= 3:
                rep.errors.append(f"Technical Skills line wraps, leaving \"{t}\" alone on a line. Shorten that skills line.")
    if "~" in rep.text:
        rep.errors.append('Found "~" in the PDF text. Write "about" instead (tilde extracts badly in ATS).')
    ats_checks(rep)


MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"


def ats_checks(rep: Report) -> None:
    """Simulate what an ATS parser extracts: contact fields, section headers, date formats, file size."""
    lines = [l.strip() for l in rep.text.splitlines() if l.strip()]
    if not lines or not lines[0].startswith("Ryan Phan"):
        rep.errors.append("ATS: the first extracted line isn't the name 'Ryan Phan'. Keep the header block unchanged.")
    for label, pat in (("email", r"[\w.+-]+@[\w-]+\.[\w.]+"), ("phone", r"\(\d{3}\)\s*\d{3}-\d{4}")):
        if not re.search(pat, "\n".join(lines[:3])):
            rep.errors.append(f"ATS: no {label} found in the header text.")
    for h in ("Education", "Experience", "Technical Skills"):
        if h not in lines:
            rep.errors.append(f"ATS: section header '{h}' isn't extracted as its own line.")
    odd = sorted({m.group(0) for l in lines for m in [re.search(r"\b(?:Spring|Summer|Fall|Winter)\s+20\d\d$", l)] if m})
    if odd:
        rep.warnings.append(f"(low priority) Date written as a season {odd}; parsers read 'Mon YYYY' most reliably. "
                            "Only change it if Ryan confirms the months.")
    ranges = re.findall(rf"{MONTH} 20\d\d\s*[–-]\s*(?:{MONTH} 20\d\d|Present)", rep.text)
    if len(ranges) < 3:
        rep.warnings.append("ATS: expected 'Mon YYYY – Mon YYYY' date ranges on Education/Experience lines; found few.")
    if rep.pdf_path and rep.pdf_path.stat().st_size > 2_500_000:
        rep.errors.append("PDF is over 2.5 MB; Greenhouse can't parse files that large.")


def keyword_coverage(rep: Report, keywords: list[str]) -> None:
    if not keywords or not rep.text:
        return
    flat = re.sub(r"\s+", " ", rep.text)
    missing = [k for k in keywords if not re.search(rf"(?<![A-Za-z]){re.escape(k)}(?![A-Za-z])", flat, re.I)]
    rep.coverage = (len(keywords) - len(missing), len(keywords))
    if missing:
        rep.warnings.append(f"Targeted keywords not on the page ({rep.coverage[0]}/{rep.coverage[1]} present): {missing}. "
                            "Add each one Ryan truly has, using the posting's wording; drop it from --keywords if he doesn't.")


# ------------------------------------------------------------------ source checks
def source_checks(rep: Report, tex: str, base_tex: str, corpus: str, forbidden: list[str],
                  keywords: list[str] | None = None) -> None:
    b = strip_comments(body(tex))

    if preamble(tex) != preamble(base_tex):
        rep.errors.append("The preamble/macros differ from the base resume. Edit content only; restore the preamble exactly.")

    secs = re.findall(r"\\section\{([^}]*)\}", b)
    bad = [s for s in secs if s not in ALLOWED_SECTIONS]
    if bad:
        rep.errors.append(f"Non-standard section heading(s): {bad}. Allowed: {ALLOWED_SECTIONS}.")
    for need in ("Education", "Experience", "Technical Skills"):
        if need not in secs:
            rep.errors.append(f"Missing required section: {need}.")

    exp = re.search(r"\\section\{Experience\}(.*?)(?:\\section|\\end\{document\})", b, re.S)
    if exp:
        first = re.search(r"\\resumeSubheading\s*\{(.*?)\}\s*\{.*?\}\s*\{(.*?)\}", exp.group(1), re.S)
        if first and "GoFundMe" not in first.group(0):
            rep.errors.append("GoFundMe must be the first entry under Experience.")

    for head in re.findall(r"\\resumeProjectHeading\s*\{(.*?)\}\{[^}]*\}\s*\n", b, re.S):
        if ("161" in head or "Secure Encrypted" in head) and "\\href" in head:
            rep.errors.append("The CS 161 project heading has a link. Never link a repo for the CS 161 project.")

    if re.search(r"\bGPA\b", b):
        rep.errors.append("GPA appears on the resume. Remove it.")
    if re.search(r"(?<!\\)~|\\textasciitilde|\\sim\b", b):
        rep.errors.append('Found "~" (or \\sim) in the source. Write "about" instead.')

    rep.errors += heading_problems(tex, corpus + "\n" + base_tex)

    plain = latex_to_plain(b)
    for term in forbidden:
        if re.search(rf"(?<![A-Za-z]){re.escape(term)}(?![A-Za-z])", plain, re.I if term.islower() else 0):
            rep.errors.append(f"Forbidden term on resume: \"{term}\" (listed as not true / do-not-claim).")

    # Every skill must be traceable to the bank or a base resume.
    ncorpus = skill_text(corpus)
    missing = [t for t in skill_terms(tex) if not has_term(norm(t).strip(), ncorpus)]
    if missing:
        rep.errors.append(f"Skills not found in experience_bank.md or the base resumes: {missing}. "
                          "Remove them, or use the exact wording the bank uses.")

    # Common tools Ryan doesn't have (AWS, Kafka, TypeScript...) must not appear anywhere unless the bank has them.
    for t in unknown_tools(plain, ncorpus):
        rep.errors.append(f"Tool or skill not in the bank: \"{t}\". Remove it (never claim tools Ryan hasn't used).")

    # Every number in the body must already exist somewhere in the bank/bases.
    new = unsupported_numbers(plain, corpus)
    if new:
        rep.errors.append(f"Numbers not found in experience_bank.md or base resumes: {new}. "
                          "Never invent metrics; ask the user instead.")

    # Keyword stuffing: no keyword more than 3 times in bullets (tech lists in headings and Skills are structural).
    bullet_text = " ".join(x for entries in section_items(tex).values() for e in entries for x in e)
    for kw in keywords or []:
        n = len(re.findall(rf"(?<![A-Za-z]){re.escape(kw)}(?![A-Za-z])", bullet_text, re.I))
        if n > 3:
            rep.warnings.append(f"Keyword \"{kw}\" appears {n} times in bullets (aim for at most 2-3).")

    # Rough line-length guess, only without a PDF (compile failed): with one, pdf_checks has counted the real lines.
    for item in [] if rep.compiled else re.findall(r"\\resumeItem\{(.*?)\}\s*\n", b):
        n = len(latex_to_plain(item).strip())
        if n > 235:
            rep.warnings.append(f"Bullet is about {n} chars; likely 3 lines (2 lines hold about 230): \"{latex_to_plain(item)[:50].strip()}...\"")


BUZZWORDS = [
    # Phrases recruiters cite as filler or as signs of unedited AI writing (see guide/resume_playbook.md).
    "results-driven", "detail-oriented", "team player", "self-starter", "passionate", "go-getter",
    "synergy", "cutting-edge", "innovative", "dynamic", "seamless", "seamlessly", "leverage", "leveraged",
    "leveraging", "spearheaded", "utilize", "utilized", "utilizing", "robust and scalable", "world-class",
    "best-in-class", "proven track record", "hard-working", "fast-paced", "eager to", "committed to delivering",
]
WEAK_OPENERS = ["Responsible", "Worked", "Helped", "Assisted", "Participated", "Involved", "Tasked", "Was", "Contributed"]


def section_items(tex: str) -> dict[str, list[list[str]]]:
    """{section: [[bullets of entry 1], [bullets of entry 2], ...]} for bullet sections."""
    out: dict[str, list[list[str]]] = {}
    b = strip_comments(body(tex))
    parts = re.split(r"\\section\{([^}]*)\}", b)
    for name, content in zip(parts[1::2], parts[2::2]):
        if name not in ("Experience", "Projects", "Leadership"):
            continue
        entries = []
        for block in re.split(r"\\resumeItemListStart", content)[1:]:
            block = block.split("\\resumeItemListEnd")[0]
            entries.append([latex_to_plain(x).strip() for x in re.findall(r"\\resumeItem\{(.*?)\}\s*\n", block, re.S)])
        out[name] = entries
    return out


def style_checks(rep: Report, tex: str) -> None:
    secs = section_items(tex)
    bullets = [x for entries in secs.values() for e in entries for x in e]
    plain = " ".join(bullets)
    hits = sorted({w for w in BUZZWORDS if re.search(rf"\b{re.escape(w)}\b", plain, re.I)})
    if hits:
        rep.warnings.append(f"Filler/AI-tell words: {hits}. Replace with the concrete thing done.")
    weak = [x[:50] for x in bullets if x.split(" ", 1)[0] in WEAK_OPENERS]
    if weak:
        rep.warnings.append(f"Bullets with weak openers (start with a strong action verb instead): {weak}")
    verbs: dict[str, int] = {}
    for x in bullets:
        v = x.split(" ", 1)[0]
        verbs[v] = verbs.get(v, 0) + 1
    rep_verbs = {v: n for v, n in verbs.items() if n > 2}
    if rep_verbs:
        rep.warnings.append(f"Opening verb used more than twice: {rep_verbs}. Vary them (e.g. Designed, Shipped, Cut, Automated, Led) "
                            "where the bank's facts support it.")
    no_num = [x[:50] for x in bullets if not re.search(r"\d", x)]
    if bullets and len(no_num) > len(bullets) // 2:
        rep.warnings.append(f"{len(no_num)} of {len(bullets)} bullets have no number; recruiters skim for results. "
                            f"Where the bank has a real metric, use it: {no_num[:3]}")
    if re.search(r"---|\u2014", strip_comments(body(tex))):
        rep.warnings.append("Em dash found; recruiters read heavy em-dash use as an AI tell. Use a comma, colon, or semicolon.")
    for name, entries in secs.items():
        for e in entries:
            if len(e) > 6:
                rep.warnings.append(f"{name}: an entry has {len(e)} bullets (recruiter guidance: 3-6 per role, strongest first).")


def check_resume(tex: str, base_tex: str, corpus: str, forbidden: list[str], workdir: Path,
                 jobname: str, latex_cmd: str = "pdflatex", keywords: list[str] | None = None) -> Report:
    rep = compile_tex(tex, workdir, jobname, latex_cmd)
    if rep.compiled:
        pdf_checks(rep)
    source_checks(rep, tex, base_tex, corpus, forbidden, keywords)
    style_checks(rep, tex)
    keyword_coverage(rep, keywords or [])
    return rep


# ------------------------------------------------------------------ cover letters
COVER_CLICHES = [
    "i am writing to", "i'm writing to", "excited to apply", "express my interest", "perfect fit", "dear sir or madam",
    "to whom it may concern", "i believe i would be", "thank you for your consideration", "look forward to hearing",
    "great fit", "dream job", "hit the ground running", "wear many hats",
]


def latex_escape(t: str) -> str:
    rep = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
           "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    t = "".join(rep.get(ch, ch) for ch in t)
    t = re.sub(r'"([^"]*)"', r"``\1''", t)
    return t.replace("\u2014", "---").replace("\u2013", "--")


def render_cover(template: str, body: str, company: str, greeting: str = "Dear Hiring Team,",
                 recipient: str = "", when: str = "") -> str:
    paras = [latex_escape(p.strip()) for p in re.split(r"\n\s*\n", body.strip()) if p.strip()]
    rec = latex_escape(recipient or f"{company} Hiring Team").replace("\n", r"\\ ")
    return (template.replace("%%DATE%%", latex_escape(when))
            .replace("%%RECIPIENT%%", rec)
            .replace("%%GREETING%%", latex_escape(greeting))
            .replace("%%BODY%%", "\n\n".join(paras)))


def _words(s: str) -> list[str]:
    return re.findall(r"[^\W_]+", re.sub(r"\(.*?\)|~~", " ", s or ""))


def _found(words: list[str], name: list[str]) -> list[int]:
    """Where name appears in words as consecutive whole words. A word the name capitalises must be capitalised
    ("meta-analysis" doesn't name Meta), except "the"."""
    def same(w: str, n: str) -> bool:
        return w.lower() == n.lower() and (not n[0].isupper() or w[0].isupper() or n.lower() == "the")

    return [i for i in range(len(words) - len(name) + 1) if all(map(same, words[i:i + len(name)], name))]


def _short_names(name: list[str]) -> list[tuple[int, int]]:
    """(start, end) slices of a company name's words: whole, and without a leading "The" or legal endings (the
    words data.same_company ignores)."""
    start = 1 if len(name) > 1 and name[0].lower() == "the" else 0
    end = len(name)
    while end - 1 > start and name[end - 1].lower() in _SUFFIXES:
        end -= 1
    return [(i, j) for i in sorted({0, start}) for j in range(len(name), end - 1, -1)]


def _posting_drops(posting: list[str], name: list[str], i: int, j: int) -> bool:
    """Does the posting itself use name[i:j], without the words cut from each side?"""
    head, tail = [w.lower() for w in name[:i]], [w.lower() for w in name[j:]]
    low = [w.lower() for w in posting]
    return any((not head or low[max(0, k - len(head)):k] != head)
               and (not tail or low[k + j - i:k + j - i + len(tail)] != tail)
               for k in _found(posting, name[i:j]))


def company_problems(letter: str, company: str, posting: str = "", others=(), truth: str = "") -> list[str]:
    """A cover letter must name its company, and no other company from the job or applied list (others) unless the
    posting or the bank (truth) names it too."""
    words, post, known, name = _words(letter), _words(posting), _words(truth), _words(company)
    problems = []
    if name and not any(_found(words, name[i:j]) and ((i, j) == (0, len(name)) or _posting_drops(post, name, i, j))
                        for i, j in _short_names(name)):
        problems.append(f"The letter never names {company}. Write the company's whole name (a legal ending only drops "
                        "if the posting drops it) and make the letter specific to this company and role.")
    for other in others:
        o = _words(other)
        if not o or same_company(other, company):
            continue
        forms = [o[i:j] for i, j in _short_names(o)]
        if any(_found(words, f) for f in forms) and not any(_found(post, f) or _found(known, f) for f in forms):
            problems.append(f"The letter names another company, {other}, which neither this posting nor the bank "
                            "mentions. Check the letter is for this job.")
    return problems


def check_cover(body: str, company: str, template: str, corpus: str, forbidden: list[str], workdir: Path,
                jobname: str, latex_cmd: str = "pdflatex", when: str = "", posting: str = "",
                others=()) -> Report:
    tex = render_cover(template, body, company, when=when)
    rep = compile_tex(tex, workdir, jobname, latex_cmd)
    if rep.compiled:
        with pdfplumber.open(rep.pdf_path) as pdf:
            rep.pages = len(pdf.pages)
            rep.text = "\n".join(p.extract_text() or "" for p in pdf.pages)
        if rep.pages != 1:
            rep.errors.append(f"Cover letter is {rep.pages} pages; keep it to one.")
    words = len(re.findall(r"[A-Za-z0-9'’-]+", body))
    if words > 250:
        rep.errors.append(f"Cover letter body is {words} words; keep it under 200 (hard limit 250).")
    elif words > 200:
        rep.warnings.append(f"Cover letter body is {words} words; aim for under 200.")
    if words < 60:
        rep.warnings.append(f"Cover letter body is only {words} words; three short paragraphs work better.")
    low = body.lower()
    hits = [c for c in COVER_CLICHES if c in low] + [w for w in BUZZWORDS if re.search(rf"\b{re.escape(w)}\b", low)]
    if hits:
        rep.errors.append(f"Generic or cliche phrasing recruiters tune out: {hits}. Say the specific thing instead.")
    rep.errors += company_problems(body, company, posting, others, corpus)
    if re.search(r"\[[^\]]*\]|<[^>]+>|TODO|XXX", body):
        rep.errors.append("Placeholder text left in the letter ([...], <...>, TODO).")
    if "\u2014" in body or "--" in body:
        rep.warnings.append("Em dash in the letter; use a comma, colon, or period instead.")
    posted_years = set(re.findall(r"(?<!\d)20\d\d(?!\d)", posting))  # "your 2027 new grad program"
    new = [n for n in unsupported_numbers(body, corpus) if n not in posted_years]
    if new:
        rep.errors.append(f"Numbers not found in experience_bank.md or base resumes: {new}.")
    not_posted = unknown_tools(body, norm(posting))
    tools = [t for t in unknown_tools(body, skill_text(corpus)) if t in not_posted]
    if tools:
        rep.errors.append(f"Tools not in the bank or the posting: {tools}. Remove them.")
    for term in forbidden:
        if re.search(rf"(?<![A-Za-z]){re.escape(term)}(?![A-Za-z])", body, re.I if term.islower() else 0):
            rep.errors.append(f"Forbidden term in the letter: \"{term}\".")
    return rep
