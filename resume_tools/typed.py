"""Answers Ryan typed or chose himself on an application form, offered to him for later forms (no AI).

The userscript sends what he put in a field that was empty, or changed after the agent filled it, when he clicks Submit
or the next step. The local server keeps it in memory (autofill.STATE.typed) until the application is recorded. Then
keep() writes down the ones a saved line could answer next time, and the board asks him which to save. Nothing reaches
data/application_answers.md without his click.

Never kept: private numbers, dates of birth and signatures (PRIVATE, which the userscript also gets, so they don't leave
the page), agreements, written answers, and fields about a past job, a school or another person.
"""
from __future__ import annotations

import json
import re
from datetime import date

from .autofill import (CONTACT, EDUCATION_BLOCK, ESSAY, FACTS, NOT_ESSAY, NOT_HIS_BLOCK, RULES, _first, answer_key, choose, for_job,
                       his_to_write, profile, value_for)
from .store import write_atomic

# JavaScript reads this pattern too: plain groups only. Matched against the lowercased question.
PRIVATE = (r"\bssn\b|social security|passport|driver.{0,3}s? licen|licen[cs]e (number|no|#)|\bbank|routing|account (number|no|#)|credit card|"
           r"card number|\bcvv\b|password|passcode|\bpin\b|date of birth|birth ?da(te|y)|\bdob\b|when were you born|signature|\bsign(ed)?\b|"
           r"initials|today.{0,3}s date|^date\b|tax id|\bitin\b|alien (number|registration)|a-number|verification code|security code|"
           r"one.?time")
AGREES = re.compile(r"arbitrat|\bagree|acknowledg|certif|attest|consent|waiv|background (check|investigation|screen)|drug|privacy|"
                    r"terms (of|and)|\bsms\b|text messag|marketing|i (have read|understand|confirm)", re.I)
LONGEST, KEPT = 200, 60  # characters of an answer; offers on the list


def path(cfg):
    return cfg.jobs_dir / "typed_answers.json"


def offers(cfg) -> list[dict]:
    """What waits for his yes: {q, a, type, options, company, date, was}."""
    try:
        d = json.loads(path(cfg).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [x for x in d if isinstance(x, dict) and x.get("q") and x.get("a")] if isinstance(d, list) else []


def write(cfg, rows: list[dict]) -> None:
    write_atomic(path(cfg), json.dumps(rows[-KEPT:], indent=1, ensure_ascii=False))


def clean(x) -> dict | None:
    """One item from the page with only what is used, or None when it is nothing to keep."""
    if not isinstance(x, dict):
        return None
    text = lambda v, n: " ".join(str(v or "").split())[:n]
    q, a = text(x.get("label"), 1000), " ".join(str(x.get("value") or "").split())
    signs = re.search(r"signature", str(x.get("name") or ""), re.I)  # Lever's box is labelled only "Name"
    if not q or not a or signs or re.search(PRIVATE, q.lower()) or x.get("type") in ("file", "checkbox"):
        return None
    listed = lambda key: [text(v, 300) for v in x[key] if v] if isinstance(x.get(key), list) else []
    every = listed("options")
    options = every[:300] + ([a] if a in every[300:] else [])  # what he picked stays, however long the list
    return {"q": q, "a": a[:4000], "type": text(x.get("type"), 20), "options": options, "sections": listed("sections")[:300]}


def _rule_key(q: str) -> str:
    return next((key for pat, key, unless in RULES if re.search(pat, q, re.I) and not (unless and re.search(unless, q, re.I))), "")


def _same(a: str, b: str) -> bool:
    plain = lambda s: re.sub(r"[\W_]+", " ", s.lower()).strip()
    return plain(a) == plain(b)


def offer(cfg, job, x: dict, answers: list[tuple[str, str]] | None = None) -> dict | None:
    """The offer for one thing he typed, or None: a form already gets it, or a saved line would not bring it back."""
    from .cli import saved_answers
    q, a, options = x["q"], x["a"], x["options"]
    key = answer_key(q)
    if (not key or len(a) > LONGEST or len(re.findall(r"[^\W_]+", q)) < 2 or AGREES.search(q)
            or any(NOT_HIS_BLOCK.fullmatch(s) or EDUCATION_BLOCK.fullmatch(s) for s in x["sections"])
            or _rule_key(q) in CONTACT | FACTS
            or (x["type"] in ("text", "textarea") and not his_to_write(q)
                and (x["type"] == "textarea" or (len(q) > 25 and ESSAY.search(q) and not NOT_ESSAY.search(q))))):
        return None
    answers = saved_answers(cfg) if answers is None else answers
    gives = lambda lines: value_for(q, for_job(profile(cfg, lines), job), lines, True)
    brings = lambda got: bool(got) and (_same(got, a) or bool(options) and choose(options, got) == a)
    old = next((v for k, v in answers if k.lower() == key.lower()), "")
    if brings(gives(answers)) or not brings(gives([(k, v) for k, v in answers if k.lower() != key.lower()] + [(key, a)])):
        return None
    return {"q": q, "a": a, "type": x["type"], "options": options, "company": job.company, "date": date.today().isoformat(),
            **({"was": _first(old)} if old else {})}


def keep(cfg, job, items: list[dict]) -> int:
    """After an application is recorded: how many of these wait for his yes now."""
    found = [o for x in items if (o := offer(cfg, job, x))]
    if found:
        new = {answer_key(o["q"]).lower() for o in found}
        write(cfg, [o for o in offers(cfg) if answer_key(o["q"]).lower() not in new] + found)
    return len(found)


def drop(cfg, q: str) -> None:
    write(cfg, [o for o in offers(cfg) if o["q"] != q])
