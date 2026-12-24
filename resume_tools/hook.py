"""Claude Code Stop hook.
1. While the current job's resume is being tailored, Claude can't end its turn until the draft passes every
   check and is published.
2. In autopilot, after the form is filled, Claude can't end its turn: it has to keep waiting for Ryan's Submit
   (cheaply, with `wait --until-done`) so the next job starts on its own.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from resume_tools.cli import run_check  # noqa: E402
from resume_tools.data import load_config  # noqa: E402
from resume_tools.store import Store, write_atomic  # noqa: E402

MAX_BLOCKS = 3
MAX_WAIT_BLOCKS = 12  # with 9-minute waits: about 1.5 hours before autopilot gives up on one job


def _typed_texts(line: str) -> list[str]:
    """What the user typed on one transcript line. Tool results, meta entries and Claude's own text don't count:
    the guide Claude reads for a single job mentions /nextjob autopilot."""
    try:
        entry = json.loads(line)
    except (ValueError, RecursionError):
        return []
    if not isinstance(entry, dict) or entry.get("type") != "user":
        return []
    if entry.get("isMeta") or entry.get("isSidechain") or entry.get("isCompactSummary"):
        return []
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return [content]
    if not isinstance(content, list):
        return []
    return [b["text"] for b in content
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)]


def _job_command(text: str) -> bool | None:
    """None if `text` isn't a /nextjob or /apply command; otherwise whether it asks for autopilot."""
    name = re.search(r"<command-name>/(nextjob|apply)</command-name>", text)
    if name:
        args = re.search(r"<command-args>(.*?)</command-args>", text, re.DOTALL)
        return name[1] == "nextjob" and bool(args and re.search(r"\bautopilot\b", args[1]))
    typed = re.match(r"\s*/(nextjob|apply)(?!\S)", text)
    if typed:
        return bool(re.match(r"\s*/nextjob\s+autopilot(?!\S)", text))
    return None


def is_autopilot(data: dict) -> bool:
    """True when the last /nextjob or /apply command the user typed in this session was /nextjob autopilot."""
    p = data.get("transcript_path")
    if not p or not Path(p).is_file():
        return False
    autopilot = False
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                if "nextjob" not in line and "apply" not in line:
                    continue
                for text in _typed_texts(line):
                    command = _job_command(text)
                    if command is not None:
                        autopilot = command
    except OSError:
        return False
    return autopilot


def _blocks(state_p: Path, key: str) -> int:
    """How many times `key` has been blocked. A missing, damaged or wrongly shaped state file counts as zero."""
    try:
        state = json.loads(state_p.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return 0
    if not isinstance(state, dict) or state.get("key") != key:
        return 0
    n = state.get("blocks")
    return n if type(n) is int and n >= 0 else 0


def autopilot_wait_block(store: Store, job, data: dict) -> str | None:
    if job.next_step != "submitted" or not is_autopilot(data):
        return None
    state_p = store.dir / ".hook_state.json"
    key = f"{job.id}:wait"
    blocks = _blocks(state_p, key)
    if blocks >= MAX_WAIT_BLOCKS:
        return None
    write_atomic(state_p, json.dumps({"key": key, "blocks": blocks + 1}))
    return ("Autopilot isn't finished: the form is filled and Ryan hasn't submitted yet. Don't repeat the handoff. "
            "Run `python -m resume_tools wait --until-done --seconds 540` with the shell tool's timeout set to "
            "600000 ms. If it prints SUBMITTED, start the next job. If it prints STILL WAITING, check the application "
            "tab once for a confirmation page (if found, run `python -m resume_tools done`), then wait again. "
            "Follow guide/job_procedure.md, Autopilot.")


def main() -> int:
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        data = {}
    cfg = load_config()
    store = Store(cfg)
    job = store.current()
    if job:
        reason = autopilot_wait_block(store, job, data)
        if reason:
            print(json.dumps({"decision": "block", "reason": reason}))
            return 0
    if not job or job.next_step != "resume" or not job.tex.exists():
        return 0
    if (data.get("last_assistant_message") or "").strip().endswith("?"):
        return 0  # Claude asked Ryan something; let him answer
    state_p = store.dir / ".hook_state.json"
    key = f"{job.id}:resume"
    blocks = _blocks(state_p, key)
    if blocks >= MAX_BLOCKS:
        return 0
    try:
        kf = job.folder / "keywords.json"
        rep = run_check(cfg, job.tex, json.loads(kf.read_text(encoding="utf-8")) if kf.exists() else [])
    except Exception as e:  # never wedge the session on a hook bug
        print(f"resume check hook error: {e}", file=sys.stderr)
        return 0
    if rep.ok:
        reason = ("The resume passes its checks but isn't published: write notes.md in the job folder, run "
                  "`python -m resume_tools flow publish`, then continue to the application step. If Ryan decided "
                  "not to apply, run `python -m resume_tools skip --reason \"...\"`.")
    else:
        reason = ("The current resume still fails its checks. Fix every ERROR, re-run `python -m resume_tools check`, "
                  "then `python -m resume_tools flow publish`.\n\n" + rep.render())
    write_atomic(state_p, json.dumps({"key": key, "blocks": blocks + 1}))
    print(json.dumps({"decision": "block", "reason": reason}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
