"""The night job, autopilot and a typed command can run at once: none of them loses a job, an application or a
Sheet change."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from resume_tools import cli as agent
from resume_tools import contacts, oneshot
from resume_tools import store as store_mod
from resume_tools import tailor
from resume_tools.sheet import Sheet, SheetError
from resume_tools.store import Store, job_id, locked, norm_url, try_locked, write_atomic

from conftest import FIXTURES

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ helpers
def spawn(code: str, *args: str) -> subprocess.Popen:
    """Another run of the agent: a real process on the same workspace (RESUME_AGENT_CONFIG is inherited)."""
    return subprocess.Popen([sys.executable, "-c", code, *args], cwd=ROOT, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)


def finish(proc: subprocess.Popen, code: int = 0) -> None:
    _, err = proc.communicate(timeout=120)
    assert proc.returncode == code, err


WORKER = """
import sys, time
from pathlib import Path
from resume_tools.data import load_config
from resume_tools.store import Store
from resume_tools import contacts
cfg = load_config()
who, what, go = sys.argv[1], sys.argv[2], Path(sys.argv[3])
(go.parent / ("ready_" + who)).touch()
while not go.exists():
    time.sleep(0.005)
for i in range(50):
    row = {"id": f"{who}{i}", "company": f"Company {who}{i}", "role": "SWE", "url": f"https://example.com/{who}/{i}"}
    if what == "queue":
        assert Store(cfg).add_to_queue(row)
    elif what == "applied":
        assert Store(cfg).add_applied(row)
    else:
        contacts.add(cfg, row["id"], row["company"])
"""


@pytest.mark.parametrize("what", ["queue", "applied", "contacts"])
def test_two_runs_adding_at_once_lose_nothing(cfg, tmp_path, what):
    go = tmp_path / "go"
    procs = [spawn(WORKER, who, what, str(go)) for who in "ab"]
    deadline = time.monotonic() + 60
    while not all((tmp_path / f"ready_{who}").exists() for who in "ab"):
        assert time.monotonic() < deadline and all(p.poll() is None for p in procs)
        time.sleep(0.01)
    go.touch()
    for p in procs:
        finish(p)
    wanted = {f"{who}{i}" for who in "ab" for i in range(50)}
    if what == "contacts":
        assert sorted(r["name"] for r in contacts.load(cfg)) == sorted(wanted)
    else:
        rows = Store(cfg).queue() if what == "queue" else Store(cfg).applied()
        assert sorted(r["id"] for r in rows) == sorted(wanted)


def test_saving_changed_applications_keeps_one_recorded_meanwhile(cfg):
    st = Store(cfg)
    st.add_applied({"id": "a", "company": "A", "status": "Applied"})
    rows = st.applied()
    Store(cfg).add_applied({"id": "b", "company": "B", "status": "Applied"})  # another run, after the read
    rows[0]["status"] = "Rejected"
    st.replace_applied(rows)
    assert [(r["id"], r["status"]) for r in st.applied()] == [("a", "Rejected"), ("b", "Applied")]


def test_a_job_added_during_another_runs_edit_survives(cfg):
    st = Store(cfg)
    st.add_to_queue({"id": "old", "company": "Old", "role": "SWE"})
    adder = None
    with st.edit_queue() as rows:
        adder = spawn("from resume_tools.data import load_config\nfrom resume_tools.store import Store\n"
                      "Store(load_config()).add_to_queue({'id': 'new', 'company': 'New', 'role': 'SWE'})")
        time.sleep(0.5)
        rows[0]["reason"] = "edited"
    finish(adder)
    assert {r["id"]: r["reason"] for r in st.queue()} == {"old": "edited", "new": ""}


def test_a_lock_that_cant_be_had_stops_and_names_the_file(cfg, monkeypatch):
    monkeypatch.setattr(store_mod, "LOCK_TIMEOUT", 0.1)
    st = Store(cfg)
    with try_locked(cfg.jobs_dir / ".lock") as ours:  # stands in for another run that doesn't let go
        assert ours
        with pytest.raises(SystemExit) as stop:
            st.add_to_queue({"id": "j", "company": "C", "role": "R"})
    assert str(cfg.jobs_dir / ".lock") in str(stop.value) and "nothing was changed" in str(stop.value)
    assert st.queue() == []
    assert st.add_to_queue({"id": "j", "company": "C", "role": "R"})  # free again


def test_the_lock_nests(cfg):
    with locked(cfg.jobs_dir), locked(cfg.jobs_dir):
        Store(cfg).add_applied({"id": "a"})
    with try_locked(cfg.jobs_dir / ".lock") as free:
        assert free


# ------------------------------------------------------------------ rewrites
def test_a_rewrite_that_fails_leaves_the_old_file(cfg, monkeypatch):
    job = make_job(cfg)
    meta = job.folder / "job.json"
    before = meta.read_bytes()

    def fail(*a):
        raise OSError("disk full")
    monkeypatch.setattr(store_mod.os, "replace", fail)
    job.status = "parked"
    with pytest.raises(OSError):
        job.save()
    assert meta.read_bytes() == before and not list(job.folder.glob("*.tmp"))


def make_job(cfg, jid: str = "j1", url: str = "https://example.com/1", company: str = "Examplecorp"):
    store = Store(cfg)
    row = {"id": jid, "company": company, "role": "SWE", "url": url}
    store.add_to_queue(dict(row))
    return agent.open_job(store, row)


def test_a_damaged_job_json_is_named_kept_and_not_overwritten(cfg, capsys):
    job = make_job(cfg)
    meta = job.folder / "job.json"
    meta.write_text('{"id": "j1", "comp', encoding="utf-8")
    assert Store(cfg).current() is None
    assert str(meta) in capsys.readouterr().err
    again = agent.open_job(Store(cfg), {"id": "j1", "company": "Examplecorp", "role": "SWE"})
    assert again.folder != job.folder
    assert meta.read_text(encoding="utf-8") == '{"id": "j1", "comp'


# ------------------------------------------------------------------ job links
def old_norm(url: str) -> str:
    """norm_url as it was before v9.21."""
    u = urlparse(url.strip())
    q = parse_qs(u.query)
    keep = {k: v for k, v in q.items() if k in ("gh_jid", "jobId", "jid", "id", "token")}
    path = re.sub(r"/(application|apply)/?$", "", u.path.rstrip("/"))
    return f"{u.netloc.lower().removeprefix('www.')}{path}" + (
        "?" + "&".join(f"{k}={v[0]}" for k, v in sorted(keep.items())) if keep else "")


@pytest.mark.parametrize("url", [
    "https://boards.greenhouse.io/examplecorp/jobs/1111111",
    "https://www.Example.com/careers/job/12/apply/",
    "https://example.com/careers?gh_jid=42&utm_source=x",
    "https://example.com/search?jobId=7&ref=list",
    "https://example.com/j?jid=1&id=2&token=3&page=4",
    "https://jobs.lever.co/a/0f1e2d3c/application?lever-source=LinkedIn",
    "https://example.wd1.myworkdayjobs.com/en-US/x/job/SF/SWE_R123?source=jobs",
])
def test_ids_of_links_without_the_new_parameters_do_not_change(url):
    assert norm_url(url) == old_norm(url)
    assert job_id(url) == hashlib.sha1(old_norm(url).encode()).hexdigest()[:10]


@pytest.mark.parametrize("name", ["pid", "job", "req", "jobid", "reqid", "requisitionid", "PID", "JobID", "reqId"])
def test_parameters_that_name_a_job_tell_two_jobs_apart(name):
    one, two = (f"https://careers.example.com/careers?{name}={n}&utm_source=x" for n in (1, 2))
    assert job_id(one) != job_id(two)
    assert norm_url(one).endswith(f"?{name}=1")


def test_a_stored_job_keeps_the_id_it_got(cfg):
    url = "https://careers.example.com/careers?pid=1"
    old = hashlib.sha1(old_norm(url).encode()).hexdigest()[:10]
    st = Store(cfg)
    st.add_to_queue({"id": old, "company": "Examplecorp", "role": "SWE", "url": url})
    assert st.stored_id(url) == old != job_id(url)
    assert st.stored_id("https://careers.example.com/careers?pid=2") == ""
    assert not st.add_to_queue({"company": "Examplecorp", "role": "SWE", "url": url})


def test_a_skipped_link_stays_skipped_under_its_old_id(cfg):
    url = "https://careers.example.com/careers?pid=1"
    st = Store(cfg)
    st.log("skipped", id="oldid", url=url)
    assert norm_url(url) in st.skipped_urls()


# ------------------------------------------------------------------ the Sheet outbox
def connect(cfg) -> Sheet:
    write_atomic(Store(cfg).dir / "sheet.json",
                 json.dumps({"url": "https://script.google.com/macros/s/x/exec", "token": "t"}))
    return Sheet(Store(cfg))


def change(n: str) -> dict:
    return {"action": "update", "company": n}


@pytest.fixture
def sent(cfg, monkeypatch) -> list[str]:
    got: list[str] = []
    monkeypatch.setattr(Sheet, "_call", lambda self, payload, timeout=30: got.append(payload["company"]) or {})
    return got


# A sync that is killed (no cleanup runs) when it reaches the Nth change; earlier ones arrive.
DYING_SYNC = """
import os, sys
from resume_tools.data import load_config
from resume_tools.sheet import Sheet
from resume_tools.store import Store
log, die_at, calls = sys.argv[1], int(sys.argv[2]), []
def call(self, payload, timeout=30):
    calls.append(1)
    if len(calls) == die_at:
        os._exit(3)
    with open(log, "a", encoding="utf-8") as f:
        f.write(payload["company"] + "\\n")
    return {}
Sheet._call = call
Sheet(Store(load_config())).flush()
"""


@pytest.mark.parametrize("die_at", [1, 3])  # 1: right after the outbox was moved aside, before anything was sent
def test_a_killed_sync_loses_nothing_and_sends_nothing_twice(cfg, tmp_path, sent, die_at):
    sheet = connect(cfg)
    for n in "abcd":
        sheet.enqueue(change(n))
    log = tmp_path / "arrived.txt"
    finish(spawn(DYING_SYNC, str(log), str(die_at)), code=3)
    assert sheet.sending_p.exists() and not sheet.outbox_p.exists()
    sheet.enqueue(change("e"))  # added after the run died
    assert sheet.flush() == (5 - die_at + 1, "")
    arrived = log.read_text(encoding="utf-8").split() if log.exists() else []
    assert arrived + sent == list("abcde")
    assert not sheet.sending_p.exists() and sheet.pending() == []


def test_a_run_that_died_while_putting_changes_back_does_not_double_them(cfg, sent):
    sheet = connect(cfg)
    sheet.enqueue(change("a"))
    sheet.enqueue(change("b"))
    write_atomic(sheet.sending_p, json.dumps(change("a")) + "\n")  # the outbox already starts with it
    assert sheet.flush() == (2, "")
    assert sent == ["a", "b"]


def test_changes_added_while_sending_go_too(cfg, monkeypatch):
    sheet = connect(cfg)
    sheet.enqueue(change("a"))
    got = []

    def call(self, payload, timeout=30):
        if not got:
            Sheet(Store(cfg)).enqueue(change("b"))
        got.append(payload["company"])
        return {}
    monkeypatch.setattr(Sheet, "_call", call)
    assert sheet.flush() == (2, "")
    assert got == ["a", "b"] and sheet.pending() == []


def test_what_was_not_sent_goes_back_in_front(cfg, monkeypatch):
    sheet = connect(cfg)
    for n in "abc":
        sheet.enqueue(change(n))

    def call(self, payload, timeout=30):
        if payload["company"] == "b":
            Sheet(Store(cfg)).enqueue(change("d"))
            raise SheetError("offline")
        return {}
    monkeypatch.setattr(Sheet, "_call", call)
    n, err = sheet.flush()
    assert n == 1 and "2 change(s) kept locally" in err
    assert [x["company"] for x in sheet.pending()] == ["b", "c", "d"]
    assert not sheet.sending_p.exists()


def test_a_newer_job_list_snapshot_replaces_the_unsent_one(cfg, monkeypatch):
    sheet = connect(cfg)
    sheet.push_queue([{"company": "old"}])

    def call(self, payload, timeout=30):
        Sheet(Store(cfg)).push_queue([{"company": "new"}])
        raise SheetError("offline")
    monkeypatch.setattr(Sheet, "_call", call)
    sheet.flush()
    assert [x["rows"][0]["company"] for x in sheet.pending()] == ["new"]


def test_only_one_run_sends_at_a_time(cfg, sent):
    sheet = connect(cfg)
    sheet.enqueue(change("a"))
    with try_locked(sheet.sender_p) as ours:
        assert ours
        n, why = sheet.flush()
        assert n == 0 and "Another run is sending" in why and sent == []
        sheet.enqueue(change("b"))  # nobody waits for the sender
    assert sheet.flush() == (2, "") and sent == ["a", "b"]


# ------------------------------------------------------------------ the night job
def fake_fast(cfg, store, job, archetype=None):
    """Stands in for the fast tier (which needs LaTeX)."""
    job.tex.write_text("fast", encoding="utf-8")
    job.mode = "fast:test"
    job.mark("resume")
    job.save()
    return {"label": "test", "shown": [], "gaps": [], "missing": []}


@pytest.fixture
def night(cfg, monkeypatch):
    """The night job with Claude, the network and LaTeX stubbed out. Returns a function that runs it."""
    cfg.reuse_custom = cfg.auto_referral = False
    cfg.queue_low = 0
    monkeypatch.setattr(agent.shutil, "which", lambda name: "claude" if name == "claude" else None)
    monkeypatch.setattr(agent, "do_fast", fake_fast)
    monkeypatch.setattr(agent, "pre_apply_skip", lambda *a: "")
    monkeypatch.setattr(agent, "screen_job", lambda *a: None)
    monkeypatch.setattr(agent, "pull_sheet", lambda *a: None)
    monkeypatch.setattr(agent, "migrate", lambda *a, **k: None)
    monkeypatch.setattr(agent, "fetch_into", lambda job: job.folder.joinpath("posting.md").write_text(
        (FIXTURES / "posting_backend.md").read_text(encoding="utf-8"), encoding="utf-8"))
    monkeypatch.setattr(tailor, "system_file", lambda cfg: cfg.jobs_dir / "system.md")
    monkeypatch.setattr(tailor, "_task", lambda *a: "TAILOR-TASK")
    monkeypatch.setattr(oneshot, "call", lambda *a, **k: pytest.fail("Claude was called"))
    monkeypatch.setenv("RESUME_AGENT_POINTER", "current")
    args = argparse.Namespace(refill=False, all=False, no_write=True, count=5, model=None)
    return lambda: agent._prep(args, cfg)


def ryan_opens(cfg, jid: str) -> None:
    """What `flow next` leaves behind when Ryan takes a job."""
    st = Store(cfg)
    row = next(r for r in st.queue() if r["id"] == jid)
    with pytest.MonkeyPatch.context() as m:
        m.setenv("RESUME_AGENT_POINTER", "current")
        agent.open_job(st, row)


@pytest.mark.parametrize("moment", ["before", "pre_apply_skip", "fetch_into", "screen_job", "do_fast"])
def test_the_night_job_leaves_the_job_ryan_has_open(cfg, night, monkeypatch, moment):
    cfg.reuse_custom = False
    Store(cfg).add_to_queue({"id": "j1", "company": "Examplecorp", "role": "SWE", "url": "https://example.com/1"})
    built = []

    def fast(*a, **k):
        built.append(1)
        return fake_fast(*a, **k)
    monkeypatch.setattr(agent, "do_fast", fast)
    if moment == "before":
        ryan_opens(cfg, "j1")
    else:
        real = getattr(agent, moment)

        def then_ryan_opens(*a, **k):
            result = real(*a, **k)
            ryan_opens(cfg, "j1")
            return result
        monkeypatch.setattr(agent, moment, then_ryan_opens)

    night()
    job = Store(cfg).current()
    assert job and job.id == "j1" and job.status == "in_progress"
    assert "resume" in job.steps or moment != "do_fast"  # its steps aren't taken back either
    assert len(built) == (1 if moment == "do_fast" else 0)
    assert not (cfg.jobs_dir / "prep.json").exists()


def test_the_night_job_does_not_tailor_a_job_ryan_took_meanwhile(cfg, night, monkeypatch):
    for n in (1, 2):
        job = make_job(cfg, f"j{n}", f"https://example.com/{n}", f"Company{n}")
        fake_fast(cfg, Store(cfg), job)
        job.retailor, job.status = "prep", "parked"
        job.save()
    Store(cfg).set_current(None)
    tailored = []

    def custom(cfg, claude, job, *a, **k):
        tailored.append(job.id)
        ryan_opens(cfg, "j2" if job.id == "j1" else "j1")
        return "ok"
    monkeypatch.setattr(agent, "run_custom", custom)
    night()
    assert len(tailored) == 1
    taken = Store(cfg).current()
    assert taken.id != tailored[0] and taken.status == "in_progress"
    assert Store(cfg).find_job(tailored[0]).status == "parked"


def prepared_job(cfg):
    job = make_job(cfg)
    fake_fast(cfg, Store(cfg), job)
    job.status = "parked"
    job.save()
    Store(cfg).set_current(None)
    return job


def test_the_night_job_skips_a_prepared_job_that_no_longer_passes(cfg, night, monkeypatch):
    prepared_job(cfg)
    for name in ("write_for_job", "run_custom"):
        monkeypatch.setattr(agent, name, lambda *a, **k: pytest.fail("worked on a skipped job"))
    monkeypatch.setattr(agent, "pre_apply_skip", lambda *a: "the posting is closed (test)")
    night()
    assert Store(cfg).find_job("j1").status == "skipped" and Store(cfg).queue() == []
    assert not (cfg.jobs_dir / "prep.json").exists()


def test_the_night_job_leaves_a_prepared_job_that_passes(cfg, monkeypatch, night):
    meta = prepared_job(cfg).folder / "job.json"
    before = meta.read_bytes()
    written = []
    monkeypatch.setattr(agent, "write_for_job", lambda cfg, claude, job, *a, **k: written.append(job.id) or {})
    agent._prep(argparse.Namespace(refill=False, all=False, no_write=False, count=0, model=None), cfg)
    assert written == ["j1"] and meta.read_bytes() == before


def test_the_night_job_makes_outdated_resumes_again(cfg, night, monkeypatch):
    job = prepared_job(cfg)
    job.tex.write_text("old facts", encoding="utf-8")
    (job.folder / "posting.md").write_text("Backend engineer. Python, SQL.", encoding="utf-8")
    os.utime(job.tex, (time.time() - 86400,) * 2)
    os.utime(agent.made_from(cfg, job))
    monkeypatch.setattr(agent, "RENEW_A_NIGHT", 0)
    night()
    assert job.tex.read_text(encoding="utf-8") == "old facts"
    monkeypatch.setattr(agent, "RENEW_A_NIGHT", 1)
    night()
    job = Store(cfg).find_job("j1")
    assert job.tex.read_text(encoding="utf-8") == "fast" and job.status == "parked" and "resume" in job.steps
    assert "1 prepared resume(s) were older" in (cfg.jobs_dir / "overnight.md").read_text(encoding="utf-8")


def test_the_night_job_leaves_a_prepared_job_ryan_opens_during_the_check(cfg, night, monkeypatch):
    prepared_job(cfg)

    def check(*a):
        ryan_opens(cfg, "j1")
        return "the posting is closed (test)"
    monkeypatch.setattr(agent, "pre_apply_skip", check)
    night()
    job = Store(cfg).current()
    assert job and job.id == "j1" and job.status == "in_progress"
    assert [r["id"] for r in Store(cfg).queue()] == ["j1"]


def test_the_overnight_report_is_shown_once_every_night(cfg, capsys):
    for night_no in (1, 2):  # the second night overnight_shown.md already exists
        agent.overnight(cfg, f"night {night_no}", reset=True)
        agent.show_overnight(cfg)
        assert f"night {night_no}" in capsys.readouterr().out
        assert not (cfg.jobs_dir / "overnight.md").exists()
