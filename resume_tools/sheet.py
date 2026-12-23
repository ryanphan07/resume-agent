"""Google Sheet tracker client (talks to google/tracker.gs deployed as a web app).

Every write goes into jobs/sheet_outbox.jsonl first and is sent from there, so if Google is
unreachable (or the sheet isn't connected yet) nothing is lost: the next command retries. While a sync sends,
its batch sits in sheet_outbox.sending.jsonl, so changes added meanwhile aren't touched and a run that dies
mid-send leaves the rest for the next one.
"""

from __future__ import annotations

import json
import secrets
from pathlib import Path

import httpx

from .store import Store, replace_file, try_locked, write_atomic

STATUSES = ["Applied", "Online Assessment", "Recruiter Screen", "Technical Interview", "Final Round", "Offer",
            "Accepted", "Rejected", "Withdrawn", "No Response"]


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8") if p.exists() else ""


def _items(text: str) -> list[dict]:
    return [json.loads(l) for l in text.splitlines() if l.strip()]


def _lines(items: list[dict]) -> str:
    return "".join(json.dumps(x) + "\n" for x in items)


class SheetError(Exception):
    def __init__(self, msg: str, retry: bool = True):
        super().__init__(msg)
        self.retry = retry  # False: the sheet understood the request and refused it (retrying won't help)


class Sheet:
    def __init__(self, store: Store):
        self.store = store
        self.conf_p: Path = store.dir / "sheet.json"
        self.outbox_p: Path = store.dir / "sheet_outbox.jsonl"
        self.sending_p: Path = store.dir / "sheet_outbox.sending.jsonl"  # the batch a sync is sending
        self.sender_p: Path = store.dir / "sheet_sender.lock"  # held by the run that's sending, so only one does
        self.conf = json.loads(self.conf_p.read_text(encoding="utf-8")) if self.conf_p.exists() else {}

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
            snippet = r.text[:200].replace("\n", " ")
            raise SheetError(f"Unexpected reply from the sheet (HTTP {r.status_code}). Check the deployment is "
                             f"'Execute as: Me' and 'Who has access: Anyone'. Reply began: {snippet}")
        if not data.get("ok"):
            err = data.get("error", "unknown error")
            raise SheetError(err, retry=err == "bad token" or ("token" in err and not err.startswith("Several ")))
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
        with self.store.locked(), open(self.outbox_p, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload) + "\n")

    def pending(self) -> list[dict]:
        """Everything the sheet hasn't confirmed yet, oldest first."""
        with self.store.locked():
            return _items(_read(self.sending_p) + _read(self.outbox_p))

    def _take(self) -> list[dict]:
        """Move the outbox aside and return what's in it. A batch a dead run left aside goes first. Only the run
        holding sender_p calls this."""
        with self.store.locked():
            if self.sending_p.exists():
                left = _read(self.sending_p)
                if not left or _read(self.outbox_p).startswith(left):
                    self.sending_p.unlink()  # nothing in it, or a run died just after putting these back
            if not self.sending_p.exists():
                if not self.outbox_p.exists():
                    return []
                replace_file(self.outbox_p, self.sending_p)
            return _items(_read(self.sending_p))

    def _put_back(self, rest: list[dict]) -> None:
        """What wasn't sent goes back in front of what was added while sending."""
        with self.store.locked():
            if rest:
                added = _read(self.outbox_p)
                if any(x.get("action") == "queue" for x in _items(added)):
                    rest = [x for x in rest if x.get("action") != "queue"]  # a newer snapshot is already waiting
                write_atomic(self.sending_p, _lines(rest))  # first, so _take can tell if the next line was reached
                write_atomic(self.outbox_p, _lines(rest) + added)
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
            sent, dropped = 0, []
            while batch := self._take():  # again for what was added while the last batch was being sent
                try:
                    while batch:
                        it = batch[0]
                        try:
                            self._call(it)
                            sent += 1
                        except SheetError as e:
                            if e.retry:
                                return sent, f"{e} ({len(batch)} change(s) kept locally; they'll retry automatically)."
                            dropped.append(f"{it.get('action')} {it.get('company') or it.get('row', {}).get('Company', '')}: {e}")
                        batch = batch[1:]
                        write_atomic(self.sending_p, _lines(batch))  # a run that dies now doesn't send it twice
                finally:
                    self._put_back(batch)
        return sent, ("Sheet refused: " + "; ".join(dropped)) if dropped else ""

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
            items = [x for x in _items(_read(self.outbox_p)) if x.get("action") != "queue"]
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
