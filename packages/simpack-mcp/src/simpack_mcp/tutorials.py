"""Search authorized text exports and caption indexes. Do not follow their links."""

from __future__ import annotations

import os
import re
from itertools import islice
from pathlib import Path

from .catalog import tokens
from .config import Profile, ToolError, available, decode, read_bytes

FORMATS = {".srt", ".vtt", ".txt", ".md", ".tex", ".csv", ".tsv", ".jsonl"}
TIME = re.compile(r"((?:\d+:)?\d\d:\d\d[.,]\d{3})\s*-->")
SENSITIVE = re.compile(
    r"(?i)(?:[a-z]:[\\/]|\\\\|/(?:users|home)/|file://|@|\b(?:api[_-]?key|token|password|secret)\s*[:=])"
)
MAX_ENTRIES = 10000
MAX_INPUT = 64 * 1024**2


def files(root: Path, budget: list[int]):
    # Limit directory entries before sorting. Do not enter links, hidden trees
    # or anything that is not an explicitly supported text export.
    pending = [root]
    while pending and budget[0]:
        folder = pending.pop()
        if not available(folder, directory=True):
            continue
        with os.scandir(folder) as stream:
            entries = sorted(islice(stream, budget[0]), key=lambda e: e.name.casefold())
        budget[0] -= len(entries)
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if entry.is_dir(follow_symlinks=False):
                pending.append(Path(entry.path))
            elif entry.is_file(follow_symlinks=False) and Path(entry.name).suffix.lower() in FORMATS:
                yield Path(entry.path)


def search_tutorials(profile: Profile, query: str, limit: int = 10) -> dict:
    terms = tokens(query)
    if profile.mode != "local" or not profile.tutorial_roots:
        raise ToolError("no_tutorial_roots")
    results = []
    budget = [MAX_ENTRIES]
    remaining, skipped = MAX_INPUT, 0
    for mount, root in enumerate(profile.tutorial_roots, 1):
        if not available(root, directory=True):
            skipped += 1
            continue
        for path in files(root, budget):
            try:
                raw = read_bytes(path, min(remaining, 4 * 1024**2))
                remaining -= len(raw)
                text = decode(raw)
            except (ToolError, OSError):
                skipped += 1
                continue
            timestamp = None
            ref = path.relative_to(root).as_posix()
            for number, line in enumerate(text.splitlines(), 1):
                if m := TIME.match(line):
                    timestamp = m[1]
                    continue
                lower = line.casefold()
                if not all(t in lower for t in terms) or SENSITIVE.search(line):
                    continue
                start = max(0, lower.find(terms[0]) - 55)
                results.append(
                    {
                        "mount": mount,
                        "path": ref[:240],
                        "line": number,
                        "time": timestamp,
                        "snippet": line[start : start + 180].strip(),
                    }
                )
                if len(results) >= limit:
                    break
            if len(results) >= limit or not remaining:
                break
        if len(results) >= limit or not budget[0] or not remaining:
            break
    return {
        "evidence": "PERSONAL_METHOD",
        "results": results,
        "skipped": skipped,
        "partial": bool(skipped or not budget[0] or not remaining or len(results) >= limit),
    }
