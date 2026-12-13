"""Platform-agnostic voice capabilities built on DeepTutor's ``BaseTool`` protocol."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
import json
import time
from typing import TYPE_CHECKING, Any, Literal

from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult

from .presets import PRESET_SCENES
from .protocol import StageOverlayAction, StageSandboxAction, TurnPolicy, make_event

if TYPE_CHECKING:
    from .session import RealtimeVoiceSession

LatencyClass = Literal["fast", "slow"]
BargeInPolicy = Literal["keep", "cancel"]
ResultSpeechPolicy = Literal["always", "silent_if_spoke"]

_JSON_TYPE_TO_GEMINI = {
    "string": "STRING",
    "number": "NUMBER",
    "integer": "INTEGER",
    "boolean": "BOOLEAN",
    "array": "ARRAY",
    "object": "OBJECT",
}


@dataclass(frozen=True, slots=True)
class VoiceCapabilityMeta:
    """Voice runtime scheduling and cancellation metadata for a capability."""

    latency_class: LatencyClass = "fast"
    on_barge_in: BargeInPolicy = "cancel"
    snapshot: bool = False
    freshness_s: float = 75.0
    result_speech: ResultSpeechPolicy = "always"


@dataclass(slots=True)
class VoiceTaskSnapshot:
    """Frozen causal context captured when a slow capability starts."""

    gen: int
    topic: str = ""
    started_ts: float = field(default_factory=time.monotonic)
    recent_context: str = ""


class VoiceCapabilityTool(BaseTool):
    """Base class for voice-ready capabilities sharing one schema and executor."""

    voice_meta: VoiceCapabilityMeta = VoiceCapabilityMeta()

    async def execute_voice(
        self,
        args: dict[str, Any],
        session: RealtimeVoiceSession,
        *,
        snapshot: VoiceTaskSnapshot | None = None,
    ) -> dict[str, Any]:
        """Run this capability for ``session`` and return structured JSON-safe payload."""
        raise NotImplementedError

    async def execute(self, **kwargs: Any) -> ToolResult:
        session = kwargs.pop("session", None)
        snapshot = kwargs.pop("snapshot", None)
        if session is None:
            return ToolResult(
                content="Voice capability requires an active RealtimeVoiceSession.",
                success=False,
                metadata={"ok": False, "error": "missing_session"},
            )
        payload = await self.execute_voice(kwargs, session, snapshot=snapshot)
        ok = bool(payload.get("ok", True))
        return ToolResult(
            content=json.dumps(payload, ensure_ascii=False, default=str),
            metadata=payload,
            success=ok,
        )


class DispatchTeachingStageTool(VoiceCapabilityTool):
    voice_meta = VoiceCapabilityMeta(
        latency_class="slow",
        on_barge_in="keep",
        snapshot=True,
        freshness_s=75.0,
        result_speech="always",
    )

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="dispatch_teaching_stage",
            description=(
                "构建或切换画面正中央的互动教学白板（含高标准物理/数学内置动态实验台与 Layer 2 自定义实验白板）。"
                "此工具采用非阻塞异步执行：若需要自定义建板，先说一两句引入或轻松热身问题；"
                "白板挂载完成后结果自动送达，再结合 operate_stage_control 边动滑块边讲解。"
            ),
            parameters=[
                ToolParameter(
                    name="topic",
                    type="string",
                    description="当前讲解主题，例如 斜面受力分析、原子结构与元素周期表、函数图像变换",
                    required=True,
                ),
                ToolParameter(
                    name="learner_question",
                    type="string",
                    description="学生提出的具体问题、卡壳点或实验诉求",
                    required=True,
                ),
                ToolParameter(
                    name="goal",
                    type="string",
                    description="这一步想达成的直观演示或引导目标",
                    required=False,
                ),
                ToolParameter(
                    name="preferred_scene",
                    type="string",
                    description=(
                        "场景选择（严禁混淆物理斜面与数学斜率！）："
                        "physics_inclined_plane（物理斜面受力与重力正交分解） | "
                        "physics_vector_tie（共点力平衡/领带悬挂） | "
                        "math_function_family（函数家族、对勾函数与复合函数图像） | "
                        "math_linear_slope（仅限数学一次函数 y=kx 斜率） | "
                        "english_cloze_stage（英语语境填空） | "
                        "free_board（空白自由白板） | "
                        "custom（其余任意学科/知识点，由后台动态生成可交互 HTML5/SVG 实验板）"
                    ),
                    required=False,
                ),
                ToolParameter(
                    name="enable_thinking",
                    type="boolean",
                    description="是否同时后台启动深度解题思考（默认 false，基础概念演示传 false 秒回）",
                    required=False,
                ),
            ],
        )

    async def execute_voice(
        self,
        args: dict[str, Any],
        session: RealtimeVoiceSession,
        *,
        snapshot: VoiceTaskSnapshot | None = None,
    ) -> dict[str, Any]:
        session._stage_build_gen += 1
        gen = session._stage_build_gen
        started_ts = snapshot.started_ts if snapshot is not None else time.monotonic()
        topic = str(args.get("topic") or "概念讲解")
        learner_q = str(args.get("learner_question") or topic)
        goal = str(args.get("goal") or "")
        preferred_scene = str(args.get("preferred_scene") or "")
        raw_et = args.get("enable_thinking")
        orch_kwargs: dict[str, Any] = {
            "topic": topic,
            "learner_question": learner_q,
            "goal": goal,
            "preferred_scene": preferred_scene,
        }
        if raw_et is not None:
            orch_kwargs["enable_thinking"] = bool(raw_et)

        def _is_stale() -> bool:
            if session._closed or session._stage_build_gen != gen:
                return True
            return (time.monotonic() - started_ts) > self.voice_meta.freshness_s

        result = await session.orchestrator.orchestrate_teaching_step(
            session,
            stale_check=_is_stale,
            **orch_kwargs,
        )
        if _is_stale():
            return {"ok": False, "superseded": True, "mounted": False, "topic": topic}

        if result.get("mounted"):
            # Brief yield so the browser iframe reports its real DOM controls & readouts
            await asyncio.sleep(0.32)

        result["live_stage"] = session.stage.describe_live_stage()
        if result.get("mounted"):
            result["next_step_guidance"] = (
                "新互动白板已成功显示在屏幕正中央。请结合当前授课风格引导学生观察白板，"
                "调用 operate_stage_control（如 sweep_slider 明确传 from_value/to_value）边动白板边讲解；"
                "若附带 handoff_prompt，务必亲口说出动手挑战。"
            )
        return result


class OperateStageControlTool(VoiceCapabilityTool):
    voice_meta = VoiceCapabilityMeta(
        latency_class="fast",
        on_barge_in="cancel",
        snapshot=False,
        result_speech="silent_if_spoke",
    )

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="operate_stage_control",
            description=(
                "主动操控正中央白板上的真实控件与视觉焦点："
                "平滑扫动滑块（sweep_slider，首选）、设置精确数值（set_value）、点击按钮（click）"
                "或高亮元素/矢量（highlight_element）。可附带 callout_label 标注和 handoff_prompt 动手挑战；"
                "注意 handoff_prompt 只是屏幕字条，填写后你必须在语音里亲口把挑战说给学生听。"
            ),
            parameters=[
                ToolParameter(
                    name="operation",
                    type="string",
                    description="操控类型：sweep_slider | set_value | click | highlight_element",
                    required=True,
                ),
                ToolParameter(
                    name="target",
                    type="string",
                    description="目标控件 ID、中文标签或按钮文字，例如 angle-slider、倾角、proton-slider、播放",
                    required=True,
                ),
                ToolParameter(
                    name="value",
                    type="number",
                    description="operation=set_value 时的具体数值（例如 45）",
                    required=False,
                ),
                ToolParameter(
                    name="from_value",
                    type="number",
                    description="operation=sweep_slider 时的起始数值",
                    required=False,
                ),
                ToolParameter(
                    name="to_value",
                    type="number",
                    description="operation=sweep_slider 时的结束数值（例如 55）",
                    required=False,
                ),
                ToolParameter(
                    name="duration_ms",
                    type="integer",
                    description="动画时长（毫秒），默认 1500",
                    required=False,
                ),
                ToolParameter(
                    name="callout_label",
                    type="string",
                    description="可选：同步弹出的简短中文标注",
                    required=False,
                ),
                ToolParameter(
                    name="callout_x",
                    type="number",
                    description="可选：标注横坐标百分比 (0-100)",
                    required=False,
                ),
                ToolParameter(
                    name="callout_y",
                    type="number",
                    description="可选：标注纵坐标百分比 (0-100)",
                    required=False,
                ),
                ToolParameter(
                    name="handoff_prompt",
                    type="string",
                    description="可选：演示后给学生的微操作挑战（填写后必须亲口说给学生听；注意不要在同一次调用里替学生把滑块直接拉到挑战目标值，留给学生自己拖）",
                    required=False,
                ),
            ],
        )

    async def execute_voice(
        self,
        args: dict[str, Any],
        session: RealtimeVoiceSession,
        *,
        snapshot: VoiceTaskSnapshot | None = None,
    ) -> dict[str, Any]:
        del snapshot
        live_stage = session.stage.describe_live_stage()
        if not live_stage.get("mounted") or live_stage.get("visually_blank"):
            return {
                "ok": False,
                "error": "当前中央白板为空白或尚未挂载，请先调用 dispatch_teaching_stage 构建白板，切勿假装操作成功。",
                "live_stage": live_stage,
            }
        operation = str(args.get("operation") or "click").strip().lower()
        if operation not in {"click", "set_value", "sweep_slider", "highlight_element"}:
            operation = "click"
        target = str(args.get("target") or "").strip()
        value = args.get("value")
        if operation == "set_value" and value is None:
            if args.get("to_value") is not None:
                value = args.get("to_value")
            else:
                operation = "sweep_slider"
        callout_label = str(args.get("callout_label") or "").strip()
        handoff_prompt = str(args.get("handoff_prompt") or "").strip()
        duration_ms = int(args.get("duration_ms") or 1500)
        extra_args: dict[str, Any] = {}
        if args.get("from_value") is not None:
            extra_args["from_value"] = args.get("from_value")
        if args.get("to_value") is not None:
            extra_args["to_value"] = args.get("to_value")
        if args.get("duration_ms") is not None:
            extra_args["duration_ms"] = duration_ms
        await session.emit_sandbox(
            StageSandboxAction(
                action="operate",
                scene_id=session.stage.snapshot.scene_id,
                operation=operation,
                target=target,
                value=value,
                prompt=callout_label,
                args=extra_args,
            )
        )
        if (
            callout_label
            and args.get("callout_x") is not None
            and args.get("callout_y") is not None
        ):
            await session.emit_overlay(
                StageOverlayAction(
                    action="annotate",
                    target={
                        "x": float(args["callout_x"]),
                        "y": float(args["callout_y"]),
                        "width": 20,
                        "height": 12,
                    },
                    label=callout_label,
                    duration_ms=max(2200, duration_ms),
                )
            )
        if handoff_prompt:
            await session.emit_sandbox(
                StageSandboxAction(
                    action="handoff",
                    scene_id=session.stage.snapshot.scene_id,
                    prompt=handoff_prompt,
                    focus_control=target,
                )
            )
        await asyncio.sleep(0.28)
        payload: dict[str, Any] = {
            "ok": True,
            "operation": operation,
            "target": target,
            "value": value,
            "callout_label": callout_label,
            "handoff_prompt": handoff_prompt,
            "must_speak_handoff": bool(handoff_prompt),
            "live_stage": session.stage.describe_live_stage(),
        }
        if handoff_prompt:
            payload["spoken_handoff_instruction"] = (
                f"白板底部已弹出动手挑战：「{handoff_prompt}」。"
                "请务必亲口把这句动手邀请自然说给学生听，说完立刻停下等待学生操作。"
            )
        return payload


class ConsultProblemSolverTool(VoiceCapabilityTool):
    voice_meta = VoiceCapabilityMeta(
        latency_class="slow",
        on_barge_in="keep",
        snapshot=True,
        freshness_s=90.0,
        result_speech="always",
    )

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="consult_problem_solver",
            description=(
                "当学生追问多步数值计算、临界分析、取值范围证明、错题排错，或讲完错题后要出同类变式题验真章时调用。"
                "后台解题模型会精确验算并更新 L1-L4 渐进提示梯（不提前剧透最终答案）。"
            ),
            parameters=[
                ToolParameter(
                    name="question",
                    type="string",
                    description="具体计算、推导、排错或需要出同类变式题的题干描述",
                    required=True,
                ),
                ToolParameter(
                    name="topic",
                    type="string",
                    description="所属知识点或学科主题",
                    required=False,
                ),
                ToolParameter(
                    name="enable_thinking",
                    type="boolean",
                    description="多步推导/计算/证明/排错传 true，简单核验传 false",
                    required=False,
                ),
                ToolParameter(
                    name="include_variation",
                    type="boolean",
                    description="是否在排错后附带生成一道匹配当前学习者水平与同考点的变式微测验（含锁定答案）",
                    required=False,
                ),
            ],
        )

    async def execute_voice(
        self,
        args: dict[str, Any],
        session: RealtimeVoiceSession,
        *,
        snapshot: VoiceTaskSnapshot | None = None,
    ) -> dict[str, Any]:
        del snapshot
        question = str(args.get("question") or "").strip()
        topic = str(args.get("topic") or "").strip()
        raw_et = args.get("enable_thinking")
        enable_thinking = bool(raw_et) if raw_et is not None else None
        include_variation = bool(args.get("include_variation", False))
        return await session.orchestrator.solve_problem(
            session,
            question=question,
            topic=topic,
            enable_thinking=enable_thinking,
            include_variation=include_variation,
        )


class SearchTextbookKbTool(VoiceCapabilityTool):
    voice_meta = VoiceCapabilityMeta(
        latency_class="slow",
        on_barge_in="keep",
        snapshot=False,
        result_speech="always",
    )

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="search_textbook_kb",
            description=(
                "检索学习者当前工作区已挂载的本地教材或学科知识库。"
                "当需要核对教材定义、确认例题深浅范围，或学习者要求查阅本地资料时调用，严禁要求学习者去拍纸质书。"
            ),
            parameters=[
                ToolParameter(
                    name="query",
                    type="string",
                    description="要检索的知识点、定义或概念",
                    required=True,
                ),
                ToolParameter(
                    name="subject",
                    type="string",
                    description="可选：学科或知识库名称提示",
                    required=False,
                ),
            ],
        )

    async def execute_voice(
        self,
        args: dict[str, Any],
        session: RealtimeVoiceSession,
        *,
        snapshot: VoiceTaskSnapshot | None = None,
    ) -> dict[str, Any]:
        del snapshot
        query = str(args.get("query") or "").strip()
        subject = str(args.get("subject") or "").strip()
        res = await session.orchestrator.search_textbook_kb(
            session, query=query, subject_hint=subject
        )
        return {"ok": True, **res}


class RecordLearningNoteTool(VoiceCapabilityTool):
    voice_meta = VoiceCapabilityMeta(
        latency_class="fast",
        on_barge_in="keep",
        snapshot=False,
        result_speech="silent_if_spoke",
    )

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="record_learning_note",
            description=(
                "把本轮诊断出的学生薄弱概念、具体错因、已掌握的突破点或下次复习重点写入 DeepTutor 学习日志，"
                "以便下次上课无缝衔接。"
            ),
            parameters=[
                ToolParameter(
                    name="title",
                    type="string",
                    description="简短知识点/错因标题，例如 斜面受力：混淆支持力与最大静摩擦力",
                    required=True,
                ),
                ToolParameter(
                    name="insight",
                    type="string",
                    description="具体错因、突破过程或掌握结论（1~2 句精炼记录）",
                    required=True,
                ),
                ToolParameter(
                    name="next_focus",
                    type="string",
                    description="可选：建议下次课接着巩固的重点",
                    required=False,
                ),
            ],
        )

    async def execute_voice(
        self,
        args: dict[str, Any],
        session: RealtimeVoiceSession,
        *,
        snapshot: VoiceTaskSnapshot | None = None,
    ) -> dict[str, Any]:
        del snapshot
        title = str(args.get("title") or "").strip()
        insight = str(args.get("insight") or "").strip()
        next_focus = str(args.get("next_focus") or "").strip()
        if not insight:
            return {"ok": False, "error": "insight must be non-empty"}
        store = getattr(session, "learning_journal_store", None)
        if store is None:
            from deeptutor.services.learning_journal import get_learning_journal_store

            store = get_learning_journal_store()
        try:
            rec_res = await asyncio.to_thread(store.add_record, title=title, insight=insight)
            if next_focus:
                await asyncio.to_thread(
                    store.note_session,
                    summary=f"{title}：{insight}" if title else insight,
                    next_focus=next_focus,
                )
            timeline_commit_id: str | None = None
            if not getattr(session, "isolated_profile", False):
                with suppress(Exception):
                    from deeptutor.learning.construct.service import KnowledgeConstructService
                    from deeptutor.learning.timeline.objects import CommitTrailers

                    construct_svc = KnowledgeConstructService()
                    slug = f"voice-{int(time.time() * 1000)}"
                    body = f"# {title or 'Voice Review'}\n\n{insight}\n"
                    if next_focus:
                        body += f"\n## Next Focus\n\n{next_focus}\n"
                    committed = await asyncio.to_thread(
                        construct_svc.engine.commit,
                        {f"subjects/general/reviews/{slug}.md": body},
                        subject="general",
                        kp_id="",
                        action="voice-review",
                        summary=f"Voice review: {(title or insight)[:120]}",
                        trailers=CommitTrailers(
                            channel="ai",
                            evidence_refs=[str(rec_res.record_id or slug)],
                        ),
                    )
                    if committed is not None:
                        timeline_commit_id = str(committed.commit_id)
            payload: dict[str, Any] = {
                "ok": bool(rec_res.accepted),
                "record_id": rec_res.record_id,
                "message": rec_res.message,
            }
            if timeline_commit_id:
                payload["timeline_commit_id"] = timeline_commit_id
            return payload
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc) or exc.__class__.__name__}


class InspectStageStateTool(VoiceCapabilityTool):
    voice_meta = VoiceCapabilityMeta(
        latency_class="fast",
        on_barge_in="cancel",
        result_speech="always",
    )

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="inspect_stage_state",
            description="实时读取正中央白板当前的真实挂载状态、是否视觉空白、可见滑块/按钮及实时读数，在学生质疑没看到画面或没变化时必须调用核实。",
            parameters=[],
        )

    async def execute_voice(
        self,
        args: dict[str, Any],
        session: RealtimeVoiceSession,
        *,
        snapshot: VoiceTaskSnapshot | None = None,
    ) -> dict[str, Any]:
        del args, snapshot
        return {"ok": True, **session.stage.describe_live_stage()}


class StageOverlayTool(VoiceCapabilityTool):
    voice_meta = VoiceCapabilityMeta(
        latency_class="fast",
        on_barge_in="cancel",
        result_speech="silent_if_spoke",
    )

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="stage_overlay",
            description="在正中央互动白板上叠加聚光灯、激光点或文字标注（常用于指着错题图片或公式具体位置讲解）。",
            parameters=[
                ToolParameter(
                    name="action",
                    type="string",
                    description="spotlight | laser | annotate | clear",
                    required=True,
                ),
                ToolParameter(
                    name="x", type="number", description="横向百分比 0-100", required=False
                ),
                ToolParameter(
                    name="y", type="number", description="纵向百分比 0-100", required=False
                ),
                ToolParameter(
                    name="width", type="number", description="高亮宽百分比 5-100", required=False
                ),
                ToolParameter(
                    name="height", type="number", description="高亮高百分比 5-100", required=False
                ),
                ToolParameter(name="label", type="string", description="标注文字", required=False),
                ToolParameter(
                    name="duration_ms", type="integer", description="持续毫秒数", required=False
                ),
            ],
        )

    async def execute_voice(
        self,
        args: dict[str, Any],
        session: RealtimeVoiceSession,
        *,
        snapshot: VoiceTaskSnapshot | None = None,
    ) -> dict[str, Any]:
        del snapshot
        target_box: dict[str, Any] = {}
        for key in ("x", "y", "width", "height", "selector"):
            if args.get(key) is not None and args.get(key) != "":
                target_box[key] = args[key]
        action = str(args.get("action") or "spotlight")
        if action not in {"spotlight", "laser", "annotate", "clear"}:
            action = "spotlight"
        await session.emit_overlay(
            StageOverlayAction(
                action=action,  # type: ignore[arg-type]
                target=target_box,
                label=str(args.get("label") or ""),
                duration_ms=int(args.get("duration_ms") or 1800),
            )
        )
        return {"ok": True, "action": action}


class StageSandboxTool(VoiceCapabilityTool):
    voice_meta = VoiceCapabilityMeta(
        latency_class="fast",
        on_barge_in="cancel",
        result_speech="silent_if_spoke",
    )

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="stage_sandbox",
            description="向已有互动白板发送局部参数更新或交棒指令（切换/新建白板请用 dispatch_teaching_stage）。",
            parameters=[
                ToolParameter(
                    name="action",
                    type="string",
                    description="patch | call | handoff | mount",
                    required=True,
                ),
                ToolParameter(
                    name="scene_id", type="string", description="场景 ID", required=False
                ),
                ToolParameter(
                    name="html",
                    type="string",
                    description="仅 action=mount 时需要非空 HTML",
                    required=False,
                ),
                ToolParameter(
                    name="params_json",
                    type="string",
                    description="JSON 字符串形式的局部参数对象",
                    required=False,
                ),
                ToolParameter(
                    name="k",
                    type="number",
                    description="快捷参数 k（一次函数斜率等）",
                    required=False,
                ),
                ToolParameter(
                    name="prompt",
                    type="string",
                    description="交棒提示语（填了以后必须亲口说出来）",
                    required=False,
                ),
                ToolParameter(
                    name="focus_control",
                    type="string",
                    description="希望学生操作的控件 ID",
                    required=False,
                ),
            ],
        )

    async def execute_voice(
        self,
        args: dict[str, Any],
        session: RealtimeVoiceSession,
        *,
        snapshot: VoiceTaskSnapshot | None = None,
    ) -> dict[str, Any]:
        del snapshot
        action = str(args.get("action") or "patch")
        if action not in {"mount", "patch", "call", "handoff"}:
            action = "patch"
        scene_id = str(args.get("scene_id") or "")
        html = str(args.get("html") or "")
        preset = PRESET_SCENES.get(scene_id.strip().lower())
        if preset:
            canonical_scene_id, preset_html, _controls = preset
            scene_id = canonical_scene_id
            if action == "mount" and not html.strip():
                html = preset_html
        if action == "mount" and not html.strip():
            return {
                "ok": False,
                "error": "mount 动作必须提供非空 html；若要操作现有白板按钮或滑块，请直接调用 operate_stage_control。",
            }
        params: dict[str, Any] = {}
        raw_params_json = args.get("params_json")
        if isinstance(raw_params_json, str) and raw_params_json.strip():
            with suppress(json.JSONDecodeError):
                parsed = json.loads(raw_params_json)
                if isinstance(parsed, dict):
                    params.update(parsed)
        if isinstance(args.get("patch"), dict):
            params.update(args["patch"])
        if args.get("k") is not None:
            params["k"] = args["k"]
        await session.emit_sandbox(
            StageSandboxAction(
                action=action,  # type: ignore[arg-type]
                scene_id=scene_id or session.stage.snapshot.scene_id,
                html=html,
                patch={"params": params} if params else {},
                method=str(args.get("method") or ""),
                args=args.get("args") if isinstance(args.get("args"), dict) else {},
                prompt=str(args.get("prompt") or ""),
                focus_control=str(args.get("focus_control") or ""),
            )
        )
        return {"ok": True, "action": action, "scene_id": scene_id}


class UnlockNextHintTool(VoiceCapabilityTool):
    voice_meta = VoiceCapabilityMeta(
        latency_class="fast",
        on_barge_in="cancel",
        result_speech="always",
    )

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="unlock_next_hint",
            description="当学生明确卡住或请求提示时，解锁并获取下一级渐进提示（L1→L4）。",
            parameters=[],
        )

    async def execute_voice(
        self,
        args: dict[str, Any],
        session: RealtimeVoiceSession,
        *,
        snapshot: VoiceTaskSnapshot | None = None,
    ) -> dict[str, Any]:
        del args, snapshot
        hint = await session.reveal_next_hint()
        return {
            "ok": True,
            "hint": hint or "目前已是全部提示，请引导学生尝试作答。",
            "level": session.hint_level,
        }


class SetTurnPolicyTool(VoiceCapabilityTool):
    voice_meta = VoiceCapabilityMeta(
        latency_class="fast",
        on_barge_in="cancel",
        result_speech="silent_if_spoke",
    )

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="set_turn_policy",
            description="动态调整学生思考与停顿宽限时间（例如推导思考期设更长等待）。",
            parameters=[
                ToolParameter(
                    name="pause_grace_ms",
                    type="integer",
                    description="允许学生停顿思考的毫秒数（600-5000）",
                    required=True,
                ),
                ToolParameter(
                    name="allow_proactive_hint",
                    type="boolean",
                    description="停顿超时后是否允许温和提示",
                    required=False,
                ),
                ToolParameter(
                    name="scaffolding_level",
                    type="integer",
                    description="脚手架提示级别 1-4",
                    required=False,
                ),
                ToolParameter(name="reason", type="string", description="调整原因", required=False),
            ],
        )

    async def execute_voice(
        self,
        args: dict[str, Any],
        session: RealtimeVoiceSession,
        *,
        snapshot: VoiceTaskSnapshot | None = None,
    ) -> dict[str, Any]:
        del snapshot
        policy = TurnPolicy(
            pause_grace_ms=max(300, min(5000, int(args.get("pause_grace_ms") or 1200))),
            allow_proactive_hint=bool(args.get("allow_proactive_hint", True)),
            scaffolding_level=max(1, min(4, int(args.get("scaffolding_level") or 1))),
            reason=str(args.get("reason") or "voice_model_policy"),
        )
        await session.apply_turn_policy(policy)
        return {"ok": True, "policy": policy.to_payload()}


class EndRealtimeSessionTool(VoiceCapabilityTool):
    voice_meta = VoiceCapabilityMeta(
        latency_class="fast",
        on_barge_in="cancel",
        result_speech="silent_if_spoke",
    )

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="end_realtime_session",
            description="当学生表达退出/挂断意图（结束对话、退出通话、关掉语音等）时简短道别并立即调用此工具安全退出。",
            parameters=[
                ToolParameter(
                    name="reason",
                    type="string",
                    description="结束原因，例如 user_requested_exit",
                    required=False,
                ),
            ],
        )

    async def execute_voice(
        self,
        args: dict[str, Any],
        session: RealtimeVoiceSession,
        *,
        snapshot: VoiceTaskSnapshot | None = None,
    ) -> dict[str, Any]:
        del snapshot
        reason = str(args.get("reason") or "user_voice_exit").strip()
        if session.is_speaker_busy():
            await session.request_graceful_end(reason=reason)
        else:
            await session._send_json(make_event("session.ended", reason=reason))
        return {"ok": True, "ended": True, "reason": reason}


def build_voice_capabilities() -> dict[str, VoiceCapabilityTool]:
    """Return the canonical voice capability map shared across realtime adapters."""
    tools: list[VoiceCapabilityTool] = [
        DispatchTeachingStageTool(),
        ConsultProblemSolverTool(),
        OperateStageControlTool(),
        SearchTextbookKbTool(),
        RecordLearningNoteTool(),
        InspectStageStateTool(),
        StageOverlayTool(),
        StageSandboxTool(),
        UnlockNextHintTool(),
        SetTurnPolicyTool(),
        EndRealtimeSessionTool(),
    ]
    return {tool.name: tool for tool in tools}


def _to_gemini_param_schema(defn: ToolDefinition) -> dict[str, Any]:
    props: dict[str, Any] = {}
    required: list[str] = []
    for p in defn.parameters:
        entry: dict[str, Any] = {
            "type": _JSON_TYPE_TO_GEMINI.get(p.type.lower(), "STRING"),
            "description": p.description,
        }
        if p.enum:
            entry["enum"] = list(p.enum)
        props[p.name] = entry
        if p.required:
            required.append(p.name)
    schema: dict[str, Any] = {"type": "OBJECT", "properties": props}
    if required:
        schema["required"] = required
    return schema


def render_gemini_declarations(
    capabilities: dict[str, VoiceCapabilityTool],
    *,
    force_non_blocking: bool = True,
) -> list[dict[str, Any]]:
    """Render shared capabilities into Gemini Live ``functionDeclarations``."""
    declarations: list[dict[str, Any]] = []
    for tool in capabilities.values():
        defn = tool.get_definition()
        decl: dict[str, Any] = {
            "name": defn.name,
            "description": defn.description,
            "parameters": _to_gemini_param_schema(defn),
        }
        if force_non_blocking:
            decl["behavior"] = "NON_BLOCKING"
        declarations.append(decl)
    return declarations


def render_openai_tools(
    capabilities: dict[str, VoiceCapabilityTool],
) -> list[dict[str, Any]]:
    """Render shared capabilities into OpenAI-compatible function tool schemas."""
    return [tool.get_definition().to_openai_schema() for tool in capabilities.values()]


__all__ = [
    "BargeInPolicy",
    "LatencyClass",
    "ResultSpeechPolicy",
    "VoiceCapabilityMeta",
    "VoiceCapabilityTool",
    "VoiceTaskSnapshot",
    "build_voice_capabilities",
    "render_gemini_declarations",
    "render_openai_tools",
]
