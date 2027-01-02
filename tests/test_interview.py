"""Times and deadlines read from employer emails (resume_tools/interview.py). Fixed dates, no network."""

from datetime import datetime

import pytest

from resume_tools import interview as I

GOT = datetime(2026, 12, 23, 10, 0)


def read(text: str) -> dict:
    return I.read_email(text, received=GOT)


def add(cfg, body: str, msg_id: str, stage: str = "Technical Interview") -> dict:
    return I.add(cfg, "Acme", stage, email={"Subject": "Hi", "Body": body}, received=GOT, msg_id=msg_id)[0]


@pytest.mark.parametrize("text", ["Your interview is on January 12 at 2:00 PM ET.",
                                  "Your interview is on January 12 at 2:00 PM (Eastern Time).",
                                  "Your interview is on January 12 at 2:00 p.m. EDT."])
def test_interview_time_is_converted_to_pacific(text):
    assert read(text)["when"] == "2027-01-12T11:00"


@pytest.mark.parametrize("text,deadline", [
    ("This was sent by Acme Recruiting. Please complete it by December 28.", "2026-12-28T23:59"),
    ("We reply within 24 hours. Your assessment is due by January 5.", "2027-01-05T23:59"),
    ("Complete the challenge by 1/8.", "2027-01-08T23:59"),
    ("Due by January 6 at 5 p.m. ET", "2027-01-06T14:00"),
    ("Due on January 6 by 5pm.", "2027-01-06T17:00"),
    ("Due by 5 p.m. January 6.", "2027-01-06T17:00"),
    ("Please finish by Jan. 6.", "2027-01-06T23:59"),
    ("Please finish this by\nJanuary 6.", "2027-01-06T23:59"),
    ("Submit by 5 p.m. Results come by January 20.", "2027-01-20T23:59"),
    ("Complete it within 5 days. The link expires on January 20.", "2026-12-28T10:00"),
    ("Finish by January 20, and no later than January 9 for priority.", "2027-01-09T23:59"),
    ("We ask that you reply by January 4.", "2027-01-04T23:59"),
    ("You'll hear back from us within 2 days. Due by January 5.", "2027-01-05T23:59"),
    ("Our team will review it before January 2. Due by January 5.", "2027-01-05T23:59"),
    ("Your account was made by December 1. Due by January 5.", "2027-01-05T23:59"),
])
def test_stated_deadline(text, deadline):
    out = read(text)
    assert (out["deadline"], out["deadline_guess"]) == (deadline, False)


def test_deadline_in_an_unconvertible_zone_is_the_morning_before():
    out = read("Your assessment is due by January 6 at 5pm UTC.")
    assert (out["deadline"], out["deadline_guess"]) == ("2027-01-05T09:00", True)


def test_no_deadline_is_a_seven_day_guess():
    out = read("Here is your HackerRank assessment.")
    assert (out["deadline"], out["deadline_guess"]) == ("2026-12-30T23:59", True)


def test_dotted_pm():
    assert read("Your interview is on January 12 at 2:00 p.m.")["when"] == "2027-01-12T14:00"
    assert I.parse_when("January 12 at 2:00 p.m.", GOT) == datetime(2027, 1, 12, 14)


@pytest.mark.parametrize("text", ["2026-13-40", "market 5 at 3pm", "Jan 12 3pm UTC", "2027-01-12T14:00Z"])
def test_unreadable_times(text):
    assert I.parse_when(text, GOT) is None


@pytest.mark.parametrize("text,hour", [
    ("Jan 12 2:00 PM - 3:00 PM EST", 11), ("Jan 12 2pm with the central team", 14), ("Jan 12 2pm CT", 12),
    ("Jan 12 2pm MST", 13), ("Jan 12 2pm PT", 14), ("Jan 12 10:00 AM PST / 1:00 PM EST", 10),
    ("2027-01-12 14:00 ET", 11), ("1/12 14:00 [Eastern]", 11),
])
def test_zones(text, hour):
    assert I.parse_when(text, GOT) == datetime(2027, 1, 12, hour)


def test_interview_time_in_an_unconvertible_zone_is_left_unset(cfg):
    e = add(cfg, "Your interview is on January 12 at 3pm UTC.", "a")
    assert e["when"] == "" and "time not set" in I.label(e, GOT)


@pytest.mark.parametrize("second", ["It is now scheduled for January 14 at 3:00 PM.",
                                    "Your interview on January 12 at 2pm has moved to January 14 at 3pm."])
def test_an_email_that_moves_the_interview(cfg, second):
    e = add(cfg, "Your interview is on January 12 at 2:00 PM.", "a")
    e["reminded"] = ["24h"]
    I.update(cfg, e)
    e = add(cfg, second, "b")
    assert (e["when"], e["reminded"]) == ("2027-01-14T15:00", [])
    assert "(moved from Tue Jan 12, 2pm)" in I.label(e, GOT)


def test_an_extended_assessment(cfg):
    add(cfg, "Your assessment is due by January 5.", "a", "Online Assessment")
    e = add(cfg, "We extended it: your assessment is due by January 9.", "b", "Online Assessment")
    assert e["deadline"] == "2027-01-09T23:59" and "(moved from Tue Jan 5, 11:59pm)" in I.label(e, GOT)


def test_another_time_with_no_word_of_a_change_is_only_shown(cfg):
    add(cfg, "Your interview is on January 12 at 2pm.", "a")
    e = add(cfg, "Your interview is on January 14 at 3pm.", "b")
    assert e["when"] == "2027-01-12T14:00"
    shown = I.label(e, GOT)
    assert "Tue Jan 12, 2pm" in shown and "(another email says Thu Jan 14, 3pm: check)" in shown
    e["when"] = "2027-01-15T09:00"  # set by hand: the note no longer applies
    assert "another email" not in I.label(e, GOT)


def test_the_same_email_again_keeps_a_time_set_by_hand(cfg):
    body = "Your interview has been rescheduled for January 12 at 2pm."
    e = add(cfg, body, "a")
    e["when"] = "2027-01-13T09:00"
    I.update(cfg, e)
    assert add(cfg, body, "a")["when"] == "2027-01-13T09:00"
    assert add(cfg, body, "")["when"] == "2027-01-13T09:00"


def test_an_entry_from_before_the_new_fields(cfg):
    I.save(cfg, [{"n": 1, "company": "Acme", "stage": "Technical Interview", "kind": "interview", "status": "upcoming",
                  "when": "2027-01-12T14:00", "deadline": "", "platform": "", "reminded": [], "msg_id": "a"}])
    assert "Tue Jan 12, 2pm" in I.label(I.load(cfg)[0], GOT)
    assert [k for k, _, _ in I.reminders(cfg, datetime(2027, 1, 11, 15))] == ["1:24h"]
    body = "Your interview is now scheduled for January 14 at 3pm."
    assert add(cfg, body, "a")["when"] == "2027-01-12T14:00"  # already read
    assert add(cfg, body, "b")["msg_ids"] == ["a", "b"]


@pytest.mark.parametrize("email,when,created", [
    ("Your interview is on December 20 at 2pm.", "2026-12-20T14:00", "2027-01-05T09:00:00"),  # read in January
    ("Your interview is today at 2pm.", "2027-01-12T14:00", "2027-01-12T09:00:00"),
])
def test_a_time_the_email_states_is_not_doubted(email, when, created):
    e = {"kind": "interview", "when": when, "deadline": "", "email": email, "created": created}
    assert I.doubt(e) == ""
    assert I.doubt({**e, "when": when.replace("T14:", "T16:")})  # a wrong time still is
