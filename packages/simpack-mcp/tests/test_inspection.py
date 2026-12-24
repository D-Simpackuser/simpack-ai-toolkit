import hashlib
import json
import os
from pathlib import Path

import pytest
from simpack_mcp.config import MAX_TEXT, Profile, ToolError, load_profile
from simpack_mcp.inspect_files import inspect_sjs, inspect_spck
from simpack_mcp.tutorials import search_tutorials


def test_spck_structure(profile, tmp_path):
    path = tmp_path / "models" / "最小.spck"
    result = inspect_spck(profile, str(path))
    assert result["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert result["version_clues"] == {
        "file.version": ["3.14"],
        "version.number": ["20250100"],
        "version.build": ["2"],
    }
    assert result["executed"] is False
    assert {k: [r["name"] for r in v] for k, v in result["objects"].items()} == {
        "bodies": ["$B_one"],
        "markers": ["$B_one.$M_axle"],
        "joints": ["$J_axis"],
        "force_elements": ["$F_tip"],
        "subvars": ["$_rate"],
        "constraints": ["$L_pin"],
        "user_routines": ["$F_tip"],
    }
    assert "private.dll" not in str(result)
    path.write_text(
        "version.number=1\nversion.number=2\n" + "".join(f"body.m($B_{i})=1\n" for i in range(220)),
        encoding="utf-16",
    )
    result = inspect_spck(profile, path.name)
    assert result["version_clues"]["version.number"] == ["1", "2"]
    assert result["truncated"] == ["bodies"]


def test_sjs_call_sites(profile, tmp_path):
    result = inspect_sjs(profile, "./demo.sjs")
    assert result["functions"] == [{"name": "main", "line": 2}]
    assert result["calls"] == [
        {"name": "model.find", "count": 2, "line": 4},
        {"name": "print", "count": 1, "line": 5},
        {"name": "main", "count": 1, "line": 7},
    ]
    assert not result["executed"]
    (tmp_path / "models" / "demo.sjs").write_bytes(b"'\nload()")
    with pytest.raises(ToolError):
        inspect_sjs(profile, "demo.sjs")


def test_tutorial_mounts(profile, tmp_path):
    assert search_tutorials(profile, "柔性体")["results"][0]["time"] == "00:00:02,000"
    assert len(search_tutorials(profile, "marker")["results"]) == 2
    assert len(search_tutorials(profile, "marker", limit=1)["results"]) == 1
    assert search_tutorials(profile, "solver")["results"][0]["path"] == "index.csv"
    assert not search_tutorials(profile, "ignored")["results"]
    (tmp_path / "notes" / "note.txt").write_text("unique " + "@" + "redacted", encoding="utf-8")
    assert not search_tutorials(profile, "unique")["results"]
    with pytest.raises(ToolError):
        search_tutorials(Profile(), "query")


@pytest.mark.parametrize(
    "value",
    [
        "../models/最小.spck",
        r"..\escape.spck",
        "/outside.spck",
        "//server/share/x.spck",
        r"\\?\GLOBALROOT\x.spck",
        "\\" * 2 + r".\pipe\x.spck",
        "nul.spck",
        "a.spck:b.spck",
        "file:" + "/" * 3 + "demo.spck",
        "name\x00.spck",
        "demo.sjs",
        "missing.spck",
    ],
)
def test_denied_inputs(profile, value):
    with pytest.raises(ToolError):
        inspect_spck(profile, value)


def test_size_type_and_ambiguous_names(profile, tmp_path):
    outside = tmp_path / "models-sibling"
    outside.mkdir()
    target = outside / "a.spck"
    target.write_bytes(b"\x00" * 5)
    with pytest.raises(ToolError, match="denied"):
        inspect_spck(profile, str(target))
    profile.allowed_roots += (outside,)
    with pytest.raises(ToolError, match="unsupported_text"):
        inspect_spck(profile, "a.spck")
    target.write_bytes(b"x" * (MAX_TEXT + 1))
    with pytest.raises(ToolError, match="too_large"):
        inspect_spck(profile, "a.spck")
    (tmp_path / "models" / target.name).touch()
    with pytest.raises(ToolError, match="ambiguous"):
        inspect_spck(profile, "a.spck")


def test_hardlink_escape(profile, tmp_path):
    outer = tmp_path / "outside.spck"
    outer.write_bytes(b"version.number=1")
    os.link(outer, tmp_path / "models" / "link.spck")
    with pytest.raises(ToolError):
        inspect_spck(profile, "link.spck")


def test_link_escape(profile, tmp_path):
    outer = tmp_path / "outside"
    outer.mkdir()
    (outer / "private.sjs").write_text("hidden()", encoding="utf-8")
    (outer / "private.md").write_text("hidden", encoding="utf-8")
    for directory in ("models", "notes"):
        link = tmp_path / directory / "link"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(outer), str(link))
        else:
            link.symlink_to(outer, target_is_directory=True)
    with pytest.raises(ToolError):
        inspect_sjs(profile, "link/private.sjs")
    assert not search_tutorials(profile, "hidden")["results"]


def test_profile_policy_and_templates(tmp_path, monkeypatch):
    profiles = Path(__file__).resolve().parents[2] / "simpack-skill" / "profiles"
    monkeypatch.setenv("SIMPACK_2027", str(tmp_path))
    public = load_profile(profiles / "public.example.json")
    assert public.allowed_roots == public.tutorial_roots == ()
    assert public.help_path("2027") == tmp_path / "doc" / "spckdoc.qch"
    monkeypatch.setenv("SIMPACK_CACHE", str(tmp_path))
    monkeypatch.delenv("SIMPACK_PROJECT", raising=False)
    local = load_profile(profiles / "local.template.json")
    assert local.fts == tmp_path / "doclib_index" / "simpack_doc_fts.sqlite"
    assert local.allowed_roots == ()
    for invalid in (
        {"mode": "public", "allowed_roots": ["private"]},
        {"mode": "unknown"},
        {"mode": "local", "allowed_roots": [""]},
        {"mode": "local", "execute": True},
        {"mode": "local", "tutorial_roots": [tmp_path.anchor]},
    ):
        path = tmp_path / "bad.json"
        path.write_text(json.dumps(invalid), encoding="utf-8")
        with pytest.raises(ToolError):
            load_profile(path)
