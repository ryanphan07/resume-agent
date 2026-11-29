"""Optional local LLM (llama.cpp's llama-server + Ryan's Qwen GGUFs) for one background job:
screening candidate postings for fit during /findjobs, so the job list gets smarter without using
Claude usage. Resume writing, cover letters, and forms always stay on Claude.

Settings live in jobs/local_llm.json (written by `python -m resume_tools localllm detect`).
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import httpx

from .store import Store

PREFERRED_MODELS = [  # first match wins; text-only screening, so the fast MoE model is a good default
    "Qwen3.6-35B-A3B-UD-Q3_K_XL.gguf", "Qwen3.5-9B-Q4_K_M.gguf", "Qwen3.6-35B-A3B-Q4_K_M.gguf",
    "Qwen3.8-27B-Q4_K_M.gguf", "Qwen3.8-27B-UD-Q5_K_M.gguf",
]
SKIP_DIRS = {"node_modules", ".git", "Windows", "$Recycle.Bin", "Program Files (x86)", "WinSxS", "Microsoft",
             "Packages", "Temp", "cache", "Cache", "site-packages", "__pycache__", ".venv", "venv"}

FIT_SCHEMA = {
    "type": "object",
    "properties": {
        "fit": {"type": "integer", "minimum": 0, "maximum": 10},
        "role_type": {"type": "string", "enum": ["SWE", "Data", "AI", "Other"]},
        "years_required": {"type": "integer", "minimum": 0, "maximum": 20},
        "degree_required": {"type": "string", "enum": ["none", "BS", "MS", "PhD", "unknown"]},
        "us_citizenship_required": {"type": "boolean"},
        "clearance_required": {"type": "boolean"},
        "new_grad_friendly": {"type": "boolean"},
        "reason": {"type": "string", "maxLength": 160},
    },
    "required": ["fit", "role_type", "years_required", "degree_required", "us_citizenship_required",
                 "clearance_required", "new_grad_friendly", "reason"],
}

PROFILE = """Candidate: new-grad software engineer, UC Berkeley B.A. Computer Science, graduating May 2027, earliest
start June 2027, California (Bay Area preferred), authorized to work in the US without sponsorship. 0 years of
full-time experience (internships only).
Strengths: backend services in Python/FastAPI (REST APIs, MCP tools for LLM assistants, OAuth2/Okta, reliability,
OpenTelemetry), SQL and Snowflake (recursive CTEs, RBAC/data governance), data engineering (PostgreSQL, dbt, Airflow,
ELT, data quality tests), LLM applications and local inference (llama.cpp, quantized Qwen models, structured outputs,
LLM evaluation), Docker, Kubernetes, Helm, Terraform, GitHub Actions CI/CD, pytest. Some React. Go, Java, C.
Not a fit for: senior roles, 2+ years required, PhD/MS required, hardware/embedded/mobile/graphics specialists,
pure research scientist roles, security clearance roles. Lacks Spark, Kafka, TypeScript, AWS services."""


def config_path(store: Store) -> Path:
    return store.dir / "local_llm.json"


def load(store: Store) -> dict:
    p = config_path(store)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def detect(store: Store, roots: list[Path] | None = None, max_seconds: float = 120) -> dict:
    """Find llama-server.exe and Ryan's Qwen GGUFs under common folders, and save the choice."""
    home = Path.home()
    roots = roots or [home / d for d in ("Documents", "Downloads", "Desktop", "models", "Models", ".cache", "AppData/Local",
                                         "source", "repos", "Projects", "maneframe", "Maneframe")] + \
        [Path(f"{d}:/") for d in "CDE" if os.name == "nt"]
    servers, models = [], {}
    t0 = time.time()
    for root in roots:
        if not root.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            if time.time() - t0 > max_seconds:
                break
            depth = len(Path(dirpath).relative_to(root).parts)
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".") and depth < 6]
            for f in filenames:
                if f.lower() in ("llama-server.exe", "llama-server"):
                    servers.append(Path(dirpath) / f)
                elif f.endswith(".gguf") and f in PREFERRED_MODELS:
                    models.setdefault(f, Path(dirpath) / f)
    model = next((models[m] for m in PREFERRED_MODELS if m in models), None)
    conf = {"server": str(servers[0]) if servers else "", "model": str(model) if model else "",
            "models_found": [str(p) for p in models.values()], "port": 8089, "ctx": 8192, "enabled": bool(servers and model)}
    config_path(store).write_text(json.dumps(conf, indent=1), encoding="utf-8")
    return conf


class LocalLLM:
    def __init__(self, store: Store):
        self.conf = load(store)
        self.url = f"http://127.0.0.1:{self.conf.get('port', 8089)}"
        self.proc: subprocess.Popen | None = None

    @property
    def available(self) -> bool:
        return bool(self.conf.get("enabled") and Path(self.conf.get("server", "")).exists()
                    and Path(self.conf.get("model", "")).exists())

    def healthy(self) -> bool:
        try:
            return httpx.get(self.url + "/health", timeout=3).status_code == 200
        except httpx.HTTPError:
            return False

    def __enter__(self):
        if not self.healthy():
            args = [self.conf["server"], "-m", self.conf["model"], "--host", "127.0.0.1", "--port",
                    str(self.conf.get("port", 8089)), "-c", str(self.conf.get("ctx", 8192)), "-np", "1", "--jinja"]
            args += self.conf.get("extra_args", [])
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            log = open(Path(self.conf["model"]).with_suffix(".resume-agent.log"), "w")
            self.proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
            for _ in range(300):  # big models can take a few minutes to load
                if self.healthy():
                    break
                if self.proc.poll() is not None:
                    raise RuntimeError("llama-server exited while loading the model (see the .resume-agent.log next to it)")
                time.sleep(1)
            else:
                raise RuntimeError("llama-server didn't become ready in 5 minutes")
        return self

    def __exit__(self, *exc):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def screen(self, posting: str) -> dict:
        body = {
            "messages": [
                {"role": "system", "content": "You screen job postings for one candidate and answer only with JSON.\n" + PROFILE},
                {"role": "user", "content": "Rate how well this posting fits the candidate (0-10; 7+ means apply) and "
                 "extract its hard requirements. years_required = minimum years of full-time experience REQUIRED "
                 "(0 if new grad / none). Posting:\n\n" + posting[:9000]},
            ],
            "temperature": 0.1, "max_tokens": 300, "cache_prompt": True,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "json_schema", "json_schema": {"name": "fit", "schema": FIT_SCHEMA}},
        }
        r = httpx.post(self.url + "/v1/chat/completions", json=body, timeout=600)
        if r.status_code == 400:  # older server without json_schema support: retry unconstrained
            body.pop("response_format")
            r = httpx.post(self.url + "/v1/chat/completions", json=body, timeout=600)
        r.raise_for_status()
        text = r.json()["choices"][0]["message"]["content"]
        start, end = text.find("{"), text.rfind("}")
        return json.loads(text[start:end + 1])


EMAIL_STATUSES = ["Rejected", "Online Assessment", "Recruiter Screen", "Technical Interview", "Final Round", "Offer",
                  "none"]
EMAIL_SCHEMA = {"type": "object", "properties": {
    "company": {"type": "string"}, "status": {"type": "string", "enum": EMAIL_STATUSES},
    "confidence": {"type": "number"}, "reason": {"type": "string"}},
    "required": ["company", "status", "confidence", "reason"]}


def classify_email(llm: "LocalLLM", sender: str, subject: str, text: str, companies: list[str]) -> dict:
    """What a recruiting email means for an application (local model, JSON-schema output)."""
    body = {
        "messages": [
            {"role": "system", "content": "You classify recruiting emails for a job applicant. Answer only with JSON. "
             "status: Rejected (not moving forward), Online Assessment (HackerRank, CodeSignal, take-home), Recruiter "
             "Screen (recruiter wants a call), Technical Interview, Final Round (onsite/final), Offer, or none (an "
             "application confirmation, newsletter, job alert, or anything that doesn't change the application). "
             "company must be one of the applicant's companies, or empty. confidence 0-1."},
            {"role": "user", "content": f"Applicant's companies: {', '.join(companies)}\nFrom: {sender}\n"
             f"Subject: {subject}\n\n{text[:3000]}"}],
        "temperature": 0, "max_tokens": 200, "cache_prompt": True,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_schema", "json_schema": {"name": "email", "schema": EMAIL_SCHEMA}},
    }
    r = httpx.post(llm.url + "/v1/chat/completions", json=body, timeout=300)
    r.raise_for_status()
    text = r.json()["choices"][0]["message"]["content"]
    return json.loads(text[text.find("{"):text.rfind("}") + 1])


def screen_candidates(store: Store, cands: list[dict], top: int, log=print) -> int:
    """Score the top-N unscreened candidates with the local model; results cached in jobs/fit_cache.json."""
    from .fetch import FetchError, fetch_posting
    cache_p = store.dir / "fit_cache.json"
    cache = json.loads(cache_p.read_text(encoding="utf-8")) if cache_p.exists() else {}
    todo = [c for c in cands if c["id"] not in cache][:top]
    if not todo:
        return 0
    llm = LocalLLM(store)
    if not llm.available:
        log("Local model not set up (run: python -m resume_tools localllm detect). Skipping fit screening.")
        return 0
    done = 0
    log(f"Screening {len(todo)} posting(s) with the local model ({Path(llm.conf['model']).name}); this runs on your PC...")
    with llm:
        for c in todo:
            try:
                text = fetch_posting(c["url"]).text
            except FetchError:
                cache[c["id"]] = {"error": "posting not readable"}
                continue
            t0 = time.time()
            try:
                res = llm.screen(text)
            except (httpx.HTTPError, ValueError, KeyError) as e:
                log(f"  {c['company']}: screening failed ({e.__class__.__name__})")
                continue
            res["seconds"] = round(time.time() - t0, 1)
            cache[c["id"]] = res
            cache_p.write_text(json.dumps(cache, indent=1), encoding="utf-8")
            done += 1
            log(f"  fit {res.get('fit')}/10  {c['company']} | {c['role'][:60]}  ({res['seconds']} s)")
    cache_p.write_text(json.dumps(cache, indent=1), encoding="utf-8")
    return done


def apply_fit(cands: list[dict], cache: dict) -> None:
    """Fold cached local fit scores into candidates (score + flags)."""
    for c in cands:
        f = cache.get(c["id"])
        if not f or "fit" not in f:
            continue
        c["fit"] = f["fit"]
        c["fit_reason"] = f.get("reason", "")
        c["score"] = round(c["score"] + (f["fit"] - 5) * 0.8, 2)
        if f.get("years_required", 0) >= 2:
            c["flags"].append(f"{f['years_required']}+ yrs required")
            c["score"] -= 4
        if f.get("degree_required") in ("MS", "PhD"):
            c["flags"].append(f"{f['degree_required']} required")
            c["score"] -= 4
        if f.get("clearance_required"):
            c["flags"].append("clearance required")
            c["score"] -= 6
        if f.get("us_citizenship_required") and "US citizenship required" not in c["flags"]:
            c["flags"].append("US citizenship required")
        if f.get("role_type") in ("SWE", "Data", "AI"):
            c["base_hint"] = f["role_type"]
