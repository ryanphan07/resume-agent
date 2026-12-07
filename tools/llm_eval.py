"""Compare local models on the agent's two local-model jobs (fit screening, inbox sorting), using the agent's own
code (LocalLLM.screen, classify_email), so prompts, temperature, max_tokens and JSON schemas match findjobs/inbox.

Everything it reads and writes lives in jobs/eval/ (never committed):
  postings.jsonl  frozen posting texts (`freeze`)     labels.json   hand labels for those postings
  emails.jsonl    test emails with truth_status / truth_company   results_<name>.jsonl, report.json

Run from the resume-agent folder (Windows, where the GPU is):
  python tools/llm_eval.py freeze
  python tools/llm_eval.py run qwen4 C:\\AI\\models\\...\\Qwen4-...-00001-of-00002.gguf
  python tools/llm_eval.py run 9b C:\\AI\\models\\Qwen3.5-9B-Q4_K_M.gguf
  python tools/llm_eval.py score qwen4 9b
The server is the one in jobs/local_llm.json; each model gets the same per-family llama-server args the agent uses.
It runs on port 8091, so a nightly job's server is never reused or stopped.
"""

from __future__ import annotations

import csv
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from resume_tools.cli import email_action  # noqa: E402
from resume_tools.localllm import LocalLLM, avail_gb, classify_email  # noqa: E402

HERE = ROOT / "jobs" / "eval"
PORT = 8091
MAX_POSTINGS = 45
LOG = HERE / "progress.log"


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def jl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


# ------------------------------------------------------------------ freeze
def _jobs() -> list[dict]:
    """Postings Ryan has judged (applied, skipped for a requirement) first, then the queue."""
    jd = ROOT / "jobs"
    out, seen, per_co = [], set(), {}

    def add(row, source, why=""):
        url = (row.get("url") or "").strip()
        co = row.get("company", "")
        if not url or url in seen or per_co.get(co, 0) >= 4:  # cap per company so one employer can't dominate
            return
        seen.add(url)
        per_co[co] = per_co.get(co, 0) + 1
        out.append({"id": row.get("id", ""), "company": row.get("company", ""), "role": row.get("role", ""),
                    "url": url, "source": source, "skip_reason": why})

    for line in (jd / "history.jsonl").read_text(encoding="utf-8").splitlines():
        h = json.loads(line)
        why = h.get("reason", "")
        if h.get("event") == "skipped" and why and not why.startswith(("posting gone", "form not")):
            add(h, "skipped", why)
    with open(jd / "applied.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            add(r, "applied")
    for line in (jd / "history.jsonl").read_text(encoding="utf-8").splitlines():
        h = json.loads(line)
        if h.get("event") in ("applied", "started", "prepped"):
            add(h, "applied")
    with open(jd / "queue.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            add(r, "queue")
    return out


def freeze() -> None:
    from resume_tools.fetch import FetchError, fetch_posting
    p = HERE / "postings.jsonl"
    have = {json.loads(l)["url"] for l in p.read_text(encoding="utf-8").splitlines()} if p.exists() else set()
    n = len(have)
    for j in _jobs():
        if n >= MAX_POSTINGS:
            break
        if j["url"] in have:
            continue
        try:
            post = fetch_posting(j["url"])
        except (FetchError, httpx.HTTPError, ValueError) as e:
            log(f"freeze: skip {j['company']} ({e.__class__.__name__})")
            continue
        except Exception as e:  # noqa: BLE001
            log(f"freeze: skip {j['company']} ({e.__class__.__name__}: {str(e)[:80]})")
            continue
        if len(post.text) < 500:
            log(f"freeze: skip {j['company']} (only {len(post.text)} chars)")
            continue
        j["text"] = post.text
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(j) + "\n")
        n += 1
        log(f"freeze: {n:>2} {j['source']:8} {j['company']} | {j['role'][:50]} ({len(post.text)} chars)")
    log(f"freeze: done, {n} postings")


# ------------------------------------------------------------------ run
def run(name: str, model: str) -> None:
    agent = json.loads((ROOT / "jobs" / "local_llm.json").read_text(encoding="utf-8"))
    conf = {"server": agent["server"], "model": model, "fallback_model": "", "port": PORT, "ctx": agent.get("ctx", 8192),
            "extra_args": agent.get("extra_args", []), "enabled": True, "min_free_gb": 0}
    postings = jl(HERE / "postings.jsonl")
    emails = jl(HERE / "emails.jsonl") if (HERE / "emails.jsonl").exists() else []
    out_p = HERE / f"results_{name}.jsonl"
    out_p.write_text("", encoding="utf-8")

    def rec(d):
        with open(out_p, "a", encoding="utf-8") as f:
            f.write(json.dumps(d) + "\n")

    llm = LocalLLM(conf=conf, log=log)
    if llm.healthy():
        sys.exit(f"Something already answers on port {PORT}; stop it first.")
    before = avail_gb()
    log(f"{name}: loading {Path(model).name} (Windows has {before} GB available)")
    try:
        llm.__enter__()
    except RuntimeError as e:
        rec({"kind": "load", "ok": False, "error": str(e), "avail_before_gb": before})
        log(f"{name}: load failed: {e}")
        return
    rec({"kind": "load", "ok": True, "seconds": llm.load_seconds, "avail_before_gb": before,
         "avail_loaded_gb": avail_gb()})
    try:
        for i, p in enumerate(postings, 1):
            t = time.time()
            try:
                res, err = llm.screen(p["text"]), None
            except Exception as e:  # noqa: BLE001
                res, err = None, f"{e.__class__.__name__}: {str(e)[:200]}"
            secs = round(time.time() - t, 1)
            rec({"kind": "fit", "id": p["id"], "url": p["url"], "result": res, "error": err, "seconds": secs,
                 "avail_gb": avail_gb()})
            log(f"{name}: fit {i}/{len(postings)} {p['company'][:30]} -> {(res or {}).get('fit', 'ERR')} ({secs} s)")
        for i, e in enumerate(emails, 1):
            t = time.time()
            try:
                res, err = classify_email(llm, e["from"], e["subject"], e["snippet"], e["companies"]), None
            except Exception as ex:  # noqa: BLE001
                res, err = None, f"{ex.__class__.__name__}: {str(ex)[:200]}"
            rec({"kind": "email", "eid": e["eid"], "result": res, "error": err, "seconds": round(time.time() - t, 1)})
            log(f"{name}: email {i}/{len(emails)} -> {(res or {}).get('status', 'ERR')}")
    finally:
        llm.__exit__(None, None, None)
    log(f"{name}: done")


# ------------------------------------------------------------------ score
def score(models: list[str]) -> None:
    D = HERE
    MODELS = models
    _lab = json.loads((D / "labels.json").read_text(encoding="utf-8"))
    labels, excluded = _lab["labels"], _lab["excluded"]
    emails = {e["eid"]: e for e in jl(D / "emails.jsonl")}

    # The agent's hard flags (apply_fit). truth() returns True/False, or None = not scored (ambiguous / not stated).
    FLAGS = {
        "years>=2": (lambda r: r.get("years_required", 0) >= 2,
                     lambda L: None if L["years_min"] is None else L["years_min"] >= 2),
        "MS/PhD": (lambda r: r.get("degree_required") in ("MS", "PhD"), lambda L: L["degree"] in ("MS", "PhD")),
        "citizenship": (lambda r: bool(r.get("us_citizenship_required")),
                        lambda L: {"yes": True, "no": False}.get(L["citizenship"])),
        "clearance": (lambda r: bool(r.get("clearance_required")),
                      lambda L: {"yes": True, "no": False}.get(L["clearance"])),
    }

    def hard_fail(L):  # a requirement that rules Ryan out (citizenship not counted: he is authorized to work)
        return (L["years_min"] or 0) >= 2 or L["degree"] in ("MS", "PhD") or L["clearance"] == "yes"


    report, per_posting = {}, {}
    for m in MODELS:
        p = D / f"results_{m}.jsonl"
        if not p.exists():
            continue
        rows = jl(p)
        load = next((r for r in rows if r["kind"] == "load"), {})
        fits = [r for r in rows if r["kind"] == "fit"]
        mails = [r for r in rows if r["kind"] == "email"]
        R = {"load": load, "fit_n": len(fits), "fit_errors": [r["id"] for r in fits if r["error"]]}
        ok = [r for r in fits if r["result"] and r["id"] in labels]
        R["fit_scored"] = len(ok)
        R["fit_seconds_mean"] = round(sum(r["seconds"] for r in fits) / max(len(fits), 1), 1)
        R["fit_seconds_max"] = max((r["seconds"] for r in fits), default=0)
        R["fit_minutes_total"] = round(sum(r["seconds"] for r in fits) / 60, 1)
        flags, mistakes = {}, []
        for name, (pred, truth) in FLAGS.items():
            c = Counter()
            for r in ok:
                L = labels[r["id"]]
                t, y = truth(L), pred(r["result"])
                if t is None:
                    c["unscored_said_yes" if y else "unscored_said_no"] += 1
                    continue
                k = "tp" if t and y else "miss" if t else "false_alarm" if y else "tn"
                c[k] += 1
                if k in ("miss", "false_alarm"):
                    mistakes.append(f"#{L['idx']} {L['company']}: {name} {k} (model {r['result'].get('years_required') if name == 'years>=2' else r['result'].get('degree_required') if name == 'MS/PhD' else y}; truth {L['years_min'] if name == 'years>=2' else L['degree'] if name == 'MS/PhD' else t})")
                per_posting.setdefault(r["id"], {})[f"{m}:{name}"] = k
            flags[name] = dict(c)
        R["flags"] = flags
        R["flag_errors_total"] = sum(v.get("miss", 0) + v.get("false_alarm", 0) for v in flags.values())
        R["flag_mistakes"] = mistakes
        R["years_exact"] = f"{sum(1 for r in ok if r['result'].get('years_required') == labels[r['id']]['years_min'])}/{sum(1 for r in ok if labels[r['id']]['years_min'] is not None)}"
        R["role_type_agree"] = f"{sum(1 for r in ok if r['result'].get('role_type') == labels[r['id']]['role_type'])}/{len(ok)}"
        # Fit score vs reality: Ryan's applications should score 7+, postings with a disqualifying requirement should not.
        app = [r["result"]["fit"] for r in ok if labels[r["id"]]["ryan"] == "apply"]
        bad = [r["result"]["fit"] for r in ok if hard_fail(labels[r["id"]])]
        R["fit_on_ryans_applications"] = {"n": len(app), "7+": sum(f >= 7 for f in app), "mean": round(sum(app) / max(len(app), 1), 1)}
        R["fit_on_disqualifying_postings"] = {"n": len(bad), "7+": sum(f >= 7 for f in bad), "mean": round(sum(bad) / max(len(bad), 1), 1)}
        R["fit_on_junk_pages"] = {excluded[r["id"]]["company"]: (r["result"] or {}).get("fit") for r in fits
                                  if r["id"] in excluded and r["result"]}
        # emails
        E = Counter()
        wrong = []
        for r in mails:
            e = emails[r["eid"]]
            res = r["result"]
            if not res:
                E["error"] += 1
                continue
            st, co, conf = res.get("status"), res.get("company", ""), float(res.get("confidence", 0) or 0)
            right_status = st == e["truth_status"]
            right_co = co in e["truth_company"]
            E["status_right"] += right_status
            E["status_and_company_right"] += right_status and right_co
            # The agent's own rule (cli.email_action). Each email may carry "current_status" (what the Sheet says
            # for that company); otherwise the application is taken to be at "Applied".
            apps = {c: "Applied" for c in e["companies"]}
            if e.get("current_status") and co in apps:
                apps[co] = e["current_status"]
            action = {"dismiss": "auto-dismiss", "update": "auto-update", "ask": "left for Ryan"}[
                email_action(st, co, conf, apps)]
            E[action] += 1
            if action != "left for Ryan" and not (right_status and (action == "auto-dismiss" or right_co)):
                E["WRONG_AUTO_ACTION"] += 1
                wrong.append(f"{r['eid']}: {action} as {st}/{co or '-'} ({conf:.2f}); truth {e['truth_status']}")
        R["email"] = dict(E)
        R["email_n"] = len(mails)
        R["email_wrong_auto"] = wrong
        R["email_seconds_mean"] = round(sum(r["seconds"] for r in mails) / max(len(mails), 1), 1)
        R["avail_gb_min_during_fit"] = min((r["avail_gb"] for r in fits if r.get("avail_gb") is not None), default=None)
        report[m] = R

    (D / "report.json").write_text(json.dumps({"models": report, "per_posting": per_posting}, indent=1), encoding="utf-8")
    for m, R in report.items():
        print(f"\n=== {m} ===")
        print(json.dumps(R, indent=1))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    HERE.mkdir(parents=True, exist_ok=True)
    if cmd == "freeze":
        freeze()
    elif cmd == "run" and len(sys.argv) == 4:
        run(sys.argv[2], sys.argv[3])
    elif cmd == "score" and len(sys.argv) > 2:
        score(sys.argv[2:])
    else:
        sys.exit(__doc__)
