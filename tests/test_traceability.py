"""Fact traceability: nothing on a resume or cover letter that the experience bank doesn't support."""

from __future__ import annotations

import pytest

from resume_tools import checks, writer
from resume_tools.data import claimable

from conftest import edit, source_report


# ------------------------------------------------------------------ the bank's "true" text
def test_claimable_drops_do_not_claim_and_todo_sections(bank):
    true = claimable(bank)
    assert "330+ pytest tests" in true
    assert "42 ms" not in true            # under **Do not claim**
    assert "Kubernetes" not in true       # under **Do not claim**
    assert "777" not in true              # under **TODO**
    assert "Spark, Kafka, AWS" not in true  # under ## Not true for me
    assert "Earliest start date" not in true  # under ## Demographics


def test_claimable_resumes_after_the_skipped_section(bank):
    # The Projects section comes after a Do-not-claim and a TODO block; it must still count.
    assert "10,796 messages" in claimable(bank)


def test_claimable_keeps_table_rows_but_drops_inline_todo_lines():
    bank = "- Built X\n- TODO: confirm the 99 users\n| Languages | Python | todo list app |\n"
    true = claimable(bank)
    assert "Built X" in true and "| Languages | Python" in true
    assert "99 users" not in true


# ------------------------------------------------------------------ source checks
def test_base_resume_passes_its_own_source_checks(base_tex, corpus):
    rep = source_report(base_tex, base_tex, corpus)
    assert rep.errors == []


def test_invented_number_is_an_error(base_tex, corpus):
    tex = edit(base_tex, "18 REST endpoints", "25 REST endpoints")
    rep = source_report(tex, base_tex, corpus)
    assert any("Numbers not found" in e and "'25'" in e for e in rep.errors)


def test_number_only_in_do_not_claim_is_still_invented(bank):
    # 42 appears in the bank, but only under Do not claim, so it can't back a resume claim.
    true = claimable(bank)
    rep = checks.Report()
    tex = r"\begin{document}\section{Experience}\resumeItem{Served pages in 42 ms}" + "\n" + r"\end{document}"
    checks.source_checks(rep, tex, tex.replace("42", "1"), true, [])
    assert any("Numbers not found" in e and "42" in e for e in rep.errors)


@pytest.mark.parametrize("claim,number", [
    ("for 2000 accounts", "2000"),
    ("for 2,048 accounts", "2048"),
    ("for 3 accounts in 2031", "2031"),
])
def test_an_invented_number_that_looks_like_a_year_is_an_error(base_tex, corpus, claim, number):
    rep = source_report(edit(base_tex, "for 3 accounts", claim), base_tex, corpus)
    assert any("Numbers not found" in e and f"'{number}'" in e for e in rep.errors)


@pytest.mark.parametrize("date", ["May 2031", "Sept. 2031", "september 2031", "Fall 2031"])
def test_a_year_in_a_date_is_not_a_number_error(base_tex, corpus, date):
    rep = source_report(edit(base_tex, "for 3 accounts", f"for 3 accounts since {date}"), base_tex, corpus)
    assert not any("Numbers not found" in e for e in rep.errors)


def test_a_year_the_bank_has_passes_anywhere():
    assert checks.unsupported_numbers("in 2031, for 2,031 users", "Founded in 2031") == []


def test_a_comma_between_a_month_and_a_number_is_not_a_date():
    assert checks.unsupported_numbers("In May, 2000 users joined", "") == ["2000"]


@pytest.mark.parametrize("text", ["Spring 2026", "spring of 2027", "spring semester", "the spring quarter",
                                  "Spring term"])
def test_a_season_is_not_the_spring_framework(text):
    assert checks.unknown_tools(text, "") == []


@pytest.mark.parametrize("text,tool", [("Spring Boot", "spring"), ("built with Spring", "spring"),
                                       ("swift", "swift"), ("Spring terminal", "spring")])
def test_other_uses_are_still_tools(text, tool):
    assert checks.unknown_tools(text, "") == [tool]


def test_a_season_in_the_bank_does_not_back_the_framework():
    assert checks.unknown_tools("Spring Boot", "spring 2026") == ["spring"]


def test_a_form_answer_may_name_a_spring_start():
    assert writer.claim_problems("I can start in spring 2027.", "Graduating May 2027", "") == []


def test_skill_not_in_bank_is_an_error(base_tex, corpus):
    tex = edit(base_tex, "{: PostgreSQL, pytest, React}", "{: PostgreSQL, pytest, React, Terraform}")
    rep = source_report(tex, base_tex, corpus)
    assert any("Skills not found" in e and "Terraform" in e for e in rep.errors)


def test_skill_inside_parentheses_is_checked_too(base_tex, corpus):
    tex = edit(base_tex, "{: Python, Go, SQL, JavaScript}", "{: Python (asyncio, Cython), Go, SQL, JavaScript}")
    rep = source_report(tex, base_tex, corpus)
    assert any("Skills not found" in e and "Cython" in e for e in rep.errors)


def test_common_tool_missing_from_bank_is_blocked_anywhere_on_the_page(base_tex, corpus):
    tex = edit(base_tex, "using memoization", "using Redis and memoization")
    rep = source_report(tex, base_tex, corpus)
    assert any('not in the bank: "redis"' in e for e in rep.errors)


def test_forbidden_term_is_blocked(base_tex, corpus):
    tex = edit(base_tex, "with one recursive SQL query", "with one recursive Spark query")
    rep = source_report(tex, base_tex, corpus)
    assert any('Forbidden term on resume: "Spark"' in e for e in rep.errors)


def test_forbidden_term_matches_whole_words_only(base_tex, corpus):
    # "AWS" must not fire on "laws" or "draws".
    tex = edit(base_tex, "draggable widgets", "draggable widgets that follow the laws of layout")
    rep = source_report(tex, base_tex, corpus)
    assert not any("Forbidden term" in e for e in rep.errors)


# ------------------------------------------------------------------ hard formatting rules in the source
def test_preamble_change_is_an_error(base_tex, corpus):
    tex = edit(base_tex, r"\addtolength{\textheight}{1.0in}", r"\addtolength{\textheight}{1.4in}")
    rep = source_report(tex, base_tex, corpus)
    assert any("preamble" in e for e in rep.errors)


def test_preamble_comment_change_is_allowed(base_tex, corpus):
    tex = edit(base_tex, "% Adjust margins", "% Adjust margins (tailored copy)")
    assert source_report(tex, base_tex, corpus).errors == []


def test_gofundme_must_lead_experience(base_tex, corpus):
    first = "    \\resumeSubheading\n      {Data Platform Intern}"
    second = "    \\resumeSubheading\n      {Software Intern}"
    a = base_tex.index(first)
    b = base_tex.index(second)
    end = base_tex.index("  \\resumeSubHeadingListEnd", b)
    swapped = base_tex[:a] + base_tex[b:end] + base_tex[a:b] + base_tex[end:]
    rep = source_report(swapped, base_tex, corpus)
    assert any("GoFundMe must be the first entry" in e for e in rep.errors)


def test_cs161_heading_may_not_link_a_repo(base_tex, corpus):
    tex = edit(base_tex, r"(CS 161)} $|$ \emph{Go}}",
               r"(CS 161)} $|$ \emph{Go} $|$ \href{https://github.com/example/fs}{\underline{GitHub}}}")
    rep = source_report(tex, base_tex, corpus)
    assert any("CS 161" in e for e in rep.errors)


def test_gpa_and_tilde_are_errors(base_tex, corpus):
    tex = edit(base_tex, "B.A. in Computer Science}", "B.A. in Computer Science, GPA 3.9}")
    tex = edit(tex, "for 10,796 messages", "for ~10,796 messages")
    errors = source_report(tex, base_tex, corpus).errors
    assert any("GPA" in e for e in errors)
    assert any('"~"' in e for e in errors)


def test_nonstandard_section_is_an_error(base_tex, corpus):
    tex = edit(base_tex, r"\section{Projects}", r"\section{Side Quests}")
    rep = source_report(tex, base_tex, corpus)
    assert any("Non-standard section" in e and "Side Quests" in e for e in rep.errors)


def test_missing_required_section_is_an_error(base_tex, corpus):
    tex = edit(base_tex, r"\section{Education}", r"\section{Leadership}")
    rep = source_report(tex, base_tex, corpus)
    assert "Missing required section: Education." in rep.errors


def test_keyword_stuffing_is_a_warning(base_tex, corpus):
    tex = edit(base_tex, "using memoization to cut re-renders", "in Python, Python, Python, and Python")
    rep = source_report(tex, base_tex, corpus, keywords=["Python"])
    assert any('"Python" appears' in w for w in rep.warnings)


# ------------------------------------------------------------------ style checks
def test_style_checks_flag_buzzwords_weak_openers_and_em_dashes(base_tex):
    tex = edit(base_tex, "Developed a React dashboard", "Helped build a seamless React dashboard --- fast")
    rep = checks.Report()
    checks.style_checks(rep, tex)
    joined = " ".join(rep.warnings)
    assert "seamless" in joined
    assert "weak openers" in joined
    assert "Em dash" in joined


def test_skill_terms_parse_every_skills_line(base_tex):
    assert checks.skill_terms(base_tex) == ["Python", "Go", "SQL", "JavaScript", "Docker", "GitHub Actions CI/CD",
                                            "Linux", "Git", "PostgreSQL", "pytest", "React"]


# ------------------------------------------------------------------ cover letters (no LaTeX needed for these)
TEMPLATE = (r"\documentclass{article}\begin{document}%%DATE%% %%RECIPIENT%% %%GREETING%% %%BODY%%\end{document}")
GOOD_BODY = ("Examplecorp's backend team moves data between PostgreSQL and REST APIs, the same work I did at "
             "GoFundMe, where I built a Python/FastAPI service with 18 REST endpoints across 3 accounts.\n\n"
             "I cut permission lookups from hours to seconds with one recursive SQL query and wrote 330+ pytest "
             "tests, so I care about correctness as much as speed.\n\n"
             "I would like to bring that to Examplecorp's new grad team next June.")


def cover(body, tmp_path, company="Examplecorp", corpus=""):
    return checks.check_cover(body, company, TEMPLATE, corpus, ["Spark"], tmp_path, "cl", latex_cmd="no-such-latex")


def test_clean_cover_letter_has_no_errors(tmp_path, corpus):
    assert cover(GOOD_BODY, tmp_path, corpus=corpus).errors == []


def test_cover_letter_invented_number_and_forbidden_term(tmp_path, corpus):
    body = GOOD_BODY.replace("330+", "900+") + "\n\nI also know Spark."
    errors = cover(body, tmp_path, corpus=corpus).errors
    assert any("Numbers not found" in e and "900" in e for e in errors)
    assert any('Forbidden term in the letter: "Spark"' in e for e in errors)


def test_cover_letter_cliches_placeholders_and_company_name(tmp_path, corpus):
    body = "I am writing to express my interest. [Company] is my dream job. " * 3
    errors = cover(body, tmp_path, corpus=corpus).errors
    assert any("cliche" in e for e in errors)
    assert any("Placeholder" in e for e in errors)
    assert any("never names Examplecorp" in e for e in errors)


def test_cover_letter_length_limits(tmp_path, corpus):
    long = " ".join(["Examplecorp"] + ["word"] * 260)
    assert any("hard limit 250" in e for e in cover(long, tmp_path, corpus=corpus).errors)
    medium = " ".join(["Examplecorp"] + ["word"] * 210)
    rep = cover(medium, tmp_path, corpus=corpus)
    assert not any("hard limit" in e for e in rep.errors)
    assert any("aim for under 200" in w for w in rep.warnings)


def test_a_letter_may_repeat_the_postings_year_but_not_invent_one(tmp_path, corpus):
    def numbers(body):
        rep = checks.check_cover(body, "Examplecorp", TEMPLATE, corpus, [], tmp_path, "cl", latex_cmd="no-such-latex",
                                 posting="Examplecorp's 2031 new grad program.")
        return [e for e in rep.errors if "Numbers not found" in e]

    assert numbers(GOOD_BODY + " I want to join your 2031 new grad program.") == []
    assert "'2032'" in numbers(GOOD_BODY + " I want to join your 2032 new grad program.")[0]


def test_a_letter_naming_a_tool_from_neither_the_bank_nor_the_posting_fails(tmp_path, corpus):
    def tools(extra, posting=""):
        rep = checks.check_cover(GOOD_BODY + extra, "Examplecorp", TEMPLATE, corpus, [], tmp_path, "cl",
                                 latex_cmd="no-such-latex", posting=posting)
        return [e for e in rep.errors if "Tools not in" in e]

    assert "terraform" in tools(" I run Terraform daily.")[0]
    assert tools(" Your Terraform work interests me.", posting="Examplecorp uses Terraform.") == []
    assert tools(" I use PostgreSQL and React.") == []


def test_render_cover_escapes_latex_specials():
    tex = checks.render_cover(TEMPLATE, 'Saved 50% & "more" for $0_x', "Acme")
    assert r"50\% \& ``more'' for \$0\_x" in tex
    assert "Acme Hiring Team" in tex


@pytest.mark.parametrize("gpa", ["GPA 3.9", "GPA: 3.9", "3.9 GPA"])
def test_gpa_is_refused_however_it_is_written(base_tex, corpus, gpa):
    tex = edit(base_tex, "B.A. in Computer Science}", "B.A. in Computer Science, " + gpa + "}")
    assert "GPA appears on the resume. Remove it." in source_report(tex, base_tex, corpus).errors
