"""Reply drafts offer only times that are really free."""

from __future__ import annotations

from datetime import datetime

import pytest

from resume_tools import coach, interview, replies

MONDAY = datetime(2027, 2, 1, 9)
PLAIN = ["Wed Feb 3, 1pm-5pm PT", "Thu Feb 4, 1pm-5pm PT", "Fri Feb 5, 1pm-5pm PT"]


def book(cfg, when="2027-02-03T13:00", stage="Technical Interview", status="upcoming", kind="interview"):
    interview.save(cfg, [{"n": 1, "company": "Acme", "stage": stage, "kind": kind, "status": status,
                          "when": when, "deadline": when}])


def offered(cfg, availability=("Mon-Fri 13:00-17:00",), now=MONDAY):
    cfg.availability = list(availability)
    return replies.windows(cfg, now=now)


def test_free_calendar(cfg):
    assert offered(cfg) == PLAIN


@pytest.mark.parametrize("when", ["2027-02-03T13:00", "2027-02-03T13:00-08:00"])
def test_booked_interview_is_left_out(cfg, when):
    book(cfg, when)
    assert offered(cfg)[0] == "Wed Feb 3, 2:30pm-5pm PT"


def test_longest_free_piece_and_earliest_on_a_tie(cfg):
    book(cfg, "2027-02-03T13:30")
    assert offered(cfg, ["Wed 11-18"])[0] == "Wed Feb 3, 3pm-6pm PT"  # 11-1 and 3-6 are free
    assert offered(cfg, ["Wed 10-18"])[0] == "Wed Feb 3, 10am-1pm PT"  # 10-1 and 3-6: a tie


def test_short_piece_is_dropped(cfg):
    book(cfg, "2027-02-03T14:00")  # leaves 30 minutes before and 90 after
    assert offered(cfg, ["Wed 13:00-16:00"])[0] == "Wed Feb 10, 1pm-4pm PT"


def test_final_round_blocks_the_day(cfg):
    book(cfg, "2027-02-03T09:00", stage="Final Round")
    assert offered(cfg)[0] == "Thu Feb 4, 1pm-5pm PT"


@pytest.mark.parametrize("row", [{"status": "done"}, {"kind": "oa", "stage": "Online Assessment"}, {"when": ""}])
def test_other_rows_change_nothing(cfg, row):
    book(cfg, **row)
    assert offered(cfg) == PLAIN


@pytest.mark.parametrize("entry", [
    "Mon-Fri 1pm-5pm", "Monday-Friday 13:00-17:00", "Weekdays 13:00-17:00", "mon - fri 13-17", "Mon-Fri 1-5pm",
])
def test_accepted_forms(cfg, entry):
    assert offered(cfg, [entry]) == PLAIN


@pytest.mark.parametrize("entry, days, start, end", [
    ("Mon,Wed 13:00-17:00", {0, 2}, 13 * 60, 17 * 60),
    ("Sat-Mon 9-5pm", {5, 6, 0}, 9 * 60, 17 * 60),
    ("daily 1:30pm-5pm", set(range(7)), 13 * 60 + 30, 17 * 60),
    ("TUESDAY 11-12pm", {1}, 11 * 60, 12 * 60),
])
def test_parse(entry, days, start, end):
    assert replies.parse_availability([entry]) == ([(days, start, end)], [])


def test_comma_list_windows(cfg):
    assert offered(cfg, ["Mon,Wed 13:00-17:00"]) == [
        "Wed Feb 3, 1pm-5pm PT", "Mon Feb 8, 1pm-5pm PT", "Wed Feb 10, 1pm-5pm PT"]


@pytest.mark.parametrize("entry", [
    "Mno-Fri 13:00-17:00", "Mon-Fri 17:00-13:00", "Mon 13:00-24:00", "Mon 1pm-5", "Mon 5-5pm", "Mon 13pm-5pm",
    "13:00-17:00", "Mon-Fri",
])
def test_unreadable_entries_are_reported(cfg, entry):
    assert replies.parse_availability([entry]) == ([], [entry])
    assert offered(cfg, [entry]) == []


def test_string_and_empty_settings():
    weekdays = [({0, 1, 2, 3, 4}, 13 * 60, 17 * 60)]
    assert replies.parse_availability("Mon-Fri 13:00-17:00") == (weekdays, [])
    assert replies.parse_availability([]) == (weekdays, [])
    assert replies.parse_availability("") == (weekdays, [])


@pytest.mark.parametrize("now, first", [
    (datetime(2026, 12, 23, 9), "Mon Dec 28"),
    (datetime(2026, 12, 30, 9), "Mon Jan 4"),
    (datetime(2027, 7, 2, 9), "Mon Jul 5"),  # July 4 is a Sunday: skipped itself, the Monday is offered
    (datetime(2027, 11, 23, 9), "Fri Nov 26"),  # Thanksgiving is Nov 25
])
def test_holidays(cfg, now, first):
    assert offered(cfg, now=now)[0] == f"{first}, 1pm-5pm PT"


def test_july_4_is_skipped(cfg):
    assert "Sun Jul 4" not in " ".join(offered(cfg, ["daily 13-17"], now=datetime(2027, 7, 2, 9)))


def run_draft(cfg, monkeypatch, availability, reply="Hi, thanks."):
    tasks = []
    monkeypatch.setattr(coach, "run", lambda cfg, claude, task, env, model: tasks.append(task) or reply)
    cfg.availability = availability
    return replies.draft(cfg, "claude", {}, {"Company": "Acme"}), tasks[0]


def test_draft_offers_windows(cfg, monkeypatch):
    text, task = run_draft(cfg, monkeypatch, ["daily 13:00-17:00"])
    assert text == "Hi, thanks."
    assert "offer these windows (copy them exactly" in task and "1pm-5pm PT" in task
    assert "scheduling link" in task


def test_draft_with_nothing_readable(cfg, monkeypatch):
    text, task = run_draft(cfg, monkeypatch, ["Mno-Fri 13:00-17:00"])
    assert "offer these windows" not in task and "1pm" not in task
    assert "name no day or time" in task and "scheduling link" in task
    assert text == ('Hi, thanks.\n\n---\nNot part of the reply: could not read "Mno-Fri 13:00-17:00" in availability '
                    '(config.toml). Write it like "Mon-Fri 13:00-17:00".')


def test_no_note_when_no_reply_is_needed(cfg, monkeypatch):
    text, _ = run_draft(cfg, monkeypatch, ["nonsense"], reply="NO-REPLY-NEEDED")
    assert text == "NO-REPLY-NEEDED"
