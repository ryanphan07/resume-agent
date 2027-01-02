"""Watched companies: openings are reported once and never queued. No network."""

from types import SimpleNamespace

from resume_tools import fetch, notify, watch
from resume_tools.data import Config


def row(company, title, n):
    return {"company_name": company, "title": title, "url": f"https://jobs.ashbyhq.com/x/{n}", "active": True,
            "locations": ["Santa Clara, CA"]}


def test_new_openings_are_reported_once_and_only_ones_he_could_take(tmp_path, monkeypatch):
    cfg = Config()
    cfg.jobs_dir, cfg.watch_companies = tmp_path, ["Nvidia"]
    texts = {"1": "Bachelor's or Master's degree. Python.", "2": "Pursuing a MS or PhD in Computer Science."}
    monkeypatch.setattr(fetch, "resolve_url", lambda u, c=None: u)
    monkeypatch.setattr(fetch, "fetch_posting", lambda u: SimpleNamespace(text=texts[u[-1]]))
    pushed = []
    monkeypatch.setattr(notify, "push", lambda *a, **k: pushed.append(a))
    listings = [row("NVIDIA", "Software Engineer, New Grad", 1), row("NVIDIA", "Compiler Engineer New Grad", 2),
                row("NVIDIA", "Senior Software Engineer", 3), row("Acme", "Software Engineer, New Grad", 4)]
    lines = watch.check(cfg, listings)
    assert len(lines) == 1 and "Software Engineer, New Grad" in lines[0] and len(pushed) == 1
    assert (tmp_path / "watch.md").read_text(encoding="utf-8").count("\n") == 1
    assert watch.check(cfg, listings) == [] and len(pushed) == 1
    assert not (tmp_path / "queue.csv").exists()
