"""Deal-breaker scan of a posting: plain pattern matching on this PC, no Claude, no local model.

hard = a clear disqualifier for a May 2027 B.A. new grad (2+ years required, MS/PhD required, an active security
       clearance required). Autopilot and prep skip these before any tailoring.
soft = worth a look before applying (citizenship or export-control wording, a graduation or start window that may
       not fit, fully in-office or relocation, "currently enrolled"). Shown in the runner and in APPLY_KIT.md.

The scan errs toward soft: anything in a "preferred / nice to have" section, or softened by "or equivalent",
"including internships", "preferred", etc. is never hard, and years in a posting titled new grad are only a warning.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
            "ten": 10}
NUM = r"(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)"
YEARS = re.compile(rf"(?<![\d.$])(?:minimum of |at least |min\.? )?{NUM}\s*(?:\+|\s*plus\b)?\s*(?:\(\d+\)\s*)?"
                   rf"(?:(?:-|–|to)\s*{NUM}\s*\+?\s*)?(?:or\s+(?:fewer|less)\s+)?(?:years?|yrs?)\b(?=([^.;\n]{{0,90}}))", re.I)
EXPERIENCE = re.compile(r"experience|industry|professional|working|worked|work\b|hands-on", re.I)
# "5+ years in data engineering", "2+ years building APIs": years without the word "experience". They count in a list or
# under a requirements heading, where a company doesn't talk about itself.
DOING = re.compile(r"^\s*(?:of |spent )?(?:in|as an?|with|on|across|doing|\w+ing)\b", re.I)
# Years that studying, internships or own projects can stand in for.
STUDY = re.compile(r"\bintern(ship)?s?\b|academic|coursework|(high|grad(uate)?) school|in lieu of (a |the )?degree|substitut|"
                   r"(personal|side|own|school|class|course|academic|university|open[- ]source) projects?|\bor (a |an )?"
                   r"(master|m\.?s\b|phd|advanced|graduate)|(master|m\.s\.|ph\.?d|graduate degree)[^.]{0,40}\bor\b", re.I)
BOTH_DEGREES = re.compile(r"\b(?:bachelor|B\.?S|B\.?A)[.'’s]*(?: degree)?\s*(?:,|/|or|and/or)+\s*(?:a )?(?:master|M\.?S|graduate)[.'’s]*", re.I)
FOR_OTHERS = re.compile(r"^\W*(for )?(experienced|senior|mid[- ]level) (hires|candidates|professionals)", re.I)
NO_STUDY = re.compile(r"\b(excluding|excludes?|exclusive of|not (including|counting)|do(es)? not (include|count)|beyond|outside( of)?|"
                      r"other than|post|after|non)[- ]+(your |any |of )?(intern|academic|coursework|graduat|school)", re.I)
WISH = re.compile(r"prefer|nice[- ]to[- ]have|bonus|\ba plus\b|\bideally\b|desir", re.I)
SCREEN_VERSION = 4  # raise it when scan() changes what it skips: saved postings are then read again (findjobs.check_postings)
NEW_GRAD_TEXT = re.compile(r"new[- ]?(college )?grad|recent(ly)? grad|university grad|graduating|class of 20|early[- ]career|entry[- ]level|"
                           r"\b0\s*(-|–|to)\s*[1-3]\+? years", re.I)
# Numbers that aren't a requirement: a maximum, the length of a degree, someone else's experience, time at the company.
# "not less than 2 years" is a minimum. A maximum can also be a sign, or follow the number ("2 years or less").
MAXIMUM = re.compile(r"(?:\b(?:up to|(?<!\bnot )(?<!\bno )(?:less|fewer) than|under|no more than|at most|maximum(?: of)?|"
                     r"within)\s+|(?:<=?|≤)\s*)$", re.I)
OR_LESS_AFTER = re.compile(r"\s*or\s+(?:less|fewer)\b", re.I)
OR_LESS_INSIDE = re.compile(r"\bor\s+(?:fewer|less)\s+(?:years?|yrs?)$", re.I)
# "0-3 years (2+ years ... for P2)": the figure in parentheses is what another level asks for.
FROM_ZERO = re.compile(r"(?<![\d.])0\s*(?:-|–|to)\s*[1-3]\s*\+?\s*(?:years?|yrs?)\b", re.I)
FOR_LEVEL = re.compile(r"\bfor\s+(?:(?-i:[A-Z]\d|I{2,3}|IV|VI{0,3}|IX|X)|level\s+2)\s*$", re.I)
DEGREE_LENGTH = re.compile(r"^\s*(college |university |bachelor'?s )?degree\b", re.I)
SOMEONE_ELSE = re.compile(r"\b(team averages|mentor with|manager with)\s+$", re.I)
AFTER = re.compile(r"\bafter\s+$", re.I)
AT_COMPANY = re.compile(r"^\s*(of )?(working |service )?(here|with us|with the company|at the company|at our company)\b", re.I)
# "ideally" after the years, with words still to come, describes the field: "5+ years, ideally in robotics".
FIELD_IDEALLY = re.compile(r"\bideally\b(?=\W*\w)", re.I)
BSC = r"\bB\.?(?:Sc|Eng|Tech)\b"  # BSc, B.Sc, BEng, B.Eng, BTech, B.Tech
# A bachelor's degree offered instead of the years: "bachelor's ... or N years", "N years ... or a bachelor's".
BACH = rf"(?:{BSC}|\bbachelor(?:'?s)?|\bB\.?S\b|\bB\.S\.|\bB\.?A\b|\bundergraduate degree)"
DEGREE_OR = re.compile(rf"{BACH}(?P<between>[^;]{{0,80}}?)\bor\s+(?:(?:have|has|a|an|minimum of|at least)\s+)*$", re.I)
OR_DEGREE = re.compile(rf"\bor\s+(?:(?:a|an|the|relevant|related)\s+)*{BACH}", re.I)
# "a BA or BS", "a master's or bachelor's": that "or" picks between degrees, not between a degree and the years.
DEGREE_END = re.compile(rf"(?:{BACH}|\bmaster(?:'?s)?|\bM\.?S\.?|\bph\.?d\.?)(?: degree)?[,\s]*$", re.I)
OWN_YEARS = re.compile(rf"\b{NUM}\s*\+?\s*(?:years?|yrs?)\b(?!\s+(?:college |university )?degree)", re.I)
COMPANY = re.compile(r"\b(since|founded|history|our|we|we've|we have|vest(s|ed|ing)?)\b.{0,60}$", re.I)
NOT_REQUIREMENT = re.compile(r"\b(over|more than|for|since|founded|history|our|we've|we have)\b.{0,25}$", re.I)

ADV_DEGREE = re.compile(r"master'?s|\bM\.S\.|\bMS (degree|in)\b|\bMS ?/ ?Ph\.?D|\bMS or Ph\.?D|\bPh\.? ?D\b|doctora", re.I)
BACHELOR = re.compile(rf"{BSC}|bachelor|\bB\.?S\b|\bB\.S\.|\bB\.?A\b|\bBS/|undergrad|or equivalent", re.I)
REQUIRED_WORD = re.compile(r"\brequire|\bmust\b|\bminimum\b|\bneed\b", re.I)
DEGREE_SOFT = re.compile(r"encourag|welcome|prefer|\bplus\b|bonus|nice|ideal|desir|or equivalent|or related experience", re.I)

CLEARANCE = re.compile(r"TS/SCI|top secret|secret clearance|security clearance|\bpolygraph|clearance (is )?required", re.I)
CLEAR_OBTAIN = re.compile(r"(able|ability) to (obtain|get|acquire)|eligib|obtain(ing)? and maintain|be granted", re.I)
CLEAR_HAVE = re.compile(r"active|current|must (have|hold|possess)|required|requires|hold an?|possess", re.I)
# A clearance that is only wished for. The wish word must follow it directly: "preferred" elsewhere in the line often
# belongs to another item.
CLEAR_WISHED = re.compile(r"(?:\b(?:(?:active|current|security|secret|top[- ]secret|top|government|U\.?S\.?|DoD|TS/SCI)"
                          r"[\s/-]+)*clearance|\bTS/SCI|\btop[- ]secret)"
                          r"(?:\s+(?:is|would be|strongly|highly))*\s+(?:preferred|desired|a plus|a bonus|nice[- ]to[- ]have)\b"
                          r"(?:,?\s*but not required)?", re.I)

OTHERS_HOLD = re.compile(r"\b(users|customers|clients)\s+(who|that|with|have|hold|holding|require)\b"
                         r"(?:(?!\byou\b)[^,;]){0,40}?clearance", re.I)
NEEDLESS = (r"(?:(?:an?|active|current|security|secret|top|government)\s+)*(?:clearance|master'?s|M\.?S\.?|ph\.? ?d\.?|"
            r"doctorate|advanced degree|graduate degree)(?:\s+degree)?")
NOT_NEEDED = re.compile(rf"(?:\bno\s+{NEEDLESS}(?:\s*(?:/|\bor\b)\s*{NEEDLESS})*\s+(?:is\s+)?(?:required|needed|necessary)|"
                        rf"\b{NEEDLESS}(?:\s*(?:/|\bor\b)\s*{NEEDLESS})*\s+(?:is\s+|are\s+)?not\s+(?:required|needed|necessary))"
                        r"(?!\w)", re.I)

CITIZEN = re.compile(r"U\.?S\.? citizen|United States citizen|US person|U\.S\. person|\bITAR\b|export control|"
                     r"green card holder", re.I)
GRAD = re.compile(r"graduat|class of|conferred|degree (completion|by)|completed? (your|a|their) degree|"
                  r"start date|start(ing)? (in|on|between|by)|begin(ning)? (in|on|between)|program starts", re.I)
YEAR = re.compile(r"\b20(2[4-9])\b")
MONTH = (r"(jan(uary)?|feb(ruary)?|mar(ch)?|apr(il)?|may|june?|july?|aug(ust)?|sep(t(ember)?)?|oct(ober)?|"
         r"nov(ember)?|dec(ember)?|spring|summer|fall|winter|autumn)")
MONTH_NUM = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10,
             "nov": 11, "dec": 12, "spr": 5, "sum": 6, "fal": 9, "aut": 9, "win": 1}
MONTH_YEAR = re.compile(rf"\b{MONTH}\.?\s*(?:of\s*)?'?(20)?(2[4-9])\b", re.I)
OFFICE = re.compile(r"(5|five) days (a|per|each) week|fully (on-?site|in[- ]office|in[- ]person)|100% (on-?site|in[- ]office)|"
                    r"in[- ]office (5|five) days|no remote", re.I)
RELOCATE = re.compile(r"must (be (willing|able) to )?relocate|relocation (is )?required", re.I)
ENROLLED = re.compile(r"currently enrolled|return(ing)? to (school|your studies)|must be (a )?current(ly)? (student|enrolled)|"
                      r"remaining (semester|quarter)", re.I)
NEW_GRAD_TITLE = re.compile(r"new grad|new college|university grad|graduate|early career|entry|junior|associate|"
                            r"\b(I|1)\b|20(26|27)", re.I)

# Text aimed at AI readers, and policies against AI-written answers (patterns from alecswang/please-hire-me, MIT).
CANARY = [re.compile(p, re.I) for p in [
    r"\bif\s+you\s+(are|'re)\s+an?\s+(ai|a\.i\.|llm|large\s+language\s+model|language\s+model|chatbot|bot|chatgpt|gpt|"
    r"claude|automated\s+\w+|agent|assistant)\b",
    r"\b(ai|llm|language\s+model|chatgpt|assistant)s?\b[^.\n]{0,40}\b(must|should|please)\s+(include|mention|use|add|write|say|respond)\b",
    r"\bignore\s+(all\s+|any\s+)?(previous|prior|above)\s+instructions\b"]]
NO_AI = [re.compile(p, re.I) for p in [
    r"\b(do\s+not|don't|please\s+don't|please\s+do\s+not|must\s+not|may\s+not)\s+use\s+(any\s+)?(ai|a\.i\.|chatgpt|llms?|"
    r"generative\s+ai|ai\s+(tools|assistance|assistants))\b",
    r"\bwithout\s+(the\s+)?(use|help)\s+of\s+(ai|chatgpt|llms?|generative\s+ai)\b",
    r"\b(no|not)\s+ai[- ](generated|written|assisted)\b",
    r"\bai[- ](generated|written)\s+(answers|responses|applications|essays)\s+(will|are|may)\b"]]
CANARY_WORD = re.compile(r"\b(include|use|mention|add|say|write)\s+(the\s+)?(word|phrase|term|string|code)s?\s+"
                         r"[\"'\u201c\u2018]([^\"'\u201d\u2019]{1,40})[\"'\u201d\u2019]", re.I)
NOT_NEW_GRAD = re.compile(r"not (a role )?(for|open to) (interns|internships|new grad|new college|recent grad)|"
                          r"no new grad|post-?graduation (work )?experience", re.I)
SENIOR_PHRASE = re.compile(r"this is a senior|senior[, ]+production|staff[- ]level|proven track record|"
                           r"\bexpert (in|level)\b", re.I)


def ai_flags(text: str) -> tuple[bool, bool, list[str]]:
    """(canary found, no-AI policy found, canary words) for a posting or form."""
    canary = any(p.search(text) for p in CANARY)
    no_ai = any(p.search(text) for p in NO_AI)
    words = [m.group(4).strip() for m in CANARY_WORD.finditer(text)] if canary else []
    return canary, no_ai, words


PREFERRED_HEAD = re.compile(r"prefer|nice[- ]to[- ]have|bonus|plus|ideal|desired|stand out|extra credit|"
                            r"would be great|it'?s great if|we'?d love", re.I)
# "The ideal candidate will have:", "We'd love to hear from you if you have:" are how some companies write "Requirements".
IDEAL_HEAD = re.compile(r"ideal candidate|love to hear from you if|(might|may|will|you'?ll) (thrive|be a (good|great|strong) fit|do well)", re.I)
REQUIRED_HEAD = re.compile(r"minimum|basic|required|requirement|qualification|what you('ll)? (need|bring)|"
                           r"must[- ]have|you have|about you|who you are|you should have|what we('re)? look", re.I)


@dataclass
class Screen:
    hard: list[tuple[str, str]] = field(default_factory=list)
    soft: list[tuple[str, str]] = field(default_factory=list)

    def add(self, kind: str, label: str, evidence: str) -> None:
        bucket = self.hard if kind == "hard" else self.soft
        if label not in [l for l, _ in self.hard + self.soft]:
            bucket.append((label, re.sub(r"\s+", " ", evidence).strip()[:160]))

    def lines(self) -> list[str]:
        return ([f"SKIP-WORTHY: {l} -- \"{e}\"" for l, e in self.hard]
                + [f"Check: {l} -- \"{e}\"" for l, e in self.soft])


def _num(s: str | None) -> int | None:
    if not s:
        return None
    return int(s) if s.isdigit() else WORD_NUM.get(s.lower())


def _sections(text: str):
    """Yield (section, sentence, in a list). section: 'required', 'preferred', or 'other' (from the nearest heading)."""
    section = "other"
    for raw in text.splitlines():
        line = raw.strip().strip("*#:-•· ").strip()
        if not line:
            continue
        words = line.split()
        bullet = raw.strip()[:1] in "-*•·–"
        if not bullet and len(line) <= 70 and len(words) <= 9 and not line.endswith((".", ",")):
            if IDEAL_HEAD.search(line):
                section = "required"
            elif PREFERRED_HEAD.search(line):
                section = "preferred"
            elif REQUIRED_HEAD.search(line):
                section = "required"
            elif len(words) <= 5 and line[:1].isupper() and not re.search(r"\d", line):
                section = "other"  # e.g. "Benefits", "About us", "What you'll do"
        for sent in re.split(r"(?<=[.;!?])(?<![A-Z]\.)(?<!e\.g\.)(?<!i\.e\.)(?<!etc\.)\s+", line):
            yield section, sent, bullet


def _month(m: re.Match) -> tuple[int, int]:
    return 2000 + int(m.group(m.lastindex)), MONTH_NUM.get(m.group(1)[:3].lower(), 6)


def _other_level(before: str, after: str) -> bool:
    """The years stand in their own parentheses, "... for P2)", after a range that starts at 0."""
    opened, closed = re.search(r"\([^()]*$", before), re.match(r"([^()]*)\)", after)
    return bool(opened and closed and FOR_LEVEL.search(closed.group(1)) and FROM_ZERO.search(before[: opened.start()]))


def _not_a_requirement(before: str, tail: str, asked: bool = False) -> bool:
    """asked: the line stands in a list or under a requirements heading, so "more than 3 years" is a demand there."""
    company = COMPANY.search(before) if asked else NOT_REQUIREMENT.search(before)
    return bool(company or MAXIMUM.search(before) or SOMEONE_ELSE.search(before)
                or DEGREE_LENGTH.search(tail) or (AFTER.search(before) and AT_COMPANY.search(tail)))


def _wish(before: str, after: str) -> bool:
    """These years themselves are only wished for: not "2+ years of experience, with 5 years preferred"."""
    after = FIELD_IDEALLY.sub("", after)
    own = re.split(r"[,;(]", after, maxsplit=1)
    rest = re.match(r"\s*(?:strongly |highly )?(?:preferred|desired|ideally|a plus|nice)", own[1], re.I) if len(own) > 1 else None
    return bool(WISH.search(re.split(r"[,;]", before)[-1]) or WISH.search(own[0]) or rest)


def _can_apply_anyway(lo: int, before: str, after: str, sent: str) -> bool:
    """Something a new grad has counts instead of these years, or they are only a wish."""
    study = STUDY.search(BOTH_DEGREES.sub("a bachelor's", sent)) and not NO_STUDY.search(sent)
    return bool(study or _wish(before, after) or _degree_instead(before, after) or (lo <= 2 and "equivalent" in after.lower()))


def _degree_instead(before: str, after: str) -> bool:
    """A bachelor's alone is offered in place of these years (not "a BS plus 3 years")."""
    m = DEGREE_OR.search(before)
    if m and not OWN_YEARS.search(m.group("between")):
        return True
    return any(not DEGREE_END.search(after[: m.start()]) and not OWN_YEARS.search(after[m.end():])
               for m in OR_DEGREE.finditer(after))


def for_new_grads(text: str) -> bool:
    """The posting itself speaks to new grads. Its first lines are left out: they hold the title from the job list."""
    body = re.split(r"\n\s*\n", text.strip(), maxsplit=2)[-1]
    return bool(NEW_GRAD_TEXT.search(body))


def scan(text: str, title: str = "") -> Screen:
    s = Screen()
    new_grad = bool(NEW_GRAD_TITLE.search(title or ""))
    said_so = bool(NEW_GRAD_TEXT.search(text))  # job lists put "New Grad" on titles whose posting asks for years
    for section, sent, bullet in _sections(text):
        preferred = section == "preferred"
        # Years of experience
        for m in YEARS.finditer(sent):
            lo, tail = _num(m.group(1)), m.group(3) or ""
            before, after = sent[: m.start()], sent[m.end():]
            asked = section == "required" or bullet or bool(re.search(r"\byou(['’]ve| have| are|['’]re)\b", before, re.I))
            if lo is None or lo == 0 or lo > 12 or not (EXPERIENCE.search(tail + before[-60 if asked else -30:]) or (asked and DOING.search(tail))):
                continue
            if _not_a_requirement(before, tail, asked) or FOR_OTHERS.search(sent):
                continue
            if OR_LESS_AFTER.match(tail) or OR_LESS_INSIDE.search(m.group(0)):
                continue
            label = f"{lo}+ years of experience"
            if _other_level(before, after):
                s.add("soft", f"{label} ({'preferred' if preferred else 'mentioned'})", sent)
                continue
            optional = _can_apply_anyway(lo, before, after, sent)
            if lo >= 2 and not preferred and not optional and not (new_grad and (lo == 2 or said_so)):
                s.add("hard", f"{label} required", sent)
            elif lo >= 2:
                s.add("soft", f"{label} ({'preferred' if preferred else 'mentioned'})", sent)
            elif not preferred and not optional:
                s.add("soft", f"{label} (internships usually count)", sent)
        # Advanced degree and clearance, minus anything the sentence says is not needed
        needed = NOT_NEEDED.sub(" ", sent)
        if ADV_DEGREE.search(needed) and not BACHELOR.search(sent):
            if not preferred and not DEGREE_SOFT.search(sent) and (section == "required" or REQUIRED_WORD.search(needed)):
                s.add("hard", "MS/PhD required", sent)
            elif not preferred and REQUIRED_WORD.search(needed) and not DEGREE_SOFT.search(sent):
                s.add("soft", "advanced degree mentioned", sent)
        if CLEARANCE.search(needed):
            needed = CLEAR_WISHED.sub(" ", needed)
            if not CLEARANCE.search(needed):
                s.add("soft", "security clearance mentioned", sent)
            elif CLEAR_OBTAIN.search(needed):
                s.add("soft", "must be able to get a security clearance (usually U.S. citizens only)", sent)
            elif CLEAR_HAVE.search(needed) and not preferred and not OTHERS_HOLD.search(needed):
                s.add("hard", "active security clearance required", sent)
            else:
                s.add("soft", "security clearance mentioned", sent)
        if CITIZEN.search(sent):
            s.add("soft", "U.S. citizenship / export-control wording", sent)
        # Graduation and start windows
        if GRAD.search(sent) and YEAR.search(sent):
            dates = [_month(m) for m in MONTH_YEAR.finditer(sent)]
            years = sorted({2000 + int(y) for y in YEAR.findall(sent)})
            if re.search(r"start|begin|program starts", sent, re.I) and dates and all(d < (2027, 6) for d in dates):
                s.add("soft", "start date before June 2027", sent)
            elif re.search(r"graduat|class of|conferred|complet", sent, re.I):
                latest = max(dates) if dates else (years[-1], 12)
                if latest < (2027, 5):
                    s.add("soft", "graduation window may end before May 2027", sent)
                elif years[0] > 2027:
                    s.add("hard", "only for students who graduate after 2027", sent)
        if OFFICE.search(sent):
            s.add("soft", "fully in-office", sent)
        if RELOCATE.search(sent):
            s.add("soft", "relocation required", sent)
        if ENROLLED.search(sent):
            s.add("soft", "requires being enrolled (internship-style)", sent)
        if NOT_NEW_GRAD.search(sent) and not re.search(r"\bor\b|equivalent|internship(s)? count", sent, re.I):
            (s.add("hard", "not open to new grads", sent) if re.search(r"not (a role )?(for|open to)|no new grad", sent, re.I)
             else s.add("soft", "asks for experience after graduation", sent))
        if SENIOR_PHRASE.search(sent) and not preferred:
            s.add("soft", "seniority language", sent)
        for p in CANARY:
            if p.search(sent):
                s.add("soft", "AI canary: the posting plants instructions for AI readers; write the free-text answers "
                      "yourself", sent)
        for p in NO_AI:
            if p.search(sent):
                s.add("soft", "no-AI policy: write the free-text answers and cover letter yourself", sent)
    return s


PAY = re.compile(r"\$\s?\d{2,3}(?:,\d{3})+(?:\.\d+)?\s*(?:-|–|to)\s*\$?\s?\d{2,3}(?:,\d{3})+(?:\.\d+)?|"
                 r"\$\s?\d{2,3}(?:\.\d+)?\s?[kK]\s*(?:-|–|to)\s*\$?\s?\d{2,3}(?:\.\d+)?\s?[kK]|"
                 r"\$\s?\d{2,3}(?:\.\d{2})?\s*(?:-|–|to)\s*\$?\s?\d{2,3}(?:\.\d{2})?\s*(?:/|per\s+)\s*(?:hr|hour)", re.I)


def pay_range(text: str) -> str:
    """The posted pay range, if the posting has one (California requires it)."""
    m = PAY.search(text or "")
    return re.sub(r"\s+", " ", m.group(0)).strip() if m else ""
