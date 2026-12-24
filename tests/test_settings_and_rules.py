"""A mistake in config.toml or company_rules.md gives one clear message and a safe result."""

from __future__ import annotations

from datetime import date

import pytest

from resume_tools import data
from resume_tools.data import ROOT, Config, load_config, load_project, parse_rules
from resume_tools.store import APPLIED_FIELDS, Store, _write_csv


@pytest.fixture(autouse=True)
def nothing_told(monkeypatch):
    monkeypatch.setattr(data, "_told", set())


def load(tmp_path, text: str) -> Config:
    p = tmp_path / "config.toml"
    p.write_text(text, encoding="utf-8")
    return load_config(p)


def apply_to(cfg, company: str, n: int) -> None:
    rows = [{"id": str(i), "company": company, "date_applied": date.today().isoformat()} for i in range(n)]
    _write_csv(cfg.jobs_dir / "applied.csv", APPLIED_FIELDS, rows)


# ------------------------------------------------------------------ config.toml
def test_misspelled_setting_is_told_and_not_applied(tmp_path, capsys):
    cfg = load(tmp_path, "[tiers]\nautofil = false\n")
    assert cfg.autofill is True
    out = capsys.readouterr()
    assert out.err == 'resume-agent: config.toml: "autofil" is not a setting, did you mean "autofill"?\n'
    assert out.out == ""


def test_no_guess_when_the_real_setting_is_there_too(tmp_path, capsys):
    cfg = load(tmp_path, "autofil = true\n[tiers]\nautofill = false\n")
    assert cfg.autofill is False
    assert capsys.readouterr().err == ""


def test_unknown_setting_without_a_near_match_is_silent(tmp_path, capsys):
    load(tmp_path, "not_a_setting = 1\n")
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("line, name, expected", [
    ('night_custom = "10"', "night_custom", "a whole number"),
    ("night_custom = true", "night_custom", "a whole number"),
    ("night_custom = 2.5", "night_custom", "a whole number"),
    ('sweep_minutes = "8"', "sweep_minutes", "a number"),
    ("sweep_minutes = false", "sweep_minutes", "a number"),
    ('autofill = "false"', "autofill", "true or false"),
    ("autofill = 0", "autofill", "true or false"),
    ("latex_cmd = 1", "latex_cmd", "text in quotes"),
    ("preferred_companies = [1]", "preferred_companies", "a list of text"),
    ('jobs_dir = ""', "jobs_dir", "a folder name that is not empty"),
    ('data_dir = "  "', "data_dir", "a folder name that is not empty"),
    ("resumes_dir = 3", "resumes_dir", "a folder name that is not empty"),
    ("[autofill]\non = true", "autofill", "true or false"),
])
def test_wrong_type_keeps_the_default(tmp_path, capsys, line, name, expected):
    cfg = load(tmp_path, line + "\n")
    assert getattr(cfg, name) == getattr(Config(), name)
    assert f'"{name}" should be {expected}' in capsys.readouterr().err


def test_right_types_are_applied(tmp_path, capsys):
    # sweep_minutes and min_fit have whole-number defaults but are decimal settings
    cfg = load(tmp_path, 'sweep_minutes = 2.5\nmin_fit = 6\npreferred_companies = "Acme"\njobs_dir = "j"\n')
    assert (cfg.sweep_minutes, cfg.min_fit, cfg.preferred_companies, cfg.jobs_dir) == (2.5, 6, ["Acme"], ROOT / "j")
    assert capsys.readouterr().err == ""


def test_example_config_tells_nothing(capsys):
    load_config(ROOT / "config.example.toml")
    assert capsys.readouterr().err == ""


def test_same_message_is_told_once(tmp_path, capsys):
    load(tmp_path, "autofil = false\n")
    load(tmp_path, "autofil = false\n")
    assert capsys.readouterr().err.count("did you mean") == 1


@pytest.mark.parametrize("text, line", [
    ('latex_cmd = "pdflatex"\nautofill = yes\n', 2),
    ('[search]\nqueue_target = 10\ngithub_user = "open\n', 3),
    ("preferred_companies = [\n  'Acme',\n", 2),
])
def test_a_syntax_error_in_the_config_names_the_file_and_line(tmp_path, text, line):
    with pytest.raises(SystemExit) as stop:
        load(tmp_path, text)
    assert f"config.toml, line {line}: " in str(stop.value) and "Traceback" not in str(stop.value)


# ------------------------------------------------------------------ company_rules.md
def test_any_case_star_bullets_and_spaces(capsys):
    rules = parse_rules("- Block: Acme | Until: Always | why\n"
                        "* CAP : Beta | MAX: 2 | why\n"
                        "- Limit: Gamma | Max : 3 | Days: 90 | why\n")
    assert [(r.kind, r.names, r.max, r.days, r.until) for r in rules] == [
        ("block", ["Acme"], 0, 0, None), ("cap", ["Beta"], 2, 0, None), ("limit", ["Gamma"], 3, 90, None)]
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("line", [
    "- cap: Acme | max: two | why",
    "- block: Acme | until: June 2027 | why",
    "- limit: Acme | max: 2 | days: ninety | why",
    "- limit: Acme | max: 2 | days: 0 | why",
    "- limit: Acme | days: 30 | why",
    "- cap: Acme | why",
    "- cap: Acme | max: 0 | why",
])
def test_unreadable_rule_blocks_the_company(cfg, capsys, line):
    reason = f"rule not understood, fix this line in company_rules.md: {line}"
    assert Store(cfg).rule_blocks("Acme", line) == [f"BLOCKED until further notice: {reason}"]
    assert capsys.readouterr().err == f"resume-agent: {reason}\n"


def test_limit_without_days_counts_a_year():
    assert parse_rules("- limit: Acme | max: 2 | why")[0].days == 365


def test_missing_colon_is_told_but_sentences_are_not(capsys):
    assert parse_rules("- block Acme | why\n- Limit your applications to places you like.\nblock | cap\n") == []
    assert capsys.readouterr().err.splitlines() == [
        "resume-agent: rule not applied, it needs a colon after the first word in company_rules.md: "
        "- block Acme | why"]


@pytest.mark.parametrize("line", [
    "- blok: Acme | why",
    "- blocked: Acme | why",
    "- Blocked Acme | why",
    "- block Acme",
    "- block Acme Robotics Inc",
    "- blocks: Acme",
    "- lmit: Acme | max: 2 | why",
    "block: Acme | why",
    "block Acme | why",
    "Block Acme",
    "1. block: Acme | why",
    "- **block**: Acme | why",
    "- **Block:** Acme | why",
    "**block: Acme** | why",
    "- block - Acme",
])
def test_a_line_that_was_meant_as_a_rule_is_told(capsys, line):
    assert parse_rules(line) == []
    err = capsys.readouterr().err
    assert "rule not applied" in err and line.strip() in err


@pytest.mark.parametrize("line", [
    "## Block list",
    "- Limit your applications to places you like.",
    "Capital One asks you to wait six months.",
    "- can: apply again in March",
    "- Note: Acme asked me to apply again",
    "Limits change; check the form.",
    "block | cap",
    "- ~~blok: Acme | why~~",
    "<!-- limit: Company | max: N -->",
])
def test_ordinary_lines_tell_nothing(capsys, line):
    assert parse_rules(line) == []
    assert capsys.readouterr().err == ""


def test_jobstatus_names_the_lines_that_are_not_applied(tmp_path, monkeypatch, capsys):
    from resume_tools import cli
    cfg = Config(data_dir=tmp_path / "data", jobs_dir=tmp_path / "jobs", resumes_dir=tmp_path / "resumes")
    cfg.data_dir.mkdir()
    (cfg.data_dir / "company_rules.md").write_text("# Rules\n- blocked: Acme | never\n", encoding="utf-8")
    monkeypatch.setattr(cli, "load_config", lambda: cfg)
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "CHECK: rule not applied" in out and "- blocked: Acme | never" in out


def test_shipped_limits_tell_nothing(capsys):
    rules = parse_rules(data.KNOWN_LIMITS)
    assert rules and {r.kind for r in rules} == {"limit", "cap"}
    assert capsys.readouterr().err == ""


def own_rules(cfg, text: str) -> str:
    (cfg.data_dir / "company_rules.md").write_text(text, encoding="utf-8")
    return load_project(cfg).rules


@pytest.mark.parametrize("kind", ["limit", "Limit"])
def test_own_limit_replaces_the_shipped_one(cfg, kind):
    rules = own_rules(cfg, f"- {kind}: OpenAI | max: 9 | days: 180 | mine\n")
    apply_to(cfg, "OpenAI", 5)
    out = Store(cfg).rule_blocks("OpenAI", rules)
    assert len(out) == 1 and out[0].startswith("LIMIT NOTE (5/9")
    assert "Cognition" in rules  # other shipped limits stay


@pytest.mark.parametrize("line", ["- block: OpenAI | until: 2000-01-01 | over", "- limit: OpenAI | max: x | typo"])
def test_block_or_unreadable_line_keeps_the_shipped_limit(cfg, line):
    rules = own_rules(cfg, line + "\n")
    apply_to(cfg, "OpenAI", 5)
    assert any(b.startswith("LIMIT REACHED (5/5") for b in Store(cfg).rule_blocks("OpenAI", rules))
