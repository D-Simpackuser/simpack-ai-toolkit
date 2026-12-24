import hashlib
import sqlite3
import zlib
from contextlib import closing

import pytest
from simpack_mcp.catalog import MAX_PAGE, Catalog, database, memory_index, plain_page, unpack_page
from simpack_mcp.config import Profile, ToolError


@pytest.mark.parametrize("backend", ["fts", "qch"])
def test_search_and_lookup(profile, backend):
    if backend == "qch":
        profile.fts = profile.fts.with_name("absent.sqlite")
    catalog = Catalog(profile)
    response = catalog.search("integration", domain="D07")
    assert response["backend"] == backend
    assert [r["path"] for r in response["results"]] == ["solver.htm"]
    assert len(response["results"][0]["snippet"]) <= 200
    assert len(catalog.search("integration", limit=1)["results"]) == 1
    assert catalog.search("FE_113", domain="Force Elements")["results"][0]["code"] == "FE_113"
    assert not catalog.search("FE_113", domain="Joints")["results"]
    assert catalog.lookup(" JT_007 ")["results"][0]["code"] == "JT_007"
    with pytest.raises(ToolError, match="specify_element_family"):
        catalog.lookup("31")
    assert not catalog.search("neverindex")["results"]
    assert not catalog.search('fake" OR *')["results"]
    for name, code in [
        ("fe_113", "FE_113"),
        ("Example coupling", "FE_113"),
        ("Force Element 113", "FE_113"),
        ("JT_007", "JT_007"),
        ("constraint 1", "CT_001"),
        ("CT_001", "CT_001"),
    ]:
        assert catalog.lookup(name)["results"][0]["code"] == code
    for name in ("CT_031", "FE_031", "FE_011", "FE_1130"):
        assert catalog.lookup(name)["results"] == []
    if backend == "qch":
        source = b"<p>track joint</p><script>neverindex()</script>"
        assert catalog.lookup("JT_007")["results"][0]["source_sha256"] == hashlib.sha256(source).hexdigest()
        assert response["warnings"] == ["fts_unavailable", "skipped_pages=1"]
        assert not profile.fts.exists()
        assert memory_index.cache_info().hits > 0
    else:
        assert catalog.search("integration", version="2026.5")["results"][0]["title"] == "Earlier"
        assert not catalog.lookup("FE_113", "2026.5")["results"]
    with pytest.raises(ToolError, match="no_help_for_version"):
        catalog.search("integration", version="2021x.6")


def test_flat_and_legacy_fts(profile, tmp_path):
    profile.fts = tmp_path / "flat.sqlite"
    profile.legacy_fts = tmp_path / "old.sqlite"
    with closing(sqlite3.connect(profile.fts)) as db:
        db.executescript("""
            CREATE VIRTUAL TABLE pages_fts USING fts5(version,domain,title,path,content);
            INSERT INTO pages_fts VALUES ('2026.5','solver','A','a.htm','duration');
        """)
    with closing(sqlite3.connect(profile.legacy_fts)) as db:
        db.executescript("""
            CREATE VIRTUAL TABLE docs USING fts5(namespace,path,title,body);
            INSERT INTO docs VALUES ('personal','a','Hidden','duration');
            INSERT INTO docs VALUES ('vendor','b','Published','duration');
        """)
    catalog = Catalog(profile)
    assert catalog.search("duration", "2026.5")["results"][0]["title"] == "A"
    assert catalog.search("integration")["warnings"][0] == "version_not_indexed"
    results = catalog.search("duration", "2021x.6")
    assert results["backend"] == "legacy_fts"
    assert [item["title"] for item in results["results"]] == ["Published"]


@pytest.mark.parametrize("failure", ["corrupt", "journal", "schema"])
def test_fallback_and_no_disk_writes(profile, tmp_path, failure):
    if failure == "corrupt":
        profile.fts.write_bytes(b"not sqlite")
    elif failure == "journal":
        profile.fts.with_name(profile.fts.name + "-wal").write_bytes(b"active")
    else:
        profile.fts.write_bytes(b"")

    def snapshot():
        return {
            p: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).digest())
            for p in tmp_path.rglob("*")
            if p.is_file()
        }

    before = snapshot()
    catalog = Catalog(profile)
    assert catalog.health()["versions"]["2027"]["fts"] == "unavailable"
    assert catalog.search("track")["backend"] == "qch"
    assert before == snapshot()


def test_read_only_db_and_bounded_decode(profile):
    with closing(database(profile.fts)) as db:
        assert db.execute("PRAGMA query_only").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError):
            db.execute("CREATE TABLE forbidden(x)")
    assert plain_page(b"<div>body &amp; text</div>") == "body & text"
    with pytest.raises(ToolError):
        unpack_page(zlib.compress(b"x" * (MAX_PAGE + 1)))
    with pytest.raises(ToolError):
        Catalog(Profile()).search("!!!")


def test_empty_health_and_invalid_qch(tmp_path):
    assert Catalog(Profile()).health()["cache"] == "unconfigured"
    bad = tmp_path / "bad.qch"
    bad.write_bytes(b"not a database")
    catalog = Catalog(Profile(qch={"2027": bad}))
    assert catalog.health()["versions"]["2027"]["qch"] == "unavailable"
    with pytest.raises(ToolError, match="qch_unavailable"):
        catalog.lookup("JT_007")
