"""One JSON-RPC message per UTF-8 line. Only declared read-only tools are exposed."""

from __future__ import annotations

import argparse
import json
import os
import sys
from functools import partial
from pathlib import Path

from . import __version__
from .catalog import Catalog
from .comparison import compare_versions
from .config import VERSIONS, Profile, ToolError, load_profile
from .inspect_files import inspect_sjs, inspect_spck
from .models import search_models
from .outline import get_doc_outline
from .personal import SCOPES, PersonalKB
from .tutorials import search_tutorials

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_LINE = 128 * 1024
VERSION = {"type": "string", "enum": list(VERSIONS), "default": "2027"}
QUERY = {"type": "string", "minLength": 1, "maxLength": 160}
PATH = {"type": "string", "minLength": 1, "maxLength": 2048}
LIMIT = {"type": "integer", "minimum": 1, "maximum": 50, "default": 10}
DOMAIN = {"type": ["string", "null"], "minLength": 1, "maxLength": 60, "default": None}


def tool(name: str, description: str, **fields: dict) -> dict:
    return {
        "name": "simpack_" + name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": fields,
            "required": [key for key in fields if "default" not in fields[key]],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    }


TOOLS = [
    tool(
        "search_docs",
        "Search local official SIMPACK help by version and optional domain (D01–D10).",
        query=QUERY,
        version=VERSION,
        domain=DOMAIN,
        limit=LIMIT,
    ),
    tool(
        "lookup_element",
        "Find documented force elements, joints or constraints by code or name.",
        code_or_name=QUERY,
        version=VERSION,
    ),
    tool(
        "search_tutorials",
        "Find lines in explicitly mounted local caption, note and blog exports.",
        query=QUERY,
        limit=LIMIT,
    ),
    tool("inspect_spck", "List static SIMPACK model attributes and version clues. Never execute.", path=PATH),
    tool("inspect_sjs", "List static QtScript declarations and apparent calls. Never execute.", path=PATH),
    tool("health_check", "Probe configured local help, cache and access roots without reporting paths."),
    tool(
        "compare_versions",
        "Compare an element, API symbol, or release ID across three help snapshots. Review migration checks separately.",
        code_or_symbol=QUERY,
        from_version={**VERSION, "default": "2021x.6"},
        to_version=VERSION,
    ),
    tool(
        "get_doc_outline",
        "Get headings, breadcrumbs, anchors and metadata for an exact relative help path, optionally with #anchor. No body.",
        path=PATH,
        version=VERSION,
    ),
    tool(
        "search_personal_kb",
        "Local mode only. Search approved personal text, OneNote exports, blog and subtitles. Returns private snippets.",
        query=QUERY,
        scope={"type": "string", "enum": list(SCOPES), "default": "all"},
        limit=LIMIT,
    ),
    tool(
        "search_models",
        "Local only. Find curated models under approved roots by keyword, domain, element or saved version. Returns private paths.",
        query={**QUERY, "type": ["string", "null"], "default": None},
        domain=DOMAIN,
        element={**DOMAIN, "maxLength": 32},
        version={**DOMAIN, "maxLength": 20},
        complete_only={"type": "boolean", "default": True},
        limit=LIMIT,
    ),
]
SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}


def validate(name: str, args: dict) -> dict:
    schema = SCHEMAS[name]
    if (
        not isinstance(args, dict)
        or set(args) - schema["properties"].keys()
        or set(schema["required"]) - args.keys()
    ):
        raise ToolError("invalid_arguments")
    values = {}
    for key, spec in schema["properties"].items():
        value = args.get(key, spec.get("default"))
        if value is None and "null" in spec["type"]:
            pass
        elif spec["type"] == "integer":
            if type(value) is not int or not spec["minimum"] <= value <= spec["maximum"]:
                raise ToolError("invalid_limit")
        elif spec["type"] == "boolean":
            if type(value) is not bool:
                raise ToolError("invalid_" + key)
        elif (
            not isinstance(value, str)
            or not value.strip()
            or len(value) > spec.get("maxLength", 160)
            or not value.isprintable()
            or ("enum" in spec and value not in spec["enum"])
        ):
            raise ToolError("invalid_" + key)
        values[key] = value
    return values


def rpc_error(identifier, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": identifier, "error": {"code": code, "message": message}}


class Session:
    def __init__(self, profile: Profile):
        catalog = Catalog(profile)
        self.personal = PersonalKB(profile)
        self.handlers = {
            "simpack_search_docs": catalog.search,
            "simpack_lookup_element": catalog.lookup,
            "simpack_search_tutorials": partial(search_tutorials, profile),
            "simpack_inspect_spck": partial(inspect_spck, profile),
            "simpack_inspect_sjs": partial(inspect_sjs, profile),
            "simpack_health_check": catalog.health,
            "simpack_compare_versions": partial(compare_versions, catalog),
            "simpack_get_doc_outline": partial(get_doc_outline, catalog),
            "simpack_search_personal_kb": self.personal.search,
            "simpack_search_models": partial(search_models, profile),
        }
        self.protocol = None

    def call(self, name: str, args: dict) -> dict:
        try:
            data = self.handlers[name](**validate(name, args))
        except ToolError as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
        except Exception:  # noqa: BLE001 - never forward unexpected private errors to the client
            # OS and SQLite exceptions can contain names, paths and source text.
            return {"content": [{"type": "text", "text": "tool_unavailable"}], "isError": True}
        result = {
            "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
            "isError": False,
        }
        if self.protocol in PROTOCOLS[:2]:
            result["structuredContent"] = data
        return result

    def handle(self, msg) -> dict | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return rpc_error(None, -32600, "Invalid request")
        if "id" not in msg:
            return None  # All notifications, including initialized, are one-way.
        identifier = msg["id"]
        if type(identifier) not in (int, str):
            return rpc_error(None, -32600, "Invalid request id")
        method, params = msg["method"], msg.get("params", {})
        if not isinstance(params, dict):
            return rpc_error(identifier, -32602, "Invalid params")
        if method == "initialize":
            requested = params.get("protocolVersion")
            if self.protocol is not None:
                return rpc_error(identifier, -32600, "Already initialized")
            if not isinstance(requested, str):
                return rpc_error(identifier, -32602, "Missing protocolVersion")
            self.protocol = requested if requested in PROTOCOLS else PROTOCOLS[0]
            result = {
                "protocolVersion": self.protocol,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "simpack-mcp", "version": __version__},
            }
        elif method == "ping":
            result = {}
        elif not self.protocol:
            return rpc_error(identifier, -32002, "Initialize first")
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str) or name not in self.handlers:
                return rpc_error(identifier, -32602, "Unknown tool")
            result = self.call(name, params.get("arguments", {}))
        else:
            return rpc_error(identifier, -32601, "Method not found")
        return {"jsonrpc": "2.0", "id": identifier, "result": result}


def reject_constant(value: str):
    raise ValueError("invalid_json_constant")


def serve(session: Session, stdin, stdout) -> None:
    while line := stdin.readline(MAX_LINE + 1):
        if len(line) > MAX_LINE:
            while line and not line.endswith(b"\n"):
                line = stdin.readline(MAX_LINE + 1)
            response = rpc_error(None, -32600, "Request too large")
        elif not line.strip():
            continue
        else:
            try:
                message = json.loads(line.decode("utf-8"), parse_constant=reject_constant)
                response = session.handle(message)
            except (ValueError, RecursionError):
                response = rpc_error(None, -32700, "Parse error")
            except Exception:  # noqa: BLE001 - recover at the protocol boundary
                response = rpc_error(None, -32603, "Internal error")
        if response is not None:
            stdout.write(json.dumps(response, separators=(",", ":")).encode("utf-8") + b"\n")
            stdout.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only SIMPACK stdio MCP server")
    parser.add_argument("--config", type=Path, default=os.environ.get("SIMPACK_PROFILE"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Print path-free health JSON, then exit")
    mode.add_argument(
        "--client-json", action="store_true", help="Print private client configuration, then exit"
    )
    args = parser.parse_args()
    try:
        profile = load_profile(args.config)
    except (ValueError, OSError, ToolError, RecursionError):
        parser.error("Cannot load profile. Check mode, allowed fields and local paths.")
    if args.check:
        print(json.dumps(Catalog(profile).health(), indent=2))
    elif args.client_json:
        if not args.config:
            parser.error("--client-json requires a profile")
        launcher = Path(sys.argv[0]).absolute()
        start = [str(launcher)] if launcher.name == "run_server.py" else ["-m", "simpack_mcp.server"]
        command = {"command": sys.executable, "args": ["-B", *start, "--config", str(args.config.absolute())]}
        print(json.dumps({"mcpServers": {"simpack": command}}, indent=2))
    else:
        session = Session(profile)
        try:
            serve(session, sys.stdin.buffer, sys.stdout.buffer)
        finally:
            session.personal.close()


if __name__ == "__main__":
    main()
