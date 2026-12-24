import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from simpack_mcp.config import Profile
from simpack_mcp.server import MAX_LINE, Session

SERVER = Path(__file__).resolve().parents[1] / "run_server.py"


def request(identifier, method, **params):
    return {"jsonrpc": "2.0", "id": identifier, "method": method, "params": params}


def init(version="2025-11-25"):
    return request(
        1,
        "initialize",
        protocolVersion=version,
        capabilities={},
        clientInfo={"name": "pytest", "version": "1"},
    )


def line(message):
    return (json.dumps(message, ensure_ascii=False) + "\n").encode()


def snapshot(root):
    return {
        p: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
        for p in root.rglob("*")
        if p.is_file()
    }


def test_end_to_end(config, tmp_path):
    launcher = [sys.executable, "-B", str(SERVER), "--config", str(config)]
    private = subprocess.check_output([*launcher, "--client-json"], cwd=tmp_path)
    client = json.loads(private)["mcpServers"]["simpack"]
    before = snapshot(tmp_path)
    tools = {
        "simpack_health_check": ({}, "versions"),
        "simpack_search_docs": ({"query": "integration", "domain": None, "limit": 1}, "solver.htm"),
        "simpack_lookup_element": ({"code_or_name": "JT_007"}, "rail joint"),
        "simpack_search_tutorials": ({"query": "柔性体"}, "柔性体"),
        "simpack_inspect_spck": ({"path": "最小.spck"}, "$B_one"),
        "simpack_inspect_sjs": ({"path": "demo.sjs"}, "model.find"),
        "simpack_compare_versions": ({"code_or_symbol": "FE_031"}, "family_031"),
        "simpack_get_doc_outline": ({"path": "demo-jnts-007.htm"}, "rail joint"),
        "simpack_search_personal_kb": ({"query": "柔性体"}, "00:00:02,000"),
        "simpack_search_models": ({"element": "FE_005"}, "unavailable"),
    }
    stream = line(init()) + line({"jsonrpc": "2.0", "method": "notifications/initialized"})
    stream += line(request("list", "tools/list"))
    for name, (args, _) in tools.items():
        stream += line(request(name, "tools/call", name=name, arguments=args))
    stream += line(
        request(
            0, "tools/call", name="simpack_inspect_spck", arguments={"path": str(tmp_path / "secret.spck")}
        )
    )
    completed = subprocess.run(
        [client["command"], *client["args"]],
        input=stream,
        cwd=tmp_path,
        capture_output=True,
        timeout=15,
        check=True,
    )
    assert not completed.stderr
    replies = [json.loads(raw) for raw in completed.stdout.splitlines()]
    assert [r["id"] for r in replies] == [1, "list", *tools, 0]
    assert replies[0]["result"]["protocolVersion"] == "2025-11-25"
    assert replies[0]["result"]["serverInfo"]["version"] == "2.1.0"
    schemas = replies[1]["result"]["tools"]
    assert {t["name"] for t in schemas} == tools.keys()
    assert all(
        t["annotations"]["readOnlyHint"] and not t["inputSchema"]["additionalProperties"] for t in schemas
    )
    for reply in replies[2:-1]:
        result = reply["result"]
        assert not result["isError"]
        assert result["structuredContent"] == json.loads(result["content"][0]["text"])
        assert tools[reply["id"]][1] in str(result["structuredContent"])
    assert replies[-1]["result"]["isError"]
    assert "secret.spck" not in str(replies)
    assert str(tmp_path) not in str(replies)
    assert before == snapshot(tmp_path)


def test_bad_frames_recover():
    raw = b"bad\n\xff\n[]\n" + b"x" * (MAX_LINE + 1) + b"\n"
    raw += line(request(0, "tools/list")) + line(init("future"))
    raw += line(request(2, "missing")) + line(request(3, "tools/call", name="absent"))
    raw += line({"jsonrpc": "2.0", "method": "ping"}) + line(request(4, "ping"))
    result = subprocess.run(
        [sys.executable, "-B", str(SERVER)], input=raw, capture_output=True, check=True, timeout=10
    )
    replies = [json.loads(raw) for raw in result.stdout.splitlines()]
    assert [r.get("error", {}).get("code") for r in replies] == [
        -32700,
        -32700,
        -32600,
        -32600,
        -32002,
        None,
        -32601,
        -32602,
        None,
    ]
    assert replies[5]["result"]["protocolVersion"] != "future"
    assert replies[-1]["result"] == {}


@pytest.mark.parametrize(
    "args",
    [
        {},
        [],
        {"query": " "},
        {"query": "ok", "limit": 0},
        {"query": "q", "version": "latest"},
        {"query": "q", "limit": True},
        {"query": "q", "limit": 51},
        {"query": "q", "config": {}},
        {"query": "q", "domain": 1},
        {"query": "a" * 161},
    ],
)
def test_schema_enforced(args):
    session = Session(Profile())
    session.handle(init("2025-06-18"))
    result = session.handle(request(2, "tools/call", name="simpack_search_docs", arguments=args))
    assert result["result"]["isError"]
    assert result["result"]["content"][0]["text"].startswith("invalid_")


def test_v1_declarations_preserved_in_order():
    """Fingerprint the six original list entries, including defaults, annotations and descriptions."""
    session = Session(Profile())
    session.handle(init())
    tools = session.handle(request(2, "tools/list"))["result"]["tools"]
    original = json.dumps(tools[:6], sort_keys=True, separators=(",", ":")).encode()
    assert (
        hashlib.sha256(original).hexdigest()
        == "f6c2bdcd18434b515d71b77d1adbf9c75f9f43be42d6afc33c2fd8902cb283d1"
    )
    v2 = json.dumps(tools[:9], sort_keys=True, separators=(",", ":")).encode()
    assert (
        hashlib.sha256(v2).hexdigest() == "4e0ccb3441b6d2bff08a41d7f3c704646ec20bd0ce3264f889e27fc90dd6dfef"
    )
    assert len(tools) == 10 and tools[-1]["name"] == "simpack_search_models"


@pytest.mark.parametrize("version", ["2024-11-05", "2025-03-26"])
def test_legacy_client(version):
    session = Session(Profile())
    session.handle(init(version))
    reply = session.handle(request(2, "tools/call", name="simpack_health_check"))["result"]
    assert "structuredContent" not in reply
    assert json.loads(reply["content"][0]["text"])["read_only"]
    reply = session.handle(
        request(3, "tools/call", name="simpack_compare_versions", arguments={"code_or_symbol": "FE_031"})
    )["result"]
    assert "structuredContent" not in reply
    assert "family_031" in json.loads(reply["content"][0]["text"])["warnings"]
