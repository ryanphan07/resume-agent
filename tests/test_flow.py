"""The per-job state machine (posting -> resume -> application -> submitted), driven through the real CLI the way the
/nextjob and /apply skills drive it. Each `cli()` call is a fresh command, like a new Claude Code session, so
these tests also show that an interrupted job resumes from what is on disk."""

from __future__ import annotations

import csv
import json
import shutil

import pytest

from resume_tools import cli as agent
from resume_tools.store import Store

from conftest import FIXTURES

POSTING = FIXTURES / "posting_backend.md"
ROLE = "Software Engineer, New Grad 2027"


def cli(capsys, *args) -> str:
    capsys.readouterr()
    agent.main(list(args))
    return capsys.readouterr().out


def cli_exit(capsys, *args) -> tuple[object, str]:
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        agent.main(list(args))
    captured = capsys.readouterr()
    return e.value.code, captured.out + captured.err


def current_job(cfg):
    return Store(cfg).current()


def publish_args() -> list[str]:
    # With LaTeX the resume is compiled and fully checked; without it, --force skips the compile (Windows CI job).
    return ["flow", "publish"] if shutil.which("pdflatex") else ["flow", "publish", "--force"]


def test_full_job_lifecycle(workspace, cfg, capsys):
    out = cli(capsys, "flow", "start", str(POSTING), "--company", "Examplecorp", "--role", ROLE)
    assert "JOB: Examplecorp | " + ROLE in out
    assert "NEXT STEP 2/4 resume" in out
    job = current_job(cfg)
    assert job.next_step == "resume" and (job.folder / "posting.md").exists()

    out = cli(capsys, "flow", "resume", "--base", "SWE")
    assert "copied from the SWE base" in out
    assert job.tex.exists()

    # The form can't be marked filled before the resume passes its checks.
    code, out = cli_exit(capsys, "flow", "filled")
    assert "isn't published yet" in str(code)

    # A new session picks the job up where it stopped.
    out = cli(capsys, "flow", "next")
    assert out.startswith("RESUMING") and "NEXT STEP 2/4 resume" in out

    out = cli(capsys, *publish_args())
    assert "RESUME READY" in out
    out = cli(capsys, "flow", "filled", "--cover", "uploaded")
    assert "Marked as filled" in out
    assert current_job(cfg).next_step == "submitted"

    out = cli(capsys, "done", "--notes", "referral from a friend")
    assert out.startswith("APPLIED: Examplecorp | " + ROLE)
    st = Store(cfg)
    assert st.current() is None
    applied = st.applied()
    assert len(applied) == 1 and applied[0]["company"] == "Examplecorp" and applied[0]["cover_letter"] == "uploaded"
    done = st.load_job(job.folder)
    assert done.status == "applied" and list(done.steps) == ["posting", "resume", "application", "submitted"]
    assert "referral from a friend" in done.notes
    events = [h["event"] for h in st.history()]
    assert events == ["started", "resume_ready", "form_filled", "applied"]
    # The Sheet isn't connected, so the write waits in the outbox instead of being lost.
    outbox = [json.loads(l) for l in (workspace / "jobs" / "sheet_outbox.jsonl").read_text().splitlines()]
    assert any(x["action"] == "upsert" and x["row"]["Company"] == "Examplecorp" for x in outbox)

    # Applying twice is refused.
    code, out = cli_exit(capsys, "flow", "start", str(POSTING), "--company", "Examplecorp", "--role", ROLE)
    assert code == 6 and "ALREADY APPLIED" in out


def test_start_refuses_while_another_job_is_in_progress(workspace, cfg, capsys):
    cli(capsys, "flow", "start", str(POSTING), "--company", "Examplecorp", "--role", ROLE)
    code, out = cli_exit(capsys, "flow", "start", str(POSTING), "--company", "Othercorp", "--role", ROLE)
    assert code == 4 and "BUSY: Examplecorp" in out


def test_start_without_company_and_role_asks_for_them(workspace, capsys):
    code, out = cli_exit(capsys, "flow", "start", str(POSTING))
    assert code == 5 and "NEED: the company and role" in out


def test_commands_need_a_job_in_progress(workspace, capsys):
    code, _ = cli_exit(capsys, "flow", "resume")
    assert "No job in progress" in str(code)


def seed_queue(cfg, *rows):
    st = Store(cfg)
    st.save_queue([{"id": f"q{i}", "company": c, "role": "SWE", "url": f"https://example.com/jobs/{i}",
                    "score": str(s), "reason": "fixture"} for i, (c, s) in enumerate(rows)])
    for i, (c, _) in enumerate(rows):  # postings already cached, so `flow next` makes no network calls
        folder = st.job_folder(c, "SWE", f"q{i}")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "posting.md").write_text(POSTING.read_text(encoding="utf-8"), encoding="utf-8")
    return st


def test_next_takes_the_best_job_and_drops_ones_already_applied(workspace, cfg, capsys):
    st = seed_queue(cfg, ("Alpha", 5), ("Beta", 9), ("Gamma", 7))
    st.add_applied({"id": "q1", "company": "Beta", "url": "https://example.com/jobs/1"})
    out = cli(capsys, "flow", "next")
    assert "Removed Beta | SWE from the queue: already applied.)\n      https://example.com/jobs/1" in out
    assert [h["url"] for h in Store(cfg).history() if h["event"] == "dropped"] == ["https://example.com/jobs/1"]
    assert "JOB: Gamma | SWE" in out and "WHY IT'S ON THE LIST: fixture" in out
    assert [r["company"] for r in Store(cfg).queue()] == ["Gamma", "Alpha"]


def test_empty_queue_exits_with_code_3(workspace, capsys):
    code, out = cli_exit(capsys, "flow", "next")
    assert code == 3 and "QUEUE EMPTY" in out


def test_skip_later_moves_the_job_to_the_end(workspace, cfg, capsys):
    seed_queue(cfg, ("Alpha", 5), ("Beta", 9))
    cli(capsys, "flow", "next")                     # Beta
    out = cli(capsys, "skip", "--reason", "closes next month", "--later")
    assert "Moved to the end of the queue: Beta" in out
    assert [r["company"] for r in Store(cfg).queue()] == ["Alpha", "Beta"]
    assert "JOB: Alpha" in cli(capsys, "flow", "next")


def test_skip_drops_the_job(workspace, cfg, capsys):
    seed_queue(cfg, ("Alpha", 5), ("Beta", 9))
    cli(capsys, "flow", "next")
    out = cli(capsys, "skip", "--reason", "needs 5 years")
    st = Store(cfg)
    assert [r["company"] for r in st.queue()] == ["Alpha"] and "q1" in st.skipped_ids()
    assert "Skipped: Beta | SWE (needs 5 years)\n      https://example.com/jobs/1" in out
    assert st.history()[-1]["url"] == "https://example.com/jobs/1"


def test_queue_remove_keeps_the_link(workspace, cfg, capsys):
    seed_queue(cfg, ("Alpha", 5))
    out = cli(capsys, "queue", "remove", "1")
    assert "Removed Alpha | SWE\n      https://example.com/jobs/0" in out
    st = Store(cfg)
    assert st.queue() == [] and st.history()[-1]["url"] == "https://example.com/jobs/0"


def test_park_keeps_the_job_on_top_and_leaves_other_scores_alone(workspace, cfg, capsys):
    seed_queue(cfg, ("Alpha", 5), ("Beta", 9), ("Gamma", 3))
    cli(capsys, "flow", "next")                     # Beta, the best job
    out = cli(capsys, "park")
    assert out.startswith("Parked Beta | SWE at the top of the queue")
    q = Store(cfg).queue()
    assert [r["company"] for r in q] == ["Beta", "Alpha", "Gamma"]
    assert {r["company"]: r["score"] for r in q}["Alpha"] == "5"
    assert {r["company"]: r["score"] for r in q}["Gamma"] == "3"
    # The parked job reopens with its progress.
    assert "JOB: Beta" in cli(capsys, "flow", "next")


def test_park_a_job_that_is_not_first_in_the_queue(workspace, cfg, capsys):
    st = seed_queue(cfg, ("Alpha", 5), ("Beta", 9))
    cli(capsys, "flow", "start", str(POSTING), "--company", "Examplecorp", "--role", ROLE)
    job = st.current()
    st.add_to_queue({"id": job.id, "company": "Examplecorp", "role": ROLE, "url": "", "score": "1"})
    out = cli(capsys, "park")
    assert "Parked Examplecorp" in out
    q = Store(cfg).queue()
    assert q[0]["company"] == "Examplecorp"
    assert {r["company"]: r["score"] for r in q}["Beta"] == "9"


def test_status_reports_queue_and_sheet(workspace, cfg, capsys):
    seed_queue(cfg, ("Alpha", 5))
    out = cli(capsys, "status")
    assert "No job in progress." in out and "1. Alpha | SWE" in out
    assert "GOOGLE SHEET: not connected" in out


def test_manual_done_records_an_application_made_outside_the_agent(workspace, cfg, capsys):
    out = cli(capsys, "done", "--company", "Handmade", "--role", "SWE", "--url", "https://example.com/j/9")
    assert "Recorded: Handmade | SWE" in out
    assert "Already recorded." in cli(capsys, "done", "--company", "Handmade", "--role", "SWE",
                                      "--url", "https://example.com/j/9")
    with open(Store(cfg).applied_p, newline="", encoding="utf-8") as f:
        assert [r["source"] for r in csv.DictReader(f)] == ["manual"]


def test_night_job_writes_its_own_trace(workspace, cfg, capsys, monkeypatch):
    """v9.10: prep keeps jobs/prep_trace.log itself (dated header, each job, how it ended), so a run the scheduled
    task kills still shows how far it got. Signal handlers are recorded here, not installed in the test process."""
    import faulthandler
    import signal
    handlers = {}
    monkeypatch.setattr(signal, "signal", lambda sig, fn: handlers.__setitem__(sig, fn))
    monkeypatch.setattr(agent, "_TRACE", None)
    monkeypatch.setattr(agent.shutil, "which", lambda name: None)  # no Claude, so no pass 2
    monkeypatch.setattr(agent, "pull_sheet", lambda store: 0)
    seed_queue(cfg, ("Alpha", 5))
    try:
        cli(capsys, "prep")
        log = (workspace / "jobs" / "prep_trace.log").read_text(encoding="utf-8")
        assert "=== prep started " in log and "output redirected" in log
        assert "step: migrations and Google Sheet pull" in log
        assert "pass 1: Alpha | SWE (https://example.com/jobs/0)" in log
        assert "Pass 1 (no Claude):" in log                     # everything out() prints is in the trace too
        assert not (workspace / "jobs" / "prep.json").exists()  # the held job is released

        # A console-close / sign-out signal is recorded and unwinds (so cleanup runs) instead of vanishing.
        assert signal.SIGTERM in handlers
        with pytest.raises(SystemExit):
            handlers[signal.SIGTERM](signal.SIGTERM, None)
        log = (workspace / "jobs" / "prep_trace.log").read_text(encoding="utf-8")
        assert "=== prep ended: stopped by SIGTERM ===" in log
    finally:
        faulthandler.disable()
        if agent._TRACE:
            agent._TRACE.close()
