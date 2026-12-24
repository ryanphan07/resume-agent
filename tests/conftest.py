"""Shared fixtures. Every test runs against synthetic data in a temp folder: no real data/, jobs/, or resumes/,
no network, no Claude, no Google Sheet."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from resume_tools import checks
from resume_tools.data import Config, claimable, load_config

FIXTURES = Path(__file__).parent / "fixtures"
FIXTURE_DATA = FIXTURES / "data"

needs_latex = pytest.mark.skipif(shutil.which("pdflatex") is None, reason="pdflatex not installed")


@pytest.fixture(autouse=True)
def no_form_network(monkeypatch):
    """The night job reads prepared jobs' forms (formcheck): in tests every such request gets a 404 and stays here."""
    import httpx

    from resume_tools import formcheck
    monkeypatch.setattr(formcheck, "_client", lambda: httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(404))))
    monkeypatch.setattr(formcheck, "_sleep", lambda seconds: None)


@pytest.fixture
def base_tex() -> str:
    return (FIXTURE_DATA / "ryan_resume_SWE.tex").read_text(encoding="utf-8")


@pytest.fixture
def bank() -> str:
    return (FIXTURE_DATA / "experience_bank.md").read_text(encoding="utf-8")


@pytest.fixture
def corpus(bank, base_tex) -> str:
    """What counts as true: the bank minus Do-not-claim/TODO parts, plus the base resume (as ProjectFiles.corpus)."""
    return claimable(bank) + "\n" + base_tex


@pytest.fixture
def workspace(tmp_path, monkeypatch) -> Path:
    """A throwaway agent folder (data/, jobs/, resumes/, config.toml) that the CLI loads through
    RESUME_AGENT_CONFIG, so nothing touches the real folders next to the code."""
    data = tmp_path / "data"
    shutil.copytree(FIXTURE_DATA, data)
    for name in ("ryan_resume_data.tex", "ryan_resume_AI.tex"):
        shutil.copy(data / "ryan_resume_SWE.tex", data / name)
    (tmp_path / "jobs").mkdir()
    (tmp_path / "resumes").mkdir()
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f'data_dir = "{data.as_posix()}"\n'
        f'jobs_dir = "{(tmp_path / "jobs").as_posix()}"\n'
        f'resumes_dir = "{(tmp_path / "resumes").as_posix()}"\n'
        'forbidden_terms = ["Spark", "Kafka", "AWS"]\n', encoding="utf-8")
    monkeypatch.setenv("RESUME_AGENT_CONFIG", str(cfg))
    monkeypatch.delenv("RESUME_AGENT_POINTER", raising=False)
    return tmp_path


@pytest.fixture
def cfg(workspace) -> Config:
    return load_config()


def edit(tex: str, old: str, new: str) -> str:
    """Replace one exact snippet of a resume (fails loudly if the fixture changed)."""
    assert old in tex, f"fixture no longer contains: {old!r}"
    return tex.replace(old, new, 1)


def source_report(tex: str, base: str, corpus: str, forbidden=("Spark", "Kafka", "AWS"), keywords=None):
    rep = checks.Report()
    checks.source_checks(rep, tex, base, corpus, list(forbidden), keywords)
    return rep
