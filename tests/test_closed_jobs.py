"""A posting that is gone is found before any work is spent on it (no Claude, no network)."""

from __future__ import annotations

import httpx

from resume_tools import cli, fetch
from resume_tools.store import Job, Store


def test_a_closed_workday_job_is_not_worked_on(cfg, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if "/wday/cxs/" in str(request.url):
            return httpx.Response(403, json={"errorCode": "S22"})
        return httpx.Response(200, text="<html><body></body></html>")
    monkeypatch.setattr(fetch, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    url = "https://exampleco.wd5.myworkdayjobs.com/External/job/Oakland-CA/Engineer_R1"
    job = Job(id="abc123", company="Exampleco", role="Engineer", url=url, folder=cfg.resumes_dir / "Exampleco")
    assert "the posting is closed" in cli.pre_apply_skip(cfg, Store(cfg), job)
