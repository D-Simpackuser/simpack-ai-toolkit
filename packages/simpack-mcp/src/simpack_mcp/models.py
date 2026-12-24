"""Read-only search over a closed model catalog. MCP exposes curated entries only."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path

from .catalog import DB_ERRORS, database, tokens
from .config import Profile, ToolError, local_path, ordinary
from .personal import searchable, sensitive

CATALOG_NAME = "simpack_models_catalog.sqlite"
APPLICATION_ID = 0x534D504B
SCHEMA_VERSION = 1
DOMAINS = (
    "Rail/Vehicle",
    "Track/FlexTrack/Bridge",
    "Drivetrain/Gear/Bearing",
    "FlexBody/FBI",
    "Suspension/Automotive",
    "UserRoutine/CoSim/CSE/FMU",
    "General/Demo",
)
STATUSES = ("COMPLETE", "PARTIAL_MISSING_DEPS", "ORPHAN")
CODE = re.compile(r"(?i)^(FE|JT|CT|RE|CTN|CE|EX|RD|GP)[ _-]?(\d{1,5})$")
MARKERS = (
    "FlexBody",
    "FlexTrack",
    "Track",
    "Wheel-Rail",
    "User Routine",
    "Substructure",
    "CoSim",
    "FMU",
    "CSE",
    "SIMAT",
    "U-Input",
)


def domain_name(value: str) -> str:
    for name in DOMAINS:
        if value.casefold() in (name.casefold(), *name.casefold().split("/")):
            return name
    raise ToolError("invalid_domain")


def element_name(value: str) -> str:
    if match := CODE.fullmatch(value):
        return f"{match[1].upper()}_{int(match[2]):03d}"
    for tag in MARKERS:
        if re.sub("[ _-]", "", value.casefold()) == re.sub("[ _-]", "", tag.casefold()):
            return tag
    raise ToolError("invalid_element")


def check_catalog(db: sqlite3.Connection) -> None:
    if (
        db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
        or db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION
    ):
        raise ToolError("incompatible_model_catalog")


def matches(
    db: sqlite3.Connection,
    *,
    query: str | None = None,
    domain: str | None = None,
    element: str | None = None,
    version: str | None = None,
    complete_only: bool = False,
    status: str | None = None,
    source: str | None = None,
    curated_only: bool = False,
    limit: int = 10,
):
    """Parameter binding only. The local CLI and the restricted MCP view share filters."""
    check_catalog(db)
    db.row_factory = sqlite3.Row
    clauses, params = [], []
    join, rank = "", ""
    if query is not None:
        if len(query) > 160:
            raise ToolError("invalid_query")
        words = tokens(element_name(query) if CODE.fullmatch(query) else query)
        join = "JOIN models_fts ON models_fts.rowid=m.id"
        clauses.append("models_fts MATCH ?")
        params.append(" AND ".join(f'"{searchable(word)}"*' for word in words))
        rank = "models_fts.rank, "
    if domain:
        clauses.append("m.domain=?")
        params.append(domain_name(domain))
    if element:
        clauses.append("m.id IN (SELECT model_id FROM model_elements WHERE element=?)")
        params.append(element_name(element))
    if version:
        if not re.fullmatch(r"\d{1,8}[xX]?(?:\.\d{1,4}){0,3}", version):
            raise ToolError("invalid_version")
        # Major labels include patch releases but keep the separate x line distinct.
        clauses.append("(m.version=? OR m.version_number=? OR m.version GLOB ?)")
        params.extend((version.lower(), version, version.lower() + ".*"))
    if complete_only:
        clauses.append("m.dependency_status='COMPLETE'")
    if status:
        if status not in STATUSES:
            raise ToolError("invalid_status")
        clauses.append("m.dependency_status=?")
        params.append(status)
    if source:
        clauses.append("m.source=?")
        params.append(source)
    if curated_only:
        clauses.append("m.article_id IS NOT NULL")
    where = " AND ".join(clauses) if clauses else "1"
    return db.execute(
        f"""SELECT m.id,m.model_key,m.path,m.bytes,m.mtime_ns,m.domain,m.version,m.version_number,
                   m.source,m.role,m.case_id,m.parse_status,m.dependency_status,m.dependency_count,
                   m.issue_count,m.article_id,m.lesson,m.duplicate_count,
                   (SELECT group_concat(element, '|') FROM
                       (SELECT element FROM model_elements WHERE model_id=m.id ORDER BY element)) AS tags
            FROM models m {join} WHERE {where}
            ORDER BY {rank}m.article_id IS NULL, m.dependency_status IS NOT 'COMPLETE', m.id LIMIT ?""",
        [*params, limit],
    )


def approved(row: sqlite3.Row, roots: tuple[Path, ...]) -> dict | None:
    """Never follow a dependency. Check an authorized ordinary model's metadata only."""
    try:
        path = local_path(row["path"])
        if not path.is_absolute() or path.suffix.lower() not in (".spck", ".spcksub"):
            return None
        if not any(
            path.is_relative_to(root) and not sensitive(path.relative_to(root).as_posix()) for root in roots
        ):
            return None
        info = ordinary(path)
        if (info.st_size, info.st_mtime_ns) != (row["bytes"], row["mtime_ns"]):
            return None
        tags = [element_name(tag) for tag in (row["tags"] or "").split("|") if tag]
        if (
            row["parse_status"] != "PARSED"
            or row["domain"] not in DOMAINS
            or row["dependency_status"] != "COMPLETE"
            or row["issue_count"] != 0
            or not re.fullmatch(r"\d{2}-\d{2}", row["article_id"])
            or not re.fullmatch(r"[\d.x]{1,20}", row["version"])
        ):
            return None
        return {
            "path": str(path),
            "version": row["version"],
            "domain": row["domain"],
            "elements": tags,
            "dependency_status": row["dependency_status"],
            "article_id": row["article_id"],
        }
    except (OSError, TypeError, ValueError, ToolError):
        return None


def search_models(
    profile: Profile,
    query: str | None = None,
    domain: str | None = None,
    element: str | None = None,
    version: str | None = None,
    complete_only: bool = True,
    limit: int = 10,
) -> dict:
    if profile.mode != "local":
        return {"status": "disabled", "results": []}
    if not profile.cache_root or not profile.allowed_roots:
        return {"status": "unavailable", "results": []}
    if type(limit) is not int or not 1 <= limit <= 50 or type(complete_only) is not bool:
        raise ToolError("invalid_arguments")
    try:
        with closing(database(profile.cache_root / "model_catalog" / CATALOG_NAME)) as db:
            rows = matches(
                db,
                query=query,
                domain=domain,
                element=element,
                version=version,
                complete_only=complete_only,
                curated_only=True,
                limit=-1,
            )
            results = []
            for row in rows:
                if item := approved(row, profile.allowed_roots):
                    results.append(item)
                    if len(results) > limit:
                        break
    except DB_ERRORS as exc:
        if isinstance(exc, ToolError) and str(exc) in (
            "invalid_element",
            "invalid_version",
            "invalid_domain",
            "invalid_query",
            "expected_1_to_16_search_terms",
        ):
            raise
        return {"status": "unavailable", "results": []}
    return {
        "status": "ok" if results else "not_found",
        "evidence": "FILE_FACT",
        "curated_only": True,
        "truncated": len(results) > limit,
        "results": results[:limit],
    }
