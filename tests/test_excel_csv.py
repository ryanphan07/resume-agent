"""applied.csv, queue.csv and contacts.csv after Excel has saved them. Files are written as bytes; rows are invented."""

import codecs
from datetime import date, timedelta

import pytest

from resume_tools import contacts
from resume_tools.store import Store

RULE = "- limit: Acme | max: 1 | days: 60 | one at a time"
REACHED = ["LIMIT REACHED (1/1 in 60 days): one at a time"]
APPLIED_HEAD = "id,date_applied,company,role,url,date_posted,status"
CONTACTS_HEAD = "n,name,company,role,how,link,email,status,last_contact,notes"


def ago(days: int) -> date:
    return date.today() - timedelta(days=days)


def slash(d: date) -> str:
    return f"{d.month}/{d.day}/{d.year}"


def put(path, *lines: str, encoding: str = "utf-8", bom: bool = False) -> bytes:
    raw = (codecs.BOM_UTF8 if bom else b"") + "".join(line + "\r\n" for line in lines).encode(encoding)
    path.write_bytes(raw)
    return raw


def applied(cfg, when: str, company: str = "Acme", **how) -> Store:
    st = Store(cfg)
    put(st.applied_p, APPLIED_HEAD, f"a1,{when},{company},Engineer,https://example.com/1,,Applied", **how)
    return st


def contact(cfg, when: str, name: str = "Sam", **how) -> None:
    Store(cfg)
    put(contacts.path(cfg), CONTACTS_HEAD, f"1,{name},Acme,,,,,asked,{when},", **how)


# ---------------- the three ways Excel broke a list
def test_applied_slash_date_still_counts(cfg):
    d = ago(3)
    st = applied(cfg, slash(d))
    assert st.rule_blocks("Acme", RULE) == REACHED
    assert st.applied()[0]["date_applied"] == d.isoformat()


def test_contacts_slash_date_still_due(cfg):
    contact(cfg, slash(ago(10)))
    assert [(r["name"], r["age"]) for r in contacts.due(cfg)] == [("Sam", 10)]


def test_applied_with_invisible_mark(cfg):
    st = applied(cfg, ago(3).isoformat(), bom=True)
    assert st.is_applied("a1")


def test_contacts_with_invisible_mark(cfg):
    contact(cfg, ago(10).isoformat(), bom=True)
    assert contacts.load(cfg)[0]["n"] == "1"


def test_queue_with_invisible_mark(cfg):
    st = Store(cfg)
    put(st.queue_p, "id,score,company,role", "q1,5,Acme,Engineer", bom=True)
    assert st.queue()[0]["id"] == "q1"
    assert st.remove_from_queue("q1")["company"] == "Acme"


def test_applied_accented_name_in_windows_encoding(cfg):
    st = applied(cfg, ago(3).isoformat(), company="Société", encoding="cp1252")
    assert st.applied()[0]["company"] == "Société"


def test_contacts_accented_name_in_windows_encoding(cfg):
    contact(cfg, ago(10).isoformat(), name="Zoë", encoding="cp1252")
    assert contacts.load(cfg)[0]["name"] == "Zoë"


def test_byte_neither_encoding_has_is_replaced(cfg):
    st = Store(cfg)
    st.applied_p.write_bytes(codecs.BOM_UTF8 + b"id,company\r\na1,A\x81\r\n")
    assert st.applied() == [{"id": "a1", "company": "A�"}]


def test_missing_files_are_empty(cfg):
    st = Store(cfg)
    assert st.applied() == [] and st.queue() == [] and contacts.load(cfg) == []


# ---------------- which dates are converted
@pytest.mark.parametrize("written, read", [
    ("01/05/2026", "2026-01-05"), ("1/5/26", "2026-01-05"), ("12/20/2026 14:30", "2026-12-20"),
    ("12/20/2026 2:30:00 PM", "2026-12-20"), ("13/45/2026", "13/45/2026"), ("2/30/2026", "2/30/2026"),
    ("12/20/2026 or so", "12/20/2026 or so"), ("20-Dec-26", "20-Dec-26"), ("12/20/202", "12/20/202"),
    ("2026-12-20T09:00:00", "2026-12-20T09:00:00"), ("", ""),
])
def test_dates_read(cfg, written, read):
    assert applied(cfg, written).applied()[0]["date_applied"] == read


def test_every_date_column(cfg):
    st = Store(cfg)
    put(st.queue_p, "id,date_posted,date_added,last_contact,role", "q1,1/2/2026,1/3/2026,1/4/2026,1/5/2026")
    assert st.queue() == [{"id": "q1", "date_posted": "2026-01-02", "date_added": "2026-01-03",
                           "last_contact": "2026-01-04", "role": "1/5/2026"}]


# ---------------- the limit
@pytest.mark.parametrize("when", [ago(3).isoformat(), slash(ago(3)), "13/45/2026", "20-Dec-26", "last week"])
def test_limit_reached(cfg, when):
    assert applied(cfg, when).rule_blocks("Acme", RULE) == REACHED


@pytest.mark.parametrize("when", [slash(ago(200)), ago(200).isoformat(), ""])
def test_limit_not_reached(cfg, when):
    assert applied(cfg, when).rule_blocks("Acme", RULE) == []


# ---------------- reading and saving
NOTES = "met on 1/2/2026,\r\nfollow up 3/4/2026"


def test_notes_are_unchanged(cfg):
    Store(cfg)
    put(contacts.path(cfg), CONTACTS_HEAD, f'1,Sam,Acme,,,,,asked,1/2/2026,"{NOTES}"')
    assert contacts.load(cfg)[0]["notes"] == NOTES


def test_reading_writes_nothing_and_a_save_is_clean(cfg):
    st = applied(cfg, "3/4/2026", company="Société", encoding="cp1252")
    put(st.queue_p, "id,score,company,date_added", "q1,5,Société,3/4/2026", bom=True)
    put(contacts.path(cfg), CONTACTS_HEAD, f'1,Zoë,Acme,,,,,asked,3/4/2026,"{NOTES}"', encoding="cp1252")
    paths = (st.applied_p, st.queue_p, contacts.path(cfg))
    before = [p.read_bytes() for p in paths]
    st.applied(), st.queue(), st.rule_blocks("Société", RULE), contacts.load(cfg), contacts.due(cfg)
    assert [p.read_bytes() for p in paths] == before

    st.replace_applied(st.applied())
    st.save_queue(st.queue())
    contacts.save(cfg, contacts.load(cfg))
    for p in paths:
        raw = p.read_bytes()
        assert not raw.startswith(codecs.BOM_UTF8)
        text = raw.decode("utf-8")
        assert "2026-03-04" in text
        assert "3/4/2026" not in text.replace("follow up 3/4/2026", "")
    assert contacts.load(cfg)[0]["notes"] == NOTES


def test_a_normal_file_reads_as_before(cfg):
    st = Store(cfg)
    st.add_applied({"id": "a1", "date_applied": "2026-03-04", "company": "Société", "role": 'Engineer, "Core"'})
    row = st.applied()[0]
    assert (row["date_applied"], row["company"], row["role"], row["location"]) == \
        ("2026-03-04", "Société", 'Engineer, "Core"', "")
