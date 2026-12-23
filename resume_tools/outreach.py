"""Cold email to a hiring manager: the company's email domain and the usual address formats (no paid lookup).

Most companies use one of a handful of formats (first.last@, first@, flast@). Ryan sends to the most likely one; a
bounce costs nothing, and the LinkedIn note in the draft is the fallback.
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlparse

from .data import company_key

ATS_HOSTS = re.compile(r"greenhouse|lever\.co|ashbyhq|workday|myworkdayjobs|icims|smartrecruiters|jobvite|oraclecloud|"
                       r"successfactors|taleo|eightfold|rippling|bamboohr|workable|breezy|linkedin|indeed|simplify|"
                       r"github|google\.com/about|gmail|outlook|yahoo|hotmail|example|sentry|w3\.org|schema\.org", re.I)


def _registrable(host: str) -> str:
    parts = host.lower().split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "ac") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])

# What companies add to their name to get a domain: acmelabs.com, withpersona.com.
_NAME_ENDINGS = ("", "ai", "hq", "inc", "app", "labs", "tech", "corp", "group", "io")
_NAME_STARTS = ("get", "with", "join", "try", "use", "go")


def _is_company_domain(company: str, domain: str) -> bool:
    """Is this the company's own domain? Whole names only, so Meta is not metabase.com and Box is not dropbox.com."""
    label = _registrable(domain).split(".")[0].replace("-", "")
    words = re.findall(r"[a-z0-9]+", re.sub(r"\(.*?\)|~~", "", (company or "").lower()))
    names = {company_key(company), "".join(words), "".join(words[1:] if words[:1] == ["the"] else words)}
    if words[-1:] == ["ai"]:
        names |= {n[:-2] for n in names if n.endswith("ai") and len(n) >= 6}  # Scale AI is scale.com
    return any(label in [n + e for e in _NAME_ENDINGS] + [s + n for s in _NAME_STARTS] for n in names if n)


def company_domain(company: str, posting: str = "", url: str = "") -> tuple[str, str]:
    """(domain, how it was found). 'how' is 'posting email', 'posting link', 'job link', or 'guess'."""
    key = company_key(company)
    cands = []
    for m in re.finditer(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})", posting or ""):
        d = m.group(1).lower()
        if not ATS_HOSTS.search(d):
            cands.append((d, "posting email"))
    for m in re.finditer(r"https?://([A-Za-z0-9.-]+\.[A-Za-z]{2,})", posting or ""):
        d = _registrable(m.group(1))
        if not ATS_HOSTS.search(d):
            cands.append((d, "posting link"))
    host = urlparse(url or "").netloc
    if host and not ATS_HOSTS.search(host):
        cands.append((_registrable(host), "job link"))
    # Only a domain that is the company's name counts; anything else is a guess.
    for d, how in cands:
        if _is_company_domain(company, d):
            return _registrable(d), how
    return (f"{key}.com" if key else ""), "guess"


_TITLES = {"dr", "prof", "mr", "mrs", "ms", "mx"}
_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "phd", "mba"}
_PARTICLES = {"van", "von", "der", "den", "de", "da", "di", "del", "della", "la", "le", "bin", "al"}
# Letters that NFKD leaves whole.
_UNSPLIT = str.maketrans({"ø": "o", "ł": "l", "đ": "d", "ß": "ss", "æ": "ae", "œ": "oe"})


def _name_words(name: str) -> list[str]:
    """The name's words in lowercase, without accents, titles, degrees, or bracketed text. Hyphens stay."""
    s = unicodedata.normalize("NFKD", (name or "").lower().translate(_UNSPLIT))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s).split(",")[0]
    words = []
    for w in s.split():
        w = "".join(c for c in w.replace("\u2010", "-") if c.isalpha() or c == "-").strip("-")
        if w:
            words.append(w)
    while words and words[0] in _TITLES:
        words.pop(0)
    while words and words[-1] in _SUFFIXES:
        words.pop()
    return words


def email_guesses(name: str, domain: str) -> list[str]:
    """Likely addresses, best first. Empty when the name cannot be written in a-z: a wrong address is worse."""
    words = _name_words(name)
    if len(words) == 1:
        words = words[0].split("-")
    if not words or not domain:
        return []
    first = words[0].split("-")[0]
    lasts = []
    if len(words) > 1:
        pieces = [p for p in words[-1].split("-") if p]
        start = len(words) - 1
        while start > 1 and words[start - 1] in _PARTICLES:
            start -= 1
        joined = "".join(pieces)
        lasts = ["".join(words[start:-1]) + joined, joined, "-".join(pieces), pieces[-1]]
    if not all(re.fullmatch(r"[a-z-]+", w) for w in [first, *lasts]):
        return []
    forms = [f"{first}.{last}" for last in lasts] + [first]
    if lasts:
        last = lasts[0]
        forms += [f"{first[0]}{last}", f"{first}_{last}", f"{first}{last}"]
    return [f"{f}@{domain}" for f in dict.fromkeys(forms)]
