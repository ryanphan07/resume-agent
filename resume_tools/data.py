"""Load config.toml and Ryan's source files (bank, base resumes, answers, company rules)."""

from __future__ import annotations

import difflib
import os
import re
import sys
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass, field, fields
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

BASE_FILES = {"SWE": "ryan_resume_SWE.tex", "Data": "ryan_resume_data.tex", "AI": "ryan_resume_AI.tex"}

DEFAULT_FORBIDDEN = [
    "CompTIA", "Cybersecurity Certificate", "Chief Head Coordinator",
    "Spark", "Kafka", "Flink", "Scala", "TypeScript", "C++", "HTML", "CSS", "Bash",
    "fully offline",
    "AWS", "S3", "EC2", "IAM", "EKS", "SQLAlchemy", "Node.js", "Microservices", "(in progress)",
    "shipped to production", "code-signed",
]


_told: set[str] = set()
_listeners: list[list[str]] = []


@contextmanager
def listening():
    """Every mistake reported inside the block, also one that was already printed (selfcheck)."""
    heard: list[str] = []
    _listeners.append(heard)
    try:
        yield heard
    finally:
        _listeners.pop()


def _tell(msg: str) -> None:
    """Report a mistake in one of Ryan's files, once per process. stderr: hooks and commands may read stdout."""
    for heard in _listeners:
        if msg not in heard:
            heard.append(msg)
    if msg not in _told:
        _told.add(msg)
        print(f"resume-agent: {msg}", file=sys.stderr)


@dataclass
class Config:
    data_dir: Path = ROOT / "data"
    jobs_dir: Path = ROOT / "jobs"
    resumes_dir: Path = ROOT / "resumes"
    latex_cmd: str = "pdflatex"
    also_copy_to: str = ""  # optional extra folder for finished PDFs (e.g. "~/Downloads"); empty = off
    forbidden_terms: list[str] = field(default_factory=lambda: list(DEFAULT_FORBIDDEN))
    shot_budget: int = 12  # screenshots allowed per Claude session (resume_tools/shot_hook.py)
    # findjobs
    job_sources: list[str] = field(default_factory=lambda: [
        "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json"])
    use_sweeps: bool = True        # include jobs found by `sweep` (company boards, career sites, VC boards)
    sweep_minutes: float = 8       # time limit for one sweep
    # Extra lists in the same format, merged in and de-duplicated (set to [] to turn off).
    more_job_sources: list[str] = field(default_factory=lambda: [
        "https://raw.githubusercontent.com/vanshb03/New-Grad-2027/dev/.github/scripts/listings.json"])
    # Markdown-table job lists (GitHub READMEs), parsed the same way (set to [] to turn off).
    md_job_sources: list[str] = field(default_factory=lambda: [
        "https://raw.githubusercontent.com/speedyapply/2027-SWE-College-Jobs/main/NEW_GRAD_USA.md",
        "https://raw.githubusercontent.com/speedyapply/2027-AI-College-Jobs/main/NEW_GRAD_USA.md"])
    max_age_days: int = 30
    queue_target: int = 25
    queue_low: int = 5
    preferred_companies: list[str] = field(default_factory=list)
    # tiers
    custom_companies: list[str] = field(default_factory=list)  # always custom (plus preferred_companies)
    custom_model: str = "opus"     # drafts custom resumes for top-choice companies and jobs you mark (one-shot calls)
    gap_model: str = "sonnet"      # drafts custom resumes upgraded because the fast one missed skills
    review_model: str = "sonnet"   # recruiter review of every custom resume (deep: opus)
    custom_gap_min: int = 3
    autofill: bool = True          # kitpilot fills Greenhouse / Lever / Ashby forms in your browser (userscript)
    autofill_port: int = 8765
    unsupported_forms: str = "kit"  # sites autofill can't fill (Workday...): "kit" = you fill, "claude" = Claude fills
    watch_companies: list[str] = field(default_factory=list)  # report their openings; never queued, even if held
    show_resume: bool = True        # the Apply board opens the resume PDF with each form, to check before Submit
    auto_referral: bool = True     # night job drafts referral messages for big-tech jobs it custom-tailors
    daily_goal: int = 15           # kitpilot shows today's count against this (0 = off)
    reuse_custom: bool = True      # reuse a custom resume made for a near-identical posting (no Claude)
    reuse_min_overlap: float = 0.8
    night_custom: int = 10         # custom resumes the night job tailors per run (the rest happen at apply time)
    night_ahead: int = 15          # the night job uses Claude only for this many jobs at the front of the list (0 = all)
    # screening: skip postings with a hard disqualifier (2+ years required, MS/PhD required, clearance) before tailoring
    auto_skip_dealbreakers: bool = True
    check_open: bool = True             # skip postings that have closed (checked before any work)
    skip_while_interviewing: bool = True  # no new application at a company where you're mid-interview
    # v8.9
    priority_days: float = 3            # a top-choice company's posting this new jumps to the front of the job list
    auto_interviewprep: bool = True     # night job writes an interview brief when the inbox sees an interview stage
    research_stages: list[str] = field(default_factory=lambda: ["Technical", "Final"])  # briefs that get web research
    oa_language: str = "Python"         # language for mock online assessments (mock --type oa)
    practice_push: bool = True          # today's two practice problems to your phone each morning
    use_handshake: bool = True          # Handshake jobs you looked at (captured by the userscript) feed the job list
    use_alerts: bool = True             # job-alert emails (LinkedIn, Handshake, Berkeley lists...) feed the job list
    style_rebuild_after: int = 5        # rebuild the writing-style profile after this many edited answers
    github_user: str = "ryanphan07"
    # v9.0
    fresh_hours: float = 24             # a strong match posted this recently jumps the line and pings your phone
    fresh_min_score: float = 6.0        # "strong match" (about the top 40% of matches)
    sweep_every_hours: float = 3        # the hourly check sweeps company boards only this often
    min_fit: float = 5                  # local-model fit (0-10) below this never enters the job list automatically
    availability: list[str] = field(default_factory=lambda: ["Mon-Fri 13:00-17:00"])  # interview windows to offer
    timezone_label: str = "PT"
    discover_startups: bool = True      # weekly: find job boards of hiring YC startups in California
    board_port: int = 8767              # the Apply board's address: http://127.0.0.1:8767
    chat_model: str = "sonnet"          # the board's chat about one application
    consult_model: str = "sonnet"         # its chat about the whole job search
    board_model: str = "sonnet"           # its chat that changes the board's own code
    fact_model: str = "sonnet"          # adds one new fact to the bank from the board
    gemini_account: str = ""            # the Google account Gemini opens with (e.g. a school one); empty = the default


def _expand(v: str) -> Path:
    p = Path(os.path.expandvars(str(v))).expanduser()
    return p if p.is_absolute() else ROOT / p


# Field annotation -> what to call it in a message. The annotation decides, not the default's own type: several
# decimal settings have whole-number defaults (sweep_minutes: float = 8).
_EXPECTED = {"bool": "true or false", "int": "a whole number", "float": "a number", "str": "text in quotes",
             "list[str]": "a list of text", "Path": "a folder name that is not empty"}


def _typed(kind: str, v):
    """v as a setting of this kind, or None when it is the wrong type."""
    if kind == "Path":
        return _expand(v) if isinstance(v, str) and v.strip() else None
    if kind == "list[str]":
        v = [v] if isinstance(v, str) else v
        return v if isinstance(v, list) and all(isinstance(x, str) for x in v) else None
    types = {"bool": bool, "int": int, "float": (int, float), "str": str}[kind]
    # bool is a subclass of int, so it has to be ruled out for numbers
    return v if isinstance(v, types) and (kind == "bool" or not isinstance(v, bool)) else None


def _read_toml(path: Path) -> dict:
    """The settings file. A syntax error stops with the file and line: running on defaults could use the wrong folders."""
    text = path.read_text(encoding="utf-8")
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        at = re.search(r"\s*\(at (?:line (\d+), column \d+|end of document)\)$", str(e))
        line = int(at.group(1)) if at and at.group(1) else len(text.rstrip().splitlines())
        what = str(e)[:at.start()] if at else str(e)
        lines = text.splitlines()
        bad = lines[line - 1].strip() if 0 < line <= len(lines) else ""
        sys.exit(f"resume-agent: {path}, line {line}: {what}" + (f"\n    {bad}" if bad else "")
                 + "\nFix that line (notepad config.toml), then run the command again.")


def load_config(path: Path | None = None) -> Config:
    path = path or Path(os.environ.get("RESUME_AGENT_CONFIG", ROOT / "config.toml"))
    cfg = Config()
    if path.exists():
        raw = _read_toml(path)
        kinds = {f.name: f.type for f in fields(Config)}
        sections = (raw, *[v for v in raw.values() if isinstance(v, dict)])
        given = {k for section in sections for k in section}
        for section in sections:
            for k, v in section.items():
                if k not in kinds:
                    close = difflib.get_close_matches(k, list(kinds), 1, 0.8)
                    if not isinstance(v, dict) and close and close[0] not in given:
                        _tell(f'{path.name}: "{k}" is not a setting, did you mean "{close[0]}"?')
                    continue
                value = _typed(kinds[k], v)
                if value is None:
                    _tell(f'{path.name}: "{k}" should be {_EXPECTED[kinds[k]]}, so the default is used')
                    continue
                setattr(cfg, k, value)
    return cfg


@dataclass
class ProjectFiles:
    bank: str
    bases: dict[str, str]
    answers: str
    rules: str

    @property
    def corpus(self) -> str:
        """Text that counts as 'true for Ryan': the bank minus its do-not-claim/TODO parts, plus the base resumes."""
        return claimable(self.bank) + "\n" + "\n".join(self.bases.values())


_KL = Path(__file__).parent / "data" / "company_limits.md"
KNOWN_LIMITS = _KL.read_text(encoding="utf-8") if _KL.exists() else ""


def load_project(cfg: Config) -> ProjectFiles:
    d = cfg.data_dir
    read = lambda name: (d / name).read_text(encoding="utf-8") if (d / name).exists() else ""
    own = read("company_rules.md")
    return ProjectFiles(
        bank=read("experience_bank.md"),
        bases={k: read(f) for k, f in BASE_FILES.items()},
        answers=read("application_answers.md"),
        rules=own + "\n" + _shipped_limits(own),
    )


def _shipped_limits(own: str) -> str:
    """KNOWN_LIMITS without the lines for companies Ryan set his own cap or limit for. A block of his leaves the
    shipped line in: a block can end."""
    mine = [n for r in parse_rules(own) if r.kind != "block" for n in r.names]
    return "\n".join(line for line in KNOWN_LIMITS.splitlines()
                     if not any(same_company(n, m) for r in parse_rules(line) for n in r.names for m in mine))


def claimable(bank: str) -> str:
    out, skip = [], False
    for line in bank.splitlines():
        s = line.strip()
        if re.match(r"(?:-\s*)?(\*\*(Do not claim|TODO)|#+\s*Not true for me|#+\s*Demographics)", s, re.I):
            skip = True
            continue
        if skip and (s.startswith("**") or s.startswith("#") or s == "---"):
            skip = False
        if skip or (not s.startswith("|") and re.search(r"do not claim|do not put|\bTODO\b|never add|\bGPA\b", s, re.I)):
            continue
        out.append(line)
    return "\n".join(out)


# ------------------------------------------------------------------ company rules
@dataclass
class Rule:
    kind: str  # "block", "cap" (lifetime), or "limit" (max N per rolling `days`)
    names: list[str]
    until: date | None = None
    max: int = 0
    days: int = 0
    reason: str = ""


_RULE_WORDS = ("block", "cap", "limit")


def _meant_as_rule(line: str) -> bool:
    """A line parse_rules does not read that looks meant as a rule: "blok:" or "blocked:", bold, no dash, or
    "block Name" without a colon. Ordinary sentences and headings are not."""
    s = re.sub(r"\*\*|__|`", "", line).strip()
    s = re.sub(r"^(?:[-*+•]|\d{1,2}[.)])\s*", "", s)
    m = re.match(r"([A-Za-z]+)\b(\s*[:=]|\s+[-–—](?=\s)|)\s*(\w.*)$", s)
    if not m:
        return False
    word, sep, rest = m.group(1).lower(), m.group(2), m.group(3)
    if not (any(word.startswith(k) and len(word) <= len(k) + 3 for k in _RULE_WORDS)
            or difflib.get_close_matches(word, _RULE_WORDS, 1, 0.75)):
        return False
    words = rest.split()
    return bool(sep) or "|" in rest or len(words) <= 3 or (words[0][0].isupper() and len(words) <= 6)


def parse_rules(text: str) -> list[Rule]:
    """The block/cap/limit lines of a rules file. A rule that can't be read blocks its companies: a wrong skip costs
    one job until the line is fixed, a wrong application can't be taken back."""
    rules = []
    for line in text.splitlines():
        m = re.match(r"\s*[-*]\s*(block|cap|limit)\s*:\s*(.+)$", line, re.I)
        if not m:
            if re.match(r"\s*[-*]\s*(block|cap|limit)\b(?!\s*:).*\|", line, re.I):
                _tell(f"rule not applied, it needs a colon after the first word in company_rules.md: {line.strip()}")
            elif _meant_as_rule(line):
                _tell('rule not applied, so it blocks and limits nothing: write it as "- block: Company | why" in '
                      f"company_rules.md: {line.strip()}")
            continue
        kind, rest = m.group(1).lower(), m.group(2)
        parts = [p.strip() for p in rest.split("|")]
        names = [n.strip() for n in parts[0].split(",") if n.strip()]
        r = Rule(kind, names, reason=parts[-1] if len(parts) > 1 else "")
        readable = True
        for p in parts[1:]:
            f = re.match(r"(until|max|days)\s*:\s*(.*)$", p, re.I)
            if not f:
                continue
            key, v = f.group(1).lower(), f.group(2).strip()
            try:
                if key == "until":
                    r.until = None if v.lower() == "always" else date.fromisoformat(v)
                elif key == "max":
                    r.max = int(v)
                else:
                    r.days = int(v)
                    readable = readable and r.days >= 1
            except ValueError:
                readable = False
        if not readable or (kind != "block" and r.max < 1):
            why = f"rule not understood, fix this line in company_rules.md: {line.strip()}"
            _tell(why)
            r = Rule("block", names, reason=why)
        elif kind == "limit" and not r.days:
            r.days = 365
        rules.append(r)
    return rules


def company_key(s: str) -> str:
    s = re.sub(r"\(.*?\)|~~", "", (s or "").lower())
    s = re.sub(r"\b(the|inc|llc|corp|corporation|co|ltd|technologies|technology|labs|systems|group|holdings)\b\.?", "", s)
    return re.sub(r"[^a-z0-9]", "", s)


_SUFFIXES = {"the", "inc", "llc", "corp", "corporation", "co", "ltd", "technologies", "technology", "labs", "systems",
             "group", "holdings"}


def company_words(s: str) -> list[str]:
    s = re.sub(r"\(.*?\)|~~", "", (s or "").lower())
    return [w for w in re.findall(r"[a-z0-9]+", s) if w not in _SUFFIXES]


def same_company(a: str, b: str) -> bool:
    """Same employer? Equal names (ignoring case, punctuation, spacing, and suffixes like Inc or Labs), or the
    shorter name (4+ characters) spelled by whole consecutive words of the longer one: "Amazon" = "Amazon Web
    Services", "DoorDash" = "Door Dash Labs". Since v9.8 a name inside one word no longer counts, so "Meta" is not
    "Metabase" and the word "data" is not "Databricks"."""
    ka, kb = company_key(a), company_key(b)
    if not (ka and kb):
        return False
    if ka == kb:
        return True
    short, long_ = (a, b) if len(ka) <= len(kb) else (b, a)
    key = company_key(short)
    if len(key) < 4:
        return False
    words = company_words(long_)
    return any("".join(words[i:j]) == key for i in range(len(words)) for j in range(i + 1, len(words) + 1))
