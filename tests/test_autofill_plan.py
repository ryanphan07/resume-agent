"""What autofill may put on a page: only this page's own job, and only drafted answers that passed their checks.
Claude is stubbed. The userscript's two marked rules are run with node when it is installed."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from resume_tools import autofill, writer
from resume_tools.cli import open_job
from resume_tools.store import Store

USERSCRIPT = Path(autofill.__file__).parent / "data" / "autofill.user.js"
QUESTION = "Why do you want to work at Examplecorp?"
FIELDS = [{"id": "f1", "label": "Email", "type": "text", "required": True},
          {"id": "f2", "label": QUESTION, "type": "textarea", "required": True}]


def make_job(cfg, jid: str, url: str, company: str = "Examplecorp"):
    job = open_job(Store(cfg), {"id": jid, "company": company, "role": "Software Engineer", "url": url})
    job.pdf.write_bytes(b"%PDF-1.4")
    return job


def stub_claude(monkeypatch, text: str) -> None:
    monkeypatch.setattr(writer, "_task", lambda *a: "task")  # it reads the resume PDF, which needs LaTeX
    monkeypatch.setattr(writer, "_call", lambda *a, **k: text)


def test_form_with_an_undrafted_essay_is_filled(cfg, monkeypatch):
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    stub_claude(monkeypatch, "=== ANSWER 1 ===\nExamplecorp builds tools I would like to help build.\n")
    plan = autofill.build_plan(cfg, job, FIELDS, "claude", {})
    values = {f["id"]: f["value"] for f in plan["fills"]}
    assert values["f1"] == "planted.person@example.org"
    assert values["f2"].startswith("Examplecorp builds")
    assert plan["missing"] == []


def test_answer_with_an_invented_number_is_neither_filled_nor_saved(cfg, monkeypatch, capsys):
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    stub_claude(monkeypatch, "=== ANSWER 1 ===\nAt Examplecorp I would repeat my 9731% speedup.\n")
    plan = autofill.build_plan(cfg, job, FIELDS, "claude", {})
    assert [f["id"] for f in plan["fills"]] == ["f1"]
    assert plan["missing"] == ["f2"]
    assert any("failed its checks" in n and "9731" in n for n in plan["notes"])
    assert "9731" not in writer.drafted(job)
    assert "Not saved" in capsys.readouterr().out
    # The next load of the same form must not find it as a saved draft either.
    assert [f["id"] for f in autofill.build_plan(cfg, job, FIELDS, "claude", {})["fills"]] == ["f1"]


def test_only_the_failed_answer_is_dropped(cfg, monkeypatch):
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    stub_claude(monkeypatch, "=== ANSWER 1 ===\nExamplecorp builds useful tools.\n"
                             "=== ANSWER 2 ===\nI used Kafka at scale.\n")
    fields = FIELDS + [{"id": "f3", "label": "Describe a system you built.", "type": "textarea", "required": False}]
    plan = autofill.build_plan(cfg, job, fields, "claude", {})
    assert {f["id"] for f in plan["fills"]} == {"f1", "f2"}
    assert plan["missing"] == ["f3"]
    assert "Kafka" not in writer.drafted(job)


def test_cover_letter_that_failed_the_writers_checks_is_not_attached(cfg, monkeypatch):
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    stub_claude(monkeypatch, "=== COVER LETTER ===\nI would like to join you — my work fits.\n")
    fields = [{"id": "c", "label": "Cover Letter", "type": "file", "required": False}]
    plan = autofill.build_plan(cfg, job, fields, "claude", {})
    assert plan["fills"] == [] and plan["missing"] == ["c"]
    assert any("Cover letter left for you" in n for n in plan["notes"])
    assert not job.cover_pdf.exists()
    assert (job.folder / "cover_letter_draft.txt").exists()


def test_job_for_returns_only_the_pages_own_job(cfg, monkeypatch):
    other = make_job(cfg, "b2", "https://jobs.lever.co/other/22222222-2222-2222-2222-222222222222", "Otherco")
    cur = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    monkeypatch.setattr(autofill.STATE, "cfg", cfg)
    monkeypatch.setattr(autofill.STATE, "current", cur)
    assert autofill.job_for("https://boards.greenhouse.io/examplecorp/jobs/1111111#app").id == cur.id
    assert autofill.job_for("https://example.org/careers/apply").id == cur.id  # no ids: the current job
    assert autofill.job_for(other.url + "/apply").id == other.id
    assert autofill.job_for("https://boards.greenhouse.io/stranger/jobs/9999999") is None
    monkeypatch.setattr(cur, "url", "https://example.org/careers/apply")  # the job's own URL has no ids
    assert autofill.job_for("https://boards.greenhouse.io/stranger/jobs/9999999").id == cur.id


def test_another_jobs_page_gets_no_plan(cfg, monkeypatch):
    cur = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    for name, value in (("cfg", cfg), ("current", cur), ("token", "t"), ("claude", None), ("filled", set())):
        monkeypatch.setattr(autofill.STATE, name, value)
    server = ThreadingHTTPServer(("127.0.0.1", 0), autofill.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def plan(url: str) -> dict:
        body = json.dumps({"token": "t", "url": url, "fields": FIELDS}).encode()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{server.server_port}/plan", body, timeout=10) as r:
            return json.loads(r.read())

    try:
        res = plan("https://boards.greenhouse.io/stranger/jobs/9999999")
        assert res["ok"] is False and "isn't a job on your list" in res["error"]
        assert "fills" not in res and "resume" not in res and not autofill.STATE.filled
        assert plan(cur.url)["ok"] is True
        assert autofill.STATE.filled == {cur.id}
    finally:
        server.shutdown()
        server.server_close()
        while not autofill.EVENTS.empty():
            autofill.EVENTS.get_nowait()


def run_userscript_rules(script: str) -> object:
    """Run the userscript's "// [tested]" blocks plus `script` (which prints JSON) in node."""
    source = USERSCRIPT.read_text(encoding="utf-8")
    blocks = [part.split("// [/tested]")[0] for part in source.split("// [tested]")[1:]]
    assert len(blocks) == 2
    code = "".join("// " + b for b in blocks) + script
    res = subprocess.run([shutil.which("node"), "-"], input=code, capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


@needs_node
def test_best_option_never_guesses():
    cases = [
        (["Yes", "No, not now", "Not at this time"], "No", "No, not now"),
        (["Yes", "I am available now", "Now or later"], "No", None),  # "now" is not the word "no"
        (["Male", "Female"], "male", "Male"),
        (["Decline to self-identify.", "Asian"], "Decline to self identify", "Decline to self-identify."),
        (["University of California - Berkeley", "University of California - Davis"],
         "University of California, Berkeley", "University of California - Berkeley"),
        (["No, I am not a veteran", "No, I do not wish to answer"], "No", None),  # two options start with it
        (["United States of America", "United Kingdom"], "United States", "United States of America"),
        (["Berkeley, California"], "Berkeley, CA", None),
        (["Yes", "No"], "", None),
    ]
    got = run_userscript_rules(
        f"console.log(JSON.stringify({json.dumps([c[:2] for c in cases])}.map(([opts, want]) => {{"
        " const p = bestOption(opts.map(innerText => ({ innerText })), want); return p ? p.innerText : null; })));")
    assert got == [c[2] for c in cases]


@needs_node
def test_submit_is_proven_only_by_a_filled_page_or_a_confirmation_path():
    thanks = "Thank you for applying!"
    cases = [
        (thanks, "/examplecorp/jobs/1111111", True, True),
        (thanks, "/examplecorp/jobs/1111111", False, False),  # just a page with that wording
        (thanks, "/examplecorp/jobs/1111111/confirmation", False, True),
        (thanks, "/examplecorp/22222222/thanks", False, True),
        (thanks, "/blog/how-confirmation-works", False, False),
        ("Thank you for your interest in Examplecorp.", "/jobs/1111111/confirmation", True, False),
        ("Apply for this job", "/jobs/1111111/confirmation", True, False),
    ]
    got = run_userscript_rules(
        f"console.log(JSON.stringify({json.dumps([c[:3] for c in cases])}.map(c => provesSubmit(...c))));")
    assert got == [c[3] for c in cases]


@needs_node
def test_userscript_parses():
    res = subprocess.run([shutil.which("node"), "--check", str(USERSCRIPT)], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
