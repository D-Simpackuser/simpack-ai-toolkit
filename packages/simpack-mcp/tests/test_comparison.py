"""Synthetic version snapshots. No installed software or external fixtures."""

import sqlite3
from contextlib import closing

import pytest
from simpack_mcp.catalog import Catalog
from simpack_mcp.comparison import compare_versions
from simpack_mcp.config import VERSIONS, Profile, ToolError
from simpack_mcp.server import Session


def test_three_columns_and_ambiguity(profile):
    catalog = Catalog(profile)
    data = compare_versions(catalog, "Force Element 31")
    assert list(data["versions"]) == list(VERSIONS)
    assert data["code"] == "FE_031"
    assert [v["status"] for v in data["versions"].values()] == ["unavailable", "not_found", "not_found"]
    assert data["comparison"] == {"status": "incomplete"}
    assert {"family_031", "uforce31_isolation"} <= set(data["warnings"])
    joint = compare_versions(catalog, "jt31")["versions"]["2027"]
    assert [r["code"] for r in joint["results"]] == ["JT_031"]
    assert "snippet" not in joint["results"][0]
    with pytest.raises(ToolError, match="element_family"):
        compare_versions(catalog, "31")


@pytest.mark.parametrize(
    ("query", "warning", "anchor"),
    [
        ("FE_060", "output_units", "12200_72000"),
        ("12200_72000", "output_units", "12196_74904"),
        ("QtScript", "node_js_scripting", "12206_68612"),
        ("Node.js", "node_js_scripting", "12206_67668"),
        ("FBI", "fbi_free_boundary", "12208_74789"),
        ("Flexible Bodies", "fbi_free_boundary", "12208_74789"),
        ("Named UR", "named_ur", "12228_72858"),
        ("uforce31", "uforce31_isolation", None),
        ("spck_uf_marker2brf", "marker_frame", "12228_75992"),
        ("JT_007", "rail_offset", None),
        ("Joint 94", "joint_visibility", "12201_76824"),
        ("FE_095", "general_friction", "12221_73792"),
        ("FE_198", "rolling_contact", "12221_70582"),
        ("FE_244", "deprecated_element", None),
        ("FE_252", "deprecated_contact", "14500_75449"),
        ("14500_75449", "deprecated_contact", "14500_75449"),
        ("FE_088", "bearing_contact_angle", "12308_75389"),
        ("FE_204", "gear_eigenvalues", "12200_73511"),
        ("FE_242", "axial_contact", "12311_66827"),
        ("FE_069", "dry_contact", None),
    ],
)
def test_curated_guidance_cannot_create_live_evidence(query, warning, anchor):
    result = compare_versions(Catalog(Profile()), query)
    assert all(v["status"] == "unavailable" and v["results"] == [] for v in result["versions"].values())
    advice = next(a for a in result["migration_warnings"] if a["id"] == warning)
    assert advice["evidence"] == "CURATED_CHECK"
    if anchor:
        assert anchor in {ref["anchor"] for ref in advice["references"]}


def test_reverse_and_adjacent_endpoints(profile):
    catalog = Catalog(profile)
    newer = compare_versions(catalog, "FE_113", "2026.5", "2027")
    older = compare_versions(catalog, "FE_113", "2027", "2026.5")
    assert newer["comparison"]["to_only"] == older["comparison"]["from_only"] == ["demo-fes-113-sb.htm"]
    assert "node_js_scripting" not in compare_versions(catalog, "QtScript", "2027", "2026.5")["warnings"]
    assert "fbi_free_boundary" not in compare_versions(catalog, "FBI", "2021x.6", "2026.5")["warnings"]
    assert "fbi_free_boundary" in compare_versions(catalog, "FBI", "2027", "2026.5")["warnings"]
    assert "rail_offset" not in compare_versions(catalog, "JT_007", "2026.5", "2027")["warnings"]
    assert "rolling_contact" not in compare_versions(catalog, "FE_198", "2021x.6", "2026.5")["warnings"]
    assert "incomplete_endpoints" in compare_versions(catalog, "FE_113")["warnings"]


@pytest.mark.parametrize(
    ("digests", "status"),
    [
        (("a" * 64, "a" * 64), "same_page_bytes"),
        (("a" * 64, "b" * 64), "different_page_bytes"),
        (("", ""), "unknown_page_bytes"),
    ],
)
def test_legacy_vendor_prefix_and_hashes(profile, tmp_path, digests, status):
    profile.legacy_fts = tmp_path / "legacy.sqlite"
    with closing(sqlite3.connect(profile.legacy_fts)) as db:
        db.execute("CREATE VIRTUAL TABLE docs USING fts5(namespace,path,title,body,source_hash)")
        for namespace in ("personal", "vendor"):
            db.execute(
                "INSERT INTO docs VALUES (?,?,?,?,?)",
                (namespace, f"{namespace}/demo-jnts-007.htm", namespace, "hidden", digests[0]),
            )
        db.commit()
    with closing(sqlite3.connect(profile.fts)) as db:
        db.execute("ALTER TABLE docs ADD COLUMN sha256 TEXT")
        db.execute("UPDATE docs SET sha256=? WHERE code='JT_007'", (digests[1],))
        db.commit()
    result = compare_versions(Catalog(profile), "JT_007")
    assert result["comparison"]["status"] == status
    assert "personal/" not in str(result)
    assert len(result["versions"]["2021x.6"]["results"]) == 1


def test_t002_direct_declarations_and_version_scope(profile):
    with closing(sqlite3.connect(profile.fts)) as db:
        db.executescript("""
            ALTER TABLE docs ADD COLUMN sha256 TEXT;
            CREATE TABLE symbols(name TEXT,doc_id INTEGER,anchor TEXT,deprecated INTEGER);
            UPDATE docs SET path='English/Test/classPage.htm' WHERE id=6;
            UPDATE docs SET path='English/Test/classOtherPage.htm' WHERE id=20;
            INSERT INTO symbols VALUES ('addChart',6,'here',1),('addChart',20,'wrong',0),
                                       ('12200_72000',6,'12200_72000',NULL);
        """)
    catalog = Catalog(profile)
    result = compare_versions(catalog, "Page::addChart()")
    assert result["versions"]["2026.5"]["status"] == "not_found"
    target = result["versions"]["2027"]
    assert target["match_kind"] == "declaration"
    assert target["results"][0]["anchor"] == "here"
    assert {"post_charts", "target_deprecated"} <= set(result["warnings"])
    assert "source_not_found" in compare_versions(catalog, "Page.addChart", "2026.5", "2027")["warnings"]
    assert "target_not_found" in compare_versions(catalog, "Page.addChart", "2027", "2026.5")["warnings"]
    note = compare_versions(catalog, "12200_72000")["versions"]["2027"]
    assert note["match_kind"] == "release_note"
    assert note["results"][0]["anchor"] == "12200_72000"
    assert note["results"][0]["deprecated"] is None


def test_qch_release_ids_and_direct_members_only(profile):
    profile.fts = None
    with closing(sqlite3.connect(profile.help_path("2027"))) as db:
        db.execute("UPDATE FileNameTable SET Name='demo_relnotes.html' WHERE FileId=1")
        db.execute("UPDATE FileDataTable SET Data=? WHERE Id=1", (b"<a name=12200_72000></a>",))
        db.execute("UPDATE FileNameTable SET Name='classPage.htm' WHERE FileId=2")
        markup = (
            b'<p>Node.js demo</p><a id="abc"></a><tr class="memitem:abc"><td class="memItemRight">'
            b'<a href="classPage.htm#abc">draw</a></td></tr>'
            b'<tr class="memitem:xyz"><td class="memItemRight">'
            b'<a href="classOther.htm#xyz">inherited</a></td></tr>'
        )
        db.execute("UPDATE FileDataTable SET Data=? WHERE Id=2", (markup,))
        db.commit()
    catalog = Catalog(profile)
    data = compare_versions(catalog, "12200_72000")["versions"]["2027"]
    assert data["backend"] == "qch"
    assert data["results"][0]["anchor"] == "12200_72000"
    assert compare_versions(catalog, "Page.draw")["versions"]["2027"]["results"][0]["anchor"] == "abc"
    assert not compare_versions(catalog, "Page.inherited")["versions"]["2027"]["results"]
    node = compare_versions(catalog, "Node.js")["versions"]["2027"]
    assert node["match_kind"] == "text_candidate" and node["results"]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("compare_versions", {"code_or_symbol": "FE_113", "from_version": "latest"}),
        ("compare_versions", {"code_or_symbol": "JT_007", "to_version": "2028"}),
        ("compare_versions", {"code_or_symbol": "   "}),
        ("compare_versions", {"code_or_symbol": "sample", "limit": 2}),
        ("get_doc_outline", {"path": "demo.htm", "version": "2026"}),
        ("get_doc_outline", {"path": "demo.htm", "body": True}),
        ("search_personal_kb", {"query": "x", "scope": "../"}),
        ("search_personal_kb", {"query": "x", "limit": False}),
        ("search_personal_kb", {"query": "x", "mode": "local"}),
    ],
)
def test_new_tool_schemas_are_strict(tool, arguments):
    response = Session(Profile()).call("simpack_" + tool, arguments)
    assert response["isError"] and response["content"][0]["text"].startswith("invalid_")


def test_mixed_external_content_filters_namespace_across_tools(profile):
    with closing(sqlite3.connect(profile.fts)) as db:
        db.executescript("""
            ALTER TABLE docs ADD COLUMN namespace TEXT DEFAULT 'vendor';
            UPDATE docs SET namespace='personal' WHERE id=6;
            CREATE TABLE symbols(name TEXT,doc_id INTEGER);
            INSERT INTO symbols VALUES ('HiddenSymbol',6),('PublicSymbol',2);
        """)
    service = Session(Profile(fts=profile.fts))
    catalog = Catalog(Profile(fts=profile.fts))
    assert not catalog.search("Integration step")["results"]
    assert service.call("simpack_get_doc_outline", {"path": "solver.htm"})["isError"]
    assert not compare_versions(catalog, "HiddenSymbol")["versions"]["2027"]["results"]
    hit = compare_versions(catalog, "PublicSymbol")["versions"]["2027"]["results"][0]
    assert hit["path"] == "demo-jnts-007.htm" and hit["source_sha256"] is None


def test_result_elements_are_scoped_to_v2_tools(profile):
    with closing(sqlite3.connect(profile.fts)) as db:
        db.executescript("""
            UPDATE docs SET path='demo-rss-078.htm',code='RE_078',title='78: Pair' WHERE id=6;
            INSERT INTO docs_fts(docs_fts) VALUES ('rebuild');
        """)
    catalog = Catalog(profile)
    assert catalog.search("Integration step")["results"][0]["code"] is None
    assert catalog.lookup("RE_078")["results"] == []
    row = compare_versions(catalog, "Result Element 78")["versions"]["2027"]
    assert row["results"][0]["code"] == "RE_078"


def test_nested_member_name_and_optional_owner_match_same_declaration(profile):
    with closing(sqlite3.connect(profile.fts)) as db:
        db.executescript("""
            CREATE TABLE symbols(name TEXT,doc_id INTEGER,anchor TEXT,deprecated INTEGER);
            UPDATE docs SET path='English/Test/classNSDemo_1_1Force.htm' WHERE id=6;
            INSERT INTO symbols VALUES ('user.file',6,'nested',0),('channel．name',6,'wide',0);
        """)
    catalog = Catalog(profile)
    for query in ("user.file", "Force.user.file", "NSDemo::Force::user.file"):
        result = compare_versions(catalog, query)["versions"]["2027"]
        assert result["match_kind"] == "declaration"
        assert result["results"][0]["anchor"] == "nested"
    assert not compare_versions(catalog, "Other.user.file")["versions"]["2027"]["results"]
    assert (
        compare_versions(catalog, "Force.channel.name")["versions"]["2027"]["results"][0]["anchor"] == "wide"
    )


def test_qch_deprecations_are_guide_specific_and_exclude_backups(profile):
    profile.fts = None
    with closing(sqlite3.connect(profile.help_path("2027"))) as db:
        row = (
            b'<a id="xyz"></a><tr class="memitem:xyz"><td class="memItemRight">'
            b'<a href="classPlot.htm#xyz">sample</a></td></tr>'
        )
        for i, name in enumerate(("A/classPlot.htm", "B/classPlot.htm", "A/classPlot.htm.bak"), 1):
            db.execute("UPDATE FileNameTable SET Name=? WHERE FileId=?", (name, i))
            db.execute("UPDATE FileDataTable SET Data=? WHERE Id=?", (row + row, i))
        db.execute("UPDATE FileNameTable SET Name='A/deprecated.htm' WHERE FileId=4")
        db.execute(
            "UPDATE FileDataTable SET Data=? WHERE Id=4",
            (b'<dt><a class="anchor" id="a"></a><a href="classPlot.htm#xyz">demo</a></dt>',),
        )
        db.commit()
    result = compare_versions(Catalog(profile), "Plot.sample")
    assert [row["deprecated"] for row in result["versions"]["2027"]["results"]] == [True, False]
    assert "target_deprecated" in result["warnings"]
