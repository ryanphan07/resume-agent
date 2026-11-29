"""One Claude turn with no tools: the cheap way to buy reasoning.

`claude -p` runs outside the project folder (so no CLAUDE.md, skills, or hooks load), with the default system
prompt replaced by a fixed file (rules + experience bank). That file is identical from call to call, so back-to-back
calls reuse the prompt cache; only the job-specific part on stdin is new. Sessions still land in Claude Code's logs,
so `jobusage` counts them (the task's first word names the stage).
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

from .data import ROOT

LEAN_SETTINGS = ROOT / ".claude" / "runner-settings.json"
LIMIT = re.compile(r"usage limit|rate limit|limit reached|out of usage|hit your limit", re.I)


def write_system(path: Path, text: str) -> Path:
    """Rewrite the system prompt file only when its text changed (keeps the cache warm)."""
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")
    return path


def call(claude: str, system: Path, task: str, model: str = "sonnet", effort: str | None = None,
         env: dict | None = None, timeout: int = 900, tools: str | None = None) -> str:
    """tools: None = no tools (the default, cheapest). "WebSearch,WebFetch" lets the call look things up on the web
    (used only for interview research); those tools are pre-approved so a headless run never waits on a prompt."""
    work = Path(tempfile.gettempdir()) / "resume-agent-writer"
    work.mkdir(exist_ok=True)
    marker = task.split(None, 1)[0] if task.strip() else "TASK"
    cmd = [claude, "-p", f"Do the {marker} in your input exactly as your instructions say.", "--tools", tools or "",
           "--system-prompt-file", str(system), "--strict-mcp-config", "--settings", str(LEAN_SETTINGS),
           "--disable-slash-commands", "--model", model, "--output-format", "json"]
    if effort:
        cmd += ["--effort", effort]
    if tools:
        cmd += ["--allowedTools", tools]
    try:
        r = subprocess.run(cmd, input=task, cwd=work, env=env, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return "[timed out]"
    raw = (r.stdout or "").strip()
    try:
        return json.loads(raw).get("result", "") or ""
    except json.JSONDecodeError:
        return raw or (r.stderr or "").strip()


def limited(text: str) -> bool:
    return bool(LIMIT.search(text or "")) and "{" not in (text or "") and "===" not in (text or "")


def json_from(text: str) -> dict | None:
    """The JSON object in a reply (fenced or bare)."""
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text or "", re.S)
    cand = m.group(1) if m else None
    if cand is None:
        a, b = (text or "").find("{"), (text or "").rfind("}")
        cand = text[a:b + 1] if a >= 0 and b > a else None
    if not cand:
        return None
    try:
        return json.loads(cand)
    except json.JSONDecodeError:
        try:
            return json.loads(re.sub(r",\s*([}\]])", r"\1", cand))  # trailing commas
        except json.JSONDecodeError:
            return None
