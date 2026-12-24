"""Claude Code PreToolUse hook: a screenshot budget for browser sessions.

Screenshots are the most expensive thing in this workflow (each is an image Claude re-reads on every later turn).
The playbook says to read pages as text; this enforces it: after SHOT_BUDGET screenshots in one session, further
ones are refused with a reminder of the cheaper tools. Ryan can raise the budget in config.toml ([rules] shot_budget).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

IMAGE_ACTIONS = ("screenshot", "zoom")


def count_images(tool_input) -> int:
    """Image-producing actions in a computer call or a browser_batch."""
    if isinstance(tool_input, dict):
        n = 1 if tool_input.get("action") in IMAGE_ACTIONS else 0
        return n + sum(count_images(v) for k, v in tool_input.items() if k != "action")
    if isinstance(tool_input, list):
        return sum(count_images(v) for v in tool_input)
    return 0


def main() -> int:
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return 0
    n = count_images(data.get("tool_input") or {})
    if not n:
        return 0
    try:
        from resume_tools.data import load_config
        from resume_tools.store import write_atomic
        cfg = load_config()
        budget = int(getattr(cfg, "shot_budget", 0) or 12)
        state_p = cfg.jobs_dir / ".shot_state.json"
    except (Exception, SystemExit):
        return 0  # never wedge a session on a hook problem
    state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {}
    sid = data.get("session_id") or "?"
    if state.get("session") != sid:
        state = {"session": sid, "used": 0}
    if state["used"] + n > budget:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": (
                f"Screenshot budget for this session is used up ({state['used']}/{budget}). Use text tools instead: "
                "get_page_text or read_page (filter interactive) to see the page, find to locate an element, "
                "form_input or javascript_tool to fill fields, and javascript_tool to read values back. If a widget "
                "truly can't be handled without seeing it, ask Ryan to fill that one field.")}}))
        return 0
    state["used"] += n
    write_atomic(state_p, json.dumps(state))
    return 0


if __name__ == "__main__":
    sys.exit(main())
