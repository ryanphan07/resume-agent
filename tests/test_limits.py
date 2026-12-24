"""Claude Code's usage-limit messages: every wording is recognized, ordinary text isn't, and an interrupted job
goes back as it was."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from datetime import date

import pytest

from resume_tools import cli as agent
from resume_tools import coach, oneshot, tailor, writer
from resume_tools.data import load_config
from resume_tools.store import Store

from conftest import FIXTURES

MESSAGES = [
    "You've hit your session limit · resets 3:45pm",
    "You've hit your weekly limit · resets Mon 12:00am",
    "You've hit your Opus limit · resets 3:45pm",
    "You've hit your Sonnet limit · resets 3:45pm",
    "You’ve hit your session limit · resets 3:45pm",
    "You've hit your limit · resets 8pm (America/Los_Angeles)",
    "Claude usage limit reached. Your limit will reset at 3pm (America/Los_Angeles).",
    "5-hour limit reached ∙ resets 3am",
    "Weekly limit reached",
    "You're out of extra usage · resets 5pm",
    "Out of usage credits · waiting for auto-reload",
    "You've hit your monthly spend limit · raise it at https://claude.ai/settings/usage",
    "You've hit your org's monthly spend limit · visit https://claude.ai/admin-settings/usage to raise it",
    "You've hit your team's shared budget · ask your admin to raise it",
    "spend limit reached · resets Dec 1",
    "Fable limit reached · continuing on Fable 5.1 uses usage credits",
    "API Error: Rate limit reached",
    "API Error: Server is temporarily limiting requests (not your usage limit)",
    "API Error: Request rejected (429) · this may be a temporary capacity issue.",
    'API Error: 429 {"type":"error","error":{"type":"rate_limit_error","message":"slow down"}}',
]

ORDINARY = [
    "Rate limiting protects a service from bursts, so I added a token bucket in front of the API.",
    "Built a rate limiter that cut 429 errors by 40% after clients hit your limit of 100 requests per second.",
    "Design APIs that handle the usage limit reached state gracefully. " * 12,
    "About the role: you will own quotas. When a customer's usage limit is reached, we notify them. " * 10,
    "=== ANSWER 1 ===\nAt my internship I debugged a rate limit exceeded error.",
    '{"notes": {"changes": ["Mentioned the rate limit reached alert"]}}',
    "I once saw the message: You've hit your session limit · resets 3:45pm",
    "You've used 85% of your session limit · resets 3:45pm",
    "",
]


@pytest.mark.parametrize("message", MESSAGES)
def test_limit_messages_are_recognized_with_their_reset_time(message):
    assert oneshot.limit_message(message) == message
    assert oneshot.limited(oneshot._reply(message, True))


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_text_is_not_a_limit(text):
    assert not oneshot.limited(text)


def test_exit_code_widens_the_match_but_not_for_long_text():
    short = "Error: the request hit a rate limit"
    assert not oneshot.limited(short)
    assert oneshot.limited(oneshot._reply(short, True))
    assert not oneshot.limited(oneshot._reply("A long partial answer about rate limit handling. " * 30, True))


def test_old_timestamp_wording_prints_a_readable_reset_time():
    msg = oneshot.limit_message("Claude AI usage limit reached|1798000000")
    assert "resets " in msg and "1798000000" not in msg


def test_call_carries_the_exit_code(tmp_path, monkeypatch):
    payload = json.dumps({"is_error": True, "result": MESSAGES[0]})
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, payload, ""))
    reply = oneshot.call("claude", tmp_path / "system.md", "TASK x")
    assert reply == MESSAGES[0] and reply.failed


def test_coach_raises_with_the_reset_time(cfg, monkeypatch):
    monkeypatch.setattr(oneshot, "call", lambda *a, **k: MESSAGES[1])
    with pytest.raises(oneshot.UsageLimit, match="resets Mon 12:00am"):
        coach.run(cfg, "claude", "TASK", {}, "sonnet")


def test_writer_reports_the_limit(cfg, capsys):
    job = _start(cfg)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(writer, "_call", lambda *a: MESSAGES[0])
        res = agent.write_for_job(cfg, "claude", job, {}, ["Why us?"], False)
    assert res["status"] == "limit"
    assert "resets 3:45pm" in capsys.readouterr().out


def _start(cfg):
    agent.main(["flow", "start", str(FIXTURES / "posting_backend.md"), "--company", "Examplecorp",
                "--role", "Software Engineer, New Grad 2027"])
    return Store(cfg).current()


def _fake_fast(cfg, store, job, archetype=None):
    """Stands in for the fast tier (which needs LaTeX)."""
    job.tex.write_text("fast", encoding="utf-8")
    job.mode = "fast:test"
    job.mark("resume")
    job.save()
    return {"label": "test", "shown": [], "gaps": [], "missing": []}


def test_prep_leaves_an_interrupted_job_as_it_was_and_tailors_it_next_time(cfg, capsys, monkeypatch):
    cfg.reuse_custom = cfg.auto_referral = False
    cfg.queue_low = 0
    st = Store(cfg)
    st.add_to_queue({"id": "j1", "company": "Examplecorp", "role": "SWE", "url": "https://example.com/1",
                     "flags": "custom"})
    job = agent.open_job(st, st.queue()[0])
    job.folder.joinpath("posting.md").write_text(
        (FIXTURES / "posting_backend.md").read_text(encoding="utf-8"), encoding="utf-8")
    job.mark("posting")
    job.status = "parked"
    job.save()
    st.set_current(None)

    monkeypatch.setattr(agent.shutil, "which", lambda name: "claude" if name == "claude" else None)
    monkeypatch.setattr(agent, "do_fast", _fake_fast)
    monkeypatch.setattr(agent, "pre_apply_skip", lambda *a: "")
    monkeypatch.setattr(agent, "pull_sheet", lambda *a: None)
    monkeypatch.setattr(tailor, "system_file", lambda cfg: cfg.jobs_dir / "system.md")
    monkeypatch.setattr(tailor, "_task", lambda *a: "TAILOR-TASK")
    calls = []
    monkeypatch.setattr(oneshot, "call", lambda *a, **k: calls.append(1) or MESSAGES[0])
    args = argparse.Namespace(refill=False, all=False, no_write=True, count=5, model=None)

    for run in (1, 2):
        agent._prep(args, cfg)
        printed = capsys.readouterr().out
        assert "resets 3:45pm" in printed and "Stopping" in printed
        after = Store(cfg).find_job("j1")
        assert after.status == "parked" and after.mode == "fast:test"
        assert list(after.steps) == ["posting"] and after.next_step == "resume"
        assert after.retailor == "prep"
        assert len(calls) == run  # tried again on the next run
    assert "prep_failed" not in [h["event"] for h in Store(cfg).history()]


@pytest.mark.parametrize("ahead, count, tailored", [(2, None, ["j3", "j2"]), (0, None, ["j3", "j2", "j1"]), (1, 5, ["j3", "j2", "j1"])])
def test_the_night_job_uses_claude_only_for_the_jobs_he_reaches_next(cfg, capsys, monkeypatch, ahead, count, tailored):
    cfg.auto_referral, cfg.queue_low, cfg.night_ahead = False, 0, ahead
    st = Store(cfg)
    for n in (1, 2, 3):  # j3 is first on the list
        st.add_to_queue({"id": f"j{n}", "company": f"Example{n}", "role": "SWE", "url": f"https://example.com/{n}",
                         "flags": "custom", "score": str(n)})
    monkeypatch.setattr(agent.shutil, "which", lambda name: "claude" if name == "claude" else None)
    monkeypatch.setattr(agent, "do_fast", _fake_fast)
    monkeypatch.setattr(agent, "pre_apply_skip", lambda *a: "")
    monkeypatch.setattr(agent, "pull_sheet", lambda *a: None)
    monkeypatch.setattr(agent, "fetch_into", lambda job: job.folder.joinpath("posting.md").write_text(
        (FIXTURES / "posting_backend.md").read_text(encoding="utf-8"), encoding="utf-8"))
    done = []
    monkeypatch.setattr(agent, "run_custom", lambda cfg, claude, job, *a: done.append(job.id) or "ok")

    agent._prep(argparse.Namespace(refill=False, all=False, no_write=True, count=count, model=None), cfg)

    assert done == tailored
    assert ("further down the list" in capsys.readouterr().out) == (len(tailored) < 3)


def test_interrupted_job_keeps_its_fast_resume_and_is_marked(cfg, monkeypatch):
    """autopilot and kitpilot go on with the fast resume; the mark makes a later run tailor it."""
    cfg.reuse_custom = False
    job = _start(cfg)
    monkeypatch.setattr(agent, "do_fast", _fake_fast)
    monkeypatch.setattr(tailor, "tailor", lambda *a, **k: "limit")
    _fake_fast(cfg, Store(cfg), job)

    assert agent.run_custom(cfg, "claude", job, {}, "gap") == "limit"
    after = Store(cfg).current()
    assert after.next_step == "application" and after.retailor == "gap"

    monkeypatch.setattr(tailor, "tailor", lambda *a, **k: "failed")
    agent.run_custom(cfg, "claude", after, {}, "gap")
    assert Store(cfg).current().retailor == ""


def _autopilot(monkeypatch, capsys, job):
    """Run autopilot on the current job with everything outside its own decisions stubbed; kit mode quits."""
    seen = []
    monkeypatch.setattr(agent.shutil, "which", lambda name: "claude" if name == "claude" else None)
    for name in ("pull_sheet", "migrate", "show_overnight", "show_fresh_and_replies", "show_interviews"):
        monkeypatch.setattr(agent, name, lambda *a, **k: None)
    monkeypatch.setattr(agent, "folder_trusted", lambda: True)
    monkeypatch.setattr(agent, "screen_job", lambda *a: None)
    monkeypatch.setattr(agent, "local_refill", lambda *a: "")
    monkeypatch.setattr(agent, "run_kit", lambda cfg, job, env, claude=None, model="": seen.append(("kit", claude)) or "stop")
    monkeypatch.setattr(agent, "run_form_session", lambda *a: seen.append(("form",)) or (False, ""))
    capsys.readouterr()
    agent.main(["autopilot"])
    return seen, capsys.readouterr().out


def test_autopilot_tailors_an_interrupted_job_that_has_only_its_fast_resume(cfg, capsys, monkeypatch):
    job = _start(cfg)
    _fake_fast(cfg, Store(cfg), job)
    job.retailor = "gap"
    job.save()
    whys = []
    monkeypatch.setattr(agent, "run_custom", lambda cfg, claude, job, env, why, *a: whys.append(why) or "ok")
    monkeypatch.setattr(agent, "write_for_job", lambda *a, **k: {"status": "nothing"})
    seen, printed = _autopilot(monkeypatch, capsys, job)
    assert whys == ["gap"] and agent.INTERRUPTED in printed and seen == [("form",)]


def test_autopilot_opens_no_form_session_after_a_limit(cfg, capsys, monkeypatch):
    job = _start(cfg)
    _fake_fast(cfg, Store(cfg), job)
    monkeypatch.setattr(agent, "write_for_job", lambda *a, **k: {"status": "limit"})
    seen, printed = _autopilot(monkeypatch, capsys, job)
    assert seen == [("kit", None)] and "usage limit" in printed


# ------------------------------------------------------------------ prepared jobs are checked again
def _prepared(cfg, company="Examplecorp"):
    """A job the night run got ready: queued, with its resume, parked."""
    st = Store(cfg)
    st.add_to_queue({"id": "j1", "company": company, "role": "SWE", "url": "https://example.com/1"})
    job = agent.open_job(st, st.queue()[0])
    job.folder.joinpath("posting.md").write_text(
        (FIXTURES / "posting_backend.md").read_text(encoding="utf-8"), encoding="utf-8")
    job.mark("posting")
    _fake_fast(cfg, st, job)
    job.status = "parked"
    job.save()
    st.set_current(None)
    cfg.queue_low = 0
    return job


def _no_writing(monkeypatch):
    monkeypatch.setattr(agent, "write_for_job", lambda *a, **k: {"status": "nothing"})


def test_autopilot_skips_a_prepared_job_that_no_longer_passes(cfg, capsys, monkeypatch):
    job = _prepared(cfg)
    _no_writing(monkeypatch)
    monkeypatch.setattr(agent, "pre_apply_skip", lambda *a: "the posting is closed (test)")
    # `skip` runs as a subprocess, which doesn't see the stubs; it needs none
    seen, printed = _autopilot(monkeypatch, capsys, job)
    assert seen == [] and "Skipping: the posting is closed" in printed
    assert Store(cfg).find_job("j1").status == "skipped" and Store(cfg).queue() == []


def test_autopilot_opens_the_form_for_a_prepared_job_that_passes(cfg, capsys, monkeypatch):
    job = _prepared(cfg)
    _no_writing(monkeypatch)
    monkeypatch.setattr(agent, "pre_apply_skip", lambda *a: "")
    seen, _ = _autopilot(monkeypatch, capsys, job)
    assert seen == [("form",)] and Store(cfg).current().id == "j1"


def _older_than_the_base(cfg, job):
    """The bases were updated a day after this resume was made."""
    then = time.time() - 86400
    os.utime(job.tex, (then, then))
    os.utime(agent.made_from(cfg, job))


@pytest.mark.parametrize("already_open", [False, True])
def test_autopilot_makes_a_resume_again_that_is_older_than_the_base(cfg, capsys, monkeypatch, already_open):
    job = _prepared(cfg)
    job.tex.write_text("old facts", encoding="utf-8")
    _older_than_the_base(cfg, job)
    if already_open:
        job.status = "in_progress"
        job.save()
        Store(cfg).set_current(job)
    _no_writing(monkeypatch)
    monkeypatch.setattr(agent, "pre_apply_skip", lambda *a: "")
    monkeypatch.setattr(agent, "do_fast", _fake_fast)
    seen, printed = _autopilot(monkeypatch, capsys, job)
    assert seen == [("form",)] and "Fast resume ready" in printed
    assert job.tex.read_text(encoding="utf-8") == "fast"
    assert (job.folder / "resume_before_update.tex").read_text(encoding="utf-8") == "old facts"


def test_a_resume_is_outdated_only_before_its_form_is_filled(cfg):
    job = _prepared(cfg)
    assert not agent.outdated_resume(cfg, job)
    _older_than_the_base(cfg, job)
    assert agent.outdated_resume(cfg, job)
    job.mark("application")
    assert not agent.outdated_resume(cfg, job)


def test_a_resume_is_compared_with_the_file_it_was_made_from(cfg):
    job = _prepared(cfg)
    job.base = "AI"
    assert agent.made_from(cfg, job).name == "ryan_resume_AI.tex"
    job.mode = "fast:swe_security+custom"
    assert agent.made_from(cfg, job).name == "swe_security.tex"
    job.base, job.mode = "", ""
    assert agent.made_from(cfg, job).name == "ryan_resume_SWE.tex"


@pytest.mark.parametrize("claim, kept", [("I am a student at UC Berkeley.", True), ("I led 999999 people.", False)])
def test_a_letter_with_old_numbers_goes_with_the_old_resume(cfg, claim, kept):
    job = _prepared(cfg)
    job.cover_pdf.write_bytes(b"pdf")
    job.cover_pdf.with_suffix(".tex").write_text(
        "\\setlength{\\parskip}{4242pt}\\begin{document}" + claim + "\\end{document}", encoding="utf-8")
    agent.renew_resume(cfg, Store(cfg), job)
    assert job.cover_pdf.exists() is kept and "resume" not in Store(cfg).find_job("j1").steps
    assert (job.folder / "cover_letter_before_update.pdf").exists() is not kept


@pytest.mark.parametrize("taken_from_list", [False, True])
def test_autopilot_only_warns_about_a_job_he_may_have_submitted(cfg, capsys, monkeypatch, taken_from_list):
    job = _prepared(cfg)
    if taken_from_list:  # parked with its form filled
        job.mark("application")
        job.save()
    else:  # already open at the application step
        job.status = "in_progress"
        job.save()
        Store(cfg).set_current(job)
    _no_writing(monkeypatch)
    monkeypatch.setattr(agent, "pre_apply_skip", lambda *a: "the posting is closed (test)")
    seen, printed = _autopilot(monkeypatch, capsys, job)
    assert "Warning: the posting is closed (test)" in printed and "resume_tools skip" in printed
    assert seen == [("form",)]
    assert Store(cfg).current().id == "j1" and Store(cfg).current().status == "in_progress"


def test_autopilot_skips_a_prepared_job_at_a_company_limit(cfg, capsys, monkeypatch):
    toml = cfg.jobs_dir.parent / "config.toml"  # autopilot loads it again
    toml.write_text(toml.read_text(encoding="utf-8") + "check_open = false\n", encoding="utf-8")
    assert load_config().check_open is False
    job = _prepared(cfg)
    Store(cfg).add_applied({"id": "old", "company": "Examplecorp", "role": "Other",
                            "date_applied": date.today().isoformat(), "status": "applied"})
    rules = cfg.data_dir / "company_rules.md"
    rules.write_text("- limit: Examplecorp | max: 1 | days: 90 | test limit\n", encoding="utf-8")
    _no_writing(monkeypatch)
    seen, printed = _autopilot(monkeypatch, capsys, job)
    assert seen == [] and "LIMIT REACHED" in printed
    assert Store(cfg).find_job("j1").status == "skipped"
