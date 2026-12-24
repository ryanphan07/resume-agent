"""importdata: an update is checked on a copy first and installed only when no resume gets worse.
run_check is stubbed: a resume containing BROKEN fails, one containing NOCOMPILE doesn't compile."""

from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

from resume_tools import cli, importdata
from resume_tools.checks import Report
from resume_tools.data import load_project

GOOD = "% Resume (SWE)\nnew good resume\n"
BROKEN = "% Resume (SWE)\nBROKEN\n"


def fake_check(cfg, tex_path, keywords=None):
    tex = tex_path.read_text(encoding="utf-8")
    if "NOCOMPILE" in tex:
        return Report(latex_error="! Undefined control sequence\nl.3")
    pdf = tex_path.with_suffix(".pdf")
    pdf.write_bytes(b"built from " + tex.encode("utf-8"))
    errors = ["Resume is 2 pages\nmore detail"] if "BROKEN" in tex else []
    if "NEEDS-FACT" in tex and "FACT-X" not in load_project(cfg).bank:
        errors.append("FACT-X is not in the bank")
    return Report(compiled=True, errors=errors, pdf_path=pdf)


@pytest.fixture(autouse=True)
def stubs(monkeypatch):
    monkeypatch.setattr(cli, "run_check", fake_check)
    monkeypatch.setattr(cli, "migrate", lambda cfg, quiet=False: 0)  # it can rewrite the repo's own config.toml


def make_zip(folder: Path, files: dict[str, str], name: str = "resume_update_1.zip") -> Path:
    p = folder / name
    with zipfile.ZipFile(p, "w") as z:
        for member, text in files.items():
            z.writestr(member, text)
    return p


def run(cfg, zp: Path, if_new: bool = False) -> int:
    try:
        importdata.cmd_importdata(argparse.Namespace(zip=str(zp), if_new=if_new), cfg)
    except SystemExit as e:
        return e.code
    return 0


def hashes(data: Path) -> dict[str, str]:
    return {p.relative_to(data).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(data.rglob("*")) if p.is_file() and p.relative_to(data).parts[0] != "build"}


def records(cfg) -> list[dict]:
    p = cfg.data_dir.parent / "jobs" / "imported_updates.json"
    return list(json.loads(p.read_text(encoding="utf-8")).values()) if p.exists() else []


def backups(cfg) -> list[Path]:
    return sorted((cfg.data_dir / "archive").glob("before_*"))


def test_good_update_installs_with_backup_and_record(cfg, tmp_path, capsys):
    data = cfg.data_dir
    old = (data / "ryan_resume_SWE.tex").read_bytes()
    (data / "ryan_resume_SWE.pdf").write_bytes(b"old pdf")
    zp = make_zip(tmp_path, {"data/ryan_resume_SWE.tex": GOOD, "archetypes/backend.tex": GOOD})

    assert run(cfg, zp) == 0
    assert (data / "ryan_resume_SWE.tex").read_text(encoding="utf-8") == GOOD
    assert (data / "archetypes" / "backend.tex").read_text(encoding="utf-8") == GOOD
    assert (data / "ryan_resume_SWE.pdf").read_bytes() == b"built from " + GOOD.encode()
    assert (data / "archetypes" / "backend.pdf").exists()
    [backup] = backups(cfg)
    assert (backup / "ryan_resume_SWE.tex").read_bytes() == old
    assert (backup / "ryan_resume_SWE.pdf").read_bytes() == b"old pdf"
    assert "installed" in records(cfg)[0]
    assert "All resumes pass" in capsys.readouterr().out
    assert not list((data / "build").iterdir())
    assert not list(data.rglob("*.tmp"))


@pytest.mark.parametrize("bad, why", [(BROKEN, "Resume is 2 pages"),
                                      ("NOCOMPILE", "Undefined control sequence")])
def test_bad_base_resume_changes_nothing(cfg, tmp_path, capsys, bad, why):
    before = hashes(cfg.data_dir)
    zp = make_zip(tmp_path, {"ryan_resume_SWE.tex": bad, "experience_bank.md": "new bank"})

    assert run(cfg, zp) == 1
    assert hashes(cfg.data_dir) == before
    said = capsys.readouterr().out
    assert f"ryan_resume_SWE.tex: " in said and why in said and "Nothing was installed" in said
    assert not list((cfg.data_dir / "build").iterdir())


def test_new_resume_that_fails_is_refused(cfg, tmp_path):
    before = hashes(cfg.data_dir)
    assert run(cfg, make_zip(tmp_path, {"archetypes/new.tex": BROKEN})) == 1
    assert hashes(cfg.data_dir) == before


def test_refused_zip_is_not_called_installed(cfg, tmp_path, capsys):
    zp = make_zip(tmp_path, {"ryan_resume_SWE.tex": BROKEN})
    assert run(cfg, zp) == 1
    [entry] = records(cfg)
    assert set(entry) == {"file", "refused"}
    capsys.readouterr()

    assert run(cfg, zp, if_new=True) == 0  # one line, not tried again
    said = capsys.readouterr().out.strip()
    assert said == (f"Data update {zp.name} was refused on {entry['refused'][:10]}; "
                    "run importdata to see why.")
    assert run(cfg, zp) == 1  # without the flag it is always tried again
    assert "Checking every" in capsys.readouterr().out


def test_record_without_refused_counts_as_installed(cfg, tmp_path, capsys):
    zp = make_zip(tmp_path, {"ryan_resume_SWE.tex": GOOD})
    seen = cfg.data_dir.parent / "jobs" / "imported_updates.json"
    seen.write_text(json.dumps({hashlib.sha256(zp.read_bytes()).hexdigest(): {"file": zp.name}}), encoding="utf-8")
    before = hashes(cfg.data_dir)

    assert run(cfg, zp, if_new=True) == 0
    assert "already installed" in capsys.readouterr().out
    assert hashes(cfg.data_dir) == before


def test_resume_that_already_failed_does_not_block(cfg, tmp_path, capsys):
    (cfg.data_dir / "ryan_resume_AI.tex").write_text(BROKEN, encoding="utf-8")
    zp = make_zip(tmp_path, {"ryan_resume_SWE.tex": GOOD})

    assert run(cfg, zp) == 0
    assert (cfg.data_dir / "ryan_resume_SWE.tex").read_text(encoding="utf-8") == GOOD
    said = capsys.readouterr().out
    assert "Warning: ryan_resume_AI.tex" in said and "All resumes pass" not in said


def test_checks_read_the_new_bank(cfg, tmp_path):
    resume = "% Resume (SWE)\nNEEDS-FACT\n"
    assert run(cfg, make_zip(tmp_path, {"ryan_resume_SWE.tex": resume})) == 1
    zp = make_zip(tmp_path, {"ryan_resume_SWE.tex": resume, "experience_bank.md": "FACT-X"},
                  "resume_update_2.zip")
    assert run(cfg, zp) == 0


def test_two_installs_in_the_same_minute_keep_two_backups(cfg, tmp_path, monkeypatch):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 1, 9, 30, 0)

    monkeypatch.setattr(importdata, "datetime", Frozen)
    original = (cfg.data_dir / "ryan_resume_SWE.tex").read_bytes()
    assert run(cfg, make_zip(tmp_path, {"ryan_resume_SWE.tex": GOOD})) == 0
    second = make_zip(tmp_path, {"ryan_resume_SWE.tex": GOOD + "again\n"}, "resume_update_2.zip")
    assert run(cfg, second) == 0

    first, other = backups(cfg)
    assert other.name == first.name + "_2"
    assert (first / "ryan_resume_SWE.tex").read_bytes() == original
    assert (other / "ryan_resume_SWE.tex").read_text(encoding="utf-8") == GOOD


def test_damaged_zip_changes_nothing(cfg, tmp_path, capsys):
    before = hashes(cfg.data_dir)
    not_a_zip = tmp_path / "resume_update_1.zip"
    not_a_zip.write_bytes(b"half a download")
    assert run(cfg, not_a_zip) == 1

    bad_member = make_zip(tmp_path, {"experience_bank.md": "fine", "ryan_resume_SWE.tex": "PAYLOAD"},
                          "resume_update_2.zip")
    bad_member.write_bytes(bad_member.read_bytes().replace(b"PAYLOAD", b"PAYL0AD"))  # checksum no longer fits
    assert run(cfg, bad_member) == 1

    assert hashes(cfg.data_dir) == before
    assert records(cfg) == []
    assert capsys.readouterr().out.count("damaged or can't be read") == 2


def test_two_members_on_one_file_are_refused(cfg, tmp_path, capsys):
    before = hashes(cfg.data_dir)
    zp = make_zip(tmp_path, {"experience_bank.md": "one", "data/Experience_Bank.md": "two"})
    assert run(cfg, zp) == 1
    assert hashes(cfg.data_dir) == before
    assert "would land on" in capsys.readouterr().out


def test_swap_that_fails_halfway_is_put_back(cfg, tmp_path, monkeypatch, capsys):
    before = hashes(cfg.data_dir)
    real = importdata.replace_file

    def locked(src, dst):
        if dst.name == "ryan_resume_data.tex":
            raise PermissionError("in use")
        real(src, dst)

    monkeypatch.setattr(importdata, "replace_file", locked)
    zp = make_zip(tmp_path, {"ryan_resume_SWE.tex": GOOD, "writing_samples/new.md": "added",
                             "ryan_resume_data.tex": GOOD})

    assert run(cfg, zp) == 1
    after = {k: v for k, v in hashes(cfg.data_dir).items() if not k.startswith("archive/")}
    assert after == before  # the replaced file is back, the added one and its folder are gone
    assert not (cfg.data_dir / "writing_samples").exists()
    assert not list(cfg.data_dir.rglob("*.tmp"))
    assert records(cfg) == []
    said = capsys.readouterr().out
    assert "ryan_resume_data.tex could not be replaced" in said and "Nothing was installed" in said


def test_path_outside_data_is_skipped(cfg, tmp_path, capsys):
    zp = make_zip(tmp_path, {"../escape.md": "no", "data/../../escape2.md": "no", "ryan_resume_SWE.tex": GOOD})
    assert run(cfg, zp) == 0
    assert not list(cfg.data_dir.parent.rglob("escape*"))
    assert "Skipped" in capsys.readouterr().out


def test_without_pdflatex_every_check_fails_both_times_and_the_update_installs(cfg, tmp_path, capsys):
    for name in ("SWE", "data", "AI"):
        (cfg.data_dir / f"ryan_resume_{name}.tex").write_text("NOCOMPILE", encoding="utf-8")
    zp = make_zip(tmp_path, {"ryan_resume_SWE.tex": "NOCOMPILE, but newer"})
    assert run(cfg, zp) == 0
    assert capsys.readouterr().out.count("Warning: ") == 3
