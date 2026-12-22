""""Applied" means submitted: which page reports and key presses record a job, and what happens when applied.csv
can't be written."""

from __future__ import annotations

import queue

import pytest

from resume_tools import autofill, store as store_mod
from resume_tools import cli as agent
from resume_tools.store import Store

URL = "https://boards.greenhouse.io/examplecorp/jobs/1111111"


def make_job(cfg, url: str = URL):
    store = Store(cfg)
    row = {"id": "a1", "company": "Examplecorp", "role": "Software Engineer", "url": url}
    store.add_to_queue(dict(row))
    return agent.open_job(store, row)


class Pages:
    """Stands in for autofill.EVENTS: hands out the page reports, then presses q so the prompt returns."""

    def __init__(self, *events):
        self.events = list(events)

    def get_nowait(self):
        if self.events:
            return self.events.pop(0)
        agent._LINES.put("q")
        raise queue.Empty

    def empty(self):
        return True


@pytest.fixture
def keys(monkeypatch):
    """A fresh keyboard queue with no real keyboard behind it."""
    lines = queue.Queue()
    monkeypatch.setattr(agent, "_LINES", lines)
    monkeypatch.setattr(agent, "_start_reader", lambda: None)
    monkeypatch.setattr(agent, "_reader", object())
    monkeypatch.setattr(autofill.STATE, "filled", set())
    return lines


def ask(monkeypatch, job, page_url: str) -> str:
    monkeypatch.setattr(autofill, "EVENTS", Pages({"type": "submitted", "url": page_url}))
    return agent._ask_or_submitted("> ", job)


@pytest.mark.parametrize("page", [
    "https://boards.greenhouse.io/other/jobs/9999999",
    "https://boards.greenhouse.io/other/jobs/9999999/confirmation",
    "https://example.org/confirmation",  # no id, and this job's form was never filled
])
def test_a_report_from_another_page_does_not_record(cfg, keys, monkeypatch, capsys, page):
    assert ask(monkeypatch, make_job(cfg), page) == "q"
    assert "nothing was recorded" in capsys.readouterr().out


def test_this_jobs_page_records(cfg, keys, monkeypatch):
    assert ask(monkeypatch, make_job(cfg), URL + "/confirmation") == ""


def test_a_page_with_no_id_records_only_after_this_jobs_form_was_filled(cfg, keys, monkeypatch):
    job = make_job(cfg)
    autofill.STATE.filled.add("another-job")
    assert ask(monkeypatch, job, "https://example.org/thanks") == "q"
    autofill.STATE.filled.add(job.id)
    assert ask(monkeypatch, job, "https://example.org/thanks") == ""


@pytest.fixture
def kit(cfg, keys, monkeypatch):
    """run_kit on one job with no browser or clipboard. `presses` are typed one per prompt; `runs` lists CLI calls."""
    job = make_job(cfg)
    presses, runs = [], []
    monkeypatch.setattr(agent, "_start_reader", lambda: keys.put(presses.pop(0)))
    monkeypatch.setattr(agent, "_open", lambda *a: None)
    monkeypatch.setattr(agent, "_clipboard_set", lambda *a: False)
    monkeypatch.setattr(agent, "_cli", lambda *a, **k: runs.append(a) or "NOT RECORDED: applied.csv is open.")
    monkeypatch.setattr(autofill, "EVENTS", queue.Queue())
    monkeypatch.setattr(autofill.STATE, "current", None)
    return job, presses, runs


def test_a_leftover_enter_does_not_record_the_next_job(cfg, keys, kit):
    job, presses, runs = kit
    keys.put("")
    presses.append("q")
    assert agent.run_kit(cfg, job, {}) == "stop"
    assert runs == []


def test_kitpilot_stays_on_a_job_that_done_did_not_record(cfg, kit, capsys):
    job, presses, runs = kit
    presses.extend(["", "q"])
    assert agent.run_kit(cfg, job, {}) == "stop"
    assert [r[0] for r in runs] == ["done"]
    assert "NOT RECORDED" in capsys.readouterr().out


def test_end_of_input_survives_the_drain(keys):
    for item in ("", None, ""):
        keys.put(item)
    agent._drop_waiting_keys()
    assert keys.get_nowait() is None


def test_a_locked_applied_list_loses_nothing(cfg, monkeypatch, capsys):
    job = make_job(cfg)
    write = store_mod._write_csv

    def locked(path, fields, rows):
        if path.name == "applied.csv":
            raise PermissionError(13, "Permission denied")
        write(path, fields, rows)

    monkeypatch.setattr(store_mod, "_write_csv", locked)
    with pytest.raises(SystemExit) as e:
        agent.main(["done"])
    assert "NOT RECORDED" in str(e.value.code) and "Excel" in str(e.value.code)
    store = Store(cfg)
    assert store.current().id == job.id and store.current().status == "in_progress"
    assert store.applied() == [] and [r["id"] for r in store.queue()] == [job.id]

    monkeypatch.setattr(store_mod, "_write_csv", write)
    agent.main(["done"])
    store = Store(cfg)
    assert [r["id"] for r in store.applied()] == [job.id]
    assert store.current() is None and store.queue() == []
