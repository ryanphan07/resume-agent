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
import json
import queue
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .data import Config, load_project

PORT = 8765
EVENTS: "queue.Queue[dict]" = queue.Queue()

STOP = set("a an the and or of to in for on at by with your you are is do does did will be this that what which please "
           "if any have has from as we our us it its can how".split())


# ------------------------------------------------------------------------------------------------ profile
def _first(s: str) -> str:
    return re.split(r"\s+\(|;|\. (?=[A-Z])", s.strip())[0].strip().rstrip(".")


def profile(cfg: Config) -> dict:
    """Your standard answers, cleaned into plain values (from data/application_answers.md)."""
    from .cli import saved_answers
    raw = {k.lower(): v for k, v in saved_answers(cfg)}
    get = lambda *keys: next((raw[k] for k in raw for key in keys if key in k), "")
    name = get("name")
    first = re.search(r"first:\s*([^,)]+)", name)
    last = re.search(r"last:\s*([^,)]+)", name)
    full = _first(name)
    p = {
        "full_name": full,
        "first_name": first.group(1).strip() if first else full.split()[0] if full else "",
        "last_name": last.group(1).strip() if last else full.split()[-1] if full else "",
        "email": _first(get("email")),
        "phone": (re.search(r"\+?[\d][\d ()+.-]{8,}\d", get("phone")) or re.search(r".*", "")).group(0).strip(),
        "location": _first(get("location")),
        "linkedin": _first(get("linkedin")),
        "github": _first(get("github")),
        "school": _first(get("school")),
        "degree": "Bachelor's",
        "discipline": "Computer Science",
        "grad": "May 2027", "grad_month": "May", "grad_year": "2027",
        "start": _first(get("earliest start", "start date")) or "June 2027",
        "authorized": _first(get("authorized to work", "work authorization")),
        "sponsorship": _first(get("sponsorship")),
        "gender": _first(get("gender")),
        "race": _first(get("race")),
        "hispanic": "No" if re.search(r"hispanic or latino:\s*no", get("race"), re.I) else "",
        "veteran": _first(get("veteran")),
        "disability": get("disability").strip(),
        "heard": "Job board",
        "sms": _first(get("sms")) or "No",
        "previously": _first(get("previously")) or "No",
        "gpa": re.search(r"\d\.\d+", get("gpa")).group(0) if re.search(r"\d\.\d+", get("gpa")) else "",
        "languages": _first(get("languages")) or "English",
    }
    p["website"] = p["github"]
    return p


# (label pattern, profile key or literal); first match wins. Order matters (specific before general).
RULES = [
    (r"18 years|age of 18|at least 18", "literal:Yes"), (r"security clearance|active clearance", "literal:No"),
    (r"non-?compete|non-?solicit", "literal:No"),
    (r"\bfirst name|given name|legal first", "first_name"), (r"\blast name|family name|surname|legal last", "last_name"),
    (r"preferred (first )?name", "first_name"), (r"^(full )?name\b|your name|legal name", "full_name"),
    (r"e-?mail", "email"), (r"phone|mobile", "phone"),
    (r"linkedin", "linkedin"), (r"github", "github"), (r"website|portfolio|personal (site|url)|other (url|link)", "website"),
    (r"sponsor|visa", "sponsorship"),
    (r"authori[sz]ed|legally (able|eligible|permitted)|eligible to work|right to work|work authori", "authorized"),
    (r"hispanic|latin", "hispanic"), (r"\brace\b|ethnic", "race"), (r"gender|sex\b", "gender"),
    (r"veteran", "veteran"), (r"disabilit", "disability"),
    (r"school|university|college|institution", "school"), (r"\bdegree\b", "degree"),
    (r"discipline|major|field of study|area of study", "discipline"),
    (r"graduation (month)|month of graduation", "grad_month"), (r"graduation (year)|year of graduation|class of", "grad_year"),
    (r"graduat|expected (completion|grad)", "grad"),
    (r"start date|earliest (start|available)|when can you start|availability", "start"),
    (r"how did you (hear|find|learn)|where did you (hear|find)|source", "heard"),
    (r"text message|sms", "sms"), (r"previously (worked|employed|applied)|ever (worked|been employed)|former employee", "previously"),
    (r"\bgpa\b|grade point", "gpa"), (r"languages? (do you )?speak|languages\b", "languages"),
    (r"(current )?(city|location)|where are you (located|based)|address", "location"),
]
CONSENT = re.compile(r"privacy|consent|acknowledg|data (processing|protection)|i (have read|understand|agree)|terms", re.I)
ESSAY = re.compile(r"why|describe|tell us|explain|what (interests|excites|draws|motivates|makes)|share|walk us|example|"
                   r"how would you|how have you|a time|project|challenge|proud|interest|anything else|additional information|"
                   r"cover letter|summary|about yourself", re.I)
NOT_ESSAY = re.compile(r"salary|compensation|pronoun|url|link|website|address|phone|email|name", re.I)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).strip()


def choose(options: list[str], want: str) -> str | None:
    """The option that best matches the desired answer (exact, yes/no, then shared words)."""
    if not options or not want:
        return None
    w = _norm(want)
    opts = [(o, _norm(o)) for o in options if o and _norm(o) not in ("", "select", "select one", "please select")]
    for o, n in opts:
        if n == w:
            return o
    yn = re.match(r"^(yes|no)\b", w)
    if yn:
        hits = [o for o, n in opts if re.match(rf"^{yn.group(1)}\b", n)]
        if hits:
            return min(hits, key=len)
    for o, n in opts:
        if n.startswith(w) or w.startswith(n) and len(n) > 3:
            return o
    ww = {x for x in w.split() if x not in STOP}
    best, score = None, 0.0
    for o, n in opts:
        on = {x for x in n.split() if x not in STOP}
        if not on or not ww:
            continue
        sc = len(on & ww) / len(on | ww)
        if sc > score:
            best, score = o, sc
    if best and score >= 0.34:
        return best
    if re.search(r"decline|prefer not|don.t wish", w):
        return next((o for o, n in opts if re.search(r"decline|prefer not|don t wish|not to (say|answer|disclose)", n)), None)
    return None


def value_for(label: str, prof: dict, answers: list[tuple[str, str]], required: bool) -> str:
    lab = (label or "").strip()
    for pat, key in RULES:
        if re.search(pat, lab, re.I):
            if key.startswith("literal:"):
                return key.split(":", 1)[1]
            v = prof.get(key, "")
            if key == "gpa" and not required:
                return ""
            return v
    from .cli import match_answer
    return _first(match_answer("- " + lab, answers)) if answers else ""


# ------------------------------------------------------------------------------------------------ the plan
def build_plan(cfg: Config, job, fields: list[dict], claude: str | None, env: dict | None, log=print) -> dict:
    """fields: [{id, label, type, options, required}] -> {fills: [{id, value}], missing: [ids], notes: [...]}."""
    from .cli import saved_answers, write_for_job
    from .writer import drafted
    prof, answers = profile(cfg), saved_answers(cfg)
    fills, missing, essays, notes = [], [], [], []
    have_cover = job.cover_pdf.exists() if job else False
    draft_text = drafted(job) if job else ""
    drafts = {m.group(1).strip().lower(): m.group(2).strip()
              for m in re.finditer(r"^### (.+?)\n(.*?)(?=^### |\Z)", draft_text, re.M | re.S)}

    def draft_for(label: str) -> str:
        key = label.strip().lower()
        for q, a in drafts.items():
            if q[:60] in key or key[:60] in q:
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
            elif req:
                missing.append(fid)
            continue
        if typ == "checkbox":
            if CONSENT.search(lab):
                fills.append({"id": fid, "check": True})
                notes.append(f"Checked: {lab[:70]}")
            elif req:
                missing.append(fid)
            continue
        if typ == "textarea" and re.search(r"cover letter", lab, re.I):
            essays.append((fid, "__cover_text__", req))
            continue
        val = value_for(lab, prof, answers, req)
        if typ in ("select", "radio", "buttons", "checkboxes"):
            pick = choose(opts, val) if val else None
            if pick:
                fills.append({"id": fid, "option": pick})
            elif req or val:
                missing.append(fid)
            continue
        if typ in ("combobox", "listbox"):  # listbox: Workday's "Select One" dropdown buttons
            if val:
                fills.append({"id": fid, "type_text": val})
            elif req:
                missing.append(fid)
            continue
        long = typ == "textarea" or (ESSAY.search(lab) and not NOT_ESSAY.search(lab) and len(lab) > 25)
        if long and not (val and re.search(r"\b(hear|source)\b", lab, re.I)):
            d = draft_for(lab)
            if d:
                fills.append({"id": fid, "value": d})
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
    edits: dict = {}  # question -> {q, draft, final}: drafted answers as Ryan left them (for the writing style)


STATE = _State()


def _ids(url: str) -> set[str]:
    # uuid (Lever/Ashby), long number (Greenhouse), or a Workday requisition id like _JR-0012345 / _R12345
    return set(re.findall(r"[0-9a-f]{8}-[0-9a-f-]{27}|(?<=_)[a-z]{1,4}-?\d{4,}|\d{6,}", (url or "").lower()))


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

    def do_GET(self):
        if self.path.startswith("/resume-agent.user.js"):
            return self._send(200, userscript(), "text/javascript; charset=utf-8")
        if self.path.startswith("/status"):
            j = STATE.current
            return self._send(200, {"ok": True, "job": f"{j.company} | {j.role}" if j else None})
        self._send(404, {"ok": False})

    def do_POST(self):
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        except json.JSONDecodeError:
            return self._send(400, {"ok": False})
        if req.get("token") != STATE.token:
            return self._send(403, {"ok": False, "error": "bad token: reinstall the userscript (autofill install)"})
        if self.path.startswith("/plan"):
            job = job_for(req.get("url", ""))
            if not job:
                return self._send(200, {"ok": False, "error": "This page isn't a job on your list, so nothing was filled."
                                        if _ids(req.get("url", "")) else "No job in progress: start kitpilot."})
            try:
                plan = build_plan(STATE.cfg, job, req.get("fields") or [], STATE.claude, STATE.env, log=lambda *_: None)
            except Exception as e:  # noqa: BLE001 - report to the panel, keep the server alive
                return self._send(200, {"ok": False, "error": f"{type(e).__name__}: {e}"})
            plan.update(ok=True, job=f"{job.company} | {job.role}", resume=_file(job.pdf),
                        cover=_file(job.cover_pdf) if job.cover_pdf.exists() else None)
            STATE.filled.add(job.id)
            EVENTS.put({"type": "filled", "url": req.get("url"), "missing": len(plan["missing"])})
            return self._send(200, plan)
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
        if self.path.startswith("/submitted"):
            if STATE.edits:
                try:
                    from .style import record_edits
                    record_edits(STATE.cfg, job_for(req.get("url", "")) or STATE.current, list(STATE.edits.values()))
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


def userscript() -> str:
    tmpl = (Path(__file__).parent / "data" / "autofill.user.js").read_text(encoding="utf-8")
    port = (STATE.cfg.autofill_port if STATE.cfg else 0) or PORT
    return tmpl.replace("__TOKEN__", STATE.token).replace("__PORT__", str(port))
