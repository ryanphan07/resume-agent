"""The Apply board (resume_tools/board.py, prepare.py): its own server, what the page can press, and the path from an
opened form to a recorded application. No browser, no Claude; steps that would start a process are recorded instead."""

import json
import re
import shutil
import subprocess
import threading
import time
import tomllib
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from resume_tools import autofill, board, chats, cli, prepare, similar, story
from resume_tools import interview as I
from resume_tools.board import Refuse
from resume_tools.data import load_config
from resume_tools.store import Store, job_id

ASHBY = "https://jobs.ashbyhq.com/{}/00000000-0000-4000-8000-{:012d}"


class FakeTask:
    """What Board.run returns, without a process: the test says how it ended."""

    def __init__(self, name, title, argv, data, jid, done):
        self.id, self.name, self.title, self.argv, self.data, self.jid, self._done = f"t{id(self)}", name, title, argv, data, jid, done
        self.running, self.stopped, self.result, self.last, self.lines, self.started, self.ended = True, False, {}, "", [], 0, 0
        self.taken = False

    def end(self, last="", **result):
        self.running, self.result, self.last = False, result, last
        self._done and self._done(self)

    def stop(self):
        self.running, self.stopped = False, True

    def brief(self):
        return {"id": self.id, "name": self.name, "ok": True, "last": self.last, "running": self.running}


@pytest.fixture
def b(cfg, monkeypatch):
    """A board whose links, windows, clipboard and processes are only written down."""
    monkeypatch.setattr(cli, "_clipboard_set", lambda text: True)
    monkeypatch.setattr(autofill, "start", lambda *a: True)
    for k, v in (("current", None), ("filled", set()), ("given", {}), ("edits", {}), ("cfg", cfg)):
        monkeypatch.setattr(autofill.STATE, k, v)
    opened: list = []
    bd = board.Board(cfg, open_=lambda u: opened.append(str(u)))
    bd.opened, bd.windows = opened, []
    bd.window = lambda title, argv: bd.windows.append(argv)
    bd.in_background = lambda fn, *a: fn(*a)
    bd.record = lambda jid, how: bd.write_down(jid, how)

    def run(name, title, argv, data=None, jid="", opens=False, done=None):
        if any(t.running and t.name == name and t.jid == jid for t in bd.tasks):
            raise Refuse(f"{title} is already running.")  # as Board.run does
        t = FakeTask(name, title, argv, data, jid, done)
        bd.tasks.append(t)
        return t
    bd.run = run
    return bd


def listed(cfg, *companies, resume=True):
    """Jobs on the list, best first, each with a folder and a resume. Returns their ids."""
    store, ids = Store(cfg), []
    for n, company in enumerate(companies):
        url = ASHBY.format(company.lower(), n + 1)
        jid = job_id(url)
        store.add_to_queue({"id": jid, "company": company, "role": "Software Engineer", "url": url, "score": str(20 - n),
                            "date_posted": date.today().isoformat(), "source": "test", "base_hint": "SWE"})
        if resume:
            job = prepare.adopt(store, jid)
            (job.folder / "posting.md").write_text("Python and Kubernetes. $120,000 - $150,000", encoding="utf-8")
            job.pdf.write_bytes(b"%PDF-1.4 test")
            job.mark("posting")
            job.mark("resume")
            job.save()
        ids.append(jid)
    return ids


def applied(cfg, jid="a1", company="Acme", days=0, status="Applied"):
    Store(cfg).add_applied({"id": jid, "company": company, "role": "Engineer", "status": status, "url": "",
                            "date_applied": (date.today() - timedelta(days=days)).isoformat()})
    return jid


# ---------------------------------------------------------------- the server
@pytest.fixture
def web(b):
    server = board.serve(b, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    with httpx.Client(base_url=base) as c:
        yield c, b
    server.shutdown()
    server.server_close()


def test_nothing_is_shown_without_the_key(web):
    c, b = web
    assert c.get("/ping").json() == {"app": "apply-board"}
    for path in ("/api/state", "/api/pulse", "/api/job?id=x", "/file/applications.csv", "/?in=1", "/?key=wrong"):
        r = c.get(path)
        assert r.status_code == 403 and b.key not in r.text, path
    assert c.post("/api/do", json={"do": "stop"}, headers={"X-Board": "1"}).status_code == 403


def test_the_key_becomes_a_cookie_that_other_sites_cannot_use(web):
    c, b = web
    r = c.get(f"/?key={b.key}")
    assert (r.status_code, r.headers["location"]) == (303, "/")
    assert "HttpOnly" in r.headers["set-cookie"] and "SameSite=Strict" in r.headers["set-cookie"]
    page = c.get("/")
    assert page.status_code == 200 and "default-src 'none'" in page.headers["content-security-policy"]
    assert b.key not in page.text and "__NONCE__" not in page.text
    assert c.get("/api/state").json()["goal"] == b.cfg.daily_goal


def test_only_the_boards_own_page_can_press_a_button(web):
    c, b = web
    c.get(f"/?key={b.key}")
    assert c.post("/api/do", json={"do": "stop"}).status_code == 403  # a form on another site can't send the header
    assert c.get("/api/state", headers={"Host": "evil.example:80"}).status_code == 403
    assert c.post("/api/do", json={"do": "stop"}, headers={"X-Board": "1"}).json()["ok"] is True
    for bad in ("__init__", "run", "nope", None, 7):
        assert c.post("/api/do", json={"do": bad}, headers={"X-Board": "1"}).status_code == 400
    assert c.post("/api/do", content=b"[1]", headers={"X-Board": "1"}).status_code == 400


def test_a_page_opened_from_another_site_opens_itself_once_more(web):
    c, _ = web
    r = c.get("/")  # the browser kept the cookie back
    assert r.status_code == 200 and 'location.replace("/?in=1" + location.hash)' in r.text
    assert c.get("/?in=1").status_code == 403  # and it does not go round in circles


def test_only_files_of_the_agent_are_served(web, tmp_path):
    c, b = web
    jid = listed(b.cfg, "Acme")[0]
    c.get(f"/?key={b.key}")
    assert c.get(f"/file/{jid}/resume.pdf").content.startswith(b"%PDF")
    assert c.get(f"/file/{jid}/cover.pdf").status_code == 404
    assert c.get("/file/../../config.toml").status_code == 404
    secret = tmp_path / "secret.txt"
    secret.write_text("x")
    assert b._inside(str(secret)) is None


def test_a_wrong_button_press_is_an_answer_not_a_crash(web):
    c, b = web
    c.get(f"/?key={b.key}")
    r = c.post("/api/do", json={"do": "apply", "id": "gone"}, headers={"X-Board": "1"}).json()
    assert r["ok"] is False and "list" in r["error"]


def test_no_action_can_submit_or_name_a_command():
    code = Path(board.__file__).read_text(encoding="utf-8")
    assert "shell=True" not in code
    page = board.PAGE.read_text(encoding="utf-8")
    assert "innerHTML" not in page and "insertAdjacentHTML" not in page and "document.write" not in page
    used = set(re.findall(r'\bact\("([a-z_]+)"', page))
    assert used and all(hasattr(board.Board, f"act_{u}") for u in used)


# ---------------------------------------------------------------- applying
def test_from_start_to_recorded_to_the_next_form(b):
    first, second = listed(b.cfg, "Acme", "Beta")
    b.act_start({"mode": "best", "goal": 5})
    assert b.apply["stage"] == "ready" and Store(b.cfg).current().id == first
    b.tasks[-1].end(state="ok", check=["asks for a portfolio"])
    assert b.apply["stage"] == "open" and b.opened[-1] == ASHBY.format("acme", 1) and b.apply["check"] == ["asks for a portfolio"]
    b.heard({"type": "filled", "url": ASHBY.format("acme", 1) + "/application", "missing": 2})
    assert (b.apply["stage"], b.apply["missing"]) == ("filled", 2)
    autofill.STATE.given[first] = {"Why us?": "Because."}
    b.heard({"type": "submitted", "url": ASHBY.format("acme", 1) + "/application"})
    rows = Store(b.cfg).applied()
    assert [r["company"] for r in rows] == ["Acme"] and first not in {r["id"] for r in Store(b.cfg).queue()}
    assert b.job_view(first)["sent"] == {"Why us?": "Because."}
    assert b.apply["id"] == second and b.apply["stage"] == "ready" and b.session["done"] == 1
    b.heard({"type": "submitted", "url": ASHBY.format("acme", 1)})  # the thank-you page loaded again
    assert len(Store(b.cfg).applied()) == 1


def test_a_submission_reported_twice_is_written_and_counted_once(b):
    first, second = listed(b.cfg, "Acme", "Beta")
    b.act_start({"mode": "best", "goal": 5})
    b.tasks[-1].end(state="ok")
    waiting = []
    b.record = lambda jid, how: waiting.append((jid, how))  # both arrive before the first is written
    for _ in range(2):
        b.heard({"type": "submitted", "url": ASHBY.format("acme", 1) + "/application"})
    for jid, how in waiting:
        b.write_down(jid, how)
    assert len(waiting) == 2 and b.session["done"] == 1 and b.apply["id"] == second
    assert sum(t["text"].startswith("Recorded Acme") for t in b.toasts) == 1
    history = (b.cfg.jobs_dir / "history.jsonl").read_text(encoding="utf-8")
    assert sum(json.loads(line)["event"] == "applied" for line in history.splitlines()) == 1


def test_a_job_recorded_somewhere_else_is_closed_but_not_counted(b):
    first, second = listed(b.cfg, "Acme", "Beta")
    b.act_start({"mode": "best", "goal": 5})
    b.tasks[-1].end(state="ok")
    store = Store(b.cfg)
    cli.record_applied(b.cfg, store, cli.load_project(b.cfg), store.find_job(first), send=False)  # typed /done
    b.write_down(first, "recorded in the board")
    assert b.session["done"] == 0 and b.apply["id"] == second
    assert any(t["text"] == "Acme was already recorded." for t in b.toasts)


def test_a_session_that_cannot_start_is_not_left_on(b, monkeypatch):
    jid = listed(b.cfg, "Acme")[0]
    b.make_current(jid)
    monkeypatch.setattr(b, "start_filler", lambda: False)
    with pytest.raises(Refuse, match="kitpilot is open"):
        b.act_start({"mode": "best"})
    assert b.session["on"] is False


def test_a_missing_resumes_folder_does_not_break_the_page(b):
    shutil.rmtree(b.cfg.resumes_dir)
    assert b.version() and b.jobs() == {}


def test_the_build_tool_is_not_read_as_a_skill():
    pf = SimpleNamespace(bank="", corpus="")
    with pytest.MonkeyPatch.context() as m:
        m.setattr(similar, "vocabulary", lambda bank: ["Make", "CMake", "Python"])
        assert cli.skill_terms(pf)[0] == ["CMake", "Python"]


def test_a_submission_that_matches_no_job_is_not_recorded(b):
    jid = listed(b.cfg, "Acme")[0]
    b.act_apply({"id": jid})
    b.tasks[-1].end(state="ok")
    b.heard({"type": "submitted", "url": "https://jobs.lever.co/other/11111111-1111-4111-8111-111111111111"})
    b.heard({"type": "submitted", "url": "https://careers.example.com/thanks"})  # names no job, and nothing was filled
    assert Store(b.cfg).applied() == [] and "matches no job" in b.toasts[-1]["text"]


def test_a_submission_from_a_tab_left_open_is_recorded_for_its_own_job(b):
    first, second = listed(b.cfg, "Acme", "Beta")
    for jid in (first, second):
        b.act_apply({"id": jid})
        b.tasks[-1].end(state="ok")
    b.heard({"type": "submitted", "url": ASHBY.format("acme", 1)})
    assert [r["id"] for r in Store(b.cfg).applied()] == [first]
    assert b.apply["id"] == second and Store(b.cfg).current().id == second


def test_a_session_passes_a_deal_breaker_and_undo_brings_it_back(b):
    first, second = listed(b.cfg, "Acme", "Beta")
    b.act_start({"mode": "best"})
    b.tasks[-1].end(state="blocked", why="needs 5 years")
    assert b.apply["id"] == second and first not in {r["id"] for r in Store(b.cfg).queue()}
    undo = b.toasts[-1]["undo"] or b.toasts[-2]["undo"]
    b.act_unskip({k: v for k, v in undo.items() if k != "do"})
    assert Store(b.cfg).queue()[0]["id"] == first


def test_one_job_asks_before_it_passes_a_deal_breaker(b):
    jid = listed(b.cfg, "Acme")[0]
    b.act_apply({"id": jid})
    b.tasks[-1].end(state="blocked", why="needs 5 years")
    assert b.apply["stage"] == "blocked" and b.opened == [] and Store(b.cfg).queue()
    b.act_apply({"id": jid, "anyway": True})
    assert b.tasks[-1].data["anyway"] is True


def test_an_old_preparation_does_not_open_a_form(b):
    first, second = listed(b.cfg, "Acme", "Beta")
    b.act_apply({"id": first})
    old = b.tasks[-1]
    b.act_apply({"id": second})
    old.end(state="ok")
    assert old.stopped and b.opened == [] and b.apply["id"] == second


def test_the_open_job_goes_back_unharmed_when_another_is_opened(b):
    first, second = listed(b.cfg, "Acme", "Beta")
    before = [(r["id"], r["score"]) for r in Store(b.cfg).queue()]
    b.act_apply({"id": first})
    b.act_apply({"id": second})
    assert [(r["id"], r["score"]) for r in Store(b.cfg).queue()] == before
    assert Store(b.cfg).find_job(first).status == "parked"


def test_a_job_without_a_name_is_never_recorded(b):
    jid = listed(b.cfg, "?")[0]
    b.act_submitted({"id": jid})
    assert Store(b.cfg).applied() == [] and "company name" in b.toasts[-1]["text"]


def test_nothing_opens_while_kitpilot_fills_forms(b, monkeypatch):
    jid = listed(b.cfg, "Acme")[0]
    monkeypatch.setattr(autofill, "start", lambda *a: False)
    with pytest.raises(Refuse, match="kitpilot"):
        b.act_apply({"id": jid})
    assert Store(b.cfg).current() is None


def test_quick_ones_are_the_ones_that_need_nothing(b):
    first, second = listed(b.cfg, "Acme", "Beta")
    b._forms[first] = (b._form_sig(b.jobs()[first]), {"open": [{"q": "x"}], "optional": [], "read": True})
    b.session["mode"] = "quick"
    assert b.pick()["id"] == second


# ---------------------------------------------------------------- the list
def test_later_skip_top_and_mark(b):
    ids = listed(b.cfg, "Acme", "Beta", "Gamma")
    b.act_skip({"id": ids[0], "later": True})
    assert [r["id"] for r in Store(b.cfg).queue()][-1] == ids[0]
    b.act_top({"id": ids[2]})
    assert Store(b.cfg).queue()[0]["id"] == ids[2]
    b.act_mark({"id": ids[1]})
    assert next(r for r in b.rows() if r["id"] == ids[1])["marked"]
    said = b.act_skip({"ids": ids[:2], "reason": "not interested"})
    assert said["undo"] == {"do": "unskip", "ids": ids[:2]} and [r["id"] for r in b.rows()] == [ids[2]]
    assert {s["reason"] for s in b.state()["skipped"]} == {"not interested"}


def test_pay_and_skills_are_on_the_list(b):
    jid = listed(b.cfg, "Acme")[0]
    assert b.facts(list(b.jobs().values()), 9) and not b.facts(list(b.jobs().values()), 9)
    row = b.rows()[0]
    assert "120,000" in row["pay"] and row["asked"] >= 1
    assert board.Board(b.cfg, open_=print)._facts[jid]  # kept for the next start


def test_closed_postings_leave_the_list(b):
    first, second = listed(b.cfg, "Acme", "Beta")
    b.act_still_open({})
    b.tasks[-1].end(state="ok", closed={first: "no longer on the board"}, unknown=1, checked=2)
    assert [r["id"] for r in Store(b.cfg).queue()] == [second] and "1 of 2" in b.toasts[-1]["text"]


def test_open_check_keeps_what_it_cannot_read(cfg, monkeypatch, capsys):
    ids = listed(cfg, "Acme", "Beta", "Gamma")
    answers = {"acme": ("closed", "gone"), "beta": ("unknown", "HTTP 500"), "gamma": ("open", "ashby")}
    monkeypatch.setattr("resume_tools.fetch.check_open", lambda url: answers[url.split("/")[3]])
    res = prepare.still_open(cfg, "", {})
    assert res["closed"] == {ids[0]: "gone"} and (res["unknown"], res["checked"]) == (1, 3)


def test_blocking_a_company_writes_a_rule_and_clears_its_jobs(b):
    listed(b.cfg, "Acme", "Beta")
    b.act_block({"company": "Acme", "reason": "no | pipes"})
    assert [r["company"] for r in Store(b.cfg).queue()] == ["Beta"]
    assert any(r["names"] == ["Acme"] and r["kind"] == "block" for r in b.state()["rules"])


def test_an_added_link_never_reads_as_an_option(b):
    with pytest.raises(Refuse):
        b.act_add({"url": "--top"})
    b.act_add({"url": "https://example.com/job/1", "company": "--evil"})
    assert b.tasks[-1].argv == ["queue", "add", "https://example.com/job/1", "--top", "--company=evil"]


# ---------------------------------------------------------------- tracking and interviews
def test_an_interview_status_reaches_the_calendar(b):
    applied(b.cfg)
    b.act_status({"id": "a1", "status": "Technical Interview"})
    assert Store(b.cfg).applied()[0]["status"] == "Technical Interview"
    e = I.load(b.cfg)[0]
    assert (e["company"], e["stage"], e["status"]) == ("Acme", "Technical Interview", "upcoming")
    at = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%dT10:30")
    b.act_interview({"n": e["n"], "when": at, "platform": "Zoom"})
    assert b.interviews()[0]["at"] == at
    b.act_debrief({"n": e["n"], "questions": "Reverse a list\nWhy us?", "who": "Sam"})
    assert I.load(b.cfg)[0]["status"] == "done" and len(b.state()["asked"]) == 2
    assert [s["n"] for s in b.insights()["funnel"]["steps"]] == [1, 1, 1, 1, 0, 0]


def test_the_funnel_counts_how_far_not_where_it_ended(b):
    applied(b.cfg, "a1", "Acme", 9)
    applied(b.cfg, "a2", "Beta", 9)
    b.act_status({"id": "a1", "status": "Recruiter Screen"})
    b.act_status({"id": "a1", "status": "Rejected"})
    assert [s["n"] for s in b.funnel(Store(b.cfg).applied())["steps"]] == [2, 1, 1, 0, 0, 0]


def test_follow_ups_and_silent_ones(b):
    applied(b.cfg, "a1", "Acme", 10)
    applied(b.cfg, "a2", "Beta", 50)
    applied(b.cfg, "a3", "Gamma", 2)
    assert [a["id"] for a in b.applications() if a["follow"]] == ["a1"]
    b.act_app_note({"id": "a1", "nudged": True, "text": "wrote to Sam"})
    assert not any(a["follow"] for a in b.applications())
    b.act_close_silent({})
    assert {r["id"]: r["status"] for r in Store(b.cfg).applied()} == {"a1": "Applied", "a2": "No Response", "a3": "Applied"}


def test_an_application_made_elsewhere(b):
    b.act_add_app({"company": "Acme", "role": "Engineer", "url": "https://example.com/1"})
    assert b.state()["done"] == 1
    with pytest.raises(Refuse, match="already"):
        b.act_add_app({"company": "Acme", "role": "Engineer", "url": "https://example.com/1"})


def test_reply_drafts_are_read_edited_and_put_away(b):
    folder = b.cfg.jobs_dir / "replies"
    folder.mkdir()
    f = folder / f"{date.today()}_acme.md"
    f.write_text('# Reply to Sam Lee <sam@acme.com> (Acme (US), Recruiter Screen)\nTheir email: "Re: Chat?"\n\nHi Sam,\nSure.\n', encoding="utf-8")
    r = b.reply_drafts()[0]
    assert (r["to"], r["company"], r["stage"], r["subject"], r["body"]) == ("sam@acme.com", "Acme (US)", "Recruiter Screen", "Re: Chat?", "Hi Sam,\nSure.")
    b.act_reply_save({"name": f.name, "body": "Hi Sam,\nTuesday works."})
    assert b.reply_drafts()[0]["body"] == "Hi Sam,\nTuesday works." and b.reply_drafts()[0]["to"] == "sam@acme.com"
    assert b.state()["todo"][0]["what"] == "Send your reply to Acme (US)"
    old = f.rename(folder / f"{date.today() - timedelta(days=20)}_acme.md")
    assert "20 days old" in b.state()["todo"][0]["why"]  # its dates may have passed
    old.rename(f)
    b.act_reply_sent({"name": f.name})
    assert b.reply_drafts() == []
    b.act_reply_unsent({"name": f.name})
    assert len(b.reply_drafts()) == 1
    with pytest.raises(Refuse):
        b.act_reply_save({"name": "../../config.toml", "body": "x"})


# ---------------------------------------------------------------- answers, settings, files
def test_saved_answers_change_in_place(b):
    p = b.cfg.data_dir / "application_answers.md"
    before = p.read_text(encoding="utf-8")
    b.act_answer({"q": "Do you like moss?", "a": "Yes"})
    q = next(a["q"] for a in b.state()["answers"] if "moss" in a["q"].lower())
    b.act_edit_answer({"q": q, "a": "Very much\n- Name: Someone Else"})
    assert [a["a"] for a in b.state()["answers"] if a["q"] == q] == ["Very much - Name: Someone Else"]
    b.act_edit_answer({"q": q, "a": ""})
    assert p.read_text(encoding="utf-8").split() == before.split()


def test_settings_keep_the_rest_of_the_file(b, workspace):
    p = workspace / "config.toml"
    p.write_text(p.read_text() + 'availability = [  # when\n  "Mon-Fri 13:00-17:00",\n]\n\n[extra]\nfit = 1  # keep\n', encoding="utf-8")
    b.act_setting({"key": "daily_goal", "value": 7})
    b.act_setting({"key": "availability", "value": ["Mon-Thu 09:00-12:00"]})
    d = tomllib.loads(p.read_text(encoding="utf-8"))
    assert (d["daily_goal"], d["availability"], d["extra"]) == (7, ["Mon-Thu 09:00-12:00"], {"fit": 1})
    assert "fit = 1  # keep" in p.read_text() and load_config().daily_goal == 7 == b.cfg.daily_goal
    for key, value in (("daily_goal", "7"), ("daily_goal", True), ("daily_goal", -1), ("resumes_dir", "C:/"), ("availability", ["soon"]),
                       ("custom_companies", ["a\nb = 1"]), ("custom_model", "other")):
        with pytest.raises(Refuse):
            b.act_setting({"key": key, "value": value})


def test_a_mistake_in_the_settings_file_keeps_the_board_up(b, workspace):
    goal = b.cfg.daily_goal
    p = workspace / "config.toml"
    p.write_text(p.read_text() + "daily_goal = = 3\n")
    b.cfg_read = 0
    assert b.fresh_cfg().daily_goal == goal and "mistake" in b.toasts[-1]["text"]


def test_only_listed_tools_run(b):
    b.act_tool({"name": "refill"})
    assert b.tasks[-1].argv == ["findjobs", "--auto", "10"]
    with pytest.raises(Refuse):
        b.act_tool({"name": "prep --anything"})


@pytest.mark.parametrize("argv", [argv for _, _, argv, _, _ in board.TOOLS.values()] + [
    ["referral", "a1b2"], ["outreach", "Acme", "Sam Lee", "--title=EM", "--notes=same school", "--email=s@acme.com"],
    ["interviewprep", "3"], ["thankyou", "a1b2", "--stage=Final Round"], ["thankyou", "a1b2", "Sam, about caching"],
    ["negotiate", "a1b2", "120k base"], ["mock", "Acme", "--type=system"], ["mock"], ["pushsetup"],
    ["queue", "add", "https://example.com", "--top", "--company=Acme", "--role=Engineer"],
    ["board", "--step", "ready"], ["board", "--no-open"], ["board", "--icon"], ["board", "--window=abc"]], ids=" ".join)
def test_every_button_runs_a_command_that_exists(argv, monkeypatch, workspace):
    import argparse

    class Understood(Exception):
        pass
    parse = argparse.ArgumentParser.parse_args

    def parsed(self, args=None, namespace=None):
        parse(self, args, namespace)
        raise Understood
    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parsed)
    with pytest.raises(Understood):
        cli.main(argv)


def test_a_backup_leaves_the_keys_out(cfg, tmp_path, monkeypatch):
    import zipfile

    from resume_tools import data
    (tmp_path / "agent").mkdir()
    monkeypatch.setattr(data, "ROOT", tmp_path / "agent")
    listed(cfg, "Acme")
    for name in ("board_key.txt", "sheet.json", "autofill_token.txt", "push.json"):
        (cfg.jobs_dir / name).write_text("secret")
    res = prepare.backup(cfg, "", {})
    names = zipfile.ZipFile(res["path"]).namelist()
    assert "data/experience_bank.md" in names and "jobs/queue.csv" in names
    assert not any(n.endswith(tuple(prepare.SECRET)) for n in names)


def test_the_page_is_told_only_when_something_changed(b):
    listed(b.cfg, "Acme")
    v = b.version()
    assert v == b.version()
    time.sleep(0.02)
    applied(b.cfg)
    assert b.version() != v


def test_what_the_filler_puts_in_a_form_is_kept():
    plan = {"fills": [{"id": "1", "value": "Ryan"}, {"id": "2", "file": "resume"}, {"id": "3", "value": "Because", "q": "Why us?", "draft": True},
                      {"id": "4", "check": True}, {"id": "9", "value": "no such field"}]}
    fields = [{"id": "1", "label": "Name"}, {"id": "2", "label": "CV"}, {"id": "3", "label": "why"}, {"id": "4", "label": "I agree"}]
    assert autofill.given_answers(fields, plan) == {"Name": "Ryan", "CV": "Your resume", "Why us?": "Because", "I agree": "Checked"}


@pytest.mark.parametrize("argv,name,first,model", [
    (["chat", "job", "ab12"], "ab12.md", "job", "sonnet"), (["chat", "wish", "ab12"], "ab12.md", "wish", "sonnet"),
    (["chat", "consult"], "consult.md", "consult", "sonnet"), (["chat", "board"], "board.md", "board", "sonnet"),
    (["update-resume", "built a thing"], "", "", "sonnet")])
def test_a_claude_window_gets_no_extra_rights(argv, name, first, model, cfg, tmp_path, monkeypatch):
    """A model, the background file and a first line, nothing else: the project's own settings decide what Claude may do."""
    import base64
    ran, where = [], []
    monkeypatch.setattr(chats, "workshop", lambda: tmp_path)
    monkeypatch.setattr(board.subprocess, "call", lambda args, **kw: (ran.append(args), where.append(kw["cwd"])))
    line = (["claude", "--model", model, "--append-system-prompt-file", str(cfg.jobs_dir / "chats" / name), chats.FIRST[first]] if name
            else ["claude", "--model", model, "/update-resume built a thing"])
    monkeypatch.setattr(prepare, "claude_env", lambda: ("claude", {}))
    board.talk_window(cfg, base64.urlsafe_b64encode(json.dumps({"title": "t", "argv": argv}).encode()).decode())
    assert ran == [line] and where == [tmp_path if argv[1] == "board" else board.ROOT]


def test_a_step_ends_with_one_result_line(cfg, monkeypatch, capsys):
    import io
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"id": "nope"})))
    prepare.run_step(cfg, "ready")
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert last.startswith(prepare.RESULT) and json.loads(last[len(prepare.RESULT):])["state"] in ("gone", "failed")


def test_the_launcher_does_not_block_updates():
    """agentupdate waits while a process says resume_tools on its command line; the board is open all day."""
    assert board.LAUNCHER.exists() and "resume_tools" not in str(board.LAUNCHER.relative_to(board.ROOT))


# ---------------- people, startups, fairs, just posted
def post(text, n=1):
    return {"id": n, "author": "ana", "text": text}


def test_three_companies_a_day_until_he_wrote_to_three(b):
    listed(b.cfg, "Acme", "Beta", "Gamma", "Delta")
    plan = b.state()["plan"]
    assert [p["company"] for p in plan["today"]] == ["Acme", "Beta", "Gamma"] and [p["company"] for p in plan["more"]] == ["Delta"]
    b.act_wrote({"name": "Ana Lee", "company": "Acme"})
    s = b.state()
    assert [p["company"] for p in s["plan"]["today"]] == ["Beta", "Gamma"] and s["plan"]["done"] == 1
    assert s["contacts"][0]["status"] == "asked" and s["contacts"][0]["last_contact"] == date.today().isoformat()
    b.act_wrote({"name": "ana lee", "company": "Acme Inc"})  # again: no second entry
    assert len(b.state()["contacts"]) == 1


def test_a_company_he_just_applied_to_comes_with_the_right_note(b):
    listed(b.cfg, "Acme")
    applied(b.cfg)
    plan = b.state()["plan"]
    mine = next(p for p in plan["today"] + plan["more"] if p["applied"])
    assert "I just applied for" in mine["note"] and "you applied today" in mine["why"]


@pytest.mark.parametrize("role", ["SWE", "Software Engineer, New Grad 2027 (Backend Infrastructure, Distributed Systems and Developer Platform)"])
def test_the_note_fits_a_connection_request(role):
    text = board.people.note(role, "Lawrence Livermore National Laboratory", False, "Ryan Phan")
    assert len(text.replace("{first}", "Maximiliana")) <= 300 and "{role}" not in text and "referral" not in text


def test_the_hiring_thread_is_read_for_a_new_grad():
    read = board.people.hn_read
    good = read(post("Acme (YC S24) | Software Engineer | San Francisco, CA | ONSITE<p>We build <i>tools</i>. Write to jobs [at] acme [dot] com. <a href=\"https://acme.com/careers\">x</a>"))
    assert (good["company"], good["ca"], good["email"], good["link"]) == ("Acme", True, "jobs@acme.com", "https://acme.com/careers")
    assert read(post("Beta | Software Engineer, new grads welcome | Remote (US)<p>Hi"))["grad"]
    for bad in ("Acme | Senior Software Engineer | San Francisco", "Acme | Software Engineer | London | ONSITE", "Acme | Software Engineer | Toronto, CA | ONSITE",
                "SEEKING WORK | Software Engineer | Remote (US)", "Acme | Software Engineer | Remote (Germany)", "Acme | Software Engineer | SF | Contract",
                "Acme | Software Engineer (5+ YOE) | San Francisco", "I like software in San Francisco", "Software Engineer | San Francisco, CA | Remote"):
        assert read(post(bad)) is None, bad


def test_the_thread_is_asked_for_once_a_day(tmp_path):
    asked = []

    def get(url):
        asked.append(url)
        return {"hits": [{"title": "Ask HN: Who wants to be hired?", "objectID": "2"}, {"title": "Ask HN: Who is hiring? (December 2026)", "objectID": "1"}]} \
            if "search" in url else {"children": [post("Acme | Software Engineer | San Francisco")]}
    d = board.people.hn_refresh(tmp_path, get=get)
    assert d["title"] == "Who is hiring? (December 2026)" and [r["company"] for r in d["rows"]] == ["Acme"] and asked[1].endswith("/items/1")
    assert board.people.hn_refresh(tmp_path, get=get) == board.people.hn_load(tmp_path) and len(asked) == 2


def test_startups_he_dealt_with_leave_the_list(b):
    board.people.hn_refresh(b.cfg.jobs_dir, get=lambda url: {"hits": [{"title": "Who is hiring?", "objectID": "1"}]} if "search" in url else
                            {"children": [post(f"{c} | Software Engineer | San Francisco", n) for n, c in enumerate(("Acme", "Beta", "Gamma"))]})
    b.act_hn({"gone": "0"})
    b.act_wrote({"name": "Bo", "company": "Beta"})
    assert [r["company"] for r in b.state()["startups"]["rows"]] == ["Gamma"]


def test_a_dead_internet_keeps_the_last_thread(b, monkeypatch):
    def down(*a, **k):
        raise httpx.ConnectError("no")
    monkeypatch.setattr(board.people.httpx, "get", down)
    b.look_at_hn()
    with pytest.raises(Refuse, match="did not answer"):
        b.act_hn({})


def test_a_fair_is_sorted_by_what_he_already_has(b):
    listed(b.cfg, "Acme")
    applied(b.cfg, company="Omega")
    sent = Store(b.cfg).applied()[0]["company"]
    soon = (date.today() + timedelta(days=3)).isoformat()
    b.act_fair({"name": "STEM Fair", "date": soon, "list": f"1. Zeta Corp\n- {sent}\nAcme\tBooth 4\nacme"})
    s = b.state()
    assert [f["company"] for f in s["fair"]["rows"]] == ["Acme", sent, "Zeta Corp"] and s["fair"]["of"] == 3
    assert any(t["what"] == "STEM Fair in 3 days" for t in s["todo"])
    b.act_fair({"name": "STEM Fair", "date": soon})  # a new day keeps the list
    assert b.state()["fair"]["of"] == 3
    with pytest.raises(Refuse):
        b.act_fair({"date": "2027-13-45"})
    b.act_fair({})
    assert b.state()["fair"] == {}


def test_just_posted_opens_only_new_postings(b):
    old, new = listed(b.cfg, "Acme", "Beta")
    store = Store(b.cfg)
    rows = store.queue()
    for r in rows:
        r["date_posted"] = (date.today() - timedelta(days=1 if r["id"] == new else 9)).isoformat()
    store.save_queue(rows)
    b.session.update(mode="new", passed=set())
    assert b.pick()["id"] == new
    assert b.pick(skip={new}) is None


def test_a_company_with_two_recent_applications_waits(b, monkeypatch):
    first, second = listed(b.cfg, "Acme", "Beta")
    real = b.rows
    monkeypatch.setattr(b, "rows", lambda: [{**r, "lately": 2 if r["id"] == first else 0} for r in real()])
    b.session.update(mode="best", passed=set())
    assert b.pick()["id"] == second and b.pick(skip={second})["id"] == first
    b.session.update(mode="chosen", ids=[first, second])
    assert b.pick()["id"] == first


# ---------------------------------------------------------------- one application told in full, and the chats about it
CUSTOM_NOTES = """# Acme: Engineer
**Tier:** custom (Claude opus, edit plan + checks on this PC; review sonnet)
**Keyword coverage:** 13/15; targets: Python

## Changes
- E1.1: headline leads with **data** work,
  as the posting does
- Skills reordered

## Gaps
- **C++** (nice-to-have): not on the page

## Talking points
- One recursive CTE
"""


def view(**more):
    return {"id": "ab12", "company": "Acme", "role": "Engineer", "url": "https://x.test/1", "posting": "We want Python.", "pay": "$1", "resume": True,
            "checked": True, "cover": False, "base": "SWE", "mode": "custom", "listed": True, "applied": False, "fills": True, "check": [], "docs": [],
            "form": [], "resume_time": 0, "status": "", "location": "", **more}


def test_the_story_of_an_application_says_what_changed_and_what_is_left():
    form = [{"q": "Name", "a": "Ryan", "required": True, "draft": False}, {"q": "Why us?", "a": "Because", "required": True, "draft": True},
            {"q": "Security clearance?", "a": "", "required": True, "draft": False}, {"q": "Twitter", "a": "", "required": False, "draft": False}]
    s = story.tell(view(form=form, check=["asks for 2 years"]), CUSTOM_NOTES)
    made = next(x for x in s["done"] if x["t"] == "Made the resume")
    assert "Claude (Opus)" in made["d"] and "13 of 15" in made["d"]
    assert made["items"] == ["headline leads with data work, as the posting does", "Skills reordered"]
    assert next(x for x in s["done"] if "answers" in x["t"])["d"] == "2 of 4 questions, 1 of them written for this job"
    assert [x["t"] for x in s["left"]] == ["Press Apply", "Check these against the posting", "Read the answers written for this job", "Answer 1 question yourself"]
    assert s["left"][-1]["items"] == ["Security clearance?"] and s["know"] == ["C++ (nice-to-have): not on the page"]


def test_a_resume_made_without_ai_says_so():
    s = story.tell(view(mode="fast:swe_backend"), "## Keyword coverage\n- Posting asks for things not in your bank (gaps, never added): c++, rust\n\n"
                   "## Changes from the archetype\n- Skills moved")
    assert "no AI was used" in s["done"][1]["d"] and s["done"][1]["items"] == ["Skills moved"] and s["know"] == ["c++", "rust"]


def test_the_open_form_ends_with_submit_and_notices_a_newer_resume():
    v = view(resume_time=200.0)
    assert [x["t"] for x in story.left(v, "", None, {"stage": "filled", "filled": 300.0, "missing": 2})] == ["Fill in 2 fields on the page", "Click Submit on the page"]
    assert "Press Open the form again" in [x["t"] for x in story.left(v, "", None, {"stage": "filled", "filled": 100.0})]


def test_a_sent_application_is_only_followed_up():
    v = view(applied=True)
    assert [x["t"] for x in story.left(v, "", {"status": "Online Assessment", "next": "2027-01-05"})] == ["Your date for it: 2027-01-05", "Do the assessment"]
    assert story.left(v, "", {"status": "Applied", "next": ""}) == []


def test_gemini_gets_no_contact_or_demographic_answers():
    form = [{"q": q, "a": a, "required": True, "draft": False} for q, a in
            [("Email", "me@school.edu"), ("Phone number", "415-555-0134"), ("What is your gender?", "secret-g"), ("Veteran status", "secret-v"),
             ("Legal first name", "secret-n"), ("Why us?", "Because of Python")]]
    v = view(form=form)
    v["story"] = story.tell(v, CUSTOM_NOTES)
    text = chats.job_for_gemini(v, "Ryan Phan me@school.edu | (415) 555-0134 | built 12,345,678 rows in 2024-2025", CUSTOM_NOTES)
    assert "Because of Python" in text and "12,345,678 rows in 2024-2025" in text and "One recursive CTE" in text
    assert not re.search(r"school\.edu|555|secret", text)
    assert len(chats.job_for_gemini({**v, "posting": "x" * 10**6}, "r" * 10**6, "")) <= chats.GEMINI_MAX


def test_claude_may_change_an_open_application_but_not_a_sent_one(b):
    first, second = listed(b.cfg, "Zeta", "Yotta")
    (Store(b.cfg).find_job(first).folder / "resume_before_chat.tex").unlink(missing_ok=True)
    Store(b.cfg).find_job(first).tex.write_text("tex", encoding="utf-8")
    b.act_chat({"kind": "job", "id": first, "text": "Lead with Python"})
    said = (b.cfg.jobs_dir / "chats" / f"{first}.md").read_text(encoding="utf-8")
    assert f"flow publish --job {first}" in said and "Lead with Python" in said and b.windows[-1] == ["chat", "wish", first]
    assert (Store(b.cfg).find_job(first).folder / "resume_before_chat.tex").read_text(encoding="utf-8") == "tex"
    applied(b.cfg, second, "Yotta")
    b.act_chat({"kind": "job", "id": second})
    said = (b.cfg.jobs_dir / "chats" / f"{second}.md").read_text(encoding="utf-8")
    assert "do not edit them" in said and "flow publish" not in said and b.windows[-1] == ["chat", "job", second]


@pytest.fixture(autouse=True)
def claude_is_here(monkeypatch):
    real = board.shutil.which
    monkeypatch.setattr(board.shutil, "which", lambda name, *a, **k: "claude" if name == "claude" else real(name, *a, **k))
    monkeypatch.setattr(prepare, "claude_env", lambda: ("claude", {}))


def test_the_other_chats_open_and_an_unknown_one_does_not(b):
    listed(b.cfg, "Zeta")
    b.act_chat({"kind": "consult"})
    b.act_chat({"kind": "board"})
    assert b.windows == [["chat", "consult"], ["chat", "board"]] and "Zeta" in (b.cfg.jobs_dir / "chats" / "consult.md").read_text(encoding="utf-8")
    with pytest.raises(Refuse):
        b.act_chat({"kind": "shell"})
    # an interview with a time reaches the career chat with it, and a guessed deadline says so
    applied(b.cfg)
    b.act_status({"id": "a1", "status": "Technical Interview"})
    at = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%dT10:30")
    b.act_interview({"n": I.load(b.cfg)[0]["n"], "when": at})
    b.act_chat({"kind": "consult"})
    line = f"- Acme: Technical Interview {at.replace('T', ' ')}"
    assert line in (b.cfg.jobs_dir / "chats" / "consult.md").read_text(encoding="utf-8").splitlines()
    state = b.state()
    state["interviews"][0]["guess"] = True
    assert f"{line} (a guessed deadline)" in chats.about_search(state)


def test_gemini_opens_with_the_account_from_the_settings(web):
    c, b = web
    jid, = listed(b.cfg, "Zeta")
    c.get(f"/?key={b.key}")
    d = c.get(f"/api/gemini?kind=job&id={jid}").json()
    assert d["url"] == "https://gemini.google.com/app" and "Zeta" in d["text"]
    with pytest.raises(Refuse):
        b.act_setting({"key": "gemini_account", "value": "not an address"})
    b.act_setting({"key": "gemini_account", "value": "me@school.edu"})
    assert c.get("/api/gemini?kind=consult").json()["url"].endswith("?authuser=me%40school.edu")
    assert not c.get("/api/gemini?kind=board").json()["ok"]


def test_the_preview_is_a_picture_of_the_pdf(web):
    from PIL import Image
    c, b = web
    jid, bare = listed(b.cfg, "Zeta", "Yotta")
    Image.new("RGB", (850, 1100), "white").save(b.jobs()[jid].pdf, "PDF")
    c.get(f"/?key={b.key}")
    assert b.job_view(jid)["pages"] == 1 and b.job_view(bare)["pages"] == 0  # the second is not a real PDF: the page links it instead
    r = c.get(f"/file/{jid}/resume-1.png")
    assert r.headers["content-type"] == "image/png" and r.content.startswith(b"\x89PNG")
    assert c.get(f"/file/{jid}/resume-2.png").status_code == 404
    with httpx.Client(base_url=str(c.base_url)) as stranger:
        assert stranger.get(f"/file/{jid}/resume-1.png").status_code == 403


def test_the_form_shows_what_the_filler_put_there(b):
    jid, = listed(b.cfg, "Zeta")
    b.apply = {"id": jid, "stage": "filled", "missing": 0, "filled": time.time()}
    autofill.STATE.given[jid] = {"Why us?": "Because"}
    v = b.job_view(jid)
    assert v["form"][0] == {"q": "Why us?", "a": "Because", "required": False, "draft": False}
    assert "Filled in the form" in [x["t"] for x in v["story"]["done"]]


def test_the_model_table_follows_the_settings(b):
    b.act_setting({"key": "chat_model", "value": "opus"})
    assert "Claude Opus" in [m["who"] for m in b.state()["models"] if m["work"].startswith("Changing one")]


# ---------------------------------------------------------------- one job is never prepared twice at once
def running(b):
    return [(t.jid, t.data["fast"] if "fast" in t.data else None) for t in b.tasks if t.running and t.name == "ready"]


def test_apply_takes_over_a_job_that_is_being_prepared_for_later(b):
    first, second = listed(b.cfg, "Zeta", "Yotta", resume=False)
    b.step("ready", "Get Yotta ready for later", second, {"fast": True, "write": False}, done=lambda t: None)
    later = b.tasks[-1]
    b.get_ready(second)
    assert later.stopped and later.taken and running(b) == [(second, False)]
    assert b.apply["stage"] == "ready" and b.apply["task"] == b.tasks[-1].id
    b.get_ready(second)  # pressed twice: the one running is left alone
    assert len(b.tasks) == 2 and b.tasks[-1].running


def test_a_job_that_will_not_stop_changes_nothing_on_screen(b, monkeypatch):
    first, second = listed(b.cfg, "Zeta", "Yotta", resume=False)
    b.step("ready", "Get Yotta ready for later", second, {"fast": True, "write": False})
    monkeypatch.setattr(b, "_stop", lambda task: False)
    with pytest.raises(Refuse, match="still being prepared"):
        b.get_ready(second)
    assert b.apply == {} and Store(b.cfg).current() is None


def test_opening_a_job_does_not_end_the_preparing_of_the_others(b):
    ids = listed(b.cfg, "Zeta", "Yotta", "Xenon", resume=False)
    b.act_prepare({"ids": ids})
    batch = b.tasks[-1]
    b.get_ready(ids[0])
    mine = b.tasks[-1]
    batch.end()  # as the stopped process ends
    nxt = b.tasks[-1]
    assert (nxt.jid, nxt.running) == (ids[1], True) and mine.running
    b.get_ready(ids[2])  # one the batch has not reached yet
    nxt.end(state="ok")
    assert [t.jid for t in b.tasks if t.running] == [ids[2]]
    assert b.toasts[-1]["text"] == "1 of 1 prepared."


# ---------------------------------------------------------------- the changed resume, and the clone the board is changed in
def test_publishing_one_job_keeps_the_good_pdf_when_the_new_one_fails(b, monkeypatch, capsys):
    jid, sent = listed(b.cfg, "Zeta", "Yotta")
    job = Store(b.cfg).find_job(jid)
    job.tex.write_text("new", encoding="utf-8")

    def check(ok):
        def run(cfg, tex, kw=None):
            tex.with_suffix(".pdf").write_bytes(b"new pdf")
            return SimpleNamespace(ok=ok, warnings=[], pdf_path=tex.with_suffix(".pdf"), render=lambda: "report")
        return run
    monkeypatch.setattr(cli, "load_config", lambda *a: b.cfg)
    monkeypatch.setattr(cli, "run_check", check(False))
    with pytest.raises(SystemExit):
        cli.main(["flow", "publish", "--job", jid])
    assert job.pdf.read_bytes() == b"%PDF-1.4 test"
    job.pdf.unlink()  # no good PDF yet: the failing one is not left in its place
    with pytest.raises(SystemExit):
        cli.main(["flow", "publish", "--job", jid])
    assert not job.pdf.exists()
    monkeypatch.setattr(cli, "run_check", check(True))
    cli.main(["flow", "publish", "--job", jid])
    assert job.pdf.read_bytes() == b"new pdf" and Store(b.cfg).current() is None
    applied(b.cfg, sent, "Yotta")
    with pytest.raises(SystemExit, match="already sent"):
        cli.main(["flow", "publish", "--job", sent])


def test_a_cover_letter_goes_to_the_named_job_not_the_open_one(b, monkeypatch, tmp_path):
    named, opened, sent = listed(b.cfg, "Zeta", "Yotta", "Xenon")
    b.make_current(opened)
    letter = tmp_path / "letter.txt"
    letter.write_text("Dear team", encoding="utf-8")
    written = []

    def publish(cfg, job, body):
        written.append((job.id, body))
        return SimpleNamespace(ok=True, render=lambda: "report")
    monkeypatch.setattr(cli, "load_config", lambda *a: b.cfg)
    monkeypatch.setattr(cli, "publish_cover", publish)
    cli.main(["flow", "cover", str(letter), "--job", named])
    assert written == [(named, "Dear team")] and Store(b.cfg).current().id == opened
    applied(b.cfg, sent, "Xenon")
    with pytest.raises(SystemExit, match="already sent"):
        cli.main(["flow", "cover", str(letter), "--job", sent])
    assert len(written) == 1


def test_the_workshop_is_a_clean_clone_with_a_no_reply_address(tmp_path):
    def git(*a, cwd):
        board.subprocess.run(["git", "-c", "user.name=R", "-c", "user.email=1+r@users.noreply.github.com", *a], cwd=cwd, check=True, capture_output=True)
    up, live = tmp_path / "up", tmp_path / "live"
    up.mkdir()
    git("init", "-q", "-b", "main", cwd=up)
    git("commit", "-q", "--allow-empty", "-m", "one", cwd=up)
    git("clone", "-q", str(up), str(live), cwd=tmp_path)
    w = chats.workshop(live, say=lambda *a: None)
    assert w == tmp_path / "live-workshop" and chats._git(w, "config", "--local", "user.email") == "1+r@users.noreply.github.com"
    assert chats._git(w, "config", "core.hooksPath") == "tools/hooks"
    git("commit", "-q", "--allow-empty", "-m", "two", cwd=up)
    chats.workshop(live)
    assert chats._git(w, "log", "-1", "--format=%s") == "two"
    (w / "draft.txt").write_text("in progress", encoding="utf-8")
    git("commit", "-q", "--allow-empty", "-m", "three", cwd=up)
    chats.workshop(live)
    assert chats._git(w, "log", "-1", "--format=%s") == "two"  # work in progress is left alone
    (tmp_path / "live2-workshop").mkdir()
    (tmp_path / "live2-workshop" / "mine.txt").write_text("x", encoding="utf-8")
    with pytest.raises(RuntimeError, match="not a clone"):
        chats.workshop(live, tmp_path / "live2-workshop")


def test_one_answer_for_a_group_is_saved_only_where_the_form_offers_it(b, monkeypatch):
    ask = lambda q, options: {"q": q, "type": "combobox", "options": options, "kind": "save", "alike": "Did you work here before?"}
    monkeypatch.setattr(b, "questions", lambda: [ask("Have you previously been employed at Initech?", ["Yes", "No"]),
                                                 ask("Are you a former Globex employee?", ["No", "Yes"]),
                                                 ask("Example Corp employment history", ["Never", "Intern"])])
    said = b.act_answer_alike({"group": "Did you work here before?", "a": "No"})
    text = (b.cfg.data_dir / "application_answers.md").read_text(encoding="utf-8")
    assert "2 questions" in said and "1 word" in said
    assert "Initech" in text and "Globex" in text and "Example Corp" not in text
    with pytest.raises(Refuse):
        b.act_answer_alike({"group": "Did you work here before?", "a": "Maybe"})


def test_a_fact_is_added_without_claude(b):
    p = b.cfg.data_dir / "experience_bank.md"
    p.write_text("### Portal | Intern\n**Facts / Metrics**\n- One.\n", encoding="utf-8")
    assert b.places() == ["Portal | Intern"]
    b.act_add_fact({"place": "Portal | Intern", "text": "Two."})
    assert "- One.\n- Two. (Ryan, " in p.read_text(encoding="utf-8") and not b.windows
    with pytest.raises(Refuse):
        b.act_add_fact({"place": "Gone", "text": "Three."})


def test_what_is_written_in_the_sheet_shows_on_the_board(b, monkeypatch):
    from resume_tools.sheet import Sheet
    applied(b.cfg)
    rows = [{"Job ID": "a1", "Company": "Acme", "Role": "Engineer", "Status": "Applied", "Next Step Date": "2027-01-05",
             "Next Step": "Send code", "Notes": "Limit is one a month\n12/30: called them"}]
    monkeypatch.setattr(Sheet, "connected", property(lambda self: True))
    monkeypatch.setattr(Sheet, "list_applications", lambda self: rows)
    monkeypatch.setattr(Sheet, "flush", lambda self: (0, ""))
    b.change_notes(lambda n: n["apps"].setdefault("a1", {}).update(notes=[{"time": "2026-12-30T10:00", "text": "called them"}]))
    cli.pull_sheet(Store(b.cfg))
    a = b.applications()[0]
    assert a["sheet"] == "Limit is one a month\nNext step: Send code", "the board's own note is not shown twice"
    assert a["next"] == "2027-01-05"
    b.act_app_note({"id": "a1", "next": ""})
    assert b.applications()[0]["next"] == "", "a date he cleared here stays cleared"


def test_dropdown_and_typed_questions_are_never_one_group(b, monkeypatch):
    from resume_tools import formcheck
    item = lambda q, options: {"q": q, "type": "combobox" if options else "text", "options": options, "kind": "save",
                               "required": True, "jobs": 1, "his": False, "no_match": False}
    job = type("J", (), {"id": "x", "company": "Initech", "role": "SWE", "location": "Oakland, CA"})()
    monkeypatch.setattr(b, "prepared", lambda: [job])
    monkeypatch.setattr(b, "_forms", {"x": (0, {"read": True, "open": [], "optional": []})})
    monkeypatch.setattr(formcheck, "grouped", lambda results: [item("Will you require sponsorship?", ["Yes", "No"]),
                                                              item("Do you need sponsorship for a visa?", [])])
    assert [q["alike"] for q in b.questions()] == ["Do you need sponsorship?", "Do you need sponsorship? (typed)"]


@pytest.mark.parametrize("show", [True, False])
def test_the_resume_opens_with_the_form_so_it_can_be_read_before_submit(b, show):
    jid, = listed(b.cfg, "Acme")
    b.make_current(jid)
    job = Store(b.cfg).current()
    job.pdf.parent.mkdir(parents=True, exist_ok=True)
    job.pdf.write_bytes(b"%PDF-1.4")
    b.cfg.show_resume = show
    b.opened.clear()
    b.open_form(jid)
    assert b.opened == ([str(job.pdf), job.url] if show else [job.url])


def test_a_newer_version_on_github_is_noticed(tmp_path):
    def git(at, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=at, check=True, capture_output=True)
    origin, mine = tmp_path / "origin", tmp_path / "mine"
    origin.mkdir()
    git(origin, "init", "-b", "main")
    git(origin, "commit", "--allow-empty", "-m", "one")
    git(tmp_path, "clone", str(origin), str(mine))
    assert board.commits_behind(mine) == 0
    git(origin, "commit", "--allow-empty", "-m", "two")
    assert board.commits_behind(mine) == 1
    git(mine, "switch", "-c", "other")
    assert board.commits_behind(mine) == 0


class Window:
    done = None

    def poll(self):
        return self.done


@pytest.mark.parametrize("code, changed, said", [(0, True, None), (1, False, "Nothing was installed"),
                                                 (0, False, "does not need a restart")])
def test_the_board_restarts_once_the_update_is_installed(b, monkeypatch, code, changed, said):
    window, started = Window(), []
    monkeypatch.setattr(board, "update_window", lambda: window)
    monkeypatch.setattr(board, "start_again", lambda: started.append(True))
    monkeypatch.setattr(board, "commits_behind", lambda: 1 if code else 0)
    b.behind = 1
    b.act_update({})
    with pytest.raises(board.Refuse):
        b.act_update({})
    b.finish_update()
    assert b.pulse()["updating"] and not started
    window.done = code
    monkeypatch.setattr(board, "code_time", lambda: b.code_time + (1 if changed else 0))
    b.finish_update()
    assert started == ([True] if changed else []) and b.quit.is_set() == changed
    if said:
        assert said in b.pulse()["toasts"][-1]["text"] and not b.pulse()["updating"]
        assert b.pulse()["newer"] == bool(code)  # still offered only when it was not installed
