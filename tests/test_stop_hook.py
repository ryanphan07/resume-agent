"""The Stop hook: what counts as autopilot, its state file, and how often it blocks. Transcripts are made up."""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from resume_tools import hook
from resume_tools.store import Store

GUIDE = (Path(__file__).parent.parent / "guide" / "job_procedure.md").read_text(encoding="utf-8")


def user(content, **extra) -> dict:
    return {"type": "user", "message": {"role": "user", "content": content}, **extra}


def slash(name: str, args: str = "") -> dict:
    return user(f"<command-message>{name}</command-message>\n<command-name>/{name}</command-name>\n"
                f"<command-args>{args}</command-args>")


def read_guide() -> list[dict]:
    return [{"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "guide/job_procedure.md"}}]}},
            user([{"type": "tool_result", "tool_use_id": "t1", "content": GUIDE}])]


def transcript(tmp_path, *entries) -> dict:
    p = tmp_path / "transcript.jsonl"
    p.write_text("".join((e if isinstance(e, str) else json.dumps(e)) + "\n" for e in entries), encoding="utf-8")
    return {"transcript_path": str(p)}


@pytest.mark.parametrize("command", [slash("nextjob"), user("/nextjob"), slash("apply", "https://x.co/1"),
                                     user("/apply https://x.co/1")])
def test_single_job_that_read_the_guide_is_not_autopilot(tmp_path, command):
    assert "/nextjob autopilot" in GUIDE
    assert not hook.is_autopilot(transcript(tmp_path, command, *read_guide()))


@pytest.mark.parametrize("command", [
    user("/nextjob autopilot"), user("/nextjob autopilot runner"), user("/nextjob autopilot 3 quick"),
    user([{"type": "text", "text": "/nextjob autopilot"}]),
    slash("nextjob", "autopilot"), slash("nextjob", "autopilot runner"), slash("nextjob", "deep autopilot")])
def test_autopilot_commands(tmp_path, command):
    assert hook.is_autopilot(transcript(tmp_path, command, *read_guide()))


@pytest.mark.parametrize("entry", [
    user("/nextjob autopilot", isMeta=True), user("/nextjob autopilot", isSidechain=True),
    user("/nextjob autopilot", isCompactSummary=True), user("what does /nextjob autopilot do"),
    {"type": "assistant", "message": {"role": "assistant",
                                      "content": [{"type": "text", "text": "/nextjob autopilot"}]}}])
def test_only_what_the_user_typed_counts(tmp_path, entry):
    assert not hook.is_autopilot(transcript(tmp_path, entry))


@pytest.mark.parametrize("later", [slash("nextjob"), user("/nextjob"), slash("apply", "https://x.co/1")])
def test_last_job_command_decides(tmp_path, later):
    start = slash("nextjob", "autopilot")
    assert not hook.is_autopilot(transcript(tmp_path, start, later))
    assert hook.is_autopilot(transcript(tmp_path, later, start))
    assert hook.is_autopilot(transcript(tmp_path, start, user("/done"), user("please apply the fix")))


def test_autopilot_command_late_in_a_long_session(tmp_path):
    assert hook.is_autopilot(transcript(tmp_path, user("x" * 500_000), slash("nextjob", "autopilot")))


def test_missing_transcript_and_broken_lines(tmp_path):
    assert not hook.is_autopilot({})
    assert not hook.is_autopilot({"transcript_path": str(tmp_path / "gone.jsonl")})
    broken = ['{"type": "user", "nextjob', '["nextjob"]', '{"type": "user", "message": "apply"}']
    assert hook.is_autopilot(transcript(tmp_path, *broken, user("/nextjob autopilot"), broken[0]))


DAMAGED = ["", "{cut off", "[]", "null", '{"key": "j1:KIND"}', '{"key": "j1:KIND", "blocks": "2"}',
           '{"key": "j1:KIND", "blocks": null}', '{"key": "j1:KIND", "blocks": -5}', b"\xff\xfe"]


def damage(path: Path, content, kind: str) -> None:
    path.write_bytes(content if isinstance(content, bytes) else content.replace("KIND", kind).encode())


@pytest.fixture
def waiting(tmp_path):
    """A filled application that autopilot is waiting on."""
    store = SimpleNamespace(dir=tmp_path)
    job = SimpleNamespace(id="j1", next_step="submitted")
    return store, job, transcript(tmp_path, user("/nextjob autopilot"))


def test_wait_block_stops_after_the_limit(waiting):
    for _ in range(hook.MAX_WAIT_BLOCKS):
        assert hook.autopilot_wait_block(*waiting)
    assert hook.autopilot_wait_block(*waiting) is None


@pytest.mark.parametrize("content", DAMAGED)
def test_wait_block_with_a_damaged_state_file(waiting, content):
    state_p = waiting[0].dir / ".hook_state.json"
    damage(state_p, content, "wait")
    assert hook.autopilot_wait_block(*waiting)
    assert json.loads(state_p.read_text(encoding="utf-8")) == {"key": "j1:wait", "blocks": 1}


@pytest.fixture
def stop(cfg, tmp_path, monkeypatch, capsys):
    """Runs main() on a job whose resume fails its checks; returns the decision it printed, or None."""
    tex = tmp_path / "resume.tex"
    tex.write_text("x", encoding="utf-8")
    job = SimpleNamespace(id="j1", next_step="resume", tex=tex, folder=tmp_path)
    monkeypatch.setattr(hook, "load_config", lambda: cfg)
    monkeypatch.setattr(Store, "current", lambda self: job)
    monkeypatch.setattr(hook, "run_check", lambda *a: SimpleNamespace(ok=False, render=lambda: "ERROR x"))

    def run(message: str = "Done.") -> str | None:
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"last_assistant_message": message})))
        assert hook.main() == 0
        out = capsys.readouterr().out
        return json.loads(out)["decision"] if out else None

    return run


def test_main_blocks_a_failing_resume_at_most_max_blocks_times(stop):
    assert [stop() for _ in range(hook.MAX_BLOCKS + 2)] == ["block"] * hook.MAX_BLOCKS + [None, None]


def test_main_lets_a_question_through(stop):
    assert stop("Which date should I use? ") is None


@pytest.mark.parametrize("content", DAMAGED)
def test_main_with_a_damaged_state_file(stop, cfg, content):
    Store(cfg)
    damage(cfg.jobs_dir / ".hook_state.json", content, "resume")
    assert [stop() for _ in range(hook.MAX_BLOCKS + 1)] == ["block"] * hook.MAX_BLOCKS + [None]


def test_a_failing_resume_is_blocked_three_times_and_no_more(stop):
    assert [stop() for _ in range(5)] == ["block", "block", "block", None, None]


def test_the_wait_for_submit_is_blocked_twelve_times_and_no_more(waiting):
    assert [hook.autopilot_wait_block(*waiting) is not None for _ in range(14)] == [True] * 12 + [False] * 2


@pytest.mark.parametrize("step", ["posting", "resume", "cover", "fill", None])
def test_only_a_filled_application_waits_for_submit(waiting, step):
    store, job, data = waiting
    job.next_step = step
    assert hook.autopilot_wait_block(store, job, data) is None
