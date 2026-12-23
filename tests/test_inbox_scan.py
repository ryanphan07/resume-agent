"""v9.34: the Sheet's inbox check reads every email once, oldest first, and goes on where it stopped. The whole
tracker.gs runs in node with fakes for Google's services; every company and email here is made up."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

TRACKER = Path(__file__).parent.parent / "google" / "tracker.gs"

# world is what Gmail, the Sheet and the script properties hold. It stays the same between the checks of one test.
FAKES = r"""
const world = {
  props: {SCHEDULE: 'hourly'}, mails: [], fail: {}, listFail: null, onRead: null, lockFree: true,
  apps: [{'Job ID': 'j1', 'Company': 'Examplecorp', 'Status': 'Applied'}],
  read: [], updates: [], review: [], replies: [], logs: [], locks: [], alerts: 0,
};
const now = () => Math.floor(Date.now() / 1000);
const DAY = 86400;
// An email that arrived secondsAgo. The default one is about no application.
const mail = (id, secondsAgo, subject) =>
  world.mails.push({id: id, at: now() - secondsAgo, subject: subject || 'Weekly newsletter'});
const scan = days => scanInbox_(ss, days);
const cursor = () => Number(world.props.INBOX_LAST || 0);
const doneIds = () => JSON.parse(world.props.INBOX_DONE || '[]');

const ss = {getSpreadsheetTimeZone: () => 'UTC'};
globalThis.SpreadsheetApp = {getActiveSpreadsheet: () => ss};
globalThis.Logger = {log: line => world.logs.push(String(line))};
globalThis.Session = {getEffectiveUser: () => ({getEmail: () => 'someone@example.com'})};
globalThis.Utilities = {sleep: () => {}, formatDate: date => date.toISOString().slice(0, 10)};
globalThis.PropertiesService = {getScriptProperties: () => ({
  getProperty: key => key in world.props ? world.props[key] : null,
  setProperty: (key, value) => { world.props[key] = String(value); },
})};
globalThis.LockService = {getScriptLock: () => ({
  tryLock: () => { world.locks.push('try'); return world.lockFree; },
  releaseLock: () => { world.locks.push('release'); },
})};
globalThis.Gmail = {Users: {Messages: {
  // Newest first, in pages of at most 100, like the real list.
  list: (user, o) => {
    if (world.listFail && o.pageToken) throw new Error(world.listFail);
    const after = Number(/after:(\d+)/.exec(o.q)[1]), from = Number(o.pageToken || 0);
    const size = Math.min(o.maxResults, 100);
    const found = world.mails.filter(m => m.at >= after).sort((x, y) => y.at - x.at);
    return {messages: found.slice(from, from + size).map(m => ({id: m.id})),
            nextPageToken: from + size < found.length ? String(from + size) : undefined};
  },
  get: (user, id) => {
    if (world.fail[id]) throw new Error(world.fail[id]);
    const m = world.mails.find(x => x.id === id);
    world.read.push(id);
    if (world.onRead) world.onRead(id);
    return {id: id, internalDate: String(m.at * 1000), snippet: m.subject,
            payload: {headers: [{name: 'Subject', value: m.subject}, {name: 'From', value: 'jobs@example.com'}]}};
  },
}}};
ensureSetup_ = () => {};
listApps_ = () => world.apps.map(a => Object.assign({}, a));
update_ = (sheet, req) => {
  world.updates.push(req);
  world.apps.find(a => a['Job ID'] === req.id)['Status'] = req.status;
  return {row: 2};
};
reviewRows_ = () => world.review.map(r => ({'Message ID': r[0]}));
addReview_ = (sheet, row) => { world.review.push(row); };
needsReply_ = (sheet, id) => { world.replies.push(id); };
scanAlerts_ = () => { world.alerts++; };
"""

ASSESSMENT = "Examplecorp online assessment"
REJECTION = "Examplecorp: unfortunately we will not be moving forward"


def run_js(scenario: str):
    """What the scenario returns, run after the whole tracker.gs and the fakes."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    source = (TRACKER.read_text(encoding="utf-8") + FAKES
              + f"\nconsole.log(JSON.stringify((() => {{\n{scenario}\n}})()));\n")
    out = subprocess.run([node, "-"], input=source, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


# ------------------------------------------------------------------ the cursor
@pytest.mark.parametrize("old,window_start,reached,expected", [
    (1000, 1000, 5000, 4940),   # the hourly check
    (1000, 500, 5000, 4940),    # a look back that covers the old value
    (1000, 1001, 5000, 1000),   # a look back that leaves a gap after it
    (0, 9000, 9500, 9440),      # the first check ever
    (1000, 1000, 1030, 1000),   # never backwards
    (1000, 1000, 0, 1000),      # nothing handled
])
def test_the_cursor_rule(old, window_start, reached, expected):
    assert run_js(f"return nextCursor_({old}, {window_start}, {reached});") == expected


# ------------------------------------------------------------------ a backlog
def test_a_backlog_is_read_in_three_checks_each_email_once_oldest_first():
    got = run_js("""
      for (let i = 0; i < 400; i++) mail('m' + i, (401 - i) * 30);
      const scans = [scan(), scan(), scan()];
      return {scans: scans, read: world.read, fourth: scan().scanned, done: doneIds().length};
    """)
    assert [s["scanned"] for s in got["scans"]] == [150, 150, 100]
    assert [bool(s["stopped"]) for s in got["scans"]] == [True, True, False]
    assert got["read"] == [f"m{i}" for i in range(400)]
    assert got["fourth"] == 0 and got["done"] == 400


def test_a_quota_error_keeps_the_progress():
    got = run_js("""
      for (let i = 0; i < 60; i++) mail('m' + i, (61 - i) * 600);
      world.fail.m40 = 'Quota exceeded for quota metric';
      const first = scan(), at = cursor(), m39 = world.mails[39].at;
      world.fail = {};
      const second = scan();
      return {first: first, moved: at === m39 - 60, second: second, read: world.read, review: world.review};
    """)
    assert got["first"]["scanned"] == 40 and "Quota" in got["first"]["stopped"]
    assert got["moved"]
    assert got["second"]["scanned"] == 20 and got["second"]["stopped"] == ""
    assert got["read"] == [f"m{i}" for i in range(60)] and got["review"] == []


def test_a_check_google_cuts_off_keeps_what_it_saved():
    got = run_js("""
      for (let i = 0; i < 80; i++) mail('m' + i, (81 - i) * 600);
      Utilities.sleep = () => { if (world.read.length === 61) throw new Error('cut off'); };
      let died = '';
      try { scan(); } catch (e) { died = e.message; }
      Utilities.sleep = () => {};
      const saved = doneIds().length;
      world.read = [];
      return {died: died, saved: saved, scanned: scan().scanned, first: world.read[0]};
    """)
    assert got == {"died": "cut off", "saved": 50, "scanned": 30, "first": "m50"}


def test_a_list_that_breaks_off_reads_nothing_and_moves_nothing():
    got = run_js("""
      for (let i = 0; i < 150; i++) mail('m' + i, (151 - i) * 60);
      world.listFail = 'Rate Limit Exceeded';
      const first = scan(), at = cursor();
      world.listFail = null;
      return {stopped: first.stopped, read: first.scanned, at: at, next: scan().scanned, first: world.read[0]};
    """)
    assert "Rate Limit" in got["stopped"] and got["read"] == 0 and got["at"] == 0
    assert got["next"] == 150 and got["first"] == "m0"


def test_an_email_that_arrives_during_a_check_is_read_by_the_next_one():
    got = run_js("""
      mail('early', 3600);
      world.onRead = id => { if (id === 'early') mail('late', 0); };
      scan();
      const between = world.read.slice();
      scan();
      return {between: between, read: world.read};
    """)
    assert got == {"between": ["early"], "read": ["early", "late"]}


@pytest.mark.parametrize("value", ["not json [", '{"a": 1}', "null", ""])
def test_a_damaged_list_of_handled_emails_counts_as_empty(value):
    got = run_js(f"world.props.INBOX_DONE = {json.dumps(value)}; mail('m1', 60); scan(); return doneIds();")
    assert got == ["m1"]


def test_the_list_of_handled_emails_stays_small_enough_for_one_property():
    got = run_js("""
      world.props.INBOX_DONE = JSON.stringify(Array.from({length: 400}, (_, i) => String(1e15 + i)));
      mail('newest', 60);
      scan();
      return {n: doneIds().length, last: doneIds()[399], bytes: world.props.INBOX_DONE.length};
    """)
    assert got["n"] == 400 and got["last"] == "newest" and got["bytes"] < 9000


# ------------------------------------------------------------------ statuses
def test_an_older_assessment_does_not_undo_a_newer_rejection():
    got = run_js(f"""
      mail('old', 7200, {json.dumps(ASSESSMENT)});
      mail('new', 3600, {json.dumps(REJECTION)});
      return {{updated: scan().updated, status: world.apps[0]['Status']}};
    """)
    assert got["status"] == "Rejected"
    assert got["updated"] == ["Examplecorp: Applied -> Online Assessment", "Examplecorp: Online Assessment -> Rejected"]


def test_reading_a_rejection_again_adds_no_second_note():
    got = run_js(f"""
      mail('m1', 3600, {json.dumps(REJECTION)});
      scan();
      scan(14);
      return {{read: world.read, notes: world.updates.map(u => u.note), review: world.review}};
    """)
    assert got["read"] == ["m1", "m1"]
    assert len(got["notes"]) == 1 and got["review"] == []


# ------------------------------------------------------------------ looking back N days
def test_a_short_look_back_leaves_an_older_cursor_alone():
    got = run_js("""
      const old = now() - 30 * DAY;
      world.props.INBOX_LAST = String(old);
      mail('older', 20 * DAY);
      mail('recent', DAY);
      scan(2);
      const kept = cursor() === old;
      scan();
      return {kept: kept, read: world.read, moved: cursor() > now() - 120};
    """)
    assert got == {"kept": True, "read": ["recent", "older"], "moved": True}


@pytest.mark.parametrize("last", ["", "String(now() - DAY)"])
def test_a_look_back_that_leaves_no_gap_moves_the_cursor(last):
    got = run_js(f"""
      {f"world.props.INBOX_LAST = {last};" if last else ""}
      mail('m1', 3 * DAY);
      scan(14);
      return {{read: world.read, moved: cursor() > now() - 120}};
    """)
    assert got == {"read": ["m1"], "moved": True}


# ------------------------------------------------------------------ emails that can't be read
def test_an_unreadable_email_goes_to_review_and_a_deleted_one_does_not():
    got = run_js("""
      mail('bad', 300);
      mail('gone', 200);
      mail('fine', 100);
      world.fail = {bad: 'API call failed with error: Backend Error',
                    gone: 'API call failed with error: Requested entity was not found.'};
      const first = scan();
      scan();
      return {scanned: first.scanned, count: first.review, review: world.review, read: world.read};
    """)
    assert [(r[0], r[3]) for r in got["review"]] == [("bad", "(this email could not be read)")]
    assert got["scanned"] == 1 and got["count"] == 1 and got["read"] == ["fine"]


# ------------------------------------------------------------------ one check at a time
def test_a_taken_lock_leaves_the_inbox_to_the_next_hour():
    got = run_js("""
      mail('m1', 60);
      world.lockFree = false;
      scanInboxDaily();
      const blocked = {read: world.read.slice(), locks: world.locks.slice(), logs: world.logs.length, alerts: world.alerts};
      world.lockFree = true;
      scanInboxDaily();
      return {blocked: blocked, read: world.read, locks: world.locks.slice(1)};
    """)
    assert got["blocked"] == {"read": [], "locks": ["try"], "logs": 1, "alerts": 1}
    assert got["read"] == ["m1"] and got["locks"] == ["try", "release"]


def test_the_lock_is_released_when_the_check_fails():
    got = run_js("""
      listApps_ = () => { throw new Error('no such tab'); };
      let error = '';
      try { scanInboxDaily(); } catch (e) { error = e.message; }
      return {error: error, locks: world.locks};
    """)
    assert got == {"error": "no such tab", "locks": ["try", "release"]}
