"""Which job locations count as California, and as the Bay Area."""

import time

import pytest

from resume_tools import cli, findjobs
from resume_tools.data import Config
from resume_tools.store import Job, Store

SCORES = {
    3.0: ["San Francisco, CA", "SF", "SF / NYC", "SF, NY", "San Francisco, New York", "New York, NY, Oakland, CA",
          "New York, NY or San Jose, CA", "Newark", "Dublin, CA", "Dublin, California", "US, CA, Santa Clara",
          "US-CA-Santa Clara", "CA-San Francisco", "San Mateo, California, United States",
          "Oakland, New York", "NYC | Palo Alto", ["Newark, NJ", "San Jose, CA"]],
    1.5: ["LA", "NYC / LA", "Los Angeles, CA", "USA-CA-San Diego", "California", "California, USA", "Truckee, CA"],
    0.5: ["Remote, US", ["Newark, NJ", "Remote in USA"]],
    0.0: ["Newark, NJ", "Fremont, NE", "Oakland, MI", "Belmont, MA", "San Jose, Costa Rica", "Brisbane, Australia",
          "US, NJ, Newark", "New Orleans, LA", "Pasadena, TX", "Vancouver, BC, CA", "California, MD", "LATAM",
          "ATLANTA", "Brisbane, Queensland", "Roseville, MN", "Davis, WV", "Toronto, ON, CA", "Lafayette, LA, USA",
          "US-NJ-Newark", "Newark, New Jersey", "Newark (NJ)", "Dublin, OH", "Dublin, Ireland", "Cambridge, MA",
          "Dallas, TX", "Remote", []],
}
CASES = [(loc if isinstance(loc, list) else [loc], score) for score, locs in SCORES.items() for loc in locs]


@pytest.mark.parametrize("locs,score", CASES, ids=["; ".join(locs) or "empty" for locs, _ in CASES])
def test_location_score(locs, score):
    assert findjobs._loc_score(locs) == (score, "; ".join(locs))


def test_rescore_row_gives_no_location_points_to_newark_new_jersey():
    row = {"company": "Acme", "role": "Software Engineer", "url": "https://acme.example/1"}
    nj = findjobs.rescore_row(Config(), {**row, "location": "Newark, NJ"})
    ca = findjobs.rescore_row(Config(), {**row, "location": "Newark, CA"})
    assert ca - nj == 3.0


def test_candidates_keep_only_the_california_listings(tmp_path):
    def listing(company, location):
        return {"company_name": company, "title": "Software Engineer", "locations": [location], "active": True,
                "url": f"https://{company.lower()}.example/job", "date_posted": time.time()}

    listings = [listing("Jersey", "Newark, NJ"), listing("Clara", "US-CA-Santa Clara")]
    cfg = Config(jobs_dir=tmp_path / "jobs", resumes_dir=tmp_path / "resumes", data_dir=tmp_path / "data")
    found, _ = findjobs.candidates(cfg, Store(cfg), "", listings)
    assert [c.company for c in found] == ["Clara"]


GH = "https://boards.greenhouse.io/examplecorp/jobs/1111111"


def _listed(url, title="Software Engineer 1", location="San Francisco, CA"):
    return {"company_name": "Examplecorp", "title": title, "locations": [location], "active": True, "url": url,
            "date_posted": time.time()}


def _found(cfg, *listings):
    return findjobs.candidates(cfg, Store(cfg), "", list(listings))[0]


@pytest.mark.parametrize("record", [
    lambda st, row: st.add_applied(row),
    lambda st, row: st.log("skipped", **row),
    lambda st, row: st.add_to_queue(row),
], ids=["applied", "skipped", "queued"])
def test_a_known_posting_stays_out_under_another_link_and_title(cfg, record):
    assert _found(cfg, _listed(GH))
    record(Store(cfg), {"id": "old", "company": "Examplecorp", "role": "Software Engineer I",
                        "url": GH + "?gh_jid=1111111"})
    assert _found(cfg, _listed(GH)) == []


def test_two_copies_in_one_download_give_the_better_one(cfg):
    found = _found(cfg, _listed(GH, "Software Developer", "Irvine, CA"), _listed(GH + "?gh_jid=1111111"))
    assert [c.role for c in found] == ["Software Engineer 1"]


def test_the_same_workday_number_at_two_companies_is_two_jobs(cfg):
    def wd(tenant, title):
        return _listed(f"https://{tenant}.wd1.myworkdayjobs.com/External/job/Remote/Engineer_R-12345", title)

    assert len(_found(cfg, wd("examplecorp", "Software Engineer"), wd("othercorp", "Backend Engineer"))) == 2


def test_queue_remove_keeps_the_posting_out_under_its_other_link(workspace, cfg):
    Store(cfg).add_to_queue({"id": "old", "company": "Examplecorp", "role": "Software Engineer I",
                             "url": GH + "?gh_jid=1111111"})
    cli.main(["queue", "remove", "1"])
    assert Store(cfg).queue() == []
    assert _found(cfg, _listed(GH)) == []


def test_park_replaces_a_queued_copy_under_another_link(workspace, cfg):
    st = Store(cfg)
    job = Job(id="mine", company="Examplecorp", role="Software Engineer I", url=GH + "?gh_jid=1111111",
              folder=cfg.resumes_dir / "Examplecorp")
    job.save()
    st.set_current(job)
    st.add_to_queue({"id": "copy", "company": "Examplecorp", "role": "Software Engineer 1", "url": GH})
    cli.main(["park"])
    assert [r["id"] for r in st.queue()] == ["mine"]
