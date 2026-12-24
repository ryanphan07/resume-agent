"""Only software, data and AI jobs reach the list, and job alerts name the real company."""

import json
import time

import pytest

from resume_tools import alerts, findjobs
from resume_tools.data import Config
from resume_tools.store import Store

SOFTWARE = ["Software Engineer I", "Flight Software Engineer I", "CAD Software Engineer", "Data Infrastructure Engineer",
            "Backend Engineer", "ML Engineer, Perception", "DevOps Engineer - Infrastructure", "Platform Engineer",
            "Founding Engineer, Infrastructure", "Forward Deployed Engineer New Grad", "Security Engineer",
            "Field Engineer (Developer Platform), Retail", "Inference Engineer", "Systems Engineer, Fleet Infrastructure",
            "Backend Compiler Engineer", "Quant Developer (Early Career)", "Research Engineer", "Cloud Engineer",
            "GPU Kernel Engineer", "Model Engineer, RL Inference", "Solutions Engineer"]
OTHER = ["Aerodynamics Engineer (Early Career)", "Airframe Build Engineer (Early Career)", "Quality Engineer I",
         "HITL Engineer I", "Radar Phase Array Engineer I", "Mission Integration Engineer - Payload I&T",
         "Avionics Associate Engineer (Spring 2027)", "Propulsion Engineer I", "Data Center Engineer I",
         "Vehicle Structures Engineer I (Thrust Structure)", "Power Validation Engineer New Grad",
         "Mixed Signal Validation Engineer IOs", "RTL Design Engineer - Interconnect & Network Datapath",
         "Space Systems Payload Engineer", "Fluids Systems Engineer, Space", "Engineer, Program/Project Mgmt"]


@pytest.mark.parametrize("title", SOFTWARE)
def test_a_software_title_counts(title):
    assert findjobs.is_software(title)


@pytest.mark.parametrize("title", OTHER)
def test_an_engineer_of_something_else_does_not(title):
    assert not findjobs.is_software(title)


def test_a_bare_engineer_counts_only_on_a_list_sorted_by_category():
    assert not findjobs.is_software("Associate Engineer")
    assert findjobs.is_software("Associate Engineer", listed_as_software=True)
    assert not findjobs.is_software("Associate Propulsion Engineer", listed_as_software=True)


def _cfg(tmp_path):
    return Config(jobs_dir=tmp_path / "jobs", resumes_dir=tmp_path / "resumes", data_dir=tmp_path / "data")


def test_candidates_leave_out_the_aerodynamics_job(tmp_path):
    def listing(n, title):
        return {"company_name": f"Acme{n}", "title": title, "locations": ["San Francisco, CA"], "active": True,
                "url": f"https://acme.example/{n}", "date_posted": time.time()}

    cfg = _cfg(tmp_path)
    found, _ = findjobs.candidates(cfg, Store(cfg), "", [listing(1, "Aerodynamics Engineer (Early Career)"),
                                                         listing(2, "Software Engineer, Early Career")])
    assert [c.role for c in found] == ["Software Engineer, Early Career"]


def test_misfits_leave_the_list_but_hand_picked_and_current_jobs_stay(tmp_path):
    store = Store(_cfg(tmp_path))
    rows = [("a", "Astro", "Aerodynamics Engineer", "company boards"), ("b", "Acme", "Software Engineer", "company boards"),
            ("c", "Rocket", "Quality Engineer I", "added by Ryan"), ("d", "Rocket", "HITL Engineer I", "company boards"),
            ("e", '<td class="pt-3"', "Data Engineer", "job alert (LinkedIn)")]
    for i, company, role, source in rows:
        assert store.add_to_queue({"id": i, "score": "5", "company": company, "role": role, "source": source,
                                   "url": f"https://jobs.example/{i}"})
    gone = findjobs.drop_misfits(store, keep="d")
    assert sorted(gone) == ["(no company name) | Data Engineer\n      https://jobs.example/e",
                            "Astro | Aerodynamics Engineer\n      https://jobs.example/a"]
    assert sorted(h["url"] for h in store.history()) == ["https://jobs.example/a", "https://jobs.example/e"]
    assert sorted(r["id"] for r in store.queue()) == ["b", "c", "d"]
    assert findjobs.drop_misfits(store, keep="d") == []


def test_why_line_gives_a_date_that_stays_true():
    line = findjobs.why_line({"base_hint": "SWE", "location": "San Francisco, CA", "score": 7.5,
                              "posted_ts": time.mktime((2026, 12, 2, 12, 0, 0, 0, 0, -1))})
    assert line == "general SWE role, Bay Area, posted Dec 02, score 7.5"


ALERTS = [
    (("Software Engineer, New Grad", '<td class="pt-3" data-test-id="job', "Acme &middot; San Francisco, CA (Hybrid)"),
     ("Software Engineer, New Grad", "Acme", "San Francisco, CA (Hybrid)")),
    (("for a AI Frameworks Engineer role. This is based on your alert", "Hi Sam, | Acme", ""),
     ("AI Frameworks Engineer", "Acme", "California")),
    (("Data Engineer", "Acme", "Oakland, CA"), ("Data Engineer", "Acme", "Oakland, CA")),
    (("Your job alert for Data Scientist", "New jobs match your alert.", ""), None),
    (("Data Engineer", '<td class="pt-3"', ""), None),
]


@pytest.mark.parametrize("row,want", ALERTS)
def test_an_alert_names_the_real_company(row, want):
    title, company, loc = row
    got = alerts.to_listing({"Title": title, "Company": company, "Location": loc, "Date": "2026-12-23",
                             "URL": "https://www.linkedin.com/jobs/view/1/"})
    assert (got and (got["title"], got["company_name"], got["locations"][0])) == want


def test_alerts_saved_by_an_older_version_are_repaired_when_read(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.jobs_dir.mkdir(parents=True)
    saved = [{"title": t, "company_name": c, "locations": [l or "California"], "url": "u"} for (t, c, l), _ in ALERTS]
    alerts.path(cfg).write_text(json.dumps(saved), encoding="utf-8")
    assert [(x["title"], x["company_name"], x["locations"][0]) for x in alerts.load(cfg)] == [w for _, w in ALERTS if w]
