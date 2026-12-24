"""Only the operator can grant access. Client inputs never expand variables."""

from __future__ import annotations

import json
import ntpath
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

VERSIONS = ("2021x.6", "2026.5", "2027")
PERSONAL_SCOPES = ("lightweight_corpus", "extracted_docs", "onenote", "blog", "subtitles", "tutorials")
MAX_TEXT = 8 * 1024**2


class ToolError(Exception):
    """Fixed, client-safe error. Never interpolate source names or OS errors."""


def local_path(value: str) -> Path:
    """Reject UNC, device namespaces, traversal and NTFS streams before I/O."""
    if not isinstance(value, str) or not value.strip() or len(value) > 2048:
        raise ToolError("invalid_path")
    drive, rest = ntpath.splitdrive(value)
    if (
        value.startswith(("\\", "//"))
        or ":" in rest
        or any(ord(c) < 32 or c in '*?"<>|' for c in value)
        or (
            drive
            and (os.name != "nt" or not re.fullmatch("[a-zA-Z]:", drive) or not rest.startswith(("\\", "/")))
        )
    ):
        raise ToolError("invalid_path")
    for part in re.split(r"[\\/]", rest):
        if (
            part
            and part != "."
            and (
                part.endswith((" ", "."))
                or re.fullmatch(
                    r"(?i)(?:con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³]) *(?:\..*)?", part
                )
            )
        ):
            raise ToolError("invalid_path")
    path = Path(value)
    if path.root and not path.is_absolute():
        raise ToolError("invalid_path")
    return path


def ordinary(path: Path, *, directory: bool = False) -> os.stat_result:
    """Do not traverse symbolic links, junctions or other reparse points."""
    if not path.is_absolute() or not path.name:
        raise ToolError("path_denied")
    if os.name == "nt":
        from ctypes import windll

        if windll.kernel32.GetDriveTypeW(path.anchor) == 4:  # DRIVE_REMOTE
            raise ToolError("path_denied")
    for parent in reversed(path.parents):
        if parent.name:
            entry = parent.lstat()
            if not stat.S_ISDIR(entry.st_mode) or getattr(entry, "st_file_attributes", 0) & 0x400:
                raise ToolError("path_denied")
    info = path.lstat()
    if getattr(info, "st_file_attributes", 0) & 0x400 or path.resolve(strict=True) != path:
        raise ToolError("path_denied")
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ToolError("path_denied")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ToolError("path_denied")
    return info


def available(path: Path | None, *, directory: bool = False) -> bool:
    if path is None:
        return False
    try:
        ordinary(path, directory=directory)
        return True
    except (OSError, ToolError, ValueError):
        return False


def read_checked(path: Path, maximum: int = MAX_TEXT) -> tuple[bytes, os.stat_result]:
    info = ordinary(path)
    if info.st_size > maximum:
        raise ToolError("file_too_large")
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ToolError("file_changed")
        data = stream.read(maximum + 1)
        after = os.fstat(stream.fileno())
    if len(data) > maximum:
        raise ToolError("file_too_large")
    if after.st_mtime_ns != info.st_mtime_ns or after.st_size != info.st_size or after.st_nlink != 1:
        raise ToolError("file_changed")
    return data, info


def read_bytes(path: Path, maximum: int = MAX_TEXT) -> bytes:
    return read_checked(path, maximum)[0]


def decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ("utf-16",)
    else:
        encodings = ("utf-8-sig", "gb18030")
    for encoding in encodings:
        try:
            text = data.decode(encoding)
        except UnicodeError:
            continue
        if not re.search(r"[\x00-\x08\x0e-\x1f]", text):
            return text
    raise ToolError("unsupported_text")


@dataclass
class Profile:
    mode: str = "public"
    installations: dict[str, Path] = field(default_factory=dict)
    qch: dict[str, Path] = field(default_factory=dict)
    fts: Path | None = None
    legacy_fts: Path | None = None
    cache_root: Path | None = None
    allowed_roots: tuple[Path, ...] = ()
    tutorial_roots: tuple[Path, ...] = ()
    # An explicit map replaces discovery. An empty map grants no KB roots.
    personal_roots: dict[str, tuple[Path, ...]] | None = None

    def help_path(self, version: str) -> Path | None:
        if version in self.qch:
            return self.qch[version]
        if root := self.installations.get(version):
            return root / "doc" / "spckdoc.qch"
        return None

    def model(self, value: str, suffix: str) -> Path:
        candidate = local_path(value)
        if candidate.suffix.casefold() != suffix:
            raise ToolError("wrong_extension")
        if self.mode != "local":
            raise ToolError("path_denied_or_ambiguous")
        matches = []
        for root in self.allowed_roots:
            path = root / candidate
            if path.is_relative_to(root) and available(path):
                matches.append(path)
        if len(set(matches)) != 1:
            raise ToolError("path_denied_or_ambiguous")
        return matches[0]


def unique_fields(pairs: list[tuple]) -> dict:
    if len(dict(pairs)) != len(pairs):
        raise ToolError("duplicate_profile_key")
    return dict(pairs)


def load_profile(file: Path | None) -> Profile:
    if file is None:
        return Profile()
    file = file.absolute()
    raw = json.loads(read_bytes(file, 65536).decode("utf-8-sig"), object_pairs_hook=unique_fields)
    if not isinstance(raw, dict) or raw.get("mode") not in ("local", "public"):
        raise ToolError("invalid_profile")
    if set(raw) - set(Profile.__annotations__):
        raise ToolError("unknown_profile_key")
    if raw["mode"] == "public" and any(
        raw.get(key)
        for key in ("tutorial_roots", "allowed_roots", "cache_root", "legacy_fts", "personal_roots")
    ):
        raise ToolError("private_sources_require_local_mode")

    def path(value: str | None) -> Path | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ToolError("invalid_profile")
        if match := re.fullmatch(r"\$\{(SIMPACK_[A-Z0-9_]+)\}", value):
            value = os.environ.get(match[1])
            if not value:
                return None  # Unbound optional mounts grant nothing.
        if "$" in value:
            raise ToolError("invalid_profile")
        result = file.parent / local_path(value)
        if not result.name:
            raise ToolError("volume_root_denied")
        return result

    def mapping(key: str) -> dict[str, Path]:
        fields = raw.get(key, {})
        if not isinstance(fields, dict) or set(fields) - set(VERSIONS):
            raise ToolError("invalid_versions")
        return {v: p for v, item in fields.items() if (p := path(item))}

    def roots(items: list) -> tuple[Path, ...]:
        if not isinstance(items, list) or len(items) > 16:
            raise ToolError("invalid_roots")
        return tuple(p for item in items if (p := path(item)))

    cache = path(raw.get("cache_root"))
    fts = path(raw.get("fts"))
    if cache and not fts:
        fts = cache / "doclib_index" / "simpack_doc_fts.sqlite"
    personal = None
    if "personal_roots" in raw:
        fields = raw["personal_roots"]
        if not isinstance(fields, dict) or set(fields) - set(PERSONAL_SCOPES):
            raise ToolError("invalid_personal_roots")
        personal = {name: roots(items) for name, items in fields.items()}
        if sum(map(len, personal.values())) > 16:
            raise ToolError("invalid_roots")
    return Profile(
        raw["mode"],
        mapping("installations"),
        mapping("qch"),
        fts,
        path(raw.get("legacy_fts")),
        cache,
        roots(raw.get("allowed_roots", [])),
        roots(raw.get("tutorial_roots", [])),
        personal,
    )
