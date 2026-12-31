"""Which required questions on a prepared job's application form can't be answered yet, found before Ryan opens it.

Greenhouse publishes a form's questions with the posting, and Lever's application page is plain HTML, so the field
list the userscript would collect can be built from them; autofill.build_plan then says what would be filled.

It only reads those two public sites (GET, one request at a time): nothing is signed in to, submitted or sent, and none
of Ryan's answers leaves this PC. Any other site is reported as not readable.
"""

from __future__ import annotations

import json
import re
import time
from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
from bs4 import BeautifulSoup

from .autofill import (SAVED_ONLY, DECLINE, ESSAY, HIS, IS_BOUND, NEGATED, NOT_ESSAY, NOT_PLAIN, OTHER_VISA_QUESTION, WITHOUT, YES_NO,
                       _asks_about_us, _first, answer_key, build_plan, choose, for_job, his_to_write, profile, topic_of,
                       value_for)
from .fetch import UA, html_to_text
from .gradchoice import choose_graduation
from .store import write_atomic

HOSTS = ("boards-api.greenhouse.io", "jobs.lever.co")
MAX_REQUESTS = 60  # per run
PAUSE = 1.0
KEEP_DAYS = 7  # a form read this recently is not asked for again
NEXT = 30  # `--all`: jobs further down the list that have no resume yet
SHOWN = 8  # choices listed for one question
NOT_READABLE = "form not readable without opening it"
RESULT = "form_check.json"
_sleep = time.sleep  # tests replace this

CHOICES = ("select", "radio", "buttons", "checkboxes", "combobox", "listbox")


class NotReadable(Exception):
    """This form can't be read from outside (the site, or what it answered)."""


class Skipped(Exception):
    """Not read this time (request limit, network): try again next run."""


# ------------------------------------------------------------------------------------------------ requests
def _client() -> httpx.Client:
    # Redirects are not followed: one could lead to another host.
    return httpx.Client(headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}, timeout=25,
                        follow_redirects=False)


class Reader:
    """The only way this module reaches the network: two hosts, one request at a time, with a pause and a limit."""

    def __init__(self, client: httpx.Client | None = None, limit: int = MAX_REQUESTS):
        self.client, self.limit, self.sent = client, limit, 0

    def get(self, url: str) -> httpx.Response:
        if urlparse(url).scheme != "https" or urlparse(url).hostname not in HOSTS:
            raise NotReadable(NOT_READABLE)
        if self.sent >= self.limit:
            raise Skipped(f"the limit of {self.limit} requests was reached")
        if self.sent:
            _sleep(PAUSE)
        self.sent += 1
        self.client = self.client or _client()
        try:
            r = self.client.get(url)
        except httpx.HTTPError as e:
            raise Skipped(f"the site could not be reached ({type(e).__name__})") from None
        if r.status_code == 429:
            self.limit = self.sent  # asked to slow down: nothing more this run
        if r.status_code == 429 or r.status_code >= 500:
            raise Skipped(f"the site answered {r.status_code}")
        return r


# ------------------------------------------------------------------------------------------------ Greenhouse
_GH_TYPES = {"input_text": "text", "textarea": "textarea", "input_file": "file",
             "multi_value_single_select": "combobox", "multi_value_multi_select": "checkboxes"}


def _clean(s: str) -> str:
    return " ".join((s or "").replace("*", "").replace("✱", "").split())


def _add(out: list, label: str, typ: str, required, options=None, **more) -> None:
    f = {"id": f"f{len(out)}", "label": _clean(label), "type": typ, "required": bool(required), **more}
    if options:
        f["options"] = [_clean(o) for o in options]
        if typ == "checkboxes" and len(options) == 1:  # one box: the page labels it with the option's own words
            f.update(type="checkbox", q=f["label"], label=f["options"][0])
            del f["options"]
    out.append(f)


def greenhouse_fields(d: dict) -> list[dict]:
    """The fields of a job-boards.greenhouse.io form, from the job's `?questions=true` answer."""
    out: list[dict] = []
    located = d.get("location_questions") or []
    for q in (d.get("questions") or []) + located:
        fields = [f for f in q.get("fields") or [] if f.get("type") in _GH_TYPES]  # leaves out hidden ones
        if not fields:
            continue
        f = next((f for f in fields if f["type"] == "input_file"), fields[0])  # Resume/CV is also a textarea
        label = html_to_text(q.get("label") or "").strip()
        if q in located and label.lower() == "location":
            label = "Location (City)"
        _add(out, label, _GH_TYPES[f["type"]], q.get("required"), [v.get("label", "") for v in f.get("values") or []])
    if d.get("education") in ("education_required", "education_optional"):
        for label in ("School", "Degree", "Discipline"):
            _add(out, label, "combobox", d["education"] == "education_required")
    for q in (d.get("demographic_questions") or {}).get("questions") or []:
        typ = "checkboxes" if q.get("type") == "multi_value_multi_select" else "combobox"
        _add(out, html_to_text(q.get("label") or ""), typ, q.get("required"),
             [o.get("label", "") for o in q.get("answer_options") or []])
    for block in d.get("compliance") or []:
        for q in block.get("questions") or []:
            f = (q.get("fields") or [{}])[0]
            label = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", q.get("label") or "")  # "VeteranStatus"
            _add(out, label, _GH_TYPES.get(f.get("type"), "combobox"), q.get("required"),
                 [v.get("label", "") for v in f.get("values") or []])
    return out


def _greenhouse_address(url: str, company: str, known) -> list[tuple[str, str]]:
    """(board, job id) pairs to try, best first. A company's own page (gh_jid=) doesn't name the board: it is taken
    from the board list by the company's name, else guessed from the domain. That page itself is never fetched."""
    from .store import company_key
    u = urlparse(url)
    host, q = (u.hostname or "").lower(), parse_qs(u.query)
    one = lambda key: q.get(key, [""])[0]
    if host == "greenhouse.io" or host.endswith(".greenhouse.io"):
        m = re.match(r"/([\w-]+)/jobs/(\d+)", u.path)
        if m and m[1] != "embed":
            return [(m[1], m[2])]
        board, jid = one("for"), one("token")
        return [(board, jid)] if re.fullmatch(r"[\w-]+", board) and jid.isdecimal() else []
    jid = one("gh_jid")
    if not jid.isdecimal():
        return []
    boards = [b for b in (one("board"), one("for")) if re.fullmatch(r"[\w-]+", b)]
    if not boards and company:
        want = company_key(company)
        boards = [slug for ats, slug, name in known if ats == "greenhouse" and want in
                  (company_key(name or slug), company_key(slug))]
    if not boards:
        label = host.removeprefix("www.").removeprefix("careers.").removeprefix("jobs.").split(".")[0]
        boards = [label] if re.fullmatch(r"[\w-]+", label) else []
    return [(b, jid) for b in dict.fromkeys(boards)][:2]


# ------------------------------------------------------------------------------------------------ Lever
def _text(el) -> str:
    return " ".join(s.strip() for s in el.find_all(string=True) if s.strip() and s.find_parent("option") is None)


def _starred(raw: str) -> bool:
    return bool(re.search(r"^[*✱]|[*✱]$|\(required\)$", " ".join(raw.split()), re.I))


def lever_fields(page: str) -> list[dict]:
    """The fields of a Lever application page, listed the way the userscript's collect() lists them."""
    soup = BeautifulSoup(page, "html.parser")
    form = soup.select_one("form#application-form")
    if form is None:
        raise NotReadable(NOT_READABLE)

    def labels_of(el) -> list:
        wrap = el.find_parent("label")
        named = form.find_all("label", attrs={"for": el["id"]}) if el.get("id") else []
        return ([wrap] if wrap else []) + [x for x in named if x is not wrap]

    def raw_label(el) -> str:
        labels = labels_of(el)
        if labels:
            return _text(labels[0].select_one(".application-label") or labels[0])
        for node in list(el.parents)[:6]:
            lab = node.select_one('label, legend, [class*="label"], h3, h4')
            if lab and _text(lab):
                return _text(lab)
        return el.get("placeholder") or el.get("name") or ""

    def required(el, raw: str) -> bool:
        classes = [" ".join(node.get("class") or []) for node in [el, *el.parents]]
        return el.has_attr("required") or el.get("aria-required") == "true" or _starred(raw) \
            or any("required" in c for c in classes)

    out, seen = [], set()
    for el in form.select("input, textarea, select"):
        kind = el.get("type", "text").lower() if el.name == "input" else el.name
        if kind in ("hidden", "submit", "button", "image", "reset", "search"):
            continue
        if kind != "file" and (el.find_parent(attrs={"aria-hidden": "true"}) is not None
                               or el.find_parent(style=re.compile(r"display:\s*none")) is not None):
            continue
        name = el.get("name") or ""
        if kind in ("radio", "checkbox"):
            group = form.find_all("input", attrs={"name": name}) if name else [el]
            if kind == "checkbox" and len(group) <= 1:
                raw = raw_label(el)
                _add(out, raw, "checkbox", required(el, raw))
                card = el.find_parent(class_="application-question")
                asked = card.select_one(".application-label") if card else None
                if asked and not any(asked is x.select_one(".application-label") or asked is x for x in labels_of(el)):
                    out[-1]["q"] = _clean(_text(asked))
                continue
            if name in seen:
                continue
            seen.add(name)
            box = el.parent
            while box is not None and not all(box is g or box in g.parents for g in group):
                box = box.parent
            own = [lab for g in group for lab in labels_of(g)]
            question = ""
            for _ in range(3):
                if box is None:
                    break
                for cand in box.select('legend, label, [class*="label"], [class*="question"], h3, h4, p'):
                    if any(cand in g.parents for g in group) or any(cand is x for x in own) or not _text(cand):
                        continue
                    question = _text(cand)
                    break
                if question:
                    break
                box = box.parent
            options = [_text(labels_of(g)[0]) if labels_of(g) else g.get("value", "") for g in group]
            out.append({"id": f"f{len(out)}", "label": _clean(question or raw_label(el) or name),
                        "type": "radio" if kind == "radio" else "checkboxes",
                        "options": [_clean(o) for o in options], "required": required(el, question)})
            continue
        raw = raw_label(el)
        if el.name == "select":
            _add(out, raw, "select", required(el, raw), name=el.get("id") or name)
            out[-1]["options"] = [_clean(o.get_text()) for o in el.find_all("option")]
        else:
            typ = kind if kind in ("file", "textarea") else "text"
            _add(out, raw, typ, required(el, raw), name=el.get("id") or name)
    return out


# ------------------------------------------------------------------------------------------------ one form
def fields_of(url: str, company: str = "", known=(), reader: Reader | None = None) -> list[dict]:
    """[{id, label, type, options, required}] for the posting's application form. NotReadable when it can't be had
    from a public page; Skipped when it could not be read just now."""
    reader = reader or Reader()
    url = url or ""
    lever = re.match(r"https?://jobs\.lever\.co/([\w.-]+)/([0-9a-f-]{36})", url)
    if lever:
        r = reader.get(f"https://jobs.lever.co/{lever[1]}/{lever[2]}/apply")
        if r.status_code != 200:
            raise NotReadable(f"{NOT_READABLE} (the application page answered {r.status_code})")
        return lever_fields(r.text)
    for board, jid in _greenhouse_address(url, company, known):
        r = reader.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}?questions=true")
        if r.status_code != 200:
            continue
        try:
            return greenhouse_fields(r.json())
        except (ValueError, AttributeError, TypeError, KeyError):
            raise NotReadable(f"{NOT_READABLE} (the job board's answer was not understood)") from None
    raise NotReadable(NOT_READABLE)


def _words(s: str) -> str:
    """The userscript's words()."""
    return re.sub(r"[\W_]+", " ", re.sub(r"['’]", "", (s or "").lower())).strip()


def fits(options: list[str], value: str) -> bool:
    """Would the userscript's bestOption() find the typed value in this dropdown?"""
    want = _words(value)
    if any(_words(o) == want for o in options):
        return True
    if DECLINE.search(want):
        return len({_words(o) for o in options if DECLINE.search(_words(o))}) == 1
    return sum(_words(o).startswith(want + " ") for o in options) == 1


def _saving_helps(cfg, job, answers: list, f: dict) -> bool:
    """Would a line with this question's words and an answer be used for this field? Tried with a stand-in answer."""
    key = answer_key(f["label"])
    if not key or f["type"] in ("file", "checkbox") or (f["type"] == "textarea" and not his_to_write(f["label"])):
        return False
    stand_in = "Zzz"
    trial = [(k, v) for k, v in answers if k.lower() != key.lower()] + [(key, stand_in)]
    return value_for(f["label"], for_job(profile(cfg, trial), job), trial, f["required"]) == stand_in


def compare(cfg, job, fields: list[dict]) -> dict:
    """What build_plan would do with these fields, sorted into answered, open, and written at night."""
    from .cli import saved_answers
    from .writer import drafted, essay_questions, wants_cover
    answers = saved_answers(cfg)
    prof = for_job(profile(cfg, answers), job)
    plan = build_plan(cfg, job, fields, None, {}, log=lambda *_: None)
    fills = {x["id"]: x for x in plan["fills"]}
    missing = set(plan["missing"])
    tonight, cover_tonight = set(), False
    if job:
        qs = job.folder / "form_questions.md"
        if qs.exists():
            tonight = {_words(q) for q in essay_questions(qs.read_text(encoding="utf-8"), drafted(job))}
        cover_tonight = wants_cover(job.folder) and not job.cover_pdf.exists()

    res = {"fields": len(fields), "required": sum(f["required"] for f in fields), "answered": 0, "open": [],
           "optional": [], "drafted": 0, "tonight": 0}
    for f in fields:
        lab, typ, req, opts = f["label"], f["type"], f["required"], f.get("options") or []
        fill = fills.get(f["id"])
        no_match, why = False, ""
        if fill and "type_text" in fill and opts:
            if fill.get("kind") == "grad":
                chosen, why = choose_graduation(opts, fill["type_text"])
                no_match = not chosen and bool(why or not fits(opts, fill["type_text"]))
            else:
                no_match = not fits(opts, fill["type_text"])
        if fill and not no_match:
            res["answered"] += req
            res["drafted"] += bool(fill.get("draft"))
            continue
        elif not fill and f["id"] in missing and typ in CHOICES:
            val = value_for(lab, prof, answers, req)
            no_match = bool(opts and val)
            if val == prof["grad"]:
                why = choose_graduation(opts, val)[1]
        if not (req or no_match):
            continue
        cover = bool(re.search(r"cover letter|\bcover\b", lab, re.I)) and typ in ("file", "textarea")
        essay = not his_to_write(lab) and not topic_of(lab).startswith(SAVED_ONLY) and (typ == "textarea" or (
            typ == "text" and len(lab) > 25 and bool(ESSAY.search(lab)) and not NOT_ESSAY.search(lab)))
        if (cover and cover_tonight) or (essay and not cover and _words(lab) in tonight):
            res["tonight"] += 1
            continue
        kind = ("written" if essay or cover else "save" if _saving_helps(cfg, job, answers, f) else "manual")
        item = {"q": f.get("q") or lab or "(a question with no label)", "type": typ, "options": opts, "kind": kind,
                "no_match": no_match, "his": bool(HIS.search(f"{f.get('q', '')} {lab}"))}
        if why:
            item["why"] = why
        res["open" if req else "optional"].append(item)
    return res


# ------------------------------------------------------------------------------------------------ jobs
def saved(job) -> dict | None:
    """form_check.json as it was written, or None."""
    try:
        d = json.loads((job.folder / RESULT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def current(cfg, job) -> dict | None:
    """This job's result with today's saved answers, from the fields already read (no network). None: never checked."""
    d = saved(job)
    if not d or d.get("url") != job.url:
        return None
    if d.get("unreadable"):
        return d
    return {**d, **compare(cfg, job, d.get("form") or [])}


def note(cfg, job) -> str:
    """"2 questions to answer", or "" (ready, not readable, or never checked)."""
    try:
        n = len((current(cfg, job) or {}).get("open") or [])
    except Exception:  # noqa: BLE001 - a damaged result must not break jobstatus or the kit
        return ""
    return f"{n} question{'s' if n > 1 else ''} to answer" if n else ""


def check(cfg, job, reader: Reader | None = None, row: dict | None = None, known=()) -> dict:
    """Read the form of a prepared job (or of a list row with no folder yet) and compare it with what can be answered.
    A prepared job's result goes into its folder as form_check.json."""
    url, company = (job.url, job.company) if job else (row.get("url", ""), row.get("company", ""))
    old = saved(job) if job else None
    keep = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    if old and old.get("url") == url and str(old.get("checked", "")) > keep:
        read = {k: old[k] for k in ("url", "checked", "form", "unreadable") if k in old}
    else:
        read = {"url": url, "checked": date.today().isoformat()}
        try:
            read["form"] = fields_of(url, company, known, reader)
        except NotReadable as e:
            read["unreadable"] = str(e)
    res = read if read.get("unreadable") else {**read, **compare(cfg, job, read.get("form") or [])}
    if job:
        write_atomic(job.folder / RESULT, json.dumps(res, indent=1) + "\n")
    return res


def prepared(store) -> list:
    """Jobs with a resume ready and the form not filled yet, in list order."""
    ids = [r["id"] for r in store.queue()]
    cur = store.current()
    if cur and cur.id not in ids:
        ids.insert(0, cur.id)
    jobs = [store.find_job(i) for i in ids]
    return [j for j in jobs if j and "resume" in j.steps and "application" not in j.steps
            and j.status not in ("applied", "skipped") and not store.is_applied(j.id, j.url)]


def run(cfg, everything: bool = False, reader: Reader | None = None) -> list[dict]:
    """[{company, role, result}] for every prepared job, and with `everything` the next jobs that have no resume yet.
    result: compare()'s, or {"unreadable": why}, or {"skipped": why}."""
    from .store import Store
    from .sweep import boards
    store = Store(cfg)
    reader = reader or Reader()
    known = boards(cfg.jobs_dir, [])
    todo = [(j, None) for j in prepared(store)]
    if everything:
        done = {j.id for j, _ in todo}
        later = []
        for r in store.queue():
            j = store.find_job(r["id"])
            if r["id"] not in done and not (j and "resume" in j.steps) and not store.is_applied(r["id"], r.get("url", "")):
                later.append((None, r))
        todo += later[:NEXT]
    out = []
    for job, row in todo:
        company, role = (job.company, job.role) if job else (row.get("company", ""), row.get("role", ""))
        try:
            result = check(cfg, job, reader, row, known)
        except Skipped as e:
            result = {"skipped": str(e)}
        except Exception as e:  # noqa: BLE001 - one odd form never stops the others
            result = {"skipped": f"the check failed ({type(e).__name__}: {' '.join(str(e).split())[:100]})"}
        out.append({"company": company, "role": role, "result": result})
    return out


# ------------------------------------------------------------------------------------------------ report
def grouped(results: list[dict]) -> list[dict]:
    """Open questions over all jobs, the most frequent first: the item plus "jobs", how many forms ask it."""
    groups: dict = {}
    for n, r in enumerate(results):
        res = r["result"]
        for required, key in ((True, "open"), (False, "optional")):
            for item in res.get(key) or []:
                # The same topic in other words is one question, whatever each form's choices make of it.
                topic = topic_of(item["q"])
                key_of = topic or (_words(item["q"]), item["kind"])
                g = groups.setdefault(key_of, {**item, "seen": set(), "required": required})
                if topic:
                    g["options"] = [o for o in dict.fromkeys(g["options"] + item["options"])
                                    if not re.match(r"\s*((please )?(select|choose)\b|-+\s*$)", o, re.I)]
                    if item["kind"] == "save":  # still unsaved somewhere: offer to save it
                        g["kind"] = "save"
                g["seen"].add(n)
                g["required"] |= required
                g["no_match"] |= item["no_match"]
    for g in groups.values():
        g["jobs"] = len(g.pop("seen"))
    return sorted(groups.values(), key=lambda g: (-g["jobs"], not g["required"]))  # ties keep the forms' order


def status(result: dict) -> str:
    if result.get("skipped"):
        return f"not checked, {result['skipped']}"
    if result.get("unreadable"):
        return result["unreadable"]
    return f"{len(result['open'])} open" if result["open"] else "ready"


def _line(g: dict) -> str:
    opts = [o for o in g["options"] if o]
    more = " / ..." if len(opts) > SHOWN else ""
    choices = f"  (choices: {' / '.join(opts[:SHOWN])}{more})" if opts else ""
    extra = ("  [yours]" if g["his"] and g["kind"] != "save" else "") + ("" if g["required"] else "  [optional]") + \
        (f"  [{g['why']}]" if g.get("why") else
         "  [your saved answer is none of the choices]" if g["no_match"] else "")
    return f"  {g['jobs']} job(s): {g['q'][:200]}{choices}{extra}"


def report(results: list[dict], how_to: bool = True) -> list[str]:
    """The job lines, then the open questions grouped over all jobs; `how_to` adds the lines to paste."""
    if not results:
        return ["No prepared jobs to check (a job is prepared when its resume is ready)."]
    lines = [f"{r['company']} | {r['role']}: {status(r['result'])}" for r in results]
    groups = grouped(results)
    if not groups:
        return lines
    parts = (("Open questions, the most frequent first:", lambda g: g["kind"] == "save" and not g["his"]),
             ("Yours to decide (never guessed):", lambda g: g["kind"] == "save" and g["his"]),
             ("A saved line can't answer these; answer them on the form (or change the answer you already have):",
              lambda g: g["kind"] == "manual"),
             ("Written questions with no draft yet (drafted when the form is filled, or yours):",
              lambda g: g["kind"] == "written"))
    for title, belongs in parts:
        some = [g for g in groups if belongs(g)]
        if some:
            lines += ["", title] + [_line(g) for g in some]
    add = [g for g in groups if g["kind"] == "save"]
    if add and how_to:
        lines += ["", "To answer them: python -m resume_tools formcheck --answer (or `formcheck --answer`), or add "
                      "these lines to data/application_answers.md with your answer after the colon:"]
        lines += [f"- {answer_key(g['q'])}: " for g in add]
    return lines


# ------------------------------------------------------------------------------------------------ answering
# The same thing asked by different companies in their own words. One reply can answer all of a group, each saved under its
# own question and only where the form offers that reply. A wrong group goes to an employer, so a question that can be read
# another way stays on its own. Never in a group: agreements to sign, start dates, and working on site or relocating (the
# city and the schedule differ, and a "Yes" is a promise).
NEVER_ALIKE = re.compile(r"arbitration|\bstart(s|ing)?\b|\bif (yes|so|you)\b|\bexplain\b|\brelatives?\b|family|spouse|"
                         r"relocat|on-?site|in-?office|hybrid", re.I)
NOT_WORKED_HERE = (r"\b(for|at|in|of|by) an? |government|military|another|\bother\b|\bknow\b|anyone|referr|verify|"
                   r"terminat|applied")
NOT_ABOUT_HIM = r"experience|accommodat|transgender|pronoun|pay gap|hispanic|latin"
# (name, what it asks, what asks something else); a "yes or no" group only takes a plain question that starts as one.
ALIKE = [(name, yes_no, re.compile(pattern, re.I), re.compile(other, re.I)) for name, yes_no, pattern, other in [
    ("Did you work here before?", True,
     r"(previously|ever)\b.{0,10}\b(employed|worked|interned) (for|at|by|here)\b|"
     r"\b(former(ly)?|current(ly)?)\b.{0,30}\bemployee\b|\bworked (for|at) [^?]{1,40}\bbefore\b", NOT_WORKED_HERE),
    ("Did you apply here before?", True, r"\b(previously|ever) applied (to|for|at|here)\b", r"government|\ban? "),
    ("Are you bound by a non-compete?", True, r"non-?compet",
     rf"^(?!{IS_BOUND})|{NOT_PLAIN}|\b(agree|sign|signing|willing|accept)\b|notice period"),
    ("Do you need sponsorship?", True, r"\b(require|need)\b.{0,100}\bsponsor", r"authori[sz]ed|eligible|" + OTHER_VISA_QUESTION.pattern),
    ("May you work in the US?", True, r"(authori[sz]ed|eligible|legally (able|permitted)|legal right)\b.{0,40}\bwork",
     r"sponsor|\bvisa\b|requir|\bneed|" + OTHER_VISA_QUESTION.pattern),
    ("Are you 18 or older?", True,
     r"\b(at least|over|age of) 18\b|\b18 (years )?((of age|old) )?(or|and) (older|over|above)",
     r"\bunder\b|younger|less than|below|months|weeks|experience"),
    ("Do you have a disability?", False, r"disabilit", NOT_ABOUT_HIM),
    ("Are you a veteran?", False, r"veteran|armed forces", NOT_ABOUT_HIM),
    ("What is your gender?", False, r"\bgender\b", rf"{YES_NO.pattern}|{NOT_ABOUT_HIM}"),
    ("What is your race or ethnicity?", False, r"\brace\b(?! condition)|\bracial|ethnic", rf"{YES_NO.pattern}|{NOT_ABOUT_HIM}"),
    ("Test scores and degrees you may not have", False, r"^(sat|act|gre) score|^gpa \((graduate|doctorate)\)", r"(?!)"),
    ("Where do you live?", False, r"state of residence|province do you|currently reside",
     rf"{YES_NO.pattern}|country")]]
PERMISSION = ("Do you need sponsorship?", "May you work in the US?")


def alike(question: str, companies: tuple = (), job_us: bool = False) -> str:
    """The group of questions this one belongs to, or ''. `companies` ask it; `job_us`: all their jobs are in the US."""
    question = " ".join(question.replace("*", " ").replace("✱", " ").split())
    if NEVER_ALIKE.search(question) or (re.search(r"agreement", question, re.I) and not re.search(r"non-?compet", question, re.I)):
        return ""
    for name, yes_no, pattern, other in ALIKE:
        if not pattern.search(question) or other.search(question):
            continue
        if yes_no and not (YES_NO.search(question) and (name == "Are you bound by a non-compete?" or not (
                NEGATED.search(question) or WITHOUT.search(question)))):
            continue
        if name in PERMISSION:  # the saved answers are about the US: no other country, and no word that may be one
            for company in companies:
                question = re.sub(rf"(?<!\w){re.escape(company.strip())}(?!\w)", " ", question, flags=re.I) if company.strip() else question
            if not _asks_about_us(question, "", job_us):
                continue
        return name
    return ""


def pick(item: dict, reply: str) -> str:
    """What to save for this typed reply (a choice may be given by its number), or "" when the form would not take
    it as read back from application_answers.md."""
    reply = " ".join(reply.split())
    opts = [o for o in item["options"] if o]
    if not opts:
        return reply
    if reply not in opts and reply.isdecimal() and 1 <= int(reply) <= len(opts):
        reply = opts[int(reply) - 1]
    value = _first(reply)  # a saved line is cut at " (" and ";"
    found = fits(opts, value) if item["type"] in ("combobox", "listbox") else choose(opts, value)
    return reply if found else ""


def answer(results: list[dict], ask, save, say) -> int:
    """`formcheck --answer`: the open questions one by one; an empty reply skips. ask(prompt) -> what was typed,
    save(question, answer) -> the line written. Returns how many were saved."""
    groups = [g for g in grouped(results) if g["kind"] == "save"]
    if not groups:
        say("\nNo open question that a saved line can answer.")
        return 0
    say(f"\n{len(groups)} question(s). Type your answer, or press Enter to skip (Ctrl+C stops).")
    n = 0
    for i, g in enumerate(groups, 1):
        say(f"\n{i}/{len(groups)}, asked by {g['jobs']} job(s)" + ("" if g["required"] else " [optional]")
            + (" [yours to decide]" if g["his"] else ""))
        say(f"  {g['q']}")
        opts = [o for o in g["options"] if o]
        for j, o in enumerate(opts[:SHOWN], 1):
            say(f"    {j}. {o}")
        if len(opts) > SHOWN:
            say(f"    ... and {len(opts) - SHOWN} more (type the one you want)")
        while True:
            try:
                reply = ask("  answer> ").strip()
            except (EOFError, KeyboardInterrupt):
                say("")
                return n
            if not reply:
                break
            value = pick(g, reply)
            if value:
                say("  " + save(answer_key(g["q"]), value))
                n += 1
                break
            say("  A saved line with that would not pick a choice on this form. Try another, or press Enter to skip "
                "and choose it on the form.")
    return n
