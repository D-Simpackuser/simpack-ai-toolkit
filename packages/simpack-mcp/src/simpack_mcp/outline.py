"""Return bounded page structure. No HTTP, filesystem resolution, or body-text fallback."""

from __future__ import annotations

import hashlib
import html
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import PurePosixPath
from xml.etree import ElementTree

from .catalog import (
    DB_ERRORS,
    MAX_PAGE,
    Catalog,
    database,
    element_code,
    has_version,
    layout,
    qch_layout,
    scope,
    unpack_page,
)
from .config import VERSIONS, ToolError

MAX_HEADINGS = 64
MAX_ANCHORS = 128
MAX_CACHED_OUTLINES = 4
ANCHOR = re.compile(r"[\w.:-]{1,180}")
LABEL_LIMIT = 110


def page_key(value: str) -> tuple[str, str]:
    """The argument is a case-sensitive help key, never an OS path or SQL pattern."""
    name, sep, fragment = value.partition("#")
    name = name.removeprefix("vendor/")
    if (
        not re.fullmatch(r"[\w ()+.,/-]{1,256}\.(?:html?|pdf)", name, re.IGNORECASE)
        or any(not part or part in (".", "..") or part != part.strip() for part in name.split("/"))
        or (sep and not ANCHOR.fullmatch(fragment))
    ):
        raise ToolError("invalid_doc_path")
    return name, fragment


def label(value: str) -> str:
    return " ".join(str(value or "").split())[:LABEL_LIMIT]


def crumbs(value: str) -> list[str]:
    return [label(c) for c in (value or "").split(" > ")[:16] if c.strip()]


@dataclass
class Outline:
    title: str = ""
    breadcrumb: list[str] = field(default_factory=list)
    headings: list[dict] = field(default_factory=list)
    anchors: dict[str, None] = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)
    truncated: bool = False

    def anchor(self, key: str) -> str | None:
        if key and ANCHOR.fullmatch(key):
            self.anchors[key] = None
            return key
        return None

    def heading(self, level: int, title: str, anchor: str | None):
        if not label(title):
            return
        if len(self.headings) >= MAX_HEADINGS:
            self.truncated = True
            return
        self.headings.append({"level": level, "title": label(title), "anchor": anchor})


class PageStructure(HTMLParser):
    """Collect only heading labels, navigation labels, safe IDs and two short meta fields."""

    SKIP = frozenset({"style", "script", "pre", "template", "textarea", "noscript"})

    def __init__(self, outline: Outline):
        super().__init__()
        self.page = outline
        self.skip = []
        self.capture = ""
        self.parts = ""
        self.pending = None
        self.current = None
        self.nav = ""
        self.nav_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip.append(tag)
        if self.skip:
            return
        values = {k: v or "" for k, v in attrs}
        key = self.page.anchor(values.get("id"))
        if tag == "a":
            named = self.page.anchor(values.get("name"))
            key = key or named
        if tag == "meta":
            name, content = values.get("name", "").lower(), values.get("content", "")
            if name in ("dc.language", "language") and re.fullmatch(r"[a-zA-Z-]{2,16}", content):
                self.page.metadata["language"] = content
            if name == "dc.date.modified" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", content):
                self.page.metadata["modified"] = content
        nav_hint = " ".join(values.get(k, "") for k in ("class", "id", "aria-label")).lower()
        if self.nav and tag == self.nav:
            self.nav_depth += 1
        elif not self.nav and ("breadcrumb" in nav_hint or "navpath" in nav_hint):
            self.nav, self.nav_depth = tag, 1
        if re.fullmatch("h[1-6]", tag) or tag == "title" or (self.nav and tag in ("a", "li")):
            self.capture, self.parts = tag, ""
            self.current = key or self.pending
            self.pending = None
        elif key and self.capture and not self.current:
            self.current = key
        elif not self.capture:
            self.pending = key if tag in ("section", "div", "a", "article") else None

    def handle_data(self, data):
        if self.skip:
            return
        if self.capture:
            self.parts += data[: max(0, 2 * LABEL_LIMIT - len(self.parts))]
        elif data.strip():
            self.pending = None

    def handle_endtag(self, tag):
        if self.skip:
            if self.skip[-1] == tag:
                self.skip.pop()
            return
        if self.capture == tag:
            title = label(self.parts)
            if tag.startswith("h"):
                self.page.heading(int(tag[1]), title, self.current)
            elif tag == "title":
                self.page.title = title or self.page.title
            elif title and len(self.page.breadcrumb) < 16:
                self.page.breadcrumb.append(title)
            self.capture, self.parts = "", ""
        if tag == self.nav:
            self.nav_depth -= 1
            if not self.nav_depth:
                self.nav = ""


def parse_structure(catalog: Catalog, data: bytes, digest: str, title: str) -> Outline:
    """Reuse only parsed HTML structure. Never cache page bytes or index-specific metadata here."""
    cached = catalog.outlines.pop(digest, None)
    if cached is None:
        cached = Outline()
        parser = PageStructure(cached)
        parser.feed(data.decode("utf-8-sig", "replace"))
        parser.close()
        if len(catalog.outlines) >= MAX_CACHED_OUTLINES:
            del catalog.outlines[next(iter(catalog.outlines))]
    catalog.outlines[digest] = cached
    # Callers can change a response and a different snapshot may have its own breadcrumb.
    return Outline(
        title=cached.title or title,
        breadcrumb=cached.breadcrumb.copy(),
        headings=[item.copy() for item in cached.headings],
        anchors=cached.anchors.copy(),
        metadata=cached.metadata.copy(),
        truncated=cached.truncated,
    )


def qch_blob(db: sqlite3.Connection, name: str, title: str = "f.Name") -> tuple[str, bytes] | None:
    rows = db.execute(
        f"""SELECT {title}, CASE WHEN length(d.Data)<=? THEN d.Data END
            FROM FileNameTable f JOIN FileDataTable d ON d.Id=f.FileId
            WHERE f.Name=? COLLATE BINARY LIMIT 2""",
        (MAX_PAGE, name),
    ).fetchall()
    if not rows:
        return None
    if len(rows) != 1 or not rows[0][1]:
        raise ToolError("unreadable_doc_page")
    return label(rows[0][0]), unpack_page(rows[0][1])


def xml_breadcrumb(db: sqlite3.Connection, name: str) -> list[str]:
    """Follow only the built-in root and the matching guide's structure.xml, inside this QCH."""
    parts = name.split("/")
    if len(parts) < 3 or parts[0] != "English":
        return []
    module, rest = parts[1], "/".join(parts[1:])

    def walk(xml_name: str, target: str, parents: list[str]) -> list[str]:
        blob = qch_blob(db, xml_name)
        if not blob or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", blob[1], re.IGNORECASE):
            return []
        root = ElementTree.fromstring(blob[1].decode("utf-8-sig"))
        stack = [(root, parents)]
        while stack:
            node, trail = stack.pop()
            if len(trail) >= 16:
                continue
            for child in node:
                title = label(html.unescape(child.get("name") or child.get("title") or ""))
                path = trail + [title] if title else trail
                if child.get("href", "") == target:
                    return path
                if xml_name == entry and child.get("childtoc") == module + "/structure.xml":
                    sub = walk("English/" + module + "/structure.xml", target.split("/", 1)[1], path)
                    if sub:
                        return sub
                stack.append((child, path))
        return []

    entry = "English/DSSIMULIA_Simpack_TOC.xml"
    try:
        return walk(entry, rest, [])
    except (*DB_ERRORS, ElementTree.ParseError):
        return []


def columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {r[1].lower() for r in db.execute("SELECT * FROM pragma_table_info(?)", (table,))}


def indexed_outline(db, info, version: str, name: str, fragment: str, warnings: list) -> Outline | None:
    where, args = scope(info, version)
    table = "docs d" if info.external else info.table
    extra = columns(db, "docs" if info.external else info.table)
    prefix = "d." if info.external else ""
    trail = prefix + "breadcrumb" if "breadcrumb" in extra else "''"
    key = "d.id" if info.external else "rowid"
    rows = db.execute(
        f"""SELECT {key}, {info.title}, {info.path}, {info.code}, {info.domain}, {info.digest}, {trail}
            FROM {table} WHERE {where} AND {info.path} COLLATE BINARY IN (?,?) LIMIT 2""",
        [*args, name, "vendor/" + name],
    ).fetchall()
    if not rows:
        return None
    if len(rows) != 1:
        raise ToolError("ambiguous_doc_path")
    doc_id, title, stored, code, domain, digest, breadcrumb = rows[0]
    page = Outline(label(title), crumbs(breadcrumb))
    if re.fullmatch(r"[\da-fA-F]{64}", str(digest)):
        page.metadata["source_sha256"] = digest.lower()
    page.metadata.update(
        code=element_code(name, include_results=True) or element_code(str(code), include_results=True),
        domain=label(domain) or None,
    )
    if not info.external:
        return page
    if {"version", "path", "breadcrumb", "anchor", "valid", "depth"} <= columns(db, "toc"):
        for depth, anchor, trail, valid in db.execute(
            """SELECT depth,anchor,breadcrumb,valid FROM toc WHERE version=? AND path=?
               ORDER BY rowid LIMIT 2049""",
            (version, stored),
        ):
            if not valid:
                if "unverified_toc_entries" not in warnings:
                    warnings.append("unverified_toc_entries")
                continue
            if not anchor:
                page.breadcrumb = page.breadcrumb or crumbs(trail)
            elif anchor not in page.anchors and page.anchor(anchor) and (path := crumbs(trail)):
                page.heading(max(1, min(6, int(depth) - len(page.breadcrumb) + 1)), path[-1], anchor)
    if {"doc_id", "anchor"} <= columns(db, "symbols"):
        for (anchor,) in db.execute(
            "SELECT anchor FROM symbols WHERE doc_id=? ORDER BY anchor=? DESC,rowid LIMIT 2049",
            (doc_id, fragment),
        ):
            page.anchor(anchor)
    return page


def get_doc_outline(catalog: Catalog, path: str, version: str = "2027") -> dict:
    name, fragment = page_key(path)
    if version not in VERSIONS:
        raise ToolError("invalid_version")
    index, legacy = catalog.fts_source(version)
    warnings, sources = [], []
    page = None
    searched = False
    if index:
        try:
            with closing(database(index)) as db:
                info = layout(db, legacy)
                if has_version(db, info, version):
                    page = indexed_outline(db, info, version, name, fragment, warnings)
                    searched = True
                    if page:
                        sources.append("legacy_fts" if legacy else "fts")
                else:
                    warnings.append("version_not_indexed")
        except ToolError as exc:
            if str(exc) == "ambiguous_doc_path":
                raise
            warnings.append("fts_unavailable")
        except DB_ERRORS:
            warnings.append("fts_unavailable")

    qch = catalog.profile.help_path(version)
    pdf = name.lower().endswith(".pdf")
    if pdf and qch and not page:
        # A PDF name is a valid help result. Never open or decompress its payload.
        try:
            with closing(database(qch)) as db:
                title = qch_layout(db)
                names = db.execute(
                    f"SELECT {title} FROM FileNameTable f WHERE f.Name=? COLLATE BINARY LIMIT 2", (name,)
                ).fetchall()
                searched = True
                if len(names) == 1:
                    page = Outline(label(names[0][0]), xml_breadcrumb(db, name))
                    sources.append("qch")
        except DB_ERRORS:
            warnings.append("qch_unavailable")
    if qch and not pdf:
        try:
            with closing(database(qch)) as db:
                blob = qch_blob(db, name, qch_layout(db))
                searched = True
                if blob:
                    title, data = blob
                    digest = hashlib.sha256(data).hexdigest()
                    parsed = parse_structure(catalog, data, digest, title)
                    if page and page.metadata.get("source_sha256") == digest:
                        parsed.breadcrumb = page.breadcrumb or parsed.breadcrumb
                        parsed.metadata.update(page.metadata)
                    elif page:
                        warnings.append("index_identity_unverified")
                        sources.clear()
                    parsed.breadcrumb = parsed.breadcrumb or xml_breadcrumb(db, name)
                    parsed.metadata["source_sha256"] = digest
                    page = parsed
                    sources.append("qch")
                elif page:
                    warnings.append("qch_page_missing")
        except (*DB_ERRORS, AssertionError):
            warnings.append("qch_unavailable")
    if not page:
        raise ToolError("doc_page_not_found" if searched else "no_help_for_version")
    if pdf or "qch" not in sources:
        warnings.append("indexed_structure_only" if page.anchors or page.headings else "metadata_only")
    keys = list(page.anchors)
    shown = keys[:MAX_ANCHORS]
    if fragment in page.anchors and fragment not in shown:
        shown[-1:] = [fragment]
    if not fragment:
        status = None
    elif fragment in page.anchors:
        status = "found"
    else:
        status = "not_found" if "qch" in sources and not pdf else "unverified"
    file = PurePosixPath(name)
    metadata = {
        "module": file.parent.name or None,
        "format": file.suffix[1:].lower(),
        "breadcrumb_source": "navigation" if page.breadcrumb else "unavailable",
        "code": element_code(name, include_results=True),
        "domain": None,
        "source_sha256": None,
        **page.metadata,
    }
    return {
        "evidence": "OFFICIAL_DOC",
        "version": version,
        "path": name,
        "title": page.title,
        "backend": sources[-1],
        "sources": sources,
        "breadcrumb": page.breadcrumb,
        "headings": page.headings,
        "anchors": shown,
        "anchor_status": status,
        "metadata": metadata,
        "truncated": page.truncated or len(keys) > len(shown),
        "warnings": warnings,
    }
