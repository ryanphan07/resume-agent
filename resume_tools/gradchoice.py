"""Which of a form's graduation choices holds the graduation month: a range ("May - August 2027"), a term
("Spring 2027"), a month or a year. Anything not understood completely is left out, never guessed."""

from __future__ import annotations

import re

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
_SPANS = {**{m: (i, i) for i, m in enumerate(MONTHS, 1)}, **{m[:3]: (i, i) for i, m in enumerate(MONTHS, 1)},
          "sept": (9, 9), "spring": (1, 5), "summer": (6, 8), "fall": (9, 12), "autumn": (9, 12), "winter": (1, 2)}
_RANGE = {"-", "to", "through", "thru", "until"}
_FILLER = set("graduating graduation graduate graduates class of expected in semester term quarter the i will year "
              "between and or".split())
_UPTO = r"\bon or before\b|\b(or|and) (earlier|before|prior|sooner)\b|\bno later than\b|\bby\b|\bup to\b"
_ONWARD = r"\bon or after\b|\b(or|and) (later|after|beyond|onwards?)\b|\bno earlier than\b|\bonwards?\b|\+"
_BEFORE = r"\b(before|prior to|earlier than)\b"
_AFTER = r"\b(after|later than)\b"
OPEN = 10 ** 6  # an end that isn't given


def spans(text: str) -> list[tuple[int, int]]:
    """The months a choice covers, as (first, last) pairs of year * 12 + month - 1. [] when it isn't understood."""
    s = re.sub(r"[–—]", "-", (text or "").lower()).replace("’", "").replace("'", "")
    s = re.sub(r"\b(0?[1-9]|1[0-2]) ?/ ?(20\d\d)\b", lambda m: f"{MONTHS[int(m[1]) - 1]} {m[2]}", s)
    edge = ""
    for kind, pattern in (("upto", _UPTO), ("onward", _ONWARD), ("before", _BEFORE), ("after", _AFTER)):
        s, n = re.subn(pattern, " ", s)
        if n:
            if edge:
                return []
            edge = kind
    between = bool(re.search(r"\bbetween\b", s))
    parts: list[list] = []  # [first month, last month, year or None, joined to the one before as a range]
    joined = False
    for tok in re.findall(r"[a-z]+|\d+|[^\sa-z\d]", s):
        if tok in _SPANS:
            parts.append([*_SPANS[tok], None, joined])
            joined = False
        elif re.fullmatch(r"20\d\d", tok):
            waiting = [p for p in parts if p[2] is None]
            if not waiting:
                parts.append([1, 12, int(tok), joined])
                joined = False
                continue
            waiting[-1][2] = int(tok)
            for p, later in zip(waiting[-2::-1], waiting[::-1]):  # "December - May 2027" starts the year before
                p[2] = later[2] - (p[0] > later[0])
        elif tok in _RANGE or (between and tok == "and"):
            joined = True
        elif tok.isalpha() and tok not in _FILLER or tok.isdecimal():
            return []
    if not parts or any(p[2] is None for p in parts):
        return []
    out: list[tuple[int, int]] = []
    for first, last, year, to in parts:
        lo, hi = year * 12 + first - 1, year * 12 + last - 1
        if to and out:
            out[-1] = (out[-1][0], hi)
        else:
            out.append((lo, hi))
    if edge:
        if len(out) != 1:
            return []
        lo, hi = out[0]
        out = [{"upto": (-OPEN, hi), "before": (-OPEN, lo - 1), "onward": (lo, OPEN), "after": (hi + 1, OPEN)}[edge]]
    return out if all(lo <= hi for lo, hi in out) else []


def choose_graduation(options: list[str], grad: str = "May 2027") -> tuple[str | None, str]:
    """(the choice that holds `grad`, "") or (None, why it is left open). Of several, one that lies inside
    all the others wins; else it is left open. (None, "") when no option reads as a date at all."""
    target = spans(grad)[0][0]
    read = [(o, s) for o in options if o and (s := spans(o))]
    holds = [(sum(min(hi - lo, OPEN) + 1 for lo, hi in s), o) for o, s in read
             if any(lo <= target <= hi for lo, hi in s)]
    if holds:
        narrowest = min(w for w, _ in holds)
        best = list(dict.fromkeys(o for w, o in holds if w == narrowest))
        # "May 2027" next to "Spring 2027" says the same more exactly. "January - May" next to "May - August" doesn't.
        inside = spans(best[0])
        if not all(any(a <= lo and hi <= b for a, b in spans(o)) for _, o in holds for lo, hi in inside):
            best = []
        return (best[0], "") if len(best) == 1 else (None, f"more than one choice includes {grad}")
    if not read:
        return None, ""
    nearest = min(read, key=lambda x: min(max(lo - target, target - hi) for lo, hi in x[1]))[0]
    return None, f'no choice includes {grad}; the nearest was "{nearest}"'
