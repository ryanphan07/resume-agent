"""What Claude sees of the bank: small, the same for every task, and without losing a rule."""
from resume_tools import bankview, cli, coach, formcheck, oneshot, tailor, writer

FILLER = "\n".join(f"- Filler fact number {n} about gardening, soil and watering cans in long words." for n in range(300))
BANK = f"""# Experience Bank

## Experience
### Portal | Intern | 2026
**What it was:** An access portal.
**Facts / Metrics**
- Cut review time from hours to seconds.
**Do not claim**
- Never say it was in production.

## Projects
### Chess Lab | Solo | 2026
**What it is:** Tilt research.
**Facts / Metrics: streaming**
- Kafka consumers replay 1,200 messages a second after a crash.
{FILLER}
**Tools:** Go, Kafka
**Bullet variants**
- Built a Kafka pipeline.
**Do not claim**
- Never say strangers use it.
**Interview story: the outage**
- The database went away and the tracker kept its place.

### Board | Solo | 2026
**Use rule:** record only for now. Keep it off resumes.
**Facts / Metrics**
{FILLER}

## Demographics/Misc
- Private line.
"""


def test_the_core_keeps_every_rule_and_drops_the_long_facts():
    core, rest = bankview.split(BANK)
    assert len(core) < len(BANK) / 5
    for kept in ("Never say it was in production", "Never say strangers use it", "Built a Kafka pipeline", "Go, Kafka",
                 "Cut review time", "record only for now"):
        assert kept in core
    assert "Private line" not in core and "Filler fact number 7 " not in core
    assert any("1,200 messages" in fact for _, _, fact in rest)
    assert not any(title == "Board" for title, _, _ in rest), "an entry that stays off resumes is never offered to one"


def test_facts_that_fit_the_posting_are_picked_and_the_others_are_not():
    got = bankview.facts_for(BANK, "You run Kafka consumers and handle a database outage", room=400)
    assert "1,200 messages" in got and "kept its place" in got and "[Chess Lab: Facts / Metrics: streaming]" in got
    assert len(got) < 600
    assert bankview.facts_for(BANK, "zzz qqq") == ""


def test_every_kind_of_task_uses_one_file(cfg):
    (cfg.data_dir / "experience_bank.md").write_text(BANK, encoding="utf-8")
    assert tailor.system_file(cfg) == writer._system_file(cfg) == bankview.system_file(cfg)
    text = bankview.system_file(cfg).read_text(encoding="utf-8")
    for rules in (tailor.RULES, writer.RULES, coach.RULES):
        assert rules in text
    before = bankview.system_file(cfg).stat().st_mtime_ns
    assert bankview.system_file(cfg).stat().st_mtime_ns == before, "an unchanged file keeps the cache"


def test_a_coach_task_gets_the_shared_file_and_a_guide_the_whole_bank(cfg, monkeypatch):
    (cfg.data_dir / "experience_bank.md").write_text(BANK, encoding="utf-8")
    used = []
    monkeypatch.setattr(oneshot, "call", lambda claude, system, task, *a, **k: used.append(system.name) or "text")
    coach.linkedin(cfg, "claude", {})
    coach.stories(cfg, "claude", {})
    assert used == ["claude_system.md", "coach_system.md"]
    assert "Filler fact number 7 " in (cfg.jobs_dir / "coach_system.md").read_text(encoding="utf-8")


def test_the_outline_gives_the_lines_to_read():
    line = next(x for x in bankview.outline(BANK).splitlines() if "### Chess Lab" in x)
    first = int(line.split("-")[0])
    assert BANK.split("\n")[first - 1].startswith("### Chess Lab")


def test_a_fact_goes_under_its_entry_in_his_words():
    new = bankview.add_fact(BANK, "Portal | Intern | 2026", "  Served 40  people ", "2026-12-30")
    assert "- Cut review time from hours to seconds.\n- Served 40 people (Ryan, 2026-12-30)\n**Do not claim**" in new
    assert len(new.split("\n")) == len(BANK.split("\n")) + 1
    bare = bankview.add_fact("### A | x\n**What it is:** y\n\n### B | z\n", "A | x", "Did it", "2026-12-30")
    assert bare == "### A | x\n**What it is:** y\n\n**Facts / Metrics**\n- Did it (Ryan, 2026-12-30)\n\n### B | z\n"


def test_questions_that_ask_the_same_thing_are_one_group():
    same = ["Have you previously been employed at Affirm for any length of time?", "Are you a former CoreWeave employee?",
            "Are you currently a Twitch employee?", "Are you a current employee with Amazon or any Amazon subsidiary?"]
    assert {formcheck.alike(q) for q in same} == {"Did you work here before?"}
    for alone in ("Are you available to start immediately (within 1-2 weeks of job offer)?",
                  "Do you have, or expect to complete before your start date, a bachelor's degree?",
                  "Are you currently authorized to work for all employers in this country?"):
        assert formcheck.alike(alone) != "Did you work here before?" and "start" not in formcheck.alike(alone).lower()
    assert formcheck.alike("Have you ever worked with Kafka?") == ""
    assert formcheck.alike("Please review and acknowledge the Candidate Arbitration Agreement") == ""
    assert formcheck.alike("Are you subject to a non-competition agreement?") == "Are you bound by a non-compete?"


def test_night_calls_ask_for_the_short_cache():
    assert cli.BURST == ("CLAUDE_CODE_PROMPT_CACHE_TTL", "5m")
