"""v9.20: a letter names the right company, a made-up tool or number doesn't pass the answer check, and a status
change reaches one application. The Sheet script's rules are run with node when it is installed."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from resume_tools import checks, cli as agent, writer
from resume_tools.sheet import Sheet, SheetError
from resume_tools.store import Store, try_locked

from conftest import edit, source_report
from test_autofill_plan import make_job, stub_claude

TEMPLATE = "Dear <<COMPANY>> team,\n<<BODY>>\n"
TRACKER = Path(__file__).parent.parent / "google" / "tracker.gs"


# ------------------------------------------------------------------ cover letters name their own company
def never_named(letter: str, company: str, posting: str = "") -> bool:
    return any("never names" in p for p in checks.company_problems(letter, company, posting))


@pytest.mark.parametrize("letter,company", [
    ("Citadel is where the work is.", "The Trade Desk"),
    ("I like the metadata you keep.", "Meta"),
    ("A meta-analysis was my favorite project.", "Meta"),
    ("I want to work in trade and at a desk.", "The Trade Desk"),
    ("I want to join Acme.", "Acme Labs"),
])
def test_part_of_a_name_does_not_name_the_company(letter, company):
    assert never_named(letter, company, posting=f"{company} is hiring.")


def test_a_legal_ending_drops_only_when_the_posting_drops_it():
    assert never_named("I want to join Acme.", "Acme Labs", posting="Acme Labs is hiring.")
    assert not never_named("I want to join Acme.", "Acme Labs", posting="Acme Labs is hiring. At Acme we ship.")
    assert not never_named("I want to join Acme.", "Acme, Inc.", posting="Acme is hiring.")
    assert not never_named("I want to join Acme Labs.", "Acme Labs")
    assert not never_named("I admire the Trade Desk.", "The Trade Desk")
    assert not never_named("Trade Desk's auctions interest me.", "The Trade Desk", posting="At Trade Desk we bid.")


def test_another_listed_company_in_the_letter_is_an_error(tmp_path):
    def errors(letter: str, posting: str = "", truth: str = "", others=("Citadel", "The Trade Desk", "Block")):
        rep = checks.check_cover(letter, "The Trade Desk", TEMPLATE, truth, [], tmp_path, "cl",
                                 latex_cmd="no-such-latex", posting=posting, others=others)
        return [e for e in rep.errors if "names" in e]

    mixed = "I want to join The Trade Desk, as Citadel is where the work is."
    assert len(errors(mixed)) == 1 and "another company, Citadel" in errors(mixed)[0]
    assert "never names The Trade Desk" in errors("Citadel is where the work is.")[0]
    assert errors(mixed, posting="Our founders came from Citadel.") == []
    assert errors(mixed, truth="Interned at Citadel.") == []
    assert errors("The Trade Desk would not block me out.") == []  # the word, not the company


def test_the_writer_holds_letters_to_the_same_rule(cfg, monkeypatch):
    Store(cfg).add_applied({"id": "z9", "company": "Citadel"})
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    stub_claude(monkeypatch, "=== COVER LETTER ===\nExamplecorp and Citadel build tools I would like to help build.\n")
    r = writer.write(cfg, "claude", job, [], True, {}, log=lambda *_: None)
    assert any("another company, Citadel" in p for p in r["problems"])


def test_flow_cover_gets_the_posting_and_the_listed_companies(cfg, monkeypatch):
    Store(cfg).add_applied({"id": "z9", "company": "Citadel"})
    job = make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    (job.folder / "posting.md").write_text("Examplecorp is hiring.", encoding="utf-8")
    seen = {}

    def fake(*args):
        seen["posting"], seen["others"] = args[9], args[10]
        return checks.Report(errors=["stop here"])

    monkeypatch.setattr(agent.checks, "check_cover", fake)
    agent.publish_cover(cfg, job, "Body")
    assert seen["posting"] == "Examplecorp is hiring." and "Citadel" in seen["others"]


# ------------------------------------------------------------------ answers: nothing made up about Ryan
POSTING = "Examplecorp: 750 engineers run Kubernetes, Terraform and Rust. Founded in 2012."


def problems(text: str, corpus: str) -> str:
    return "; ".join(writer.check_answer(text, corpus, [], posting=POSTING))


def test_the_postings_tools_and_numbers_are_not_ryans(corpus):
    got = problems("I ran Kubernetes and Terraform clusters in Rust for 750 engineers.", corpus)
    assert "750" in got and "kubernetes" in got and "terraform" in got and "rust" in got
    assert "750" in problems("Our service had 750 users.", corpus)


def test_the_company_can_still_be_described_from_the_posting(corpus):
    assert problems("Your team runs Kubernetes.", corpus) == ""
    assert problems("Your 750 engineers rely on Rust. I would like to learn from them.", corpus) == ""
    assert problems("Examplecorp started in 2012.", corpus) == ""
    assert problems("I like Kubernetes.", corpus + " Kubernetes") == ""


@pytest.mark.parametrize("text", ["Your team runs Scala.", "The company serves 9000 clients."])
def test_what_neither_the_posting_nor_the_bank_has_is_an_error(corpus, text):
    assert problems(text, corpus)


def test_a_year_must_come_from_somewhere(corpus):
    assert "2019" in problems("I started programming in 2019.", corpus)
    assert problems("I interned in 2026.", corpus) == ""


# ------------------------------------------------------------------ skills match as whole words
def test_short_skills_no_longer_pass_inside_other_words(base_tex, corpus):
    tex = edit(base_tex, "Python, Go,", "Python, Go, R, Java,")
    errs = " ".join(source_report(tex, base_tex, corpus).errors)
    assert "Skills not found" in errs and "'R'" in errs and "'Java'" in errs


@pytest.mark.parametrize("skill", ["C++", "C#", "CI/CD", "Node.js", "GitHub Actions", "R", ".NET"])
def test_skills_with_symbols_and_spaces_still_pass(skill):
    text = checks.skill_text(r"Languages: C++, C\#, R. Tools: Node.js, GitHub Actions CI/CD, .NET.")
    assert checks.has_term(checks.norm(skill).strip(), text)


@pytest.mark.parametrize("skill,bank", [("Java", "JavaScript"), ("C", "C++ and C#"), ("JS", "Node.js"),
                                        ("R", "R-squared, R&D"), ("Git", "GitHub")])
def test_a_longer_word_is_not_the_skill(skill, bank):
    assert not checks.has_term(checks.norm(skill).strip(), checks.skill_text(bank))


def test_latex_column_letters_are_not_skills():
    preamble = "\\documentclass{article}\n\\newcommand{\\row}{\\begin{tabular}{l r}}\n\\begin{document}\nPython"
    assert not checks.has_term("r", checks.skill_text(preamble))


# ------------------------------------------------------------------ titles, employers and dates
@pytest.mark.parametrize("old,new", [
    ("{Data Platform Intern}", "{Senior Data Engineer}"),
    ("May 2026 -- Aug 2026", "Jan 2025 -- Aug 2026"),
    ("{Example University}", "{Stanford University}"),
    ("{B.A. in Computer Science}", "{M.S. in Computer Science}"),
    ("{Example Startup}", "{Google}"),
])
def test_a_changed_title_employer_or_date_is_an_error(base_tex, corpus, old, new):
    errs = [e for e in source_report(edit(base_tex, old, new), base_tex, corpus).errors if "differ from the base" in e]
    assert len(errs) == 1
    assert new.strip("{}").replace("--", "-").replace(" - ", "-") in errs[0]  # what this resume says
    assert old.strip("{}").replace(" -- ", "-") in errs[0]  # and what the base says


def test_base_headings_pass_however_the_dashes_are_spaced(base_tex, corpus):
    for tex in (base_tex, edit(base_tex, "May 2026 -- Aug 2026", "May 2026--Aug 2026")):
        assert not [e for e in source_report(tex, base_tex, corpus).errors if "heading" in e or "differ from" in e]


def test_a_heading_that_cannot_be_read_is_reported(base_tex):
    broken = "\\section{Experience}\n\\resumeSubheading{Intern}{2026}\n"
    assert "Couldn't read" in checks.heading_problems(broken, base_tex)[0]


# ------------------------------------------------------------------ a status change reaches one application
def apply_to(cfg, *companies) -> None:
    for i, c in enumerate(companies):
        Store(cfg).add_applied({"id": f"id{i}", "company": c, "role": f"Role {i}", "status": "Applied",
                                "date_applied": "2026-12-01", "url": f"https://example.com/{i}"})


def statuses(cfg) -> list[str]:
    return [r["status"] for r in Store(cfg).applied()]


def queued(cfg) -> list[tuple[str, str]]:
    return [(x["company"], x["id"]) for x in Sheet(Store(cfg)).pending() if x["action"] == "update"]


@pytest.mark.parametrize("command", [["sheet", "update", "Block", "--status", "Rejected"], ["track", "Block", "rejected"]])
def test_block_leaves_blockchain_com_alone(cfg, command):
    apply_to(cfg, "Blockchain.com", "Block")
    agent.main(command)
    assert queued(cfg) == [("Block", "id1")]
    if command[0] == "sheet":
        assert statuses(cfg) == ["Applied", "Rejected"]


def test_tracking_a_longer_name_does_not_touch_the_shorter_one(cfg):
    apply_to(cfg, "Block")
    with pytest.raises(SystemExit) as e:
        agent.main(["track", "Blockchain.com", "rejected"])
    assert "Which company" in str(e.value.code) and queued(cfg) == []


@pytest.mark.parametrize("command", [["sheet", "update", "Stripe", "--status", "Rejected"], ["track", "Stripe", "rejected"]])
def test_several_matches_are_listed_and_nothing_changes(cfg, command):
    apply_to(cfg, "Stripe", "Stripe, Inc.")
    with pytest.raises(SystemExit) as e:
        agent.main(command)
    said = str(e.value.code)
    assert "id0" in said and "id1" in said and "Role 1" in said and "nothing was changed" in said
    assert queued(cfg) == [] and statuses(cfg) == ["Applied", "Applied"]

    agent.main(["sheet", "update", "id1", "--status", "Rejected"])
    assert statuses(cfg) == ["Applied", "Rejected"] and queued(cfg) == [("Stripe, Inc.", "id1")]


def connected_sheet(cfg, monkeypatch, rows=(), refuse: str = "") -> list[dict]:
    (Store(cfg).dir / "sheet.json").write_text(json.dumps({"url": "https://example.invalid", "token": "t"}))
    calls: list[dict] = []

    def call(self, payload, timeout=30):
        calls.append(payload)
        if payload["action"] == "update" and refuse:
            raise SheetError(refuse, retry=False)
        row = {"Message ID": "m1", "Guessed Company": "Stripe", "Subject": "Your application"}
        return {"ok": True, "rows": [row] if payload["action"] == "inbox_list" else list(rows)}

    monkeypatch.setattr(Sheet, "_call", call)
    return calls


@pytest.mark.parametrize("companies,refuse", [(("Stripe", "Stripe"), ""),
                                              (("Stripe",), "Several applications match Stripe")])
def test_an_email_stays_in_review_when_nothing_was_changed(cfg, monkeypatch, companies, refuse):
    apply_to(cfg, *companies)
    calls = connected_sheet(cfg, monkeypatch, refuse=refuse)
    with pytest.raises(SystemExit) as e:
        agent.main(["inbox", "--resolve", "1", "Rejected"])
    assert "Several applications match" in str(e.value.code)
    assert "inbox_done" not in [c["action"] for c in calls]


def test_resolving_one_match_sends_its_id(cfg, monkeypatch):
    apply_to(cfg, "Stripe")
    calls = connected_sheet(cfg, monkeypatch)
    agent.main(["inbox", "--resolve", "1", "Rejected"])
    assert [(c["company"], c["id"]) for c in calls if c["action"] == "update"] == [("Stripe", "id0")]
    assert calls[-1]["action"] == "inbox_done"


def test_resolving_while_another_run_sends_keeps_the_email(cfg, monkeypatch):
    apply_to(cfg, "Stripe")
    calls = connected_sheet(cfg, monkeypatch)
    with try_locked(Sheet(Store(cfg)).sender_p), pytest.raises(SystemExit) as e:
        agent.main(["inbox", "--resolve", "1", "Rejected"])
    assert "The email stays in the list" in str(e.value.code)
    assert "inbox_done" not in [c["action"] for c in calls]
    assert [x["action"] for x in Sheet(Store(cfg)).pending()] == ["update"]


# ------------------------------------------------------------------ done records the job Ryan means
def test_done_for_another_company_records_nothing(cfg, capsys):
    make_job(cfg, "a1", "https://boards.greenhouse.io/examplecorp/jobs/1111111")
    with pytest.raises(SystemExit) as e:
        agent.main(["done", "--company", "Handmade", "--role", "SWE"])
    said = str(e.value.code)
    assert "Nothing recorded" in said and "Examplecorp" in said
    assert "resume_tools park" in said and 'done --company "Handmade" --role "SWE"' in said
    assert Store(cfg).applied() == [] and Store(cfg).current().company == "Examplecorp"

    agent.main(["done", "--company", "Examplecorp Inc."])
    assert [r["company"] for r in Store(cfg).applied()] == ["Examplecorp"]


# ------------------------------------------------------------------ google/tracker.gs
def run_js(expression: str, names: list[str], setup: str = ""):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    source = TRACKER.read_text(encoding="utf-8")
    parts = [setup]
    for name in names:
        m = (re.search(rf"^function {name}\(.*?^}}$", source, re.M | re.S)
             or re.search(rf"^function {name}\([^\n]*}}$", source, re.M)
             or re.search(rf"^const {name} = \[.*?^\];$", source, re.M | re.S)
             or re.search(rf"^const {name} = [^\n]*;$", source, re.M))
        assert m, f"tracker.gs no longer has {name}"
        parts.append(m.group(0))
    parts.append(f"console.log(JSON.stringify({expression}));")
    out = subprocess.run([node, "-"], input="\n".join(parts), capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.parametrize("mail,status,action", [
    ("Thank you for applying. If you are not selected for this position, keep an eye on our jobs page",
     "Rejected", "review"),
    ("Thank you for applying. We have received it.", "", "ignore"),
    ("Unfortunately we will not be moving forward.", "Rejected", "apply"),
    ("We are pleased to offer you the role.", "Offer", "apply"),
    ("We are unable to extend you an offer", "", "review"),
    ("We are not able to extend an offer at this time.", "", "review"),
    ("We cannot send an offer letter.", "", "review"),
    ("We won\u2019t be extending you an offer.", "", "review"),
    ("Unfortunately we can't extend you an offer.", "Rejected", "apply"),
    ("I cannot wait. We are pleased to offer you the role!", "Offer", "apply"),
])
def test_inbox_classification(mail, status, action):
    got = run_js(f"classify_({json.dumps(mail.lower())})", ["RULES", "CONFIRM", "NO_OFFER", "DEFINITE", "UNSURE",
                                                  "said_", "offered_", "classify_"])
    assert got == {"status": status, "action": action}


def sheet_update(rows: list[list[str]], req: dict) -> dict:
    """update_ against a fake Applications tab; rows are [job id, company, role, status]."""
    fake = f"""
const grid = {json.dumps(rows)}.map(([id, company, role, status]) => HEADERS.map(h =>
  ({{'Job ID': id, 'Company': company, 'Role': role, 'Status': status}})[h] || ''));
const sheet = {{
  getLastRow: () => grid.length + 1,
  getRange: (r, c, nr = 1, nc = 1) => ({{
    getValues: () => grid.slice(r - 2, r - 2 + nr).map(row => row.slice(c - 1, c - 1 + nc)),
    getValue: () => grid[r - 2][c - 1],
    setValue: v => {{ grid[r - 2][c - 1] = v; }},
    clearContent: () => {{ grid[r - 2][c - 1] = ''; }},
  }}),
}};
const ss = {{getSheetByName: () => sheet, getSpreadsheetTimeZone: () => 'UTC'}};
"""
    names = ["findRow_", "key_", "sameName_", "update_", "today_"]
    head = run_setup(["APPS", "HEADERS", "COL", "STATUSES"])
    return run_js(f"{{result: update_(ss, {json.dumps(req)}), statuses: grid.map(r => r[COL['Status'] - 1])}}",
                  names, head + fake)


def run_setup(names: list[str]) -> str:
    source = TRACKER.read_text(encoding="utf-8")
    return "\n".join(re.search(rf"^const {n} = .*?;$", source, re.M | re.S).group(0) for n in names)


def test_sheet_update_matches_whole_names():
    rows = [["1", "Block", "SWE", "Applied"], ["2", "Blockchain.com", "SWE", "Applied"]]
    got = sheet_update(rows, {"company": "Block", "id": "", "status": "Rejected"})
    assert got["statuses"] == ["Rejected", "Applied"]
    got = sheet_update(rows[1:], {"company": "Block", "status": "Rejected"})
    assert got["result"]["ok"] is False and got["statuses"] == ["Applied"]


def test_sheet_update_lists_several_matches_and_changes_nothing():
    rows = [["1", "Stripe", "Backend", "Applied"], ["2", "Stripe, Inc.", "Data", "Applied"]]
    got = sheet_update(rows, {"company": "Stripe", "status": "Rejected"})
    assert got["result"]["ok"] is False and got["statuses"] == ["Applied", "Applied"]
    assert "Backend | 1" in got["result"]["error"] and "Data | 2" in got["result"]["error"]
    assert sheet_update(rows, {"company": "Stripe", "id": "2", "status": "Rejected"})["statuses"] == ["Applied", "Rejected"]


def test_an_unknown_id_only_matches_a_row_typed_in_by_hand():
    req = {"company": "Stripe", "id": "zzz", "status": "Rejected"}
    assert sheet_update([["1", "Stripe", "SWE", "Applied"]], req)["statuses"] == ["Applied"]
    assert sheet_update([["", "Stripe", "SWE", "Applied"]], req)["statuses"] == ["Rejected"]
