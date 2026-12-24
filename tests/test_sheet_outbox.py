"""A change waiting for the Google Sheet is given up only when the Sheet really refused it, and then it is written
down. A damaged line in the outbox stops nothing. The web app is a stub of httpx.post."""

from __future__ import annotations

import json
import time

import httpx
import pytest

from resume_tools import sheet as sheet_mod
from resume_tools.sheet import Sheet, SheetError
from resume_tools.store import Store, write_atomic

TIMED_OUT = "Exception: Service Spreadsheets timed out while accessing document with id abc."
QUOTA = "Exception: Service invoked too many times for one day: spreadsheets."
REFUSALS = [
    "No matching application found",
    "Status must be one of: Applied, Offer",
    "Several applications match Tokenly, so nothing was changed: Tokenly | SWE | id1; Tokenly | Data | id2",
    "unknown action token_upsert",
]
HALF = '{"action": "upsert", "row": {"Job ID": "h1", "Comp'
DAY = 24 * 3600


def upsert(company: str) -> dict:
    return {"action": "upsert", "row": {"Job ID": company.lower(), "Company": company}}


def lines(p) -> list:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


class Web:
    """The web app. `answers` maps an action or a company to its error text, an exception or a raw reply."""

    def __init__(self):
        self.answers: dict = {}
        self.got: list[dict] = []  # what arrived and was accepted
        self.asked: list[str] = []

    def post(self, url, json=None, **_):
        what = json.get("company") or json.get("row", {}).get("Company") or json["action"]
        self.asked.append(what)
        answer = self.answers.get(what)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        if answer:
            return httpx.Response(200, json={"ok": False, "error": answer})
        self.got.append({k: v for k, v in json.items() if k != "token"})
        return httpx.Response(200, json={"ok": True})


@pytest.fixture
def web(monkeypatch) -> Web:
    w = Web()
    monkeypatch.setattr(httpx, "post", w.post)
    return w


@pytest.fixture
def sheet(cfg, web) -> Sheet:
    store = Store(cfg)
    write_atomic(store.dir / "sheet.json",
                 json.dumps({"url": "https://script.google.com/macros/s/x/exec", "token": "t"}))
    return Sheet(store)


def set_count(sheet: Sheet, tries: int, age: float) -> None:
    """The first waiting change has had `tries` unknown errors, the first one `age` seconds ago."""
    first, *rest = lines(sheet.outbox_p)
    write_atomic(sheet.outbox_p, "".join(json.dumps(x) + "\n" for x in [
        {**first, "_tries": tries, "_since": time.time() - age}, *rest]))


# ------------------------------------------------------------------ errors that pass
@pytest.mark.parametrize("error", [TIMED_OUT, QUOTA])
def test_a_temporary_google_error_keeps_the_change_and_the_order(sheet, web, error):
    sheet.enqueue(upsert("Acme"))
    sheet.enqueue(upsert("Bolt"))
    web.answers["Acme"] = error
    sent, err = sheet.flush()
    assert sent == 0 and error in err and "2 change(s) kept locally" in err and "Sheet refused" not in err
    assert web.asked == ["Acme"]  # Bolt waits behind it
    assert [x["row"]["Company"] for x in sheet.pending()] == ["Acme", "Bolt"]
    assert not sheet.refused_p.exists()

    web.answers.clear()
    assert sheet.flush() == (2, "")
    assert web.got == [upsert("Acme"), upsert("Bolt")]  # once each, without the count
    assert sheet.flush() == (0, "") and len(web.got) == 2


def test_the_count_is_kept_from_sync_to_sync(sheet, web):
    sheet.enqueue(upsert("Acme"))
    web.answers["Acme"] = QUOTA
    before = time.time()
    sheet.flush()
    since = sheet.pending()[0]["_since"]
    assert before <= since <= time.time()
    sheet.flush()
    assert (sheet.pending()[0]["_tries"], sheet.pending()[0]["_since"]) == (2, since)


@pytest.mark.parametrize("tries,age", [(3, 30 * DAY), (50, 47 * 3600)])  # one half of the rule is not enough
def test_a_change_is_not_given_up_early(sheet, web, tries, age):
    sheet.enqueue(upsert("Acme"))
    set_count(sheet, tries, age)
    web.answers["Acme"] = QUOTA
    assert "1 change(s) kept locally" in sheet.flush()[1]
    assert sheet.pending()[0]["_tries"] == tries + 1
    assert not sheet.refused_p.exists()


def test_after_five_tries_and_two_days_the_next_change_gets_its_turn(sheet, web):
    sheet.enqueue(upsert("Acme"))
    sheet.enqueue(upsert("Bolt"))
    set_count(sheet, 4, 2 * DAY + 60)
    web.answers["Acme"] = TIMED_OUT
    sent, err = sheet.flush()
    assert sent == 1 and web.got == [upsert("Bolt")] and sheet.pending() == []
    assert err.startswith("Sheet refused") and "upsert Acme: " + TIMED_OUT in err and str(sheet.refused_p) in err
    [gone] = lines(sheet.refused_p)
    assert gone["content"] == upsert("Acme") and TIMED_OUT in gone["reason"] and gone["time"]


@pytest.mark.parametrize("answer", [
    httpx.ConnectError("offline"),
    httpx.ReadTimeout("slow"),
    httpx.Response(200, text="<html>Sign in</html>"),
    httpx.Response(200, json=["not", "an object"]),
    httpx.Response(200, json=None),
    "bad token",
])
def test_no_answer_from_the_script_is_never_counted(sheet, web, answer):
    sheet.enqueue(upsert("Acme"))
    set_count(sheet, 9, 30 * DAY)
    before = sheet.pending()
    web.answers["Acme"] = answer
    for _ in range(2):
        sent, err = sheet.flush()
        assert sent == 0 and "1 change(s) kept locally" in err
    assert sheet.pending() == before and not sheet.refused_p.exists()


@pytest.mark.parametrize("reply", [["a list"], "a string", 5, None])
def test_a_reply_that_is_not_an_object_is_unexpected(sheet, web, reply):
    web.answers["ping"] = httpx.Response(200, json=reply)
    with pytest.raises(SheetError, match="Unexpected reply") as e:
        sheet._call({"action": "ping"})
    assert e.value.retry and not e.value.unknown


# ------------------------------------------------------------------ real refusals
@pytest.mark.parametrize("error", REFUSALS)
def test_a_refusal_is_final_and_written_down(sheet, web, error):
    change = {"action": "update", "company": "Tokenly", "status": "Offer"}
    sheet.enqueue(change)
    sheet.enqueue(upsert("Bolt"))
    web.answers["Tokenly"] = error
    sent, err = sheet.flush()
    assert sent == 1 and err.startswith("Sheet refused") and f"update Tokenly: {error}" in err
    assert str(sheet.refused_p) in err and "kept locally" not in err
    assert sheet.pending() == []
    [gone] = lines(sheet.refused_p)
    assert (gone["content"], gone["reason"]) == (change, error) and gone["time"]


def test_a_refusal_and_a_kept_change_are_both_reported(sheet, web):
    for company in ("Acme", "Bolt", "Crux"):
        sheet.enqueue({"action": "update", "company": company})
    web.answers = {"Acme": REFUSALS[0], "Bolt": httpx.ConnectError("offline")}
    sent, err = sheet.flush()
    assert sent == 0 and err.startswith("Sheet refused") and "update Acme: " + REFUSALS[0] in err
    assert err.index("update Acme") < err.index("2 change(s) kept locally")
    assert [x["company"] for x in sheet.pending()] == ["Bolt", "Crux"]
    assert [x["content"]["company"] for x in lines(sheet.refused_p)] == ["Acme"]


def test_a_change_stays_in_the_outbox_when_it_cannot_be_written_down(sheet, web, monkeypatch):
    sheet.enqueue(upsert("Acme"))
    web.answers["Acme"] = REFUSALS[0]

    def full(*_):
        raise OSError("disk full")
    monkeypatch.setattr(sheet, "_refuse", full)
    with pytest.raises(OSError):
        sheet.flush()
    assert sheet.pending() == [upsert("Acme")]


# ------------------------------------------------------------------ the job list snapshot
def test_a_failing_job_list_does_not_hold_up_the_application_behind_it(sheet, web):
    sheet.push_queue([{"company": "Listed"}])
    sheet.enqueue(upsert("Acme"))
    web.answers["queue"] = TIMED_OUT
    sent, err = sheet.flush()
    assert sent == 1 and web.got == [upsert("Acme")] and sheet.pending() == []
    assert err.startswith("Sheet refused") and TIMED_OUT in err
    assert not sheet.refused_p.exists() and str(sheet.refused_p) not in err


def test_an_unreachable_sheet_still_keeps_the_job_list(sheet, web):
    sheet.push_queue([{"company": "Listed"}])
    web.answers["queue"] = httpx.ConnectError("offline")
    assert "1 change(s) kept locally" in sheet.flush()[1]
    assert [x["action"] for x in sheet.pending()] == ["queue"]


# ------------------------------------------------------------------ damaged files
@pytest.mark.parametrize("bad", [HALF, "[1, 2]", "null", "\x00\x00\x00"])
def test_an_unreadable_line_moves_out_and_the_rest_goes(sheet, web, bad):
    text = json.dumps(upsert("Acme")) + "\n" + bad + "\n" + json.dumps(upsert("Bolt")) + "\n"
    sheet.outbox_p.write_text(text, encoding="utf-8")
    assert sheet.pending() == [upsert("Acme"), upsert("Bolt")]
    assert sheet.outbox_p.read_text(encoding="utf-8") == text  # looking changes nothing

    assert sheet.flush() == (2, "")
    assert web.got == [upsert("Acme"), upsert("Bolt")]
    [gone] = lines(sheet.refused_p)
    assert gone["content"] == bad and "unreadable" in gone["reason"] and gone["time"]


def test_bytes_that_are_not_text_stop_nothing(sheet, web):
    sheet.outbox_p.write_bytes(b'{"company": "\xff\xfe"}\n' + json.dumps(upsert("Acme")).encode() + b"\n")
    assert sheet.flush() == (1, "") and web.got == [upsert("Acme")]
    assert len(lines(sheet.refused_p)) == 1


def test_a_change_added_after_a_half_written_line_is_whole(sheet, web):
    sheet.outbox_p.write_text(HALF, encoding="utf-8")  # no newline: the run died while writing it
    sheet.enqueue(upsert("Acme"))
    assert sheet.pending() == [upsert("Acme")]
    assert sheet.flush() == (1, "") and web.got == [upsert("Acme")]
    assert [x["content"] for x in lines(sheet.refused_p)] == [HALF]


def test_a_whole_change_that_only_misses_its_newline_is_sent(sheet, web):
    sheet.outbox_p.write_text(json.dumps(upsert("Acme")), encoding="utf-8")
    sheet.enqueue(upsert("Bolt"))
    assert sheet.flush() == (2, "") and web.got == [upsert("Acme"), upsert("Bolt")]


def test_a_half_written_line_in_the_batch_of_a_dead_run(sheet, web):
    sheet.sending_p.write_text(json.dumps(upsert("Acme")) + "\n" + HALF, encoding="utf-8")
    sheet.enqueue(upsert("Bolt"))
    assert sheet.pending() == [upsert("Acme"), upsert("Bolt")]
    assert sheet.flush() == (2, "")
    assert web.got == [upsert("Acme"), upsert("Bolt")]
    assert [x["content"] for x in lines(sheet.refused_p)] == [HALF]
    assert not sheet.sending_p.exists() and not sheet.outbox_p.exists()


def test_a_half_written_line_is_kept_when_the_next_change_starts_the_same(sheet, web):
    half = json.dumps(upsert("Acme"))[:12]
    sheet.sending_p.write_text(half, encoding="utf-8")
    sheet.enqueue(upsert("Acme"))
    assert sheet.flush() == (1, "")
    assert [x["content"] for x in lines(sheet.refused_p)] == [half]


def test_a_half_written_line_added_while_sending(sheet, monkeypatch):
    sheet.enqueue(upsert("Acme"))

    def post(url, json=None, **_):
        with open(sheet.outbox_p, "a", encoding="utf-8") as f:
            f.write(HALF)
        raise httpx.ConnectError("offline")
    monkeypatch.setattr(httpx, "post", post)
    assert "1 change(s) kept locally" in sheet.flush()[1]
    assert sheet.outbox_p.read_text(encoding="utf-8") == json.dumps(upsert("Acme")) + "\n"
    assert [x["content"] for x in lines(sheet.refused_p)] == [HALF]


def test_a_new_job_list_moves_unreadable_lines_out(sheet):
    sheet.enqueue(upsert("Acme"))
    with open(sheet.outbox_p, "a", encoding="utf-8") as f:
        f.write(HALF)
    sheet.push_queue([{"company": "Listed"}])
    assert [x["action"] for x in lines(sheet.outbox_p)] == ["upsert", "queue"]
    assert [x["content"] for x in lines(sheet.refused_p)] == [HALF]


def test_a_counted_change_put_back_by_a_run_that_died_is_not_doubled(sheet, web):
    sheet.enqueue(upsert("Acme"))
    web.answers["Acme"] = QUOTA
    sheet.flush()
    write_atomic(sheet.sending_p, sheet.outbox_p.read_text(encoding="utf-8"))  # it died before removing this one
    with open(sheet.outbox_p, "a", encoding="utf-8") as f:
        f.write(HALF)
    web.answers.clear()
    assert sheet.flush() == (1, "") and web.got == [upsert("Acme")]


@pytest.mark.parametrize("damaged", ['{"url": "https://script.goo', "[]", ""])
def test_a_damaged_connection_file_counts_as_not_connected(cfg, web, capsys, monkeypatch, damaged):
    monkeypatch.setattr(sheet_mod, "_warned", set())
    store = Store(cfg)
    conf = store.dir / "sheet.json"
    conf.write_text(damaged, encoding="utf-8")
    for _ in range(2):  # a command opens the Sheet more than once and says it once
        sheet = Sheet(store)
        assert not sheet.connected
    said = capsys.readouterr().err
    assert said.count(str(conf)) == 1 and len(said.splitlines()) == 1

    sheet.enqueue(upsert("Acme"))
    sheet.push_queue([])
    assert "not connected" in sheet.flush()[1] and len(sheet.pending()) == 2 and web.asked == []
    assert conf.read_text(encoding="utf-8") == damaged

    sheet.connect("https://script.google.com/macros/s/x/exec")
    assert Sheet(store).connected and sheet.flush() == (2, "")
