"""The job sweep loses no postings: links that differ in their query are all kept, and a source that didn't answer
is read again from where it was left."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from resume_tools import sweep

NOW = datetime.now(timezone.utc)
TITLE = "Software Engineer, New Grad"


@pytest.fixture
def net(tmp_path, monkeypatch):
    """No network: every request goes to net.handler. net.boards(...) sets the company boards."""

    class Net:
        def __init__(self):
            self.handler = lambda req: httpx.Response(429)
            self.seen: list[str] = []
            self.log: list[str] = []
            self.jobs = tmp_path / "jobs"
            self.jobs.mkdir()

        def boards(self, *slugs):
            seed.write_text("".join(f"ashby\t{s}\t{s}\n" for s in slugs), encoding="utf-8")

        def run(self, only=("boards",), **kw):
            self.log.clear()
            self.seen.clear()
            return sweep.run(self.jobs, [], list(only), log=self.log.append, **kw)

        def read(self, name):
            return json.loads((self.jobs / name).read_text(encoding="utf-8"))

    n = Net()
    seed = tmp_path / "seed.tsv"
    seed.write_text("", encoding="utf-8")
    real = httpx.Client

    def handle(req):
        n.seen.append(str(req.url))
        return n.handler(req)

    monkeypatch.setattr(sweep, "SEED", seed)
    monkeypatch.setattr(sweep.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handle), **kw))
    monkeypatch.setattr(sweep.time, "sleep", lambda s: None)
    return n


def slug_of(req):
    return req.url.path.rsplit("/", 1)[-1]


def ashby(url, age=timedelta(minutes=5)):
    return httpx.Response(200, json={"jobs": [{"title": TITLE, "location": "San Francisco, CA", "jobUrl": url,
                                               "publishedAt": (datetime.now(timezone.utc) - age).isoformat()}]})


def test_links_that_differ_only_in_the_job_query_are_all_kept(net):
    urls = [f"https://explore.jobs.netflix.net/careers/apply?pid={i}" for i in (1, 2, 3)]
    urls += [f"https://acme.com/careers?gh_jid={i}" for i in (1, 2)]
    urls += ["https://acme.com/jobs/9?utm_source=a", "https://acme.com/jobs/9?utm_source=b"]
    rows = [sweep.listing("Acme", TITLE, [], u, NOW, "company sites") for u in urls]
    (net.jobs / "sweep_listings.json").write_text(json.dumps(rows), encoding="utf-8")
    assert net.run(only=["none"])["total"] == 6


def test_nothing_answers_so_the_time_stays(net):
    net.boards("aaa", "bbb")
    old = (NOW - timedelta(days=2)).isoformat()
    (net.jobs / "sweep_state.json").write_text(json.dumps({"boards": old}), encoding="utf-8")
    net.run()
    assert net.read("sweep_state.json")["boards"] == old
    assert any("2 board(s) didn't answer" in line for line in net.log)
    assert set(net.read("sweep_late.json")) == {"ashby:aaa", "ashby:bbb"}


def test_a_missed_posting_is_found_next_time(net):
    net.boards("aaa", "bbb")
    old = (NOW - timedelta(days=5)).isoformat()
    (net.jobs / "sweep_state.json").write_text(json.dumps({"boards": old}), encoding="utf-8")
    net.handler = lambda r: httpx.Response(429) if slug_of(r) == "aaa" else httpx.Response(200, json={"jobs": []})
    net.run()
    assert net.read("sweep_state.json")["boards"] != old
    assert set(net.read("sweep_late.json")) == {"ashby:aaa"}
    for value in net.read("sweep_state.json").values():
        datetime.fromisoformat(value)

    net.handler = lambda r: (ashby("https://jobs.ashbyhq.com/aaa/1", age=timedelta(days=3))
                             if slug_of(r) == "aaa" else httpx.Response(200, json={"jobs": []}))
    assert net.run()["total"] == 1
    assert net.read("sweep_late.json") == {}


@pytest.mark.parametrize("status", [404, 410])
def test_a_closed_board_is_not_retried(net, status):
    net.boards("gone")
    net.handler = lambda r: httpx.Response(status)
    net.run()
    assert net.read("sweep_late.json") == {}
    assert "boards" in net.read("sweep_state.json")


@pytest.mark.parametrize("response", [httpx.Response(204), httpx.Response(200, text="<html>busy</html>")])
def test_other_statuses_and_unreadable_json_are_no_answer(net, response):
    net.boards("aaa")
    net.handler = lambda r: response
    net.run()
    assert set(net.read("sweep_late.json")) == {"ashby:aaa"}


def test_a_board_cut_off_by_the_time_limit_is_read_first_next_time(net, monkeypatch):
    net.boards("aaa", "zzz")
    release = threading.Event()

    def handler(r):
        if slug_of(r) == "zzz":
            release.wait(10)
        return httpx.Response(200, json={"jobs": []})

    net.handler = handler
    monkeypatch.setattr(sweep, "ThreadPoolExecutor", lambda n: ThreadPoolExecutor(1))  # requests in submit order
    monkeypatch.setattr(sweep, "as_completed", lambda fs, timeout: as_completed(fs, timeout=1))
    try:
        net.run()
    finally:
        release.set()
    assert set(net.read("sweep_late.json")) == {"ashby:zzz"}
    net.run()
    assert slug_of(httpx.Request("GET", net.seen[0])) == "zzz"
    assert net.read("sweep_late.json") == {}


def test_one_portal_refusing_does_not_hide_the_others(net):
    net.handler = lambda r: (httpx.Response(503) if r.url.host == "careers.qualcomm.com"
                             else httpx.Response(200, json={}))
    net.run(only=["portals"])
    assert set(net.read("sweep_late.json")) == {"portal:Qualcomm"}
    hosts = " ".join(net.seen)
    for host in ("amazon.jobs", "nvidia.", "intel.", "netflix.net", "careers.amd.com", "google.com"):
        assert host in hosts
    assert "portals" in net.read("sweep_state.json")


def test_vc_boards_without_a_token_or_refused_are_no_answer(net):
    def handler(r):
        if r.url.host == "jobs.gv.com":
            return httpx.Response(200, text="no token here")
        if r.method == "GET":
            return httpx.Response(200, text='"csrfToken":"t"')
        return httpx.Response(429 if r.url.host == "jobs.bvp.com" else 200, json={"jobs": []})

    net.handler = handler
    net.run(only=["vc"])
    assert set(net.read("sweep_late.json")) == {"vc:GV", "vc:Bessemer"}


def test_a_missed_time_is_never_more_than_30_days_back():
    late = sweep.Late({"a": (NOW - timedelta(days=90)).isoformat(), "b": "junk"}, NOW - timedelta(days=30))
    recent = NOW - timedelta(days=1)
    assert late.since("a", recent) == NOW - timedelta(days=30)
    assert late.since("b", recent) == recent


@pytest.mark.parametrize("content", [b"{not json", b"[1]", b"\xff\xfe"])
def test_a_damaged_late_file_does_not_stop_the_sweep(net, content):
    net.boards("aaa")
    (net.jobs / "sweep_late.json").write_bytes(content)
    net.run()
    assert set(net.read("sweep_late.json")) == {"ashby:aaa"}


def test_only_the_word_intern_is_dropped():
    assert sweep._keep("Software Engineer, Internal Tools", "San Francisco, CA")
    assert not sweep._keep("Software Engineer Intern", "San Francisco, CA")
    assert not sweep._keep("Software Engineering Internship", "San Francisco, CA")
