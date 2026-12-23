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
from datetime import datetime
from pathlib import Path

from .data import ROOT
from .store import write_atomic

LEAN_SETTINGS = ROOT / ".claude" / "runner-settings.json"
# Claude Code's limit messages (https://code.claude.com/docs/en/errors) and the older wordings.
_PHRASE = (r"(?:you(?:['’]ve| have) hit your (?:[\w'’.-]+ ){0,4}?(?:limit|budget)"
           r"|(?:(?:usage|rate|session|weekly|opus|sonnet|haiku|fable|spend|5-hour) )?limit (?:reached|exceeded)"
           r"|(?:you(?:['’]re| are) )?out of (?:extra )?usage(?: credits)?"
           r"|usage credits ran out"
           r"|this request exceeds your [\w'’]+ budget"
           r"|server is temporarily limiting requests"
           r"|request rejected \(429\))")
# A normal reply counts only when it *is* the message: short, and opening with it.
LIMIT_REPLY = re.compile(r"(?:(?:API )?Error:\s*)?(?:Claude (?:AI )?)?" + _PHRASE
                         + r"(?=\s*(?:$|[.·∙•|:;,(—–-]|resets\b|for\b))", re.I)
# A failed call (non-zero exit) is already an error, so the words can be anywhere in it.
LIMIT_ERROR = re.compile(_PHRASE + r"|usage limit|rate.?limit|limit reached|out of usage|hit your limit", re.I)
LIMIT_429 = re.compile(r"(?:API )?Error:\s*429\b.*rate.?limit", re.I | re.S)


class Reply(str):
    """Claude's reply text, plus whether the call itself failed (non-zero exit or is_error)."""
    failed = False


class UsageLimit(RuntimeError):
    """Claude Code hit a limit: stop and say so (main() prints it without a traceback)."""


def _reply(text: str, failed: bool) -> Reply:
    r = Reply(text)
    r.failed = failed
    return r


def limit_message(text: str, failed: bool | None = None) -> str:
    """Claude Code's limit message (with its reset time, when it names one) if this reply is one, else ''.
    failed: whether the call exited with an error; read from a Reply when not given."""
    if failed is None:
        failed = getattr(text, "failed", False)
    t = (text or "").strip()
    found = LIMIT_429.match(t)
    if not found and len(t) <= (600 if failed else 400):
        found = LIMIT_ERROR.search(t) if failed else LIMIT_REPLY.match(t)
    if not found:
        return ""
    msg = " ".join(t.split())[:300]
    stamp = re.search(r"\|(\d{10})\b", msg)  # older wording: "...limit reached|<unix time>"
    if stamp:
        when = datetime.fromtimestamp(int(stamp.group(1))).strftime("%a %b %d %I:%M %p")
        msg = msg.replace(stamp.group(0), f" · resets {when}")
    return msg


def write_system(path: Path, text: str) -> Path:
    """Rewrite the system prompt file only when its text changed (keeps the cache warm)."""
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        write_atomic(path, text)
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
        data = json.loads(raw)
        return _reply(data.get("result", "") or "", r.returncode != 0 or bool(data.get("is_error")))
    except (json.JSONDecodeError, AttributeError):
        return _reply(raw or (r.stderr or "").strip(), r.returncode != 0)


def limited(text: str) -> bool:
    return bool(limit_message(text))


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
