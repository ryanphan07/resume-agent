"""Token-usage accounting from Claude Code session logs, and the publish check that keeps personal data out of git."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from resume_tools import publiccheck, usage
from resume_tools.data import load_config

from conftest import FIXTURE_DATA


# ------------------------------------------------------------------ usage
def write_session(path: Path, first_prompt: str, msgs: list[tuple[str, str, dict]], sidechain=False) -> Path:
    lines = [{"type": "user", "timestamp": "2026-11-20T10:00:00Z", "isSidechain": sidechain,
              "message": {"content": [{"type": "text", "text": first_prompt}]}}]
    for mid, model, u in msgs:
        lines.append({"type": "assistant", "message": {"id": mid, "model": model, "usage": u}})
    path.write_text("\n".join(json.dumps(l) for l in lines) + "\nnot json\n", encoding="utf-8")
    return path


def u(i=0, cw=0, cr=0, o=0):
    return {"input_tokens": i, "cache_creation_input_tokens": cw, "cache_read_input_tokens": cr, "output_tokens": o}


def test_read_session_classifies_and_dedupes_streamed_chunks(tmp_path):
    p = write_session(tmp_path / "s.jsonl", "/nextjob autopilot runner", [
        ("m1", "claude-sonnet-4-5", u(10, 0, 0, 1)),
        ("m1", "claude-sonnet-4-5", u(10, 100, 900, 50)),   # same message streamed again: last chunk wins
        ("m2", "<synthetic>", u(999)),                       # synthetic messages aren't billed
        ("m3", "claude-opus-4-1", u(5, 0, 0, 5)),
    ])
    s = usage.read_session(p)
    assert s["kind"] == "form filling"
    assert sorted(m for m, _ in s["msgs"]) == ["claude-opus-4-1", "claude-sonnet-4-5"]
    assert dict(s["msgs"])["claude-sonnet-4-5"]["output_tokens"] == 50


@pytest.mark.parametrize("prompt,kind", [
    ("TAILOR-TASK for Acme", "custom tailoring (calls)"),
    ("/prepjob", "tailoring"),
    ("/findjobs", "findjobs"),
    ("hello there", "other (interactive)"),
])
def test_session_kinds(tmp_path, prompt, kind):
    s = usage.read_session(write_session(tmp_path / "s.jsonl", prompt, [("m", "claude-haiku-4-5", u(1))]))
    assert s["kind"] == kind


def test_subagent_sessions_are_reviewer(tmp_path):
    s = usage.read_session(write_session(tmp_path / "agent-1.jsonl", "review this", [("m", "claude-sonnet-4-5", u(1))]))
    assert s["kind"] == "reviewer (subagent)"


def test_session_without_usage_is_ignored(tmp_path):
    assert usage.read_session(write_session(tmp_path / "s.jsonl", "/findjobs", [])) is None


def test_report_totals_and_per_application(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    home = tmp_path / "home"
    root = tmp_path / "resume-agent"
    logs = home / ".claude" / "projects" / "C--Users-someone-Documents-resume-agent"
    logs.mkdir(parents=True)
    monkeypatch.setattr(usage.Path, "home", classmethod(lambda cls: home))
    write_session(logs / "a.jsonl", "/nextjob", [("m1", "claude-sonnet-4-5", u(1000, 0, 3000, 0))])
    write_session(logs / "b.jsonl", "TAILOR-TASK", [("m2", "claude-opus-4-1", u(2000, 0, 0, 2000))])
    monkeypatch.setattr(usage, "datetime", _Frozen)
    lines: list[str] = []
    usage.report(root, days=30, applications=2, out=lines.append)
    text = "\n".join(lines)
    assert "2 sessions, 2 applications" in text
    assert "Per application: opus 2k, sonnet 2k" in text
    # Long stage names keep a space before the model column (v9.9), and a total row closes the table.
    assert "  custom tailoring (calls)  opus" in text
    assert any(l.startswith("  total ") and l.rstrip().endswith("100%") for l in lines)


def test_report_without_applications_says_why_there_is_no_per_application_number(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    home = tmp_path / "home"
    logs = home / ".claude" / "projects" / "x-resume-agent"
    logs.mkdir(parents=True)
    monkeypatch.setattr(usage.Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(usage, "datetime", _Frozen)
    write_session(logs / "a.jsonl", "REFERRAL-TASK", [("m1", "claude-opus-4-1", u(10, 0, 0, 5))])
    lines: list[str] = []
    usage.report(tmp_path / "resume-agent", days=30, applications=0, out=lines.append)
    text = "\n".join(lines)
    assert "referral / interview / strategy  opus" in text
    assert "Per application" not in text and "No applications were recorded" in text


@pytest.fixture
def two_homes(tmp_path, monkeypatch):
    """A fake home folder and a fake CLAUDE_CONFIG_DIR, neither with a projects folder yet."""
    home, configured = tmp_path / "home", tmp_path / "configured"
    monkeypatch.setattr(usage.Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(configured))
    return home / ".claude", configured


def add_log(config_dir: Path, name: str) -> None:
    logs = config_dir / "projects" / "x-resume-agent"
    logs.mkdir(parents=True, exist_ok=True)
    write_session(logs / name, "/findjobs", [("m", "claude-haiku-4-5", u(1))])


def found(tmp_path) -> list[str]:
    return sorted(p.name for p in usage.project_logs(tmp_path / "resume-agent"))


def test_logs_only_in_the_configured_folder(tmp_path, two_homes):
    add_log(two_homes[1], "a.jsonl")
    assert found(tmp_path) == ["a.jsonl"]


def test_logs_in_both_folders(tmp_path, two_homes):
    add_log(two_homes[0], "a.jsonl")
    add_log(two_homes[1], "b.jsonl")
    assert found(tmp_path) == ["a.jsonl", "b.jsonl"]


def test_both_paths_to_the_same_folder_count_each_log_once(tmp_path, two_homes, monkeypatch):
    add_log(two_homes[0], "a.jsonl")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(two_homes[0].parent / ".." / "home" / ".claude"))
    assert found(tmp_path) == ["a.jsonl"]


def test_no_logs_message_names_the_searched_folders(tmp_path, two_homes):
    lines: list[str] = []
    usage.report(tmp_path / "resume-agent", days=30, applications=0, out=lines.append)
    for config_dir in two_homes:
        assert str(config_dir / "projects") in lines[0]


def test_every_task_marker_has_a_stage(tmp_path):
    code = Path(usage.__file__).parent.glob("*.py")
    markers = {m for p in code for m in re.findall(r"\b[A-Z]+-TASK\b", p.read_text(encoding="utf-8"))}
    assert {"STORIES-TASK", "REPLY-TASK"} <= markers
    for marker in markers:
        s = usage.read_session(write_session(tmp_path / "s.jsonl", marker, [("m", "claude-haiku-4-5", u(1))]))
        assert s["kind"] != "other (interactive)", marker


class _Frozen(usage.datetime):
    @classmethod
    def now(cls, tz=None):
        return usage.datetime(2026, 11, 29, tzinfo=tz)


# ------------------------------------------------------------------ publiccheck
ANSWERS = FIXTURE_DATA / "application_answers.md"


def test_personal_values_are_read_from_the_answers_file():
    kinds = {k: v for k, v, _ in publiccheck.personal_values(ANSWERS)}
    assert kinds == {"your email": "planted.person@example.org", "your phone number": "5550102233",
                     "your GPA": "3.14", "your address": "742 Evergreen Terrace", "your ZIP code": "90210"}


@pytest.mark.parametrize("line,what", [
    ("contact: Planted.Person@example.org", "your email"),
    ("call 555.010.2233 anytime", "your phone number"),
    ("gpa = 3.14", "your GPA"),
    ("ship to 742 evergreen terrace", "your address"),
    ("address zip 90210", "your ZIP code"),
    ("token = ghp_" + "a" * 30, "a GitHub token"),
    ("key sk-ant-" + "b" * 20, "an Anthropic API key"),
    ("C:" + "\\Users\\someone\\Documents", "a Windows user folder path"),  # built up so this file passes
    ("https://docs.google.com/spreadsheets/d/" + "c" * 30, "a Google Sheet link"),
])
def test_scan_text_catches_planted_values(line, what):
    found = publiccheck.scan_text("f.py", line, publiccheck.personal_values(ANSWERS))
    assert found == [f"f.py:1: {what}"]


@pytest.mark.parametrize("line", [
    "pi is about 3.14159",                         # a number like the GPA, without the word GPA
    r"C:\Users\<you>\Documents\resume-agent",      # placeholder paths are fine
    "ntfy.sh/{topic}",
    "email me at someone@example.com",
])
def test_scan_text_ignores_lookalikes(line):
    assert publiccheck.scan_text("f.py", line, publiccheck.personal_values(ANSWERS)) == []


def test_staged_check_blocks_personal_files_and_values(tmp_path):
    git = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)
    git("init", "-q")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "experience_bank.md").write_text("private", encoding="utf-8")
    (tmp_path / "notes.py").write_text("ME = 'planted.person@example.org'\n", encoding="utf-8")
    git("add", "-A")
    problems = publiccheck.run(tmp_path, ANSWERS, staged=True)
    assert "data/experience_bank.md: personal file (never commit it)" in problems
    assert "notes.py (staged change): your email" in problems


def test_this_repository_is_safe_to_publish():
    """What CI publishes must pass the same check Ryan's pre-commit hook runs (secrets and paths; his personal
    values are only on his PC, so the hook covers those locally)."""
    root = Path(__file__).resolve().parent.parent
    if not (root / ".git").exists():
        pytest.skip("not a git checkout")
    assert publiccheck.run(root, root / "no-answers-file.md") == []


# ------------------------------------------------------------------ config
def test_load_config_reads_sections_and_expands_dirs(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('latex_cmd = "tectonic"\n[findjobs]\nqueue_target = 40\nnot_a_setting = 1\n'
                 'resumes_dir = "out/resumes"\n', encoding="utf-8")
    cfg = load_config(p)
    assert cfg.latex_cmd == "tectonic" and cfg.queue_target == 40
    assert cfg.resumes_dir.is_absolute() and cfg.resumes_dir.parts[-2:] == ("out", "resumes")
    assert not hasattr(cfg, "not_a_setting")
