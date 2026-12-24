"""Google Sheet tracker client (talks to google/tracker.gs deployed as a web app).

Every write goes into jobs/sheet_outbox.jsonl first and is sent from there, so if Google is
unreachable (or the sheet isn't connected yet) nothing is lost: the next command retries. While a sync sends,
its batch sits in sheet_outbox.sending.jsonl, so changes added meanwhile aren't touched and a run that dies
mid-send leaves the rest for the next one.

A change is given up only when the script refused it for a reason we know (FINAL), or when Google answered it with
errors we don't know for two days. It then goes to jobs/sheet_refused.jsonl, like an outbox line that can't be read.
"""

from __future__ import annotations

import json
import secrets
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

from .store import Store, replace_file, try_locked, write_atomic

STATUSES = ["Applied", "Online Assessment", "Recruiter Screen", "Technical Interview", "Final Round", "Offer",
            "Accepted", "Rejected", "Withdrawn", "No Response"]

# The refusals tracker.gs words itself. Its other errors are Google's own texts, and most of those pass (a timeout,
# the daily quota), so a change that gets one is tried again: at least TRIES times and for GIVE_UP_AFTER seconds.
NO_MATCH = "No matching application found"
FINAL = ("Status must be one of", "Several applications match", "unknown action")  # what they start with
TRIES = 5
GIVE_UP_AFTER = 48 * 3600  # Google's daily quota is back within a day
COUNT_KEYS = ("_tries", "_since")  # kept on a change in the outbox, never sent

_warned: set[Path] = set()  # damaged sheet.json files already reported by this run


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="surrogateescape") if p.exists() else ""


def _parse(text: str) -> tuple[list[dict], list[str]]:
    """The changes in an outbox file, and the lines that aren't one (half-written, damaged)."""
    items, bad = [], []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            line.encode("utf-8")  # fails for bytes that weren't UTF-8
            item = json.loads(line)
        except ValueError:
            item = None
        if isinstance(item, dict):
            items.append(item)
        else:
            bad.append(line)
    return items, bad


def _lines(items: list[dict]) -> str:
    return "".join(json.dumps(x) + "\n" for x in items)


def _append(p: Path, item: dict) -> None:
    """Add a line, never glued to a half-written one that a crash left at the end."""
    with open(p, "a+b") as f:
        if f.seek(0, 2):
            f.seek(-1, 2)
            if f.read(1) != b"\n":
                f.write(b"\n")
        f.write(_lines([item]).encode("utf-8"))


def _name(it: dict) -> str:
    row = it.get("row")
    company = it.get("company") or (row.get("Company", "") if isinstance(row, dict) else "")
    return f"{it.get('action')} {company}"


class SheetError(Exception):
    def __init__(self, msg: str, retry: bool = True, unknown: bool = False):
        super().__init__(msg)
        self.retry = retry  # False: the sheet understood the request and refused it (retrying won't help)
        self.unknown = unknown  # the script answered with an error we don't know: retried, but not forever


class Sheet:
    def __init__(self, store: Store):
        self.store = store
        self.conf_p: Path = store.dir / "sheet.json"
        self.outbox_p: Path = store.dir / "sheet_outbox.jsonl"
        self.sending_p: Path = store.dir / "sheet_outbox.sending.jsonl"  # the batch a sync is sending
        self.sender_p: Path = store.dir / "sheet_sender.lock"  # held by the run that's sending, so only one does
        self.refused_p: Path = store.dir / "sheet_refused.jsonl"  # changes that were given up, and why
        self.conf = self._load_conf()

    def _load_conf(self) -> dict:
        if not self.conf_p.exists():
            return {}
        try:
            conf = json.loads(self.conf_p.read_text(encoding="utf-8"))
        except ValueError:
            conf = None
        if isinstance(conf, dict):
            return conf
        if self.conf_p not in _warned:
            _warned.add(self.conf_p)
            print(f"{self.conf_p} is damaged, so the Google Sheet counts as not connected. Changes are saved locally. "
                  "Repair the file, or run: python -m resume_tools sheet connect <web app URL>", file=sys.stderr)
        return {}

    @property
    def connected(self) -> bool:
        return bool(self.conf.get("url") and self.conf.get("token"))

    @property
    def sheet_url(self) -> str:
        return self.conf.get("sheet_url", "")

    def _call(self, payload: dict, timeout: float = 30) -> dict:
        if not self.connected and payload.get("action") != "claim":
            raise SheetError("Google Sheet not connected yet (run: python -m resume_tools sheet connect <web app URL>)")
        body = {"token": self.conf.get("token"), **payload}
        try:
            # Apps Script answers a POST with a redirect to the result; httpx follows it as a GET.
            r = httpx.post(self.conf.get("url") or payload.get("_url"), json=body, follow_redirects=True, timeout=timeout)
        except httpx.HTTPError as e:
            raise SheetError(f"Couldn't reach the Google Sheet ({e.__class__.__name__}).") from e
        try:
            data = r.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            snippet = r.text[:200].replace("\n", " ")
            raise SheetError(f"Unexpected reply from the sheet (HTTP {r.status_code}). Check the deployment is "
                             f"'Execute as: Me' and 'Who has access: Anyone'. Reply began: {snippet}")
        if not data.get("ok"):
            err = str(data.get("error") or "unknown error")
            if err == NO_MATCH or err.startswith(FINAL):  # first: a company name in it can contain "token"
                raise SheetError(err, retry=False)
            raise SheetError(err, unknown="token" not in err)
        return data

    # ------------------------------------------------------------ setup
    def connect(self, url: str) -> str:
        url = url.strip()
        if not url.startswith("https://script.google.com/") or not url.rstrip("/").endswith("/exec"):
            raise SheetError("That doesn't look like an Apps Script web app URL (it should end in /exec).")
        token = self.conf.get("token") or secrets.token_urlsafe(24)
        self.conf = {"url": url, "token": token}
        data = self._call({"action": "claim", "token": token})
        self.conf["sheet_url"] = data.get("url", "")
        write_atomic(self.conf_p, json.dumps(self.conf, indent=1))
        return self.conf["sheet_url"]

    # ------------------------------------------------------------ outbox
    def enqueue(self, payload: dict) -> None:
        with self.store.locked():
            _append(self.outbox_p, payload)

    def pending(self) -> list[dict]:
        """Everything the sheet hasn't confirmed yet, oldest first."""
        with self.store.locked():
            return _parse(_read(self.sending_p))[0] + _parse(_read(self.outbox_p))[0]

    def _refuse(self, reason: str, content: dict | str) -> None:
        """Write down what is given up. Call it before the change or line leaves the outbox."""
        with self.store.locked():
            _append(self.refused_p, {"time": datetime.now().isoformat(timespec="seconds"), "reason": reason,
                                     "content": content})

    def _readable(self, p: Path) -> list[dict]:
        """The changes in an outbox file; lines that can't be read move to the refused file. The caller holds the
        store lock."""
        items, bad = _parse(_read(p))
        if bad:
            for line in bad:
                self._refuse(f"unreadable line in {p.name}", line)
            write_atomic(p, _lines(items))
            print(f"Google Sheet: {len(bad)} unreadable line(s) in {p.name} moved to {self.refused_p}", file=sys.stderr)
        return items

    def _take(self) -> list[dict]:
        """Move the outbox aside and return what's in it. A batch a dead run left aside goes first. Only the run
        holding sender_p calls this."""
        with self.store.locked():
            if self.sending_p.exists():
                left = self._readable(self.sending_p)  # before comparing: half a line can look like a new one's start
                if not left or _read(self.outbox_p).startswith(_read(self.sending_p)):
                    self.sending_p.unlink()  # nothing in it, or a run died just after putting these back
            if not self.sending_p.exists():
                if not self.outbox_p.exists():
                    return []
                replace_file(self.outbox_p, self.sending_p)
            items = self._readable(self.sending_p)
            if not items:
                self.sending_p.unlink()
            return items

    def _put_back(self, rest: list[dict]) -> None:
        """What wasn't sent goes back in front of what was added while sending."""
        with self.store.locked():
            if rest:
                added = self._readable(self.outbox_p)
                if any(x.get("action") == "queue" for x in added):
                    rest = [x for x in rest if x.get("action") != "queue"]  # a newer snapshot is already waiting
                write_atomic(self.sending_p, _lines(rest))  # first, so _take can tell if the next line was reached
                write_atomic(self.outbox_p, _lines(rest + added))
            self.sending_p.unlink(missing_ok=True)

    def flush(self) -> tuple[int, str]:
        """Send queued writes in order. Returns (sent, error message or '')."""
        if not self.pending():
            return 0, ""
        if not self.connected:
            return 0, "Google Sheet not connected yet; changes are saved locally and will sync once it is."
        with try_locked(self.sender_p) as ours:
            if not ours:
                return 0, ("Another run is sending to the Google Sheet right now; this change is saved and goes with "
                           "it or the next sync.")
            sent, dropped, saved, kept = 0, [], False, ""
            while not kept and (batch := self._take()):  # again for what was added while the last batch was being sent
                try:
                    while batch:
                        it = {k: v for k, v in batch[0].items() if k not in COUNT_KEYS}
                        try:
                            self._call(it)
                            sent += 1
                        except SheetError as e:
                            snapshot = it.get("action") == "queue"  # the next one replaces it, so it never waits
                            why = str(e) if not e.retry or (e.unknown and snapshot) else ""
                            if e.unknown and not snapshot:
                                batch[0], why = self._count(batch[0], str(e))
                            if not why:
                                kept = f"{e} ({len(batch)} change(s) kept locally; they'll retry automatically)."
                                break
                            if not snapshot:
                                self._refuse(why, it)
                                saved = True
                            dropped.append(f"{_name(it)}: {why}")
                        batch = batch[1:]
                        write_atomic(self.sending_p, _lines(batch))  # a run that dies now doesn't send it twice
                finally:
                    self._put_back(batch)
        refused = "Sheet refused: " + "; ".join(dropped) + (f" (saved in {self.refused_p})" if saved else "")
        return sent, " | ".join(([refused] if dropped else []) + ([kept] if kept else []))

    @staticmethod
    def _count(it: dict, err: str) -> tuple[dict, str]:
        """Count one more unknown error on a change. Returns it, and why it is given up ('' = keep it)."""
        now = time.time()
        tries, since = it.get("_tries", 0) + 1, min(it.get("_since", now), now)
        why = ""
        if tries >= TRIES and now - since >= GIVE_UP_AFTER:
            why = f"{err} (given up after {tries} tries since {datetime.fromtimestamp(since):%Y-%m-%d})"
        return {**it, "_tries": tries, "_since": since}, why

    # ------------------------------------------------------------ operations
    def record_application(self, row: dict) -> None:
        self.enqueue({"action": "upsert", "row": {
            "Job ID": row["id"], "Date Applied": row.get("date_applied", ""), "Company": row.get("company", ""),
            "Role": row.get("role", ""), "Location": row.get("location", ""), "Resume Base": (row.get("base", "") + (f" ({row['mode']})" if row.get("mode") else "")).strip(),
            "Cover Letter": row.get("cover_letter", ""), "Job Link": row.get("url", ""), "Source": row.get("source", ""),
            "Notes": row.get("notes", ""), "Status": row.get("status") or "Applied"}})

    def update_status(self, company: str = "", jid: str = "", **fields) -> None:
        status = fields.get("status")
        if status:
            match = next((s for s in STATUSES if s.lower() == status.lower()), None)
            match = match or next((s for s in STATUSES if status.lower() in s.lower()), None)
            if not match:
                raise SheetError(f"Status must be one of: {', '.join(STATUSES)}")
            fields["status"] = match
        self.enqueue({"action": "update", "company": company, "id": jid,
                      **{k: v for k, v in fields.items() if v not in (None, "")}})

    def push_queue(self, rows: list[dict]) -> None:
        # Only the latest queue snapshot matters: drop older queued snapshots.
        snapshot = {"action": "queue", "rows": [{
            "company": r.get("company", ""), "role": r.get("role", ""), "location": r.get("location", ""),
            "base": r.get("base_hint", ""), "posted": r.get("date_posted", ""), "flags": r.get("flags", ""),
            "reason": r.get("reason", ""), "url": r.get("url", "")} for r in rows]}
        with self.store.locked():
            items = [x for x in self._readable(self.outbox_p) if x.get("action") != "queue"]
            write_atomic(self.outbox_p, _lines(items + [snapshot]))

    def inbox_scan(self, days: int | None = None) -> dict:
        return self._call({"action": "inbox_scan", **({"days": days} if days else {})}, timeout=400)

    def inbox_list(self) -> list[dict]:
        return self._call({"action": "inbox_list"}).get("rows", [])

    def inbox_done(self, ids: list[str], note: str) -> None:
        self._call({"action": "inbox_done", "ids": ids, "note": note})

    def set_push(self, topic: str) -> None:
        self._call({"action": "set_push", "topic": topic})

    def replies_list(self) -> list[dict]:
        return self._call({"action": "replies_list"}).get("rows", [])

    def replies_done(self, ids: list[str], note: str) -> None:
        self._call({"action": "replies_done", "ids": ids, "note": note})

    def inbox_hourly(self) -> None:
        self._call({"action": "inbox_hourly"})

    def alerts_scan(self, days: int | None = None) -> dict:
        return self._call({"action": "alerts_scan", **({"days": days} if days else {})}, timeout=400)

    def alerts_list(self, all_rows: bool = False) -> list[dict]:
        return self._call({"action": "alerts_list", "all": all_rows}).get("rows", [])

    def alerts_done(self, urls: list[str], note: str) -> None:
        self._call({"action": "alerts_done", "urls": urls, "note": note})

    def list_applications(self) -> list[dict]:
        return self._call({"action": "list"}).get("rows", [])
