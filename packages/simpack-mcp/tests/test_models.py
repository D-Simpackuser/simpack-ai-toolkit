"""Synthetic closed snapshots only. The shareable package contains no real catalog."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from simpack_mcp import models
from simpack_mcp.config import Profile, ToolError, load_profile
from simpack_mcp.server import Session

TOOL = "simpack_search_models"


@pytest.fixture
def snapshot(tmp_path):
    projects = tmp_path / "projects"
    projects.mkdir()
    cache = tmp_path / "private-cache"
    folder = cache / "model_catalog"
    folder.mkdir(parents=True)
    index = folder / models.CATALOG_NAME
    profile = tmp_path / "operator.json"
    profile.write_text(
        json.dumps({"mode": "local", "cache_root": cache.name, "allowed_roots": [projects.name]})
    )
    with closing(sqlite3.connect(index)) as db:
        db.executescript(f"""
            PRAGMA application_id={models.APPLICATION_ID};
            PRAGMA user_version={models.SCHEMA_VERSION};
            CREATE TABLE models(id INTEGER PRIMARY KEY,model_key,path,bytes,mtime_ns,domain,version,version_number,
              source,role,case_id,parse_status,dependency_status,dependency_count,issue_count,article_id,lesson,duplicate_count);
            CREATE TABLE model_elements(model_id,element);
            CREATE VIRTUAL TABLE models_fts USING fts5(terms);
        """)
        for i in range(1, 5):
            file = (tmp_path if i == 1 else projects) / f"fixture_unit_{i}.spck"
            file.write_bytes(b"private content never returned")
            info = file.stat()
            db.execute(
                "INSERT INTO models VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    i,
                    str(i),
                    str(file),
                    info.st_size,
                    info.st_mtime_ns,
                    models.DOMAINS[2],
                    "2021x.6",
                    "20210106",
                    "private_source",
                    "example",
                    "object",
                    "PARSED",
                    "COMPLETE",
                    2,
                    0,
                    None if i == 2 else "01-01",
                    "private_lesson",
                    1,
                ),
            )
            db.execute("INSERT INTO model_elements VALUES(?,?)", (i, "FE_088"))
            db.execute("INSERT INTO models_fts(rowid,terms) VALUES(?,?)", (i, "gear 轴 承 FE_088"))
        db.commit()
    return load_profile(profile), index


def call(profile, **args):
    s = Session(profile)
    s.protocol = "2025-11-25"
    reply = s.call(TOOL, args)
    if reply["isError"]:
        return reply["content"][0]["text"]
    assert reply["structuredContent"] == json.loads(reply["content"][0]["text"])
    return reply["structuredContent"]


def test_grants_before_any_io(snapshot, monkeypatch):
    profile, index = snapshot
    profile.mode = "public"
    monkeypatch.setattr(models, "database", lambda _: pytest.fail("private index probed"))
    assert call(profile, query="private") == {"status": "disabled", "results": []}
    assert call(Profile(mode="local")) == {"status": "unavailable", "results": []}
    no_roots = Profile(mode="local", cache_root=index.parents[1])
    assert call(no_roots) == {"status": "unavailable", "results": []}


def test_only_approved_curated_models_before_limit(snapshot):
    profile, path = snapshot
    signature = path.read_bytes(), path.stat().st_mtime_ns
    result = call(profile, domain="gear", element="fe88", version="2021x", query="轴承", limit=1)
    assert result["truncated"] and result["curated_only"]
    assert result["results"] == [
        {
            "path": str(profile.allowed_roots[0] / "fixture_unit_3.spck"),
            "version": "2021x.6",
            "domain": models.DOMAINS[2],
            "elements": ["FE_088"],
            "dependency_status": "COMPLETE",
            "article_id": "01-01",
        }
    ]
    assert len(call(profile, version="20210106", query="FE_088")["results"]) == 2
    assert "private" not in str(result)
    assert call(profile, version="2021")["status"] == "not_found"
    assert call(profile, query="gear OR nowhere")["status"] == "not_found"
    assert call(profile, element="JT_088")["results"] == []
    assert call(profile, domain="Rail")["results"] == []
    assert (path.read_bytes(), path.stat().st_mtime_ns) == signature
    assert list(path.parent.iterdir()) == [path]


@pytest.mark.parametrize(
    "problem", ["absent", "invalid", "wrong_version", "wrong_schema", "linked", "wal", "journal"]
)
def test_missing_corrupt_or_busy_catalog_does_not_disclose(snapshot, problem):
    profile, path = snapshot
    if problem == "absent":
        path.unlink()
    elif problem == "invalid":
        path.write_bytes(b"private")
    elif problem == "linked":
        (path.parent / "other").hardlink_to(path)
    elif problem in ("wal", "journal"):
        path.with_name(path.name + "-" + problem).touch()
    else:
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA user_version=0" if problem == "wrong_version" else "DROP TABLE model_elements")
            db.commit()
    assert call(profile, query="private") == {"status": "unavailable", "results": []}
    if problem == "absent":
        assert not path.exists()


@pytest.mark.parametrize(
    "arg",
    [
        {"limit": 0},
        {"limit": True},
        {"limit": 51},
        {"version": "latest"},
        {"version": 2027},
        {"element": "088"},
        {"element": "FE_1 OR 1"},
        {"domain": "invalid"},
        {"query": " "},
        {"query": "a" * 161},
        {"complete_only": 1},
        {"path": "private"},
        {"db": "private"},
        {"curated_only": False},
    ],
)
def test_reject_bad_inputs(snapshot, arg):
    response = call(snapshot[0], **arg)
    assert isinstance(response, str) and response.startswith("invalid_")
    assert "private" not in response


@pytest.mark.parametrize("name", ["../outside.spck", "child/../../secret.spck", "wrong.dll"])
def test_untrusted_paths_in_index(snapshot, name):
    profile, path = snapshot
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE models SET path=?", (str(profile.allowed_roots[0] / name),))
        db.commit()
    assert call(profile)["results"] == []


@pytest.mark.parametrize(
    "field",
    [
        "issue_count=1",
        "dependency_status='ORPHAN'",
        "parse_status='PROTECTED'",
        "article_id='untrusted'",
        "domain='private'",
        "version='private'",
    ],
)
def test_malformed_selection_is_never_returned(snapshot, field):
    profile, path = snapshot
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE models SET " + field)
        db.commit()
    assert call(profile, complete_only=False)["results"] == []


def test_recheck_identity_and_grants(snapshot):
    profile, _ = snapshot
    first, second = call(profile)["results"]
    Path(first["path"]).write_bytes(b"changed")
    assert call(profile)["results"] == [second]
    profile.allowed_roots = ()
    assert call(profile)["results"] == []
    with pytest.raises(ToolError):
        models.element_name("FE_")
