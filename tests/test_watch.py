"""Watched companies: openings are reported once and never queued. No network."""

import json
from types import SimpleNamespace

import httpx
import pytest

from resume_tools import fetch, notify, store, watch
from resume_tools.data import Config


def row(company, title, n):
    return {"company_name": company, "title": title, "url": f"https://jobs.ashbyhq.com/x/{n}", "active": True,
            "locations": ["Santa Clara, CA"]}


@pytest.mark.parametrize("text, only", [
    ("- A Masters or PhD in Computer Science (or equivalent experience).", True),
    ("Pursuing a MS or PhD.", True),
    ("- Bachelor's, Masters or PhD in CS.", False),
    ("- BS or MS in CS.\n- PhD is a plus.", False),
])
def test_roles_asking_for_a_higher_degree_are_left_out(text, only):
    assert watch.advanced_degree_only(text) is only


def test_new_openings_are_reported_once_and_only_ones_he_could_take(tmp_path, monkeypatch):
    cfg = Config()
    cfg.jobs_dir, cfg.watch_companies = tmp_path, ["Nvidia"]
    texts = {"1": "Bachelor's or Master's degree. Python.", "2": "Pursuing a MS or PhD in Computer Science."}
    monkeypatch.setattr(fetch, "resolve_url", lambda u, c=None: u)
    monkeypatch.setattr(fetch, "fetch_posting", lambda u: SimpleNamespace(text=texts[u[-1]]))
    monkeypatch.setattr(fetch, "check_open", lambda u: ("closed" if u.endswith("5") else "open", ""))
    pushed = []
    monkeypatch.setattr(notify, "push", lambda *a, **k: pushed.append(a))
    listings = [row("NVIDIA", "Software Engineer, New Grad", 1), row("NVIDIA", "Compiler Engineer New Grad", 2),
                row("NVIDIA", "Senior Software Engineer", 3), row("Acme", "Software Engineer, New Grad", 4),
                row("NVIDIA", "System Software Engineer, New Grad", 5)]  # gone from the site
    lines = watch.check(cfg, listings)
    assert len(lines) == 1 and "Software Engineer, New Grad" in lines[0] and len(pushed) == 1
    assert (tmp_path / "watch.md").read_text(encoding="utf-8").count("\n") == 1
    assert watch.check(cfg, listings) == [] and len(pushed) == 1
    assert not (tmp_path / "queue.csv").exists()


@pytest.fixture
def cfg(tmp_path):
    c = Config()
    c.jobs_dir, c.watch_companies = tmp_path, ["Nvidia"]
    return c


@pytest.fixture
def pushed(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "push", lambda *a, **k: sent.append(a))
    monkeypatch.setattr(fetch, "resolve_url", lambda u, c=None: u)
    monkeypatch.setattr(fetch, "fetch_posting", lambda u: SimpleNamespace(text="Bachelor's degree. Python."))
    monkeypatch.setattr(fetch, "check_open", lambda u: ("open", ""))
    return sent


def failing(monkeypatch, message):
    def fetch_posting(url):
        raise fetch.FetchError(message)
    monkeypatch.setattr(fetch, "fetch_posting", fetch_posting)


ENGINEER = "Software Engineer, New Grad"


@pytest.mark.parametrize("message", [
    "generic: Client error '404 Not Found' for url 'https://jobs.ashbyhq.com/x/1'",
    "generic: 404 Not Found",
])
def test_a_posting_that_is_gone_is_not_reported(cfg, pushed, monkeypatch, message):
    failing(monkeypatch, message)
    assert watch.check(cfg, [row("Nvidia", ENGINEER, 1)]) == [] and not pushed
    assert not (cfg.jobs_dir / "watch.md").exists()


@pytest.mark.parametrize("message", [
    "generic: Client error '403 Forbidden' for url 'https://example.com/jobs/404'",
    "generic: Server error '500 Internal Server Error' for url 'https://example.com/404-1'",
    "generic: html: only 404 chars",
    "generic: timed out",
])
def test_a_posting_that_could_not_be_read_is_still_reported(cfg, pushed, monkeypatch, message):
    failing(monkeypatch, message)
    lines = watch.check(cfg, [row("Nvidia", ENGINEER, 1)])
    assert len(lines) == 1 and "(couldn't read it: check the requirements)" in lines[0] and len(pushed) == 1


def test_a_short_link_and_the_direct_link_are_one_posting(cfg, pushed, monkeypatch):
    direct = "https://boards.greenhouse.io/nvidia/jobs/555"
    monkeypatch.setattr(fetch, "resolve_url", lambda u, c=None: direct if "bit.ly" in u else u)
    short = {**row("Nvidia", ENGINEER, 1), "url": "https://bit.ly/abc"}
    assert len(watch.check(cfg, [short])) == 1
    other = {**short, "url": "https://job-boards.greenhouse.io/nvidia/jobs/555"}
    assert watch.check(cfg, [short, {**short, "url": direct}, other]) == [] and len(pushed) == 1


def test_postings_over_the_hourly_cap_wait_for_the_next_run(cfg, pushed):
    listings = [row("Nvidia", ENGINEER, n) for n in range(watch.PER_RUN + 3)]
    assert len(watch.check(cfg, listings)) == watch.PER_RUN
    assert len(watch.check(cfg, listings)) == 3
    assert watch.check(cfg, listings) == []


def test_no_watched_companies_does_nothing(cfg, pushed):
    cfg.watch_companies = []
    assert watch.check(cfg, [row("Nvidia", ENGINEER, 1)]) == []
    assert not pushed and list(cfg.jobs_dir.iterdir()) == []


def test_another_run_that_reported_it_first_is_not_repeated(cfg, pushed, monkeypatch):
    listings = [row("Nvidia", ENGINEER, 1)]
    seen_p = cfg.jobs_dir / "watch_seen.json"

    def fetch_posting(url):  # the other run finishes while this one is reading the posting
        seen_p.write_text(json.dumps([store.job_id(url), "theirs"]), encoding="utf-8")
        return SimpleNamespace(text="Bachelor's degree.")
    monkeypatch.setattr(fetch, "fetch_posting", fetch_posting)
    assert watch.check(cfg, listings) == [] and not pushed
    assert not (cfg.jobs_dir / "watch.md").exists()
    assert "theirs" in json.loads(seen_p.read_text(encoding="utf-8"))


def test_the_files_are_written_under_the_jobs_lock(cfg, pushed, monkeypatch):
    held = []
    real = watch.write_atomic

    def write(path, text):
        held.append(bool(store._depth))
        real(path, text)
    monkeypatch.setattr(watch, "write_atomic", write)
    watch.check(cfg, [row("Nvidia", ENGINEER, 1)])
    assert held == [True]


def card(n, title):
    return f"""<li class="lLd3Je" ssk='17:{n}'><h3 class="QJPWVe">{title}</h3></li>"""


def google_client(pages, asked):
    def handler(request):
        asked.append(int(request.url.params["page"]))
        assert request.url.params["target_level"] == "EARLY"
        return httpx.Response(200, text=pages.get(asked[-1], ""))
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_google_cards_are_read_until_a_short_page():
    pages = {1: "".join(card(n, "Engineer &amp; Developer") for n in range(20)), 2: card(99, "Software Engineer")}
    asked = []
    with google_client(pages, asked) as c:
        found = watch.google_early(c)
    assert asked == [1, 2] and len(found) == 21
    assert found[0] == ("Engineer & Developer", "https://www.google.com/about/careers/applications/jobs/results/0")


def test_google_stops_after_five_pages():
    full = "".join(card(n, "Software Engineer") for n in range(20))
    asked = []
    with google_client({n: full for n in range(1, 10)}, asked) as c:
        watch.google_early(c)
    assert asked == [1, 2, 3, 4, 5]


def test_google_not_answering_is_logged_and_the_rest_still_reported(cfg, monkeypatch):
    cfg.watch_companies = ["Nvidia", "Google"]

    def down(client):
        raise httpx.ConnectError("no route")
    monkeypatch.setattr(watch, "google_early", down)
    logged = []
    rows = watch.openings(cfg, [row("Nvidia", ENGINEER, 1)], logged.append)
    assert [r[0] for r in rows] == ["Nvidia"] and logged == ["(Google's early-career page skipped: ConnectError)"]


@pytest.mark.parametrize("status, body, state", [(200, "{}", "open"), (404, "Position not found", "closed"), (503, "", "unknown")])
def test_a_removed_posting_on_a_company_site_is_closed(monkeypatch, status, body, state):
    answer = httpx.MockTransport(lambda request: httpx.Response(status, text=body))
    monkeypatch.setattr(fetch, "_client", lambda: httpx.Client(transport=answer))
    assert fetch.check_open("https://jobs.nvidia.com/careers/job/893399494207")[0] == state
