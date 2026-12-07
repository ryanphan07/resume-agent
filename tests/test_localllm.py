"""The optional local model: finding llama-server and models, choosing one, failing safe, and the inbox guard.
No real llama-server runs here: loading and chat calls are replaced by fakes."""

from __future__ import annotations

import json

import pytest

from resume_tools import localllm as L
from resume_tools.cli import email_action
from resume_tools.store import Store

Q4 = "Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf"
Q4_PART2 = "Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf"
Q4KS = "Qwen4-35B-A3B-UD-Q4_K_S-00001-of-00002.gguf"
NINE = "Qwen3.5-9B-Q4_K_M.gguf"


def touch(p, size=10):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * size)
    return p


@pytest.fixture
def store(cfg):
    return Store(cfg)


@pytest.fixture
def disk(tmp_path, monkeypatch):
    """A fake C:\\AI: two llama.cpp builds, Qwen4 (split, complete), a Qwen4 Q4_K_S missing its second part,
    the 9B, and Maneframe's bundled copies (newer server, a listed model) that must be ignored."""
    monkeypatch.setattr(L, "RAM_HUNGRY_BYTES", 100)
    ai = tmp_path / "AI"
    touch(ai / "llama-b12131-bin-win-vulkan-x64" / "llama-server.exe")
    touch(ai / "llama-b13042-bin-win-vulkan-x64" / "llama-server.exe")
    touch(ai / "models" / "Qwen4-35B-A3B" / "UD-IQ4_XS" / Q4, 150)
    touch(ai / "models" / "Qwen4-35B-A3B" / "UD-IQ4_XS" / Q4_PART2, 150)
    touch(ai / "models" / "Qwen4-35B-A3B" / "UD-Q4_K_S" / Q4KS, 150)
    touch(ai / "models" / NINE, 50)
    mf = tmp_path / "AppData" / "Local" / "Maneframe"
    touch(mf / "llama-b99999-bin" / "llama-server.exe")
    touch(mf / "models" / NINE, 50)
    return tmp_path


# ------------------------------------------------------------------ files
def test_split_model_needs_every_part(disk):
    q4 = disk / "AI" / "models" / "Qwen4-35B-A3B" / "UD-IQ4_XS" / Q4
    assert [p.name for p in L.model_parts(q4)] == [Q4, Q4_PART2]
    assert L.model_ok(q4)
    assert not L.model_ok(disk / "AI" / "models" / "Qwen4-35B-A3B" / "UD-Q4_K_S" / Q4KS)
    assert L.model_bytes(q4) == 300 and L.ram_hungry(q4)
    assert not L.ram_hungry(disk / "AI" / "models" / NINE)


def test_server_build_number():
    assert L.server_build(r"C:\AI\llama-b13042-bin-win-vulkan-x64\llama-server.exe") == 13042
    assert L.server_build("/opt/llama/llama-server") == 0


def test_server_args_per_model_family():
    q4 = L.server_args({}, "x/" + Q4)
    assert q4[:4] == L.COMMON_ARGS and "--lazy-mode" in q4 and "per_layer_token_embd=CPU" in q4
    nine = L.server_args({"extra_args": ["-t", "8"]}, NINE)
    assert "--lazy-mode" not in nine and nine[-2:] == ["-t", "8"]  # Ryan's own args come last, so they win


# ------------------------------------------------------------------ detect
def test_detect_picks_newest_server_best_model_and_a_light_fallback(store, disk):
    old = {"model": "C:/AI/models/gemma-4-12b-it-Q4_K_M.gguf", "port": 8090, "extra_args": ["-t", "8"]}
    L.save(store, old)
    conf = L.detect(store, roots=[disk / "AI", disk / "AppData" / "Local"])
    assert "llama-b13042" in conf["server"]
    assert conf["model"].endswith(Q4)
    assert conf["fallback_model"].endswith(NINE) and "Maneframe" not in conf["fallback_model"]
    assert not any(Q4KS in m for m in conf["models_found"])  # its second part is missing
    assert not any("Maneframe" in x for x in conf["servers_found"] + conf["models_found"])
    assert conf["enabled"] and conf["port"] == 8090 and conf["extra_args"] == ["-t", "8"]
    assert conf["config_version"] == L.CONFIG_VERSION
    assert L.load(store) == conf


def test_detect_with_only_the_small_model_has_no_fallback(store, tmp_path):
    touch(tmp_path / "AI" / "llama-b13042" / "llama-server.exe")
    touch(tmp_path / "AI" / NINE)
    conf = L.detect(store, roots=[tmp_path / "AI"])
    assert conf["model"].endswith(NINE) and conf["fallback_model"] == ""


def test_needs_redetect(store, disk):
    assert not L.needs_redetect({})  # never set up: nothing runs on its own
    assert L.needs_redetect({"model": "gone.gguf", "enabled": True})  # pre-9.13 settings
    conf = L.detect(store, roots=[disk / "AI"])
    assert not L.needs_redetect(conf)
    (disk / "AI" / "models" / "Qwen4-35B-A3B" / "UD-IQ4_XS" / Q4_PART2).unlink()
    assert L.needs_redetect(conf)
    assert not L.needs_redetect({**conf, "enabled": False})  # found nothing last time: don't rescan every run


def test_broken_settings_file_reads_as_not_set_up(store):
    L.config_path(store).write_text("{not json", encoding="utf-8")
    assert L.load(store) == {}


# ------------------------------------------------------------------ choosing and loading
def conf_for(disk):
    return {"server": str(disk / "AI" / "llama-b13042-bin-win-vulkan-x64" / "llama-server.exe"),
            "model": str(disk / "AI" / "models" / "Qwen4-35B-A3B" / "UD-IQ4_XS" / Q4),
            "fallback_model": str(disk / "AI" / "models" / NINE), "enabled": True, "min_free_gb": 4}


def test_low_memory_uses_the_fallback_first(disk, monkeypatch):
    llm = L.LocalLLM(conf=conf_for(disk))
    monkeypatch.setattr(L, "avail_gb", lambda: 8.0)
    assert [p.split("/")[-1].split("\\")[-1] for p in llm.choose()] == [Q4, NINE]
    monkeypatch.setattr(L, "avail_gb", lambda: 2.5)
    assert [p.split("/")[-1].split("\\")[-1] for p in llm.choose()] == [NINE]
    monkeypatch.setattr(L, "avail_gb", lambda: None)  # unknown (not Windows): try the best model
    assert len(llm.choose()) == 2


def test_a_model_that_fails_to_load_falls_back(disk, monkeypatch):
    monkeypatch.setattr(L, "avail_gb", lambda: 8.0)
    llm = L.LocalLLM(conf=conf_for(disk))
    tried = []

    def fake_start(model):
        tried.append(model)
        if model.endswith(Q4):
            raise RuntimeError("llama-server exited while loading")

    monkeypatch.setattr(llm, "healthy", lambda: False)
    monkeypatch.setattr(llm, "_start", fake_start)
    with llm:
        assert llm.model.endswith(NINE)
    assert len(tried) == 2


def test_nothing_loads_raises_runtime_error(disk, monkeypatch):
    llm = L.LocalLLM(conf=conf_for(disk))
    monkeypatch.setattr(llm, "healthy", lambda: False)
    monkeypatch.setattr(llm, "_start", lambda m: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="no local model could be loaded"):
        llm.__enter__()


def test_reuses_a_server_already_serving_our_model(disk, monkeypatch):
    llm = L.LocalLLM(conf=conf_for(disk))
    monkeypatch.setattr(llm, "healthy", lambda: True)
    monkeypatch.setattr(llm, "served_model", lambda: llm.candidates()[1])
    monkeypatch.setattr(llm, "_start", lambda m: pytest.fail("should not start a second server"))
    with llm:
        assert llm.model.endswith(NINE) and llm.proc is None


# ------------------------------------------------------------------ answers
class FakeResp:
    def __init__(self, content, status=200):
        self.status_code, self._c = status, content

    def raise_for_status(self):
        pass

    def json(self):
        return {"choices": [{"message": {"content": self._c}}]}


def test_chat_retries_once_on_bad_json(monkeypatch):
    replies = iter(["not json at all", '<think>hmm</think>{"fit": 12, "years_required": -3, "degree_required": "BA",'
                    ' "role_type": "SWE", "us_citizenship_required": "yes", "clearance_required": false,'
                    ' "new_grad_friendly": true, "reason": "ok"}'])
    sent = []
    monkeypatch.setattr(L.httpx, "post", lambda url, json, timeout: sent.append(json) or FakeResp(next(replies)))
    res = L.LocalLLM(conf={}).screen("posting")
    assert sent[1]["temperature"] == 0
    assert res["fit"] == 10 and res["years_required"] == 0 and res["degree_required"] == "unknown"
    assert res["us_citizenship_required"] is False  # only a real true counts


def test_chat_gives_up_after_two_bad_replies(monkeypatch):
    monkeypatch.setattr(L.httpx, "post", lambda url, json, timeout: FakeResp("nope"))
    with pytest.raises(ValueError):
        L.LocalLLM(conf={}).screen("posting")


def test_email_answer_outside_the_list_is_never_acted_on(monkeypatch):
    monkeypatch.setattr(L.httpx, "post", lambda url, json, timeout: FakeResp(
        '{"company": "Acme", "status": "Withdrawn", "confidence": 1.4, "reason": "x"}'))
    res = L.classify_email(L.LocalLLM(conf={}), "a", "b", "c", ["Acme"])
    assert res["status"] == "none" and res["confidence"] == 0.0


# ------------------------------------------------------------------ inbox guard
APPS = {"IBM": "Withdrawn", "Acme": "Applied", "Zed": "Technical Interview", "Offerco": "Offer"}


@pytest.mark.parametrize("status,company,conf,want", [
    ("Rejected", "IBM", 0.95, "ask"),            # 2026-12-07 test: a withdrawal confirmation read as a rejection
    ("Rejected", "Acme", 0.95, "update"),
    ("Online Assessment", "Acme", 0.9, "update"),
    ("Online Assessment", "Zed", 0.95, "ask"),   # not a step forward
    ("Rejected", "Offerco", 0.99, "ask"),        # never undo an offer by itself
    ("Recruiter Screen", "Acme", 0.84, "ask"),   # not sure enough
    ("Recruiter Screen", "Unknown Co", 0.99, "ask"),
    ("none", "", 0.9, "dismiss"),
    ("none", "", 0.5, "ask"),
])
def test_email_action(status, company, conf, want):
    assert email_action(status, company, conf, APPS) == want


# ------------------------------------------------------------------ screening never breaks findjobs
def test_screening_skips_safely_when_no_model_loads(store, disk, monkeypatch):
    L.save(store, {**conf_for(disk), "config_version": L.CONFIG_VERSION})
    monkeypatch.setattr(L.LocalLLM, "__enter__", lambda self: (_ for _ in ()).throw(RuntimeError("no model")))
    logs = []
    n = L.screen_candidates(store, [{"id": "a1", "url": "u", "company": "Acme", "role": "SWE"}], 5, logs.append)
    assert n == 0 and any("couldn't start" in m for m in logs)


def test_screening_order_and_model_tag(store, disk, monkeypatch):
    L.save(store, {**conf_for(disk), "config_version": L.CONFIG_VERSION})
    (store.dir / "fit_cache.json").write_text(json.dumps({
        "old": {"fit": 5},                       # scored before 9.13: rescreened after new ones
        "tagged": {"fit": 6, "model": "x.gguf"},  # already done with a known model: left alone
    }), encoding="utf-8")
    seen = []

    class Post:
        text = "posting text"

    from resume_tools import fetch
    monkeypatch.setattr(fetch, "fetch_posting", lambda url: Post())
    monkeypatch.setattr(L.LocalLLM, "__enter__", lambda self: setattr(self, "model", "m/" + NINE) or self)
    monkeypatch.setattr(L.LocalLLM, "__exit__", lambda self, *a: None)
    monkeypatch.setattr(L.LocalLLM, "screen", lambda self, text: seen.append(1) or {
        "fit": 8, "years_required": 0, "degree_required": "BS", "reason": "ok"})
    cands = [{"id": i, "url": "u", "company": "C", "role": "R"} for i in ("old", "tagged", "new")]
    assert L.screen_candidates(store, cands, 5, lambda m: None) == 2
    cache = json.loads((store.dir / "fit_cache.json").read_text(encoding="utf-8"))
    assert cache["new"]["model"] == NINE and cache["old"]["model"] == NINE and cache["tagged"]["model"] == "x.gguf"
