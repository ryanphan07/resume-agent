"""Which job locations count as California, and as the Bay Area."""

import json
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
    0.0: ["Newark, NJ", "Berkeley Heights, NJ", "Fremont, NE", "Oakland, MI", "Belmont, MA", "San Jose, Costa Rica", "Brisbane, Australia",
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


def test_a_long_list_still_lets_better_jobs_in(cfg, workspace, capsys):
    with open(workspace / "config.toml", "a", encoding="utf-8") as f:
        f.write("queue_target = 2\n")
    st = Store(cfg)
    for jid, score in (("a", "8"), ("b", "6"), ("c", "3"), ("d", "2")):
        st.add_to_queue({"id": jid, "company": jid, "role": "Software Engineer", "url": f"https://x.com/{jid}", "score": score})
    one = {"location": "San Jose, CA", "posted": "", "flags": [], "base_hint": "SWE", "source": "list"}
    cands = [{**one, "id": f"n{n}", "company": company, "role": "Software Engineer, New Grad", "url": f"https://y.com/{n}", "score": score, **more}
             for n, (company, score, more) in enumerate([("Good", 9.9, {}), ("Weak fit", 9.5, {"fit": 2}), ("Same", 6.0, {}), ("Next", 6.1, {}),
                                                          # 7.0 on paper, 4.0 on the list after its age
                                                          ("Old", 7.0, {"posted": "2020-01-01"})])]
    st.dir.joinpath("candidates.json").write_text(json.dumps(cands), encoding="utf-8")

    cli.main(["findjobs", "--better", "10"])

    assert "Added 2 job(s)" in capsys.readouterr().out
    assert [r["company"] for r in Store(cfg).queue()] == ["Good", "a", "Next", "b", "c", "d"]


def test_the_night_run_looks_for_better_jobs_also_when_the_list_is_long(cfg, monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_cli", lambda *a, env=None: calls.append(a) or "ok")
    cli.local_refill(cfg, better=True)
    cli.local_refill(cfg)
    assert [c[:2] for c in calls if c[1] != "--show"] == [("findjobs", "--better"), ("findjobs", "--auto")]


def _prepared(cfg, st, jid, posting, role="Software Engineer", steps=("posting", "resume"), **row):
    st.add_to_queue({"id": jid, "company": f"Co {jid}", "role": role, "url": f"https://x.com/{jid}", "score": "6",
                     "location": "San Jose, CA", **row})
    folder = cfg.resumes_dir / jid
    folder.mkdir(parents=True)
    folder.joinpath("posting.md").write_text(f"Source: x\n\n{role}\nCompany: x\n\nAbout\n\nWhat you bring\n- {posting}", encoding="utf-8")
    Job(id=jid, company=f"Co {jid}", role=role, folder=folder, url=f"https://x.com/{jid}", steps=dict.fromkeys(steps, "x"),
        status="parked").save()


def test_prepared_jobs_are_read_again_when_the_scan_gets_better(cfg):
    st = Store(cfg)
    years = "5+ years of software engineering experience, including on-call"
    _prepared(cfg, st, "senior", years)
    _prepared(cfg, st, "current", years)
    _prepared(cfg, st, "byhand", years, source="added by Ryan")
    _prepared(cfg, st, "filled", years, steps=("posting", "resume", "application"))
    _prepared(cfg, st, "welcome", "0-2 years of experience")
    _prepared(cfg, st, "asks", "2+ years of experience, or equivalent practical experience")
    _prepared(cfg, st, "last", "Python", role="Software Engineer, New College Grad 2026")

    gone = findjobs.check_postings(cfg, st, keep="current")

    assert len(gone) == 1 and "Co senior" in gone[0] and "5+ years" in gone[0]
    assert gone[0].endswith("\n      https://x.com/senior")
    rows = {r["id"]: r for r in st.queue()}
    assert set(rows) == {"current", "byhand", "filled", "welcome", "asks", "last"}
    assert (rows["welcome"]["flags"], rows["welcome"]["score"]) == ("new grads welcome", "7.5")
    assert (rows["asks"]["flags"], rows["asks"]["score"]) == ("asks for 2+ years", "4.5")
    assert rows["last"]["flags"] == "for 2026 graduates"
    assert st.find_job("senior").status == "skipped"  # so that a refill doesn't bring it back
    assert [h["reason"] for h in st.history() if h["event"] == "skipped"] == ["auto-screen: 5+ years of experience required"]

    before = cfg.jobs_dir.joinpath("queue.csv").read_text(encoding="utf-8")
    assert findjobs.check_postings(cfg, st, keep="current") == []  # read once
    assert cfg.jobs_dir.joinpath("queue.csv").read_text(encoding="utf-8") == before


def test_an_old_row_outside_california_leaves_the_list(cfg):
    st = Store(cfg)
    st.add_to_queue({"id": "nj", "company": "Bank", "role": "Software Developer", "url": "https://x.com/1", "location": "Berkeley Heights, NJ"})
    st.add_to_queue({"id": "ca", "company": "Shop", "role": "Software Developer", "url": "https://x.com/2", "location": "Berkeley, CA; New York, NY"})
    st.add_to_queue({"id": "none", "company": "Inn", "role": "Software Developer", "url": "https://x.com/3"})
    assert findjobs.drop_misfits(st) == ["Bank | Software Developer\n      https://x.com/1"]
    assert [(h["event"], h["url"]) for h in st.history()] == [("misfit_dropped", "https://x.com/1")]
    assert st.skipped_ids() == set()  # it can still come back


DAY = 86400


@pytest.mark.parametrize("age_days,bonus", [(0, 1.5), (1.9, 1.5), (2.1, 1), (6.9, 1), (7.1, 0.5), (13.9, 0.5),
                                            (14.1, 0)])
def test_a_newer_posting_scores_higher(tmp_path, age_days, bonus):
    cfg = Config(jobs_dir=tmp_path / "jobs", resumes_dir=tmp_path / "resumes", data_dir=tmp_path / "data",
                 max_age_days=30)
    posting = {**_listed("https://acme.example/1"), "date_posted": time.time() - age_days * DAY}
    [found] = _found(cfg, posting)
    assert found.score == 3 + findjobs.title_score(cfg, "Examplecorp", posting["title"]) + bonus


def test_a_form_that_needs_no_account_and_a_link_that_needs_a_paste(tmp_path):
    cfg = Config(jobs_dir=tmp_path / "jobs", resumes_dir=tmp_path / "resumes", data_dir=tmp_path / "data")

    def score(**over):
        [found] = _found(cfg, {**_listed("https://acme.example/1"), **over})
        return found.score

    plain = score()
    assert score(url=GH) - plain == 1
    assert plain - score(_login=True) == 1


def test_rescore_row_bonuses():
    row = {"company": "Acme", "role": "Software Engineer", "url": "https://acme.example/1", "location": "SF"}
    plain = findjobs.rescore_row(Config(), row)

    def bonus(**over):
        return findjobs.rescore_row(Config(), {**row, **over}) - plain

    assert bonus(url=GH) == 1
    assert bonus(source="shortlist") == bonus(reason="hand-picked") == 1
    assert bonus(flags=findjobs.WELCOME) == 1.5


@pytest.mark.parametrize("title,points", [("Software Engineer", 0), ("Software Engineer, New Grad", 2),
                                          ("Backend Engineer", 1.5)])
def test_title_bonuses(title, points):
    assert findjobs.title_score(Config(), "Acme", title) == points
    assert findjobs.title_score(Config(preferred_companies=["Acme"]), "Acme", title) == points + 1
