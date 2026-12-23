"""`updatesheet` (sheet script): the web app is updated and the last instructions are printed, with a stand-in clasp."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

from resume_tools import cli
from resume_tools.sheet import Sheet
from resume_tools.store import Store


def test_updating_the_sheet_script_ends_with_the_next_step(cfg, tmp_path, monkeypatch, capsys):
    google = tmp_path / "google"
    (google / "clasp_project").mkdir(parents=True)
    (google / "clasp_project" / ".clasp.json").write_text(json.dumps({"scriptId": "S1"}), encoding="utf-8")
    for name in ("tracker.gs", "appsscript.json"):
        (google / name).write_text("{}", encoding="utf-8")
    ran, opened = [], []
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli.shutil, "which", lambda name: "clasp")
    monkeypatch.setattr(subprocess, "run", lambda args, **_: ran.append(args[1:]) or SimpleNamespace(
        returncode=0, stdout="done", stderr=""))
    monkeypatch.setattr(cli, "_open", opened.append)
    sheet = Sheet(Store(cfg))
    sheet.conf["url"] = "https://script.google.com/macros/s/DEPLOY-1/exec"
    monkeypatch.setattr(sheet, "_call", lambda body: {})

    cli.push_script(sheet)

    assert ran == [["push", "-f"], ["update-deployment", "DEPLOY-1", "-d", "job tracker"]]
    assert opened == ["https://script.google.com/home/projects/S1/edit"]
    assert cli.app_email(cfg) in capsys.readouterr().out
