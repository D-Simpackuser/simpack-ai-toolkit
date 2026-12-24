"""Mode isolation, index lifecycle, source attribution and text-only coverage."""

import json
import os
from pathlib import Path

import pytest
from simpack_mcp.config import Profile, ToolError, load_profile
from simpack_mcp.personal import PersonalKB
from simpack_mcp.server import Session


def write(path: Path, data: str, encoding="utf-8"):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(data, encoding=encoding)
    return path


@pytest.fixture
def cache(tmp_path):
    root = tmp_path / "data"
    corpus = root / "lightweight_corpus"
    write(corpus / "source" / "demo.txt", "例子 轮轨接触 速度\n", "gb18030")
    write(corpus / "ONENOTE_PERSONAL" / "note.md", "知识 轮轨接触\n", "utf-16")
    write(root / "ONENOTE_PERSONAL" / "more.md", "知识 轮轨磨耗\n")
    write(root / "extracted_docs" / "paper.md", "文献 轮轨接触\n")
    write(root / "blog" / "section.tex", "文章 轮轨接触\n")
    write(root / "subtitles" / "course.srt", "1\n00:00:04,123 --> 00:00:05,000\n课程 轮轨接触\n")
    write(root / "unrelated" / "other.md", "privateoutside 轮轨")
    write(root / "onenote_inbox" / "draft.md", "privateoutside 轮轨")
    return root


@pytest.fixture
def kb(cache):
    service = PersonalKB(Profile(mode="local", cache_root=cache))
    yield service
    service.close()


@pytest.mark.parametrize(
    ("scope", "count"),
    [
        ("all", 6),
        ("lightweight_corpus", 1),
        ("docs", 1),
        ("extracted_docs", 1),
        ("ONENOTE_PERSONAL", 2),
        ("onenote", 2),
        ("blog", 1),
        ("subtitles", 1),
    ],
)
def test_chinese_scope_and_mount_privacy(kb, cache, scope, count):
    data = kb.search("轮轨", scope)
    assert data["backend"] == "memory_fts5" and data["evidence"] == "PERSONAL_METHOD"
    assert len(data["results"]) == count
    assert str(cache) not in str(data)
    assert all(not Path(x["path"]).is_absolute() and x["line"] >= 1 for x in data["results"])
    assert not kb.search("privateoutside")["results"]


def test_public_denied_before_discovery_even_if_manually_constructed(cache, monkeypatch):
    def forbidden(*args):
        pytest.fail("public mode probed personal storage")

    monkeypatch.setattr("simpack_mcp.personal.mounts", forbidden)
    for module in ("catalog", "config", "tutorials"):
        monkeypatch.setattr(f"simpack_mcp.{module}.available", forbidden)
    session = Session(
        Profile(cache_root=cache, tutorial_roots=(cache,), allowed_roots=(cache,), legacy_fts=cache)
    )
    result = session.call("simpack_search_personal_kb", {"query": "轮轨"})
    assert result == {"isError": True, "content": [{"type": "text", "text": "personal_kb_disabled"}]}
    assert session.personal.db is None
    for tool, args in [
        ("search_tutorials", {"query": "轮轨"}),
        ("inspect_spck", {"path": "a.spck"}),
        ("inspect_sjs", {"path": "a.sjs"}),
    ]:
        assert session.call("simpack_" + tool, args)["isError"]
    health = json.loads(session.call("simpack_health_check", {})["content"][0]["text"])
    assert health["cache"] == health["versions"]["2021x.6"]["fts"] == "unconfigured"
    assert health["model_roots"] == health["tutorial_roots"] == 0


def test_profile_snippets_cannot_enable_personal_in_public(tmp_path):
    config = tmp_path / "config.json"
    for data in (
        '{"mode":"public","personal_roots":{"blog":["abc"]}}',
        '{"mode":"public","mode":"local"}',
        '{"mode":"local","personal_roots":{"unknown":["abc"]}}',
        '{"mode":"local","personal_roots":{"blog":"abc"}}',
        '{"mode":"local","personal_roots":{"blog":["../escape"]}}',
    ):
        with pytest.raises(ToolError):
            load_profile(write(config, data))


def test_explicit_roots_replace_discovery(cache, tmp_path):
    path = tmp_path / "profile.json"
    data = {"mode": "local", "cache_root": "data", "personal_roots": {"blog": ["data/blog"]}}
    kb = PersonalKB(load_profile(write(path, json.dumps(data))))
    try:
        assert [r["scope"] for r in kb.search("轮轨")["results"]] == ["blog"]
        kb.profile.personal_roots = {}
        with pytest.raises(ToolError, match="no_personal_roots"):
            kb.search("轮轨")
        assert kb.db is None
    finally:
        kb.close()


def test_cache_invalidation_including_replacement_and_deletion(kb, cache, monkeypatch):
    from simpack_mcp import personal

    original = personal.read_checked
    reads = []

    def count_reads(path, maximum):
        reads.append(path)
        return original(path, maximum)

    monkeypatch.setattr(personal, "read_checked", count_reads)
    assert not kb.search("轮轨", "blog")["cache_hit"]
    assert len(reads) == 1
    assert kb.search("轮轨", "blog")["cache_hit"]
    assert len(reads) == 1
    kb.search("轮轨")
    assert len(reads) == 6
    assert kb.search("轨", "subtitles")["cache_hit"] and len(reads) == 6
    path = write(cache / "blog" / "section.tex", "更换 新内容")
    assert not kb.search("轮轨", "blog")["results"]
    assert kb.search("新内容", "blog")["results"]
    path.unlink()
    assert not kb.search("新内容", "blog")["results"]
    write(cache / "blog" / "added.md", "新内容")
    assert kb.search("新内容", "blog")["results"][0]["path"] == "added.md"
    kb.profile.mode = "public"
    with pytest.raises(ToolError, match="disabled"):
        kb.search("新内容")
    assert kb.db is None


def test_chunks_prefer_active_feed_and_keep_citation(kb, cache):
    root = cache / "extracted_docs"
    data = {
        "text": "传动系 torque 复查\nsecondary",
        "namespace": "personal",
        "unit": "slide",
        "start": 2,
        "end": 3,
        "chunk_id": "e" * 64 + "-00003",
        "relative_path": "hiddenmetadata",
    }
    write(
        root / "chunks.jsonl",
        "\n".join(
            [
                "invalid",
                json.dumps(data, ensure_ascii=False),
                json.dumps(dict(data, namespace="vendor", text="hiddenmetadata")),
            ]
        ),
    )
    write(root / "markdown" / "retired.md", "obsolete")
    result = kb.search("传动 tor", "extracted_docs")["results"]
    assert len(result) == 1 and result[0]["line"] == 2
    assert result[0]["location"] == {k: data[k] for k in ("unit", "start", "end", "chunk_id")}
    assert "hiddenmetadata" not in str(result)
    for term in ("obsolete", "hiddenmetadata"):
        assert not kb.search(term)["results"]


def test_caption_timing_ass_vtt_bilingual_and_duplicates(kb, cache):
    captions = cache / "subtitles"
    write(captions / "course.vtt", "WEBVTT\n\n00:00:04.123 --> 00:00:05.000\n课程 轮轨接触\n")
    write(captions / "more.ass", "Dialogue: 0,0:00:02.10,0:00:03.00,Default,,0,0,0,,{\\i1}刚度\\N演示")
    write(captions / "aligned.csv", "start,zh_text,en_text,source\n00:00:06.400,力矩,torque,ignoredmetadata")
    assert len(kb.search("课程")["results"]) == 1
    assert kb.search("课程")["results"][0]["time"] in ("00:00:04,123", "00:00:04.123")
    assert kb.search("刚度 演示")["results"][0]["time"] == "0:00:02.10"
    assert kb.search("力矩 torque")["results"][0]["time"] == "00:00:06.400"
    assert not kb.search("ignoredmetadata")["results"]


def test_sensitive_binary_and_nontext_sources_skipped(kb, cache):
    root = cache / "blog"
    for i, content in enumerate(
        [
            "sensitive " + "@" + "example",
            "sensitive " + "pass" + "word" + "=xxx",
            "sensitive " + str(cache / "private"),
            "sensitive " + "Bearer " + "test",
            "sensitive \x00binary",
        ]
    ):
        write(root / f"note{i}.md", content)
    for path in ["movie.mp4", "model.spck", "native.one", ".draft/note.md", "node_modules/third.md"]:
        write(root / path, "sensitive")
    data = kb.search("sensitive")
    assert not data["results"] and data["partial"]
    assert data["skipped"] >= 1


def test_workflow_tables_and_broken_caption_fields_are_not_passages(kb, cache):
    root = cache / "subtitles"
    write(root / "review.csv", "relative_source,Chinese,English,status\ninput,待核对,rejected,hold")
    write(root / "cues.tsv", "source\tzh_text\ten_text\nrejected\nrejected\t转动\trotation")
    assert not kb.search("rejected")["results"]
    assert [row["snippet"] for row in kb.search("转动")["results"]] == ["转动 rotation"]


def test_links_before_and_after_indexing(kb, cache, tmp_path):
    outer = tmp_path / "outside"
    private = write(outer / "private.txt", "externalnote")
    target = cache / "blog" / "section.tex"
    kb.search("文章")
    target.unlink()
    target.hardlink_to(private)
    link = cache / "blog" / "linked"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outer), str(link))
    else:
        link.symlink_to(outer, target_is_directory=True)
    assert not kb.search("externalnote")["results"]
    assert not kb.search("文章")["results"]
    assert kb.search("externalnote")["skipped"] >= 2


def test_bounded_lines_tokens_and_budget(kb, cache, monkeypatch):
    write(cache / "blog" / "long.md", "a" * 350 + " target " + "b" * 350)
    result = kb.search("target", limit=1)
    assert len(result["results"][0]["snippet"]) <= 180 and result["partial"]
    assert not kb.search('target" OR bogus*')["results"]
    with pytest.raises(ToolError):
        kb.search("!!!")
    monkeypatch.setattr("simpack_mcp.personal.MAX_ROWS", 1)
    kb.close()
    data = kb.search("轮轨")
    assert data["indexed_rows"] == 1 and data["partial"]


def test_unmounted_session_cannot_reuse_another_index(kb):
    kb.search("轮轨")
    with pytest.raises(ToolError, match="no_personal_roots"):
        PersonalKB(Profile(mode="local")).search("轮轨")


def test_same_size_same_time_replacement_never_returns_stale_hit(kb, cache, tmp_path):
    path = write(cache / "blog" / "copy.md", "before")
    initial = path.stat()
    assert kb.search("before")["results"]
    other = write(tmp_path / "replacement.md", "newval")
    os.utime(other, ns=(initial.st_atime_ns, initial.st_mtime_ns))
    other.replace(path)
    assert not kb.search("before")["results"]
    assert kb.search("newval")["results"][0]["path"] == "copy.md"


@pytest.mark.parametrize("explicit", [True, False])
def test_tutorial_overlap_retains_both_scopes_without_double_index(kb, cache, explicit):
    corpus = cache / "lightweight_corpus"
    nested = corpus / "course"
    write(nested / "lesson.srt", "练习 轮轨")
    roots = (cache / "blog", nested)
    if explicit:
        kb.profile.personal_roots = {
            "tutorials": roots,
            "blog": (cache / "blog",),
            "lightweight_corpus": (corpus,),
        }
    else:
        kb.profile.tutorial_roots = roots
    result = kb.search("轮轨", "tutorials")
    assert result["indexed_rows"] == result["files"] == 2
    assert {r["scope"] for r in result["results"]} == {"blog", "subtitles"}
    assert kb.search("文章", "blog")["cache_hit"]
    assert kb.search("练习", "subtitles")["results"]
    all_data = kb.search("轮轨")
    assert all_data["indexed_rows"] == all_data["files"] == (4 if explicit else 7)
    assert kb.search("轮轨", "tutorials")["results"] == result["results"]


def test_oversized_subtitle_does_not_mark_blog_as_incomplete(kb, cache):
    path = write(cache / "subtitles" / "extras.vtt", "")
    with path.open("wb") as out:
        out.truncate(4 * 1024**2 + 1)
    assert kb.search("轮轨", "subtitles")["skipped"] == 1
    assert not kb.search("轮轨", "blog")["partial"]
    assert kb.search("轮轨")["skipped"] == 1


def test_all_prefers_one_match_per_source_category_then_relevance(kb, cache):
    write(cache / "subtitles" / "more.txt", "\n".join(f"轮轨 {i}" for i in range(50)))
    write(cache / "blog" / "section.tex", "轮轨" + "说明 " * 300)
    expected = {"subtitles", "blog", "extracted_docs", "onenote", "lightweight_corpus"}
    assert kb.search("轮轨", "subtitles", 4)["results"]
    hits = kb.search("轮轨", limit=5)["results"]
    assert {row["scope"] for row in hits} == expected
    kb.close()
    assert kb.search("轮轨", limit=5)["results"] == hits
