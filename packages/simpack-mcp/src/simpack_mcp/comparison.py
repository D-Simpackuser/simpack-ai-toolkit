"""Three independent help lookups. Curated checks are separate from live evidence."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import PurePosixPath

from .catalog import (
    DB_ERRORS,
    ELEMENT,
    RESULT_ELEMENT,
    Catalog,
    Layout,
    database,
    element_code,
    has_version,
    layout,
    memory_index,
    page_ref,
    tokens,
)
from .config import VERSIONS, ToolError, ordinary

MAX_MATCHES = 16
SYMBOL = re.compile(r"\w+(?:\.\w+)*")
RELEASE = re.compile(r"\d+_\d+")

# Each entry points to a 2027 release note. Match the note ID as well as the
# family-qualified number, never an arbitrary occurrence of digits in a title.
ELEMENT_CHECKS = (
    (
        ("fe_095",),
        "general_friction",
        "复核 General Friction 的摩擦模型、平面或球面 Frd2 和输出通道。",
        ("12221_73266", "12221_73792"),
    ),
    (
        ("fe_198",),
        "rolling_contact",
        "区分早期 Cam Contact 与 Rolling Contact。复核柔性体、空心圆柱内接触和接触法向。",
        ("12221_70582", "12221_76060"),
    ),
    (
        ("fe_252", "fe_253", "fe_254"),
        "deprecated_contact",
        "2027 主页标明弃用。按发布说明评估 FE_074，先对齐物理假设、参数及输出。",
        ("14500_75449",),
    ),
    (("fe_244",), "deprecated_element", "复查 2027 主页的弃用声明。不可仅凭编号页仍存在判断支持状态。", ()),
    (("fe_069",), "dry_contact", "核对正文的弃用说明与 FE_077 干接触方法。标题未标注不能证明仍受支持。", ()),
    (("fe_088",), "bearing_contact_angle", "比较保持架转动时记录时变接触角与求解设置。", ("12308_75389",)),
    (("fe_242",), "axial_contact", "复核轴向接触模型和受力方向。", ("12311_66827",)),
    (("fe_204",), "gear_eigenvalues", "比较特征值前记录 Classic / New Solver 和版本修复。", ("12200_73511",)),
    (
        ("jt_094",),
        "joint_visibility",
        "复核属性可见性修复，不能从界面缺项推断模型参数缺失。",
        ("12201_76824",),
    ),
)


def symbol_candidates(symbol: str) -> dict[str, str]:
    """Consider a literal dotted property as well as optional namespace/class qualifiers."""
    parts = symbol.casefold().split(".")
    choices = {}
    for i in range(len(parts)):
        name, owner = ".".join(parts[i:]), "_1_1".join(parts[:i])
        choices[name] = owner
        if "." in name:
            choices[name.replace(".", "．")] = owner
    return choices


def declaration_rows(
    db: sqlite3.Connection, version: str, symbol: str, info: Layout | None = None
) -> list[dict]:
    """Use only the versioned T002 layout or our own QCH memory index."""
    choices = symbol_candidates(symbol)
    placeholders = ",".join("?" for _ in choices)
    key = "id" if info else "rowid"
    namespace = "AND d.namespace='vendor'" if info and info.namespace != "''" else ""
    digest_col = info.digest if info else "d.sha256"
    fields = {r[1].casefold() for r in db.execute("PRAGMA table_info(symbols)")}
    anchor_col = "s.anchor" if "anchor" in fields else "NULL"
    deprecated_col = "s.deprecated" if "deprecated" in fields else "NULL"
    rows = db.execute(
        f"""SELECT d.path, d.title, {digest_col}, {anchor_col}, {deprecated_col}, s.name
            FROM symbols s JOIN docs d ON d.{key}=s.doc_id
            WHERE d.version=? {namespace} AND s.name COLLATE NOCASE IN ({placeholders})
            ORDER BY d.path, 4 LIMIT 2048""",
        (version, *choices),
    )
    found = []
    for path, title, digest, anchor, deprecated, member in rows:
        owner = choices[member.casefold()]
        path = page_ref(str(path))
        stem = PurePosixPath(path).stem
        if owner and not re.search(r"(?:^class|^struct|_1_1)" + re.escape(owner) + "$", stem, re.IGNORECASE):
            continue
        if path == "external-page":
            continue
        found.append(
            {
                "path": path,
                "title": str(title or "")[:180],
                "anchor": anchor if re.fullmatch(r"[\w.-]{1,180}", str(anchor or "")) else None,
                "deprecated": bool(deprecated) if deprecated in (0, 1) else None,
                "source_sha256": digest if re.fullmatch("[0-9a-fA-F]{64}", str(digest)) else None,
            }
        )
        if len(found) > MAX_MATCHES:
            break
    return found


def declarations(catalog: Catalog, version: str, symbol: str, warnings: list) -> tuple[str, list] | None:
    path, legacy = catalog.fts_source(version)
    if path and not legacy:
        try:
            with closing(database(path)) as db:
                info = layout(db)
                if (
                    info.external
                    and has_version(db, info, version)
                    and db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='symbols'"
                    ).fetchone()
                ):
                    return "fts", declaration_rows(db, version, symbol, info)
        except DB_ERRORS:
            warnings.append("symbol_index_unavailable")
    if qch := catalog.profile.help_path(version):
        try:
            stat = ordinary(qch)
            db, skipped = memory_index(qch, stat.st_mtime_ns, stat.st_size, version)
            if skipped:
                warnings.append(f"skipped_pages={skipped}")
            return "qch", declaration_rows(db, version, symbol)
        except DB_ERRORS:
            warnings.append("qch_symbols_unavailable")
    return None


def snapshot(catalog: Catalog, query: str, code: str | None, version: str) -> dict:
    warnings = []
    symbol = query.removesuffix("()").replace("::", ".").replace("．", ".")
    exact = None
    if not code and symbol.casefold() != "node.js" and SYMBOL.fullmatch(symbol):
        exact = declarations(catalog, version, symbol, warnings)
    if exact and (
        exact[1] or RELEASE.fullmatch(query) or "." in symbol or symbol.casefold().startswith("spck_")
    ):
        backend, hits = exact
        kind = "release_note" if RELEASE.fullmatch(query) else "declaration"
    else:
        try:
            result = catalog.search(
                code or query, version, limit=MAX_MATCHES + 1, elements=bool(code), include_results=True
            )
        except ToolError as exc:
            return {
                "status": "unavailable",
                "backend": None,
                "match_kind": None,
                "results": [],
                "warnings": [*warnings, str(exc)],
                "truncated": False,
            }
        backend = result["backend"]
        warnings.extend(result["warnings"])
        kind = "element" if code else "text_candidate"
        hits = []
        for hit in result["results"]:
            if hit["path"] == "external-page":
                continue
            item = {key: value for key, value in hit.items() if key != "snippet"}
            item["path"] = item["path"].removeprefix("vendor/")
            hits.append(item)
        if not code and hits:
            warnings.append("text_hit_is_not_a_declaration")
    return {
        "status": "found" if hits else "not_found",
        "match_kind": kind,
        "backend": backend,
        "results": hits[:MAX_MATCHES],
        "truncated": len(hits) > MAX_MATCHES,
        "warnings": list(dict.fromkeys(warnings)),
    }


def changes(before: dict, after: dict) -> dict:
    """Compare only observed page sets and same-path digests, never infer binary compatibility."""
    if "unavailable" in (before["status"], after["status"]):
        return {"status": "incomplete"}
    if before["truncated"] or after["truncated"]:
        return {"status": "truncated"}
    if "text_candidate" in (before["match_kind"], after["match_kind"]):
        return {"status": "candidates_only"}
    old, new = ({r["path"]: r["source_sha256"] for r in side["results"]} for side in (before, after))
    shared = old.keys() & new.keys()
    known = {k for k in shared if old[k] and new[k]}
    different = {k for k in known if old[k] != new[k]}
    if not old and not new:
        status = "no_matches"
    elif old.keys() != new.keys():
        status = "different_paths"
    elif different:
        status = "different_page_bytes"
    elif shared - known:
        status = "unknown_page_bytes"
    else:
        status = "same_page_bytes"
    return {
        "status": status,
        "from_only": sorted(old.keys() - new.keys()),
        "to_only": sorted(new.keys() - old.keys()),
        "changed_pages": sorted(different),
        "unverified_pages": sorted(shared - known),
    }


def migration_checks(query: str, source: str, target: str, versions: dict) -> list[dict]:
    low, high = sorted((VERSIONS.index(source), VERSIONS.index(target)))
    original, destination = versions[source], versions[target]
    text = query.casefold().replace("::", ".").removesuffix("()")
    notices = []

    def advise(name: str, message: str, *anchors: str, year: str = "2027"):
        notices.append(
            {
                "id": name,
                "message": message,
                "evidence": "CURATED_CHECK",
                "references": [
                    {
                        "version": "2026.5" if year == "2025" else "2027",
                        "path": f"English/SpckRelHtml/{year}_relnotes.html",
                        "anchor": anchor,
                    }
                    for anchor in anchors
                ],
            }
        )

    if re.search(r"(?:fe_031|jt_031|uforce[_ -]?0*31\b|type[_ -]?0*31\b)", text):
        advise("family_031", "FE_031、JT_031 和用户入口 uforce31 必须分查。禁止用同号铰替代力元。")
        advise(
            "uforce31_isolation",
            "隔离原版、修订版和独立工程的三套 uforce31。逐套核对源码、参数、库和日志，严禁混用。",
        )
    if low == 0 < high and re.search(
        r"script|qsa|\.sjs|\bsjs\b|node\.?js|脚本|12206_6(?:7668|8612)|(?:model|page|chart|diagram)(?:\.|::)",
        text,
    ):
        advise(
            "node_js_scripting",
            "2026.5 和 2027 使用 Node.js。按宿主复核旧 QtScript/QSA 脚本、对象与方法。",
            "12206_67668",
            "12206_68612",
            year="2025",
        )
    if low == 0 < high and text == "jt_007":
        advise("rail_offset", "相对 2021x.6 检查参数 19 的沿轨位置偏置，再对齐里程、初始位置和方向。")
    if low < 2 == high:
        for codes, name, message, anchors in ELEMENT_CHECKS:
            if text in codes or text in anchors:
                advise(name, message, *anchors)
        if re.search(
            r"12200_72000|12196_74904|fe_(?:060|092|221)\b|units?|si.base|outputs?|filter|sbr|单位|输出", text
        ):
            advise(
                "output_units",
                "2027 部分输出改按 SI 基本单位写值。比较 legacy、通道数值和单位字符串，排除二次换算。",
                "12200_72000",
                "12196_74904",
            )
        if re.search(r"12208_74789|fbi|flex(?:ible)?[ _-]*bod|connections?|柔性体|边界", text):
            advise(
                "fbi_free_boundary",
                "2027 带 Connections 的柔性体默认 Free。复核显式边界、位移和代数方程。",
                "12208_74789",
            )
        if re.search(
            r"12228_72858|spck_|uforce|user[ _-]*routines?|\bur\b|\bnamed\b|\bclassic\b|用户子程序", text
        ):
            advise(
                "named_ur",
                "2027 默认 Named User Routines，Classic 已弃用。核对构建模式与实际绑定。",
                "12228_72858",
            )
        if text in ("spck_uf_marker2brf", "12228_75992"):
            advise(
                "marker_frame",
                "2027 该访问函数列入弃用组。先验证力矩参考点和移动标记点的坐标变换。",
                "12228_75992",
            )
        if text in ("page.addchart", "page.getchart", "chart.numseries", "12196_71120"):
            advise("post_charts", "复核 2027 Post 图表对象，在旧宿主中查同名声明及返回类型。", "12196_71120")
    if "unavailable" in (original["status"], destination["status"]):
        advise("incomplete_endpoints", "起点或终点缺少可读帮助。先检查版本挂载，无法据此判断功能增删。")
    elif original["status"] == "found" and destination["status"] == "not_found":
        advise("target_not_found", "目标版未命中。复核模块、别名、直接声明和发布说明，不能据此认定已删除。")
    elif original["status"] == "not_found" and destination["status"] == "found":
        advise("source_not_found", "起始版未命中。核对旧名称、继承关系与独立主页出现时间，不能直接视为新增。")
    if any(hit.get("deprecated") for hit in destination["results"]):
        advise("target_deprecated", "目标版索引含弃用声明，请在同版页面核对具体重载和替代接口。")
    return notices


def compare_versions(
    catalog: Catalog, code_or_symbol: str, from_version: str = "2021x.6", to_version: str = "2027"
) -> dict:
    query = code_or_symbol.strip()
    tokens(query)
    if query.isdecimal():
        raise ToolError("specify_element_family")
    if from_version not in VERSIONS or to_version not in VERSIONS:
        raise ToolError("invalid_version")
    code = (
        element_code(query, include_results=True)
        if ELEMENT.fullmatch(query) or RESULT_ELEMENT.fullmatch(query)
        else None
    )
    versions = {v: snapshot(catalog, query, code, v) for v in VERSIONS}
    before, after = versions[from_version], versions[to_version]
    notices = migration_checks(code or query, from_version, to_version, versions)
    return {
        "from_version": from_version,
        "to_version": to_version,
        "code": code,
        "evidence": "OFFICIAL_DOC",
        "versions": versions,
        "comparison": changes(before, after),
        "migration_warnings": notices,
        "warnings": [item["id"] for item in notices],
    }
