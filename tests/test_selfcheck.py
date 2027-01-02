"""selfcheck: the checks Ryan would otherwise do by hand after an update. Invented data, no LaTeX, no web."""

from __future__ import annotations

import json
import sys
from datetime import datetime

import pytest

from resume_tools import autofill, checks, cli, interview, selfcheck
from resume_tools.data import load_config
from resume_tools.store import Job, Store, job_id

from conftest import edit
from test_autofill_server import TOKEN, post, server  # noqa: F401  (the running local server)


@pytest.fixture(autouse=True)
def compiles(monkeypatch, workspace):
    """Every resume compiles to one page, so only the content checks speak. LaTeX itself is not needed."""
    path = workspace / "config.toml"
    path.write_text(path.read_text(encoding="utf-8") + f'latex_cmd = "{sys.executable.replace(chr(92), "/")}"\n',
                    encoding="utf-8")
    monkeypatch.setattr(checks, "compile_tex", lambda *a, **k: checks.Report(compiled=True, pages=1))
    monkeypatch.setattr(checks, "pdf_checks", lambda rep: None)


def said(capsys, cfg) -> list[str]:
    selfcheck.run(cfg)
    capsys.readouterr()
    cli.show_selfcheck(cfg)
    return capsys.readouterr().out.splitlines()


def queue(store, company, location="San Francisco, CA", posting="", **extra):
    url = f"https://boards.greenhouse.io/{company.lower()}/jobs/{sum(map(ord, company))}"
    row = {"id": job_id(url), "company": company, "role": "Software Engineer", "location": location, "url": url,
           "source": "sweep", "score": "5", **extra}
    assert store.add_to_queue(row)
    if posting:
        store.postings_dir.mkdir(parents=True, exist_ok=True)
        (store.postings_dir / f"{row['id']}.md").write_text(posting, encoding="utf-8")
    return row


def test_all_is_well_prints_nothing(cfg, capsys):
    queue(Store(cfg), "Examplecorp", posting="We welcome new graduates. Python and SQL.")
    assert said(capsys, cfg) == []
    assert json.loads((cfg.jobs_dir / "selfcheck.json").read_text(encoding="utf-8"))["problems"] == []


def test_a_wrong_setting_name_and_the_line_goes_once_fixed(workspace, capsys):
    path = workspace / "config.toml"
    good = path.read_text(encoding="utf-8")
    path.write_text(good + "daily_gaol = 3\n", encoding="utf-8")
    cfg = load_config()
    [line] = said(capsys, cfg)
    assert '"daily_gaol" is not a setting, did you mean "daily_goal"?' in line and line.endswith("notepad config.toml")
    path.write_text(good, encoding="utf-8")
    assert said(capsys, cfg) == []


def test_a_rule_line_that_cannot_be_read(cfg, capsys):
    (cfg.data_dir / "company_rules.md").write_text("- cap: Examplecorp | max: lots\n", encoding="utf-8")
    [line] = said(capsys, cfg)
    assert "rule not understood" in line and r"notepad data\company_rules.md" in line


def test_an_archetype_with_a_year_the_bank_does_not_have(cfg, base_tex, capsys):
    folder = cfg.data_dir / "archetypes"
    folder.mkdir(exist_ok=True)
    for old in folder.glob("*.tex"):
        old.unlink()
    (folder / "good.tex").write_text(base_tex, encoding="utf-8")
    bad = edit(base_tex, r"\resumeItem{Built a ", r"\resumeItem{Since the 1987 rewrite, built a ")
    (folder / "old_year.tex").write_text(bad, encoding="utf-8")
    [line] = said(capsys, cfg)
    assert "data/archetypes/old_year.tex fails its check" in line and "1987" in line
    assert line.endswith("python -m resume_tools check data\\archetypes\\old_year.tex")
    assert not list(folder.glob("*.pdf"))  # checked on a copy


def test_no_latex_is_one_line(cfg, capsys):
    cfg.latex_cmd = "no-such-latex"
    [line] = said(capsys, cfg)
    assert "LaTeX" in line


def test_a_row_from_another_state_is_dropped_with_the_reason(cfg, capsys):
    store = Store(cfg)
    away = queue(store, "Farawayco", location="Austin, TX")
    queue(store, "Examplecorp")
    [line] = said(capsys, cfg)
    assert "Farawayco" in line and "Austin, TX" in line and line.endswith(f"applyto {away['url']}")
    assert [r["company"] for r in store.queue()] == ["Examplecorp"]
    skip = [h for h in store.history() if h.get("event") == "skipped"]
    assert skip[-1]["id"] == away["id"] and "Austin, TX" in skip[-1]["reason"]
    assert said(capsys, cfg) == []


def test_a_saved_posting_is_screened_again_and_hand_added_jobs_stay(cfg, capsys):
    store = Store(cfg)
    text = "Requirements: an active Top Secret security clearance is required."
    queue(store, "Secretco", posting=text)
    queue(store, "Chosenco", posting=text, source="added by Ryan")
    [line] = said(capsys, cfg)
    assert "Secretco" in line and "clearance" in line
    assert [r["company"] for r in store.queue()] == ["Chosenco"]


def test_a_prepared_row_is_only_reported(cfg, capsys):
    store = Store(cfg)
    row = queue(store, "Readyco", location="Austin, TX")
    folder = cfg.resumes_dir / "Readyco"
    folder.mkdir()
    Job(id=row["id"], company="Readyco", role="Software Engineer", folder=folder, url=row["url"],
        steps={"resume": "done"}).save()
    [line] = said(capsys, cfg)
    assert "It is prepared, so it stays on your list" in line and f'skip --url "{row["url"]}"' in line
    assert [r["company"] for r in store.queue()] == ["Readyco"]


def test_skip_by_link_leaves_the_job_in_progress_alone(cfg, capsys):
    store = Store(cfg)
    row = queue(store, "Readyco")
    folder = cfg.resumes_dir / "Openco"
    folder.mkdir()
    open_job = Job(id="open1", company="Openco", role="Software Engineer", folder=folder, url="https://x.test/1")
    open_job.save()
    store.set_current(open_job)
    cli.main(["skip", "--url", row["url"]])
    assert Store(cfg).current().id == "open1" and not Store(cfg).queue()


def interview_at(cfg, when: str, body: str, kind: str = "Technical Interview"):
    e, _ = interview.add(cfg, "Examplecorp", kind)
    key = "when" if e["kind"] == "interview" else "deadline"
    e.update({key: when, "email": "Interview\n" + body, "created": "2026-11-20T09:00", "deadline_guess": False})
    interview.update(cfg, e)
    return e


@pytest.mark.parametrize("body", [
    "Your interview is on Thursday, December 3 at 2:00 PM PT.",
    "Your interview is on December 3 at 5pm ET.",
    "Date: 12/3\nTime: 2:00 - 2:45 p.m. Pacific",
    "Join us Dec 3 from 2-3pm.",
    "Let's talk on 2026-12-03 14:00.",
    "We will see you on December 3 at 3pm CET.",  # a zone that isn't converted: nothing to compare
    "Looking forward to it!",
])
def test_an_interview_time_that_is_in_the_email(cfg, capsys, body):
    interview_at(cfg, "2026-12-03T14:00", body)
    assert said(capsys, cfg) == []


@pytest.mark.parametrize("body", [
    "Your interview is on December 3 at 3:00 PM PT. Bring a laptop.",
    "Your interview is on December 3 at 2:00 PM ET. Bring a laptop.",
    "Your interview is on December 4 at 2:00 PM PT. Bring a laptop.",
    "Join us Dec 3 from 1-2pm. Bring a laptop.",
])
def test_an_interview_an_hour_or_a_day_off_is_marked_and_not_changed(cfg, capsys, body):
    e = interview_at(cfg, "2026-12-03T14:00", body)
    [line] = said(capsys, cfg)
    assert "check the time" in line and body.split(". Bring")[0] in line and f"interview set {e['n']}" in line
    cli.main(["interviews"])
    shown = capsys.readouterr().out
    assert "[check the time]" in shown and "the email says:" in shown
    assert interview.load(cfg)[0]["when"] == "2026-12-03T14:00"
    cli.main(["interview", "set", str(e["n"]), "--when", "2026-12-03 14:00"])  # his own word ends it
    assert said(capsys, cfg) == []


def test_a_deadline_is_compared_by_its_date_and_a_counted_one_is_not(cfg, capsys):
    interview_at(cfg, "2026-12-03T23:59", "Complete the assessment by December 3.", "Online Assessment")
    assert said(capsys, cfg) == []
    e = interview.load(cfg)[0]
    e["deadline"] = "2026-12-05T23:59"
    interview.update(cfg, e)
    assert "check the time" in said(capsys, cfg)[0]
    e["email"] = "Complete it within 5 days."
    interview.update(cfg, e)
    assert said(capsys, cfg) == []


def test_a_time_moved_by_a_later_email_is_compared_with_that_email(cfg, capsys):
    received = datetime(2026, 11, 20, 9)
    first = {"Subject": "Interview", "Body": "You are scheduled for December 3 at 2pm."}
    later = {"Subject": "Rescheduled", "Body": "Your interview was moved to December 4 at 10am."}
    interview.add(cfg, "Examplecorp", "Technical Interview", email=first, received=received, msg_id="a")
    e, _ = interview.add(cfg, "Examplecorp", "Technical Interview", email=later, received=received, msg_id="b")
    assert e["when"] == "2026-12-04T10:00"
    assert interview.doubt({**e, "created": received.isoformat()}) == ""  # the entry was made when the emails came, not today


def test_an_old_userscript(cfg, server, capsys):  # noqa: F811
    latest = autofill.script_version()
    assert said(capsys, cfg) == []  # no script has called yet
    post(server, "/handshake", {"token": TOKEN, "items": []})  # a script from before the version was sent
    [line] = said(capsys, cfg)
    assert line.endswith("python -m resume_tools autofill install")
    post(server, "/handshake", {"token": TOKEN, "items": [], "version": "1.8"})
    assert len(said(capsys, cfg)) == 1
    post(server, "/handshake", {"token": TOKEN, "items": [], "version": latest})
    assert said(capsys, cfg) == []


def test_the_plan_says_when_a_newer_userscript_is_ready(cfg, server, monkeypatch):  # noqa: F811
    monkeypatch.setattr(autofill, "job_for", lambda url: autofill.STATE.current)
    monkeypatch.setattr(autofill, "build_plan", lambda *a, **k: {"fills": [], "missing": [], "notes": []})
    autofill.STATE.current.pdf = autofill.STATE.current.cover_pdf = cfg.jobs_dir / "none.pdf"
    for version, update in (("", True), ("1.8", True), (autofill.script_version(), False)):
        _, body = post(server, "/plan", {"token": TOKEN, "version": version, "fields": []})
        assert json.loads(body)["update"] is update


def test_the_served_script_sends_its_version(cfg, monkeypatch):
    monkeypatch.setattr(autofill.STATE, "cfg", cfg)
    script = autofill.userscript()
    assert f"const VERSION = '{autofill.script_version()}';" in script and "version: VERSION" in script
    assert "A newer version is ready: " in script


def test_the_night_job_runs_it_and_the_hourly_pass_does_not(cfg, monkeypatch):
    ran = []
    monkeypatch.setattr(selfcheck, "run", lambda c: ran.append(1) or [])
    for name in ("_prep", "_prep_forms", "_prep_extras"):
        monkeypatch.setattr(cli, name, lambda *a: None)
    cli.main(["prep", "--count", "0", "--no-write"])
    assert not ran
    cli.main(["prep"])
    assert ran == [1]
    cfg_file = cfg.data_dir.parent / "config.toml"
    cfg_file.write_text(cfg_file.read_text(encoding="utf-8") + "night_custom = 0\n", encoding="utf-8")
    monkeypatch.setattr(cli, "_prep", lambda a, c: setattr(a, "count", c.night_custom))  # what _prep does
    cli.main(["prep"])
    assert ran == [1, 1]


def test_jobstatus_prints_what_the_last_run_found(cfg, capsys):
    queue(Store(cfg), "Farawayco", location="Austin, TX")
    selfcheck.run(cfg)
    capsys.readouterr()
    cli.main(["status"])
    assert "Selfcheck: Took Farawayco" in capsys.readouterr().out
