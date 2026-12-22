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
    s = s.lower().replace(r"\&", "&")
    return re.sub(r"[^a-z0-9+#&./ -]", " ", s)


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
        rep.latex_error = f"'{latex_cmd}' not found on PATH. Install MiKTeX or TeX Live (see README)."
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

    plain = latex_to_plain(b)
    for term in forbidden:
        if re.search(rf"(?<![A-Za-z]){re.escape(term)}(?![A-Za-z])", plain, re.I if term.islower() else 0):
            rep.errors.append(f"Forbidden term on resume: \"{term}\" (listed as not true / do-not-claim).")

    # Every skill must be traceable to the bank or a base resume.
    ncorpus = norm(corpus)
    missing = [t for t in skill_terms(tex) if norm(t).strip() not in ncorpus]
    if missing:
        rep.errors.append(f"Skills not found in experience_bank.md or the base resumes: {missing}. "
                          "Remove them, or use the exact wording the bank uses.")

    # Common tools Ryan doesn't have (AWS, Kafka, TypeScript...) must not appear anywhere unless the bank has them.
    from .fast import COMMON_TERMS
    lowplain = " " + plain.lower() + " "
    for t in COMMON_TERMS:
        if re.search(r"(?<![\w+#.])" + re.escape(t) + r"(?![\w+#])", lowplain) and \
                not re.search(r"(?<![\w+#.])" + re.escape(t) + r"(?![\w+#])", ncorpus):
            rep.errors.append(f"Tool or skill not in the bank: \"{t}\". Remove it (never claim tools Ryan hasn't used).")

    # Every number in the body must already exist somewhere in the bank/bases.
    corpus_nums = set(re.findall(r"\d+(?:\.\d+)?", corpus.replace(",", "")))
    nums = set(re.findall(r"\d+(?:\.\d+)?", plain.replace(",", "")))
    new = sorted(n for n in nums - corpus_nums if not re.fullmatch(r"20\d\d", n))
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


def check_cover(body: str, company: str, template: str, corpus: str, forbidden: list[str], workdir: Path,
                jobname: str, latex_cmd: str = "pdflatex", when: str = "") -> Report:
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
    if company and company.split()[0].lower() not in low:
        rep.errors.append(f"The letter never names {company}. Make it specific to this company and role.")
    if re.search(r"\[[^\]]*\]|<[^>]+>|TODO|XXX", body):
        rep.errors.append("Placeholder text left in the letter ([...], <...>, TODO).")
    if "\u2014" in body or "--" in body:
        rep.warnings.append("Em dash in the letter; use a comma, colon, or period instead.")
    corpus_nums = set(re.findall(r"\d+(?:\.\d+)?", corpus.replace(",", "")))
    new = sorted(n for n in set(re.findall(r"\d+(?:\.\d+)?", body.replace(",", ""))) - corpus_nums
                 if not re.fullmatch(r"20\d\d", n))
    if new:
        rep.errors.append(f"Numbers not found in experience_bank.md or base resumes: {new}.")
    for term in forbidden:
        if re.search(rf"(?<![A-Za-z]){re.escape(term)}(?![A-Za-z])", body, re.I if term.islower() else 0):
            rep.errors.append(f"Forbidden term in the letter: \"{term}\".")
    return rep
