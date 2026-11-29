"""Cold email to a hiring manager: the company's email domain and the usual address formats (no paid lookup).

Most companies use one of a handful of formats (first.last@, first@, flast@). Ryan sends to the most likely one; a
bounce costs nothing, and the LinkedIn note in the draft is the fallback.
"""

from __future__ import annotations

import re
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
    # Prefer a domain that contains the company's name.
    for d, how in cands:
        if key and key[:6] in d.replace("-", "").replace(".", ""):
            return _registrable(d), how
    return (f"{key}.com" if key else ""), "guess"


def email_guesses(name: str, domain: str) -> list[str]:
    parts = [p for p in re.sub(r"[^A-Za-z\s-]", "", name or "").lower().replace("-", " ").split() if p]
    if not parts or not domain:
        return []
    first, last = parts[0], parts[-1] if len(parts) > 1 else ""
    forms = [f"{first}.{last}", f"{first}", f"{first[0]}{last}", f"{first}_{last}",
             f"{first}{last}"] if last else [first]
    seen, out = set(), []
    for f in forms:
        if f and f not in seen:
            seen.add(f)
            out.append(f"{f}@{domain}")
    return out
