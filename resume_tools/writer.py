"""Written application answers ("Describe a project where...") and cover letters, in one small Claude call per job.

Cheap by design: one `claude -p` turn with no tools and a replaced system prompt (Ryan's rules + the experience bank,
kept identical between calls so it can be cached). The job-specific part (posting, the resume as sent, the questions)
goes in on stdin. Roughly 15-20k input tokens and 1-2k output per job, versus millions for a browser session.
Every answer and letter is checked on this PC (numbers must exist in the bank, no "Do not claim" terms, no cliches)
and retried once with the problems listed.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import checks
from .data import Config, load_project

MARK = "WRITE-TASK"  # first words of every request, so `jobusage` can count this stage
ESSAY = re.compile(r"^why\b|\b(describe|tell us|tell me|explain|why (do|are|would|this|our|us|the|you)|what (interests|excites|draws|"
                   r"motivates|makes you)|share (a|an|about)|walk us|give an example|example of|how would you|"
                   r"how have you|a time (when|you)|project|challenge|accomplish|proud|interest(ed)? in|"
                   r"anything else|additional information|cover letter)\b", re.I)
NOT_ESSAY = re.compile(r"salary|compensation|pronoun|gender|race|ethnic|veteran|disab|sponsor|authori[sz]|visa|"
                       r"linkedin|github|website|portfolio|url|phone|email|address|zip|city|start date|graduat|gpa|"
                       r"hear about|referr|relocat|previously (worked|employed)|consent|privacy|acknowledge|signature|"
                       r"legal name|preferred name|school|degree|discipline|transcript", re.I)

RULES = """You write job-application answers and cover letters for Ryan Phan, in his voice. He pastes them into the
form himself.

Hard rules:
- Use only facts in the EXPERIENCE BANK below and the RESUME AS SENT in the task. Never invent a project, tool,
  metric, title, date, team, or outcome. Every number you use must appear in the bank. Obey every "Do not claim",
  "Not true for me", and TODO note (a TODO is unknown, not true).
- First person, plain and specific, like a strong new grad writing to an engineer. No cliches or filler ("passionate",
  "excited to apply", "perfect fit", "results-driven", "I am writing to express", "To whom it may concern",
  "leverage", "synergy", "fast-paced"). No em dashes. No markdown, no bullet points unless the question asks for a list.
- Answer exactly what is asked. For "describe a project / a time when" questions, pick the single best-matching
  story from the bank (prefer its interview stories), then: the situation in one sentence, what Ryan did and how
  (concrete technical choices), the result with a real number, and one line tying it to this role. Say why the
  problem mattered (who it affected, the constraint, what broke) when the bank states it; never invent it.
- Length: obey any word or character limit in the question. Otherwise 90-170 words for long answers, 1-3 sentences
  for short "why" questions.
- Company-specific lines must come from the posting text in the task. Don't claim facts about the company that the
  posting doesn't state.
- Never mention GPA. Graduation: B.A. Computer Science, UC Berkeley, May 2027; available to start June 2027.

Cover letter (only when asked): under 200 words, three short paragraphs, body text only (no header, date, address,
greeting, or signature; the template adds "Dear Hiring Team" and the sign-off). (1) A specific reason for this
company and role, tied to what the posting says the team does. (2) Two or three of the posting's responsibilities
matched to Ryan's real work, with real numbers. (3) One concrete thing he'd like to discuss, plus May 2027
graduation and June 2027 start. Name the company. Must not read as reusable for another company.

Output format, nothing before or after:
=== ANSWER 1 ===
<answer to question 1>
=== ANSWER 2 ===
<answer to question 2>
(one block per question, numbered as in the task)
=== COVER LETTER ===
<letter body>   (only when the task asks for one)
"""


def writer_bank(text: str) -> str:
    """The bank with stories and facts, without what only resume tailoring uses (bullet variants, keyword angles,
    the synonym map) and without demographics."""
    text = re.sub(r"\n[-* ]*\*\*(Bullet variants[^*]*|Keyword angles[^*]*)\*\*.*?(?=\n[-* ]*\*\*[A-Z]|\n### |\n---|\n## |\Z)",
                  "\n", text, flags=re.S)
    text = re.sub(r"\n## (Demographics/Misc|Keyword Synonym Map)[^\n]*.*?(?=\n## |\Z)", "\n", text, flags=re.S)
    return re.sub(r"\n{3,}", "\n\n", text)


def essay_questions(form_questions: str, already: str = "") -> list[str]:
    """Written-answer questions from form_questions.md: long text, or 'why/describe/tell us' short text, minus the
    ones application_answers.md covers (contact, authorization, demographics...) and ones already drafted."""
    out = []
    for line in form_questions.splitlines():
        m = re.match(r"^- (?:\[required\] )?(.+?) \((long text|short text)[^)]*\)\s*$", line.strip())
        if not m:
            continue
        q, kind = m.group(1).strip(), m.group(2)
        if NOT_ESSAY.search(q) and not re.search(r"\b(describe|tell us|why)\b", q, re.I):
            continue
        if kind == "short text" and not ESSAY.search(q):
            continue
        if already and q[:50].lower() in already.lower():
            continue
        out.append(q)
    return out


def wants_cover(job_folder: Path) -> bool:
    qs = job_folder / "form_questions.md"
    if qs.exists() and re.search(r"Cover letter field:\s*YES", qs.read_text(encoding="utf-8"), re.I):
        return True
    post = job_folder / "posting.md"
    return post.exists() and bool(re.search(r"cover letter (is |are )?(required|mandatory)|(must|please) (include|submit|"
                                            r"attach|upload) a cover letter", post.read_text(encoding="utf-8"), re.I))


def _system_file(cfg: Config) -> Path:
    bank = writer_bank((cfg.data_dir / "experience_bank.md").read_text(encoding="utf-8"))
    from .style import block
    text = RULES + "\n\n=== EXPERIENCE BANK (the only source of facts) ===\n" + bank + block(cfg)
    from .oneshot import write_system
    return write_system(cfg.jobs_dir / "writer_system.md", text)


def _resume_text(job) -> str:
    if not job.pdf.exists():
        return ""
    import pdfplumber
    with pdfplumber.open(str(job.pdf)) as pdf:
        return "\n".join((pg.extract_text() or "") for pg in pdf.pages)


def _task(job, questions: list[str], cover: bool, fix: str = "") -> str:
    post = (job.folder / "posting.md").read_text(encoding="utf-8", errors="replace") if (job.folder / "posting.md").exists() else ""
    parts = [f"{MARK} for {job.company} | {job.role}", "", "=== POSTING ===", post[:9000], "",
             "=== RESUME AS SENT (stay consistent with it) ===", _resume_text(job), ""]
    if questions:
        parts.append("=== QUESTIONS (answer each) ===")
        parts += [f"{i}. {q}" for i, q in enumerate(questions, 1)]
    else:
        parts.append("=== QUESTIONS === none")
    parts.append("\n=== COVER LETTER === " + ("yes, write one" if cover else "no"))
    if fix:
        parts.append("\n=== FIX THESE PROBLEMS FROM YOUR LAST DRAFT ===\n" + fix)
    return "\n".join(parts)


def _call(claude: str, system: Path, task: str, model: str, effort: str, env: dict) -> str:
    from .oneshot import call
    return call(claude, system, task, model, effort, env)


def parse(text: str, n: int) -> tuple[list[str], str]:
    answers = [""] * n
    for m in re.finditer(r"=== ANSWER (\d+) ===\s*\n(.*?)(?=\n=== |\Z)", text, re.S):
        i = int(m.group(1)) - 1
        if 0 <= i < n:
            answers[i] = m.group(2).strip()
    c = re.search(r"=== COVER LETTER ===\s*\n(.*?)(?=\n=== |\Z)", text, re.S)
    return answers, (c.group(1).strip() if c else "")


# Text that speaks as the tool instead of as Ryan (from alecswang/please-hire-me, MIT).
LEAKS = [re.compile(p, re.I | re.M) for p in [
    r"\b(written|wrote|drafted|generated|created|composed|produced|prepared|polished|edited)\s+(with|by|using|via|through)"
    r"\s+(the\s+help\s+of\s+)?(an?\s+)?(ai|a\.i\.|chatgpt|gpt[\w.-]*|claude|gemini|copilot|llms?|language\s+models?|"
    r"(ai\s+)?assistants?|(ai\s+)?tools?|automation|agents?)\b",
    r"\bai[- ](generated|written|assisted|drafted|authored)\b", r"\b(as|i\s+am|i'm)\s+an?\s+(ai|language\s+model|llm|assistant)\b",
    r"\bthis\s+(letter|response|answer|cover\s+letter|text|draft)\s+(was|is|has\s+been)\b", r"\b(disclosure|disclaimer)\s*:",
    r"\b(here\s+is|here's)\s+(a|an|the|my|your)\b", r"^\s*(sure|certainly|of\s+course)[,!.]",
    r"\bi\s+hope\s+this\s+(helps|works)\b", r"\blet\s+me\s+know\s+if\b", r"\bfeel\s+free\s+to\s+(adjust|edit|tweak)\b",
    r"\bword\s+count\b", r"\(\s*\d+\s+words?\s*\)", r"\bnote\s*:", r"\bcover\s+letter\s*:",
    r"\*\*|^\s*#{1,6}\s|^\s*-{3,}\s*$|^\s*>\s"]]


def ai_policy(job) -> tuple[bool, list[str]]:
    """(the posting or form forbids AI-written answers or plants AI canaries, canary words)."""
    from .screen import ai_flags
    text = ""
    for f in ("posting.md", "form_questions.md"):
        p = job.folder / f
        if p.exists():
            text += p.read_text(encoding="utf-8", errors="replace") + "\n"
    canary, no_ai, words = ai_flags(text)
    return canary or no_ai, words


def check_answer(text: str, corpus: str, forbidden: list[str], canaries: list[str] | None = None) -> list[str]:
    """corpus = bank + base resumes (+ the posting, so the company's own numbers are allowed)."""
    problems = []
    nums = set(re.findall(r"\d+(?:\.\d+)?", corpus.replace(",", "")))
    new = sorted(n for n in set(re.findall(r"\d+(?:\.\d+)?", text.replace(",", ""))) - nums if not re.fullmatch(r"20\d\d", n))
    if new:
        problems.append(f"numbers not in the bank: {new}")
    for term in forbidden:
        if re.search(rf"(?<![A-Za-z]){re.escape(term)}(?![A-Za-z])", text, re.I if term.islower() else 0):
            problems.append(f'forbidden term "{term}"')
    low = text.lower()
    hits = [c for c in checks.COVER_CLICHES if c in low] + [w for w in checks.BUZZWORDS if re.search(rf"\b{re.escape(w)}\b", low)]
    if hits:
        problems.append(f"cliches: {hits}")
    if "—" in text:
        problems.append("em dash")
    leaks = [m.group(0).strip() for p in LEAKS for m in p.finditer(text)]
    if leaks:
        problems.append(f"speaks as a tool, not as Ryan: {leaks[:3]}")
    for w in canaries or []:
        if re.search(rf"\b{re.escape(w)}\b", text, re.I):
            problems.append(f'contains "{w}", a word the posting planted to catch AI-written answers')
    if not text.strip():
        problems.append("empty")
    return problems


def write(cfg: Config, claude: str, job, questions: list[str], cover: bool, env: dict, model: str = "sonnet",
          effort: str = "medium", log=print, force: bool = False) -> dict:
    """Draft answers (and a cover letter body). Checks on this PC; one retry with the problems listed.
    Returns {"answers": [(q, a)], "cover": str, "problems": [...], "limit": bool}."""
    blocked, canaries = ai_policy(job)
    if blocked and not force:
        return {"answers": [(q, "") for q in questions], "cover": "", "limit": False, "policy": True,
                "problems": ["The posting asks applicants not to use AI for written answers (or plants words to catch "
                             "AI-written ones): write these yourself."]}
    pf = load_project(cfg)
    post = job.folder / "posting.md"
    corpus = pf.corpus + "\n" + (post.read_text(encoding="utf-8", errors="replace") if post.exists() else "")
    system = _system_file(cfg)
    fix, answers, letter, problems = "", [], "", []
    for attempt in range(2):
        text = _call(claude, system, _task(job, questions, cover, fix), model, effort, env)
        if re.search(r"usage limit|rate limit|limit reached|out of usage|hit your limit", text, re.I) and "===" not in text:
            return {"answers": [], "cover": "", "problems": [text[:200]], "limit": True}
        answers, letter = parse(text, len(questions))
        problems = []
        for i, a in enumerate(answers):
            problems += [f"answer {i + 1}: {p}" for p in check_answer(a, corpus, cfg.forbidden_terms, canaries)]
        if cover:
            cp = check_answer(letter, corpus, cfg.forbidden_terms, canaries)
            if letter and job.company.split()[0].lower() not in letter.lower():
                cp.append(f"never names {job.company}")
            words = len(re.findall(r"[A-Za-z0-9'’-]+", letter))
            if words > 200:
                cp.append(f"{words} words; keep it under 200")
            problems += [f"cover letter: {p}" for p in cp]
        if not problems:
            break
        fix = "\n".join(f"- {p}" for p in problems)
        if attempt == 0:
            log(f"   Fixing: {'; '.join(problems)[:200]}")
    failed = {q: "; ".join(p.split(": ", 1)[1] for p in problems if p.startswith(f"answer {i}: "))
              for i, q in enumerate(questions, 1)}
    return {"answers": list(zip(questions, answers)), "cover": letter, "problems": problems, "limit": False,
            "policy": False, "failed": {q: why for q, why in failed.items() if why}}


def save_answers(job, pairs: list[tuple[str, str]]) -> None:
    """Add drafts under '## Draft form answers' in notes.md (the kit and the form-filling session read them)."""
    notes = job.folder / "notes.md"
    text = notes.read_text(encoding="utf-8") if notes.exists() else f"# Notes: {job.company} | {job.role}\n"
    block = "\n".join(f"### {q}\n{a}\n" for q, a in pairs if a)
    if not block:
        return
    m = re.search(r"^## Draft form answers\s*$", text, re.M)
    if m:
        nxt = re.search(r"^## ", text[m.end():], re.M)
        at = m.end() + (nxt.start() if nxt else len(text) - m.end())
        text = text[:at].rstrip() + "\n\n" + block + "\n" + text[at:]
    else:
        text = text.rstrip() + "\n\n## Draft form answers\n" + block
    notes.write_text(text, encoding="utf-8")


def drafted(job) -> str:
    notes = job.folder / "notes.md"
    if not notes.exists():
        return ""
    m = re.search(r"^## Draft form answers\s*$(.*?)(?=^## |\Z)", notes.read_text(encoding="utf-8"), re.M | re.S)
    return m.group(1) if m else ""
