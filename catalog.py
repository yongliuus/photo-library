"""Local catalog and verified exports. The library is read in place."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sqlite3
import tempfile
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path

PHOTO_EXTENSIONS = {
    ".jpg", ".jpeg", ".heic", ".heif", ".png", ".bmp", ".gif", ".tiff",
    ".tif", ".webp", ".avif", ".thm", ".psd",
}
VIDEO_EXTENSIONS = {
    ".mov", ".mp4", ".3gp", ".3g2", ".avi", ".mpg", ".mpeg", ".mts",
    ".m2ts", ".mkv", ".wmv", ".webm", ".m4v", ".vob", ".dv", ".m2t", ".flv", ".asf",
}
UNKNOWN_YEAR = "Unknown year"
UNKNOWN_PLACE = "Unknown location"
UNKNOWN_DATE = "Unknown date"


@dataclass(frozen=True, slots=True)
class Media:
    path: str
    kind: str
    year: str
    month: str
    place: str
    day: str
    size: int
    mtime: int


@contextmanager
def connect(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS media (
            path TEXT PRIMARY KEY, kind TEXT NOT NULL, year TEXT NOT NULL,
            month TEXT NOT NULL, place TEXT NOT NULL, day TEXT NOT NULL,
            size INTEGER NOT NULL, mtime INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS reference (
            person TEXT NOT NULL COLLATE NOCASE, path TEXT NOT NULL,
            vector BLOB NOT NULL, PRIMARY KEY (person, path)
        );
        CREATE TABLE IF NOT EXISTS assignment (
            path TEXT NOT NULL, ordinal INTEGER NOT NULL,
            person TEXT NOT NULL COLLATE NOCASE,
            size INTEGER NOT NULL, mtime INTEGER NOT NULL, vector BLOB,
            PRIMARY KEY (path, ordinal)
        );
    """)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def from_path(p: Path, root: Path, kind: str) -> Media:
    parts = p.relative_to(root).parts
    year = UNKNOWN_YEAR
    place = UNKNOWN_PLACE
    day = UNKNOWN_DATE
    if len(parts) == 4 and (parts[0] == UNKNOWN_YEAR or re.fullmatch(r"\d{4}", parts[0])):
        year, place, day = parts[:3]
    try:
        parsed = date.fromisoformat(day)
    except ValueError:
        parsed = None
    if parsed:
        month = parsed.strftime("%Y-%m")
    elif re.match(r"^\d{4}-(?:0[1-9]|1[0-2])(?:\s|$)", day):
        month = day[:7]
    else:
        month = "Unknown month"
    st = p.stat()
    return Media(str(p), kind, year, month, place, day, st.st_size, st.st_mtime_ns)


def refresh(db: Path, libraries: dict[str, Path], report=lambda _message: None) -> tuple[int, list[str]]:
    warnings: list[str] = []
    seen = 0
    with connect(db) as conn:
        for kind, root in libraries.items():
            if not root.is_dir():
                warnings.append(f"{root} is unavailable. Its previous entries were kept.")
                continue
            actual: set[str] = set()
            indexed = {p: (n, m) for p, n, m in conn.execute(
                "SELECT path,size,mtime FROM media WHERE kind=?", (kind,)
            )}
            extensions = PHOTO_EXTENSIONS if kind == "Photo" else VIDEO_EXTENSIONS
            errors = []
            for parent, dirs, files in os.walk(root, onerror=errors.append):
                if Path(parent) == root:
                    dirs[:] = [v for v in dirs if v.casefold() != "source files"]
                dirs[:] = [v for v in dirs if not (Path(parent) / v).is_symlink()]
                for filename in files:
                    p = Path(parent) / filename
                    if p.suffix.casefold() not in extensions:
                        continue
                    try:
                        item = from_path(p, root, kind)
                    except OSError as exc:
                        errors.append(exc)
                        continue
                    actual.add(item.path)
                    seen += 1
                    if indexed.get(item.path) != (item.size, item.mtime):
                        conn.execute(
                            "INSERT OR REPLACE INTO media VALUES(?,?,?,?,?,?,?,?)",
                            (item.path, item.kind, item.year, item.month, item.place, item.day, item.size, item.mtime),
                        )
                    if seen % 1500 == 0:
                        conn.commit()
                        report(f"Checking the library · {seen:,} files")
            if errors:
                warnings.append(f"{kind} scan had {len(errors)} read errors. Previous entries were kept.")
            else:
                conn.executemany("DELETE FROM media WHERE path=?", ((p,) for p in indexed.keys() - actual))
            conn.commit()
    return seen, warnings


def items(db: Path) -> list[Media]:
    with connect(db) as conn:
        return [Media(*row) for row in conn.execute("""
            SELECT * FROM media
            ORDER BY year='Unknown year', year DESC, day='Unknown date', day DESC, path COLLATE NOCASE
        """)]


def facets(rows: list[Media], order, selected, matches):
    """Build each list from the media still eligible at its stage of the view."""
    available = list(rows)
    options = {}
    selection = {}
    for field in order:
        if field == "person":
            paths = {item.path for item in available}
            values = sorted((name for name, hits in matches.items() if not paths.isdisjoint(hits)), key=str.casefold)
        elif field == "year":
            years = {item.year for item in available}
            values = sorted(years - {UNKNOWN_YEAR}, reverse=True)
            if UNKNOWN_YEAR in years:
                values.append(UNKNOWN_YEAR)
        else:
            values = sorted({getattr(item, field) for item in available},
                            key=lambda value: (value.startswith("Unknown"), value.casefold()))
        options[field] = values
        value = selected.get(field, "")
        selection[field] = value if value in values else ""
        if selection[field]:
            if field == "person":
                available = [item for item in available if item.path in matches[value]]
            else:
                available = [item for item in available if getattr(item, field) == value]
    return available, options, selection


def file_digest(p: Path) -> bytes:
    with p.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def export(media: list[Media], destination: Path, report=lambda _message: None) -> tuple[int, int, list[str]]:
    copied = skipped = 0
    errors: list[str] = []
    existing: dict[int, list[Path]] = defaultdict(list)
    hashes: dict[Path, bytes] = {}
    for p in destination.iterdir():
        if p.is_file():
            existing[p.stat().st_size].append(p)
    for i, item in enumerate(media, 1):
        src = Path(item.path)
        temp = None
        try:
            st = src.stat()
            if (st.st_size, st.st_mtime_ns) != (item.size, item.mtime):
                raise OSError("Source changed. Refresh the library and retry.")
            sha = hashlib.sha256()
            with src.open("rb") as source, tempfile.NamedTemporaryFile(
                dir=destination, prefix=".photo-library-", suffix=".partial", delete=False
            ) as stream:
                temp = Path(stream.name)
                while block := source.read(4 * 1024 * 1024):
                    sha.update(block)
                    stream.write(block)
            h = sha.digest()
            synced = False
            for same_size in existing[item.size]:
                if same_size not in hashes:
                    hashes[same_size] = file_digest(same_size)
                if hashes[same_size] == h:
                    synced = True
                    break
            if synced:
                skipped += 1
                continue
            if temp.stat().st_size != item.size or file_digest(temp) != h:
                raise OSError("Copy verification failed.")
            after = src.stat()
            if (after.st_size, after.st_mtime_ns) != (item.size, item.mtime):
                raise OSError("Source changed during the copy.")
            target = destination / src.name
            sequence = 2
            while target.exists():
                target = destination / f"{src.stem} ({sequence}){src.suffix}"
                sequence += 1
            shutil.copystat(src, temp)
            temp.rename(target)
            existing[item.size].append(target)
            hashes[target] = h
            copied += 1
        except OSError as exc:
            errors.append(f"{src.name} · {exc}")
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
            report(f"Copy to folder · {i:,} of {len(media):,}")
    return copied, skipped, errors
