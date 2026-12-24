"""Install a data update made in a Claude chat (a resume_update_*.zip) into data/, with a backup first.

Personal files can't travel through the public repo, so a chat that updates the bank or resumes hands over a zip
instead. Its files (only .md, .tex, .pdf, at most one folder deep, never outside data/) are first put on top of a
test copy of data/, where every base and archetype resume is checked. They go into data/ only when no resume gets
worse, after the files they replace are saved under data/archive/before_<date>/.
"""
from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import os
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

from .data import BASE_FILES
from .store import replace_file, write_atomic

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


class NotInstalled(Exception):
    """The update can't go in; data/ holds what it held before (the message says so, or what could not be put back)."""


def read_members(blob: bytes) -> tuple[dict[PurePosixPath, bytes], list[str]]:
    """Every allowed file in the zip, read whole before anything is written, and the names of the skipped ones."""
    files: dict[PurePosixPath, bytes] = {}
    taken: dict[str, str] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            members, skipped = safe_members(z)
            for info, rel in members:
                key = str(rel).casefold()  # Windows: two spellings of one name are one file
                if key in taken:
                    raise NotInstalled(f"Two files in the zip would land on data/{rel} ({taken[key]} and "
                                       f"{info.filename}). Nothing was installed.")
                taken[key] = info.filename
                files[rel] = z.read(info)
    except NotInstalled:
        raise
    except Exception as e:  # noqa: BLE001  (bad zip, bad checksum, password, unknown compression...)
        raise NotInstalled(f"The zip is damaged or can't be read ({e}). Nothing was installed; download it again.")
    return files, skipped


def check_resumes(cfg, update: dict[PurePosixPath, bytes], only: set[PurePosixPath] | None = None) \
        -> dict[PurePosixPath, tuple[str, bytes | None]]:
    """Check the base and archetype resumes in a temporary copy of data/ with `update` on top.
    Returns, per resume, its first error ("" when it passes) and the PDF the check built (None if it didn't)."""
    from .cli import run_check
    build = cfg.data_dir / "build"
    copy = None
    try:
        try:
            build.mkdir(parents=True, exist_ok=True)
            copy = Path(tempfile.mkdtemp(prefix="update_", dir=build))
            for src in [*cfg.data_dir.glob("*.tex"), *cfg.data_dir.glob("*.md"),
                        *(cfg.data_dir / "archetypes").glob("*.tex")]:
                dst = copy / src.relative_to(cfg.data_dir)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            for rel, content in update.items():
                dst = copy.joinpath(*rel.parts)
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(content)
        except OSError as e:
            raise NotInstalled(f"Could not make a test copy of data/ ({e}). Nothing was installed.")
        test_cfg = dataclasses.replace(cfg, data_dir=copy)
        resumes = [copy / f for f in BASE_FILES.values()] + sorted((copy / "archetypes").glob("*.tex"))
        results = {}
        for tex in resumes:
            rel = PurePosixPath(tex.relative_to(copy).as_posix())
            if not tex.exists() or (only is not None and rel not in only):
                continue
            try:
                rep = run_check(test_cfg, tex)
                # rep.ok, not rep.errors: a resume that doesn't compile has only latex_error
                error = "" if rep.ok else (rep.latex_error or "\n".join(rep.errors) or "did not compile")
                pdf = rep.pdf_path.read_bytes() if rep.pdf_path else None
            except Exception as e:  # noqa: BLE001  (e.g. a file that isn't UTF-8: that is a failed check too)
                error, pdf = f"{e.__class__.__name__}: {e}", None
            results[rel] = (error.strip().split("\n")[0], pdf)
        return results
    finally:
        if copy:
            shutil.rmtree(copy, ignore_errors=True)


def _new_backup_dir(data_dir: Path) -> Path:
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    n = 1
    while True:
        d = data_dir / "archive" / (f"before_{stamp}" + (f"_{n}" if n > 1 else ""))
        try:
            d.mkdir(parents=True)
            return d
        except FileExistsError:
            n += 1


def swap_in(data_dir: Path, writes: dict[PurePosixPath, bytes]) -> Path | None:
    """Write `writes` into data_dir, all or nothing. Returns the folder holding the replaced files (None if none)."""
    targets = {rel: Path(os.path.realpath(data_dir.joinpath(*rel.parts))) for rel in writes}
    temps = {rel: dst.with_name(f"{dst.name}.{os.getpid()}.update.tmp") for rel, dst in targets.items()}
    backup, saved, done, made = None, {}, [], []
    current = data_dir
    try:
        for rel, current in targets.items():
            if current.exists():
                backup = backup or _new_backup_dir(data_dir)
                saved[rel] = backup.joinpath(*rel.parts)
                saved[rel].parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(current, saved[rel])
        for rel, current in targets.items():  # every new file is on disk before the first one is swapped in
            if not current.parent.exists():
                current.parent.mkdir(parents=True)
                made.append(current.parent)
            temps[rel].write_bytes(writes[rel])
        for rel, current in targets.items():
            replace_file(temps[rel], current)
            done.append(rel)
    except OSError as e:
        stuck = []
        for rel in reversed(done):
            try:
                if rel in saved:
                    shutil.copy2(saved[rel], temps[rel])
                    replace_file(temps[rel], targets[rel])
                else:
                    targets[rel].unlink()
            except OSError:
                stuck.append(str(rel))
        state = (f"These could not be put back: {', '.join(stuck)}. Copy them from {backup}" if stuck
                 else "Nothing was installed; data/ is as it was")
        raise NotInstalled(f"{current} could not be replaced ({e}). {state}. Close any program that has the file "
                           "open, then run importdata again.")
    finally:
        for tmp in temps.values():
            if tmp.is_file():
                tmp.unlink()
        if len(done) < len(writes):
            for folder in made:
                if folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()
    return backup


def _seen_file(cfg) -> Path:
    return cfg.data_dir.parent / "jobs" / "imported_updates.json"


def cmd_importdata(a, cfg) -> None:
    from .cli import migrate, out
    zp = find_zip(a.zip)
    seen_path = _seen_file(cfg)
    try:
        seen = json.loads(seen_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}

    def record(digest: str, what: str) -> None:
        seen[digest] = {"file": zp.name, what: datetime.now().isoformat(timespec="seconds")}
        seen_path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(seen_path, json.dumps(seen, indent=2))

    if getattr(a, "if_new", False) and not zp:
        return
    if not zp:
        out("No update zip found. Download the resume_update_*.zip from the Claude chat (it lands in Downloads), "
            "or pass its path: python -m resume_tools importdata <path>")
        raise SystemExit(1)
    try:
        blob = zp.read_bytes()
    except OSError as e:
        out(f"Could not read {zp} ({e}). Nothing was installed.")
        raise SystemExit(1)
    digest = hashlib.sha256(blob).hexdigest()
    if getattr(a, "if_new", False):
        if digest in seen:
            refused = seen[digest].get("refused")
            out(f"Data update {zp.name} was refused on {refused[:10]}; run importdata to see why." if refused
                else f"Data update {zp.name} is already installed.")
            return
        out(f"Found a new data update from a Claude chat: {zp.name}. Installing it.")
    migrate(cfg)
    try:
        files, skipped = read_members(blob)
        if skipped:
            out("Skipped (not allowed in a data update): " + ", ".join(skipped))
        out("Checking every base and archetype resume on a test copy with the update:")
        new = check_resumes(cfg, files)
        failed = {rel: error for rel, (error, _) in new.items() if error}
        old = check_resumes(cfg, {}, only=set(failed)) if failed else {}
        # refused: a resume that passes today, or a new one (not in `old`), fails with the update
        worse = [rel for rel in failed if not old.get(rel, ("", None))[0]]
        for rel, (error, _) in new.items():
            out(f"  {'PASS' if not error else 'FAIL' if rel in worse else 'WARN'}  {rel}")
        if worse:
            record(digest, "refused")
            out("\nThe update is refused. With it, these resumes would fail (they pass now, or are new):")
            for rel in worse:
                out(f"  {rel}: {failed[rel]}")
            out("Nothing was installed; data/ is as it was.")
            raise SystemExit(1)
        for rel, error in failed.items():
            out(f"Warning: {rel} fails with and without this update, so it does not block it: {error}")
        pdfs = {rel.with_suffix(".pdf"): pdf for rel, (_, pdf) in new.items() if pdf}
        backup = swap_in(cfg.data_dir, {**files, **pdfs})
    except NotInstalled as e:
        out(str(e))
        raise SystemExit(1)
    record(digest, "installed")
    out(f"\nInstalled {len(files)} file(s) from {zp.name} into {cfg.data_dir}:")
    for rel in files:
        out(f"  {rel}")
    if backup:
        out(f"The files they replaced are saved in {backup}")
    out("Done." if failed else "All resumes pass. Done.")
