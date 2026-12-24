"""Bounded, local help search. Persistent databases are read-only snapshots."""

from __future__ import annotations

import hashlib
import html
import re
import sqlite3
import zlib
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from .config import VERSIONS, Profile, ToolError, available, ordinary

if TYPE_CHECKING:
    from .outline import Outline

MAX_PAGE = 2 * 1024**2
DB_ERRORS = (sqlite3.Error, OSError, ToolError, ValueError, OverflowError)
WORD = re.compile(r"[^\W_]+")
ELEMENT = re.compile(
    r"(?i)(?<![a-z0-9])(force[ _-]*element|fe|fes|joint|jt|jnts|constraint|cn|ct|cnsts)"
    r"[ _:#-]*(\d{1,5})(?![a-z0-9])"
)
RESULT_ELEMENT = re.compile(r"(?i)(?<![a-z0-9])(?:result[ _-]*element|re|rss)[ _:#-]*(\d{1,5})(?![a-z0-9])")
FAMILIES = {
    "FE": ("fe", "fes", "forceelement"),
    "JT": ("jt", "joint", "jnts"),
    "CT": ("ct", "cn", "constraint", "cnsts"),
}
DOMAIN_IDS = {
    "modeling": "D01",
    "joint": "D02",
    "force": "D03",
    "flexbody": "D04",
    "wheel/rail": "D05",
    "drivetrain": "D06",
    "solver": "D07",
    "post": "D08",
    "qtscript": "D09",
    "cosim": "D10",
}
DOMAINS = {
    "force": ("-fes-", "force element", "force elements", "forces", "contact"),
    "joint": ("-jnts-", "joint", "joints", "constraint", "constraints", "-cnsts-"),
    "solver": ("slv", "solver", "solvers", "integrator", "integration"),
    "qtscript": ("spckqts", "qtscript", "scripting", "script"),
    "flexbody": ("flexible", "flexbody", "flexible bodies", "fbi", "flextrack", "-flx"),
    "wheel/rail": ("wheel", "rail", "track"),
    "drivetrain": ("drivetrain", "gear", "bearing", "powertrain"),
    "cosim": ("co-simulation", "cosim", "cse", "fmu", "user routine", "user routines", "fmi"),
    "modeling": ("modeling", "topology", "marker", "spckmod", "body"),
    "post": ("post", "result", "frequency", "fft"),
}


def element_code(value: str, *, include_results: bool = False) -> str | None:
    if include_results and (match := RESULT_ELEMENT.search(value)):
        return f"RE_{int(match[1]):03d}"
    if match := ELEMENT.search(value):
        prefix = re.sub("[ _-]", "", match[1]).casefold()
        for code, aliases in FAMILIES.items():
            if prefix in aliases:
                return f"{code}_{int(match[2]):03d}"
    return None


def tokens(query: str) -> list[str]:
    terms = WORD.findall(query.casefold())
    if not terms or len(terms) > 16:
        raise ToolError("expected_1_to_16_search_terms")
    return terms


def page_ref(value: str) -> str:
    value = value.replace("\\", "/").strip()
    if ":" in value or value.startswith("/") or ".." in value.split("/"):
        return "external-page"
    return value[:256]


def domain_key(domain: str) -> str:
    name = domain.casefold()
    for key, aliases in DOMAINS.items():
        if name == key or name in aliases or name.upper() == DOMAIN_IDS[key]:
            return key
    return name


def domain_match(domain: str | None, meta: str) -> bool:
    if not domain:
        return True
    key = domain_key(domain)
    return any(s in meta for s in (key, *DOMAINS.get(key, ()), DOMAIN_IDS.get(key, key).lower()))


def database(path: Path) -> sqlite3.Connection:
    ordinary(path)
    if any(path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-journal")):
        raise ToolError("snapshot_not_closed")
    db = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0.5)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA query_only=ON")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 8 * 1024**2)
        return db
    except Exception:
        db.close()
        raise


def qch_layout(db: sqlite3.Connection) -> str:
    cols = {r[1].lower() for r in db.execute("PRAGMA table_info(FileNameTable)")}
    title = "f.Title" if "title" in cols else "f.Name"
    row = db.execute(f"""SELECT f.Name, {title}, length(d.Data)
        FROM FileNameTable f JOIN FileDataTable d ON d.Id=f.FileId
        WHERE f.Name LIKE '%.htm%' AND length(d.Data)>0 LIMIT 1""").fetchone()
    if not row:
        raise ToolError("empty_qch")
    return title


def unpack_page(blob: bytes) -> bytes:
    """Qt qCompress stores a big-endian length before the zlib stream."""
    if len(blob) > MAX_PAGE:
        raise ToolError("bad_qch_page")
    if blob.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<"):
        data = blob
    else:
        for offset in (4, 0):
            try:
                decoder = zlib.decompressobj()
                data = decoder.decompress(blob[offset:], MAX_PAGE + 1)
                if (
                    decoder.eof
                    and len(data) <= MAX_PAGE
                    and (not offset or int.from_bytes(blob[:4], "big") == len(data))
                ):
                    break
            except zlib.error:
                continue
        else:
            raise ToolError("bad_qch_page")
    return data


def plain_page(data: bytes) -> str:
    text = data.decode("utf-8", errors="replace")
    text = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1\s*>", " ", text)
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", text)).split())


DECLARATION = re.compile(r'<tr class="memitem:([\w.-]+)">(.*?)</tr>', re.DOTALL)
MEMBER = re.compile(r'class="memItemRight"[^>]*>\s*(?:<a [^>]*href="([^"]+)">([^<]+)</a>|<b>([^<]+)</b>)')
ANCHOR = re.compile(r"""(?i)\b(?:name|id)\s*=\s*['"]?([\w.-]+)""")
DEPRECATION = re.compile(r'<dt>[^<]*<a [^>]*class="anchor"[^>]*></a>[^<]*<a [^>]*href="([\w.-]+#[\w.-]+)"')


def deprecated_members(src: sqlite3.Connection) -> set[str]:
    """Resolve Doxygen's deprecation list within each guide, without following links."""
    found = set()
    pages = src.execute(
        """SELECT f.Name, d.Data FROM FileNameTable f JOIN FileDataTable d ON d.Id=f.FileId
           WHERE f.Name LIKE '%/deprecated.htm' AND length(d.Data)<=? LIMIT 64""",
        (MAX_PAGE,),
    )
    for name, blob in pages:
        try:
            page = unpack_page(blob).decode("utf-8", "replace")
        except ToolError:
            continue
        prefix = name.removesuffix("deprecated.htm")
        found.update(prefix + link for link in DEPRECATION.findall(page))
    return found


def page_symbols(name: str, data: bytes, doc_id: int, deprecated: set[str]):
    """Index identifiers omitted from visible text, never copy declaration bodies."""
    filename = PurePosixPath(name).name
    if not filename.lower().endswith((".htm", ".html")):
        return
    if "relnotes" in filename:
        for anchor in ANCHOR.findall(data.decode("utf-8", "replace")):
            if re.fullmatch(r"\d+_\d+", anchor):
                yield anchor, doc_id, anchor, None
    elif filename.startswith(("class", "struct", "group__SPCK")) and "-members." not in filename:
        markup = data.decode("utf-8", "replace")
        anchors = set(ANCHOR.findall(markup))
        for key, row in DECLARATION.findall(markup):
            member = MEMBER.search(row)
            if member and (not member[1] or member[1] == filename + "#" + key):
                yield (
                    (member[2] or member[3]).strip(),
                    doc_id,
                    key if key in anchors else "",
                    ("__DEPRECATED." in filename or bool(member[1] and f"{name}#{key}" in deprecated)),
                )


@lru_cache(maxsize=3)
def memory_index(path: Path, mtime: int, size: int, version: str) -> tuple[sqlite3.Connection, int]:
    """Build once per snapshot. The stdio session is single threaded."""
    index = sqlite3.connect(":memory:")
    try:
        index.execute("PRAGMA temp_store=MEMORY")
        index.execute(
            "CREATE VIRTUAL TABLE docs USING fts5(version UNINDEXED, path, title, body, sha256 UNINDEXED)"
        )
        index.execute(
            "CREATE TABLE symbols(name TEXT COLLATE NOCASE, doc_id INTEGER, anchor TEXT, deprecated INTEGER)"
        )
        index.execute("CREATE INDEX by_name ON symbols(name)")
        total = skipped = 0
        with closing(database(path)) as src:
            title = qch_layout(src)
            deprecated = deprecated_members(src)
            pages = src.execute(
                f"""SELECT f.Name, {title},
                CASE WHEN length(d.Data)<=? THEN d.Data END
                FROM FileNameTable f JOIN FileDataTable d ON d.Id=f.FileId
                WHERE f.Name LIKE '%.htm%' ORDER BY f.FileId LIMIT 30001""",
                (MAX_PAGE,),
            )
            for number, (name, label, blob) in enumerate(pages, 1):
                if number > 30000:
                    raise ToolError("qch_page_limit")
                try:
                    data = unpack_page(blob or b"")
                    body = plain_page(data)
                except ToolError:
                    skipped += 1
                    continue
                total += len(body)
                if total > 160_000_000:
                    raise ToolError("qch_size_limit")
                row = index.execute(
                    "INSERT INTO docs VALUES(?,?,?,?,?)",
                    (version, name, label or name, body, hashlib.sha256(data).hexdigest()),
                )
                symbols = dict.fromkeys(page_symbols(name, data, row.lastrowid, deprecated))
                index.executemany("INSERT INTO symbols VALUES(?,?,?,?)", symbols)
        if not total:
            raise ToolError("no_readable_pages")
        index.commit()
        index.execute("PRAGMA query_only=ON")
        return index, skipped
    except Exception:
        index.close()
        raise


@dataclass(frozen=True)
class Layout:
    table: str
    title: str
    path: str
    body: str
    version: str
    domain: str
    code: str
    namespace: str
    digest: str
    external: bool = False

    @property
    def source(self) -> str:
        if self.external:
            return "docs_fts JOIN docs d ON d.id=docs_fts.rowid"
        return self.table


def layout(db: sqlite3.Connection, legacy: bool = False) -> Layout:
    tables = {
        row[0]
        for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND lower(sql) LIKE '%using fts5%'"
        )
    }
    # Identifiers are selected exclusively from fixed lists, never from a request.
    for table in ("docs_fts", "pages_fts", "doc_fts", "documents_fts", "simpack_doc_fts", "docs", "fts"):
        if table not in tables:
            continue
        cols = {row[1].lower() for row in db.execute(f"PRAGMA table_info({table})")}
        if table == "docs_fts" and {"title", "path", "body"} <= cols and "version" not in cols:
            metadata = {row[1].lower() for row in db.execute("PRAGMA table_info(docs)")}
            if {"id", "path", "version", "title", "code", "domain"} <= metadata:
                return Layout(
                    table,
                    "d.title",
                    "d.path",
                    "body",
                    "d.version",
                    "d.domain",
                    "d.code",
                    "d.namespace" if "namespace" in metadata else "''",
                    "d.sha256" if "sha256" in metadata else "''",
                    external=True,
                )

        def field(*names: str, columns=cols) -> str:
            return next((name for name in names if name in columns), "''")

        info = Layout(
            table,
            field("title", "page_title"),
            field("path", "name", "rel_path", "url", "page_path"),
            field("body", "text", "content", "plain_text", "body_text"),
            field("version", "release", "simpack_version"),
            field("domain", "module", "category"),
            field("element_code", "code", "codes", "element_codes"),
            field("namespace"),
            field("sha256", "source_hash"),
        )
        if "''" in (info.title, info.path, info.body):
            continue
        if (legacy and info.namespace != "''") or info.version != "''":
            return info
    raise ToolError("unsupported_fts_schema")


def scope(info: Layout, version: str) -> tuple[str, list]:
    clauses, args = [], []
    if info.version != "''":
        clauses.append(f"{info.version}=?")
        args.append(version)
    if info.namespace != "''":
        clauses.append(f"{info.namespace}='vendor'")
    return " AND ".join(clauses), args


def has_version(db: sqlite3.Connection, info: Layout, version: str) -> bool:
    where, args = scope(info, version)
    return bool(db.execute(f"SELECT 1 FROM {info.source} WHERE {where} LIMIT 1", args).fetchone())


def query_index(
    db: sqlite3.Connection,
    info: Layout,
    version: str,
    query: str,
    domain: str | None,
    limit: int,
    elements: bool,
    include_results: bool = False,
) -> list[dict]:
    terms = tokens(query)
    code = element_code(query) if ELEMENT.fullmatch(query) else None
    if include_results and RESULT_ELEMENT.fullmatch(query):
        code = element_code(query, include_results=True)
    where, args = scope(info, version)
    source = info.source
    if info.external and domain and (domain_id := DOMAIN_IDS.get(domain_key(domain))):
        where += " AND d.id IN (SELECT doc_id FROM domains WHERE domain=?)"
        args.append(domain_id)
        domain = None
    if elements or code:
        # The numeric part alone is ambiguous across forces, joints and constraints.
        excerpt = "''"
        order = "rowid"
        if info.external:
            source, order = "docs d", "d.id"
            if code:
                where += " AND d.code=?"
                args.append(code)
    else:
        where += f" AND {info.table} MATCH ?"
        args.append(" AND ".join(f'"{word}"*' for word in terms))
        col = next(r[0] for r in db.execute(f"PRAGMA table_info({info.table})") if r[1].lower() == info.body)
        excerpt = f"snippet({info.table},{col},'','',' … ',18)"
        order = f"{info.table}.rank, {info.table}.rowid"
    sql = f"""SELECT {info.title}, {info.path}, {info.domain}, {info.code}, {excerpt}, {info.digest}
              FROM {source} WHERE {where} ORDER BY {order} LIMIT 30000"""
    hits = []
    for title, path, group, ident, snippet, digest in db.execute(sql, args):
        title, path = str(title or "")[:180], page_ref(str(path or ""))
        group = str(group or "")[:80]
        found = (
            element_code(path, include_results=include_results)
            or element_code(str(ident), include_results=include_results)
            or element_code(title, include_results=include_results)
        )
        family = {"FE": "force", "JT": "joint", "CT": "constraint", "RE": "result"}.get((found or "")[:2], "")
        meta = f"{group} {title} {path} {found or ''} {family}".casefold()
        if code and code != found:
            continue
        if elements and (not found or (not code and not all(t in meta for t in terms))):
            continue
        if not domain_match(domain, meta):
            continue
        hits.append(
            {
                "title": title,
                "path": path,
                "domain": group or None,
                "code": found,
                "source_sha256": digest if re.fullmatch("[0-9a-fA-F]{64}", str(digest)) else None,
                "snippet": " ".join(str(snippet or "").split())[:200],
            }
        )
        if not (code or elements) and len(hits) >= limit:
            break
    if code or elements:
        hits.sort(key=lambda h: (not bool(re.match(r"^\d+\s*:", h["title"])), h["path"]))
    return hits[:limit]


class Catalog:
    def __init__(self, profile: Profile):
        self.profile = profile
        self.outlines: dict[str, Outline] = {}

    def fts_source(self, version: str) -> tuple[Path | None, bool]:
        if self.profile.mode == "local" and version == VERSIONS[0] and self.profile.legacy_fts:
            return self.profile.legacy_fts, True
        return self.profile.fts, False

    def search(
        self,
        query: str,
        version: str = "2027",
        domain: str | None = None,
        limit: int = 10,
        *,
        elements: bool = False,
        include_results: bool = False,
    ) -> dict:
        query = query.strip()
        tokens(query)
        if elements and query.isdecimal():
            raise ToolError("specify_element_family")
        path, legacy = self.fts_source(version)
        result = {"version": version, "evidence": "OFFICIAL_DOC", "warnings": []}
        if path:
            try:
                with closing(database(path)) as db:
                    info = layout(db, legacy)
                    if has_version(db, info, version):
                        hits = query_index(db, info, version, query, domain, limit, elements, include_results)
                        return dict(result, backend="legacy_fts" if legacy else "fts", results=hits)
                result["warnings"].append("version_not_indexed")
            except DB_ERRORS:
                result["warnings"].append("fts_unavailable")
        qch = self.profile.help_path(version)
        if qch:
            try:
                stat = ordinary(qch)
                db, skipped = memory_index(qch, stat.st_mtime_ns, stat.st_size, version)
                if skipped:
                    result["warnings"].append(f"skipped_pages={skipped}")
                hits = query_index(db, layout(db), version, query, domain, limit, elements, include_results)
                return dict(result, backend="qch", results=hits)
            except DB_ERRORS:
                raise ToolError("qch_unavailable") from None
        raise ToolError("no_help_for_version")

    def lookup(self, code_or_name: str, version: str = "2027") -> dict:
        return self.search(code_or_name, version, elements=True)

    def health(self) -> dict:
        profile = self.profile
        versions = {}
        for version in VERSIONS:
            install = profile.installations.get(version)
            qch = profile.help_path(version)
            fts, legacy = self.fts_source(version)
            item = {
                "installation": "unconfigured"
                if not install
                else ("present" if available(install, directory=True) else "unavailable"),
                "qch": "unconfigured",
                "fts": "unconfigured",
            }
            if fts:
                try:
                    with closing(database(fts)) as db:
                        current = has_version(db, layout(db, legacy), version)
                        item["fts"] = "ready" if current else "version_missing"
                except DB_ERRORS:
                    item["fts"] = "unavailable"
            if qch:
                try:
                    with closing(database(qch)) as db:
                        qch_layout(db)
                        item["qch"] = "ready"
                except DB_ERRORS:
                    item["qch"] = "unavailable"
            versions[version] = item
        return {
            "mode": profile.mode,
            "read_only": True,
            "versions": versions,
            "cache": "unconfigured"
            if profile.mode != "local" or not profile.cache_root
            else ("present" if available(profile.cache_root, directory=True) else "unavailable"),
            "model_roots": sum(available(p, directory=True) for p in profile.allowed_roots)
            if profile.mode == "local"
            else 0,
            "tutorial_roots": sum(available(p, directory=True) for p in profile.tutorial_roots)
            if profile.mode == "local"
            else 0,
        }
