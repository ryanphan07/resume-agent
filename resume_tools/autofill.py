"""Autofill: fills Greenhouse / Lever / Ashby application forms in your own browser, so all you do is review and click
Submit. No Claude for ordinary fields; written questions go to the writer (one short call, only when needed).

How it works:
- A userscript (Tampermonkey, in Edge) runs on application pages. It lists the form's fields and asks this PC's
  local server (127.0.0.1, only while kitpilot runs, with a secret token) what to put in each.
- The server matches each field to your saved answers (data/application_answers.md), picks dropdown and radio
  options, attaches the tailored resume (and cover letter) as files, and gets written answers from notes.md or the
  writer.
- The userscript fills everything it can, highlights what it couldn't in yellow, and shows a small panel. You review
  and click Submit. When the page confirms the submission, it tells kitpilot, which records it and opens the next job.

It never clicks Submit, never creates accounts or signs in, and never touches CAPTCHAs.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import queue
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import added
from .data import Config, load_project
from .gradchoice import choose_graduation
from .store import write_atomic

PORT = 8765
MAX_BODY = 16 * 1024 * 1024  # a Handshake batch holds at most 400 jobs, far below this
EVENTS: "queue.Queue[dict]" = queue.Queue()

STOP = set("a an the and or of to in for on at by with your you are is do does did will be this that what which please "
           "if any have has from as we our us it its can how".split())


US_STATES = dict(pair.split(":") for pair in (
    "AL:Alabama,AK:Alaska,AZ:Arizona,AR:Arkansas,CA:California,CO:Colorado,CT:Connecticut,DE:Delaware,"
    "DC:District of Columbia,FL:Florida,GA:Georgia,HI:Hawaii,ID:Idaho,IL:Illinois,IN:Indiana,IA:Iowa,KS:Kansas,"
    "KY:Kentucky,LA:Louisiana,ME:Maine,MD:Maryland,MA:Massachusetts,MI:Michigan,MN:Minnesota,MS:Mississippi,"
    "MO:Missouri,MT:Montana,NE:Nebraska,NV:Nevada,NH:New Hampshire,NJ:New Jersey,NM:New Mexico,NY:New York,"
    "NC:North Carolina,ND:North Dakota,OH:Ohio,OK:Oklahoma,OR:Oregon,PA:Pennsylvania,RI:Rhode Island,"
    "SC:South Carolina,SD:South Dakota,TN:Tennessee,TX:Texas,UT:Utah,VT:Vermont,VA:Virginia,WA:Washington,"
    "WV:West Virginia,WI:Wisconsin,WY:Wyoming").split(","))
# An upload called only this (the same list as uploadLabel in the userscript) could be the resume.
GENERIC_UPLOAD = {"", "attach", "upload", "upload file", "choose file", "browse", "select file", "drag and drop"}


def _country(location: str) -> str:
    """"United States" when the location ends in a state code (after a comma) or a state name, else empty."""
    last = location.split(",")[-1].strip()
    is_code = "," in location and last in US_STATES
    return "United States" if is_code or re.search(rf"\b({'|'.join(US_STATES.values())})$", location) else ""


def _state_name(location: str) -> str:
    """"California" for "Testville, CA" and "Testville, California", else empty."""
    last = location.split(",")[-1].strip() if "," in location else ""
    return US_STATES.get(last, last if last in US_STATES.values() else "")


# ------------------------------------------------------------------------------------------------ profile
def _first(s: str) -> str:
    return re.split(r"\s+\(|;|\. (?=[A-Z])", s.strip())[0].strip().rstrip(".")


def profile(cfg: Config, answers: list[tuple[str, str]] | None = None) -> dict:
    """Your standard answers, cleaned into plain values (from data/application_answers.md, or the given lines)."""
    from .cli import saved_answers
    lines = saved_answers(cfg) if answers is None else answers
    # A shortened long question is an answer to that question only: its words must not count as "gender" or "name".
    raw = {k.lower(): v for k, v in lines if not SHORT_REF.search(k)}
    get = lambda *keys: next((raw[k] for k in raw for key in keys if key in k), "")
    name = get("name")
    location = next((v for k, v in raw.items() if re.search(r"\blocation", k)), "")  # not "relocation"
    sponsor = next((v for k, v in raw.items() if "sponsorship" in k and "without" not in k), "")  # opposite question
    first = re.search(r"first:\s*([^,)]+)", name)
    last = re.search(r"last:\s*([^,)]+)", name)
    full = _first(name)
    p = {
        "full_name": full,
        "first_name": first.group(1).strip() if first else full.split()[0] if full else "",
        "last_name": last.group(1).strip() if last else full.split()[-1] if full else "",
        "email": _first(get("email")),
        "phone": (re.search(r"\+?\(?\d[\d ()+.-]{8,}\d", get("phone")) or re.search(r".*", "")).group(0).strip(),
        "location": _first(location),
        "city": _first(location).split(",")[0],
        "state": _state_name(_first(location)),
        "country": _country(_first(location)),
        "linkedin": _first(get("linkedin")),
        "github": _first(get("github")),
        "school": _first(get("school")),
        "degree": "Bachelor's",
        "discipline": "Computer Science",
        "grad": "May 2027", "grad_month": "May", "grad_year": "2027",
        "start": _first(get("earliest start", "start date")) or "June 2027",
        "authorized": _first(get("authorized to work", "work authorization")),
        "sponsorship": _first(sponsor),
        "gender": _first(get("gender")),
        "race": _first(get("race")),
        "hispanic": "No" if re.search(r"hispanic or latino:\s*no", get("race"), re.I) else "",
        "veteran": _first(get("veteran")),
        "disability": get("disability").strip(),
        "heard": _topic_answer("heard", lines),
        "sms": _first(get("sms")) or "No",
        "previously": _first(get("previously")) or "No",
        "gpa": re.search(r"\d\.\d+", get("gpa")).group(0) if re.search(r"\d\.\d+", get("gpa")) else "",
        "languages": _first(get("languages")) or "English",
    }
    p["website"] = p["github"]
    return p


# A built-in "No" (clearance, non-compete) is safe only when the question can be read one way. It goes to a question that
# starts by asking what he has or is bound by now, and not to one that also asks about citizenship, or turns it around.
NOT_PLAIN = r"citizen|\bever\b|\bnot\b(?! limited)|n['’]t\b|\bnever\b|\bfree (of|from)\b|\binactive\b|\bwithout\b|\bno longer\b"
HAS_CLEARANCE = (r"are you (currently )?an? ((current|active) )?(security )?clearance holder|"
                 r"(do you (currently |now |presently )?(have|hold|possess)|are you (currently )?(holding|in possession of)) "
                 r"((an?|any|active|current|valid|us|u\.s\.|government|federal|dod|doe|secret|top|ts|ts/sci|sci) )*"
                 r"(security )?clearance")
IS_BOUND = (r"(are you (currently |now |presently )?(still )?(subject to|bound by|a party to|party to|under|restricted by)|"
            r"do you (currently |now |presently )?have|have you (signed|entered into))\b")
# A label that asks about pay may mention graduates; one that asks for a month and a year wants the whole date.
PAY = r"salary|compensation|\bpay\b|\bwages?\b"
MONTH_AND_YEAR = r"month ?(and|&|/|,) ?year|year ?(and|&|/|,) ?month"
# The "how do you say it" questions: pronunciation, pronounce, pronounced.
SAY_IT = r"pronunc|pronounc"

# (label pattern, profile key or literal, wordings that look alike but ask something else); first match wins. Order
# matters (specific before general). A wrong match goes to an employer: when in doubt, leave the field for Ryan.
RULES = [
    (r"18 years|age of 18|at least 18", "literal:Yes",
     r"\bunder\b|younger|less than|below|months|weeks|credit|years of (\w+ ){0,2}experience|^if\b|"
     r"work(ing)?[ -](permits?|papers)"),
    (r"security clearance|active clearance", "literal:No",
     rf"^(?!{HAS_CLEARANCE})|{NOT_PLAIN}|obtain|eligib|willing|able to|level|which|what|\bget(ting)?\b|apply"),
    (r"non-?compete|non-?solicit", "literal:No",
     rf"^(?!{IS_BOUND})|{NOT_PLAIN}|\b(agree|sign|signing|willing|accept)\b|notice period|"
     r"\b(concerns?|questions?|objections?|issues?|problems?|experience)\b"),
    (r"(previously|ever) (been )?(employed|worked|interned) (for|at|by|here)\b|former employee|"
     r"current or former .{0,30}employee|worked (for|at) [^?]{1,40}\bbefore\b", "previously",
     r"\b(for|at|in) an? |government|military|applied|"
     # somebody he knows or a relative, not him ("the Acme family of companies" is an employer)
     r"\b(know|anyone|anybody|someone|somebody|relatives?|related to|family members?|your (immediate )?family|"
     r"your (spouse|partner))\b"),
    (r"how did you (first )?(hear|(learn|find out) (about|of)|find (this|us|our|out about))|how were you referred|"
     r"how you (first )?(heard|learned|found out) (about|of)|"
     r"where did you (first )?(hear|find|see|learn about)|^(referral |application |candidate )?source\b", "heard", r"\bcode\b"),
    (r"first (and|&) last", "full_name", SAY_IT),
    (r"\bfirst name|given name|legal first", "first_name", SAY_IT),
    (r"\blast name|family name|surname|legal last", "last_name", SAY_IT),
    (r"preferred (first )?name", "first_name", SAY_IT),
    (r"^(full )?name\b(?! of)|your name|legal name", "full_name", SAY_IT),
    (r"e-?mail", "email", r"experience|marketing"),
    (r"\bphone\b|telephone|\bmobile (number|phone)|^mobile\W*$", "phone", r"^country|^phone (country|code)|phone code|extension|device|type|screen|interview|"
     r"(consent|agree|opt[ -]?in|would you like|may we)\b.{0,80}(\bsms\b|text messag|\btexts?\b)"),
    (r"linkedin", "linkedin", r"experience|years"),
    (r"github", "github", r"experience|years|actions|copilot"),
    (r"website|portfolio|personal (site|url)|other (url|link)", "website", r"experience|years|password|\buid\b"),
    (r"sponsor|\bvisa\b", "sponsorship", ""),
    (r"authori[sz]ed|legally (able|eligible|permitted)|eligib(le|ility) to work|right to work|work authori", "authorized", r"remote"),
    (r"\bhispanic|\blatin", "hispanic", r"experience"), (r"\brace\b(?! condition)|ethnic", "race", r"experience"),
    (r"gender|\bsex\b", "gender", r"pronoun|transgender|pay gap|experience"),
    (r"veteran", "veteran", r"spouse|family|experience"),
    (r"disabilit", "disability", r"accommodat|experience|software|accessib"),
    (r"\bgpa\b|grade point", "gpa",  # the saved one is undergraduate
     r"high school|major|minimum|(?<!under[ -])\bgraduate\b|grad school|master|doctora|ph\.?d|\bmba\b"),
    (r"^(current )?(school|university|college|institution)\b|(school|university|college|institution) (name|attended)|"
     r"name of (your |the )?(school|university|college|institution)|educational? institution|"
     r"(which|what|your|current|most recent) (school|university|college|institution)\b|"
     r"(school|university|college|institution) (that )?you (attend|graduat)", "school",
     r"high school|major|degree|gpa|graduation|start|end date|school year|city|location|state|country|address"),
    (r"^(highest |current )?degree\b|(your|highest|current) (\w+ )?degree\b|(what|which) degree\b|type of degree|"
     r"degree (type|level|pursued|earned|program|name)|level of (education|degree)|education level", "degree",
     r"^to what|degree in\b|major|discipline|high school|obtained|completed|subject|field of study|"
     r"graduation (date|month|year)|date of graduation|\b(what|which) year\b|^when (did|do|will) you|\bgpa\b|grade point|"
     # asks for the date itself; "the degree you will have by your start date" still asks for the degree
     r"(?<!by your )(?<!of your )(?<!by the )\b(start|end)(ing)? (date|month|year)\b"),
    (r"^(academic |college |university )?(major|discipline)s?\b|field of study|area of study|did you major|"
     r"(your|declared|college|academic|university|undergraduate|intended) (major|discipline)\b|"
     r"degree (major|discipline)|major ?/ ?(minor|field)|your degree in\b", "discipline",
     r"project|challenge|accomplishment|achievement|contribution|high school|gpa"),
    (r"graduation month(?! ?(and|&|/))|month of graduation", "grad_month", rf"high school|{MONTH_AND_YEAR}|{PAY}"),
    (r"graduation year|year of graduation|class of|what year.*graduat", "grad_year",
     rf"high school|{MONTH_AND_YEAR}|{PAY}"),
    (r"\bgraduation\b|\bgraduat(e|ing)\b|expected (completion|grad)|\bgrad (date|year|month)", "grad",
     r"high school|\bgraduate (student|degree|school|program|course|research|studies)|"
     rf"post-?\s?graduat|(following|after) graduation|years of[^?]{{0,60}}experience|\bgpa\b|grade point|{PAY}"),
    (r"^((your|desired|preferred|earliest|anticipated|expected|available|potential|target|possible) )*start date\b|"
     r"earliest .{0,20}(start|available)|when (can|could|would|will) you (be (able|available) to )?(start|begin|join)|"
     r"when are you (able|available) to (start|begin|join)|date .{0,20}(available|can you) (to )?(start|begin)|"
     r"your start date|^availability( to start)?\W*$", "start",
     r"\b(month|year|current|previous)\b|education|school"),
    (r"text messag|\bsms\b", "sms", r"experience"),
    (r"languages? (do you |can you )?(speak|read)|languages? spoken|spoken languages?|^languages?\W*$|"
     r"languages are you fluent", "languages", ""),
    (r"^(which|what) (u\.?s\.? )?state\b.{0,40}\b(live|living|reside|residing|located|based)\b|^(current )?state of residence\W*$|"
     r"^(please )?(select|enter|choose|indicate) your (current )?state of residence\b",
     "state", r"\b(tax|legal|permanent|born|birth|school|university|work|plan|intend|will|would|licensed?|other|previous)\b"),
    (r"^city\W*$", "city", ""),
    (r"^country\W*$", "country", ""),
    (r"^(current |candidate )?(city|location)\b|(your|current) (city|location)\b|(city|location)[^?]{0,15}you (live|reside)|"
     r"where are you (currently )?(located|based|living)|where do you (currently )?(live|reside)", "location",
     r"prefer|\bof\b|applying|office|position|job|work"),
]
# About the applicant: never a yes/no question, and never about somebody else or a signature.
FACTS = {"first_name", "last_name", "full_name", "email", "phone", "location", "city", "state", "school", "degree", "discipline",
         "gpa", "grad", "grad_month", "grad_year", "start"}
CONTACT = {"first_name", "last_name", "full_name", "email", "phone", "location", "city", "linkedin", "github", "website"}
YES_NO = re.compile(r"^(do|does|did|are|is|am|was|were|have|has|will|would|can|could|may)\b", re.I)
SOMEONE_ELSE = re.compile(r"\breferr|\breference|emergency|recruiter|\bmanager|supervisor|parent|guardian|spouse|partner|"
                          r"employer|company|signature|\bsign\b|certif|attest", re.I)
# The heading of a block about a past job or another person, numbered or not: none of his own details go in it. Not a bare
# "Experience": that block can also hold the education fields and the resume upload.
NOT_HIS_BLOCK = re.compile(r"(work experience|work history|employment( history)?|professional experience|previous employment|"
                           r"(professional )?references?|emergency contacts?)( \d+)?", re.I)
# A block for one school: its dates are when he studied there, not when he can start a job.
EDUCATION_BLOCK = re.compile(r"education( \d+)?", re.I)
ESSAY_LEAD = re.compile(r"^(please )?(describe|why|explain|walk|tell us (about|why)|(give|share) (us )?an example)\b", re.I)
# Work authorization and sponsorship: the saved answers are about the US. No list of countries is ever complete, so
# these two questions are answered only when every word in them is known: a name of the United States, or a word such
# a question is asked with. Any other word may be a place, and the question is left for Ryan.
US_NAMED = re.compile(r"(?i:\bunited states( of america)?\b|\bu\.s\.(a\.)?|\busa\b|\bthe us\b)|\bUS\b")
PERMISSION_WORDS = frozenset(
    "etc from order extend renew h1b case employ "
    "a able about above an and answer any apply applying applicant application are as at authorised authorisation "
    "authorization authorized based basis be been begin behalf being but by can candidate company confirm continue "
    "continued correct could country currently do does don eligibility eligible employed employer employment ever file "
    "for form full future h b e f g i j l o tn opt cpt stem 1 1b 2 3 has have here hire hired i9 if immediately "
    "immigration in inc including indicate is it job join lawful lawfully legal legally limited location located may "
    "might must my need needed needing needs never new no not now obtain of offer on one opportunity or our permanent "
    "permit permitted please point position posted posting proof provide related require required requirement "
    "requirements requires requiring restriction restrictions right rights role s select so sponsor sponsored "
    "sponsoring sponsorship start status such support t that the this time to transfer true type unrestricted upon us "
    "verification verify visa we when where whether which will with without won work working would yes you your "
    "applied commence ie maintain re retain stated all employers"
    .split())
# Cities abroad that a job's location may give with a code that is also a US state's: "Berlin, DE", "Toronto, CA".
ABROAD = re.compile(r"\b(toronto|vancouver|montreal|waterloo|ottawa|london|dublin|berlin|munich|bangalore|bengaluru|"
                    r"hyderabad|pune|tel aviv|bogota|medellin)\b", re.I)


def _place_in_us(place: str) -> bool:
    from .findjobs import _place_score
    place = place.strip().replace("D.C.", "DC")
    if US_NAMED.search(place) or re.search(r"\b(NYC|New York City)$", place):
        return True
    if (ABROAD.search(place) and re.search(r",\s*(CA|CO|DE|IL|IN)$", place)
            and not re.search(r"\bDublin,\s*CA$", place)):
        return False
    return bool(_country(place) or _place_score(place))


def job_in_us(location: str) -> bool:
    """Whether every place the job lists is one we know to be in the United States."""
    places = [p for p in re.split(r"[;|/&]|\bor\b|\band\b", location or "") if p.strip()]
    return bool(places) and all(map(_place_in_us, places))


def job_in_ca(location: str) -> bool:
    """Whether every place the job lists is in California: where he said he would work in an office."""
    places = [p for p in re.split(r"[;|/&]|\bor\b|\band\b", location or "") if p.strip()]
    return bool(places) and all(re.search(r"(,\s*CA|\bCalifornia)\b(,? *(US|USA|United States))?\s*$", p.strip()) and not ABROAD.search(p)
                                for p in places)


# "(e.g. H1-B, TN, OPT or other visa type)" after the question: only examples of visas, when every word is one of these.
VISA_EXAMPLES = re.compile(r"\((?:(?:e\.? ?g|i\.? ?e|etc|for example|such as|like|h-?1-?b1?|h-?[1-4]|[ejlo]-?[1-4]|f-?1|tn|cpt|opt|stem|ead|green card|"
                           r"visas?|types?|status|or|and|any|other)\b[\s.,;:/]*)+\)", re.I)


def _asks_about_us(lab: str, company: str, job_us: bool) -> bool:
    """The question names the United States and no other place, or names no place and the job is in the US."""
    lab = VISA_EXAMPLES.sub(" ", lab)
    if company.strip():
        lab = re.sub(rf"(?<!\w){re.escape(company.strip())}(?!\w)", " ", lab, flags=re.I)
    rest, named = US_NAMED.subn(" ", lab)
    words = re.findall(r"[^\W_]+", rest.lower())
    return bool(named or job_us) and all(w in PERMISSION_WORDS for w in words)


WITHOUT = re.compile(r"(without|with no|(not|don['’]t) (require|need|requiring|needing|in need of)|no need for)\b[^.?!]{0,40}?(sponsor\w*|restrictions?|visa)"
                     r"(\W+sponsor\w*)?", re.I)
OTHER_VISA_QUESTION = re.compile(r"^(what|which)\b.*\b(visa|immigration|sponsorship|authori[sz]ation|eligibility)|restrict|expir|"
                                 r"temporar|permanent basis|permanently|been sponsored|"
                                 r"^(current )?(visa|immigration|work authori[sz]ation) (status|type|category)|"
                                 r"\b(hold|held|on) (an? )?([\w-]+ )?visa", re.I)
# A "not" that WITHOUT didn't account for, or "authorized ... and/or ... sponsorship": Yes and No can't be told apart.
NEGATED = re.compile(r"\b(not(?! limited)|never|no)\b|n['’]t\b", re.I)
TWO_PART = re.compile(r"(authori[sz]ed|eligible|right to work)\b.*(\band\b|\bor\b|\bbut\b|\?).*(sponsor|\bvisa\b)", re.I)
# A saved note to the agent, not something to type into the form.
NOT_AN_ANSWER = re.compile(r"^\s*(leave (it |this )?(blank|empty)|i(['’]ll| will) (do|fill|answer|handle) (it|this)|"
                           r"(do not|don['’]?t) (fill|answer)|ask me\b|skip\b)", re.I)
# Words that don't change what is being asked, when matching a question to a saved one.
FILLER = set("s what please provide enter indicate role position job annual desired expected expectation optional required".split())
# Agreements Ryan decides himself; the ordinary privacy and terms boxes are ticked.
LEGAL = re.compile(r"arbitrat|non-?compete|non-?solicit|background (check|investigation|screen)|drug|\bsms\b|text messag|"
                   r"marketing|future (\w+ )?(opportunit|role|opening|position)|talent (community|pool|network)|waiv|relocat|"
                   r"(additional|further) (\d+|one|two|three|five) (more )?(year|month)|sponsor|\bvisa\b|clearance|citizen", re.I)
CONSENT = re.compile(r"privacy|consent|acknowledg|data (processing|protection)|i (have read|understand|agree)|terms", re.I)
# A box that says only this agrees to whatever its question asks.
BARE_CONSENT = re.compile(r"(acknowledged?|acknowledge ?/ ?confirm|i (acknowledge|agree|consent|understand( and agree)?))[ *✱.]*", re.I)
PRIVACY_OR_TERMS = re.compile(r"privacy|notice at collection|data (processing|protection|transfer)|terms of (service|use)", re.I)
ESSAY = re.compile(r"why|describe|tell us|explain|what (interests|excites|draws|motivates|makes)|share|walk us|example|"
                   r"how would you|how have you|a time|project|challenge|proud|interest|anything else|additional information|"
                   r"cover letter|summary|about yourself", re.I)
NOT_ESSAY = re.compile(r"salary|compensation|pronoun|url|link|website|address|phone|email|name", re.I)
# Pay and legal declarations in a text box: the answer he saved, or he types it. Never written for him.
OWN_WORDS = re.compile(r"\bsalary\b|(current|expected|desired) (\w+ )?compensation|compensation (expectation|requirement)|"
                       r"export control|citizenship|citizen of\b", re.I)


def his_to_write(label: str) -> bool:
    return bool(OWN_WORDS.search(label)) and not ESSAY_LEAD.search(label)

# The wordings of "I decline to answer", for a saved answer and for a form's option. The one list: the userscript gets it
# from userscript(). Matched after punctuation is dropped, so "don't" reads "don t" here and "dont" there.
DECLINE_WORDINGS = (
    r"\bdecline", r"\bprefer(red)? not\b", r"\b(do not|don ?t) (wish|want|care)\b", r"\b(wish|choose|chose|rather) not\b",
    r"\bnot to (say|answer|disclose|specify|identify|self identify)\b",
)
DECLINE = re.compile("|".join(DECLINE_WORDINGS))
NEGATION_DROPPED = re.compile(r"\b(not|no|never|non|cannot|without)\b|n t\b")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).strip()


def choose(options: list[str], want: str) -> str | None:
    """The option that means the same as the desired answer (exact, yes/no, declining, then the same or extra words).
    None when it would be a guess, or when two options fit equally well."""
    if not options or not want:
        return None

    def plain(s: str) -> str:
        return " ".join(_norm(s).split())

    w = plain(want)
    opts = [(o, plain(o)) for o in options if o and plain(o) not in ("", "select", "select one", "please select")]
    for o, n in opts:
        if n == w:
            return o

    def only(fits) -> str | None:
        hits = {n: o for o, n in opts if fits(n)}
        return next(iter(hits.values())) if len(hits) == 1 else None

    yn = re.match(r"^(yes|no)\b", w)
    if yn:
        # "Yes, with sponsorship" and "Yes, without sponsorship" are opposite answers: with two to pick from, Ryan picks.
        return only(lambda n: re.match(rf"{yn.group(1)}\b", n))
    if DECLINE.search(w):
        return only(DECLINE.search)
    for fits in (
        lambda n: sorted(n.split()) == sorted(w.split()),
        # whole words only: "No" is not the start of "Not sure" or "None of the above"
        lambda n: re.match(re.escape(w) + r"\b", n),
        # a shorter option, unless what it drops turns the answer around
        lambda n: len(n) > 3 and re.match(re.escape(n) + r"\b", w) and not NEGATION_DROPPED.search(w[len(n):]),
    ):
        if any(fits(n) for _, n in opts):
            return only(fits)
    return None


def _yes_no(s: str) -> str:
    m = re.match(r"\s*(yes|no)\b", s, re.I)
    return m.group(1).lower() if m else ""


# "Do you require work authorization?" asks whether he needs it: a saved "authorized: Yes" would say the opposite.
# Some employers mean sponsorship and some a permit, so it is neither Yes nor No.
NEEDS_IT = re.compile(r"\b(do|will|would) you\b[^?.]{0,60}\b(require|need)\b", re.I)


def _work_rights(lab: str, key: str, prof: dict) -> str:
    if not _asks_about_us(lab, prof.get("job_company", ""), bool(prof.get("job_in_us"))):
        return ""
    rest = WITHOUT.sub(" ", lab)
    if OTHER_VISA_QUESTION.search(rest) or NEGATED.search(rest) or TWO_PART.search(rest):
        return ""
    if key == "authorized" and NEEDS_IT.search(rest):
        return ""
    if rest == lab:
        return prof.get(key, "")
    if re.search(r"sponsor|\bvisa\b", rest, re.I):  # asks it both ways round
        return ""
    can, needs = _yes_no(prof.get("authorized", "")), _yes_no(prof.get("sponsorship", ""))
    if can == "no" or needs == "yes":
        return "No"
    return "Yes" if (can, needs) == ("yes", "no") else ""


# Ways to write the same thing in a question: "at least six years" and "6+ years", "in the office" and "on-site".
NUMBERS = dict(zip("one two three four five six seven eight nine ten".split(), map(str, range(1, 11))))
SAME_WORDS = [(re.compile(pat), new) for pat, new in (
    (r"\bu\.s\.(a\.)?", "us"),
    (rf"\b({'|'.join(NUMBERS)})\b(?=[ -]*(\+|or more|plus|days?|years?|yrs?)\b)", lambda m: NUMBERS[m[1]]),
    (r"\b(?:at least|(?:a )?minimum(?: of)?) (\d+)\b\+?", r"\1+"),
    (r"\b(\d+) (?:or more|plus)\b", r"\1+"),
    (r"\b(\d+)[ -]*days?[ -]*(?:an?|per|each|every|/)?[ -]*week(?:ly)?\b", r"\1 day week"),
    (r"\bon-? ?site\b|\bin-? ?person\b|\b(?:in|from|at)[ -](?:the |our |an )?office\b", "onsite"),
    (r"^(?!.*relocat)(.*?)\b(?:willing|able|open|comfortable|prepared) to\b", r"\1willing to"),  # relocating says where to: TOPICS
    (r"\b(?:reside|residing|living|located|based)\b", "live"),
    (r"\byrs?\b", "years"),
)]


def _question_words(s: str) -> set[str]:
    from .cli import SYNONYMS
    s = s.lower()
    for pat, new in SAME_WORDS:
        s = pat.sub(new, s)
    words = re.findall(r"[a-z0-9+#]+", s)
    return {SYNONYMS.get(w, w.rstrip("s") if len(w) > 4 else w) for w in words if w not in STOP} - FILLER


def _saved(lab: str, answers: list[tuple[str, str]]) -> str:
    """The answer saved for this same question. One shared word is not enough: every word that matters must agree."""
    long = long_saved(lab, answers)
    if long:
        return long
    q = _question_words(lab)
    hits = {v for k, v in answers if q and not SHORT_REF.search(k) and _question_words(k) == q}
    return _first(hits.pop()) if len(hits) == 1 else ""


# Questions worded many ways that one saved line answers, whatever the wording.
TOPICS = {
    "heard": re.compile(next(pat for pat, key, _ in RULES if key == "heard"), re.I),
    "interview_language": re.compile(
        r"\b(which|what)\b[^?.]{0,40}\b(programming |coding )?languages?\b[^?.]{0,60}\binterview|"
        r"\blanguages?\b[^?.]{0,30}\b(for|during|in) (your |the |a )?(coding |technical )?interview", re.I),
    # Where he will be: never worked out from where he lives now, only taken from a line he saved.
    "work_from": re.compile(r"^where (do|will|would) you (be )?((plan|intend|expect|anticipate)(ing)? (on |to )?(be )?)?"
                            r"work(ing)? (remotely )?from\b", re.I),
    "located_us": re.compile(r"^(are you|do you) (currently )?(located|based|living|residing|reside|live) (in|within) "
                             r"(the )?(united states( of america)?|u\.?s\.?(a\.?)?)\W*$", re.I),
    "relocate": re.compile(r"^((are|do) you (currently )?(open|willing|able|comfortable|prepared) (to|with) |"
                           r"(would|will|can|could) you (be )?((open|willing|able|comfortable|prepared) (to|with) )?)"
                           r"(consider(ing)? )?relocat(e|ing)\b", re.I),
}
# Topics only a saved line answers: the writer never drafts them.
SAVED_ONLY = ("work_from", "located_us", "relocate")


def topic_of(label: str) -> str:
    """The topic a question belongs to, or "". Relocating carries where to, so a yes for one city answers no other."""
    label = (label or "").strip()
    for name, pat in TOPICS.items():
        m = pat.search(label)
        if not m:
            continue
        if name != "relocate":
            return name
        where = [w for w in re.findall(r"[^\W_]+", label[m.end():].lower())
                 if w not in ("to", "the", "our", "this", "for", "a", "an", "role", "position", "job")]
        return " ".join(["relocate:", *where])
    return ""


def _topic_answer(topic: str, answers: list[tuple[str, str]]) -> str:
    """The answer saved for any wording of this topic; "" when the saved lines disagree. How he heard of a job is not
    a fact about him: there the line saved last counts, or one answer saved for one form would empty all the others."""
    hits = _topic_lines(topic, answers)
    return hits[0] if len(hits) == 1 or (hits and topic == "heard") else ""


def _topic_lines(topic: str, answers: list[tuple[str, str]]) -> list[str]:
    """The different answers saved for a topic, the last one first."""
    return list(dict.fromkeys(_first(v) for k, v in reversed(answers) if not SHORT_REF.search(k) and topic_of(k) == topic))


def _heard_option(options: list[str], answers: list[tuple[str, str]]) -> str | None:
    """Where he heard of the job, among this form's choices: an answer he saved, as it is or named in one choice only.
    "LinkedIn post (not a job posting)" is not where he found a job."""
    said = _topic_lines("heard", answers)
    for v in said:
        if same := [o for o in options if _norm(o).split() == _norm(v).split()]:
            return same[0]
    for v in said:
        named = [o for o in options if re.search(rf"\b{re.escape(v)}\b", o, re.I)]
        meant = [o for o in named if not NEGATION_DROPPED.search(_norm(o))]
        if len(meant) == 1:
            return meant[0]
        if not named and (pick := choose(options, v)):
            return pick
    return None


# A question too long to be the key of a line (over 160 characters) is saved as its beginning and two fingerprints:
# of all its words but the last two, and of all of them. Legal, pay and self-identification questions need all of them.
KEY_MAX = 160
HEAD_MAX = 125
LONG = 120  # a company may cut a long question to under KEY_MAX: it still matches
SHORT_REF = re.compile(r"\.\.\. \(ref ([0-9a-f]{8})-([0-9a-f]{8})\)$")
# Ryan's own to decide: never guessed, and listed apart.
HIS = re.compile(r"\brace\b|ethnic|hispanic|latin[oax]\b|gender|\bsex\b|sexual|pronoun|lgbt|veteran|disab|salary|"
                 r"compensation|\bpay\b|sponsor|\bvisa\b|authori[sz]|citizen|clearance|export control|criminal|felon|"
                 r"convicted|background (check|investigation)|drug|arbitrat|non-?compete|non-?solicit|acknowledg|"
                 r"certif|attest|consent|\bagree|\bconfirm", re.I)


def _long_words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", re.sub(r"['’]", "", html.unescape(text or "").lower()))


def _print_of(words: list[str]) -> str:
    return hashlib.sha1(" ".join(words).encode("utf-8")).hexdigest()[:8]


def answer_key(label: str) -> str:
    """The question as the key of a line in application_answers.md, or "" when saved_answers couldn't read it back."""
    key = " ".join(html.unescape(label).replace(":", " ").split()).lstrip("- ")
    if len(key) > KEY_MAX:
        words = _long_words(label)
        head = key[:HEAD_MAX + 1].rsplit(" ", 1)[0][:HEAD_MAX]
        key = f"{head}... (ref {_print_of(words[:-2])}-{_print_of(words)})"
    return key if 3 <= len(key) <= KEY_MAX else ""


def long_saved(label: str, answers: list[tuple[str, str]]) -> str:
    """The answer saved for this long question, or "". Its exact words first; else, unless it is Ryan's to decide,
    one that differs only in its last words. Two saved answers that both fit and disagree leave it open."""
    words = _long_words(label)
    if len(" ".join(words)) <= LONG:
        return ""
    saved = [(m, _first(v)) for k, v in answers if (m := SHORT_REF.search(k))]
    exact = _print_of(words)
    hits = {v for m, v in saved if m[2] == exact}
    if not hits and not (HIS.search(label) or LEGAL.search(label)):
        stems = {_print_of(words[:-n]) for n in (1, 2, 3)}
        hits = {v for m, v in saved if m[1] in stems}
    return hits.pop() if len(hits) == 1 else ""


def _rule_value(lab: str, prof: dict, required: bool, answers: list[tuple[str, str]]) -> str | None:
    """What the rules say; None when none of them knows the question."""
    if ESSAY_LEAD.search(lab):
        return None
    for pat, key, unless in RULES:
        if not re.search(pat, lab, re.I) or (unless and re.search(unless, lab, re.I)):
            continue
        if (key in FACTS and YES_NO.search(lab)) or (key in CONTACT and SOMEONE_ELSE.search(lab)):
            continue
        if key == "country" and not prof.get(key):
            continue  # no US location saved: an answer saved for "Country" still counts
        if key.startswith("literal:"):
            return _saved(lab, answers) or key.split(":", 1)[1]  # his own line beats the built-in answer
        if key in ("sponsorship", "authorized"):
            # A line he saved for these very words counts too, for a job in the country it was saved for.
            return _work_rights(lab, key, prof) or (_saved(lab, answers) if prof.get("job_in_us") or US_NAMED.search(lab) else "")
        if key == "heard":
            return _saved(lab, answers) or prof["heard"]
        if key == "gpa" and not required:
            return ""
        return prof.get(key, "")
    return None


# Questions whose answer follows from a line he saved in other words. Like PERMISSION_WORDS: one word these lists don't
# have may change what is asked (a place, a skill, a degree), and then the question is left for him.
WORKED_HERE = re.compile(r"^(are you currently,? or )?have you (ever |previously )?,? ?(been employed|worked) (at|for|by|with) COMPANY\W*$", re.I)
EMPLOYEE = re.compile(r"^(are|were|have) you (currently |presently |now |ever )?(been )?(an? )?"
                      r"((current|former|previous|past)( or |/| and | )(current |former |previous |past )?)?"
                      r"(our company|this company|COMPANY)( employee| intern| contractor)( or (employee|intern|contractor))?\W*$", re.I)
YEARS_WORDS = frozenset("do you have of a an the in or and professional relevant related industry work working full time software "
                        "engineering engineer development developer experience year years".split())
ONSITE_WORDS = frozenset("are you willing able to work working onsite day days week in a an the our this for from role position is be "
                         "full time required hybrid schedule of basis on can will would your and being with comfortable commit open "
                         "at where location office hq headquarters specified designated listed posted ca california per 1 2 3 4 5 1+ 2+ 3+ 4+".split())  # "5+" and 6 are left
STUDIES_CS = re.compile(r"^(is your (current )?(bachelor['’]?s )?degree|are you (currently )?(pursuing|working towards?|studying for) "
                        r"(an? |your )?(bachelor['’]?s |undergraduate )?degree)( \((completed or in progress|in progress or completed)\))?"
                        r" in (computer science|a [^?]{0,30}field such as computer science)"
                        r"(,? (computer engineering|software engineering|engineering|mathematics|statistics|data science|or|and|a|"
                        r"another|closely|directly|related|similar|relevant|technical|field|discipline|major))*\W*$", re.I)


def _follows(lab: str, prof: dict, answers: list[tuple[str, str]]) -> str:
    """The answer that a line saved in other words gives, or ""."""
    line = lambda pat: next((_first(v) for k, v in answers if not SHORT_REF.search(k) and re.search(pat, k, re.I)), "")
    company = re.sub(r",? (inc|llc|corp|corporation|ltd)\.?$", "", prof.get("job_company", "").strip(), flags=re.I)
    asked = re.sub(rf"(?<!\w){re.escape(company)}(?!\w)", "COMPANY", lab, flags=re.I) if company else lab
    if EMPLOYEE.search(asked) or WORKED_HERE.search(asked.replace("previously,", "previously")):
        return line(r"^previously (worked|employed) at this company")
    if STUDIES_CS.search(lab) and prof.get("discipline") == "Computer Science":
        return "Yes"
    plain = lab.lower()
    for pat, new in SAME_WORDS:
        plain = pat.sub(new, plain)
    words = re.findall(r"[a-z]+|\d+\+?", plain)
    if m := re.search(r"^do you have (?:an? )?(\d+)\+ years", plain):
        rest = [w for w in words if not w[0].isdigit()]
        if int(m[1]) >= 3 and set(rest) <= YEARS_WORDS and re.match(r"less than 1\b", line(r"^years of professional experience"), re.I):
            return "No"
    here = plain
    for city in prof.get("job_cities", ()):  # naming the town the job is in changes nothing
        here = re.sub(rf"\b{re.escape(city)}\b", " ", here)
    here = set(re.findall(r"[a-z]+|\d+(?: *\+)?|\+", here))  # "5+" may mean 6 or 7
    if prof.get("job_in_ca") and YES_NO.search(lab) and "onsite" in here and here <= ONSITE_WORDS:
        return "Yes" if _yes_no(line(r"^open to (in-?office|on-?site)")) == "yes" else ""
    return ""


def value_for(label: str, prof: dict, answers: list[tuple[str, str]], required: bool) -> str:
    lab = (label or "").strip()
    val = _rule_value(lab, prof, required, answers)
    if val is None:
        val = _saved(lab, answers) or (_topic_answer(t, answers) if (t := topic_of(lab)) else "") or _follows(lab, prof, answers)
    return "" if NOT_AN_ANSWER.search(val) else val


# ------------------------------------------------------------------------------------------------ the plan
def for_job(prof: dict, job) -> dict:
    """The profile with what work permission depends on: where this job is, and the company's name."""
    return {**prof, "job_in_us": job_in_us(job.location), "job_in_ca": job_in_ca(job.location), "job_company": job.company,
            "job_cities": [p.split(",")[0].strip().lower() for p in re.split(r"[;|/&]", job.location or "") if "," in p]} if job else prof


def _may_tick(label: str, around: list[str]) -> bool:
    """A consent box, by its own words and by what the page asks around it."""
    said = lambda t: " ".join(t.replace("*", "").replace("✱", "").split()).lower()
    around = [t for t in around if t and said(t) != said(label)]  # the label again says nothing more
    if not CONSENT.search(label) or any(LEGAL.search(t) for t in [label, *around]):
        return False
    return not (BARE_CONSENT.fullmatch(label) and around) or any(PRIVACY_OR_TERMS.search(t) for t in around)


def build_plan(cfg: Config, job, fields: list[dict], claude: str | None, env: dict | None, log=print) -> dict:
    """fields: [{id, label, type, options, required, sections}] -> {fills: [{id, value}], missing: [ids], notes: [...]}."""
    from .cli import saved_answers, write_for_job
    from .writer import drafted
    prof, answers = profile(cfg), saved_answers(cfg)
    fills, missing, essays, notes = [], [], [], []
    prof = for_job(prof, job)
    have_cover = job.cover_pdf.exists() if job else False
    draft_text = drafted(job) if job else ""
    drafts = {m.group(1).strip().lower(): m.group(2).strip()
              for m in re.finditer(r"^### (.+?)\n(.*?)(?=^### |\Z)", draft_text, re.M | re.S)}

    def draft_for(label: str) -> str:
        key = label.strip().lower()
        for q, a in drafts.items():
            # a one-word or empty label inside a drafted question is not that question
            if q == key or (len(min(q, key, key=len).split()) > 1 and (q[:60] in key or key[:60] in q)):
                return a
        return ""

    for f in fields:
        fid, lab, typ = f.get("id"), (f.get("label") or "").strip(), f.get("type", "text")
        opts, req = f.get("options") or [], bool(f.get("required"))
        if typ == "file":
            if re.search(r"resume|\bcv\b", lab, re.I):
                fills.append({"id": fid, "file": "resume"})
            elif re.search(r"cover", lab, re.I):
                if have_cover:
                    fills.append({"id": fid, "file": "cover"})
                else:
                    essays.append((fid, "__cover__", req))
            elif req or " ".join(_norm(lab).split()) in GENERIC_UPLOAD:
                missing.append(fid)
            continue
        if any(NOT_HIS_BLOCK.fullmatch(s.strip()) for s in f.get("sections") or []):
            if req:
                missing.append(fid)
            continue
        if re.search(r"signature", f.get("name") or "", re.I):  # Lever's is labelled only "Name": Ryan signs himself
            if req:
                missing.append(fid)
            continue
        education = any(EDUCATION_BLOCK.fullmatch(s.strip()) for s in f.get("sections") or [])
        if education and re.match(r"start date", lab, re.I):  # when he began studying is not saved
            if req:
                missing.append(fid)
            continue
        if typ == "checkbox":
            if _may_tick(lab, [f.get("q") or "", *(f.get("sections") or [])]):
                fills.append({"id": fid, "check": True})
                notes.append(f"Checked: {lab[:70]}")
            elif req:
                missing.append(fid)
            continue
        if typ == "textarea" and re.search(r"cover letter", lab, re.I):
            essays.append((fid, "__cover_text__", req))
            continue
        # The education block's end date has its own ids; work history's ("end-date-month...") is not graduation.
        end = re.match(r"^end-(month|year)--\d+$", f.get("name") or "")
        val = prof["grad_" + end.group(1)] if end else value_for(lab, prof, answers, req)
        if education and typ == "select" and re.match(r"end date", lab, re.I):  # one list for the month, one for the year
            val = next((v for v in (prof["grad_month"], prof["grad_year"]) if v in opts), "")
        if typ in ("select", "radio", "buttons", "checkboxes"):
            pick, why = choose_graduation(opts, val) if val and val == prof["grad"] else (None, "")
            if why:
                notes.append(f"{lab[:70]}: {why}")
            elif not pick:
                pick = _heard_option(opts, answers) if val and topic_of(lab) == "heard" else choose(opts, val) if val else None
                if val and not pick and val == prof["state"]:  # a list of codes
                    pick = choose(opts, next(c for c, n in US_STATES.items() if n == val))
            if pick:
                fills.append({"id": fid, "option": pick})
            elif req or val:
                missing.append(fid)
            continue
        if typ in ("combobox", "listbox"):  # listbox: Workday's "Select One" dropdown buttons
            how = {}  # what the userscript has to know to search this list and to tell a clear match
            # where he says he will work from is a town too, when he saved it as "Town, ST"
            place = prof["location"] if val and val in (prof["location"], prof["city"]) else \
                val if topic_of(lab) == "work_from" and "," in val else ""
            if place:
                # Suggestions spell the state out ("City, California, United States") or give only its code.
                town, state = ([p.strip() for p in place.split(",")] + [""])[:2]
                code = state if state in US_STATES else next((c for c, n in US_STATES.items() if n == state), "")
                val = f"{town}, {US_STATES[code]}" if code else place
                how = {"kind": "location", "state": code}
            elif val and val == prof["school"]:
                how = {"kind": "school"}
            elif val and val == prof["grad"]:  # the script sends the list's choices to /choose
                how = {"kind": "grad", "q": lab}
            if val:
                fills.append({"id": fid, "type_text": val, **how})
            elif req:
                missing.append(fid)
            continue
        long = not his_to_write(lab) and not topic_of(lab).startswith(SAVED_ONLY) and (
            typ == "textarea" or (ESSAY.search(lab) and not NOT_ESSAY.search(lab) and len(lab) > 25))
        if long and not (val and re.search(r"\b(hear|source)\b", lab, re.I)):
            d = draft_for(lab)
            if d:
                fills.append({"id": fid, "value": d, "draft": True, "q": lab})
            elif val and typ != "textarea":
                fills.append({"id": fid, "value": val})
            else:
                essays.append((fid, lab, req))
            continue
        if val:
            fills.append({"id": fid, "value": val})
        elif req:
            missing.append(fid)

    if essays and job and claude:
        qs = [q for _, q, _ in essays if not q.startswith("__")]
        want_cover = any(q.startswith("__cover") for _, q, _ in essays) and not have_cover
        res = write_for_job(cfg, claude, job, env=env or {}, questions=qs, cover=want_cover)
        failed, cover_failed = res.get("failed") or {}, res.get("cover_failed")
        notes += [f"Left for you, the drafted answer failed its checks ({why}): {q[:70]}" for q, why in failed.items()]
        if cover_failed:
            notes.append(f"Cover letter left for you, the draft failed its checks: {cover_failed[:150]}")
        answered = dict(res.get("answers") or [])
        cover_txt = (job.folder / "cover_letter.txt").read_text(encoding="utf-8") if (job.folder / "cover_letter.txt").exists() else ""
        for fid, q, req in essays:
            if q == "__cover__" and job.cover_pdf.exists():
                fills.append({"id": fid, "file": "cover"})
            elif q == "__cover_text__" and cover_txt:
                fills.append({"id": fid, "value": cover_txt.strip(), "draft": True, "q": "cover letter"})
            elif answered.get(q):
                fills.append({"id": fid, "value": answered[q], "draft": True, "q": q})
            elif req or not q.startswith("__") or cover_failed:
                missing.append(fid)
        if res.get("status") == "policy":
            notes.append("This posting asks for answers without AI: the written questions are left for you.")
    else:
        missing += [fid for fid, q, req in essays if req or not q.startswith("__")]
    return {"fills": fills, "missing": missing, "notes": notes}


# ------------------------------------------------------------------------------------------------ server
class _State:
    token = ""
    cfg: Config | None = None
    claude: str | None = None
    env: dict | None = None
    current = None  # the Job kitpilot is on
    filled: set = set()  # ids of the jobs whose form was filled since this process started
    given: dict = {}  # job id -> {question: answer} as the form was filled, with his edits: kept with the application
    typed: dict = {}  # job id -> {question: what he typed or chose himself}: offered to him once the application is recorded
    edits: dict = {}  # question -> {q, draft, final}: drafted answers as Ryan left them (for the writing style)


STATE = _State()


def _ids(url: str) -> set[str]:
    # uuid (Lever/Ashby), long number (Greenhouse), or a Workday requisition id like _JR-0012345 / _R12345
    return set(re.findall(r"[0-9a-f]{8}-[0-9a-f-]{27}|(?<=_)[a-z]{1,4}-?\d{4,}|\d{6,}", (url or "").lower()))


def shown_value(fill: dict) -> str:
    """What a fill leaves in its field, in words. '' when it only leaves a note."""
    if fill.get("file"):
        return {"resume": "Your resume", "cover": "Your cover letter"}.get(fill["file"], "")
    v = fill.get("value") or fill.get("option") or fill.get("type_text") or ("Checked" if fill.get("check") else "")
    return ", ".join(map(str, v)) if isinstance(v, list) else str(v)


def given_answers(fields: list[dict], plan: dict) -> dict[str, str]:
    """question -> what the form was filled with, for the copy kept with the application."""
    labels = {f.get("id"): str(f.get("label") or "").strip() for f in fields if isinstance(f, dict)}
    out = {}
    for x in plan.get("fills") or []:
        q, v = x.get("q") or labels.get(x.get("id")), shown_value(x)  # a drafted answer's q is what /edits calls it too
        if q and v:
            out[q] = v
    return out


def job_for(url: str):
    """The job this page belongs to, or None. The current job stands in only when the page or its URL has no ids."""
    from .store import Store
    cfg = STATE.cfg
    cur = STATE.current
    ids = _ids(url)
    if cur and (not ids or ids & _ids(cur.url)):
        return cur
    store = Store(cfg)
    for meta in cfg.resumes_dir.glob("*/job.json"):
        j = store.load_job(meta.parent)
        if j and ids & _ids(j.url):
            return j
    return cur if cur and not _ids(cur.url) else None


def script_version() -> str:
    """The version of the userscript this code serves."""
    m = re.search(r"^// @version\s+(\S+)", _template(), re.M)
    return m.group(1) if m else ""


def older(version: str, latest: str) -> bool:
    """Is `version` behind `latest`? No version at all (a script from before it was sent) is behind."""
    def parts(v: str) -> list[int]:
        return [int(n) for n in re.findall(r"\d+", v)]
    return parts(version) < parts(latest)


def seen_path(cfg: Config) -> Path:
    return cfg.jobs_dir / "userscript.json"


def _note_version(cfg: Config, version: str) -> None:
    """Keep the version of the script that last called, for selfcheck."""
    try:
        text = json.dumps({"version": version})
        p = seen_path(cfg)
        if not p.exists() or p.read_text(encoding="utf-8") != text:
            write_atomic(p, text)
    except OSError:  # a note for selfcheck: never stop a fill over it
        pass


def _file(path: Path) -> dict | None:
    if not path or not path.exists():
        return None
    return {"name": path.name, "b64": base64.b64encode(path.read_bytes()).decode()}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _send(self, code: int, body: dict | str, ctype="application/json"):
        data = (json.dumps(body) if isinstance(body, dict) else body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _host_ok(self) -> bool:
        # A web page pointed at this server by DNS rebinding still sends its own name in Host.
        port = self.server.server_address[1]
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    # No Origin check: what Tampermonkey sends there has not been verified, and a wrong guess would stop autofill.
    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"ok": False})
        if self.path.startswith("/resume-agent.user.js"):
            # The script holds the token: opening or updating it is fine, loading it into a page (<script>) is not.
            if self.headers.get("Sec-Fetch-Dest") not in (None, "document", "empty"):
                return self._send(403, {"ok": False})
            return self._send(200, userscript(), "text/javascript; charset=utf-8")
        if self.path.startswith("/status"):
            return self._send(200, {"ok": True})
        self._send(404, {"ok": False})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = -1
        if length < 0:
            return self._send(400, {"ok": False})
        if length > MAX_BODY:
            return self._send(413, {"ok": False})
        body = self.rfile.read(length)
        if not self._host_ok():
            return self._send(403, {"ok": False})
        try:
            req = json.loads(body.decode("utf-8") or "{}")
        except (ValueError, RecursionError):  # bad UTF-8, bad JSON, or nested too deeply to parse
            req = None
        if not isinstance(req, dict):
            return self._send(400, {"ok": False})
        sent = req.get("token")
        if not (STATE.token and isinstance(sent, str)
                and secrets.compare_digest(sent.encode("utf-8", "surrogatepass"), STATE.token.encode("utf-8"))):
            return self._send(403, {"ok": False, "error": "bad token: reinstall the userscript (autofill install)"})
        version = req.get("version")
        version = version[:20] if isinstance(version, str) else ""
        _note_version(STATE.cfg, version)
        if self.path.startswith("/plan"):
            job = job_for(req.get("url", ""))
            if not job:
                return self._send(200, {"ok": False, "error": "This page isn't a job on your list, so nothing was filled."
                                        if _ids(req.get("url", "")) else "No job in progress: start kitpilot."})
            if not added.known(job.company):
                return self._send(200, {"ok": False, "error": added.need_company(job.url)})
            try:
                plan = build_plan(STATE.cfg, job, req.get("fields") or [], STATE.claude, STATE.env, log=lambda *_: None)
            except Exception as e:  # noqa: BLE001 - report to the panel, keep the server alive
                return self._send(200, {"ok": False, "error": f"{type(e).__name__}: {e}"})
            plan.update(ok=True, job=f"{job.company} | {job.role}", resume=_file(job.pdf),
                        cover=_file(job.cover_pdf) if job.cover_pdf.exists() else None,
                        update=older(version, script_version()))
            STATE.filled.add(job.id)
            STATE.given.setdefault(job.id, {}).update(given_answers(req.get("fields") or [], plan))
            if not req.get("more"):  # questions a dropdown revealed: the same fill, so it is announced once
                EVENTS.put({"type": "filled", "url": req.get("url"), "missing": len(plan["missing"])})
            return self._send(200, plan)
        if self.path.startswith("/choose"):
            # A typed dropdown's choices are only on the page: which one holds the graduation month.
            options = req.get("options")
            options = [str(o)[:200] for o in options[:200]] if isinstance(options, list) else []
            pick, why = choose_graduation(options, profile(STATE.cfg, [])["grad"])
            return self._send(200, {"ok": True, "pick": pick, "note": why})
        if self.path.startswith("/handshake"):
            # Job cards and job pages Ryan looked at on Handshake (resume_tools/handshake.py); no job needs to be open.
            from .handshake import ingest
            try:
                res = ingest(STATE.cfg, req.get("items") or [])
            except Exception as e:  # noqa: BLE001
                return self._send(200, {"ok": False, "error": f"{type(e).__name__}: {e}"})
            if res["new"] or res["described"]:
                EVENTS.put({"type": "handshake", **res})
            return self._send(200, {"ok": True, **res})
        if self.path.startswith("/edits"):
            # What Ryan actually has in the drafted-answer boxes (sent as he edits); kept until he submits.
            for it in req.get("items") or []:
                STATE.edits[str(it.get("q", ""))[:300]] = it
            return self._send(200, {"ok": True})
        if self.path.startswith("/typed"):
            # What Ryan typed or chose himself, as he leaves the page. Kept in memory until the application is recorded.
            from .typed import clean
            job = job_for(req.get("url", ""))
            items = req.get("items")
            if job and isinstance(items, list):
                STATE.typed.setdefault(job.id, {}).update({x["q"]: x for x in map(clean, items[:200]) if x})
            return self._send(200, {"ok": True})
        if self.path.startswith("/submitted"):
            if STATE.edits:
                try:
                    from .style import record_edits
                    job = job_for(req.get("url", "")) or STATE.current
                    if job:
                        STATE.given.setdefault(job.id, {}).update(
                            {str(e.get("q")): str(e.get("final")) for e in STATE.edits.values() if e.get("final")})
                    record_edits(STATE.cfg, job, list(STATE.edits.values()))
                except Exception:  # noqa: BLE001 - learning the style is a bonus; never break the submit event
                    pass
                STATE.edits = {}
            EVENTS.put({"type": "submitted", "url": req.get("url", "")})
            return self._send(200, {"ok": True})
        self._send(404, {"ok": False})


SUPPORTED = re.compile(r"greenhouse\.io|gh_jid=|jobs\.lever\.co|jobs\.ashbyhq\.com|myworkdayjobs\.com|myworkday\.com", re.I)


def supported(url: str) -> bool:
    return bool(SUPPORTED.search(url or ""))


def token_path(cfg: Config) -> Path:
    return cfg.jobs_dir / "autofill_token.txt"


def get_token(cfg: Config) -> str:
    p = token_path(cfg)
    if not p.exists():
        p.write_text(secrets.token_urlsafe(24), encoding="utf-8")
    return p.read_text(encoding="utf-8").strip()


_server = None


def start(cfg: Config, claude: str | None, env: dict | None) -> bool:
    """Start the local server in the background (idempotent). False if the port is taken."""
    global _server
    STATE.cfg, STATE.claude, STATE.env, STATE.token = cfg, claude, env, get_token(cfg)
    if _server:
        return True
    try:
        _server = ThreadingHTTPServer(("127.0.0.1", cfg.autofill_port or PORT), Handler)
    except OSError:
        return False
    threading.Thread(target=_server.serve_forever, daemon=True).start()
    return True


def _template() -> str:
    return (Path(__file__).parent / "data" / "autofill.user.js").read_text(encoding="utf-8")


def with_decline(script: str) -> str:
    """The script with DECLINE_WORDINGS written into its pattern."""
    return script.replace("__DECLINE__", "|".join(DECLINE_WORDINGS).replace("\\", "\\\\"))


def userscript() -> str:
    tmpl = _template().replace("__VERSION__", script_version())
    port = (STATE.cfg.autofill_port if STATE.cfg else 0) or PORT
    from .typed import PRIVATE
    tmpl = tmpl.replace("__PRIVATE__", PRIVATE.replace("\\", "\\\\"))
    return with_decline(tmpl).replace("__TOKEN__", STATE.token).replace("__PORT__", str(port))
