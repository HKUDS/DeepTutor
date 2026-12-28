"""Tests for the Obsidian knowledge capability: vault ops, hooks, tools, exclusivity."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deeptutor.agents._shared.tool_composition import ToolMountFlags, compose_enabled_tools
from deeptutor.capabilities import any_exclusive_capability_active
from deeptutor.capabilities.obsidian import OBSIDIAN_TOOL_NAMES, ObsidianCapability
from deeptutor.capabilities.obsidian import binding as obsidian_binding
from deeptutor.capabilities.obsidian import vault as V
from deeptutor.capabilities.obsidian.tools import (
    ObsidianAppendTool,
    ObsidianBacklinksTool,
    ObsidianReadTool,
    ObsidianSearchTool,
)
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.registry.tool_registry import get_tool_registry


def _seed_vault(root: Path) -> None:
    (root / "notes").mkdir(parents=True, exist_ok=True)
    (root / ".obsidian").mkdir(exist_ok=True)
    (root / ".obsidian" / "app.json").write_text("{}", encoding="utf-8")
    (root / "notes" / "Photosynthesis.md").write_text(
        "---\ntags: [biology]\nstatus: draft\n---\n"
        "# Photosynthesis\nConverts light. See [[Chlorophyll]] and #biology.\n",
        encoding="utf-8",
    )
    (root / "Chlorophyll.md").write_text("# Chlorophyll\nGreen pigment.\n", encoding="utf-8")
    (root / "Index.md").write_text("Map: [[Photosynthesis]] is key.\n", encoding="utf-8")


# ---- vault operations (pure) -------------------------------------------------


def test_vault_read_parses_frontmatter_and_body(tmp_path: Path) -> None:
    _seed_vault(tmp_path)
    note = V.read_note(tmp_path, "Photosynthesis")
    assert note["frontmatter"] == {"tags": ["biology"], "status": "draft"}
    assert note["body"].startswith("# Photosynthesis")
    assert note["path"] == "notes/Photosynthesis.md"


def test_vault_search_and_list_skip_internal_dirs(tmp_path: Path) -> None:
    _seed_vault(tmp_path)
    assert [h["path"] for h in V.search_notes(tmp_path, "light")] == ["notes/Photosynthesis.md"]
    assert all(".obsidian" not in p for p in V.list_notes(tmp_path))


def test_vault_search_survives_undecodable_note(tmp_path: Path) -> None:
    # Issue #915: one undecodable byte must not abort the whole vault search.
    _seed_vault(tmp_path)
    (tmp_path / "broken.md").write_bytes(b"hello \xe5\xaa world\n")
    assert [h["path"] for h in V.search_notes(tmp_path, "light")] == ["notes/Photosynthesis.md"]


def test_vault_read_tolerates_undecodable_bytes(tmp_path: Path) -> None:
    # Issue #915: read_note should degrade (replacement char) instead of raising.
    (tmp_path / "broken.md").write_bytes(b"# title\nhello \xe5\xaa world\n")
    note = V.read_note(tmp_path, "broken")
    assert "\ufffd" in note["body"]


def test_vault_scans_survive_undecodable_note(tmp_path: Path) -> None:
    # Issue #915: backlinks and tag collection iterate the same files.
    _seed_vault(tmp_path)
    (tmp_path / "broken.md").write_bytes(b"hello \xe5\xaa world\n")
    assert [b["path"] for b in V.backlinks(tmp_path, "Photosynthesis")] == ["Index.md"]
    assert {row["tag"] for row in V.collect_tags(tmp_path)} == {"biology"}


def test_vault_links_and_backlinks_follow_wikilinks(tmp_path: Path) -> None:
    _seed_vault(tmp_path)
    assert V.outgoing_links(tmp_path, "Photosynthesis") == ["Chlorophyll"]
    assert [b["path"] for b in V.backlinks(tmp_path, "Photosynthesis")] == ["Index.md"]


def test_vault_tags_ranked_by_count(tmp_path: Path) -> None:
    _seed_vault(tmp_path)
    tags = {row["tag"]: row["count"] for row in V.collect_tags(tmp_path)}
    assert tags["biology"] == 2  # frontmatter list + inline #biology


def test_vault_tags_keep_non_ascii_inline_tags_whole(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("Notes #café #机器学习 #résumé/日本 end\n", encoding="utf-8")
    tags = {row["tag"] for row in V.collect_tags(tmp_path)}
    assert tags == {"café", "机器学习", "résumé/日本"}


def test_vault_tags_ignore_numeric_only_hashtags(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("Fixes #123 and #2024-05 but tagged #y2024\n", encoding="utf-8")
    assert {row["tag"] for row in V.collect_tags(tmp_path)} == {"y2024"}


def test_vault_tags_need_a_leading_word_character(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("Run #-flag or open #/root then #ok\n", encoding="utf-8")
    assert {row["tag"] for row in V.collect_tags(tmp_path)} == {"ok"}


def test_vault_tags_keep_emoji_in_inline_tags(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("Ship it #emoji🚀 and #🚀ideas now #🚀\n", encoding="utf-8")
    tags = {row["tag"] for row in V.collect_tags(tmp_path)}
    assert tags == {"emoji🚀", "🚀ideas", "🚀"}


def test_vault_tags_end_at_sentence_punctuation(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text(
        'Is it #one? Yes #two, then #three. (see #four) say #five" #six; #seven: #eight!\n',
        encoding="utf-8",
    )
    tags = {row["tag"] for row in V.collect_tags(tmp_path)}
    assert tags == {"one", "two", "three", "four", "five", "six", "seven", "eight"}


def test_vault_tags_end_at_markdown_formatting(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text(
        "*see #one* ~~old #two~~ ==hi #three== `run #four` \u201cquoted #five\u201d\n| #six| x |\n",
        encoding="utf-8",
    )
    tags = {row["tag"] for row in V.collect_tags(tmp_path)}
    assert tags == {"one", "two", "three", "four", "five", "six"}


def test_vault_tags_end_at_cjk_and_full_width_punctuation(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text(
        "今天学了 #机器学习。\n标签 #深度学习（重要）\n问 #问题？ 答 #答案、好\n", encoding="utf-8"
    )
    tags = {row["tag"] for row in V.collect_tags(tmp_path)}
    assert tags == {"机器学习", "深度学习", "问题", "答案"}


def test_vault_tags_stop_at_a_second_hash_and_ignore_numeric_paths(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("See #alpha#beta, #2024/05 and #2024/q3\n", encoding="utf-8")
    assert {row["tag"] for row in V.collect_tags(tmp_path)} == {"alpha", "2024/q3"}


def test_vault_string_frontmatter_tags_yield_no_empty_tag(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text('---\ntags: ", alpha,, beta ,"\n---\nbody\n', encoding="utf-8")
    assert {row["tag"] for row in V.collect_tags(tmp_path)} == {"alpha", "beta"}


def test_vault_tags_split_string_frontmatter_tags(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("---\ntags: alpha, beta\n---\nbody\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("---\ntags: beta gamma\n---\nbody\n", encoding="utf-8")
    tags = {row["tag"]: row["count"] for row in V.collect_tags(tmp_path)}
    assert tags == {"alpha": 1, "beta": 2, "gamma": 1}


def test_vault_writes_are_additive(tmp_path: Path) -> None:
    _seed_vault(tmp_path)
    created = V.create_note(
        tmp_path, "Summaries/Light.md", "body [[Photosynthesis]]", {"tags": ["s"]}
    )
    assert created == "Summaries/Light.md"
    with pytest.raises(V.VaultError):
        V.create_note(tmp_path, "Summaries/Light.md", "dup")  # no overwrite
    V.append_note(tmp_path, "Chlorophyll", "extra line")
    assert "extra line" in (tmp_path / "Chlorophyll.md").read_text(encoding="utf-8")
    V.set_property(tmp_path, "Chlorophyll", "reviewed", "yes")
    assert V.read_note(tmp_path, "Chlorophyll")["frontmatter"]["reviewed"] == "yes"


def _set_property(root: Path, note: str, key: str, value) -> str:
    path = root / "note.md"
    path.write_text(note, encoding="utf-8")
    V.set_property(root, "note", key, value)
    return path.read_text(encoding="utf-8")


def test_set_property_leaves_the_other_properties_alone(tmp_path: Path) -> None:
    note = (
        "---\n"
        "# class log\n"
        "start: 12:30\n"
        "zip: 01234\n"
        "version: 1.10  # keep the zero\n"
        "country: NO\n"
        "link: [[Photosynthesis]]\n"
        "status: draft\n"
        "tags: [a, b]\n"
        "---\n"
        "# Title\n\nstatus: not a property\n"
    )
    assert _set_property(tmp_path, note, "status", "done") == note.replace(
        "status: draft", "status: done"
    )
    assert _set_property(tmp_path, note, "reviewed", True) == note.replace(
        "tags: [a, b]\n", "tags: [a, b]\nreviewed: true\n"
    )


def test_set_property_works_when_another_property_is_invalid_yaml(tmp_path: Path) -> None:
    note = "---\ntitle: Lecture 3: Graphs\nstatus: draft\n---\nbody\n"
    assert _set_property(tmp_path, note, "status", "done") == note.replace("draft", "done")


@pytest.mark.parametrize(
    "old",
    [
        "tags:\n  - a\n  - b",
        "tags:\n- a\n- b",
        "tags: [a,\n  b]",
        "tags: |\n  first\n\n  second",
        "'tags': a",
        "tags:",
    ],
    ids=["indented-list", "list", "flow-list", "block-text", "quoted-key", "empty"],
)
def test_set_property_replaces_the_whole_old_value(tmp_path: Path, old: str) -> None:
    note = f"---\nid: 1\n{old}\ntags-old: x\n---\nbody\n"
    assert _set_property(tmp_path, note, "tags", ["c"]) == (
        "---\nid: 1\ntags:\n- c\ntags-old: x\n---\nbody\n"
    )


def test_set_property_rewrites_a_block_it_cannot_edit_in_place(tmp_path: Path) -> None:
    note = "---\nid: 1\ntags:\n# the first one\n- a\n- b\n---\nbody\n"
    assert _set_property(tmp_path, note, "tags", ["c"]) == ("---\nid: 1\ntags:\n- c\n---\nbody\n")


@pytest.mark.parametrize("note", ["just text\n", "", "---\n\n---\nbody\n"])
def test_set_property_adds_frontmatter_when_there_is_none(tmp_path: Path, note: str) -> None:
    _set_property(tmp_path, note, "status", "done")
    assert V.read_note(tmp_path, "note")["frontmatter"] == {"status": "done"}


def test_vault_refuses_path_traversal(tmp_path: Path) -> None:
    _seed_vault(tmp_path)
    with pytest.raises(V.VaultError):
        V.create_note(tmp_path, "../escape.md", "x")


# ---- capability hooks --------------------------------------------------------


def _bind(monkeypatch, vault_path: str, name: str = "myvault") -> None:
    """Make ``resolve_kb_metadata`` report ``name`` as an Obsidian vault."""
    monkeypatch.setattr(
        "deeptutor.multi_user.knowledge_access.resolve_kb_metadata",
        lambda ref: (
            {"name": ref, "type": "obsidian", "vault_path": vault_path}
            if ref == name
            else {"name": ref, "type": None}
        ),
    )


def test_capability_inactive_without_obsidian_kb(monkeypatch, tmp_path: Path) -> None:
    _bind(monkeypatch, str(tmp_path))
    cap = ObsidianCapability()
    ctx = UnifiedContext(user_message="hi", knowledge_bases=["plain-kb"])
    assert cap.is_active(ctx) is False
    assert cap.system_block(ctx, language="en", prompts={}) is None


def test_capability_active_injects_vault_path(monkeypatch, tmp_path: Path) -> None:
    _bind(monkeypatch, str(tmp_path))
    cap = ObsidianCapability()
    ctx = UnifiedContext(user_message="hi", knowledge_bases=["myvault"])
    assert cap.is_active(ctx) is True
    assert tuple(cap.owned_tools) == OBSIDIAN_TOOL_NAMES
    # vault path injected for obsidian tools, even overwriting a forged value...
    assert cap.augment_kwargs("obsidian_read", {}, ctx)["_vault_path"] == str(tmp_path)
    assert cap.augment_kwargs("obsidian_read", {"_vault_path": "/etc"}, ctx)["_vault_path"] == str(
        tmp_path
    )
    # ...but never for a non-obsidian tool.
    assert "_vault_path" not in cap.augment_kwargs("rag", {}, ctx)
    block = cap.system_block(ctx, language="en", prompts={})
    assert block is not None and "{vault_name}" not in block.content
    assert "myvault" not in block.content
    snapshot = cap.runtime_snapshot(ctx, language="en", prompts={})
    assert snapshot is not None and snapshot.name == "obsidian_vault"
    assert "myvault" in snapshot.content


def test_binding_resolved_once_and_cached(monkeypatch, tmp_path: Path) -> None:
    calls = {"n": 0}

    def fake(ref):
        calls["n"] += 1
        return {"name": ref, "type": "obsidian", "vault_path": str(tmp_path)}

    monkeypatch.setattr("deeptutor.multi_user.knowledge_access.resolve_kb_metadata", fake)
    ctx = UnifiedContext(user_message="hi", knowledge_bases=["v"])
    obsidian_binding.vault_for_turn(ctx)
    obsidian_binding.vault_for_turn(ctx)
    assert calls["n"] == 1  # second call hits the per-turn cache


# ---- tools -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tools_fail_without_vault_path() -> None:
    res = await ObsidianSearchTool().execute(query="x")
    assert res.success is False and "vault" in res.content.lower()


@pytest.mark.asyncio
async def test_tools_round_trip_against_vault(tmp_path: Path) -> None:
    _seed_vault(tmp_path)
    vp = str(tmp_path)
    hits = json.loads((await ObsidianSearchTool().execute(query="light", _vault_path=vp)).content)
    assert hits["count"] == 1
    read = json.loads(
        (await ObsidianReadTool().execute(note="Photosynthesis", _vault_path=vp)).content
    )
    assert read["frontmatter"]["status"] == "draft"
    back = json.loads(
        (await ObsidianBacklinksTool().execute(note="Photosynthesis", _vault_path=vp)).content
    )
    assert back["backlinks"][0]["path"] == "Index.md"
    appended = await ObsidianAppendTool().execute(
        note="Chlorophyll", content="line", _vault_path=vp
    )
    assert appended.success and json.loads(appended.content)["status"] == "appended"


@pytest.mark.asyncio
async def test_read_missing_note_is_graceful(tmp_path: Path) -> None:
    res = await ObsidianReadTool().execute(note="Nope", _vault_path=str(tmp_path))
    assert res.success is False  # VaultError surfaced as a clean failure


@pytest.mark.asyncio
async def test_read_note_with_date_frontmatter(tmp_path: Path) -> None:
    # Issue #914: unquoted YAML dates parse to datetime.date, which json.dumps
    # cannot serialize without default=str — obsidian_read must not crash.
    (tmp_path / "dated.md").write_text(
        "---\ntype: item-bank\ncreated: 2026-08-11\n---\n\n# Body\n\ntext\n",
        encoding="utf-8",
    )
    res = await ObsidianReadTool().execute(note="dated.md", _vault_path=str(tmp_path))
    assert res.success is True
    payload = json.loads(res.content)
    assert payload["frontmatter"]["created"] == "2026-08-11"


# ---- exclusivity & registry --------------------------------------------------


def test_exclusive_compose_drops_builtins_but_keeps_coexisting_rag() -> None:
    # Issue #650: an exclusive capability drops chat built-ins / composer
    # toggles, but the KB built-ins coexist when has_kb is set — co-selected
    # LlamaIndex KBs the capability does not own stay searchable, enumerable,
    # and frontier-expandable. Other flags (code/memory) stay dropped.
    composed = compose_enabled_tools(
        registry=get_tool_registry(),
        requested_tools=["web_search", "reason"],
        optional_whitelist=["web_search", "reason"],
        mount_flags=ToolMountFlags(has_kb=True, has_exec=True, has_memory=True),
        capability_owned=["obsidian_search", "obsidian_read"],
        exclusive=True,
    )
    assert set(composed) == {
        "workspace_list",
        "workspace_read",
        "workspace_search",
        "workspace_present",
        "write_note",
        "search_notes",
        "obsidian_search",
        "obsidian_read",
        "rag",
        "kb_files",
        "knowledge_frontier",
        "ask_user",
    }


def test_exclusive_compose_pure_vault_mounts_no_rag() -> None:
    # No coexisting KBs (has_kb=False) → pure vault turn, rag stays off.
    composed = compose_enabled_tools(
        registry=get_tool_registry(),
        requested_tools=["web_search"],
        optional_whitelist=["web_search"],
        mount_flags=ToolMountFlags(has_kb=False),
        capability_owned=["obsidian_search", "obsidian_read"],
        exclusive=True,
    )
    assert set(composed) == {
        "workspace_list",
        "workspace_read",
        "workspace_search",
        "workspace_present",
        "write_note",
        "search_notes",
        "obsidian_search",
        "obsidian_read",
        "ask_user",
    }


def test_registry_flags_obsidian_turn_as_exclusive(monkeypatch, tmp_path: Path) -> None:
    _bind(monkeypatch, str(tmp_path))
    obsidian_turn = UnifiedContext(user_message="hi", knowledge_bases=["myvault"])
    plain_turn = UnifiedContext(user_message="hi", knowledge_bases=["plain-kb"])
    assert any_exclusive_capability_active(obsidian_turn) is True
    assert any_exclusive_capability_active(plain_turn) is False


def test_owned_kbs_reports_only_vault_refs(monkeypatch, tmp_path: Path) -> None:
    # Issue #650: the capability owns only the vault; a co-selected LlamaIndex KB
    # must NOT be reported as owned (so it keeps its rag surface).
    _bind(monkeypatch, str(tmp_path))  # only "myvault" resolves as obsidian
    cap = ObsidianCapability()
    ctx = UnifiedContext(user_message="hi", knowledge_bases=["myvault", "kb-plain"])
    assert cap.owned_kbs(ctx) == {"myvault"}


def test_obsidian_vault_refs_enumerates_every_selected_vault(monkeypatch, tmp_path: Path) -> None:
    def fake(ref):
        if ref in {"vaultA", "vaultB"}:
            return {"name": ref, "type": "obsidian", "vault_path": str(tmp_path)}
        return {"name": ref, "type": None}

    monkeypatch.setattr("deeptutor.multi_user.knowledge_access.resolve_kb_metadata", fake)
    ctx = UnifiedContext(user_message="hi", knowledge_bases=["vaultA", "kb1", "vaultB"])
    assert obsidian_binding.obsidian_vault_refs(ctx) == {"vaultA", "vaultB"}


# ---- failures must be legible, and must not corrupt the vault ----------------


def _write_undecodable(root: Path, name: str = "broken.md") -> Path:
    path = root / name
    path.write_bytes(b"hello \xe5\xaa world\n")
    return path


def test_vault_refuses_to_rewrite_an_undecodable_note(tmp_path: Path) -> None:
    """Lenient reads have a strict counterpart: a read-modify-write must not
    launder undecodable bytes into U+FFFD, and must say so as a VaultError so
    the tool layer can explain it instead of failing opaquely."""
    path = _write_undecodable(tmp_path)
    original = path.read_bytes()

    for operation in (
        lambda: V.append_note(tmp_path, "broken", "more"),
        lambda: V.set_property(tmp_path, "broken", "status", "draft"),
    ):
        with pytest.raises(V.VaultError, match="not valid UTF-8"):
            operation()

    assert path.read_bytes() == original


@pytest.mark.asyncio
async def test_append_to_undecodable_note_explains_itself(tmp_path: Path) -> None:
    """The model gets a message it can act on, not an unknown error."""
    _write_undecodable(tmp_path)

    res = await ObsidianAppendTool().execute(
        note="broken.md", content="x", _vault_path=str(tmp_path)
    )

    assert res.success is False
    assert "not valid UTF-8" in res.content and "encoding" in res.content


@pytest.mark.asyncio
async def test_datetime_frontmatter_serialises_as_iso(tmp_path: Path) -> None:
    """A YAML timestamp is a datetime; str() would render it with a space."""
    (tmp_path / "stamped.md").write_text(
        "---\ncreated: 2026-08-11 09:30:00\n---\n\nbody\n", encoding="utf-8"
    )

    res = await ObsidianReadTool().execute(note="stamped.md", _vault_path=str(tmp_path))

    assert json.loads(res.content)["frontmatter"]["created"] == "2026-08-11T09:30:00"


@pytest.mark.asyncio
async def test_unexpected_tool_failure_names_its_cause(tmp_path: Path, monkeypatch) -> None:
    """Issue #914: a non-VaultError escaping the tool left the model with
    "An unknown error occurred" and nothing to act on."""

    def boom(*_args, **_kwargs):
        raise RuntimeError("disk went away")

    monkeypatch.setattr(V, "read_note", boom)

    res = await ObsidianReadTool().execute(note="whatever", _vault_path=str(tmp_path))

    assert res.success is False
    assert "RuntimeError" in res.content and "disk went away" in res.content
