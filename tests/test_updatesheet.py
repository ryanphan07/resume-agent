"""`updatesheet` (sheet script): the web app is updated and the last instructions are printed, with a stand-in clasp."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest

from resume_tools import cli
from resume_tools.sheet import Sheet
from resume_tools.store import Store


@pytest.fixture
def sheet(cfg, tmp_path, monkeypatch):
    """A connected Sheet with a stand-in clasp. `.ran` is what clasp was asked, `.fails` the clasp commands that fail."""
    google = tmp_path / "google"
    (google / "clasp_project").mkdir(parents=True)
    (google / "clasp_project" / ".clasp.json").write_text(json.dumps({"scriptId": "S1"}), encoding="utf-8")
    (google / "tracker.gs").write_text("one\n", encoding="utf-8")
    (google / "appsscript.json").write_text(json.dumps({"oauthScopes": ["gmail"]}), encoding="utf-8")
    sheet = Sheet(Store(cfg))
    sheet.conf.update(url="https://script.google.com/macros/s/DEPLOY-1/exec", token="t")
    sheet.google, sheet.ran, sheet.opened, sheet.fails = google, [], [], set()

    def clasp(args, **_):
        sheet.ran.append(args[1:])
        return SimpleNamespace(returncode=int(args[1] in sheet.fails), stdout="done", stderr="")

    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli.shutil, "which", lambda name: "clasp")
    monkeypatch.setattr(subprocess, "run", clasp)
    monkeypatch.setattr(cli, "_open", sheet.opened.append)
    monkeypatch.setattr(sheet, "_call", lambda body: {})
    return sheet


PUSHED = [["push", "-f"], ["update-deployment", "DEPLOY-1", "-d", "job tracker"]]


def test_updating_the_sheet_script_ends_with_the_next_step(cfg, sheet, capsys):
    cli.push_script(sheet)

    assert sheet.ran == PUSHED
    assert sheet.opened == ["https://script.google.com/home/projects/S1/edit"]
    assert cli.app_email(cfg) in capsys.readouterr().out


def test_an_update_pushes_only_a_new_script(sheet, capsys):
    cli.push_script(sheet)
    sheet.ran.clear(), sheet.opened.clear()

    (sheet.google / "tracker.gs").write_bytes(b"one\r\n")  # the same script, checked out with Windows line ends
    cli.push_script(sheet, only_if_changed=True)
    assert sheet.ran == []

    (sheet.google / "tracker.gs").write_text("two\n", encoding="utf-8")
    cli.push_script(sheet, only_if_changed=True)
    cli.push_script(sheet, only_if_changed=True)
    assert sheet.ran == PUSHED and sheet.opened == []  # no new permission, so there is nothing to click
    assert (sheet.google / "clasp_project" / "tracker.js").read_text(encoding="utf-8") == "two\n"
    assert "is updated" in capsys.readouterr().out


@pytest.mark.parametrize("fails", [{"push"}, {"update-deployment", "deploy"}])
def test_an_update_that_fails_says_so_and_is_tried_again(sheet, capsys, fails):
    sheet.fails = fails
    cli.push_script(sheet, only_if_changed=True)  # does not end the update
    assert "NOT updated" in capsys.readouterr().out

    sheet.fails = set()
    sheet.ran.clear()
    cli.push_script(sheet, only_if_changed=True)
    assert sheet.ran == PUSHED


def test_a_new_permission_opens_the_editor_also_after_a_failed_try(sheet):
    cli.push_script(sheet)
    sheet.opened.clear()
    (sheet.google / "appsscript.json").write_text(json.dumps({"oauthScopes": ["gmail", "calendar"]}), encoding="utf-8")
    sheet.fails = {"push"}
    cli.push_script(sheet, only_if_changed=True)
    assert sheet.opened == []

    sheet.fails = set()
    cli.push_script(sheet, only_if_changed=True)
    assert len(sheet.opened) == 1


def test_an_update_leaves_a_sheet_alone_that_clasp_does_not_manage(sheet):
    sheet.conf.clear()  # not connected
    cli.push_script(sheet, only_if_changed=True)
    (sheet.google / "clasp_project" / ".clasp.json").unlink()  # its script was pasted in by hand
    cli.push_script(sheet, only_if_changed=True)
    assert sheet.ran == []
    with pytest.raises(SystemExit):
        cli.push_script(sheet)


def test_setup_updates_the_script_and_never_makes_a_second_sheet_after_a_bad_connection():
    setup = (cli.Path(__file__).parents[1] / "setup.ps1").read_text(encoding="utf-8")
    step = setup[setup.index('Step "Google Sheet tracker'):setup.index("nightly prep")]
    assert step.index("not reachable") < step.index("--if-changed") < step.index("SetupSheet")
