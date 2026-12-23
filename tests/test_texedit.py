"""set_bullets keeps each bullet under its own entry, once."""

from __future__ import annotations

import pytest

from resume_tools import texedit


def bullets(tex: str, eid: str) -> list[str]:
    return next([texedit.plain(b) for _, b in e.bullets] for e in texedit.entries(tex) if e.id == eid)


def test_another_entrys_bullet_is_left_out(base_tex):
    out, problems = texedit.set_bullets(base_tex, {"E1": ["P1.1"]})
    assert out == base_tex
    assert "bullet P1.1 belongs to P1, not E1; left out" in problems


def test_repeated_id_prints_once(base_tex):
    out, problems = texedit.set_bullets(base_tex, {"E1": ["E1.1", "E1.1"]})
    assert bullets(out, "E1") == bullets(base_tex, "E1")[:1]
    assert problems == ["bullet E1.1 is used twice in E1; second use left out"]


@pytest.mark.parametrize("items", [["text"], [], ["E1.1"]])
def test_unknown_entry_is_reported(base_tex, items):
    out, problems = texedit.set_bullets(base_tex, {"E9": items})
    assert out == base_tex
    assert problems == ["unknown entry E9"]


def test_unknown_id_keeps_its_message_and_the_entry(base_tex):
    out, problems = texedit.set_bullets(base_tex, {"E1": ["E7.1"]})
    assert out == base_tex
    assert problems == ["unknown bullet id E7.1", "E1 would have no bullets; kept as it was"]


def test_reorder_drop_and_new_text(base_tex):
    old = bullets(base_tex, "E1")
    out, problems = texedit.set_bullets(base_tex, {"E1": ["E1.2", "New text", "E1.1"], "E2": ["Other text"]})
    assert problems == []
    assert bullets(out, "E1") == [old[1], "New text", old[0]]
    out, problems = texedit.set_bullets(base_tex, {"E1": ["E1.2"]})
    assert problems == []
    assert bullets(out, "E1") == [old[1]]
