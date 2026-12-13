"""Multi-layer teaching orchestrator (Talker + Stage Dispatcher + Deep Thinker)."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable
from contextlib import suppress
import copy
from dataclasses import replace as dataclass_replace
import html as html_lib
import json
import logging
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from deeptutor.services.config.model_catalog import (
    get_model_catalog_service,
    get_realtime_voice_config,
)
from deeptutor.services.llm.config import get_llm_config
from deeptutor.services.llm.factory import complete_with_config
from deeptutor.services.model_selection.tasks import TaskKind, task_llm_scope

from .presets import resolve_preset_scene
from .protocol import StageSandboxAction, TurnPolicy, make_event

if TYPE_CHECKING:
    from .session import RealtimeVoiceSession

logger = logging.getLogger(__name__)

_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")
_HTML_BLOCK_RE = re.compile(r"```(?:html)?\s*([\s\S]*?)```", re.IGNORECASE)
_TEXT_LIKE_EXTS = {
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".tsv",
    ".json",
    ".yaml",
    ".yml",
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".html",
    ".tex",
}

_SUBJECT_KB_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "物理",
        re.compile(
            r"(物理|力学|受力|斜面|倾角|重力|分力|合力|分解|摩擦|弹力|支持力|牛顿|加速度|运动|位移|动量|机械能|电场|磁场|电路)"
        ),
    ),
    (
        "数学",
        re.compile(
            r"(数学|函数|单调|奇偶|复合函数|对勾|一次函数|二次函数|指数|对数|幂函数|三角函数|不等式|方程|集合|数列|立体几何)"
        ),
    ),
    (
        "化学",
        re.compile(
            r"(化学|原子|周期表|电子排布|核外电子|离子|氧化还原|物质的量|摩尔|元素|化学键|酸碱|电解质|有机)"
        ),
    ),
    (
        "英语",
        re.compile(
            r"(英语|单词|词汇|语法|完形|阅读|从句|非谓语|时态|语态|cloze|grammar|vocab)", re.I
        ),
    ),
    ("生物学", re.compile(r"(生物|细胞|光合|呼吸|基因|遗传|染色体|蛋白质|酶|生态)")),
    ("语文", re.compile(r"(语文|古诗|文言文|默写|修辞|散文|议论文)")),
    ("历史", re.compile(r"(历史|近代史|朝代|辛亥|工业革命|世界史)")),
    ("地理", re.compile(r"(地理|气候|洋流|大气|经纬|地貌|板块)")),
    ("思想政治", re.compile(r"(政治|哲学|唯物|辩证|经济生活)")),
)


_DEEP_THINKING_RE = re.compile(
    r"(求解|解方程|解不等式|解题|解出|求[一这该其]?[个道]|算出|计算|证明|推导|取值范围|最大值|最小值|最值|临界|加速度|摩擦因数|不等式|单调区间|为什么错|哪一步错|错在哪|变式|综合题|方程|是多少|多大)"
)
_NUMERIC_EXPR_RE = re.compile(r"(\d+\s*(°|度|N|kg|m/s|m/s²|rad|cm|m)\b|=|>=|<=|≥|≤)")


def infer_need_deep_thinking(text: str) -> bool:
    """Heuristically decide whether a learner question warrants Chain-of-Thought."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return False
    if _DEEP_THINKING_RE.search(cleaned):
        return True
    if _NUMERIC_EXPR_RE.search(cleaned) and any(
        kw in cleaned for kw in ("?", "？", "怎么", "多少", "吗", "多大", "几", "求", "算")
    ):
        return True
    return False


def resolve_effective_thinking(
    *,
    thinking_mode: str,
    requested: bool | None,
    text: str,
) -> bool:
    """Resolve whether the problem-solving model should enable Chain-of-Thought."""
    mode = str(thinking_mode or "auto").strip().lower()
    if mode == "on":
        return True
    if mode == "off":
        return False
    if requested is not None:
        return bool(requested)
    return infer_need_deep_thinking(text)


def match_subject(text: str) -> str | None:
    """Return the first matched curriculum subject name for ``text``, or None."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return None
    for subject, pattern in _SUBJECT_KB_PATTERNS:
        if pattern.search(cleaned):
            return subject
    return None


def _discover_ready_kb_dirs() -> dict[str, Path]:
    """Return ``{kb_name: kb_dir_path}`` for accessible ready knowledge bases."""
    ready: dict[str, Path] = {}
    candidate_roots: list[Path] = []
    with suppress(Exception):
        from deeptutor.config import DATA_DIR

        candidate_roots.append(Path(DATA_DIR) / "knowledge_bases")
    with suppress(Exception):
        import os

        dt_home = os.environ.get("DEEPTUTOR_HOME", "").strip()
        if dt_home:
            candidate_roots.append(Path(dt_home) / "data" / "knowledge_bases")

    seen_roots: set[Path] = set()
    for root in candidate_roots:
        try:
            resolved_root = root.resolve()
        except Exception:
            resolved_root = root
        if resolved_root in seen_roots or not root.is_dir():
            continue
        seen_roots.add(resolved_root)
        cfg_file = root / "kb_config.json"
        if cfg_file.is_file():
            with suppress(Exception):
                cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
                kbs = cfg.get("knowledge_bases") if isinstance(cfg, dict) else {}
                if isinstance(kbs, dict):
                    for name, meta in kbs.items():
                        if not isinstance(meta, dict):
                            continue
                        if meta.get("status") not in {None, "", "ready", "completed"}:
                            continue
                        sub = root / str(meta.get("path") or name)
                        if sub.is_dir():
                            ready.setdefault(str(name), sub)
    return ready


def infer_target_kbs(
    query_text: str,
    explicit_kbs: list[str] | None = None,
    subject_hint: str = "",
) -> list[str]:
    """Select explicit KBs first, or auto-match local subject textbook KBs by topic."""
    chosen: list[str] = []
    for k in explicit_kbs or []:
        cleaned = str(k or "").strip()
        if cleaned and cleaned not in chosen:
            chosen.append(cleaned)

    ready_map = _discover_ready_kb_dirs()
    combined = f"{subject_hint} {query_text}".strip()
    if subject_hint.strip() and subject_hint.strip() in ready_map:
        if subject_hint.strip() not in chosen:
            chosen.insert(0, subject_hint.strip())

    if not chosen and combined and ready_map:
        for kb_name, pattern in _SUBJECT_KB_PATTERNS:
            if kb_name in ready_map and pattern.search(combined):
                chosen.append(kb_name)
                if len(chosen) >= 2:
                    break
        if not chosen:
            for kb_name in ready_map:
                if kb_name in combined:
                    chosen.append(kb_name)
                    break
    return chosen[:2]


def _fast_local_kb_scan(kb_dir: Path, query: str, max_chars: int = 1400) -> str:
    """Fast zero-API lexical scan over local KB raw markdown / docstore JSON."""
    tokens = [
        tok
        for tok in re.findall(r"[\u4e00-\u9fff]{2,6}|[a-zA-Z0-9_]{3,}", query)
        if tok not in {"必修一", "讲解", "一下", "什么", "怎么", "可以", "关于", "老师", "教材"}
    ]
    if not tokens:
        tokens = [t for t in re.findall(r"[\u4e00-\u9fff]{2,4}", query)][:3]
    if not tokens or not kb_dir.is_dir():
        return ""

    candidate_files: list[Path] = []
    raw_dir = kb_dir / "raw"
    if raw_dir.is_dir():
        for ext in ("*.md", "*.txt"):
            candidate_files.extend(sorted(raw_dir.rglob(ext))[:12])
    for ver_dir in sorted(kb_dir.glob("version-*"), reverse=True)[:2]:
        for name in ("docstore.json", "kv_store_text_chunks.json"):
            fp = ver_dir / name
            if fp.is_file() and fp.stat().st_size <= 12 * 1024 * 1024:
                candidate_files.append(fp)

    best_blocks: list[tuple[int, str]] = []
    for fp in candidate_files[:8]:
        with suppress(Exception):
            if fp.suffix == ".json":
                data = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
                texts: list[str] = []
                if isinstance(data, dict):
                    docs = data.get("docstore/data") or data
                    if isinstance(docs, dict):
                        for item in list(docs.values())[:250]:
                            if isinstance(item, dict):
                                inner = item.get("__data__") or item
                                txt = str(
                                    (inner.get("text") if isinstance(inner, dict) else "")
                                    or item.get("content")
                                    or ""
                                )
                                if txt:
                                    texts.append(txt)
                for chunk in texts:
                    score = sum(2 if tok in chunk else 0 for tok in tokens)
                    if score > 0:
                        best_blocks.append((score, " ".join(chunk.split())[:460]))
            else:
                raw_txt = fp.read_text(encoding="utf-8", errors="replace")
                for para in re.split(r"\n{2,}", raw_txt)[:200]:
                    cleaned = " ".join(para.split()).strip()
                    if len(cleaned) < 24:
                        continue
                    score = sum(2 if tok in cleaned else 0 for tok in tokens)
                    if score > 0:
                        best_blocks.append((score, cleaned[:460]))
    if not best_blocks:
        return ""
    best_blocks.sort(key=lambda pair: pair[0], reverse=True)
    merged: list[str] = []
    total = 0
    for _, blk in best_blocks[:4]:
        if blk in merged:
            continue
        merged.append(blk)
        total += len(blk)
        if total >= max_chars:
            break
    return "\n".join(merged)[:max_chars]


def build_learner_profile_snippet(session: RealtimeVoiceSession | None = None) -> str:
    """Build a per-learner personalization snippet from journal, persona, custom note, and KBs."""
    lines: list[str] = []
    ui_settings: dict[str, Any] = {}
    if session is None or not getattr(session, "isolated_profile", False):
        with suppress(Exception):
            from deeptutor.services.settings.interface_settings import get_ui_settings

            ui_settings = get_ui_settings()

    with suppress(Exception):
        store = getattr(session, "learning_journal_store", None) if session is not None else None
        if store is None:
            from deeptutor.services.learning_journal import get_learning_journal_store

            store = get_learning_journal_store()
        journal = store.load()
        if not journal.is_empty():
            if not journal.mission.is_empty():
                topic = journal.mission.topic
                why = journal.mission.why
                lines.append(f"- 当前学习目标：{topic}{f'（{why}）' if why else ''}")
            if not journal.last_session.is_empty():
                if journal.last_session.next_focus:
                    lines.append(f"- 上次停在/待巩固：{journal.last_session.next_focus}")
                elif journal.last_session.summary:
                    lines.append(f"- 上次摘要：{journal.last_session.summary[:180]}")
            if journal.records:
                recent = [
                    f"{r.title or '记录'}：{r.insight[:100]}"
                    for r in reversed(journal.records[-4:])
                ]
                lines.append("- 最近学习记录：" + "；".join(recent))

    persona_name = str(
        (getattr(session, "persona_name", "") if session is not None else "")
        or ui_settings.get("voice_persona")
        or ""
    ).strip()
    if persona_name:
        with suppress(Exception):
            from deeptutor.services.persona.service import get_persona_service

            detail = get_persona_service().get_persona(persona_name)
            body = str(detail.content or "").strip()
            if body:
                lines.append(f"- 个人导师人设（{detail.name}）：{body[:480]}")

    custom_note = str(
        (getattr(session, "custom_instruction", "") if session is not None else "")
        or ui_settings.get("voice_custom_instruction")
        or ""
    ).strip()
    if custom_note:
        lines.append(f"- 学习者自定义偏好：{custom_note[:400]}")

    with suppress(Exception):
        ready_kbs = sorted(_discover_ready_kb_dirs().keys())
        if ready_kbs:
            lines.append(f"- 已挂载本地知识库：{'、'.join(ready_kbs)}")

    if session is None or not getattr(session, "isolated_profile", False):
        with suppress(Exception):
            from deeptutor.learning.construct.service import KnowledgeConstructService

            construct_svc = KnowledgeConstructService()
            promoted_models = [
                m
                for m in construct_svc.list_cards("models")
                if isinstance(m, dict) and m.get("status") in {"active", "promoted"}
            ][:3]
            if promoted_models:
                model_bits: list[str] = []
                for item in promoted_models:
                    title_m = str(item.get("title") or item.get("model_id") or "").strip()
                    cues = [str(c).strip() for c in (item.get("recognition_cues") or [])[:2] if c]
                    traps = [str(tr).strip() for tr in (item.get("common_traps") or [])[:2] if tr]
                    detail = title_m
                    if cues:
                        detail += f"[触发:{'/'.join(cues)}]"
                    if traps:
                        detail += f"[陷阱:{'/'.join(traps)}]"
                    if detail:
                        model_bits.append(detail)
                if model_bits:
                    lines.append("- 可复用解题模型卡：" + "；".join(model_bits))
            due_gaps = [
                g
                for g in construct_svc.list_cards("gaps")
                if isinstance(g, dict) and str(g.get("mastery") or "") != "demonstrated"
            ][:3]
            if due_gaps:
                gap_bits = [
                    f"{g.get('knowledge_id') or g.get('gap_id')}({str(g.get('observable_problem') or '')[:60]})"
                    for g in due_gaps
                ]
                lines.append("- 待巩固知识缺口：" + "；".join(gap_bits))

    text = "\n".join(lines).strip()
    return text[:1500]


def resolve_layer_summary(catalog: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Return active model summary for Layer 1 (Talker), Layer 2 (Dispatcher), Layer 3 (Thinker)."""
    cat = catalog if catalog is not None else get_model_catalog_service().load()
    rt = get_realtime_voice_config(cat)

    def _inspect_task_layer(kind: TaskKind) -> dict[str, Any]:
        try:
            with task_llm_scope(kind) as scoped_cfg:
                cfg = scoped_cfg or get_llm_config()
                return {
                    "configured": bool(str(cfg.model or "").strip()),
                    "binding": str(getattr(cfg, "binding", "") or "openai"),
                    "model": str(cfg.model or "").strip() or "unconfigured",
                    "scoped": scoped_cfg is not None,
                }
        except Exception:
            return {"configured": False, "binding": "", "model": "unconfigured", "scoped": False}

    return {
        "talker": {
            "configured": bool(rt.get("configured")),
            "provider": str(rt.get("provider") or "local_duplex"),
            "model": str(rt.get("model") or "local_duplex"),
            "voice": str(rt.get("voice") or ""),
        },
        "dispatcher": _inspect_task_layer(TaskKind.REALTIME_DISPATCHER),
        "thinker": _inspect_task_layer(TaskKind.REALTIME_THINKER),
    }


def build_image_stage_html(data_url: str, title: str) -> str:
    """Build a centered interactive image inspection whiteboard with point-click emission."""
    safe_title = html_lib.escape(title or "题目图片")
    safe_src = html_lib.escape(data_url, quote=True)
    return f"""<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<style>
  .img-scroll {{ width: 100%; height: 100%; overflow: auto; display: flex; align-items: center; justify-content: center; }}
  .canvas-wrap {{ position: relative; display: inline-block; transform-origin: center center; transition: transform 0.15s ease; }}
  img {{ display: block; max-width: min(860px, 84vw); max-height: calc(100vh - 150px); object-fit: contain; border-radius: 10px; cursor: crosshair; }}
  .pin {{ position: absolute; width: 16px; height: 16px; border-radius: 999px; border: 2.5px solid var(--dt-card, #fff); background: var(--dt-primary, #b0501e); box-shadow: 0 2px 8px rgba(0,0,0,0.28); transform: translate(-50%, -50%); pointer-events: none; display: none; }}
</style>
</head>
<body>
<div class="wb-shell">
  <header class="wb-header">
    <div class="wb-title-group">
      <span class="wb-kicker">看图讲题</span>
      <h1 class="wb-title">{safe_title}</h1>
    </div>
    <div class="wb-actions">
      <button type="button" id="zoom-out">缩小</button>
      <span class="wb-chip"><strong id="zoom-label">100%</strong></span>
      <button type="button" id="zoom-in">放大</button>
      <button type="button" id="zoom-reset">重置</button>
    </div>
  </header>
  <main class="wb-canvas">
    <div class="img-scroll">
      <div class="canvas-wrap" id="wrap">
        <img id="stage-img" src="{safe_src}" alt="{safe_title}" />
        <div class="pin" id="click-pin"></div>
      </div>
    </div>
  </main>
</div>
<script>
(function() {{
  var scale = 1;
  var wrap = document.getElementById("wrap");
  var label = document.getElementById("zoom-label");
  var img = document.getElementById("stage-img");
  var pin = document.getElementById("click-pin");
  function applyScale() {{
    wrap.style.transform = "scale(" + scale.toFixed(2) + ")";
    label.textContent = Math.round(scale * 100) + "%";
  }}
  document.getElementById("zoom-in").onclick = function() {{ scale = Math.min(2.4, scale + 0.2); applyScale(); }};
  document.getElementById("zoom-out").onclick = function() {{ scale = Math.max(0.6, scale - 0.2); applyScale(); }};
  document.getElementById("zoom-reset").onclick = function() {{ scale = 1; applyScale(); }};
  img.addEventListener("click", function(ev) {{
    var rect = img.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    var xPct = Number((((ev.clientX - rect.left) / rect.width) * 100).toFixed(1));
    var yPct = Number((((ev.clientY - rect.top) / rect.height) * 100).toFixed(1));
    pin.style.left = xPct + "%";
    pin.style.top = yPct + "%";
    pin.style.display = "block";
    window.stage && window.stage.emit("image_point_clicked", {{ x_pct: xPct, y_pct: yPct, title: "{safe_title}" }});
  }});
}})();
</script>
</body>
</html>"""


def build_document_stage_html(filename: str, extracted_text: str) -> str:
    """Build a clean interactive document reader board with clickable paragraphs."""
    safe_name = html_lib.escape(filename or "学习资料")
    raw_blocks = [b.strip() for b in re.split(r"\n{2,}", extracted_text or "") if b.strip()]
    if not raw_blocks and extracted_text.strip():
        raw_blocks = [extracted_text.strip()]
    blocks = raw_blocks[:40]
    rendered = []
    for idx, block in enumerate(blocks):
        escaped = html_lib.escape(block[:900])
        rendered.append(f'<button type="button" class="para" data-idx="{idx}">{escaped}</button>')
    if len(raw_blocks) > 40:
        rendered.append('<div class="more">后续内容已由后台深度思考模型索引，可直接语音提问…</div>')
    body_html = "\n".join(rendered) or '<div class="more">文档已加载，可直接提问。</div>'
    return f"""<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<style>
  .doc-scroll {{ width: 100%; max-width: 780px; height: 100%; overflow-y: auto; padding: 8px 12px; }}
  .para {{ display: block; width: 100%; height: auto; justify-content: flex-start; text-align: left; border: 1px solid transparent; background: transparent; padding: 10px 14px; margin-bottom: 6px; border-radius: 12px; font-size: 14px; line-height: 1.75; color: var(--dt-ink, #1c1816); white-space: pre-wrap; }}
  .para:hover {{ background: var(--dt-surface, #f5f2ea); border-color: var(--dt-border, #e6decc); }}
  .para.active {{ background: var(--dt-surface, #f5f2ea); border-color: var(--dt-primary, #b0501e); color: var(--dt-ink, #1c1816); }}
  .more {{ padding: 12px; font-size: 12.5px; color: var(--dt-muted, #6d645a); text-align: center; }}
</style>
</head>
<body>
<div class="wb-shell">
  <header class="wb-header">
    <div class="wb-title-group">
      <span class="wb-kicker">资料共读</span>
      <h1 class="wb-title">{safe_name}</h1>
    </div>
    <span class="wb-chip">点击任意段落即可聚焦提问</span>
  </header>
  <main class="wb-canvas">
    <div class="doc-scroll">
      {body_html}
    </div>
  </main>
</div>
<script>
(function() {{
  document.querySelectorAll(".para").forEach(function(btn) {{
    btn.addEventListener("click", function() {{
      document.querySelectorAll(".para.active").forEach(function(el) {{ el.classList.remove("active"); }});
      btn.classList.add("active");
      var idx = Number(btn.getAttribute("data-idx") || 0);
      var snippet = (btn.textContent || "").slice(0, 260);
      window.stage && window.stage.emit("doc_paragraph_selected", {{ index: idx, snippet: snippet }});
    }});
  }});
}})();
</script>
</body>
</html>"""


_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_HEADING_RE = re.compile(r"<h[1-3][^>]*>([\s\S]*?)</h[1-3]>", re.IGNORECASE)
_BUTTON_RE = re.compile(r"<button[^>]*>([\s\S]*?)</button>", re.IGNORECASE)
_RANGE_INPUT_RE = re.compile(r"<input\b[^>]*type=['\"]?range['\"]?[^>]*>", re.IGNORECASE)
_ATTR_RE = re.compile(r"([a-zA-Z0-9_-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))")


def _summarize_stage_html(html_str: str) -> dict[str, Any]:
    """Extract real visual elements & interactive controls from mounted HTML for Layer 1."""
    raw = str(html_str or "")
    lower = raw.lower()

    headings: list[str] = []
    for match in _HEADING_RE.findall(raw):
        cleaned = " ".join(_TAG_STRIP_RE.sub("", html_lib.unescape(match)).split())
        if cleaned and cleaned not in headings:
            headings.append(cleaned[:60])
        if len(headings) >= 4:
            break

    buttons: list[str] = []
    for match in _BUTTON_RE.findall(raw):
        cleaned = " ".join(_TAG_STRIP_RE.sub("", html_lib.unescape(match)).split())
        if cleaned and cleaned not in buttons:
            buttons.append(cleaned[:40])
        if len(buttons) >= 8:
            break

    sliders: list[dict[str, str]] = []
    for tag in _RANGE_INPUT_RE.findall(raw):
        attrs: dict[str, str] = {}
        for k, v1, v2, v3 in _ATTR_RE.findall(tag):
            attrs[k.lower()] = v1 or v2 or v3
        sliders.append(
            {
                "id": attrs.get("id") or attrs.get("name") or f"slider_{len(sliders) + 1}",
                "min": attrs.get("min", ""),
                "max": attrs.get("max", ""),
                "value": attrs.get("value", ""),
            }
        )
        if len(sliders) >= 6:
            break

    has_svg = "<svg" in lower
    has_canvas = "<canvas" in lower
    parts: list[str] = []
    if headings:
        parts.append(f"标题：{' / '.join(headings)}")
    graphics: list[str] = []
    if has_svg:
        graphics.append("SVG动态图示")
    if has_canvas:
        graphics.append("Canvas画布动画")
    if graphics:
        parts.append(f"图形：{'+'.join(graphics)}")
    if sliders:
        slider_desc = ", ".join(
            f"{s['id']}({s['min']}..{s['max']}, 当前={s['value']})"
            if s["min"] or s["max"]
            else s["id"]
            for s in sliders
        )
        parts.append(f"滑块：{slider_desc}")
    if buttons:
        parts.append(f"按钮：{' / '.join(buttons)}")

    summary_str = "；".join(parts) or "已挂载自定义白板页面"
    return {
        "headings": headings,
        "has_svg": has_svg,
        "has_canvas": has_canvas,
        "sliders": sliders,
        "buttons": buttons,
        "summary": summary_str,
        "summary_text": summary_str,
    }


def _validate_generated_stage_html(html_str: str) -> tuple[bool, str]:
    """Reject dead sliders or blank shells before mounting to the learner's screen."""
    raw = str(html_str or "").strip()
    lower = raw.lower()
    if not raw:
        return False, "HTML 为空"
    if "<svg" not in lower and "<canvas" not in lower and "wb-canvas" not in lower:
        return False, "缺少 SVG 或 Canvas 可视化画布"
    has_range = bool(_RANGE_INPUT_RE.search(raw))
    if has_range:
        if "<script" not in lower:
            return False, "包含滑块但缺少 <script> 交互重绘逻辑"
        if not any(
            kw in lower
            for kw in ("addeventlistener", "oninput", "onchange", "redraw", "update", "render")
        ):
            return False, "包含滑块但未绑定实时重绘事件"
    return True, ""


def _extract_html_fragment(raw: str) -> str:
    text = str(raw or "").strip()
    m = _HTML_BLOCK_RE.search(text)
    if m:
        text = m.group(1).strip()
    idx = text.lower().find("<!doctype")
    if idx < 0:
        idx = text.lower().find("<html")
    if idx < 0:
        idx = text.lower().find("<div")
    if idx >= 0:
        return text[idx:].strip()
    return ""


def _extract_json_dict(raw: str) -> dict[str, Any] | None:
    text = str(raw or "").strip()
    m = _JSON_BLOCK_RE.search(text)
    if not m:
        return None
    snippet = m.group(0)
    try:
        parsed = json.loads(snippet)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        with suppress(Exception):
            import json_repair

            repaired = json_repair.loads(snippet)
            if isinstance(repaired, dict):
                return repaired
        return None


class MultiLayerTeachingOrchestrator:
    """Coordinates Layer 2 (Stage Dispatcher) and Layer 3 (Deep Thinker + KB)."""

    def __init__(self) -> None:
        self._stage_seq = 0

    async def ingest_uploaded_media(
        self,
        session: RealtimeVoiceSession,
        *,
        filename: str,
        mime_type: str,
        raw_bytes: bytes,
        pin_to_stage: bool = True,
        source: str = "upload",
    ) -> dict[str, Any]:
        clean_name = str(filename or "untitled").strip() or "untitled"
        clean_mime = str(mime_type or "application/octet-stream").strip().lower()
        if clean_mime.startswith("image/"):
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            data_url = f"data:{clean_mime};base64,{b64}"
            item = {
                "kind": "image",
                "filename": clean_name,
                "mime_type": clean_mime,
                "data_url": data_url,
                "source": source,
            }
            session.media_items.append(item)
            if pin_to_stage:
                scene_id = f"media_img_{len(session.media_items)}"
                await session.emit_sandbox(
                    StageSandboxAction(
                        action="mount",
                        scene_id=scene_id,
                        html=build_image_stage_html(data_url, clean_name),
                    )
                )
            return {
                "kind": "image",
                "filename": clean_name,
                "mime_type": clean_mime,
                "b64_data": b64,
                "extracted_text": "",
                "attachment_record": {
                    "type": "image",
                    "filename": clean_name,
                    "mime_type": clean_mime,
                    "base64": b64,
                },
            }

        extracted_text = ""
        try:
            from deeptutor.utils.document_extractor import extract_text_from_bytes

            extracted_text = await asyncio.to_thread(extract_text_from_bytes, clean_name, raw_bytes)
        except Exception as exc:
            logger.info("Document extractor fallback for %s: %s", clean_name, exc)
            suffix = "." + clean_name.rsplit(".", 1)[-1].lower() if "." in clean_name else ""
            if suffix in _TEXT_LIKE_EXTS or clean_mime.startswith("text/"):
                extracted_text = raw_bytes.decode("utf-8", errors="replace")
            else:
                extracted_text = (
                    f"[文件 {clean_name}，大小 {len(raw_bytes)} 字节，无法自动提取文本]"
                )

        item = {
            "kind": "document",
            "filename": clean_name,
            "mime_type": clean_mime,
            "extracted_text": extracted_text[:24000],
            "source": source,
        }
        session.media_items.append(item)
        if pin_to_stage:
            scene_id = f"media_doc_{len(session.media_items)}"
            await session.emit_sandbox(
                StageSandboxAction(
                    action="mount",
                    scene_id=scene_id,
                    html=build_document_stage_html(clean_name, extracted_text),
                )
            )
        return {
            "kind": "document",
            "filename": clean_name,
            "mime_type": clean_mime,
            "b64_data": "",
            "extracted_text": extracted_text[:24000],
            "attachment_record": {
                "type": "document",
                "filename": clean_name,
                "mime_type": clean_mime,
                "extracted_text": extracted_text[:8000],
            },
        }

    async def orchestrate_teaching_step(
        self,
        session: RealtimeVoiceSession,
        *,
        topic: str,
        learner_question: str,
        goal: str = "",
        preferred_scene: str = "",
        enable_thinking: bool | None = None,
        stale_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Mount the central stage immediately without blocking on slow Layer 3 thinking."""
        thinker_task: asyncio.Task[dict[str, Any]] | None = None
        if enable_thinking is True:
            thinker_task = asyncio.create_task(
                self._run_deep_thinker(
                    session,
                    topic=topic,
                    learner_question=learner_question,
                    goal=goal,
                    enable_thinking=True,
                ),
                name=f"bg-thinker:{topic[:20]}",
            )

        stage_result = await self._run_stage_dispatcher(
            session,
            topic=topic,
            learner_question=learner_question,
            goal=goal,
            preferred_scene=preferred_scene,
            stale_check=stale_check,
        )

        thinker_result: dict[str, Any] = {
            "model": "on_demand",
            "thinking_used": False,
            "verified_points": "",
            "common_pitfall": "",
            "unlocked_hint_l1": "",
            "locked_hint_levels": 0,
            "talker_guidance": "",
            "kb_used": False,
            "matched_kbs": [],
            "kb_excerpt": "",
        }
        if thinker_task is not None:
            done, _ = await asyncio.wait({thinker_task}, timeout=0.6)
            if done:
                with suppress(Exception):
                    thinker_result = thinker_task.result()
            else:
                # Let Layer 3 finish asynchronously without delaying voice onset.
                async def _deliver_late_thinker(task: asyncio.Task[dict[str, Any]]) -> None:
                    try:
                        res = await task
                    except asyncio.CancelledError:
                        return
                    except Exception:  # noqa: BLE001
                        return
                    if session._closed or (stale_check is not None and stale_check()):
                        return
                    adapter = getattr(session, "_adapter", None)
                    if adapter is not None and hasattr(adapter, "inject_silent_context"):
                        vp = str(res.get("verified_points") or "").strip()
                        pit = str(res.get("common_pitfall") or "").strip()
                        if vp or pit:
                            note = f"[后台核验补充：{vp[:220]}{f'；易错点：{pit[:120]}' if pit else ''}]"
                            with suppress(Exception):
                                await adapter.inject_silent_context(session, note)

                bg = asyncio.create_task(_deliver_late_thinker(thinker_task))
                session._bg_stage_tasks.add(bg)
                bg.add_done_callback(session._bg_stage_tasks.discard)
                thinker_result["status"] = "running_in_background"

        stage_ok = bool(stage_result.get("mounted"))
        if stage_ok and len(session.hint_ladder) < 2:
            session.set_hint_ladder(
                [
                    f"L1: 先观察“{topic}”白板上的核心变量，试着拖动滑块看读数怎么变。",
                    "L2: 对比变量增大和减小时关键量的变化方向，找出转折点或临界位置。",
                    "L3: 把你观察到的趋势和对应关系用一句话总结出来。",
                ],
                unlock_level=1,
            )
            thinker_result.setdefault("unlocked_hint_l1", session.hint_ladder[0])
            if not thinker_result.get("unlocked_hint_l1"):
                thinker_result["unlocked_hint_l1"] = session.hint_ladder[0]
        payload: dict[str, Any] = {
            "ok": stage_ok,
            "mounted": stage_ok,
            "visual_summary": stage_result.get("visual_summary"),
            "stage": stage_result,
            "thinker": thinker_result,
        }
        if stage_result.get("superseded"):
            payload["superseded"] = True
        if not stage_ok and stage_result.get("error"):
            payload["error"] = stage_result["error"]
        return payload

    async def solve_problem(
        self,
        session: RealtimeVoiceSession,
        *,
        question: str,
        topic: str = "",
        enable_thinking: bool | None = None,
        include_variation: bool = False,
    ) -> dict[str, Any]:
        """Consult the problem-solving model without rebuilding the central stage."""
        clean_q = str(question or "").strip()
        clean_topic = str(topic or clean_q[:28] or "解题验算").strip()
        result = await self._run_deep_thinker(
            session,
            topic=clean_topic,
            learner_question=clean_q or clean_topic,
            goal=(
                "核验关键推导步骤、准备渐进式引导，并附带一道匹配当前学习者水平的同考点变式微测验（不提前剧透最终答案）"
                if include_variation
                else "核验关键推导步骤并准备渐进式引导（不提前剧透最终答案）"
            ),
            enable_thinking=enable_thinking,
            include_variation=include_variation,
        )
        return {"ok": True, **result}

    async def _run_stage_dispatcher(
        self,
        session: RealtimeVoiceSession,
        *,
        topic: str,
        learner_question: str,
        goal: str,
        preferred_scene: str,
        stale_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        preset_match = resolve_preset_scene(
            preferred_scene,
            topic=topic,
            learner_question=learner_question,
        )
        if preset_match is not None:
            if stale_check is not None and stale_check():
                return {
                    "mounted": False,
                    "superseded": True,
                    "scene_id": "",
                    "visual_summary": None,
                }
            canonical_scene_id, preset_html, controls = preset_match
            await session.emit_sandbox(
                StageSandboxAction(action="mount", scene_id=canonical_scene_id, html=preset_html)
            )
            await session._send_json(
                make_event(
                    "layer.activity",
                    layer="dispatcher",
                    model=f"preset:{canonical_scene_id}",
                    action="stage_mounted",
                    scene_id=canonical_scene_id,
                    topic=topic,
                )
            )
            return {
                "mounted": True,
                "scene_id": canonical_scene_id,
                "model": f"preset:{canonical_scene_id}",
                "controls": controls,
                "visual_summary": _summarize_stage_html(preset_html),
            }

        model_name = "unconfigured"
        generated_html = ""
        last_error = ""
        prompt = (
            f"教学主题：{topic}\n"
            f"学习者问题：{learner_question}\n"
            f"教学目标：{goal or '互动式直观讲解'}\n\n"
            "【高中课标范围约束】若问题属于高中必修/选修内容，必须紧扣中国高中新课标教材模型（例如高一数学必修一组合/复合函数使用分段函数、对勾函数 y=x+a/x、y=f(g(x))，严禁超纲画大学阻尼振荡或傅里叶级数）。\n"
            "请直接在回复正文中输出一个符合 **DeepTutor 学术编辑风白板 UI 规范** 的精炼单文件 HTML5 代码"
            "（以 `<!doctype html>` 开头，**严格控制在 135 行、5000 字符以内**，只输出 HTML 代码，不要解释文字，不要调用任何工具，不要读写本地文件）。\n\n"
            "【宿主已预注入统一白板样式表（严禁重写 body/背景/按钮/滑块样式）】\n"
            '必须严格使用以下三区骨架（`<svg>` 直接作为 `<main class="wb-canvas">` 子元素并写明 `viewBox="0 0 720 400" width="720" height="400"`，零嵌套塌缩 div、零纵向滚动条）：\n'
            "```html\n"
            '<div class="wb-shell">\n'
            '  <header class="wb-header">\n'
            '    <div class="wb-title-group"><span class="wb-kicker">学科标签</span><h1 class="wb-title">简洁标题</h1></div>\n'
            '    <div class="wb-metrics"><span class="wb-chip">公式/读数 <output id="out-1">...</output></span></div>\n'
            "  </header>\n"
            '  <main class="wb-canvas">\n'
            '    <svg id="stage-svg" viewBox="0 0 720 400" width="720" height="400" xmlns="http://www.w3.org/2000/svg">...</svg>\n'
            "  </main>\n"
            '  <footer class="wb-dock">\n'
            '    <div class="wb-sliders"><div class="wb-ctrl"><label for="angle">倾角 <var>θ</var></label><input id="angle" type="range" min="10" max="60" value="30"><output id="angle-val">30°</output></div></div>\n'
            '    <div class="wb-actions"><button type="button" id="play-btn" class="wb-btn-primary">▶ 播放演示</button><button type="button" id="reset-btn">↺ 复位</button></div>\n'
            "  </footer>\n"
            "</div>\n"
            "```\n"
            "【克制学术视觉与交互铁律】\n"
            '1. 主文字与公式必须用 `fill="var(--dt-ink)"`，次要说明用 `fill="var(--dt-muted)"`，坐标轴/辅助虚线用 `stroke="var(--v-axis)"`，结构填充用 `var(--v-gray-fill)`；严禁硬编码 `#000`/`#333`/`#fff`/`black`/`white`；语义彩色严格用 `var(--v-coral)`、`var(--v-blue)`、`var(--v-teal)`、`var(--v-amber)`、`var(--v-purple)`；\n'
            "2. 多条曲线/矢量同图时，每条曲线标题必须与该曲线 `stroke` 使用完全相同的语义色变量并紧靠曲线；\n"
            "3. SVG 坐标严格落在 `x=24..696, y=24..376` 安全区内，带 `<defs><marker>` 矢量箭头，物理装置必须画具象轮廓（斜面楔块+物块、悬挂横梁+绳结+重物、带轮小车等），受力分解满足精确三角正交几何关系；\n"
            "4. **每个核心自变量必须提供带清晰中文 `<label>` 和 `<output>` 实时读数的 `<input type=\"range\">`，并绑定 `input` 事件实时重绘 SVG 与 `<output>` 读数**，在 `change` 事件调用 `window.stage && window.stage.emit('control_changed', {...})`（首次初始化绘制严禁调用 `stage.emit`）；严禁外部 CDN。"
        )
        system_prompt = (
            "你是 DeepTutor Layer 2 学术编辑风互动白板生成器。严格套用 `.wb-shell` / `.wb-header` / `.wb-canvas` / `.wb-dock` "
            "与 `var(--v-*)` 色板，确保每个滑块都绑定 `input` 实时重绘 SVG，直接输出精炼（<=135行）单文件 HTML。"
        )

        with task_llm_scope(TaskKind.REALTIME_DISPATCHER) as scoped_cfg:
            cfg = scoped_cfg or get_llm_config()
            if not str(cfg.model or "").strip():
                last_error = "未配置 Layer 2 白板生成模型，请在设置中配置 LLM 模型。"
            else:
                candidates = [cfg]
                binding_lower = str(getattr(cfg, "binding", "") or "").lower()
                if (
                    binding_lower == "gemini"
                    and str(cfg.model or "").strip() != "gemini-3.5-flash-lite"
                ):
                    fallback_cfg = copy.copy(cfg)
                    fallback_cfg.model = "gemini-3.5-flash-lite"
                    candidates.append(fallback_cfg)
                elif (
                    binding_lower == "codebuddy"
                    and str(cfg.model or "").strip() != "glm-5.3-flashx"
                ):
                    fallback_cfg = copy.copy(cfg)
                    fallback_cfg.model = "glm-5.3-flashx"
                    candidates.append(fallback_cfg)

                for candidate in candidates:
                    model_name = str(candidate.model or "").strip()
                    await session._send_json(
                        make_event(
                            "layer.activity",
                            layer="dispatcher",
                            model=model_name,
                            action="building_stage",
                            topic=topic,
                        )
                    )
                    try:
                        raw = await asyncio.wait_for(
                            complete_with_config(
                                candidate,
                                prompt=prompt,
                                system_prompt=system_prompt,
                                max_retries=0,
                            ),
                            timeout=22.0,
                        )
                        extracted = _extract_html_fragment(raw)
                        valid, reason = _validate_generated_stage_html(extracted)
                        if valid:
                            generated_html = extracted
                            last_error = ""
                            break
                        last_error = f"模型 {model_name} 生成的白板未通过交互校验：{reason}"
                    except Exception as exc:
                        last_error = str(exc) or exc.__class__.__name__
                        logger.warning(
                            "Layer 2 stage dispatcher failed (%s): %s", model_name, last_error
                        )

        if not generated_html:
            err_msg = last_error or "白板生成失败"
            await session._send_json(
                make_event("error", detail=f"中央白板生成失败（{model_name}）：{err_msg}")
            )
            await session._send_json(
                make_event(
                    "layer.activity",
                    layer="dispatcher",
                    model=model_name,
                    action="stage_failed",
                    error=err_msg,
                )
            )
            return {
                "mounted": False,
                "scene_id": "",
                "model": model_name,
                "error": err_msg,
                "visual_summary": None,
            }

        if stale_check is not None and stale_check():
            return {
                "mounted": False,
                "superseded": True,
                "scene_id": "",
                "model": model_name,
                "visual_summary": None,
            }

        self._stage_seq += 1
        scene_id = f"stage_{self._stage_seq}_{uuid4().hex[:6]}"
        visual_summary = _summarize_stage_html(generated_html)
        await session.emit_sandbox(
            StageSandboxAction(action="mount", scene_id=scene_id, html=generated_html)
        )
        await session._send_json(
            make_event(
                "layer.activity",
                layer="dispatcher",
                model=model_name,
                action="stage_mounted",
                scene_id=scene_id,
                topic=topic,
            )
        )
        return {
            "mounted": True,
            "scene_id": scene_id,
            "model": model_name,
            "visual_summary": visual_summary,
        }

    async def _run_deep_thinker(
        self,
        session: RealtimeVoiceSession,
        *,
        topic: str,
        learner_question: str,
        goal: str,
        enable_thinking: bool | None = None,
        include_variation: bool = False,
    ) -> dict[str, Any]:
        use_cot = resolve_effective_thinking(
            thinking_mode=getattr(session, "thinking_mode", "auto"),
            requested=enable_thinking,
            text=f"{topic} {learner_question}",
        )
        media_context = ""
        doc_snippets = [
            f"[{m['filename']}]\n{m.get('extracted_text', '')[:3000]}"
            for m in session.media_items[-3:]
            if m.get("kind") == "document" and m.get("extracted_text")
        ]
        if doc_snippets:
            media_context = "\n\n[已上传资料摘录]\n" + "\n---\n".join(doc_snippets)

        kb_info = await self.search_textbook_kb(
            session,
            query=f"{topic} {learner_question}".strip(),
        )
        kb_context = (
            f"\n\n[本地教材知识库检索参考]\n{kb_info['snippets']}" if kb_info["snippets"] else ""
        )
        model_name = "structured_fallback"
        parsed: dict[str, Any] | None = None

        try:
            with task_llm_scope(TaskKind.REALTIME_THINKER) as scoped_cfg:
                cfg = scoped_cfg
                if cfg is None:
                    with task_llm_scope(TaskKind.REALTIME_DISPATCHER) as disp_cfg:
                        cfg = disp_cfg or get_llm_config()
                if str(cfg.model or "").strip():
                    model_name = str(cfg.model)
                    await session._send_json(
                        make_event(
                            "layer.activity",
                            layer="thinker",
                            model=model_name,
                            action="reasoning_cot" if use_cot else "reasoning_fast",
                            thinking=use_cot,
                        )
                    )
                    variation_fields = (
                        '  "variation_question": "一道紧扣学习者当前水平与知识库范围的同考点简短口头变式练习题干",\n'
                        '  "variation_answer_locked": "变式题的标准答案与关键一步（仅供老师核对，切勿提前剧透）",\n'
                        if include_variation
                        else ""
                    )
                    prompt = (
                        f"主题：{topic}\n"
                        f"学生问题：{learner_question}\n"
                        f"引导目标：{goal or '苏格拉底式分步引导'}\n"
                        f"{media_context}{kb_context}\n\n"
                        "【课标边界要求】严格依据上述教材知识库与中国高中对应模块课标范围回答（严禁举超出该学段的大学专业超纲例子，如高一必修一函数禁止举阻尼振荡/傅里叶级数）。\n"
                        "请作为 DeepTutor Layer 3 解题与教学法大脑，严格输出 JSON：\n"
                        "{\n"
                        '  "verified_points": "教材范围内严谨知识点、关键计算验证与核心公式摘要",\n'
                        '  "common_pitfall": "学生常见易错点",\n'
                        '  "hint_ladder": ["L1: 观察切入点", "L2: 核心方法提示", "L3: 半步关键提示", "L4: 完整结论"],\n'
                        '  "talker_guidance": "给实时语音前台的当前引导建议（切勿剧透 L4 答案）",\n'
                        f"{variation_fields}"
                        '  "recommended_pause_grace_ms": 1600\n'
                        "}"
                    )
                    effective_cfg = dataclass_replace(
                        cfg,
                        reasoning_effort="medium" if use_cot else None,
                    )
                    try:
                        raw = await asyncio.wait_for(
                            complete_with_config(
                                effective_cfg,
                                prompt=prompt,
                                system_prompt="你是严谨的高中学科解题与教学法模型。直接在回复正文输出合法 JSON，不要调用任何工具、不要读写本地文件。",
                                max_retries=0,
                            ),
                            timeout=26.0 if use_cot else 14.0,
                        )
                    except Exception:
                        if not use_cot:
                            raise
                        # Fallback for gateways that reject reasoning_effort: run inline scratchpad CoT
                        fallback_cfg = dataclass_replace(cfg, reasoning_effort=None)
                        scratch_prompt = prompt.replace(
                            '  "verified_points":',
                            '  "scratchpad": "先写出关键公式推导与数值验算草稿",\n  "verified_points":',
                        )
                        raw = await asyncio.wait_for(
                            complete_with_config(
                                fallback_cfg,
                                prompt=scratch_prompt,
                                system_prompt="你是严谨的高中学科解题与教学法模型。先在 scratchpad 推导验算，再输出合法 JSON，不要调用任何工具。",
                                max_retries=0,
                            ),
                            timeout=22.0,
                        )
                    parsed = _extract_json_dict(raw)
        except Exception as exc:
            logger.debug("Layer 3 thinker fallback (%s): %s", model_name, exc)

        hints = [
            str(h).strip() for h in ((parsed or {}).get("hint_ladder") or []) if str(h).strip()
        ]
        if len(hints) < 2:
            hints = [
                f"L1: 先看“{topic}”中最核心的已知条件或变化量。",
                "L2: 试着把目标量写成已知量的关系式，或先代一个简单数值观察。",
                "L3: 注意符号方向与边界条件，再往前推半步。",
                "L4: 结合完整关系式验证最终结论。",
            ]

        session.set_hint_ladder(hints, unlock_level=1)
        grace_ms = max(
            650, min(4000, int((parsed or {}).get("recommended_pause_grace_ms") or 1600))
        )
        await session.apply_turn_policy(
            TurnPolicy(
                pause_grace_ms=grace_ms,
                allow_proactive_hint=True,
                scaffolding_level=1,
                reason="layer3_thinker_guided",
            )
        )
        await session._send_json(
            make_event(
                "layer.activity",
                layer="thinker",
                model=model_name,
                action="hints_prepared",
                levels=len(hints),
                thinking=use_cot,
            )
        )
        result_payload: dict[str, Any] = {
            "model": model_name,
            "thinking_used": use_cot,
            "verified_points": str((parsed or {}).get("verified_points") or ""),
            "common_pitfall": str((parsed or {}).get("common_pitfall") or ""),
            "unlocked_hint_l1": hints[0],
            "locked_hint_levels": len(hints) - 1,
            "talker_guidance": str(
                (parsed or {}).get("talker_guidance")
                or f"先用 L1 提示引导学生观察，不要直接泄露完整答案：{hints[0]}"
            ),
            "kb_used": bool(kb_info["snippets"]),
            "matched_kbs": kb_info["matched_kbs"],
            "kb_excerpt": kb_info["snippets"][:900],
        }
        if include_variation:
            result_payload["variation_question"] = str(
                (parsed or {}).get("variation_question") or ""
            )
            result_payload["variation_answer_locked"] = str(
                (parsed or {}).get("variation_answer_locked") or ""
            )
        return result_payload

    async def search_textbook_kb(
        self,
        session: RealtimeVoiceSession,
        *,
        query: str,
        subject_hint: str = "",
    ) -> dict[str, Any]:
        """Search real DeepTutor RAG knowledge bases (with auto subject matching & local fallback)."""
        cleaned_q = str(query or "").strip()
        if not cleaned_q:
            return {"ok": False, "matched_kbs": [], "snippets": ""}

        target_kbs = infer_target_kbs(
            cleaned_q,
            explicit_kbs=session.knowledge_bases,
            subject_hint=subject_hint,
        )
        if not target_kbs:
            return {"ok": True, "matched_kbs": [], "snippets": ""}

        ready_dirs = _discover_ready_kb_dirs()
        snippets: list[str] = []
        for kb_name in target_kbs[:2]:
            chunk_text = ""
            with suppress(Exception):
                from deeptutor.tools.rag_tool import rag_search

                kb_base = str(ready_dirs[kb_name].parent) if kb_name in ready_dirs else None
                res = await asyncio.wait_for(
                    rag_search(
                        query=cleaned_q,
                        kb_name=kb_name,
                        kb_base_dir=kb_base,
                    ),
                    timeout=7.5,
                )
                if (
                    isinstance(res, dict)
                    and not res.get("error_type")
                    and not res.get("needs_reindex")
                ):
                    ans = str(res.get("answer") or res.get("content") or "").strip()
                    if ans:
                        chunk_text = ans[:1500]
            if not chunk_text and kb_name in ready_dirs:
                chunk_text = await asyncio.to_thread(
                    _fast_local_kb_scan, ready_dirs[kb_name], cleaned_q, 1400
                )
            if chunk_text:
                snippets.append(f"【{kb_name}教材知识库】\n{chunk_text}")

        return {
            "ok": True,
            "matched_kbs": target_kbs,
            "snippets": "\n\n".join(snippets),
        }


__all__ = [
    "MultiLayerTeachingOrchestrator",
    "build_document_stage_html",
    "build_image_stage_html",
    "build_learner_profile_snippet",
    "infer_need_deep_thinking",
    "infer_target_kbs",
    "match_subject",
    "resolve_effective_thinking",
    "resolve_layer_summary",
]
