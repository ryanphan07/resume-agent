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
from resume_tools.store import Store  # noqa: E402

MAX_BLOCKS = 3
MAX_WAIT_BLOCKS = 12  # with 9-minute waits: about 1.5 hours before autopilot gives up on one job


def is_autopilot(data: dict) -> bool:
    """True when this session was started with /nextjob autopilot."""
    p = data.get("transcript_path")
    if not p or not Path(p).is_file():
        return False
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            head = f.read(400_000)
    except OSError:
        return False
    return bool(re.search(r"/nextjob autopilot|command-args>[^<]{0,40}autopilot", head))


def autopilot_wait_block(store: Store, job, data: dict) -> str | None:
    if job.next_step != "submitted" or not is_autopilot(data):
        return None
    state_p = store.dir / ".hook_state.json"
    state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {}
    key = f"{job.id}:wait"
    if state.get("key") != key:
        state = {"key": key, "blocks": 0}
    if state["blocks"] >= MAX_WAIT_BLOCKS:
        return None
    state["blocks"] += 1
    state_p.write_text(json.dumps(state), encoding="utf-8")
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
    state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.exists() else {}
    key = f"{job.id}:resume"
    if state.get("key") != key:
        state = {"key": key, "blocks": 0}
    if state["blocks"] >= MAX_BLOCKS:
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
    state["blocks"] += 1
    state_p.write_text(json.dumps(state), encoding="utf-8")
    print(json.dumps({"decision": "block", "reason": reason}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
