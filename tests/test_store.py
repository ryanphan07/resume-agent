"""Job ids, the queue, the applied list, company rules, and per-job state on disk."""

from __future__ import annotations

import csv
from datetime import date, timedelta

import pytest

from resume_tools import data
from resume_tools.store import Job, Store, age_penalty, effective_score, job_id, norm_url, posting_key, slug


# ------------------------------------------------------------------ ids
@pytest.mark.parametrize("a,b", [
    ("https://www.Boards.greenhouse.io/acme/jobs/123/", "https://boards.greenhouse.io/acme/jobs/123"),
    ("https://jobs.lever.co/acme/abc/apply", "https://jobs.lever.co/acme/abc"),
    ("https://acme.com/careers?gh_jid=55&utm_source=x", "https://acme.com/careers?utm_source=y&gh_jid=55"),
])
def test_same_posting_gets_the_same_id(a, b):
    assert norm_url(a) == norm_url(b)
    assert job_id(a) == job_id(b)


def test_different_postings_get_different_ids():
    assert job_id("https://acme.com/careers?gh_jid=55") != job_id("https://acme.com/careers?gh_jid=56")
    assert job_id(company="Acme Inc.", role="SWE") == job_id(company="acme", role=" swe ")
    assert len(job_id("https://x.com/1")) == 10


WD = "https://examplecorp.wd1.myworkdayjobs.com"
TT = "7000000000000000001"


@pytest.mark.parametrize("a,b", [
    ("https://boards.greenhouse.io/examplecorp/jobs/1111111?gh_jid=1111111",
     "https://job-boards.greenhouse.io/examplecorp/jobs/1111111"),
    ("https://example.com/careers?gh_jid=1111111&utm_source=x",
     "https://boards.greenhouse.io/examplecorp/jobs/1111111"),
    (f"{WD}/en-US/External/job/Remote/Software-Engineer_R-12345",
     f"{WD}/External/job/San-Jose/Software-Engineer-1_R-12345-1/apply/applyManually"),
    (f"{WD}/External/job/Remote/Engineer_JR1234567-2", f"{WD}/Careers/job/JR1234567/Engineer_JR1234567/"),
    ("https://www.amazon.jobs/en/jobs/2222222/software-engineer", "https://amazon.jobs/jobs/2222222"),
    (f"https://jobs.bytedance.com/en/position/{TT}/detail", f"https://joinbytedance.com/search/{TT}"),
    (f"https://lifeattiktok.com/search/{TT}?spread=x", f"https://careers.joinbytedance.com/search/{TT}/"),
])
def test_one_posting_under_two_links_has_one_key(a, b):
    assert posting_key(a) == posting_key(b) != ""


@pytest.mark.parametrize("a,b", [
    ("https://boards.greenhouse.io/examplecorp/jobs/1111111", "https://boards.greenhouse.io/examplecorp/jobs/1111112"),
    (f"{WD}/External/job/Remote/Engineer_R-12345", f"{WD}/External/job/Remote/Engineer_R-12346"),
    (f"{WD}/External/job/Remote/Engineer_R-12345",
     "https://othercorp.wd1.myworkdayjobs.com/External/job/Remote/Engineer_R-12345"),
    ("https://amazon.jobs/en/jobs/2222222/engineer", "https://amazon.jobs/en/jobs/2222223/engineer"),
])
def test_different_postings_have_different_keys(a, b):
    assert posting_key(a) and posting_key(b) and posting_key(a) != posting_key(b)


@pytest.mark.parametrize("url", [
    "https://jobs.example.com/0b0b0b0b-1111-2222-3333-444444444444/job/1",  # only a board uuid
    "https://jobs.example.com/0b0b0b0b-1111-2222-3333-444444444444/job/2",
    "https://example.com/jobs/1111111",  # not a known site
    "https://notgreenhouse.io/examplecorp/jobs/1111111",
    "https://jobs.bytedance.com/en/position/123",
    f"{WD}/External/job/Remote/Engineer",
    "",
])
def test_other_links_have_no_key(url):
    assert posting_key(url) == ""


def test_queue_and_applied_list_know_a_second_link_form(cfg):
    st = Store(cfg)
    base = "https://boards.greenhouse.io/examplecorp/jobs/"
    assert st.add_to_queue({"id": "a", "url": base + "1111111?gh_jid=1111111"})
    assert not st.add_to_queue({"id": "b", "url": base + "1111111"})
    st.add_applied({"id": "c", "url": base + "3333333?gh_jid=3333333"})
    assert st.is_applied("d", base + "3333333")
    assert not st.add_to_queue({"id": "d", "url": base + "3333333"})
    assert not st.is_applied("e", base + "4444444")


def test_slug():
    assert slug("Acme, Inc. (SF)") == "AcmeIncSF"
    assert slug("!!!") == "Company"


# ------------------------------------------------------------------ queue ordering
def row(i, score, days_old=0, **kw):
    posted = (date.today() - timedelta(days=days_old)).isoformat()
    return {"id": f"id{i}", "company": f"Co{i}", "role": "SWE", "url": f"https://x.com/{i}", "score": str(score),
            "date_posted": posted, **kw}


def test_age_penalty_starts_after_a_week_and_is_capped():
    assert age_penalty(row(1, 5, days_old=7)) == 0
    assert age_penalty(row(1, 5, days_old=17)) == pytest.approx(1.0)
    assert age_penalty(row(1, 5, days_old=400)) == 3.0
    assert age_penalty({"date_posted": "not a date"}) == 0


def test_queue_sorts_by_score_minus_age(cfg):
    st = Store(cfg)
    st.save_queue([row(1, 6, days_old=30), row(2, 5), row(3, 7, days_old=0)])
    assert [r["id"] for r in st.queue()] == ["id3", "id2", "id1"]  # id1: 6 - 2.3 = 3.7


def test_old_hand_ranked_scores_are_rescaled_once(cfg):
    st = Store(cfg)
    st.save_queue([row(1, 100), row(2, 99)])
    assert all(float(r["score"]) < 50 for r in st.queue())
    with open(st.queue_p, newline="", encoding="utf-8") as f:
        assert all(float(r["score"]) < 50 for r in csv.DictReader(f))


def _queued(n, score, flags, days_ago):
    day = (date.today() - timedelta(days=days_ago)).isoformat()
    return {**row(n, score), "flags": flags, "date_added": day, "date_posted": day,
            "role": "Software Engineer, New Grad", "location": "San Francisco, CA",
            "reason": "general SWE role, Bay Area, posted in the last few hours, score 7.0"}


def test_the_front_spot_of_a_new_posting_wears_off(cfg):
    st = Store(cfg)
    st.save_queue([_queued(1, 48.8, "priority; custom", 22), _queued(2, 44.8, "fresh; no account needed", 22),
                   _queued(3, 49.4, "fresh", 1), _queued(4, 47.0, "fresh", 2), _queued(5, 7.5, "no account needed", 0)])
    q = st.queue()
    assert [r["id"] for r in q] == ["id3", "id4", "id5", "id1", "id2"]
    by_id = {r["id"]: r for r in q}
    assert by_id["id1"]["flags"] == "custom" and by_id["id2"]["flags"] == "no account needed"
    assert by_id["id2"]["reason"] == "general SWE role, Bay Area, score 7.0"  # it is not hours old any more
    assert max(float(r["score"]) for r in q) < 12
    assert st.queue() == q  # settled, and saved
    with open(st.queue_p, newline="", encoding="utf-8") as f:
        assert {r["id"]: r["score"] for r in csv.DictReader(f)} == {r["id"]: r["score"] for r in q}


def test_the_newest_posting_goes_to_the_front_however_high_the_scores_have_grown(cfg):
    st = Store(cfg)
    st.save_queue([_queued(1, 49.8, "fresh", 1), _queued(2, 6, "", 1)])
    assert st.add_to_queue(_queued(3, 7, "fresh", 0), top=True)  # 50.8, which used to be taken for an old shortlist score
    assert [r["id"] for r in st.queue()] == ["id3", "id1", "id2"]


def test_a_job_he_put_on_top_himself_stays_there(cfg):
    st = Store(cfg)
    st.save_queue([_queued(1, 6, "fresh; custom", 2), _queued(2, 9, "", 0)])
    q = st.queue()
    st.put_on_top(next(r for r in q if r["id"] == "id1"), q)
    for r in q:
        r["date_added"] = (date.today() - timedelta(days=40)).isoformat()
    st.save_queue(q)
    assert st.queue()[0]["id"] == "id1" and st.queue()[0]["flags"] == "custom"


def test_add_to_queue_dedupes_and_skips_applied(cfg):
    st = Store(cfg)
    assert st.add_to_queue(row(1, 5))
    assert not st.add_to_queue(row(1, 5))
    st.add_applied({"id": "idX", "url": "https://www.x.com/2/"})
    assert not st.add_to_queue(row(2, 5))           # same posting by URL, different id
    assert st.add_to_queue(row(3, 1), top=True)
    assert st.queue()[0]["id"] == "id3"


def test_csv_writes_are_atomic_and_leave_no_temp_file(cfg):
    st = Store(cfg)
    st.save_queue([row(1, 5)])
    assert st.queue_p.exists() and not st.queue_p.with_suffix(".tmp").exists()


def test_history_skips_corrupt_lines(cfg):
    st = Store(cfg)
    st.log("skipped", id="a")
    with open(st.history_p, "a", encoding="utf-8") as f:
        f.write("{not json\n")
    st.log("skipped", id="b")
    assert st.skipped_ids() == {"a", "b"}


# ------------------------------------------------------------------ company rules
def test_rule_blocks(cfg):
    st = Store(cfg)
    rules = (cfg.data_dir / "company_rules.md").read_text(encoding="utf-8")
    assert st.rule_blocks("BlockedCo Inc", rules)[0].startswith("BLOCKED until 2099-01-01")
    assert st.rule_blocks("Capco", rules) == ["CAP NOTE (0/1 used): one application ever"]
    st.add_applied({"id": "1", "company": "Capco", "date_applied": date.today().isoformat()})
    assert st.rule_blocks("Capco", rules)[0].startswith("CAP REACHED (1/1)")
    for i in range(2):
        st.add_applied({"id": f"l{i}", "company": "Limit Co Labs", "date_applied": date.today().isoformat()})
    assert st.rule_blocks("limitco", rules)[0].startswith("LIMIT REACHED (2/2 in 30 days)")
    assert st.rule_blocks("Unrelated", rules) == []


def test_parse_rules_and_company_matching():
    r = data.parse_rules("- block: A, B Corp | until: always | why\n- limit: C | max: 3 | days: 90 | x\nnot a rule")
    assert [x.kind for x in r] == ["block", "limit"]
    assert r[0].names == ["A", "B Corp"] and r[0].until is None
    assert (r[1].max, r[1].days) == (3, 90)
    assert data.same_company("Stripe, Inc.", "stripe")
    assert data.same_company("Databricks", "Databricks Inc (SF)")
    assert data.same_company("Amazon", "Amazon Web Services")  # contained names of 4+ characters match
    assert not data.same_company("IBM", "IBMX")                 # ...shorter ones must match exactly
    assert not data.same_company("", "")


@pytest.mark.parametrize("a,b", [
    ("Amazon", "Amazon Web Services"),
    ("DoorDash", "Door Dash Labs"),
    ("Disney", "The Walt Disney Company"),
    ("Google", "Google LLC"),
    ("OpenAI", "Open AI"),
    ("Robinhood", "Robinhood Markets, Inc."),
])
def test_same_company_matches_whole_words(a, b):
    assert data.same_company(a, b) and data.same_company(b, a)


@pytest.mark.parametrize("a,b", [
    ("Meta", "Metabase"),         # v9.8: a name inside one word is a different company
    ("data", "Databricks"),       # /track matches each word Ryan types against company names
    ("Scale", "Scaleway"),
    ("Snap", "Snapdragon Labs"),
    ("AI", "Scale AI"),           # names under 4 characters must match exactly
])
def test_same_company_rejects_partial_words(a, b):
    assert not data.same_company(a, b) and not data.same_company(b, a)


def test_track_style_word_match_no_longer_hits_unrelated_companies(cfg):
    st = Store(cfg)
    for i, c in enumerate(["Databricks", "Metabase", "Meta"]):
        st.add_applied({"id": str(i), "company": c, "date_applied": date.today().isoformat()})
    assert [r["company"] for r in st.prior_applications("Meta Platforms")] == ["Meta"]
    assert st.prior_applications("data") == []


def test_a_block_is_over_on_its_until_date(cfg):
    st = Store(cfg)
    today, tomorrow = date.today(), date.today() + timedelta(days=1)
    assert st.rule_blocks("Acme", f"- block: Acme | until: {today} | why") == []
    assert st.rule_blocks("Acme", f"- block: Acme | until: {tomorrow} | why") == [f"BLOCKED until {tomorrow}: why"]
