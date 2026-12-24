"""Session-local FTS5 for approved, lightweight personal text. No on-disk index."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sqlite3
import stat
from collections import Counter
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path

from .catalog import tokens
from .config import PERSONAL_SCOPES, Profile, ToolError, available, decode, ordinary, read_checked
from .tutorials import FORMATS, SENSITIVE, TIME

ALIASES = {
    "corpus": "lightweight_corpus",
    "lightweight": "lightweight_corpus",
    "docs": "extracted_docs",
    "onenote_personal": "onenote",
    "ONENOTE_PERSONAL": "onenote",
    "captions": "subtitles",
    "subtitle": "subtitles",
    "tutorial": "tutorials",
}
SCOPES = ("all", *PERSONAL_SCOPES, *ALIASES)
CAPTIONS = {".srt", ".vtt", ".ass", ".ssa"}
TEXT = FORMATS | CAPTIONS | {".markdown", ".rst"}
IGNORE = {"node_modules", "site-packages", "build", "dist", "__pycache__", "images", "attachments"}
MAX_ENTRIES = 20_000
MAX_FILE = 4 * 1024**2
MAX_CHUNKS = 16 * 1024**2
MAX_INPUT = 96 * 1024**2
MAX_ROWS = 400_000
MAX_LINE = 4096
HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f]+")
PRIVATE = re.compile(
    r"(?i)-----BEGIN .*PRIVATE KEY-----|\b(?:bearer\s+\S+|(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-)[\w-]{12,})"
    r"""|(?:access[_-]?key|authorization|passwd|password|api[_-]?key|token|secret|credential|private[_-]?key)\s*['"]?\s*[:=]"""
)
ASS_STYLE = re.compile(r"\{[^}]*\}")
UNSAFE_CHAR = re.compile(r"[\x00-\x08\x0e-\x1f\ud800-\udfff]")
PRIVACY_HINT = re.compile(r"[@:/\\=_-]")


def sensitive(text: str) -> bool:
    if UNSAFE_CHAR.search(text):
        return True
    if not PRIVACY_HINT.search(text) and "bearer" not in text.casefold():
        return False
    return bool(SENSITIVE.search(text) or PRIVATE.search(text))


def searchable(text: str) -> str:
    """Tokenize contiguous Han as a phrase of characters, including two-character words."""
    return HAN.sub(lambda match: " " + " ".join(match[0]) + " ", text.casefold()).strip()


def mounts(profile: Profile) -> list[tuple[str, Path]]:
    if profile.personal_roots is not None:
        # More specific mounts own the display path when a tutorial folder overlaps them.
        return sorted(
            ((scope, path) for scope, paths in profile.personal_roots.items() for path in paths),
            key=lambda pair: (pair[0] == "tutorials", -len(pair[1].parts)),
        )
    result = []
    if base := profile.cache_root:
        corpus = base / "lightweight_corpus"
        result.extend(
            [
                ("onenote", base / "ONENOTE_PERSONAL"),
                ("onenote", corpus / "ONENOTE_PERSONAL"),
                ("extracted_docs", base / "extracted_docs"),
                ("extracted_docs", corpus / "extracted_docs"),
                ("blog", base / "blog"),
                ("subtitles", base / "subtitles"),
                ("lightweight_corpus", corpus),
            ]
        )
    for path in profile.tutorial_roots:
        name = path.name.casefold()
        kind = ALIASES.get(name, name)
        result.append((kind if kind in PERSONAL_SCOPES else "tutorials", path))
    return result


@dataclass(frozen=True, slots=True)
class Source:
    path: Path
    mount: int
    scopes: frozenset[str]
    scope: str
    relative: str
    size: int
    mtime: int

    def current(self, original: os.stat_result | None) -> bool:
        if original is None:
            return False
        try:
            info = ordinary(self.path)
            return os.path.samestat(original, info) and (info.st_size, info.st_mtime_ns) == (
                self.size,
                self.mtime,
            )
        except (OSError, ToolError):
            return False


def category(kind: str, path: Path) -> str:
    if kind in ("lightweight_corpus", "tutorials"):
        folders = {s.casefold() for s in path.parts[:-1]}
        if "onenote_personal" in folders:
            return "onenote"
        if "extracted_docs" in folders:
            return "extracted_docs"
        if path.suffix.lower() in CAPTIONS or "中英对照" in path.name or "subtitles" in folders:
            return "subtitles"
        if "blog" in folders or path.stem.casefold() == "blog":
            return "blog"
    return kind


@dataclass
class Inventory:
    entries_left: int = MAX_ENTRIES
    bytes_left: int = MAX_INPUT
    skipped: Counter = field(default_factory=Counter)
    unavailable: int = 0
    active: int = 0
    limited: bool = False
    roots: list = field(default_factory=list)
    folders: dict = field(default_factory=dict)
    tutorials: tuple[Path, ...] = ()

    def membership(self, path: Path, kind: str, tag: str) -> frozenset[str]:
        scopes = {"all", kind, tag}
        if any(path.is_relative_to(root) for root in self.tutorials):
            scopes.add("tutorials")
        return frozenset(scopes)

    @staticmethod
    def listing(folder: Path, maximum: int) -> dict:
        # Recheck only entry metadata on warm calls. Keep insertion order so a changed
        # parent (including a replacement junction) invalidates its descendants first.
        with os.scandir(folder) as children:
            return {e.name: e.stat(follow_symlinks=False) for e in islice(children, maximum)}

    @staticmethod
    def signature(listing: dict) -> dict:
        # Each directory has its own child listing. NTFS can update the parent's
        # cached directory timestamp after its children are already visible.
        return {
            name: (
                s.st_size,
                None if stat.S_ISDIR(s.st_mode) else s.st_mtime_ns,
                s.st_mode,
                getattr(s, "st_file_attributes", 0),
            )
            for name, s in listing.items()
        }

    def unchanged(self, profile: Profile) -> bool:
        if self.entries_left <= 0 or self.roots != self.root_status(profile):
            return False
        try:
            return all(
                self.signature(self.listing(folder, len(previous) + 1)) == previous
                for folder, previous in self.folders.items()
            )
        except OSError:
            return False

    @staticmethod
    def root_status(profile: Profile):
        return [(kind, path, available(path, directory=True)) for kind, path in mounts(profile)]

    def walk(self, root: Path, kind: str):
        pending = [root]
        while pending:
            folder = pending.pop()
            if folder in self.folders:
                continue
            if self.entries_left <= 0:
                self.limited = True
                return
            if not available(folder, directory=True):
                self.skipped.update(self.membership(folder, kind, kind))
                continue
            try:
                entries = self.listing(folder, self.entries_left)
                self.folders[folder] = self.signature(entries)
                self.entries_left -= len(entries)
            except OSError:
                self.skipped.update(self.membership(folder, kind, kind))
                continue
            # T001's text shards may contain retired revisions. Prefer its current feed.
            feed = kind == "extracted_docs" and folder == root and "chunks.jsonl" in entries
            for name, info in sorted(entries.items(), key=lambda item: item[0].casefold()):
                if feed and name.casefold() in ("markdown", "manifest.csv", "readme.md", "index.md"):
                    continue
                if name.startswith(".") or name.casefold() in IGNORE:
                    continue
                path = folder / name
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x402:
                    self.skipped.update(self.membership(path, kind, category(kind, path.relative_to(root))))
                    continue
                if stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                elif stat.S_ISREG(info.st_mode) and path.suffix.lower() in TEXT:
                    yield path, info

    def scan(self, profile: Profile) -> tuple[Source, ...]:
        files = {}
        self.roots = self.root_status(profile)
        self.tutorials = (
            profile.tutorial_roots
            if profile.personal_roots is None
            else profile.personal_roots.get("tutorials", ())
        )
        for mount, (kind, root, present) in enumerate(self.roots, 1):
            if not present:
                self.unavailable += 1
                continue
            self.active += 1
            for path, info in self.walk(root, kind):
                if path in files:
                    continue
                ref = path.relative_to(root)
                tag = category(kind, ref)
                scopes = self.membership(path, kind, tag)
                if sensitive(ref.as_posix()):
                    self.skipped.update(scopes)
                    continue
                max_file = MAX_CHUNKS if tag == "extracted_docs" and path.name == "chunks.jsonl" else MAX_FILE
                if info.st_size > max_file:
                    self.skipped.update(scopes)
                    continue
                if info.st_size > self.bytes_left:
                    self.limited = True
                    continue
                self.bytes_left -= info.st_size
                files[path] = Source(
                    path, mount, scopes, tag, ref.as_posix()[:240], info.st_size, info.st_mtime_ns
                )
        self.limited |= self.entries_left == 0
        return tuple(files.values())


def chunk(line: str) -> tuple[str, str | None]:
    """Read text and a bounded locator, never return arbitrary JSON fields or follow paths."""
    try:
        item = json.loads(line)
    except (ValueError, RecursionError):
        return "", None
    if not isinstance(item, dict) or item.get("namespace", "personal") != "personal":
        return "", None
    value = item.get("text", item.get("content"))
    if not isinstance(value, str):
        return "", None
    clean = " ".join(x for x in value.splitlines() if not sensitive(x))
    unit, start, end = (item.get(k) for k in ("unit", "start", "end"))
    if (
        unit in ("page", "slide", "line", "paragraph")
        and type(start) is type(end) is int
        and 1 <= start <= end <= 10_000_000
    ):
        locator = {"unit": unit, "start": start, "end": end}
        if re.fullmatch(r"[0-9a-f]{64}-\d{1,10}", str(item.get("chunk_id"))):
            locator["chunk_id"] = item["chunk_id"]
        return clean, json.dumps(locator)
    return clean, None


def passages(source: Source, text: str):
    suffix = source.path.suffix.lower()
    timestamp = None
    fields = {}
    for number, line in enumerate(io.StringIO(text, newline=None), 1):
        line = line.strip()
        locator = None
        if not line or len(line) > MAX_LINE:
            continue
        if suffix == ".jsonl":
            line, locator = chunk(line)
        elif suffix in (".srt", ".vtt"):
            if match := TIME.match(line):
                timestamp = match[1]
                continue
            if line.isdecimal() or line.startswith(("WEBVTT", "NOTE ")):
                continue
        elif suffix in (".ass", ".ssa"):
            row = line.split(",", 9)
            if len(row) != 10 or not line.startswith("Dialogue:"):
                continue
            timestamp = row[1] if re.fullmatch(r"\d+:\d\d:\d\d\.\d{2,3}", row[1]) else None
            line = ASS_STYLE.sub("", row[-1]).replace(r"\N", " ")
        elif suffix in (".csv", ".tsv") and (number == 1 or fields):
            row = next(csv.reader([line], delimiter="\t" if suffix == ".tsv" else ","), [])
            if number == 1:
                # Skip processing ledgers and translation QA queues, which can include
                # rejected alternatives, internal paths and task identifiers.
                if {"relative_source", "status"} <= set(row):
                    return
                if "zh_text" in row and "en_text" in row:
                    fields = {k: row.index(k) for k in ("zh_text", "en_text", "start") if k in row}
                    continue
            else:
                if len(row) <= max(fields.values()):
                    continue
                line = " ".join(row[fields[k]] for k in ("zh_text", "en_text"))
                start = row[fields["start"]] if "start" in fields else ""
                timestamp = start if re.fullmatch(r"(?:\d+:)?\d\d:\d\d[.,]\d{3}", start) else None
        if not line.strip() or sensitive(line):
            continue
        yield number, timestamp, line, locator


class PersonalKB:
    """Reuse an inventory and lazily add only requested text categories to session memory."""

    def __init__(self, profile: Profile):
        self.profile = profile
        self.db = None
        self.inventory = None
        self.sources = ()
        self.loaded = {}
        self.identities = {}
        self.failed = set()
        self.limited = False
        self.rows = 0

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
        self.inventory = None
        self.sources = ()
        self.loaded.clear()
        self.identities.clear()
        self.failed.clear()
        self.rows = 0
        self.limited = False

    def refresh(self):
        if self.inventory and self.inventory.unchanged(self.profile):
            return
        self.close()
        inventory = Inventory()
        self.sources = inventory.scan(self.profile)
        if not inventory.active:
            raise ToolError("no_personal_roots")
        self.db = sqlite3.connect(":memory:")
        self.db.execute("PRAGMA temp_store=MEMORY")
        self.db.execute("""CREATE VIRTUAL TABLE lines USING fts5(
            terms, raw UNINDEXED, source UNINDEXED, line UNINDEXED, stamp UNINDEXED,
            category UNINDEXED, scopes UNINDEXED, locator UNINDEXED,
            tokenize='unicode61 remove_diacritics 0')""")
        self.inventory = inventory

    def add_sources(self, selected: list[int]) -> bool:
        missing = [i for i in selected if i not in self.loaded]
        for index in missing:
            source = self.sources[index]
            before = self.rows
            try:
                data, identity = read_checked(source.path, source.size)
                if (identity.st_size, identity.st_mtime_ns) != (source.size, source.mtime):
                    raise ToolError("file_changed")
                self.identities[index] = identity
                content = decode(data)
                memberships = "|" + "|".join(sorted(source.scopes)) + "|"
                for number, stamp, line, locator in passages(source, content):
                    if self.rows >= MAX_ROWS:
                        self.limited = True
                        break
                    self.db.execute(
                        "INSERT INTO lines VALUES(?,?,?,?,?,?,?,?)",
                        (searchable(line), line, index, number, stamp, source.scope, memberships, locator),
                    )
                    self.rows += 1
            except (ToolError, OSError, csv.Error):
                self.failed.add(index)
            self.loaded[index] = self.rows - before
            if self.limited:
                break
        self.db.commit()
        return not missing

    def ranked(self, expression: str, scope: str, maximum: int):
        if scope == "all":
            # A large subtitle collection otherwise crowds out longer notes and articles.
            # Sort identifiers only, then read the bounded set of display fields.
            return self.db.execute(
                """WITH ranked AS (
                     SELECT rowid, source, line, rank AS score,
                            row_number() OVER (PARTITION BY category ORDER BY rank, source, line) AS pos
                     FROM lines WHERE lines MATCH ?
                   ), chosen AS (
                     SELECT * FROM ranked ORDER BY (pos>1), score, source, line LIMIT ?
                   )
                   SELECT l.raw,l.source,l.line,l.stamp,l.locator
                   FROM chosen c JOIN lines l ON l.rowid=c.rowid
                   ORDER BY (c.pos>1), c.score, c.source, c.line""",
                (expression, maximum),
            )
        return self.db.execute(
            """SELECT raw,source,line,stamp,locator FROM lines WHERE lines MATCH ?
               AND instr(scopes, ?) ORDER BY rank, source, line LIMIT ?""",
            (expression, f"|{scope}|", maximum),
        )

    def search(self, query: str, scope: str = "all", limit: int = 10) -> dict:
        if self.profile.mode != "local":
            self.close()
            raise ToolError("personal_kb_disabled")
        if scope not in SCOPES:
            raise ToolError("invalid_scope")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ToolError("invalid_limit")
        scope = ALIASES.get(scope, scope)
        words = tokens(query)
        self.refresh()
        inventory = self.inventory
        selected = [i for i, source in enumerate(self.sources) if scope in source.scopes]
        reused = self.add_sources(selected)
        expression = " AND ".join(f'"{searchable(word)}"*' for word in words)
        hits = self.ranked(expression, scope, 8 * limit + 1)
        checked, unique, results = {}, set(), []
        examined = 0
        for raw, index, line, stamp, locator in hits:
            examined += 1
            source = self.sources[index]
            if index not in checked:
                checked[index] = source.current(self.identities.get(index))
                if not checked[index]:
                    self.inventory = None  # Discard the snapshot before the next lookup.
            folded = raw.casefold()
            if not checked[index] or folded in unique or not all(word in folded for word in words):
                continue
            unique.add(folded)
            start = max(0, folded.find(words[0]) - 55)
            results.append(
                {
                    "scope": source.scope,
                    "mount": source.mount,
                    "path": source.relative,
                    "line": line,
                    "time": stamp,
                    "snippet": raw[start : start + 180].strip(),
                    "location": json.loads(locator) if locator else None,
                }
            )
            if len(results) == limit:
                break
        skipped = (
            len(self.failed.intersection(selected))
            + inventory.skipped[scope]
            + sum(not ok for ok in checked.values())
        )
        return {
            "evidence": "PERSONAL_METHOD",
            "scope": scope,
            "backend": "memory_fts5",
            "cache_hit": reused,
            "files": len(selected),
            "indexed_rows": sum(self.loaded.get(i, 0) for i in selected),
            "skipped": skipped,
            "unavailable_roots": inventory.unavailable,
            "results": results,
            "partial": bool(
                not selected
                or skipped
                or inventory.limited
                or self.limited
                or len(results) == limit
                or examined > 8 * limit
            ),
        }
