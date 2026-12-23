"""Startup discovery crosses a company off only when the job board sites really answered. Stubbed network."""

from __future__ import annotations

import json
import time

import httpx
import pytest

from resume_tools import discover

DAY = 86400


def company(slug: str) -> dict:
    return {"slug": slug, "name": slug, "website": f"https://{slug}.com", "isHiring": True, "status": "Active",
            "team_size": 50, "all_locations": "San Francisco, CA, USA"}


class Net:
    """The YC directory plus the three job board sites. `answer(site, slug)` gives a status, a (status, body)
    pair or an exception."""

    def __init__(self, companies):
        self.companies = companies
        self.answer = lambda site, slug: 404
        self.asked: list[tuple[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host, parts = request.url.host, request.url.path.strip("/").split("/")
        if host == "yc-oss.github.io":
            return httpx.Response(200, json=self.companies)
        site = {"api.ashbyhq.com": "ashby", "boards-api.greenhouse.io": "greenhouse",
                "api.lever.co": "lever"}[host]
        slug = parts[-2] if site == "greenhouse" else parts[-1]
        self.asked.append((site, slug))
        a = self.answer(site, slug)
        if isinstance(a, Exception):
            raise a
        status, body = a if isinstance(a, tuple) else (a, None)
        return httpx.Response(status, json=body) if body is not None else httpx.Response(status)


@pytest.fixture
def net(monkeypatch):
    n = Net([company("acme")])
    real = httpx.Client
    monkeypatch.setattr(discover.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(n), **kw))
    monkeypatch.setattr(discover.time, "sleep", lambda s: None)
    return n


def run(tmp_path, known=frozenset()):
    lines: list[str] = []
    return discover.run(tmp_path, set(known), log=lines.append), "\n".join(lines)


def state(tmp_path) -> dict:
    return json.loads(discover.state_path(tmp_path).read_text(encoding="utf-8"))


BOARD = (200, {"jobs": []})


@pytest.mark.parametrize("failure", [httpx.ConnectError("offline"), httpx.ReadTimeout("slow"), 429, 403, 503])
def test_unanswered_company_is_tried_again(tmp_path, net, failure):
    net.answer = lambda site, slug: failure
    found, log = run(tmp_path)
    assert found == [] and state(tmp_path)["tried"] == []
    assert "1 did not answer and will be tried again" in log
    net.answer = lambda site, slug: BOARD if site == "ashby" else 404
    found, log = run(tmp_path)
    assert found == [("ashby", "acme", "acme")] and state(tmp_path)["tried"] == ["acme"]
    assert "did not answer" not in log
    assert (tmp_path / "ats_boards_learned.tsv").read_text(encoding="utf-8") == "ashby\tacme\tacme\n"


@pytest.mark.parametrize("answer", [404, 400, 410, (200, {"error": "nope"})])
def test_no_board_anywhere_is_not_asked_again(tmp_path, net, answer):
    net.answer = lambda site, slug: answer
    run(tmp_path)
    assert state(tmp_path)["tried"] == ["acme"]
    net.asked.clear()
    run(tmp_path)
    assert net.asked == []


def test_one_busy_site_and_two_404s_is_tried_again(tmp_path, net):
    net.answer = lambda site, slug: 429 if site == "greenhouse" else 404
    run(tmp_path)
    assert state(tmp_path)["tried"] == []


def test_board_on_a_later_site_counts_when_an_earlier_one_was_busy(tmp_path, net):
    net.answer = lambda site, slug: {"ashby": 429, "greenhouse": 404, "lever": (200, [])}[site]
    found, _ = run(tmp_path)
    assert found == [("lever", "acme", "acme")] and state(tmp_path)["tried"] == ["acme"]


def test_known_board_is_crossed_off_without_a_request(tmp_path, net):
    run(tmp_path, {("ashby", "acme")})
    assert net.asked == [] and state(tmp_path)["tried"] == ["acme"]
    assert not discover.due(tmp_path, days=6.9)


def test_early_stop_limits_the_requests(tmp_path, net):
    net.companies = [company(f"co{i}") for i in range(100)]
    net.answer = lambda site, slug: httpx.ConnectError("offline")
    _, log = run(tmp_path)
    # 20 silent companies, plus at most 7 already under way on the other threads; 3 requests each.
    assert 20 * 3 <= len(net.asked) <= 27 * 3
    assert state(tmp_path)["tried"] == []
    assert "100 did not answer" in log


def test_answers_in_between_do_not_stop_the_run(tmp_path, net):
    net.companies = [company(f"co{i}") for i in range(60)]
    net.answer = lambda site, slug: 429 if site == "ashby" else 404
    run(tmp_path)
    assert len(net.asked) == 60 * 3


@pytest.mark.parametrize("answer, wait_days", [(429, 1), (404, 7)])
def test_next_run(tmp_path, net, monkeypatch, answer, wait_days):
    net.answer = lambda site, slug: answer
    now = time.time()
    monkeypatch.setattr(discover.time, "time", lambda: now)
    run(tmp_path)
    monkeypatch.setattr(discover.time, "time", lambda: now + wait_days * DAY - 3600)
    assert not discover.due(tmp_path)
    monkeypatch.setattr(discover.time, "time", lambda: now + wait_days * DAY + 3600)
    assert discover.due(tmp_path)


@pytest.mark.parametrize("content", [b"{not json", b"\xff\xfe\x00", b"[1, 2]", b'"x"',
                                     b'{"version": 2, "time": "soon", "tried": 5}',
                                     b'{"version": 2, "tried": [{}, ["a"]]}'])
def test_damaged_state_counts_as_empty(tmp_path, net, content):
    discover.state_path(tmp_path).write_bytes(content)
    assert discover.due(tmp_path)
    run(tmp_path)
    assert state(tmp_path)["tried"] == ["acme"]


def test_old_state_is_checked_once_more(tmp_path, net):
    discover.state_path(tmp_path).write_text(json.dumps({"time": time.time(), "tried": ["acme"]}), encoding="utf-8")
    assert not discover.due(tmp_path)
    run(tmp_path)
    assert net.asked and state(tmp_path) == {"version": 2, "time": state(tmp_path)["time"], "tried": ["acme"]}
    net.asked.clear()
    run(tmp_path)
    assert net.asked == []


@pytest.mark.parametrize("site", ["ashby", "greenhouse"])
def test_list_where_an_object_is_expected(tmp_path, net, site):
    net.answer = lambda s, slug: (200, ["jobs"]) if s == site else 404
    found, _ = run(tmp_path)
    assert found == [] and state(tmp_path)["tried"] == ["acme"]
