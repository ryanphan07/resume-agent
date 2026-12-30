"""One application in plain words, for the Apply board and the chats it opens: what was done for it, and what is left
for Ryan. Everything here is read from the job's folder; nothing is guessed and no model is asked."""

from __future__ import annotations

import re

# Never handed to a chat: the model needs none of it to talk about an application.
PRIVATE = re.compile(r"\b(first|last|middle|full|legal|preferred) name|^name\b|e-?mail|phone|mobile|address|street|zip|postal|birth|\bssn\b|social security"
                     r"|gender|\bsex\b|\brace\b|ethnic|hispanic|latin[oxa]|veteran|disab|pronoun|lgbt|transgender|sexual|religio|marital|criminal|felony|convict", re.I)


def section(notes: str, title: str) -> str:
    """The text under one "## title..." heading of notes.md."""
    m = re.search(rf"^## {re.escape(title)}[^\n]*\n(.*?)(?=^## |\Z)", notes, re.M | re.S)
    return m[1].strip() if m else ""


def points(text: str, limit: int = 12) -> list[str]:
    """The bullets of a section, each on one line, without the Markdown."""
    out = []
    for line in text.splitlines():
        if re.match(r"\s*[-*] ", line):
            out.append(re.sub(r"^\s*[-*] ", "", line).strip())
        elif out and line.startswith("  ") and line.strip():
            out[-1] += " " + line.strip()
    return [re.sub(r"\*\*|`", "", x)[:400] for x in out[:limit]]


def _plural(n: int, one: str) -> str:
    return f"{n} {one}" + ("" if n == 1 else "s")


def made(view: dict, notes: str) -> str:
    """How this resume came about, in one line."""
    base, mode = view.get("base") or "", view.get("mode") or ""
    start = f"Started from your {base} resume" if base else "Started from one of your base resumes"
    m = re.search(r"custom \(Claude (\w+)", notes)
    if "custom" in mode or m:
        by = f"Claude ({m[1].capitalize()})" if m else "Claude"
        return f"{start}, then {by} tailored it to the posting" + (", reusing the one from a nearly identical job" if "reused" in mode else "")
    if mode.startswith("fast"):
        return f"{start}. This PC put what the posting asks for first; no AI was used"
    if mode == "reused":
        return "Started from the resume of a similar job"
    return start


def done(view: dict, notes: str, app: dict | None = None, live: dict | None = None) -> list[dict]:
    """[{t: what, d: details, items: [...]}] in the order it happened. `live`: the application on screen, if it is this one."""
    out = []

    def add(t: str, d: str = "", items=()) -> None:
        out.append({"t": t, "d": d, "items": list(items)})
    if view.get("posting"):
        add("Read the posting", f"It pays {view['pay']}" if view.get("pay") else "")
    if view.get("resume"):
        cover = re.search(r"\*\*Keyword coverage:\*\* *(\d+/\d+)", notes)
        add("Made the resume", made(view, notes) + (f". It shows {cover[1].replace('/', ' of ')} of the posting's keywords" if cover else ""),
            [re.sub(r"^[A-Z]\d+(\.\d+)?: ", "", x) for x in points(section(notes, "Changes"))])
        if view.get("checked"):
            add("Checked the resume", "One page, and every number and skill on it is in your resumes or your bank")
    if view.get("cover"):
        add("Wrote a cover letter")
    form = view.get("form") or []
    if form and not view.get("applied"):
        ready, drafted = sum(bool(f["a"]) for f in form), sum(bool(f["a"] and f["draft"]) for f in form)
        add("Got the form's answers ready", f"{ready} of {_plural(len(form), 'question')}" + (f", {drafted} of them written for this job" if drafted else ""))
    if live and live.get("stage") == "filled":
        add("Filled in the form", "The page in your browser has the answers and your resume")
    if view.get("applied"):
        add("You submitted it", (app or {}).get("date", ""))
    return out


def left(view: dict, notes: str, app: dict | None = None, live: dict | None = None) -> list[dict]:
    """What Ryan has to do, in order: [{t, d, items}]."""
    out = []

    def add(t: str, d: str = "", items=()) -> None:
        out.append({"t": t, "d": d, "items": list(items)})
    if view.get("applied"):
        status = ((app or {}).get("status") or "").lower()
        if (app or {}).get("next"):
            add(f"Your date for it: {app['next']}")
        if "assessment" in status:
            add("Do the assessment", "Its deadline is in the email. A mock one is under Interviews")
        elif re.search(r"screen|interview|final", status):
            add("Prepare for the interview", "The prep guide and mock interviews are under Interviews")
        elif "offer" in status:
            add("Answer the offer", "Plan the negotiation here before you reply")
        elif (app or {}).get("follow"):
            add("Follow up", "It has been quiet long enough for one short message")
        return out
    stage = (live or {}).get("stage", "")
    if stage not in ("open", "filled"):
        if view.get("listed"):
            add("Press Apply", "It opens the form" + (" and fills it in" if view.get("fills") else "; this site does not fill itself, so you copy the answers"))
    if view.get("check"):
        add("Check these against the posting", "A scan of it found them", [re.sub(r"^Check: ", "", c).replace(" -- ", ": ") for c in view["check"]])
    form = view.get("form") or []
    drafted = [f["q"] for f in form if f["a"] and f["draft"]]
    if drafted:
        add("Read the answers written for this job", "They go out under your name", drafted)
    open_ = [f["q"] for f in form if not f["a"] and f["required"]]
    if open_:
        add(f"Answer {_plural(len(open_), 'question')} yourself", "Nothing saved covers " + ("it" if len(open_) == 1 else "them"), open_)
    elif stage == "filled" and (live or {}).get("missing"):
        n = live["missing"]
        add(f"Fill in {_plural(n, 'field')} on the page", "Outlined in yellow")
    if stage == "filled" and view.get("resume_time", 0) > (live or {}).get("filled", 0) > 0:
        add("Press Open the form again", "The resume changed after the form was filled, so the page still has the old one")
    if stage in ("open", "filled"):
        add("Click Submit on the page", "Nothing here ever does that for you")
    return out


def tell(view: dict, notes: str, app: dict | None = None, live: dict | None = None) -> dict:
    lacks = re.search(r"^- Posting asks for things not in your bank[^:\n]*: *(.+)$", notes, re.M)  # a resume made without AI
    return {"done": done(view, notes, app, live), "left": left(view, notes, app, live),
            "know": points(section(notes, "Gaps"), 6) or ([x.strip() for x in lacks[1].split(",") if x.strip()][:12] if lacks else [])}
