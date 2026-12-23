"""Ryan's writing style, so drafted answers, cover letters, and outreach sound like him rather than like an AI.

Two sources, both his own words:
- data/writing_samples/*.txt|md: anything he wrote himself (old messages, an essay, a LinkedIn post).
- jobs/style_edits.jsonl: every time he edits a drafted answer in an application form before submitting, the
  userscript sends the final text; the pair (draft, what he actually sent) is the clearest signal of his voice.

One short Claude call (STYLE-TASK) turns them into data/writing_style.md: concrete rules (sentence length, words he
uses and avoids, how he opens and closes). The writer, coach, and outreach prompts include that file, so the style
costs nothing per job. The night job rebuilds it after enough new edits pile up.
"""

from __future__ import annotations

import difflib
import json
import re
from datetime import datetime
from pathlib import Path

from . import oneshot
from .data import Config
from .store import write_atomic

STYLE_RULES = """You study how one person writes and turn it into rules another writer can follow. Output markdown
only: a "# Ryan's writing style" heading, then 8-15 short bullet rules, then "## Phrases he uses" (up to 10 short
phrases copied from his own text, never from the drafts he deleted) and "## Things he removes from drafts" (patterns
from the edits). Rules must be concrete and checkable (sentence length, contractions, how he opens and closes, words
he never uses, how he states numbers, tone with recruiters). Describe style only: never copy facts, names, companies,
or claims into the rules. If the material is thin, say so in one line and keep only rules the material supports."""


def path(cfg: Config) -> Path:
    return cfg.data_dir / "writing_style.md"


def edits_path(cfg: Config) -> Path:
    return cfg.jobs_dir / "style_edits.jsonl"


def text(cfg: Config) -> str:
    p = path(cfg)
    return p.read_text(encoding="utf-8").strip() if p.exists() else ""


def block(cfg: Config) -> str:
    """The style section to append to a system prompt ('' until a style file exists)."""
    t = text(cfg)
    return ("\n\n=== RYAN'S WRITING STYLE (follow it for tone and wording; facts still come only from the bank) ===\n"
            + t) if t else ""


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def record_edits(cfg: Config, job, items: list[dict]) -> int:
    """Save (question, draft, final) where Ryan changed the draft before submitting. Returns how many were saved."""
    saved = 0
    with open(edits_path(cfg), "a", encoding="utf-8") as f:
        for it in items or []:
            draft, final = _norm(it.get("draft", "")), _norm(it.get("final", ""))
            if not draft or not final or len(final) < 20:
                continue
            ratio = difflib.SequenceMatcher(None, draft, final).ratio()
            if ratio > 0.97:
                continue  # unchanged (or a typo fix): nothing to learn
            f.write(json.dumps({"time": datetime.now().isoformat(timespec="seconds"),
                                "company": getattr(job, "company", ""), "question": _norm(it.get("q", ""))[:300],
                                "draft": draft[:3000], "final": final[:3000], "similarity": round(ratio, 2)}) + "\n")
            saved += 1
    return saved


def _edits(cfg: Config) -> list[dict]:
    p = edits_path(cfg)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _samples(cfg: Config) -> list[tuple[str, str]]:
    d = cfg.data_dir / "writing_samples"
    if not d.exists():
        return []
    return [(p.name, p.read_text(encoding="utf-8", errors="replace")[:6000])
            for p in sorted(d.glob("*")) if p.suffix.lower() in (".txt", ".md")]


def _state_path(cfg: Config) -> Path:
    return cfg.jobs_dir / "style_state.json"


def _state(cfg: Config) -> dict:
    try:
        return json.loads(_state_path(cfg).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def material(cfg: Config) -> tuple[str, int, int]:
    """The STYLE-TASK input, plus how many samples and edits it uses."""
    samples, edits = _samples(cfg), _edits(cfg)[-40:]
    parts = ["STYLE-TASK", "", "=== TEXT RYAN WROTE HIMSELF ==="]
    parts += [f"--- {name} ---\n{body}" for name, body in samples] or ["(none)"]
    parts += ["", "=== DRAFTS HE EDITED BEFORE SENDING (draft, then what he actually sent) ==="]
    for e in edits:
        parts.append(f"--- question: {e.get('question', '')}\nDRAFT: {e['draft']}\nSENT: {e['final']}")
    if not edits:
        parts.append("(none yet)")
    return "\n".join(parts)[:60000], len(samples), len(edits)


def build(cfg: Config, claude: str, env: dict | None, model: str = "sonnet") -> str:
    task, n_samples, n_edits = material(cfg)
    if not n_samples and not n_edits:
        raise RuntimeError("No writing samples yet. Put 2-5 things you wrote yourself (old messages, an essay, a post) "
                           f"as .txt files in {cfg.data_dir / 'writing_samples'}, then run this again. Edits you make "
                           "to drafted answers in application forms are collected automatically too.")
    system = oneshot.write_system(cfg.jobs_dir / "style_system.md", STYLE_RULES)
    out = oneshot.call(claude, system, task, model, None, env, timeout=600)
    msg = oneshot.limit_message(out)
    if msg:
        raise oneshot.UsageLimit(f"Claude usage limit reached: {msg}")
    if "#" not in (out or ""):
        raise RuntimeError("Claude didn't return a style profile. Try again later.")
    write_atomic(path(cfg), out.strip() + "\n")
    write_atomic(_state_path(cfg), json.dumps({"edits": len(_edits(cfg)), "samples": n_samples,
                                            "built": datetime.now().isoformat(timespec="seconds")}))
    return out.strip()


def maybe_rebuild(cfg: Config, claude: str | None, env: dict | None, min_new: int = 5) -> str:
    """Night job: rebuild after `min_new` new edits (or the first time samples exist). '' when nothing to do."""
    if not claude:
        return ""
    st = _state(cfg)
    n_edits, n_samples = len(_edits(cfg)), len(_samples(cfg))
    first = not path(cfg).exists() and (n_samples or n_edits >= min_new)
    more = path(cfg).exists() and (n_edits - st.get("edits", 0) >= min_new or n_samples > st.get("samples", 0))
    if not (first or more):
        return ""
    try:
        build(cfg, claude, env)
    except RuntimeError as e:
        return f"writing style not updated ({e})"
    return f"writing style updated from {n_samples} sample(s) and {n_edits} edited answer(s)"
