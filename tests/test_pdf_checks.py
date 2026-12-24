"""One-page and line-layout checks on the compiled PDF.

The `needs_latex` tests compile real resumes with pdflatex (CI installs TeX Live on Ubuntu). The fake-PDF tests
check the same bullet-grouping logic without LaTeX, so they also run on the Windows CI job.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from resume_tools import checks

from conftest import edit, needs_latex

LONG = ("Built a Python/FastAPI service with 18 REST endpoints that answers access questions for 3 accounts and "
        "keeps each answer consistent")


def compiled(tex: str, base: str, corpus: str, tmp_path: Path, name: str = "r"):
    return checks.check_resume(tex, base, corpus, ["Spark", "AWS"], tmp_path / "build", name)


# ------------------------------------------------------------------ real compiles
@needs_latex
def test_base_resume_compiles_to_one_clean_page(base_tex, corpus, tmp_path):
    rep = compiled(base_tex, base_tex, corpus, tmp_path)
    assert rep.compiled and rep.pages == 1 and rep.overfull == 0
    assert rep.ok, rep.render()
    assert rep.text.splitlines()[0].startswith("Ryan Phan")


@needs_latex
def test_two_page_resume_fails(base_tex, corpus, tmp_path):
    item = "        \\resumeItem{Developed a React dashboard with draggable widgets, using memoization to cut re-renders}\n"
    tex = edit(base_tex, item, item * 45)
    rep = compiled(tex, base_tex, corpus, tmp_path)
    assert rep.pages >= 2
    assert any("must be exactly 1" in e for e in rep.errors)
    assert not rep.ok


@needs_latex
def test_three_line_bullet_fails(base_tex, corpus, tmp_path):
    long = (LONG + ", ") * 3 + "with 330+ pytest tests"
    tex = edit(base_tex, "{Built a Python/FastAPI service with 18 REST endpoints that answers access questions for 3 accounts}",
               "{" + long + "}")
    rep = compiled(tex, base_tex, corpus, tmp_path)
    assert any("Bullet runs 3 lines" in e or "Bullet runs 4 lines" in e for e in rep.errors), rep.render()


@needs_latex
def test_orphan_last_line_fails(base_tex, corpus, tmp_path):
    # Grow a one-line bullet until its second line holds only one or two words.
    target = "{Built a Python/FastAPI service with 18 REST endpoints that answers access questions for 3 accounts}"
    for extra in ["and keeps it consistent", "and keeps answers consistent", "and keeps every answer consistent",
                  "and keeps each answer fully consistent", "and keeps each of the answers consistent",
                  "so access answers stay consistent", "so every answer stays consistent"]:
        tex = edit(base_tex, target, target[:-1] + " " + extra + "}")
        rep = compiled(tex, base_tex, corpus, tmp_path, name=f"o{len(extra)}")
        if any("Orphan line" in e for e in rep.errors):
            return
    pytest.fail("no variant produced an orphan line; the fixture's line width changed")


@needs_latex
def test_tilde_in_pdf_text_fails(base_tex, corpus, tmp_path):
    tex = edit(base_tex, "for 10,796 messages", r"for \textasciitilde 10,796 messages")
    rep = compiled(tex, base_tex, corpus, tmp_path)
    assert any('"~"' in e for e in rep.errors)


@needs_latex
def test_keyword_coverage_is_reported(base_tex, corpus, tmp_path):
    rep = checks.check_resume(base_tex, base_tex, corpus, [], tmp_path / "b", "k", keywords=["Python", "Go", "Rust"])
    assert rep.coverage == (2, 3)
    assert any("Rust" in w for w in rep.warnings)


@needs_latex
def test_cover_letter_compiles_and_fits_one_page(corpus, tmp_path):
    from test_traceability import GOOD_BODY
    from conftest import FIXTURE_DATA
    template = (FIXTURE_DATA / "cover_letter_template.tex").read_text(encoding="utf-8")
    rep = checks.check_cover(GOOD_BODY, "Examplecorp", template, corpus, [], tmp_path, "cl", when="December 1, 2026")
    assert rep.compiled and rep.pages == 1 and rep.ok, rep.render()


def test_missing_latex_is_reported_not_raised(base_tex, tmp_path):
    rep = checks.compile_tex(base_tex, tmp_path, "x", latex_cmd="definitely-not-a-latex")
    assert not rep.compiled and "not found on PATH" in rep.latex_error


# ------------------------------------------------------------------ fake PDF (no LaTeX)
class FakePage:
    def __init__(self, lines):
        self.lines = lines

    def extract_text_lines(self, strip=True, x_tolerance=1.5):
        return self.lines

    def extract_text(self, x_tolerance=1.5):
        return "\n".join(l["text"] for l in self.lines)


class FakePDF:
    def __init__(self, pages):
        self.pages = pages

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


HEADER = ["Ryan Phan", "+1 (555) 555-0100 | candidate@example.com", "Education",
          "Example University Aug 2025 – May 2027", "Experience", "GoFundMe May 2026 – Aug 2026",
          "Example Startup Jun 2025 – Aug 2025"]


def run_fake(monkeypatch, tmp_path, body_lines, pages=1):
    lines, top = [], 0.0
    for t in HEADER:
        lines.append({"text": t, "x0": 40.0, "top": top})
        top += 12
    for x0, t in body_lines:
        lines.append({"text": t, "x0": x0, "top": top})
        top += 11
    lines += [{"text": "Technical Skills", "x0": 40.0, "top": top + 12},
              {"text": "Languages: Python, Go", "x0": 40.0, "top": top + 24}]
    monkeypatch.setattr(checks.pdfplumber, "open", lambda p: FakePDF([FakePage(lines)] * pages))
    pdf = tmp_path / "fake.pdf"
    pdf.write_bytes(b"%PDF-1.4 tiny")
    rep = checks.Report(compiled=True, pdf_path=pdf)
    checks.pdf_checks(rep)
    return rep


def test_fake_two_line_bullet_is_fine(monkeypatch, tmp_path):
    rep = run_fake(monkeypatch, tmp_path, [(50.0, "• Built a service that answers access questions for all"),
                                           (58.6, "three accounts and stays consistent under load")])
    assert rep.errors == []


def test_fake_three_line_bullet_and_orphan(monkeypatch, tmp_path):
    rep = run_fake(monkeypatch, tmp_path, [
        (50.0, "• First bullet line one"), (58.6, "line two of the first bullet"), (58.6, "and line three"),
        (50.0, "• Second bullet"), (58.6, "orphan"),
    ])
    assert any("Bullet runs 3 lines" in e for e in rep.errors)
    assert any("Orphan line" in e and "orphan" in e for e in rep.errors)


def test_fake_short_last_line_is_only_a_warning(monkeypatch, tmp_path):
    rep = run_fake(monkeypatch, tmp_path, [(50.0, "• A bullet that wraps"), (58.6, "onto three short words")])
    assert not any("Orphan" in e for e in rep.errors)
    assert any("Short last line" in w for w in rep.warnings)


def test_fake_two_pages_fails(monkeypatch, tmp_path):
    rep = run_fake(monkeypatch, tmp_path, [], pages=2)
    assert any("2 pages" in e for e in rep.errors)


def test_fake_glued_words(monkeypatch, tmp_path):
    rep = run_fake(monkeypatch, tmp_path, [(50.0, "• Builtaservicethatanswersaccessquestions quickly")])
    assert any("words run together" in e for e in rep.errors)


def test_fake_wrapped_skills_line(monkeypatch, tmp_path):
    page = FakePage([{"text": t, "x0": 40.0, "top": i * 12.0} for i, t in enumerate(
        HEADER + ["Technical Skills", "Languages: Python, Go, SQL, Java,", "C, JavaScript"])])
    monkeypatch.setattr(checks.pdfplumber, "open", lambda p: FakePDF([page]))
    pdf = tmp_path / "fake.pdf"
    pdf.write_bytes(b"%PDF-1.4 tiny")
    rep = checks.Report(compiled=True, pdf_path=pdf)
    checks.pdf_checks(rep)
    assert any('leaving "C, JavaScript" alone' in e for e in rep.errors)


def test_ats_checks_need_name_contact_and_headers():
    rep = checks.Report(text="Someone Else\nno contact here\nSkills\n")
    checks.ats_checks(rep)
    joined = " ".join(rep.errors)
    assert "isn't the name" in joined and "no email" in joined and "no phone" in joined
    assert "'Education'" in joined and "'Experience'" in joined


# ------------------------------------------------------------------ character-count guess vs the PDF
LONG_BULLET = "Built " + "a service that answers access questions " * 6
GUESS = "likely 3 lines"


def check_long_bullet(monkeypatch, tmp_path, base_tex, corpus, pdf_lines):
    """check_resume on a resume with a bullet over 235 characters; pdf_lines None means there is no PDF."""
    tex = edit(base_tex, "{Built a Python/FastAPI service with 18 REST endpoints that answers access questions for 3 accounts}",
               "{" + LONG_BULLET + "}")
    pdf = tmp_path / "fake.pdf"
    pdf.write_bytes(b"%PDF-1.4 tiny")
    rep = checks.Report(compiled=True, pages=1, pdf_path=pdf) if pdf_lines else checks.Report(latex_error="no LaTeX")
    monkeypatch.setattr(checks, "compile_tex", lambda *a: rep)
    if pdf_lines:
        lines = [{"text": t, "x0": 58.6 if i else 50.0, "top": i * 11.0} for i, t in enumerate(pdf_lines)]
        monkeypatch.setattr(checks.pdfplumber, "open", lambda p: FakePDF([FakePage(lines)]))
    return compiled(tex, base_tex, corpus, tmp_path)


def test_long_bullet_on_two_pdf_lines_is_not_warned(monkeypatch, tmp_path, base_tex, corpus):
    rep = check_long_bullet(monkeypatch, tmp_path, base_tex, corpus,
                            ["• Built a service that answers access questions", "and keeps every answer consistent for all"])
    assert not any(GUESS in w for w in rep.warnings)
    assert not any("Bullet runs" in e for e in rep.errors)


def test_long_bullet_on_three_pdf_lines_still_fails(monkeypatch, tmp_path, base_tex, corpus):
    rep = check_long_bullet(monkeypatch, tmp_path, base_tex, corpus,
                            ["• Built a service that answers", "access questions and keeps every", "answer consistent for all accounts"])
    assert any("Bullet runs 3 lines" in e for e in rep.errors)
    assert not any(GUESS in w for w in rep.warnings)


def test_long_bullet_without_a_pdf_is_still_warned(monkeypatch, tmp_path, base_tex, corpus):
    rep = check_long_bullet(monkeypatch, tmp_path, base_tex, corpus, None)
    assert any(GUESS in w for w in rep.warnings)


def test_fake_two_word_last_line_is_an_orphan(monkeypatch, tmp_path):
    rep = run_fake(monkeypatch, tmp_path, [(50.0, "• A bullet that wraps"), (58.6, "two words")])
    assert any("Orphan line (last line has only 2 word(s)" in e for e in rep.errors)


@pytest.mark.parametrize("size, too_big", [(2_500_000, False), (2_500_001, True)])
def test_pdf_size_limit(tmp_path, size, too_big):
    pdf = tmp_path / "big.pdf"
    pdf.write_bytes(b"0" * size)
    rep = checks.Report(pdf_path=pdf)
    checks.ats_checks(rep)
    assert any("over 2.5 MB" in e for e in rep.errors) == too_big
