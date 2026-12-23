"""Which job locations count as California, and as the Bay Area."""

import time

import pytest

from resume_tools import findjobs
from resume_tools.data import Config
from resume_tools.store import Store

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
