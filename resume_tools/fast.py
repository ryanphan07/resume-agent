"""Fast tier: adapt a pre-built archetype resume to one posting on this PC, with no Claude usage.

Archetypes are full resumes built once from the bases (every line from the experience bank) and checked like any
other resume. Per job this module:
  1. picks the archetype that fits the posting (job family from the title or findjobs, then skill-term overlap),
  2. moves the posting's terms to the front of each Technical Skills line and the coursework line,
  3. reorders bullets within each Experience/Projects entry by how many posting terms they mention (the first
     bullet of each entry stays first, since it introduces the entry),
  4. swaps up to 3 bullets for approved variants from the bank that match the posting better (each swap kept only
     if the resume still passes every check: one page, no orphan lines, numbers in the bank...),
  5. compiles and runs every resume check; if the adapted version fails, it falls back to the archetype as is,
  6. writes notes.md (terms covered, terms you have but this resume doesn't show, gaps) and keywords.json.
Nothing is reworded by this module: every line is either from the archetype or an approved variant from the bank.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from .data import Config, load_project
from .similar import names_term, terms_in, vocabulary
from . import texedit
from .store import write_atomic


@dataclass
class Archetype:
    name: str
    path: str          # relative to data/
    family: str        # SWE | Data | AI
    title: str         # regex on the job title that strongly suggests this archetype
    terms: tuple       # posting terms that pull toward it
    label: str


ARCHETYPES = [
    Archetype("swe_backend", "ryan_resume_SWE.tex", "SWE", r"backend|back-end|software engineer|developer|swe\b|api",
              ("python", "go", "rest", "api", "fastapi", "postgresql", "sql", "backend", "distributed", "services",
               "microservices", "scalable", "java"), "SWE: backend / general"),
    Archetype("swe_infra", "archetypes/swe_infra.tex", "SWE",
              r"infra|platform|devops|site reliability|\bsre\b|cloud|production engineer|reliability|systems engineer",
              ("kubernetes", "docker", "terraform", "helm", "ci/cd", "linux", "infrastructure", "platform", "reliability",
               "observability", "opentelemetry", "monitoring", "devops", "deployment", "cloud", "on-call", "sre"),
              "SWE: infrastructure / platform"),
    Archetype("swe_fullstack", "archetypes/swe_fullstack.tex", "SWE", r"full[ -]?stack|front[ -]?end|web|product engineer|ui\b",
              ("react", "javascript", "typescript", "frontend", "front-end", "full stack", "full-stack", "html", "css", "ui",
               "web", "vite", "playwright", "user interface"), "SWE: full-stack / product"),
    Archetype("swe_security", "archetypes/swe_security.tex", "SWE", r"security|identity|\biam\b|auth|trust|privacy|governance",
              ("security", "identity", "authentication", "authorization", "oauth", "okta", "sso", "rbac", "iam",
               "access control", "cryptography", "encryption", "zero trust", "compliance", "governance", "privacy",
               "threat"), "SWE: security / identity"),
    Archetype("data", "ryan_resume_data.tex", "Data", r"data|analytics|etl|elt|warehouse|\bbi\b",
              ("sql", "dbt", "airflow", "etl", "elt", "warehouse", "snowflake", "pipeline", "data modeling", "analytics",
               "postgresql", "dimensional", "data quality"), "Data engineering / analytics"),
    Archetype("ai_apps", "ryan_resume_AI.tex", "AI", r"\bai\b|llm|genai|generative|agent|applied ml|machine learning",
              ("llm", "agent", "agents", "prompt", "mcp", "tool calling", "evaluation", "evals", "generative", "genai",
               "structured output", "multimodal", "rag", "copilot"), "AI: LLM apps / agents"),
    Archetype("ai_infra", "archetypes/ai_infra.tex", "AI", r"inference|ml infra|ml platform|serving|model optimization|gpu",
              ("inference", "serving", "gpu", "quantization", "latency", "throughput", "llama.cpp", "vllm", "cuda",
               "benchmark", "profiling", "model optimization", "kernels", "mixture-of-experts"), "AI: inference / ML infra"),
]
BY_NAME = {a.name: a for a in ARCHETYPES}

# Coursework names on the resumes, and the posting words that make each one relevant.
COURSE_TERMS = {
    "Database Systems": ("sql", "database", "postgres", "storage", "query"),
    "Operating Systems": ("operating system", "linux", "kernel", "concurrency", "systems programming", "threads"),
    "Computer Architecture": ("computer architecture", "c++", "performance", "low-level", "hardware", "gpu"),
    "Networking": ("network", "tcp", "distributed", "protocol", "http"),
    "Computer Security": ("security", "cryptography", "encryption", "threat"),
    "Machine Learning": ("machine learning", " ml ", "model", "pytorch", "training"),
    "Optimization Models": ("optimization", "operations research"),
    "Algorithms": ("algorithm", "data structures", "leetcode", "problem solving"),
    "Data Structures": ("data structures", "algorithm"),
    "Probability": ("probability", "statistics", "statistical"),
    "Deep Reinforcement Learning": ("reinforcement learning", " rl "),
}

# Common requirements to report as gaps when the posting asks for them and the bank doesn't have them.
COMMON_TERMS = ("aws", "gcp", "azure", "typescript", "node.js", "spark", "kafka", "flink", "scala", "rust", "kotlin",
                "swift", "c#", ".net", "ruby", "rails", "php", "graphql", "redis", "mongodb", "elasticsearch", "pytorch",
                "tensorflow", "cuda", "vllm", "rag", "spring", "angular", "vue", "next.js", "django", "flask",
                "bigquery", "redshift", "databricks", "tableau", "looker", "s3", "ec2", "lambda", "grpc", "protobuf", "kubernetes", "terraform")


def _norm(text: str) -> str:
    """Even out spacing but keep case and line breaks: names_term needs both to tell "Go" from "go"."""
    return re.sub(r"[^\S\n]+", " ", text)


def _has(posting: str, term: str) -> bool:
    return names_term(posting, term)


def family_for(title: str, hint: str = "") -> str:
    t = title.lower()
    if re.search(r"\b(ai|ml|llm|machine learning|inference|genai|generative)\b", t):
        return "AI"
    if re.search(r"data engineer|analytics engineer|data platform engineer|etl|warehouse|\bbi\b", t) and "software" not in t:
        return "Data"
    if hint in ("SWE", "Data", "AI"):
        return hint
    return "SWE"


def choose(title: str, posting: str, hint: str = "") -> tuple[Archetype, dict]:
    fam = family_for(title, hint)
    p = _norm(posting)
    scores = {}
    for a in ARCHETYPES:
        if a.family != fam:
            continue
        s = sum(1 for t in a.terms if _has(p, t))
        if re.search(a.title, title, re.I):
            s += 4
        scores[a.name] = s
    default = {"SWE": "swe_backend", "Data": "data", "AI": "ai_apps"}[fam]
    best = max(scores, key=lambda k: (scores[k], k == default))
    if scores[best] == scores.get(default, -1):
        best = default
    return BY_NAME[best], scores


# ------------------------------------------------------------------ edits that never change wording
def _split_items(body: str) -> list[str]:
    items, depth, cur = [], 0, ""
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            items.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        items.append(cur.strip())
    return items


def _item_matches(item: str, posting: str) -> bool:
    core = re.sub(r"\\&", "&", re.sub(r"\s*\(.*?\)", "", item)).strip()
    variants = [core] + [v for v in re.split(r"/", core) if len(v) > 1]
    inner = re.findall(r"\(([^)]*)\)", item)
    variants += [x.strip() for grp in inner for x in grp.split(",")]
    return any(_has(posting, v) for v in variants if v)


def reorder_skills(tex: str, posting: str) -> tuple[str, list[str]]:
    moved = []

    def fix(m):
        head, body, tail = m.group(1), m.group(2), m.group(3)
        items = _split_items(body)
        hit = [i for i in items if _item_matches(i, posting)]
        moved.extend(hit)
        return f"{head}{', '.join(hit + [i for i in items if i not in hit])}{tail}"
    start = tex.index("\\section{Technical Skills}")
    block = re.sub(r"(\\textbf\{[^}]*\}\{: )(.*?)(\}(?: \\\\)?\s*$)", fix, tex[start:], flags=re.M)
    return tex[:start] + block, moved


def reorder_coursework(tex: str, posting: str) -> str:
    low = f" {' '.join(posting.split()).lower()} "  # COURSE_TERMS are lower-case pieces such as " ml "

    def fix(m):
        items = _split_items(m.group(2))
        score = lambda it: -sum(1 for t in next((v for k, v in COURSE_TERMS.items() if k in it), ()) if t in low)
        return m.group(1) + ", ".join(sorted(items, key=score)) + m.group(3)
    return re.sub(r"(\\textbf\{Coursework:\} )([^}]*)(\})", fix, tex, count=1)


def reorder_bullets(tex: str, terms: list[str]) -> str:
    """Within each Experience/Projects entry, keep bullet 1 first and sort the rest by posting-term hits."""
    a = tex.index("\\section{Experience}")
    b = tex.index("\\section{Leadership}") if "\\section{Leadership}" in tex else tex.index("\\section{Technical Skills}")

    def fix(m):
        lines = m.group(2).splitlines(keepends=True)
        bullets = [ln for ln in lines if ln.strip().startswith("\\resumeItem{")]
        if len(bullets) < 3 or len(bullets) != len([ln for ln in lines if ln.strip()]):
            return m.group(0)
        score = lambda ln: -sum(1 for t in terms if _has(_norm(re.sub(r"\\[a-z]+|[{}]", " ", ln)), t))
        return m.group(1) + bullets[0] + "".join(sorted(bullets[1:], key=score)) + m.group(3)
    mid = re.sub(r"(\\resumeItemListStart\n)(.*?)(\s*\\resumeItemListEnd)", fix, tex[a:b], flags=re.S)
    return tex[:a] + mid + tex[b:]


def swap_variants(cfg, job, tex: str, bank: str, terms: list[str], run_check, keywords, max_swaps: int = 3):
    """Replace weaker bullets with the bank's approved variants that mention more of the posting's terms.
    Each swap is compiled and checked on its own and kept only if the resume still passes."""
    variants = texedit.bank_variants(bank)
    heads = list(variants)
    hits = lambda text: sum(1 for t in terms if _has(_norm(text), t))
    swaps = []
    for _ in range(max_swaps):
        best = None  # (gain, entry id, bullet id, variant)
        ents = texedit.entries(tex)
        for e in ents:
            head = texedit.match_entry(e.title, heads)
            if not head:
                continue
            for pos, (bid, raw) in enumerate(e.bullets):
                cur = texedit.plain(raw)
                elsewhere = [p for e2 in ents for b2, r2 in e2.bullets if b2 != bid for p in [texedit.plain(r2)]]
                for _, v in variants[head]:
                    same_fact = texedit.overlap(v, cur)
                    if same_fact >= 0.95:
                        continue  # it's already this bullet
                    if pos == 0 and len(e.bullets) > 1 and same_fact < 0.5:
                        continue  # the first bullet introduces the entry: only swap in a rephrasing of it
                    if any(texedit.overlap(v, o) >= 0.5 for o in elsewhere):
                        continue  # would repeat facts already on the page
                    gain = hits(v) - hits(cur)
                    if gain >= 1 and hits(v) >= 2 and (best is None or gain > best[0]):
                        best = (gain, e.id, bid, v, cur)
        if not best:
            break
        _, eid, bid, v, cur = best
        ent = next(e for e in ents if e.id == eid)
        plan = [v if b == bid else b for b, _ in ent.bullets]
        cand, problems = texedit.set_bullets(tex, {eid: plan})
        if problems:
            break
        write_atomic(job.tex, cand)
        if run_check(cfg, job.tex, keywords).ok:
            tex = cand
            swaps.append(f'{eid}: "{cur[:60]}..." -> bank variant "{v[:60]}..."')
        else:
            write_atomic(job.tex, tex)
            # don't retry the same failing variant: drop it from the bank copy for this run
            variants = {h: [x for x in vs if x[1] != v] for h, vs in variants.items()}
    return tex, swaps


# ------------------------------------------------------------------ main entry
def fast_tailor(cfg: Config, job, run_check, archetype: str | None = None) -> dict:
    """Adapt the best archetype to this job's posting, check it, and write notes.md + keywords.json.
    run_check(cfg, tex_path, keywords) is the CLI's checker (compiles and returns a Report)."""
    post_p = job.folder / "posting.md"
    if not post_p.exists():
        raise FileNotFoundError("posting.md is missing")
    raw = post_p.read_text(encoding="utf-8", errors="replace")
    posting = _norm(raw)
    pf = load_project(cfg)
    arch, scores = (BY_NAME[archetype], {}) if archetype else choose(job.role or "", raw, job.base or "")
    src = cfg.data_dir / arch.path
    vocab = vocabulary(pf.bank)
    forbidden = {f.lower() for f in cfg.forbidden_terms}
    on_posting = sorted(t for t in terms_in(raw, vocab) if t.lower() not in forbidden)
    tex = src.read_text(encoding="utf-8")
    adapted, moved = reorder_skills(tex, posting)
    adapted = reorder_coursework(adapted, posting)
    rank_terms = sorted(set(on_posting) | {t for t in arch.terms if _has(posting, t)})
    adapted = reorder_bullets(adapted, rank_terms)
    write_atomic(job.tex, adapted)
    rep = run_check(cfg, job.tex, on_posting[:15])
    swaps = []
    if rep.ok:
        adapted, swaps = swap_variants(cfg, job, adapted, pf.bank, rank_terms, run_check, on_posting[:15])
        write_atomic(job.tex, adapted)
        rep = run_check(cfg, job.tex, on_posting[:15])
    used = "adapted"
    if not rep.ok:
        shutil.copy2(src, job.tex)
        rep = run_check(cfg, job.tex, on_posting[:15])
        used = "archetype as is (the adapted version failed a check)"
    if not rep.ok:
        raise RuntimeError("the archetype itself failed its checks:\n" + rep.render())
    resume_text = _norm(re.sub(r"\\[a-zA-Z]+|[{}$|]", " ", job.tex.read_text(encoding="utf-8")))
    shown = [t for t in on_posting if _has(resume_text, t)]
    missing = [t for t in on_posting if t not in shown]
    corpus = _norm(pf.corpus)
    gaps = [t for t in COMMON_TERMS if _has(posting, t) and (t in forbidden or not _has(corpus, t))]
    gaps += [f for f in sorted(forbidden) if f not in gaps and _has(posting, f)]
    write_atomic(job.folder / "keywords.json", json.dumps(on_posting[:15]))
    notes = [f"# Notes: {job.company} | {job.role}", "",
             f"Tier: fast (built on this PC, no Claude). Archetype: {arch.name} ({arch.label}), {used}.",
             f"Base: {arch.family}. Archetype scores: {scores or 'chosen by hand'}", "",
             "## Keyword coverage",
             f"- Posting terms from your skills that this resume shows ({len(shown)}): {', '.join(shown) or 'none'}",
             f"- Posting terms you have (in the bank) that this resume doesn't show ({len(missing)}): "
             f"{', '.join(missing) or 'none'}" + (" -> press c in kitpilot for custom tailoring if these matter"
                                                     if missing else ""),
             f"- Posting asks for things not in your bank (gaps, never added): {', '.join(gaps) or 'none found'}", "",
             "## Changes from the archetype",
             f"- Skills moved to the front of their lines: {', '.join(moved) or 'none'}",
             "- Coursework and bullets reordered by posting terms",
             *[f"- Swapped in an approved bank variant: {w}" for w in swaps], ""]
    write_atomic(job.folder / "notes.md", "\n".join(notes))
    return {"archetype": arch.name, "label": arch.label, "family": arch.family, "used": used, "shown": shown,
            "missing": missing, "gaps": gaps, "report": rep, "swaps": swaps}
