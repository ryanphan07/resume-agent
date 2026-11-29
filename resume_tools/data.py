"""Load config.toml and Ryan's source files (bank, base resumes, answers, company rules)."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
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


@dataclass
class Config:
    data_dir: Path = ROOT / "data"
    jobs_dir: Path = ROOT / "jobs"
    resumes_dir: Path = ROOT / "resumes"
    latex_cmd: str = "pdflatex"
    name_prefix: str = "Ryan_Phan"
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
    auto_referral: bool = True     # night job drafts referral messages for big-tech jobs it custom-tailors
    daily_goal: int = 15           # kitpilot shows today's count against this (0 = off)
    reuse_custom: bool = True      # reuse a custom resume made for a near-identical posting (no Claude)
    reuse_min_overlap: float = 0.8
    night_custom: int = 10         # custom resumes the night job tailors per run (the rest happen at apply time)  # fast resume misses this many of your skills the posting asks for -> upgrade to custom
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


def _expand(v: str) -> Path:
    p = Path(os.path.expandvars(str(v))).expanduser()
    return p if p.is_absolute() else ROOT / p


def load_config(path: Path | None = None) -> Config:
    path = path or Path(os.environ.get("RESUME_AGENT_CONFIG", ROOT / "config.toml"))
    cfg = Config()
    if path.exists():
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        for section in (raw, *[v for v in raw.values() if isinstance(v, dict)]):
            for k, v in section.items():
                if isinstance(v, dict) or not hasattr(cfg, k):
                    continue
                setattr(cfg, k, _expand(v) if k.endswith("_dir") else v)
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
    return ProjectFiles(
        bank=read("experience_bank.md"),
        bases={k: read(f) for k, f in BASE_FILES.items()},
        answers=read("application_answers.md"),
        rules=read("company_rules.md") + "\n" + KNOWN_LIMITS,
    )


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


def parse_rules(text: str) -> list[Rule]:
    rules = []
    for line in text.splitlines():
        m = re.match(r"\s*-\s*(block|cap|limit):\s*(.+)$", line)
        if not m:
            continue
        kind, rest = m.groups()
        parts = [p.strip() for p in rest.split("|")]
        names = [n.strip() for n in parts[0].split(",") if n.strip()]
        r = Rule(kind, names, reason=parts[-1] if len(parts) > 1 else "")
        for p in parts[1:]:
            if p.startswith("until:"):
                v = p.split(":", 1)[1].strip()
                r.until = None if v == "always" else date.fromisoformat(v)
            elif p.startswith("max:"):
                r.max = int(p.split(":", 1)[1])
            elif p.startswith("days:"):
                r.days = int(p.split(":", 1)[1])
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
