"""The local autofill server: who gets the userscript (it holds the token), and what a bad request gets back."""

from __future__ import annotations

import json
import queue
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from resume_tools import autofill

TOKEN = "planted-token-123"
COMPANY = "Examplecorp"
POSTS = ["/plan", "/handshake", "/edits", "/typed", "/submitted"]


@pytest.fixture
def server(cfg, monkeypatch):
    job = SimpleNamespace(id="a1", company=COMPANY, role="Software Engineer",
                          url="https://boards.greenhouse.io/examplecorp/jobs/1111111")
    for name, value in (("cfg", cfg), ("token", TOKEN), ("current", job), ("filled", set()), ("edits", {}), ("typed", {})):
        monkeypatch.setattr(autofill.STATE, name, value)
    monkeypatch.setattr(autofill, "EVENTS", queue.Queue())
    srv = ThreadingHTTPServer(("127.0.0.1", 0), autofill.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def call(port, method, path, body=None, host="", headers=None):
    """One request with Host and Content-Length set by hand. host=None sends no Host header."""
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.putrequest(method, path, skip_host=True)
        if host is not None:
            conn.putheader("Host", host or f"127.0.0.1:{port}")
        headers = dict(headers or {})
        if body is not None:
            headers.setdefault("Content-Length", str(len(body)))
        for name, value in headers.items():
            conn.putheader(name, value)
        conn.endheaders(body)
        res = conn.getresponse()
        return res.status, res.read().decode("utf-8")
    finally:
        conn.close()


def post(port, path, payload, **kw):
    return call(port, "POST", path, json.dumps(payload).encode(), **kw)


@pytest.mark.parametrize("name", ["127.0.0.1", "localhost"])
@pytest.mark.parametrize("dest", ["document", "empty", None])
def test_script_is_served_to_its_install_and_update(server, name, dest):
    status, text = call(server, "GET", "/resume-agent.user.js", host=f"{name}:{server}",
                        headers={"Sec-Fetch-Dest": dest} if dest else None)
    assert status == 200 and TOKEN in text


@pytest.mark.parametrize("dest", ["script", "iframe", "worker"])
def test_script_is_refused_to_a_page_loading_it(server, dest):
    status, text = call(server, "GET", "/resume-agent.user.js", headers={"Sec-Fetch-Dest": dest})
    assert status == 403 and TOKEN not in text


@pytest.mark.parametrize("host", ["evil.example", "evil.example:{port}", "127.0.0.1", "127.0.0.1:1", None])
def test_script_is_refused_for_a_foreign_host(server, host):
    status, text = call(server, "GET", "/resume-agent.user.js", host=host and host.format(port=server),
                        headers={"Sec-Fetch-Dest": "script"})
    assert status == 403 and TOKEN not in text
    status, text = call(server, "GET", "/resume-agent.user.js", host=host and host.format(port=server))
    assert status == 403 and TOKEN not in text


def test_status_does_not_name_the_job(server):
    status, text = call(server, "GET", "/status")
    assert status == 200 and json.loads(text) == {"ok": True} and COMPANY not in text
    assert call(server, "GET", "/status", host="evil.example")[0] == 403


@pytest.mark.parametrize("path", POSTS)
def test_foreign_host_is_refused_even_with_the_token(server, path):
    payload = {"token": TOKEN, "url": autofill.STATE.current.url, "items": [{"q": "Why?"}], "fields": []}
    status, text = post(server, path, payload, host="evil.example")
    assert status == 403 and json.loads(text) == {"ok": False}
    assert autofill.EVENTS.empty() and not autofill.STATE.edits and not autofill.STATE.filled


@pytest.mark.parametrize("body", [b"[]", b'"x"', b"{broken", b'{"token": "\xff"}', b"[" * 100_000])
def test_malformed_body_gets_400(server, body):
    assert call(server, "POST", "/edits", body)[0] == 400
    assert post(server, "/edits", {"token": TOKEN, "items": []})[0] == 200


@pytest.mark.parametrize("length, expected", [("abc", 400), ("-1", 400), (str(autofill.MAX_BODY + 1), 413)])
def test_bad_length_is_answered_without_reading(server, length, expected):
    assert call(server, "POST", "/edits", headers={"Content-Length": length})[0] == expected
    assert post(server, "/edits", {"token": TOKEN, "items": []})[0] == 200


@pytest.mark.parametrize("sent", [None, "", "wrong", 5, ["x"], "é", "\ud800"])
def test_missing_or_wrong_token_is_refused(server, sent):
    status, text = post(server, "/submitted", {} if sent is None else {"token": sent})
    assert status == 403 and "bad token" in json.loads(text)["error"]
    assert autofill.EVENTS.empty()


def test_server_without_a_token_accepts_none(server, monkeypatch):
    monkeypatch.setattr(autofill.STATE, "token", "")
    assert post(server, "/submitted", {"token": ""})[0] == 403


def test_edits_with_the_token_still_work(server):
    status, text = post(server, "/edits", {"token": TOKEN, "items": [{"q": "Why?", "final": "Because."}]})
    assert status == 200 and json.loads(text) == {"ok": True}
    assert autofill.STATE.edits["Why?"]["final"] == "Because."
