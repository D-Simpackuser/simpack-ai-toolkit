"""Static structure only. No loader, include resolution or script engine."""

from __future__ import annotations

import hashlib
import re
from collections import Counter

from .config import Profile, ToolError, decode, read_bytes

MAX_NAMES = 200
KINDS = {
    "body": "bodies",
    "joint": "joints",
    "force": "force_elements",
    "forceelement": "force_elements",
    "marker": "markers",
    "subvar": "subvars",
    "constr": "constraints",
    "constraint": "constraints",
    "ur": "user_routines",
    "userroutine": "user_routines",
}
VERSION = re.compile(
    r"(?i)^\s*!?(file\.version|version\.(?:number|build)|simpack\.version)"
    r"\s*=\s*['\"]?([\w.-]{1,40})"
)
FIELD = re.compile(r"(?i)^\s*([\w.]+)\s*\(([^()!]*)\)\s*=\s*(.*)")
IDENT = re.compile(r"[\w$][\w$.:+-]{0,159}")


def source(profile: Profile, path: str, suffix: str) -> tuple[str, dict]:
    data = read_bytes(profile.model(path, suffix))
    text = decode(data)
    return text, {
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "evidence": "FILE_FACT",
        "support": "PARTIAL",
        "executed": False,
    }


def inspect_spck(profile: Profile, path: str) -> dict:
    text, result = source(profile, path, ".spck")
    objects = {kind: {} for kind in KINDS.values()}
    versions = {}
    truncated = set()

    def record(kind: str, name: str, line_no: int) -> None:
        if not IDENT.fullmatch(name):
            return
        if len(objects[kind]) < MAX_NAMES:
            objects[kind].setdefault(name, line_no)
        elif name not in objects[kind]:
            truncated.add(kind)

    for number, line in enumerate(text.splitlines(), 1):
        if m := VERSION.match(line):
            values = versions.setdefault(m[1].lower(), [])
            if m[2] not in values and len(values) < 8:
                values.append(m[2])
            continue
        if not (m := FIELD.match(line)):
            continue
        key, args, rhs = m.groups()
        key = key.lower()
        # SIMPACK attributes can have multiple numeric indices before the owner.
        owner = args.rsplit(",", 1)[-1].strip(" \t'\"")
        kind = KINDS.get(key.split(".")[0])
        if kind:
            record(kind, owner, number)
        if (key.endswith(".user.file") or key.startswith(("user.routine", "user_routine"))) and (
            rhs.split("!", 1)[0].strip(" \t'\"")
        ):
            record("user_routines", owner, number)
    return dict(
        result,
        version_clues=versions,
        version_status="observed_unconfirmed" if versions else "unknown",
        objects={k: [{"name": name, "line": line} for name, line in v.items()] for k, v in objects.items()},
        truncated=sorted(truncated),
    )


# Tokenize only what is needed for call sites. Skip literals, comments and
# common regular-expression literals so paths and strings never become calls.
JS_TOKEN = re.compile(
    r"(?P<space>\s+)|(?P<line>//[^\n]*)|(?P<block>/\*.*?(?:\*/|\Z))|"
    r"""(?P<string>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\x60(?:\\.|[^\x60\\])*\x60)|"""
    r"(?P<id>[^\W\d]\w*|\$[\w$]*)|(?P<other>.)",
    re.DOTALL,
)
JS_REGEX = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[a-z]*")
CONTROL = {
    "if",
    "else",
    "for",
    "while",
    "switch",
    "catch",
    "with",
    "return",
    "throw",
    "typeof",
    "delete",
    "void",
    "new",
    "function",
    "do",
    "case",
    "in",
    "instanceof",
}


def js_tokens(text: str):
    pos, line, last = 0, 1, ""
    while pos < len(text):
        if (
            text[pos] == "/"
            and last in ("", "=", "(", "[", ",", ":", "return", "!")
            and (not text.startswith(("//", "/*"), pos))
            and (regex := JS_REGEX.match(text, pos))
        ):
            pos = regex.end()
            last = "#"
            yield last, line, False
            continue
        match = JS_TOKEN.match(text, pos)
        token = match[0]
        if match.lastgroup not in ("space", "line", "block"):
            if token in ("'", '"', "\x60"):
                raise ToolError("unterminated_literal")
            last = "#" if match.lastgroup == "string" else token
            yield last, line, match.lastgroup == "id"
        line += token.count("\n")
        pos = match.end()


def inspect_sjs(profile: Profile, path: str) -> dict:
    text, result = source(profile, path, ".sjs")
    functions, calls = {}, {}
    counts = Counter()
    truncated = False
    previous, chain, start = "", "", 0
    declaration = False
    for token, number, identifier in js_tokens(text):
        if identifier:
            if previous == "." and chain:
                chain = (chain + "." + token)[-160:]
            else:
                chain, start = token[:160], number
            declaration = previous == "function"
        elif token != ".":
            if token == "(" and chain and chain not in CONTROL:
                target = functions if declaration else calls
                if chain in target or len(target) < MAX_NAMES:
                    target.setdefault(chain, start)
                    if not declaration:
                        counts[chain] += 1
                else:
                    truncated = True
            chain = ""
        previous = token
    return dict(
        result,
        functions=[{"name": k, "line": v} for k, v in functions.items()],
        calls=[{"name": k, "line": v, "count": counts[k]} for k, v in calls.items()],
        truncated=truncated,
    )
