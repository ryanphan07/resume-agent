"""Install a data update made in a Claude chat (a resume_update_*.zip) into data/, with a backup first.

Personal files can't travel through the public repo, so a chat that updates the bank or resumes hands over a zip
instead. This copies its files into data/ (only .md, .tex, .pdf, at most one folder deep, never outside data/),
saves the files it replaces under data/archive/before_<date>/, then re-checks every base and archetype resume.
"""
from __future__ import annotations

import shutil
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

from .store import write_atomic

ALLOWED = {".md", ".tex", ".pdf"}


def find_zip(given: str | None) -> Path | None:
    if given:
        p = Path(given).expanduser()
        return p if p.exists() else None
    found = sorted((Path.home() / "Downloads").glob("resume_update_*.zip"), key=lambda p: p.stat().st_mtime)
    return found[-1] if found else None


def safe_members(z: zipfile.ZipFile) -> tuple[list[tuple[zipfile.ZipInfo, PurePosixPath]], list[str]]:
    ok, skipped = [], []
    for info in z.infolist():
        if info.is_dir():
            continue
        rel = PurePosixPath(info.filename.replace("\\", "/"))
        if rel.parts and rel.parts[0] == "data":
            rel = PurePosixPath(*rel.parts[1:])
        bad = (rel.is_absolute() or ".." in rel.parts or len(rel.parts) == 0 or len(rel.parts) > 2
               or rel.suffix.lower() not in ALLOWED or rel.parts[0] in {"archive", "build"})
        (skipped.append(info.filename) if bad else ok.append((info, rel)))
    return ok, skipped


def install(zip_path: Path, data_dir: Path) -> tuple[list[str], list[str], Path]:
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    backup = data_dir / "archive" / f"before_{stamp}"
    installed: list[str] = []
    with zipfile.ZipFile(zip_path) as z:
        members, skipped = safe_members(z)
        for info, rel in members:
            dst = data_dir.joinpath(*rel.parts)
            if dst.exists():
                b = backup.joinpath(*rel.parts)
                b.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, b)
            dst.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(dst, "wb") as out:
                shutil.copyfileobj(src, out)
            installed.append(str(rel))
    return installed, skipped, backup


def _seen_file(cfg) -> Path:
    return cfg.data_dir.parent / "jobs" / "imported_updates.json"


def _digest(p: Path) -> str:
    import hashlib
    return hashlib.sha256(p.read_bytes()).hexdigest()


def cmd_importdata(a, cfg) -> None:
    import json
    from .cli import migrate, out, run_check
    zp = find_zip(a.zip)
    seen_path = _seen_file(cfg)
    try:
        seen = json.loads(seen_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    if getattr(a, "if_new", False):
        if not zp:
            return
        if _digest(zp) in seen:
            out(f"Data update {zp.name} is already installed.")
            return
        out(f"Found a new data update from a Claude chat: {zp.name}. Installing it.")
    if not zp:
        out("No update zip found. Download the resume_update_*.zip from the Claude chat (it lands in Downloads), "
            "or pass its path: python -m resume_tools importdata <path>")
        raise SystemExit(1)
    migrate(cfg)
    installed, skipped, backup = install(zp, cfg.data_dir)
    seen[_digest(zp)] = {"file": zp.name, "installed": datetime.now().isoformat(timespec="seconds")}
    seen_path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(seen_path, json.dumps(seen, indent=2))
    out(f"Installed {len(installed)} file(s) from {zp.name} into {cfg.data_dir}:")
    for f in installed:
        out("  " + f)
    if skipped:
        out("Skipped (not allowed in a data update): " + ", ".join(skipped))
    if backup.exists():
        out(f"The files they replaced are saved in {backup}")
    tex = [cfg.data_dir / f"ryan_resume_{b}.tex" for b in ("SWE", "data", "AI")]
    tex += sorted((cfg.data_dir / "archetypes").glob("*.tex"))
    out("\nChecking every base and archetype resume:")
    failed = []
    for t in tex:
        if not t.exists():
            continue
        rep = run_check(cfg, t)
        ok = not rep.errors
        out(f"  {'PASS' if ok else 'FAIL'}  {t.relative_to(cfg.data_dir)}")
        if not ok:
            failed.append(t)
    if failed:
        out("\nSome resumes failed their checks. Details: python -m resume_tools check <file>. "
            "To undo, copy the files back from " + str(backup))
        raise SystemExit(1)
    out("\nAll resumes pass. Done.")
