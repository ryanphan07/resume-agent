"""What Claude may do, for every place in the repo that starts it: the whole command line and the tools in it. A new
place, or one that asks for more tools, fails here until someone writes it into these tables on purpose."""

from __future__ import annotations

import argparse
import ast
import inspect
import json
import re
from types import SimpleNamespace

import pytest

from resume_tools import cli, coach, oneshot
from resume_tools.data import ROOT

WEB = "WebSearch,WebFetch"
# The functions that write a Claude command line themselves.
BUILDERS = {("resume_tools/oneshot.py", "call"), ("resume_tools/cli.py", "headless"),
            ("resume_tools/cli.py", "cmd_mock"), ("resume_tools/cli.py", "run_form_session"),
            ("resume_tools/board.py", "talk_window")}
# Every function that asks one of the shared builders for a call, and the `tools` it hands over (None: no tool).
CALLERS = {
    ("resume_tools/tailor.py", "run"): None,
    ("resume_tools/writer.py", "_call"): None,
    ("resume_tools/style.py", "build"): None,
    ("resume_tools/replies.py", "draft"): None,
    ("resume_tools/coach.py", "run"): "tools",  # passes on what its own caller gave
    ("resume_tools/coach.py", "research"): repr(WEB),
    ("resume_tools/github.py", "write_suggestions"): None,
    ("resume_tools/prepare.py", "ask"): None,
    **{("resume_tools/coach.py", name): None for name in (
        "outreach", "referral", "interview_prep", "thank_you", "negotiate", "strategy", "linkedin", "stories",
        "prep_guide")},
}
# A command line's first word, when the program is Claude Code.
PROGRAM = re.compile(r"""^(\w+\.)*claude(_path|_exe)?$|^'claude(\.exe|\.cmd)?'$|which\('claude'\)""")
SHARED = {"oneshot.call": oneshot.call, "coach.run": coach.run, "cli.headless": cli.headless}


def sources():
    for folder in ("resume_tools", "tools", ".claude", ".github"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            yield path.relative_to(ROOT).as_posix(), ast.parse(path.read_text(encoding="utf-8"))


def functions(tree):
    """(innermost function's name, node) for every node."""
    def walk(node, name):
        for child in ast.iter_child_nodes(node):
            yield name, child
            yield from walk(child, child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else name)
    yield from walk(tree, "<module>")


def shared_names(rel: str, tree) -> dict[str, str]:
    """What the shared builders are called in this file: {name as written: builder}."""
    names = {}
    own = rel.removeprefix("resume_tools/").removesuffix(".py")
    for builder in SHARED:
        module, func = builder.split(".")
        if own == module:
            names[func] = builder
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            source = (node.module or "").removeprefix("resume_tools").lstrip(".")
            for alias in node.names:
                if source == module and alias.name == func:
                    names[alias.asname or func] = builder
                elif not source and alias.name == module:
                    names[f"{alias.asname or module}.{func}"] = builder
    return names


def test_no_new_place_writes_a_claude_command_line():
    found = {(rel, name) for rel, tree in sources() for name, node in functions(tree)
             if isinstance(node, ast.List) and node.elts and PROGRAM.search(ast.unparse(node.elts[0]))}
    assert found == BUILDERS


def test_every_caller_hands_over_only_the_tools_listed_for_it():
    found, not_called = {}, []
    for rel, tree in sources():
        names = shared_names(rel, tree)
        called = set()
        for name, node in functions(tree):
            if isinstance(node, ast.Call) and ast.unparse(node.func) in names:
                called.add(node.func)
                params = list(inspect.signature(SHARED[names[ast.unparse(node.func)]]).parameters)
                given = {k.arg: ast.unparse(k.value) for k in node.keywords}
                given.update(zip(params, map(ast.unparse, node.args)))
                assert None not in given and not any(isinstance(a, ast.Starred) for a in node.args), \
                    f"{rel}:{node.lineno}: * or ** can hide which tools are given"
                assert (rel, name) not in found or found[rel, name] == given.get("tools"), f"{rel}: {name} differs"
                found[rel, name] = given.get("tools")
        # handed on as a value (partial, map): its tools could not be read from here
        not_called += [f"{rel}:{node.lineno}" for _, node in functions(tree)
                       if isinstance(node, (ast.Name, ast.Attribute)) and ast.unparse(node) in names
                       and node not in called and isinstance(node.ctx, ast.Load)]
    assert found == CALLERS
    assert not_called == []


def test_the_tools_default_to_none():
    for builder in (oneshot.call, coach.run):
        assert inspect.signature(builder).parameters["tools"].default is None


# ------------------------------------------------------------------ the whole command line of each builder
class Ran:
    """Stands in for a finished Claude process and keeps the command line it was started with."""
    returncode, stderr, stdout = 0, "", json.dumps({"result": "ok"})

    def __init__(self):
        self.cmd = None

    def __call__(self, cmd, **_kw):
        self.cmd = cmd
        return self

    def poll(self):
        return 0

    def wait(self):
        return 0

    def communicate(self, timeout=None):
        return self.stdout, self.stderr


@pytest.fixture
def ran(monkeypatch) -> Ran:
    fake = Ran()
    for name in ("run", "call", "Popen"):
        monkeypatch.setattr(f"subprocess.{name}", fake)
    return fake


def one_call(system, tools: str, model="sonnet") -> list[str]:
    return ["claude", "-p", "Do the TASK in your input exactly as your instructions say.", "--tools", tools,
            "--system-prompt-file", str(system), "--strict-mcp-config", "--settings", str(oneshot.LEAN_SETTINGS),
            "--disable-slash-commands", "--model", model, "--output-format", "json"]


def test_a_one_off_call_has_no_tool(ran, tmp_path):
    oneshot.call("claude", tmp_path / "s.md", "TASK x")
    assert ran.cmd == one_call(tmp_path / "s.md", "")
    oneshot.call("claude", tmp_path / "s.md", "TASK x", "opus", "high")
    assert ran.cmd == one_call(tmp_path / "s.md", "", "opus") + ["--effort", "high"]


def test_a_web_call_gets_the_two_web_tools_and_no_more(ran, tmp_path):
    oneshot.call("claude", tmp_path / "s.md", "TASK x", tools=WEB)
    assert ran.cmd == one_call(tmp_path / "s.md", WEB) + ["--allowedTools", WEB]


def test_the_unattended_session(ran):
    cli.headless("claude", "/prepjob", "sonnet", effort="low")
    assert ran.cmd == [
        "claude", "-p", "/prepjob", "--permission-mode", "acceptEdits", "--output-format", "json", "--allowedTools",
        "Bash(python -m resume_tools *),Bash(py -m resume_tools *),PowerShell(python -m resume_tools *),"
        "Read,Grep,Glob,Edit,Write,WebFetch,Agent",
        "--strict-mcp-config", "--settings", str(oneshot.LEAN_SETTINGS), "--model", "sonnet", "--effort", "low"]


def test_the_form_filling_session(ran, cfg):
    cli.run_form_session(cfg, argparse.Namespace(form_model="sonnet", form_effort="low"), "claude",
                         SimpleNamespace(id="a1"), {}, True)
    assert ran.cmd == ["claude", "--chrome", "--settings", str(oneshot.LEAN_SETTINGS),
                       "/nextjob autopilot runner quick", "--model", "sonnet", "--effort", "low"]


@pytest.mark.parametrize("kind,python", [
    ("coding", []), ("oa", ["Bash(python:*)", "Bash(python3:*)", "Bash(py:*)"])])
def test_the_mock_interview(ran, cfg, monkeypatch, tmp_path, kind, python):
    monkeypatch.setenv("TEMP", str(tmp_path))  # the command empties its own temp folder
    monkeypatch.setattr(cli.shutil, "which", lambda name: "claude")
    cli.cmd_mock(argparse.Namespace(company=None, type=kind, minutes=None, model="opus"), cfg)
    assert ran.cmd == [
        "claude", "--system-prompt-file", str(tmp_path / "resume-agent-mock" / "mock_system.md"), "--tools",
        "Read,Write,Bash", "--allowedTools", "Read", "Write", "Bash(date)", "Bash(date:*)", *python,
        "--strict-mcp-config", "--settings", str(oneshot.LEAN_SETTINGS), "--model", "opus",
        "Start the mock interview now."]


# ------------------------------------------------------------------ what is started or allowed outside Python
def test_the_powershell_commands_that_start_claude():
    script = (ROOT / "setup.ps1").read_text(encoding="utf-8")
    assert [c.strip() for c in re.findall(r"\bclaude(?= --| \"/|[ \t]*$)[^}\n]*", script, re.M)] == [
        "claude",  # setup opens it once so he can sign in
        'claude --chrome "/apply `$args"',
        'claude --model sonnet --effort low --settings .claude\\runner-settings.json "/findjobs `$args"',
        'claude --model sonnet "/update-resume `$args"',
        "claude --chrome @args"]


def test_the_settings_give_no_tool_beyond_these():
    def settings(name):
        return json.loads((ROOT / ".claude" / name).read_text(encoding="utf-8"))
    assert "permissions" not in settings("runner-settings.json")
    project = settings("settings.json")["permissions"]
    assert project["defaultMode"] == "acceptEdits"
    assert project["allow"] == [
        "Bash(python -m resume_tools *)", "Bash(py -m resume_tools *)", "PowerShell(python -m resume_tools *)",
        "PowerShell(py -m resume_tools *)", "WebFetch", "WebSearch", "mcp__claude-in-chrome"]
    assert "Bash(git push * main)" in project["deny"] and "Bash(gh pr merge*)" in project["deny"]


def test_the_skills_and_agents_give_no_tool_beyond_these():
    python = " ".join(f"{shell}({py} -m resume_tools *)" for shell, py in (
        ("Bash", "python"), ("Bash", "py"), ("PowerShell", "python")))
    browser = "Read Edit Write WebFetch AskUserQuestion Agent mcp__claude-in-chrome"
    extra = {
        "skills/apply": browser, "skills/nextjob": browser, "skills/checkinbox": "Read mcp__claude-in-chrome",
        "skills/done": "", "skills/jobstatus": "", "skills/skip": "", "skills/track": "",
        "skills/findjobs": "Read Write WebFetch", "skills/mockinterview": "Read",
        "skills/prepjob": "Read Grep Glob Edit Write WebFetch Agent",
        "skills/update-resume": "Read Edit AskUserQuestion",
    }
    expected = {f"{name}/SKILL.md": f"{python} {more}".strip() for name, more in extra.items()}
    expected |= {f"agents/{name}.md": "Read, Grep, Glob, Bash"
                 for name in ("recruiter-reviewer", "recruiter-reviewer-opus")}
    found = {}
    for path in (ROOT / ".claude").rglob("*.md"):
        line = re.search(r"^(?:allowed-tools|tools):(.*)$", path.read_text(encoding="utf-8"), re.M)
        found[path.relative_to(ROOT / ".claude").as_posix()] = line.group(1).strip() if line else "(no limit set)"
    assert found == expected
