"""Optional local LLM (llama.cpp's llama-server + Ryan's Qwen GGUFs) for two background jobs that use no Claude:
screening candidate postings for fit during findjobs, and sorting unclear recruiting emails in checkinbox.
Resume writing, cover letters, and forms always stay on Claude.

Settings live in jobs/local_llm.json (written by `python -m resume_tools localllm detect`):
  server, model, fallback_model   paths (a split model is named by its -00001-of-0000N.gguf part)
  port, ctx, extra_args           llama-server settings (extra_args come after the built-in ones, so they win)
  min_free_gb                     a large model loads only when Windows has this much RAM available; otherwise
                                  the fallback model is used
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import socket
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from .store import Store, write_atomic

CONFIG_VERSION = "9.13"  # detect() stamps this; doctor re-runs detect once for configs written before it
PREFERRED_MODELS = [  # first match wins. Tested 2026-12-07 on 40 real postings (jobs/eval): requirement-flag errors
    "Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf",  # 1 of 160 flags wrong; borrows about 5.7 GB of Windows RAM
    "Qwen3.5-9B-Q4_K_M.gguf",                      # 20 of 160 wrong; fits in GPU memory (the fallback)
    "Qwen4-35B-A3B-UD-Q4_K_S-00001-of-00002.gguf",  # needs about 7 GB of Windows RAM: last resort
]
COMMON_ARGS = ["-ngl", "999", "-fa", "on"]  # all layers on the GPU, flash attention
MODEL_ARGS = [  # (file name prefix, extra llama-server args that model family needs)
    ("Qwen4-", ["--lazy-mode", "on", "-ot", "per_layer_token_embd=CPU"]),  # engram table stays in system RAM
]
RAM_HUNGRY_BYTES = 12 * 10**9  # models bigger than this spill out of the GPU's memory into Windows RAM
DEFAULT_MIN_FREE_GB = 4.0  # Qwen4 loaded and ran at full speed with 5.3 GB available (2026-12-07 test)
SERVER_NAMES = ("llama-server.exe", "llama-server")
SKIP_DIRS = {d.lower() for d in (
    "node_modules", ".git", "Windows", "$Recycle.Bin", "Program Files (x86)", "WinSxS", "Microsoft", "Packages", "Temp",
    "cache", "site-packages", "__pycache__", ".venv", "venv",
    "Maneframe",  # another app's bundled copies: never borrow its models or server
)}
SPLIT = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.I)


def model_parts(model: str | Path) -> list[Path]:
    """Every file a model needs: itself, or all N parts of a split model (llama-server loads the rest from part 1)."""
    p = Path(model)
    m = SPLIT.search(p.name)
    if not m:
        return [p]
    n, stem = int(m.group(2)), p.name[:m.start()]
    return [p.with_name(f"{stem}-{i:05d}-of-{n:05d}.gguf") for i in range(1, n + 1)]


def model_ok(model: str | Path | None) -> bool:
    return bool(model) and all(x.is_file() for x in model_parts(model))


def model_bytes(model: str | Path) -> int:
    return sum(x.stat().st_size for x in model_parts(model) if x.is_file())


def ram_hungry(model: str | Path) -> bool:
    return model_bytes(model) > RAM_HUNGRY_BYTES


def server_build(server: str | Path) -> int:
    """llama.cpp build number from the folder name (llama-b13042-bin-...), 0 if unknown."""
    m = re.search(r"llama-b(\d+)", str(server).replace("\\", "/"), re.I)
    return int(m.group(1)) if m else 0


def server_args(conf: dict, model: str | Path) -> list[str]:
    args = list(COMMON_ARGS)
    for prefix, extra in MODEL_ARGS:
        if Path(model).name.startswith(prefix):
            args += extra
    return args + list(conf.get("extra_args", []))


def avail_gb() -> float | None:
    """RAM Windows has available (free + standby), in GB; None where that can't be read."""
    if os.name != "nt":
        return None

    class MS(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    try:
        m = MS()
        m.dwLength = ctypes.sizeof(MS)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return None
        return round(m.ullAvailPhys / 2**30, 2)
    except (AttributeError, OSError):
        return None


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
LLM evaluation), Docker, Kubernetes, Helm, Terraform, GitHub Actions CI/CD, pytest. Go. Some React, Java, C. From one
project each: AWS (ECS Fargate, S3, Lambda, IAM), PySpark on one machine, Kafka on one local broker.
Not a fit for: senior roles, 2+ years required, PhD/MS required, hardware/embedded/mobile/graphics specialists,
pure research scientist roles, security clearance roles. Lacks TypeScript, C++, Scala, Flink."""


def config_path(store: Store) -> Path:
    return store.dir / "local_llm.json"


def load(store: Store) -> dict:
    p = config_path(store)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (json.JSONDecodeError, OSError):
        return {}  # a broken settings file means "not set up", never a crash


def save(store: Store, conf: dict) -> None:
    write_atomic(config_path(store), json.dumps(conf, indent=1))


def default_roots() -> list[Path]:
    home = Path.home()
    roots = [Path(f"{d}:/AI") for d in "CDE"] if os.name == "nt" else []  # the usual place: look there first
    roots += [home / d for d in ("ai", "AI", "models", "Models", "Documents", "Downloads", "Desktop", ".cache",
                                 "AppData/Local", "source", "repos", "Projects")]
    return roots + ([Path(f"{d}:/") for d in "CDE"] if os.name == "nt" else [])


def detect(store: Store, roots: list[Path] | None = None, max_seconds: float = 120) -> dict:
    """Find llama-server and Ryan's GGUFs, pick the newest server and the best complete model, and save the choice.
    Keeps port, ctx, extra_args, and min_free_gb from the old settings."""
    old = load(store)
    servers: dict[str, Path] = {}
    models: dict[str, Path] = {}
    t0 = time.time()
    seen_roots = set()
    for root in roots or default_roots():
        try:
            key = str(root.resolve()).lower()
        except OSError:
            continue
        if key in seen_roots or not root.exists():
            continue
        seen_roots.add(key)
        if servers and all(m in models for m in PREFERRED_MODELS):
            break  # everything found already (usually in C:\AI): skip the slow whole-drive walk
        for dirpath, dirnames, filenames in os.walk(root):
            if time.time() - t0 > max_seconds:
                break
            depth = len(Path(dirpath).relative_to(root).parts)
            dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".") and depth < 6]
            for f in filenames:
                full = Path(dirpath) / f
                if f.lower() in SERVER_NAMES:
                    servers.setdefault(str(full).lower(), full)
                elif f in PREFERRED_MODELS and model_ok(full):  # split models count only with every part present
                    models.setdefault(f, full)
    ranked = [models[m] for m in PREFERRED_MODELS if m in models]
    server = max(servers.values(), key=server_build, default=None)  # newest llama.cpp build wins
    model = ranked[0] if ranked else None
    fallback = next((m for m in ranked[1:] if not ram_hungry(m)), None) if model and ram_hungry(model) else None
    conf = {"server": str(server) if server else "", "model": str(model) if model else "",
            "fallback_model": str(fallback) if fallback else "",
            "servers_found": sorted(str(p) for p in servers.values()), "models_found": [str(p) for p in ranked],
            "port": old.get("port", 8089), "ctx": old.get("ctx", 8192), "extra_args": old.get("extra_args", []),
            "min_free_gb": old.get("min_free_gb", DEFAULT_MIN_FREE_GB), "enabled": bool(server and model),
            "detected": datetime.now().isoformat(timespec="seconds"), "config_version": CONFIG_VERSION}
    save(store, conf)
    return conf


def needs_redetect(conf: dict) -> bool:
    """Settings from before 9.13, or pointing at files that are gone (a deleted model, an old server folder)."""
    if not conf:
        return False  # never set up: setup.ps1 asks, nothing runs on its own
    if conf.get("config_version") != CONFIG_VERSION:
        return True
    if not conf.get("enabled"):
        return False  # detect found nothing last time: don't rescan on every run (localllm detect does it by hand)
    return not (Path(conf.get("server") or "-").is_file() and model_ok(conf.get("model")))


def repair(store: Store, log=print, force: bool = False) -> dict:
    """Re-run detect when the settings are stale or broken; at most once a day unless forced."""
    conf = load(store)
    if not needs_redetect(conf):
        return conf
    if not force and conf.get("config_version") == CONFIG_VERSION:
        try:
            if datetime.now() - datetime.fromisoformat(conf.get("detected", "")) < timedelta(days=1):
                return conf
        except ValueError:
            pass
    before = (Path(conf.get("model") or "-").name, Path(conf.get("server") or "-").parent.name)
    log("Local model settings are out of date or point at missing files; looking for llama-server and models "
        "(up to 2 minutes)...")
    new = detect(store)
    after = (Path(new.get("model") or "-").name, Path(new.get("server") or "-").parent.name)
    if new.get("enabled"):
        fb = Path(new["fallback_model"]).name if new.get("fallback_model") else "none"
        log(f"Local model: {after[0]} (fallback {fb}), server {after[1]}" + ("" if before == after else
                                                                            f" (was {before[0]}, {before[1]})"))
    else:
        log("Local model: no llama-server or supported model found; screening and inbox sorting are off.")
    return new


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


class LocalLLM:
    """`with LocalLLM(store) as llm:` starts llama-server (or reuses one already serving one of our models),
    falling back to the smaller model when RAM is short or the big one won't load; stops what it started."""

    def __init__(self, store: Store | None = None, conf: dict | None = None, log=None):
        self.conf = conf if conf is not None else load(store)
        self.port = int(self.conf.get("port", 8089))
        self.proc: subprocess.Popen | None = None
        self.model = ""  # the model actually serving, set by __enter__
        self.log = log or (lambda msg: None)
        self.load_seconds = 0.0

    url = property(lambda s: f"http://127.0.0.1:{s.port}")

    def candidates(self) -> list[str]:
        out = []
        for m in (self.conf.get("model"), self.conf.get("fallback_model")):
            if m and model_ok(m) and m not in out:
                out.append(m)
        return out

    @property
    def available(self) -> bool:
        return bool(self.conf.get("enabled") and Path(self.conf.get("server") or "-").is_file() and self.candidates())

    def choose(self) -> list[str]:
        """Models to try, in order. A RAM-hungry model goes last when Windows is short on memory."""
        c = self.candidates()
        if len(c) > 1 and ram_hungry(c[0]):
            free, need = avail_gb(), float(self.conf.get("min_free_gb", DEFAULT_MIN_FREE_GB))
            if free is not None and free < need:
                self.log(f"Only {free} GB of RAM available (need {need:g} for {Path(c[0]).name}); "
                         f"using {Path(c[1]).name}.")
                return c[1:]
        return c

    def healthy(self) -> bool:
        try:
            return httpx.get(self.url + "/health", timeout=3).status_code == 200
        except httpx.HTTPError:
            return False

    def served_model(self) -> str:
        """Which of our models the server on self.port is serving ("" if none of them or unknown)."""
        try:
            text = httpx.get(self.url + "/v1/models", timeout=5).text.lower()
        except httpx.HTTPError:
            return ""
        return next((m for m in self.candidates() if Path(m).name.lower() in text), "")

    def _start(self, model: str) -> None:
        args = [self.conf["server"], "-m", model, "--host", "127.0.0.1", "--port", str(self.port),
                "-c", str(self.conf.get("ctx", 8192)), "-np", "1", "--jinja"] + server_args(self.conf, model)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        log_p = Path(model).with_suffix(".resume-agent.log")
        try:
            log = open(log_p, "w", encoding="utf-8")
        except OSError:
            log = subprocess.DEVNULL  # read-only models folder: run without a log rather than not at all
        t0 = time.time()
        self.proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
        for _ in range(300):  # big models can take a few minutes to load
            if self.healthy():
                self.load_seconds = round(time.time() - t0, 1)
                return
            if self.proc.poll() is not None:
                raise RuntimeError(f"llama-server exited while loading (see {log_p.name})")
            time.sleep(1)
        raise RuntimeError("llama-server didn't become ready in 5 minutes")

    def _stop(self) -> None:
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None

    def alive(self) -> bool:
        return self.proc is None or self.proc.poll() is None

    def __enter__(self):
        if self.healthy():
            reuse = self.served_model()
            if reuse:
                self.model = reuse
                return self
            # Something else (another model, another app) holds the port: use the next free one.
            self.port = next((p for p in range(self.port + 1, self.port + 20) if _port_free(p)), self.port + 1)
        errors = []
        for model in self.choose():
            try:
                self._start(model)
                self.model = model
                if errors:
                    self.log(f"Using {Path(model).name} instead.")
                return self
            except (RuntimeError, OSError) as e:
                self._stop()
                errors.append(f"{Path(model).name}: {e}")
                self.log(f"{Path(model).name} didn't load ({e}).")
        raise RuntimeError("no local model could be loaded (" + "; ".join(errors or ["no model files"]) + ")")

    def __exit__(self, *exc):
        self._stop()

    def chat(self, body: dict, timeout: float = 600) -> dict:
        """One JSON-schema chat call. Retries once (temperature 0) when the reply isn't valid JSON."""
        last: Exception | None = None
        for attempt in range(2):
            b = dict(body) if attempt == 0 else {**body, "temperature": 0}
            r = httpx.post(self.url + "/v1/chat/completions", json=b, timeout=timeout)
            if r.status_code == 400 and "response_format" in b:  # older server without json_schema support
                b.pop("response_format")
                r = httpx.post(self.url + "/v1/chat/completions", json=b, timeout=timeout)
            r.raise_for_status()
            text = r.json()["choices"][0]["message"]["content"] or ""
            text = re.sub(r"(?s)<think>.*?</think>", "", text)  # in case a template ignores enable_thinking
            try:
                out = json.loads(text[text.find("{"):text.rfind("}") + 1])
                if isinstance(out, dict):
                    return out
                last = ValueError("reply is not a JSON object")
            except ValueError as e:
                last = e
        raise ValueError(f"no valid JSON from the local model: {last}")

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
        return clean_fit(self.chat(body))


def clean_fit(res: dict) -> dict:
    """Clamp a fit result to the schema, so a bad value can't skew the job list (KeyError if 'fit' is missing)."""
    def num(k, lo, hi, d=0):
        try:
            return max(lo, min(hi, int(res.get(k, d))))
        except (TypeError, ValueError):
            return d
    out = dict(res)
    out["fit"] = num("fit", 0, 10, None) if "fit" in res else res["fit"]
    if out["fit"] is None:
        raise ValueError("fit is not a number")
    out["years_required"] = num("years_required", 0, 20)
    if out.get("degree_required") not in ("none", "BS", "MS", "PhD", "unknown"):
        out["degree_required"] = "unknown"
    if out.get("role_type") not in ("SWE", "Data", "AI", "Other"):
        out["role_type"] = "Other"
    for k in ("us_citizenship_required", "clearance_required", "new_grad_friendly"):
        out[k] = res.get(k) is True
    out["reason"] = str(res.get("reason", ""))[:200]
    return out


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
    res = llm.chat(body, timeout=300)
    status = res.get("status") if res.get("status") in EMAIL_STATUSES else "none"
    try:
        confidence = max(0.0, min(1.0, float(res.get("confidence", 0))))
    except (TypeError, ValueError):
        confidence = 0.0
    if res.get("status") not in EMAIL_STATUSES:
        confidence = 0.0  # an answer outside the list is never acted on
    return {"company": str(res.get("company") or ""), "status": status, "confidence": confidence,
            "reason": str(res.get("reason", ""))[:300]}


def screen_candidates(store: Store, cands: list[dict], top: int, log=print) -> int:
    """Score the top-N candidates with the local model; results cached in jobs/fit_cache.json.
    Never-screened postings go first, then ones scored before 9.13 (no model recorded). Any failure here only
    skips screening: findjobs carries on with its own scoring."""
    from .fetch import FetchError, fetch_posting
    cache_p = store.dir / "fit_cache.json"
    try:
        cache = json.loads(cache_p.read_text(encoding="utf-8")) if cache_p.exists() else {}
    except (json.JSONDecodeError, OSError):
        cache = {}
    fresh = [c for c in cands if c["id"] not in cache]
    stale = [c for c in cands if "fit" in cache.get(c["id"], {}) and not cache[c["id"]].get("model")]
    todo = (fresh + stale)[:top]
    if not todo:
        return 0
    repair(store, log)
    llm = LocalLLM(store, log=lambda m: log("  " + m))
    if not llm.available:
        log("Local model not set up (run: python -m resume_tools localllm detect). Skipping fit screening.")
        return 0
    log(f"Screening {len(todo)} posting(s) with the local model; this runs on your PC...")
    done = fails = 0
    try:
        with llm:
            name = Path(llm.model).name
            log(f"  model: {name}" + (f" (loaded in {llm.load_seconds} s)" if llm.load_seconds else ""))
            for c in todo:
                if fails >= 3 or not llm.alive():
                    log("  Stopping early: the local model stopped answering. The rest stay unscreened.")
                    break
                try:
                    text = fetch_posting(c["url"]).text
                except (FetchError, httpx.HTTPError, ValueError):
                    cache[c["id"]] = {"error": "posting not readable"}
                    continue
                t0 = time.time()
                try:
                    res = llm.screen(text)
                except (httpx.HTTPError, ValueError, KeyError) as e:
                    fails += 1
                    log(f"  {c['company']}: screening failed ({e.__class__.__name__})")
                    continue
                fails = 0
                res["seconds"] = round(time.time() - t0, 1)
                res["model"] = name
                cache[c["id"]] = res
                write_atomic(cache_p, json.dumps(cache, indent=1))
                done += 1
                log(f"  fit {res.get('fit')}/10  {c['company']} | {c['role'][:60]}  ({res['seconds']} s)")
    except RuntimeError as e:  # nothing could be loaded: report and move on
        log(f"  Local model couldn't start ({e}). Skipping fit screening this time.")
    write_atomic(cache_p, json.dumps(cache, indent=1))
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
