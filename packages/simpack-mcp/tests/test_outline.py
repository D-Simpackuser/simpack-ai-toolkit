"""Only bounded labels/anchors may leave an official page."""

import hashlib
import sqlite3
import zlib
from contextlib import closing

import pytest
from simpack_mcp.catalog import Catalog
from simpack_mcp.config import ToolError
from simpack_mcp.outline import MAX_ANCHORS, MAX_HEADINGS, get_doc_outline

PAGE = "English/Demo/overview.htm"
MARKUP = b"""
<html><head>
<title>Example &amp; overview</title>
<meta name="DC.Language" content="en"><meta name="DC.Date.Modified" content="2025-06-01">
<meta name="description" content="excluded-description">
</head><body>
<nav aria-label="Breadcrumb"><a>Demo</a><a>Topic</a></nav>
<h1 id="first">Introduction</h1><p>excluded-paragraph</p>
<div class="section" id="second"><h2>Nested <i>heading</i></h2></div>
<a name="third"></a><h3>Next</h3>
<script><h4 id="forbidden">excluded-script</h4></script>
<style>excluded-style</style><pre><h2>excluded-pre</h2></pre>
<a href="remote">excluded-link</a><div id="last"></div>
</body></html>
"""


def add_page(profile, markup=MARKUP, name=PAGE):
    with closing(sqlite3.connect(profile.help_path("2027"))) as db:
        data = len(markup).to_bytes(4, "big") + zlib.compress(markup)
        db.execute("UPDATE FileNameTable SET Name=? WHERE FileId=1", (name,))
        db.execute("UPDATE FileDataTable SET Data=? WHERE Id=1", (data,))
        db.commit()


def test_cache_reuses_only_unchanged_structure_and_rechecks_access(profile, monkeypatch):
    from simpack_mcp import outline

    calls = []
    original = outline.PageStructure.feed

    def feed(parser, data):
        calls.append(len(data))
        return original(parser, data)

    monkeypatch.setattr(outline.PageStructure, "feed", feed)
    catalog = Catalog(profile)
    add_page(profile)
    first = get_doc_outline(catalog, PAGE + "#first")
    first["headings"][0]["title"] = "modified"
    first["breadcrumb"].clear()
    other = get_doc_outline(catalog, PAGE + "#third")
    assert len(calls) == 1 and other["anchor_status"] == "found"
    assert other["headings"][0]["title"] == "Introduction" and other["breadcrumb"]
    for i in range(5):
        add_page(profile, f'<h1 id="new{i}">Changed</h1>'.encode())
        assert get_doc_outline(catalog, PAGE + "#first")["anchor_status"] == "not_found"
    assert len(calls) == 6 and len(catalog.outlines) == outline.MAX_CACHED_OUTLINES
    profile.installations.clear()
    with pytest.raises(ToolError, match="doc_page_not_found"):
        get_doc_outline(catalog, PAGE)


def test_heading_anchors_and_metadata_without_body(profile):
    add_page(profile)
    result = get_doc_outline(Catalog(profile), PAGE + "#third")
    assert result["anchor_status"] == "found"
    assert result["breadcrumb"] == ["Demo", "Topic"]
    assert result["anchors"] == ["first", "second", "third", "last"]
    assert result["headings"] == [
        {"level": 1, "title": "Introduction", "anchor": "first"},
        {"level": 2, "title": "Nested heading", "anchor": "second"},
        {"level": 3, "title": "Next", "anchor": "third"},
    ]
    assert result["title"] == "Example & overview"
    meta = result["metadata"]
    assert meta["source_sha256"] == hashlib.sha256(MARKUP).hexdigest()
    assert (meta["language"], meta["modified"], meta["module"]) == ("en", "2025-06-01", "Demo")
    assert "excluded" not in str(result) and "forbidden" not in str(result)
    assert not ({"body", "html", "text", "snippet", "description"} & set(result))
    assert get_doc_outline(Catalog(profile), PAGE + "#missing")["anchor_status"] == "not_found"


def test_qch_navigation_follows_only_internal_xml(profile):
    add_page(profile, b"<h1>Exercise</h1>")
    root = b'<Root><ITEM name="Base"><ITEM name="Demo" childtoc="Demo/structure.xml"/></ITEM></Root>'
    child = b'<Root><ITEM title="Example" href="overview.htm"/></Root>'
    with closing(sqlite3.connect(profile.help_path("2027"))) as db:
        for key, name, xml in [
            (50, "English/DSSIMULIA_Simpack_TOC.xml", root),
            (51, "English/Demo/structure.xml", child),
        ]:
            db.execute("INSERT INTO FileNameTable VALUES(?,?,?)", (name, "XML", key))
            db.execute("INSERT INTO FileDataTable VALUES(?,?)", (key, xml))
        db.commit()
    assert get_doc_outline(Catalog(profile), PAGE)["breadcrumb"] == ["Base", "Demo", "Example"]
    with closing(sqlite3.connect(profile.help_path("2027"))) as db:
        db.execute("UPDATE FileDataTable SET Data=? WHERE Id=51", (b"<!DOCTYPE x><Root></Root>",))
        db.commit()
    assert get_doc_outline(Catalog(profile), PAGE)["breadcrumb"] == []


def test_limits_and_explicit_deep_fragment(profile):
    markup = "".join(f'<h2 id="p{i}">Label {i}</h2>' for i in range(300)).encode()
    add_page(profile, markup)
    result = get_doc_outline(Catalog(profile), PAGE + "#p298")
    assert len(result["anchors"]) == MAX_ANCHORS
    assert len(result["headings"]) == MAX_HEADINGS
    assert result["truncated"] and "p298" in result["anchors"]
    assert result["anchor_status"] == "found"


def test_t002_toc_and_symbols_only_without_qch(profile):
    profile.installations = {}
    with closing(sqlite3.connect(profile.fts)) as db:
        db.executescript("""
          ALTER TABLE docs ADD COLUMN breadcrumb TEXT;
          UPDATE docs SET breadcrumb='Root > Solver' WHERE id=6;
          CREATE TABLE toc(version TEXT,path TEXT,depth INTEGER,breadcrumb TEXT,anchor TEXT,valid INTEGER);
          INSERT INTO toc VALUES ('2027','solver.htm',3,'Root > Solver > Step','step',1),
                                 ('2026.5','solver.htm',3,'Wrong','other',1),
                                 ('2027','solver.htm',3,'Missing','gone',0);
          CREATE TABLE symbols(doc_id INTEGER,anchor TEXT);
          INSERT INTO symbols VALUES (6,'member'),(20,'other-member');
        """)
    result = get_doc_outline(Catalog(profile), "solver.htm#gone")
    assert result["sources"] == ["fts"]
    assert result["breadcrumb"] == ["Root", "Solver"]
    assert result["headings"] == [{"level": 2, "title": "Step", "anchor": "step"}]
    assert result["anchors"] == ["step", "member"]
    assert result["anchor_status"] == "unverified"
    assert "Integration step" not in str(result)
    assert "indexed_structure_only" in result["warnings"]
    assert "unverified_toc_entries" in result["warnings"]


def test_digest_mismatch_never_blends_snapshots(profile):
    add_page(profile)
    with closing(sqlite3.connect(profile.fts)) as db:
        db.executescript("""
            ALTER TABLE docs ADD COLUMN sha256 TEXT;
            ALTER TABLE docs ADD COLUMN breadcrumb TEXT;
            UPDATE docs SET sha256='different',breadcrumb='Old > Title',path='English/Demo/overview.htm' WHERE id=6;
        """)
    result = get_doc_outline(Catalog(profile), PAGE)
    assert result["sources"] == ["qch"] and "index_identity_unverified" in result["warnings"]
    assert "Old" not in str(result)
    with closing(sqlite3.connect(profile.fts)) as db:
        db.execute("UPDATE docs SET sha256=? WHERE id=6", (hashlib.sha256(MARKUP).hexdigest(),))
        db.commit()
    merged = get_doc_outline(Catalog(profile), PAGE)
    assert merged["sources"] == ["fts", "qch"] and merged["breadcrumb"] == ["Old", "Title"]


def test_ambiguous_qch_does_not_select_arbitrary_body(profile):
    add_page(profile, name="solver.htm")
    result = get_doc_outline(Catalog(profile), "solver.htm")
    assert result["sources"] == ["fts"] and "qch_unavailable" in result["warnings"]
    assert "excluded" not in str(result)


def test_legacy_vendor_only_and_flat_metadata(profile, tmp_path):
    profile.legacy_fts = tmp_path / "legacy.sqlite"
    with closing(sqlite3.connect(profile.legacy_fts)) as db:
        db.executescript("""
            CREATE VIRTUAL TABLE docs USING fts5(namespace,path,title,body);
            INSERT INTO docs VALUES ('personal','vendor/a.htm','private','private');
            INSERT INTO docs VALUES ('vendor','vendor/a.htm','First','omitted');
            INSERT INTO docs VALUES ('personal','b.htm','private','private');
        """)
    result = get_doc_outline(Catalog(profile), "vendor/a.htm#anchor", "2021x.6")
    assert result["path"] == "a.htm" and result["title"] == "First"
    assert not result["headings"] and "metadata_only" in result["warnings"]
    assert "private" not in str(result) and "omitted" not in str(result)
    with pytest.raises(ToolError, match="doc_page_not_found"):
        get_doc_outline(Catalog(profile), "b.htm", "2021x.6")


@pytest.mark.parametrize(
    "key",
    [
        "../x.htm",
        "a/../x.htm",
        "/x.htm",
        r"..\a.htm",
        "a.htm#..#x",
        "//host/s.htm",
        "file:demo.htm",
        "%2e%2e/x.htm",
        "x.html?mode=body",
        "x.json",
        "x.htm:stream",
        "x.htm#",
        "./x.htm",
        "a//x.htm",
    ],
)
def test_reject_non_keys_before_db_access(profile, monkeypatch, key):
    def forbidden(*args, **kwargs):
        pytest.fail("unvalidated page key reached storage")

    monkeypatch.setattr("simpack_mcp.outline.database", forbidden)
    with pytest.raises(ToolError, match="invalid_doc_path"):
        get_doc_outline(Catalog(profile), key)


def test_exact_case_and_no_cross_version_page(profile):
    catalog = Catalog(profile)
    for page, version in [("Solver.htm", "2027"), ("solver.htm", "2026.5"), ("old.htm", "2027")]:
        with pytest.raises(ToolError, match="doc_page_not_found"):
            get_doc_outline(catalog, page, version)
    with pytest.raises(ToolError, match="no_help_for_version"):
        get_doc_outline(catalog, "solver.htm", "2021x.6")


def test_qch_pdf_title_only_no_binary_read(profile):
    profile.fts = None
    with closing(sqlite3.connect(profile.help_path("2027"))) as db:
        db.execute("INSERT INTO FileNameTable VALUES('article.pdf','Sample PDF',55)")
        db.execute("INSERT INTO FileDataTable VALUES(55,?)", (b"bad-pdf-payload",))
        db.commit()
    result = get_doc_outline(Catalog(profile), "article.pdf#demo")
    assert result["title"] == "Sample PDF" and result["metadata"]["format"] == "pdf"
    assert result["anchor_status"] == "unverified" and result["warnings"] == ["metadata_only"]
    assert not result["headings"] and "payload" not in str(result)
