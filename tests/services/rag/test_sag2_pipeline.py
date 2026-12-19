"""Unit and integration tests for the embedding-free SAG2 multi-hop RAG pipeline."""

from __future__ import annotations

from pathlib import Path
import zipfile

import pytest

from deeptutor.services.rag.factory import (
    SAG2_PROVIDER,
    get_pipeline,
    list_pipelines,
    normalize_provider_name,
    provider_uses_embedding_versions,
)
from deeptutor.services.rag.index_probe import has_ready_provider_index, inspect_kb_versions
from deeptutor.services.rag.linked_kb import provider_is_linkable
from deeptutor.services.rag.pipelines.sag2.config import SAG2Config
from deeptutor.services.rag.pipelines.sag2.pipeline import SAG2Pipeline


def _create_minimal_pptx(path: Path, slide_text: str) -> None:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        f"<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{slide_text}</a:t></a:r></a:p>"
        "</p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("ppt/slides/slide1.xml", xml)


def test_sag2_factory_and_provider_registration() -> None:
    assert normalize_provider_name("sag2") == SAG2_PROVIDER
    assert provider_uses_embedding_versions(SAG2_PROVIDER) is False
    assert provider_is_linkable(SAG2_PROVIDER) is True
    assert any(item["id"] == SAG2_PROVIDER for item in list_pipelines())


@pytest.mark.asyncio
async def test_sag2_zero_embedding_cjk_latex_and_document_scope(tmp_path: Path) -> None:
    kb_base = tmp_path / "kbs"
    docs = tmp_path / "docs"
    docs.mkdir()

    physics_doc = docs / "lenz_law.md"
    physics_doc.write_text(
        "# 电磁感应与楞次定律\n"
        "当磁通量先增后减时，感应电流方向在极值点发生反转，公式为 \\Phi = B \\cdot S。\n",
        encoding="utf-8",
    )
    math_doc = docs / "chain_rule.md"
    math_doc.write_text(
        "# 复合函数求导\n计算 \\sin(2x+1) 的导数必须先求外层导数再乘以内层导数。\n",
        encoding="utf-8",
    )
    pptx_doc = docs / "chem_slides.pptx"
    _create_minimal_pptx(pptx_doc, "化学平衡速率曲线 v正 与 v逆 随时间变化")

    pipeline = get_pipeline(
        SAG2_PROVIDER,
        kb_base_dir=str(kb_base),
        config=SAG2Config(mode="lexical"),
    )
    assert isinstance(pipeline, SAG2Pipeline)
    assert pipeline.supports_document_scope is True

    ok = await pipeline.initialize("stem_kb", [str(physics_doc), str(math_doc), str(pptx_doc)])
    assert ok is True
    assert has_ready_provider_index(kb_base / "stem_kb", SAG2_PROVIDER) is True

    versions = inspect_kb_versions(kb_base / "stem_kb", SAG2_PROVIDER)
    assert versions and versions[0]["doc_count"] == 3

    # CJK + LaTeX search
    res = await pipeline.search("楞次定律 磁通量 反转", "stem_kb")
    assert res["provider"] == SAG2_PROVIDER
    assert res["sources"]
    assert res["sources"][0]["file_name"] == "lenz_law.md"

    # PPTX slide text search
    chem_res = await pipeline.search("化学平衡 速率曲线", "stem_kb")
    assert chem_res["sources"]
    assert chem_res["sources"][0]["file_name"] == "chem_slides.pptx"

    # Strict document_keys pre-filtering must exclude physics_doc when scoped to math_doc
    scoped = await pipeline.search(
        "楞次定律 磁通量",
        "stem_kb",
        document_keys=["chain_rule.md"],
    )
    assert scoped["sources"] == []


@pytest.mark.asyncio
async def test_sag2_search_judge_expand_multihop(tmp_path: Path) -> None:
    kb_base = tmp_path / "kbs"
    docs = tmp_path / "docs"
    docs.mkdir()

    doc_a = docs / "part1_trigger.md"
    doc_a.write_text(
        "# 焦点弦面积简化思路\n"
        "遇到椭圆过焦点直线面积问题时，不要硬算弦长，请查阅『反设直线法』。\n",
        encoding="utf-8",
    )
    doc_b = docs / "part2_method.md"
    doc_b.write_text(
        "# 反设直线法\n"
        "设 x = my + c 联立椭圆方程，直接求 |y1 - y2| 避开根号，但必须单独检验水平线 y = 0。\n",
        encoding="utf-8",
    )

    async def fake_judge(query, candidates):
        assert candidates
        return {
            "selected_ids": [candidates[0].passage_id],
            "scores": {str(candidates[0].passage_id): 0.92},
            "bridge_terms": ["反设直线法"],
            "sufficient": False,
        }

    pipeline = SAG2Pipeline(
        kb_base_dir=str(kb_base),
        config=SAG2Config(mode="multi_hop", max_hops=2),
        decision_fn=fake_judge,
    )
    await pipeline.initialize("math_kb", [str(doc_a), str(doc_b)])

    result = await pipeline.search("焦点弦面积怎么避免硬算根号", "math_kb")
    assert result["sag2"]["hops_executed"] == 2
    assert result["sag2"]["judge_mode"] == "decision_model"
    returned_files = {item["file_name"] for item in result["sources"]}
    assert "part1_trigger.md" in returned_files
    assert "part2_method.md" in returned_files


@pytest.mark.asyncio
async def test_sag2_offline_fallback_when_judge_errors(tmp_path: Path) -> None:
    kb_base = tmp_path / "kbs"
    doc = tmp_path / "grammar.md"
    doc.write_text("Present perfect tense uses have/has + past participle.", encoding="utf-8")

    async def broken_judge(_query, _candidates):
        raise RuntimeError("offline network")

    pipeline = SAG2Pipeline(
        kb_base_dir=str(kb_base),
        config=SAG2Config(mode="hybrid"),
        decision_fn=broken_judge,
    )
    await pipeline.initialize("eng_kb", [str(doc)])

    result = await pipeline.search("present perfect past participle", "eng_kb")
    assert result["sources"]
    assert result["sag2"]["judge_mode"] == "lexical_fallback"


def test_kb_manager_ready_strips_embedding_metadata_for_sag2(tmp_path: Path) -> None:
    from deeptutor.knowledge.manager import KnowledgeBaseManager

    mgr = KnowledgeBaseManager(base_dir=str(tmp_path / "kbs"))
    mgr.config.setdefault("knowledge_bases", {})["sag2_notes"] = {
        "path": "sag2_notes",
        "rag_provider": "sag2",
        "status": "processing",
        "embedding_model": "stale-embed-v1",
        "embedding_dim": 1536,
        "embedding_signature": "deadbeef",
        "embedding_mismatch": True,
    }
    (tmp_path / "kbs" / "sag2_notes").mkdir(parents=True, exist_ok=True)

    mgr.update_kb_status("sag2_notes", "ready")
    entry = mgr.get_kb_entry("sag2_notes")
    assert entry is not None
    assert entry["status"] == "ready"
    for key in ("embedding_model", "embedding_dim", "embedding_signature", "embedding_mismatch"):
        assert key not in entry
