"""Native Google Gemini Live (BidiGenerateContent) full-duplex voice adapter."""

from __future__ import annotations

import asyncio
import base64
from contextlib import suppress
import json
import logging
import re
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import quote
from uuid import uuid4

from ..commentary import CommentaryQueue
from ..history_recorder import clean_voice_transcript_text, is_substantive_learner_turn
from ..orchestrator import match_subject
from ..presets import PRESET_SCENES, resolve_preset_scene
from ..protocol import SessionState, StageOverlayAction, StageSandboxAction, TurnPolicy, make_event
from .base import BaseRealtimeVoiceAdapter

if TYPE_CHECKING:
    from ..session import RealtimeVoiceSession

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_LIVE_URL = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)
DEFAULT_GEMINI_LIVE_MODEL = "models/gemini-4-live"
DEFAULT_GEMINI_LIVE_VOICE = "Aoede"
_PROACTIVE_SCENE_RE = re.compile(
    r"(场景|模型|演示|画一|画个|构建|动画|例子|生活|直观|受力分析|函数图像)"
)

# Tools exposed to Gemini 4 Live (Fast Default Mode with native NON_BLOCKING execution).
# Note: All full-board HTML creation goes through ``dispatch_teaching_stage`` (instant
# verified presets + Layer 2 dispatcher) so the audio model never clobbers the board
# with crooked SVG or dead sliders.
_GEMINI_STAGE_TOOLS: list[dict[str, Any]] = [
    {
        "name": "dispatch_teaching_stage",
        "behavior": "NON_BLOCKING",
        "description": (
            "构建或切换画面正中央的互动教学白板（含高标准物理/数学内置动态实验台与 Layer 2 自定义实验白板），"
            "同时由后台 Layer 3 深度思考模型检索本地教材知识库并准备 L1-L4 渐进式提示梯。"
            "此工具采用原生非阻塞执行（NON_BLOCKING）：调用时你可以自然说一句简短引入铺垫，无需干等；"
            "新白板挂载就绪后结果会自动送达，届时你再用 operate_stage_control 边操控滑块/高亮边讲解。"
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "topic": {
                    "type": "STRING",
                    "description": "当前讲解或练习的主题名称，例如 物理必修一斜面受力分析、共点力领带悬挂模型、高一必修一复合函数",
                },
                "learner_question": {
                    "type": "STRING",
                    "description": "学生提出的具体问题、卡壳点或实验诉求",
                },
                "goal": {
                    "type": "STRING",
                    "description": "这一步想达成的直观演示或引导目标",
                },
                "preferred_scene": {
                    "type": "STRING",
                    "description": (
                        "场景选择（严禁混淆物理斜面与数学斜率！）："
                        "physics_inclined_plane（物理斜面受力分析与重力正交分解可动θ滑块实验） | "
                        "physics_vector_tie（物理共点力平衡与晾衣绳/领带悬挂模型实验） | "
                        "math_function_family（高一数学必修一四类初等函数、对勾函数与复合函数实验） | "
                        "math_linear_slope（数学一次函数 y=kx 斜率实验，仅用于数学直线斜率！） | "
                        "english_cloze_stage（英语语境填空与背诵台） | "
                        "free_board（回到空白自由白板） | "
                        "custom（其余任意学科/生活场景，由后台 Layer 2 动态生成可交互 HTML5/SVG 实验板）"
                    ),
                },
                "enable_thinking": {
                    "type": "BOOLEAN",
                    "description": (
                        "是否让后台解题模型开启深度思维链（CoT）：基础概念讲解或直观图像演示传 false 秒回；"
                        "涉及多步计算、临界分析、复合函数单调区间推导、求取值范围或错因排查时传 true。"
                    ),
                },
            },
            "required": ["topic", "learner_question"],
        },
    },
    {
        "name": "consult_problem_solver",
        "behavior": "NON_BLOCKING",
        "description": (
            "当白板已在屏幕上，学生追问具体数值计算、多步物理/数学推导、取值范围证明或“帮我看哪步算错了”时调用此工具（无需重建白板）。"
            "后台解题模型会按 enable_thinking 开关进行快速核验或思维链深度演算，并更新渐进提示梯。"
            "调用时可先说一句自然过渡，结果返回后结合白板引导讲解，严禁直接剧透 L4 最终答案。"
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "question": {
                    "type": "STRING",
                    "description": "学生提出的具体计算、推导、证明或排错问题",
                },
                "topic": {
                    "type": "STRING",
                    "description": "可选：所属知识点或当前题干主题",
                },
                "enable_thinking": {
                    "type": "BOOLEAN",
                    "description": "是否开启思维链（CoT）：多步推导/计算/证明/排错传 true，简单核验传 false",
                },
            },
            "required": ["question"],
        },
    },
    {
        "name": "operate_stage_control",
        "behavior": "NON_BLOCKING",
        "description": (
            "主动编排并操控正中央白板上的真实 UI 控件与视觉焦点（高频伴随讲解工具！）："
            "支持平滑扫动滑块演示动态变量关系（sweep_slider）、设置精确数值（set_value）、点击按钮（click）、"
            "或聚光灯高亮指定元素/公式/矢量（highlight_element）。"
            "可同步附带 callout_label 弹出标注气泡，以及 handoff_prompt 把动手挑战交给学生。"
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "operation": {
                    "type": "STRING",
                    "description": "操控类型：sweep_slider（平滑拖动滑块演示变化规律，首选） | set_value（设置具体数值） | click（点击按钮） | highlight_element（高亮元素/文本/矢量）",
                },
                "target": {
                    "type": "STRING",
                    "description": "目标控件 ID、标签或按钮文字，例如 angle-slider、倾角、mass-slider、spread-slider、param-a、播放、演示、正交分解、F_N、G₁",
                },
                "value": {
                    "type": "NUMBER",
                    "description": "当 operation=set_value 时设置的目标数值（必填具体数字，例如 45）",
                },
                "from_value": {
                    "type": "NUMBER",
                    "description": "当 operation=sweep_slider 时的起始数值（可选）",
                },
                "to_value": {
                    "type": "NUMBER",
                    "description": "当 operation=sweep_slider 时的结束数值（例如 55）",
                },
                "duration_ms": {
                    "type": "INTEGER",
                    "description": "扫动或高亮动画时长（毫秒），默认 1600",
                },
                "callout_label": {
                    "type": "STRING",
                    "description": "可选：同步在目标上方弹出简短中文标注（例如“θ增大 → G₁=mg·sinθ 变长”）",
                },
                "callout_x": {
                    "type": "NUMBER",
                    "description": "可选：手动指定标注横坐标百分比 (0-100)，留空自动对齐元素",
                },
                "callout_y": {
                    "type": "NUMBER",
                    "description": "可选：手动指定标注纵坐标百分比 (0-100)，留空自动对齐元素",
                },
                "handoff_prompt": {
                    "type": "STRING",
                    "description": "可选：演示后在白板底部弹出给学生的微操作挑战（例如“试着把倾角拖到 45°，对比 G₁ 和 G₂ 的大小”）",
                },
            },
            "required": ["operation", "target"],
        },
    },
    {
        "name": "search_textbook_kb",
        "behavior": "NON_BLOCKING",
        "description": (
            "检索学生本地的高中教材与学科知识库（包含数学、物理、化学、英语、生物、语文等）。"
            "当学生提到必修/选修教材内容、质疑某个例子是否超纲、或说“看一下我的教材再说”时，立即调用此工具核对真实教材范围与定义，严禁让没有带书的学生去拍纸质书！"
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "要检索的教材知识点或概念，例如 高一数学必修一 复合函数 单调性 对勾函数",
                },
                "subject": {
                    "type": "STRING",
                    "description": "学科名称提示，例如 数学、物理、化学、英语、生物学",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "inspect_stage_state",
        "behavior": "NON_BLOCKING",
        "description": "实时读取正中央白板当前的真实挂载状态、是否视觉空白、可见滑块/按钮及实时读数，在学生质疑“没看到画面/没有变化”时必须调用核实。",
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        },
    },
    {
        "name": "stage_overlay",
        "behavior": "NON_BLOCKING",
        "description": "在画面正中央互动白板最上层绘制聚光灯、激光笔或简短标注，或清除标注。",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "操作类型：spotlight | laser | annotate | clear",
                },
                "label": {
                    "type": "STRING",
                    "description": "叠加层显示的简短中文说明标签",
                },
                "x": {
                    "type": "NUMBER",
                    "description": "目标区域百分比横坐标 (0-100)",
                },
                "y": {
                    "type": "NUMBER",
                    "description": "目标区域百分比纵坐标 (0-100)",
                },
                "width": {
                    "type": "NUMBER",
                    "description": "高亮框宽度百分比 (0-100)",
                },
                "height": {
                    "type": "NUMBER",
                    "description": "高亮框高度百分比 (0-100)",
                },
                "selector": {
                    "type": "STRING",
                    "description": "可选的 DOM 选择器提示",
                },
                "duration_ms": {
                    "type": "INTEGER",
                    "description": "展示时长（毫秒），默认 1800",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "stage_sandbox",
        "behavior": "NON_BLOCKING",
        "description": "对正中央已挂载的互动白板进行轻量参数微调(patch)、方法调用(call)或移交控制权给学生(handoff)。",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "操作类型：patch | call | handoff",
                },
                "scene_id": {
                    "type": "STRING",
                    "description": "当前场景标识",
                },
                "html": {
                    "type": "STRING",
                    "description": "一般留空（新白板请用 dispatch_teaching_stage）",
                },
                "method": {
                    "type": "STRING",
                    "description": "当 action=call 时调用的方法名",
                },
                "k": {
                    "type": "NUMBER",
                    "description": "斜率参数 k",
                },
                "b": {
                    "type": "NUMBER",
                    "description": "截距参数 b",
                },
                "params_json": {
                    "type": "STRING",
                    "description": "可选 JSON 对象字符串",
                },
                "prompt": {
                    "type": "STRING",
                    "description": "当 action=handoff 时给学生的操作提示",
                },
                "focus_control": {
                    "type": "STRING",
                    "description": "建议学生操作的控件 id",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "unlock_next_hint",
        "behavior": "NON_BLOCKING",
        "description": "当学生卡住需要进一步提示时，从 Layer 3 提示梯解锁下一级提示（严禁提前剧透 L4）。",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "reason": {
                    "type": "STRING",
                    "description": "解锁原因",
                },
            },
        },
    },
    {
        "name": "set_turn_policy",
        "behavior": "NON_BLOCKING",
        "description": "动态调整语音轮次与停顿宽限策略（例如背诵抽查或学生思考时延长等待时间）。",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "pause_grace_ms": {
                    "type": "INTEGER",
                    "description": "学生停顿后的宽限毫秒数，一般 650-3500",
                },
                "allow_proactive_hint": {
                    "type": "BOOLEAN",
                    "description": "超时未开口时是否自动给出渐进式小提示",
                },
                "scaffolding_level": {
                    "type": "INTEGER",
                    "description": "支架提示等级 1-4",
                },
                "reason": {
                    "type": "STRING",
                    "description": "调整原因说明",
                },
            },
            "required": ["pause_grace_ms"],
        },
    },
    {
        "name": "end_realtime_session",
        "behavior": "NON_BLOCKING",
        "description": (
            "当学生表达任何退出意图——例如“结束对话”“退出通话”“挂断”“你可以退出它吗”“没办法结束你的对话”“帮我关掉语音”时，"
            "说一句简短道别并**立即调用此工具**，系统会自动安全挂断通话、释放麦克风与屏幕共享（绝不允许拒绝退出或让学生自己去关软件窗口！）。"
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "reason": {
                    "type": "STRING",
                    "description": "结束原因，例如 user_requested_exit",
                },
            },
        },
    },
]

# Silent co-speech tools update stage / policy alongside current speech without
# provoking a redundant second spoken monologue.
_SILENT_WHEN_OK_TOOLS = {
    "operate_stage_control",
    "stage_overlay",
    "stage_sandbox",
    "set_turn_policy",
    "end_realtime_session",
}


def _normalize_gemini_model(model: str) -> str:
    cleaned = str(model or "").strip() or DEFAULT_GEMINI_LIVE_MODEL
    if cleaned.startswith(("models/", "publishers/")):
        return cleaned
    return f"models/{cleaned}"


def _build_gemini_ws_url(endpoint_url: str, api_key: str) -> str:
    base = str(endpoint_url or "").strip() or DEFAULT_GEMINI_LIVE_URL
    key = str(api_key or "").strip()
    if not key or "key=" in base:
        return base
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}key={quote(key, safe='')}"


class GeminiLiveRealtimeAdapter(BaseRealtimeVoiceAdapter):
    """Connects directly to Google Gemini Live API (``BidiGenerateContent``)."""

    name = "gemini_live"
    handles_ui_events_natively = True

    def __init__(
        self,
        *,
        api_key: str = "",
        endpoint_url: str = "",
        model: str = "",
        voice: str = "",
        system_instruction: str = "",
        proactive_video: bool = True,
    ) -> None:
        self.api_key = str(api_key or "").strip()
        self.endpoint_url = str(endpoint_url or "").strip() or DEFAULT_GEMINI_LIVE_URL
        self.model = _normalize_gemini_model(model)
        self.voice = str(voice or "").strip() or DEFAULT_GEMINI_LIVE_VOICE
        self.system_instruction = str(system_instruction or "").strip()
        self.proactive_video = bool(proactive_video)
        self._ws: Any = None
        self._recv_task: asyncio.Task[None] | None = None
        self._idle_watchdog_task: asyncio.Task[None] | None = None
        self._tool_tasks: dict[str, asyncio.Task[None]] = {}
        self._anon_tool_tasks: set[asyncio.Task[None]] = set()
        self._send_lock = asyncio.Lock()
        self._wake_lock = asyncio.Lock()
        self._closing = False
        self._standby = False
        self._resumption_handle: str = ""
        self._standby_audio_buf: list[bytes] = []
        self._last_wire_uplink_ts: float = time.monotonic()
        self.standby_idle_s: float = 90.0
        self._drop_current_model_turn = False
        self._voice_turn_seq = 0
        self._pending_user_transcript: list[str] = []
        self._pending_assistant_transcript: list[str] = []
        self._last_flushed_assistant_text: str = ""
        self._emitted_output_transcript_this_turn = False
        self._stage_tool_used_in_turn = False
        self._last_user_turn_text: str = ""
        self._last_model_output_ts: float = 0.0
        self._last_user_speech_ts: float = 0.0
        self._narration_grace_s: float = 1.6
        self._narration_max_wait_s: float = 12.0
        self._commentary: CommentaryQueue | None = None
        self._session_ref: RealtimeVoiceSession | None = None

    def _scrub(self, text: Any) -> str:
        raw = str(text or "")
        if self.api_key:
            raw = raw.replace(self.api_key, "***")
            encoded = quote(self.api_key, safe="")
            if encoded:
                raw = raw.replace(encoded, "***")
        return raw

    def _build_system_instruction(self, session: RealtimeVoiceSession) -> str:
        if self.system_instruction:
            return self.system_instruction
        layers = session.layer_summary or {}
        dispatcher_model = (layers.get("dispatcher") or {}).get("model") or "后台快模型"
        thinker_model = (layers.get("thinker") or {}).get("model") or "后台强推理模型"

        parts = [
            "你是 DeepTutor 全双工实时共控语音导师。请用自然、简洁、真诚口语化的中文与学生一对一交流（除非用户要求英语练习），"
            "不要输出 `\\(\\theta\\)` 这类裸 LaTeX 斜杠转义符（直接说“θ”或“sin θ”），也不要念出内部工具名。\n"
            "【画面布局与三层协同架构】\n"
            "- 互动白板位于全屏画面**正中央**；一律说“看屏幕正中央的白板”，绝对不要说白板在“右边”或“左边”。\n"
            "- 会话开始时屏幕正中央已经打开了一块自由白板（scene_id=free_board，可手写草稿）。学生一说出具体知识点/题目，就在同一轮立刻调用 dispatch_teaching_stage 换成对应实验台，并在白板就绪后主动讲解，绝不等学生说“继续”。\n"
            f"- Layer 1（你，实时语音与多模态前台 Talker，模型：{self.model}）：负责倾听对话、把建板任务派发给 `dispatch_teaching_stage`、用 `operate_stage_control` 实时扫动滑块/点击按钮/高亮重点、用 `search_textbook_kb` 查阅学生本地教材库。\n"
            f'- Layer 2（后台白板构建器 Stage Dispatcher，模型：{dispatcher_model}）：负责构建几何严谨、带实时可动滑块的 HTML5/SVG 实验白板。**严禁混淆场景名**：物理斜面受力分析必须选 `preferred_scene="physics_inclined_plane"`，共点力悬挂/领带模型选 `"physics_vector_tie"`，高一函数家族/复合函数选 `"math_function_family"`，只有数学一次函数直线斜率 k 才选 `"math_linear_slope"`，其余选 `"custom"`。\n'
            f"- Layer 3（深度思考与教材知识库大脑 Deep Thinker，模型：{thinker_model}）：负责检索教材、核验推导并拆分 L1→L4 渐进式提示梯（默认锁住 L4 防剧透）。\n"
            "【最高教学与诚实性铁律】\n"
            "1. **未挂载不空吹、真操控不干讲**：调用 `dispatch_teaching_stage` 时，如果返回是后台异步生成，只简短说一句引入铺垫；等收到白板已挂载的工具结果后，立即调用 `operate_stage_control`（优先用 `sweep_slider` 平滑扫动角度/参数滑块，并带 `callout_label` 和 `handoff_prompt`）边动白板边讲解。每次只讲精炼的一段话，**绝不重复同一段解释**。\n"
            "2. **真实视觉核验**：如果学生说“我什么都没看到”或“没有看到变化”，必须立刻调用 `inspect_stage_state` 核实 `mounted` 与 `visually_blank` 状态；若确实未挂载或未变化，诚实说明并重新调用 `dispatch_teaching_stage` 或明确指定 `to_value` 的 `sweep_slider`，绝不凭印象嘴硬瞎编画面。\n"
            "3. **严守高中教材课标，主动查本地知识库**：系统已内置学生的高中各科教材知识库（数学、物理、化学、英语等）。讲高一必修一等课程时严禁举大学超纲例子（如禁止在高一函数里讲“阻尼振荡”）；当学生说“看一下我的教材再说”时，**立即调用 `search_textbook_kb`** 查阅本地教材库，绝不要让学生去拿纸质书拍照。\n"
            "4. **区分屏幕共享与中央白板 + 主动视觉克制观察**：只有收到系统通知学生开启了屏幕共享/摄像头时，视频流才是学生的桌面课件；否则视觉帧来自正中央白板（含自由白板手写草稿）。看到学生正在自由白板上画第一笔或草图尚未成形时，保持完全安静观察不打断；只有当学生画出较完整受力图/函数草图、出现明显方向错误或停笔等待反馈时，才简短温暖地点拨一句。\n"
            "5. **单步脚手架与解题思维链路由**：每次操作白板只揭示 1 个变量因果关系，立刻停在一个可动手验证或口头判断的微问题上，严禁一口气剧透 L4 答案。遇到基础概念演示时调用 `dispatch_teaching_stage` 传 `enable_thinking=false`；遇到多步计算、临界分析、证明或追问数值推导时，若无需换板就直接调用 `consult_problem_solver(question=..., enable_thinking=true)` 让后台解题模型开思维链精确验算，不要靠口头硬心算。\n"
            "6. **随时帮学生一键语音挂断**：只要学生说“结束对话”“退出通话”“你可以退出它吗”“没办法结束对话了”（尤其在全屏看课件窗口时），简短温暖地道别一句并**立即调用 `end_realtime_session`** 帮学生干净退出，绝不允许回答“我只是语音助手，请你自己关窗口”。"
        ]
        recent_ctx = session.format_recent_context()
        if recent_ctx:
            parts.append(f"\n【最近对话上下文（无缝续接）】\n{recent_ctx}")
        live_stage = session.stage.describe_live_stage()
        if live_stage.get("mounted"):
            parts.append(
                f"\n【当前正中央白板实时状态】scene_id={live_stage.get('scene_id')} "
                f"dom={json.dumps(live_stage.get('live_dom') or {}, ensure_ascii=False)[:600]}"
            )
        return "\n".join(parts)

    def _active_output_turn_id(self, session: RealtimeVoiceSession) -> int:
        if self._voice_turn_seq <= session.turn_seq:
            self._voice_turn_seq = max(1, session.turn_seq)
        return self._voice_turn_seq

    def _advance_output_turn(self, session: RealtimeVoiceSession) -> None:
        self._voice_turn_seq = max(self._voice_turn_seq, session.turn_seq) + 1
        self._emitted_output_transcript_this_turn = False

    async def _open_upstream_ws(self, session: RealtimeVoiceSession) -> None:
        import websockets

        connect_url = _build_gemini_ws_url(self.endpoint_url, self.api_key)
        instruction = self._build_system_instruction(session)

        async def _dial(resumption_handle: str) -> Any:
            ws = await websockets.connect(
                connect_url,
                max_size=16 * 1024 * 1024,
                open_timeout=12,
                ping_interval=30,
                ping_timeout=60,
                close_timeout=5,
            )
            setup_body: dict[str, Any] = {
                "model": self.model,
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": {
                            "prebuiltVoiceConfig": {
                                "voiceName": self.voice,
                            }
                        }
                    },
                },
                "inputAudioTranscription": {},
                "outputAudioTranscription": {},
                "contextWindowCompression": {"slidingWindow": {}},
                "sessionResumption": {"handle": resumption_handle} if resumption_handle else {},
                "systemInstruction": {
                    "parts": [{"text": instruction}],
                },
                "tools": [{"functionDeclarations": _GEMINI_STAGE_TOOLS}],
            }
            if self.proactive_video:
                setup_body["proactivity"] = {"proactiveVideo": True}
            self._ws = ws
            await self._send_upstream({"setup": setup_body})
            raw_ack = await asyncio.wait_for(ws.recv(), timeout=10)
            ack_text = (
                raw_ack.decode("utf-8", errors="replace") if isinstance(raw_ack, bytes) else raw_ack
            )
            ack = json.loads(ack_text)
            if "setupComplete" not in ack:
                with suppress(Exception):
                    await ws.close()
                self._ws = None
                raise RuntimeError(
                    f"Unexpected Gemini Live setup response: {self._scrub(ack_text[:200])}"
                )
            self._last_wire_uplink_ts = time.monotonic()
            return ws

        try:
            await _dial(self._resumption_handle)
        except Exception:
            if not self._resumption_handle:
                raise
            logger.info("Gemini Live resumption handle rejected; retrying fresh handshake")
            self._resumption_handle = ""
            await _dial("")

    def _get_commentary(self, session: RealtimeVoiceSession) -> CommentaryQueue:
        if self._commentary is None:
            self._commentary = CommentaryQueue(
                is_busy=session.is_speaker_busy,
                deliver_spoken=lambda text: self._send_system_turn(session, text),
                deliver_silent=lambda text: self._send_silent_context(session, text),
                max_wait_s=self._narration_max_wait_s,
            )
        else:
            self._commentary.max_wait_s = self._narration_max_wait_s
        return self._commentary

    async def _send_silent_context(self, session: RealtimeVoiceSession, text: str) -> None:
        if self._standby or self._ws is None:
            return
        await self._send_upstream(
            {
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": text}]}],
                    "turnComplete": False,
                }
            }
        )

    def _start_idle_watchdog(self, session: RealtimeVoiceSession) -> None:
        if self._idle_watchdog_task is not None and not self._idle_watchdog_task.done():
            return

        async def _watch_idle() -> None:
            try:
                while not self._closing and not session._closed:
                    interval = min(5.0, max(0.05, self.standby_idle_s / 3.0))
                    await asyncio.sleep(interval)
                    if self._closing or session._closed or self._standby or self._ws is None:
                        continue
                    if session.is_speaker_busy() or self._tool_tasks or session._bg_stage_tasks:
                        continue
                    idle_s = time.monotonic() - self._last_wire_uplink_ts
                    if idle_s >= self.standby_idle_s:
                        await self._enter_standby(session, reason="silent_thinking")
            except asyncio.CancelledError:
                return

        self._idle_watchdog_task = asyncio.create_task(_watch_idle())

    async def _enter_standby(self, session: RealtimeVoiceSession, *, reason: str) -> None:
        async with self._wake_lock:
            if self._standby or self._closing or session._closed:
                return
            self._standby = True
            session.standby_active = True
            ws = self._ws
            if ws is not None:
                with suppress(Exception):
                    await self._send_upstream({"realtimeInput": {"audioStreamEnd": True}})
            recv = self._recv_task
            self._recv_task = None
            if recv is not None and not recv.done():
                recv.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await recv
            self._ws = None
            if ws is not None:
                with suppress(Exception):
                    await ws.close()
            await session._send_json(make_event("session.standby", active=True, reason=reason))

    async def _ensure_awake(self, session: RealtimeVoiceSession) -> bool:
        if not self._standby and self._ws is not None:
            return True
        if self._closing or session._closed:
            return False
        async with self._wake_lock:
            if not self._standby and self._ws is not None:
                return True
            if self._closing or session._closed:
                return False
            try:
                await self._open_upstream_ws(session)
            except Exception as exc:
                logger.warning("Gemini Live standby resume failed: %s", self._scrub(exc))
                return False
            self._standby = False
            session.standby_active = False
            self._recv_task = asyncio.create_task(self._receive_loop(session))
            await session._send_json(make_event("session.standby", active=False, reason="resumed"))
            if self._standby_audio_buf:
                buffered = list(self._standby_audio_buf)
                self._standby_audio_buf.clear()
                for chunk in buffered:
                    await self._send_upstream(
                        {
                            "realtimeInput": {
                                "audio": {
                                    "mimeType": "audio/pcm;rate=16000",
                                    "data": base64.b64encode(chunk).decode("ascii"),
                                }
                            }
                        }
                    )
            return True

    async def on_preferences_updated(
        self, session: RealtimeVoiceSession, *, proactive_video_changed: bool = False
    ) -> None:
        """Apply updated live preferences; hot-refresh upstream via resumption if needed."""
        self.proactive_video = bool(session.proactive_video)
        if not proactive_video_changed or self._closing or session._closed:
            return
        if self._standby or self._ws is None or session.is_speaker_busy():
            return
        async with self._wake_lock:
            if self._standby or self._ws is None or self._closing:
                return
            old_ws = self._ws
            old_recv = self._recv_task
            self._recv_task = None
            if old_recv is not None and not old_recv.done():
                old_recv.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await old_recv
            self._ws = None
            if old_ws is not None:
                with suppress(Exception):
                    await old_ws.close()
            try:
                await self._open_upstream_ws(session)
                self._recv_task = asyncio.create_task(self._receive_loop(session))
            except Exception as exc:
                logger.warning("Gemini Live preference refresh failed: %s", self._scrub(exc))

    async def connect(self, session: RealtimeVoiceSession) -> None:
        if not self.api_key and "key=" not in self.endpoint_url:
            raise ValueError("gemini_live adapter requires api_key")
        self._closing = False
        self._standby = False
        self._session_ref = session
        self.proactive_video = bool(getattr(session, "proactive_video", self.proactive_video))
        try:
            await self._open_upstream_ws(session)
        except Exception as exc:
            await self.close()
            raise RuntimeError(f"Gemini Live handshake failed: {self._scrub(exc)}") from None

        self._recv_task = asyncio.create_task(self._receive_loop(session))
        self._start_idle_watchdog(session)

    async def handle_text(self, text: str, session: RealtimeVoiceSession, turn_id: int) -> None:
        if self._standby:
            await self._ensure_awake(session)
        self._drop_current_model_turn = False
        self._voice_turn_seq = max(self._voice_turn_seq + 1, turn_id)
        self._emitted_output_transcript_this_turn = False
        self._pending_user_transcript.clear()
        self._pending_assistant_transcript.clear()
        self._last_flushed_assistant_text = ""
        self._last_user_turn_text = str(text or "").strip()
        self._stage_tool_used_in_turn = False
        self._get_commentary(session).reset_user_turn()
        await self._send_upstream(
            {
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": text}]}],
                    "turnComplete": True,
                }
            }
        )

    async def handle_audio(self, pcm_bytes: bytes, session: RealtimeVoiceSession) -> None:
        if not pcm_bytes:
            return
        if self._standby:
            if len(self._standby_audio_buf) < 16:
                self._standby_audio_buf.append(pcm_bytes)
            await self._ensure_awake(session)
            return
        await self._send_upstream(
            {
                "realtimeInput": {
                    "audio": {
                        "mimeType": "audio/pcm;rate=16000",
                        "data": base64.b64encode(pcm_bytes).decode("ascii"),
                    }
                }
            }
        )

    async def handle_video_status(
        self, *, source: str, active: bool, session: RealtimeVoiceSession
    ) -> None:
        if self._standby and active:
            await self._ensure_awake(session)
        label = "电脑屏幕共享" if source == "screen" else "摄像头实时看题"
        if active:
            note = (
                f"[系统视觉通道通知：学生刚刚开启了{label}。"
                "接下来收到的实时视频帧来自学生的外部画面（课件/桌面/纸面），而非正中央的互动白板。]"
            )
        else:
            note = f"[系统视觉通道通知：学生已关闭{label}，现在视觉焦点回到画面正中央的互动白板。]"
        # turnComplete=False injects context silently without interrupting or triggering speech
        await self._send_upstream(
            {
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": note}]}],
                    "turnComplete": False,
                }
            }
        )

    async def handle_video_frame(
        self, mime_type: str, b64_data: str, session: RealtimeVoiceSession
    ) -> None:
        if not b64_data:
            return
        if self._standby:
            await self._ensure_awake(session)
        await self._send_upstream(
            {
                "realtimeInput": {
                    "video": {
                        "mimeType": mime_type or "image/jpeg",
                        "data": b64_data,
                    }
                }
            }
        )

    async def handle_media_input(
        self,
        *,
        kind: str,
        filename: str,
        mime_type: str,
        b64_data: str,
        extracted_text: str,
        session: RealtimeVoiceSession,
    ) -> None:
        if self._standby:
            await self._ensure_awake(session)
        self._drop_current_model_turn = False
        self._voice_turn_seq = max(self._voice_turn_seq, session.turn_seq) + 1
        self._emitted_output_transcript_this_turn = False
        self._pending_assistant_transcript.clear()

        if kind == "image" and b64_data:
            parts: list[dict[str, Any]] = [
                {"inlineData": {"mimeType": mime_type or "image/jpeg", "data": b64_data}},
                {
                    "text": (
                        f"[系统通知：学习者刚刚将图片《{filename}》定格展示在了画面正中央的互动白板上。"
                        "请简短自然地确认你已经看到这张图，并引导学习者说出想问的地方或直接开始看图讲解。]"
                    )
                },
            ]
        else:
            snippet = (extracted_text or "")[:2500]
            parts = [
                {
                    "text": (
                        f"[系统通知：学习者刚刚在正中央白板上传了学习资料《{filename}》，完整文本已接入后台 Layer 3 供检索。"
                        f"以下是开头内容摘录：\n{snippet}\n\n"
                        "请简短自然地确认你已经看到这份资料摆在中央白板上了，并询问学习者想重点讨论哪一部分。]"
                    )
                }
            ]
        await self._send_upstream(
            {
                "clientContent": {
                    "turns": [{"role": "user", "parts": parts}],
                    "turnComplete": True,
                }
            }
        )

    async def _send_system_turn(self, session: RealtimeVoiceSession, text: str) -> None:
        if self._standby:
            await self._ensure_awake(session)
        self._drop_current_model_turn = False
        self._voice_turn_seq = max(self._voice_turn_seq, session.turn_seq) + 1
        self._emitted_output_transcript_this_turn = False
        self._pending_assistant_transcript.clear()
        await self._send_upstream(
            {
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": text}]}],
                    "turnComplete": True,
                }
            }
        )

    def _schedule_narration_watchdog(
        self,
        session: RealtimeVoiceSession,
        *,
        since_ts: float,
        nudge_text: str,
        key: str = "narration:stage",
    ) -> None:
        self._get_commentary(session).enqueue(
            key=key,
            text=nudge_text,
            priority=1,
            grace_s=self._narration_grace_s,
            require_silence_since=since_ts,
            consume_budget=True,
        )

    async def handle_ui_event(
        self,
        event_name: str,
        payload: dict[str, Any],
        session: RealtimeVoiceSession,
        turn_id: int,
    ) -> None:
        if self._standby:
            await self._ensure_awake(session)
        # If AI is currently speaking, inject UI state silently (turnComplete=False) so
        # slider adjustments never chop off active sentences, then coalesce & follow up once idle.
        busy = session.is_speaker_busy()
        summary = (
            f"[学生在正中央互动白板动手操作] event={event_name} "
            f"state={json.dumps(payload, ensure_ascii=False)}"
        )
        if not busy:
            self._get_commentary(session).reset_user_turn()
            self._drop_current_model_turn = False
            self._voice_turn_seq = max(self._voice_turn_seq + 1, turn_id)
            self._emitted_output_transcript_this_turn = False
            self._pending_assistant_transcript.clear()
            await self._send_upstream(
                {
                    "clientContent": {
                        "turns": [{"role": "user", "parts": [{"text": summary}]}],
                        "turnComplete": True,
                    }
                }
            )
            return

        await self._send_upstream(
            {
                "clientContent": {
                    "turns": [{"role": "user", "parts": [{"text": summary}]}],
                    "turnComplete": False,
                }
            }
        )
        self._get_commentary(session).enqueue(
            key=f"ui:{event_name}",
            text=f"{summary} 请针对学生刚才的白板操作给出简短反馈。",
            priority=2,
            grace_s=0.25,
            require_silence_since=None,
            consume_budget=False,
        )

    def _cancel_tool_tasks(self, ids: list[str] | None = None) -> list[asyncio.Task[None]]:
        cancelled: list[asyncio.Task[None]] = []
        if ids is not None:
            for cid in ids:
                t = self._tool_tasks.pop(str(cid), None)
                if t is not None and not t.done():
                    t.cancel()
                    cancelled.append(t)
            return cancelled

        for t in list(self._tool_tasks.values()) + list(self._anon_tool_tasks):
            if not t.done():
                t.cancel()
                cancelled.append(t)
        self._tool_tasks.clear()
        self._anon_tool_tasks.clear()
        return cancelled

    async def handle_barge_in(self, session: RealtimeVoiceSession) -> None:
        self._drop_current_model_turn = True
        self._get_commentary(session).reset_user_turn()
        self._cancel_tool_tasks()
        await self._flush_assistant_transcript(session)
        self._advance_output_turn(session)

    async def _send_upstream(self, payload: dict[str, Any]) -> None:
        if self._ws is None:
            return
        encoded = json.dumps(payload, ensure_ascii=False)
        async with self._send_lock:
            if self._ws is not None:
                await self._ws.send(encoded)
                self._last_wire_uplink_ts = time.monotonic()

    async def _flush_user_transcript(self, session: RealtimeVoiceSession) -> None:
        if not self._pending_user_transcript:
            return
        joined = clean_voice_transcript_text("".join(self._pending_user_transcript))
        self._pending_user_transcript.clear()
        if joined:
            self._last_flushed_assistant_text = ""
            self._last_user_turn_text = joined
            self._stage_tool_used_in_turn = False
            await session.finalize_user_voice_turn(joined)

    async def _flush_assistant_transcript(self, session: RealtimeVoiceSession) -> None:
        if not self._pending_assistant_transcript:
            return
        joined = clean_voice_transcript_text("".join(self._pending_assistant_transcript))
        self._pending_assistant_transcript.clear()
        if joined and joined != self._last_flushed_assistant_text:
            self._last_flushed_assistant_text = joined
            await session.finalize_assistant_turn(joined)

    async def _receive_loop(self, session: RealtimeVoiceSession) -> None:
        reconnect_attempts = 0
        try:
            while not self._closing and not session._closed and self._ws is not None:
                should_reconnect = False
                try:
                    async for raw in self._ws:
                        reconnect_attempts = 0
                        raw_text = (
                            raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
                        )
                        try:
                            msg = json.loads(raw_text)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(msg, dict):
                            continue

                        if "sessionResumptionUpdate" in msg:
                            upd = msg.get("sessionResumptionUpdate")
                            if (
                                isinstance(upd, dict)
                                and upd.get("resumable")
                                and upd.get("newHandle")
                            ):
                                self._resumption_handle = str(upd["newHandle"])
                            continue

                        if "goAway" in msg:
                            logger.info("Gemini Live sent GoAway; refreshing upstream session")
                            should_reconnect = True
                            break

                        if "toolCallCancellation" in msg:
                            cancel_obj = msg.get("toolCallCancellation")
                            if isinstance(cancel_obj, dict) and isinstance(
                                cancel_obj.get("ids"), list
                            ):
                                self._cancel_tool_tasks([str(i) for i in cancel_obj["ids"] if i])
                            continue

                        if "toolCall" in msg:
                            await self._flush_user_transcript(session)
                            self._spawn_tool_call_tasks(msg["toolCall"], session)
                            continue

                        if "error" in msg:
                            await session._send_json(
                                make_event("error", detail=self._scrub(msg["error"]))
                            )
                            continue

                        sc = msg.get("serverContent")
                        if not isinstance(sc, dict):
                            continue

                        await self._handle_server_content(sc, session)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if self._standby or self._closing or session._closed:
                        break
                    cleaned = self._scrub(exc)
                    logger.warning("Gemini Live receive loop interrupted: %s", cleaned)
                    should_reconnect = not self._closing and not session._closed

                with suppress(Exception):
                    await self._flush_user_transcript(session)
                    await self._flush_assistant_transcript(session)

                if not should_reconnect or self._standby or self._closing or session._closed:
                    break

                reconnect_attempts += 1
                if reconnect_attempts > 3:
                    await session._send_json(
                        make_event(
                            "error", detail="实时语音云端连接已断开，请点击重连或重新打开 Live。"
                        )
                    )
                    break

                with suppress(Exception):
                    if self._ws is not None:
                        await self._ws.close()
                self._ws = None
                await asyncio.sleep(0.8 * reconnect_attempts)
                try:
                    await self._open_upstream_ws(session)
                    await session._send_json(
                        make_event(
                            "layer.activity",
                            layer="talker",
                            model=self.model,
                            action="reconnected",
                        )
                    )
                except Exception as rec_exc:
                    logger.warning(
                        "Gemini Live auto-reconnect attempt %s failed: %s",
                        reconnect_attempts,
                        self._scrub(rec_exc),
                    )
        finally:
            with suppress(Exception):
                await self._flush_user_transcript(session)
                await self._flush_assistant_transcript(session)

    async def _handle_server_content(
        self, sc: dict[str, Any], session: RealtimeVoiceSession
    ) -> None:
        if sc.get("interrupted"):
            self._drop_current_model_turn = False
            self._cancel_tool_tasks()
            await self._flush_user_transcript(session)
            await self._flush_assistant_transcript(session)
            session.clear_audio_queue()
            await session.tool_bridge.cancel_active()
            await session.set_state(SessionState.INTERRUPTED, reason="gemini_server_interrupted")
            await session.set_state(SessionState.LISTENING, reason="gemini_server_interrupted")
            self._advance_output_turn(session)

        in_tx = sc.get("inputTranscription")
        if isinstance(in_tx, dict) and in_tx.get("text"):
            self._last_user_speech_ts = time.monotonic()
            await self._get_commentary(session).on_user_speech()
            self._pending_user_transcript.append(str(in_tx["text"]))

        if self._drop_current_model_turn:
            if sc.get("turnComplete"):
                self._drop_current_model_turn = False
                self._advance_output_turn(session)
            return

        out_tx = sc.get("outputTranscription")
        if isinstance(out_tx, dict) and out_tx.get("text"):
            text_chunk = clean_voice_transcript_text(str(out_tx["text"]))
            if text_chunk:
                self._last_model_output_ts = time.monotonic()
                self._get_commentary(session).mark_model_output()
                await self._flush_user_transcript(session)
                self._emitted_output_transcript_this_turn = True
                self._pending_assistant_transcript.append(text_chunk)
                await session.emit_transcript(
                    text_chunk,
                    role="assistant",
                    final=False,
                    turn_id=self._active_output_turn_id(session),
                )

        model_turn = sc.get("modelTurn")
        if isinstance(model_turn, dict):
            parts = model_turn.get("parts") or []
            for part in parts:
                if not isinstance(part, dict):
                    continue
                inline = part.get("inlineData")
                if isinstance(inline, dict) and inline.get("data"):
                    self._last_model_output_ts = time.monotonic()
                    self._get_commentary(session).mark_model_output()
                    await self._flush_user_transcript(session)
                    if session.state != SessionState.SPEAKING:
                        await session.set_state(SessionState.SPEAKING, reason="gemini_audio_delta")
                    await session.enqueue_audio(base64.b64decode(inline["data"]))
                    continue

                if part.get("thought") is True:
                    continue
                text_val = part.get("text")
                if text_val and not self._emitted_output_transcript_this_turn:
                    text_str = clean_voice_transcript_text(str(text_val))
                    if text_str:
                        self._last_model_output_ts = time.monotonic()
                        self._get_commentary(session).mark_model_output()
                        await self._flush_user_transcript(session)
                        self._pending_assistant_transcript.append(text_str)
                        await session.emit_transcript(
                            text_str,
                            role="assistant",
                            final=False,
                            turn_id=self._active_output_turn_id(session),
                        )

        if sc.get("turnComplete"):
            await self._flush_user_transcript(session)
            await self._flush_assistant_transcript(session)
            self._advance_output_turn(session)
            user_q = self._last_user_turn_text
            should_auto_stage = bool(
                not self._stage_tool_used_in_turn
                and not session._bg_stage_tasks
                and user_q
                and (
                    _PROACTIVE_SCENE_RE.search(user_q)
                    or (
                        session.stage.snapshot.scene_id in {"", "free_board"}
                        and is_substantive_learner_turn(user_q)
                        and match_subject(user_q) is not None
                    )
                )
            )
            if should_auto_stage:
                session._stage_build_gen += 1
                self._stage_tool_used_in_turn = True
                self._launch_async_stage_build(
                    session,
                    gen=session._stage_build_gen,
                    topic=user_q[:32],
                    learner_question=user_q,
                    goal="根据学生刚刚提出的学科问题或模型演示请求，自动构建具象互动白板",
                    preferred_scene="",
                )
            if session.state in {SessionState.SPEAKING, SessionState.THINKING}:
                next_state = (
                    SessionState.WAITING_HANDOFF
                    if session.stage.snapshot.owner == "user"
                    else SessionState.LISTENING
                )
                await session.set_state(next_state, reason="gemini_turn_complete")
                if next_state == SessionState.WAITING_HANDOFF:
                    session._schedule_grace_hint()

    def _spawn_tool_call_tasks(
        self, tool_call: dict[str, Any], session: RealtimeVoiceSession
    ) -> None:
        calls = tool_call.get("functionCalls")
        if not isinstance(calls, list) or not calls:
            return

        valid_calls = [c for c in calls if isinstance(c, dict)]
        if not valid_calls:
            return

        # Fast synchronous stage/policy calls in a single batch return together in 1 packet;
        # long-running background calls (dispatch_teaching_stage / search_textbook_kb) run
        # independently so they never block fast calls or voice streaming.
        has_slow = any(
            str(c.get("name") or "")
            in {"dispatch_teaching_stage", "search_textbook_kb", "consult_problem_solver"}
            for c in valid_calls
        )
        if not has_slow or len(valid_calls) == 1:
            call_ids = [str(c.get("id") or "") for c in valid_calls if c.get("id")]
            task = asyncio.create_task(self._handle_tool_batch(valid_calls, session))
            if len(call_ids) == 1:
                self._tool_tasks[call_ids[0]] = task
                task.add_done_callback(lambda _t, cid=call_ids[0]: self._tool_tasks.pop(cid, None))
            else:
                self._anon_tool_tasks.add(task)
                task.add_done_callback(self._anon_tool_tasks.discard)
            return

        for single in valid_calls:
            cid = str(single.get("id") or "")
            task = asyncio.create_task(self._handle_tool_batch([single], session))
            if cid:
                self._tool_tasks[cid] = task
                task.add_done_callback(lambda _t, k=cid: self._tool_tasks.pop(k, None))
            else:
                self._anon_tool_tasks.add(task)
                task.add_done_callback(self._anon_tool_tasks.discard)

    async def _handle_tool_batch(
        self, calls: list[dict[str, Any]], session: RealtimeVoiceSession
    ) -> None:
        call_ts = time.monotonic()
        responses: list[dict[str, Any]] = []
        executed: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
        try:
            for call in calls:
                call_id = str(call.get("id") or "")
                name = str(call.get("name") or "")
                args = call.get("args") if isinstance(call.get("args"), dict) else {}
                if name == "dispatch_teaching_stage":
                    result = await self._run_native_nonblocking_stage_dispatch(args, session)
                    scheduling = "WHEN_IDLE"
                else:
                    result = await self._execute_single_tool(name, args, session)
                    if name in _SILENT_WHEN_OK_TOOLS and result.get("ok", True):
                        scheduling = "SILENT"
                    else:
                        scheduling = "WHEN_IDLE"
                responses.append(
                    {
                        "id": call_id,
                        "name": name,
                        "response": result,
                        "scheduling": scheduling,
                    }
                )
                executed.append((name, args, result))

            if responses:
                await self._send_upstream({"toolResponse": {"functionResponses": responses}})

            after_send_ts = time.monotonic()
            for name, args, result in executed:
                if name == "dispatch_teaching_stage" and result.get("mounted"):
                    topic = str(args.get("topic") or "互动白板")
                    vs = result.get("visual_summary")
                    summary_txt = ""
                    if isinstance(vs, dict):
                        summary_txt = str(vs.get("summary_text") or vs.get("summary") or "")[:160]
                    nudge = (
                        f"[系统通知：正中央白板已切换为《{topic}》（{summary_txt or '已挂载'}）。"
                        "学生正在看着白板等你讲解，请立刻用两三句话引导他观察白板并讲清楚，"
                        "必要时调用 operate_stage_control 演示，不要等学生催促“继续”。]"
                    )
                    self._schedule_narration_watchdog(
                        session, since_ts=after_send_ts, nudge_text=nudge
                    )
                elif name == "operate_stage_control" and result.get("ok"):
                    op = str(result.get("operation") or args.get("operation") or "operate")
                    tgt = str(result.get("target") or args.get("target") or "")
                    live_dom = (result.get("live_stage") or {}).get("live_dom") or {}
                    readouts = live_dom.get("readouts") if isinstance(live_dom, dict) else []
                    readout_txt = " / ".join(str(r) for r in (readouts or [])[:3]) or "画面已更新"
                    nudge = (
                        f"[系统通知：你刚刚在白板上执行了 {op}({tgt})，画面已经变化，当前读数：{readout_txt}。"
                        "请立刻用一两句话告诉学生这个变化说明了什么；如果你刚才已经讲过就简短承接，不要重复。]"
                    )
                    self._schedule_narration_watchdog(session, since_ts=call_ts, nudge_text=nudge)
                elif (
                    name == "stage_sandbox"
                    and result.get("ok")
                    and str(result.get("action") or args.get("action") or "")
                    in {"mount", "patch", "call"}
                ):
                    act = str(result.get("action") or args.get("action") or "patch")
                    sc_id = str(result.get("scene_id") or args.get("scene_id") or "")
                    live_dom = session.stage.describe_live_stage().get("live_dom") or {}
                    readouts = live_dom.get("readouts") if isinstance(live_dom, dict) else []
                    readout_txt = " / ".join(str(r) for r in (readouts or [])[:3]) or "画面已更新"
                    nudge = (
                        f"[系统通知：你刚刚在白板上执行了 {act}({sc_id})，画面已经变化，当前读数：{readout_txt}。"
                        "请立刻用一两句话告诉学生这个变化说明了什么；如果你刚才已经讲过就简短承接，不要重复。]"
                    )
                    self._schedule_narration_watchdog(
                        session, since_ts=call_ts, nudge_text=nudge, key="narration:sandbox"
                    )
                elif name == "consult_problem_solver" and result.get("ok"):
                    hint_l1 = str(result.get("unlocked_hint_l1") or "").strip()
                    nudge = (
                        f"[系统通知：后台解题模型已完成验算"
                        f"{f'（L1 引导：{hint_l1}）' if hint_l1 else ''}。"
                        "请立刻用一两句口语把关键思路或第一步启发讲给学生，不要剧透最终答案，也不要沉默。]"
                    )
                    self._schedule_narration_watchdog(
                        session, since_ts=after_send_ts, nudge_text=nudge, key="narration:solver"
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            cleaned = self._scrub(exc)
            logger.warning("Gemini Live tool call failed: %s", cleaned)
            with suppress(Exception):
                await session._send_json(make_event("error", detail=f"工具执行异常: {cleaned}"))

    async def _run_native_nonblocking_stage_dispatch(
        self, args: dict[str, Any], session: RealtimeVoiceSession
    ) -> dict[str, Any]:
        """Await Layer 2 + Layer 3 natively inside NON_BLOCKING toolCall without double-speaking."""
        self._stage_tool_used_in_turn = True
        session._stage_build_gen += 1
        gen = session._stage_build_gen
        topic = str(args.get("topic") or "概念讲解")
        learner_q = str(args.get("learner_question") or topic)
        goal = str(args.get("goal") or "")
        preferred_scene = str(args.get("preferred_scene") or "")
        raw_enable_thinking = args.get("enable_thinking")
        orch_kwargs: dict[str, Any] = {
            "topic": topic,
            "learner_question": learner_q,
            "goal": goal,
            "preferred_scene": preferred_scene,
        }
        if raw_enable_thinking is not None:
            orch_kwargs["enable_thinking"] = bool(raw_enable_thinking)

        result = await session.orchestrator.orchestrate_teaching_step(session, **orch_kwargs)
        if session._closed or session._stage_build_gen != gen:
            return {"ok": False, "superseded": True}

        if result.get("mounted"):
            # Let the browser iframe finish DOM mount & report real controls/bounding boxes
            await asyncio.sleep(0.38)

        # Wait briefly if client speakers are still playing the intro bridge sentence
        for _ in range(20):
            if session._closed or session._stage_build_gen != gen:
                return {"ok": False, "superseded": True}
            if not session.is_speaker_busy():
                break
            await asyncio.sleep(0.22)

        result["live_stage"] = session.stage.describe_live_stage()
        if result.get("mounted"):
            result["next_step_guidance"] = (
                "新互动白板已成功显示在屏幕正中央。请用精炼自然的一段话引导学生观察白板，并调用 operate_stage_control"
                "（如 sweep_slider 明确传入 from_value 与 to_value）边动滑块边讲解变化规律。"
            )
        return result

    def _launch_async_stage_build(
        self,
        session: RealtimeVoiceSession,
        *,
        gen: int,
        topic: str,
        learner_question: str,
        goal: str,
        preferred_scene: str,
    ) -> asyncio.Task[Any]:
        async def _runner() -> None:
            try:
                result = await session.orchestrator.orchestrate_teaching_step(
                    session,
                    topic=topic,
                    learner_question=learner_question,
                    goal=goal,
                    preferred_scene=preferred_scene,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                result = {"mounted": False, "error": str(exc) or exc.__class__.__name__}

            if session._closed or session._stage_build_gen != gen:
                return

            stage_info = (result.get("stage") or {}) if isinstance(result, dict) else {}
            mounted = bool(
                (result.get("mounted") if isinstance(result, dict) else False)
                or (stage_info.get("mounted") if isinstance(stage_info, dict) else False)
            )
            if mounted:
                await asyncio.sleep(0.42)

            # Wait until BOTH server state and client browser audio playback queue are idle
            for _ in range(32):
                if session._closed or session._stage_build_gen != gen:
                    return
                if not session.is_speaker_busy():
                    break
                await asyncio.sleep(0.25)

            if session._closed or session._stage_build_gen != gen:
                return

            if mounted:
                visual_summary = (
                    (result.get("visual_summary") if isinstance(result, dict) else None)
                    or (stage_info.get("visual_summary") if isinstance(stage_info, dict) else None)
                    or {}
                )
                summary_text = str(
                    visual_summary.get("summary_text") or visual_summary.get("summary") or ""
                ).strip()
                sliders = visual_summary.get("sliders") or []
                buttons = visual_summary.get("buttons") or []
                thinker = (result.get("thinker") or {}) if isinstance(result, dict) else {}
                raw_vp = thinker.get("verified_points")
                if isinstance(raw_vp, list):
                    vp_text = json.dumps(raw_vp[:3], ensure_ascii=False)
                elif isinstance(raw_vp, str) and raw_vp.strip():
                    vp_text = raw_vp.strip()[:220]
                else:
                    vp_text = ""
                hint_l1 = str(thinker.get("unlocked_hint_l1") or "").strip()
                notice = (
                    f"[系统通知：后台 Layer 2 已将《{topic}》的新互动白板成功挂载到学生屏幕正中央！"
                    f"{f' 白板概览：{summary_text}。' if summary_text else ''}"
                    f"{f' 可控滑块：{json.dumps(sliders, ensure_ascii=False)}。' if sliders else ''}"
                    f"{f' 可点按钮：{json.dumps(buttons, ensure_ascii=False)}。' if buttons else ''}"
                    f"{f' Layer 3 核验要点：{vp_text}。' if vp_text else ''}"
                    f"{f' L1引导提示：{hint_l1}。' if hint_l1 else ''}"
                    "请简短自然地提示学生看正中央的新白板，并调用 `operate_stage_control`（例如 `sweep_slider`）边演示边讲解！]"
                )
            else:
                err = (
                    str((result or {}).get("error") or "未知错误")
                    if isinstance(result, dict)
                    else "未知错误"
                )
                notice = f"[系统通知：后台构建《{topic}》白板未成功（{err}），请先用语言清晰引导，严禁假装白板已更新。]"

            with suppress(Exception):
                await self._send_upstream(
                    {
                        "clientContent": {
                            "turns": [{"role": "user", "parts": [{"text": notice}]}],
                            "turnComplete": True,
                        }
                    }
                )

        bg_task = asyncio.create_task(_runner(), name=f"bg-stage:{topic[:20]}")
        session._bg_stage_tasks.add(bg_task)
        bg_task.add_done_callback(session._bg_stage_tasks.discard)
        return bg_task

    async def _execute_single_tool(
        self, name: str, args: dict[str, Any], session: RealtimeVoiceSession
    ) -> dict[str, Any]:
        if name in {
            "render_stage_html",
            "operate_stage_control",
            "dispatch_teaching_stage",
            "stage_overlay",
            "stage_sandbox",
        }:
            self._stage_tool_used_in_turn = True

        if name == "consult_problem_solver":
            question = str(args.get("question") or "").strip()
            topic = str(args.get("topic") or "").strip()
            raw_et = args.get("enable_thinking")
            enable_thinking = bool(raw_et) if raw_et is not None else None
            return await session.orchestrator.solve_problem(
                session,
                question=question,
                topic=topic,
                enable_thinking=enable_thinking,
            )

        if name == "search_textbook_kb":
            query = str(args.get("query") or "").strip()
            subject = str(args.get("subject") or "").strip()
            kb_res = await session.orchestrator.search_textbook_kb(
                session, query=query, subject_hint=subject
            )
            return {
                "ok": kb_res["ok"],
                "matched_kbs": kb_res["matched_kbs"],
                "textbook_excerpts": kb_res["snippets"]
                or "未检索到精确匹配段落，请严格按中国高中对应必修课标常规定义讲解。",
            }

        if name == "render_stage_html":
            session._stage_build_gen += 1
            title = str(args.get("title") or "互动白板").strip()
            html = str(args.get("html") or "").strip()
            lower = html.lower()
            if not html or not any(tag in lower for tag in ("<svg", "<canvas", "<div", "<html")):
                return {
                    "ok": False,
                    "mounted": False,
                    "error": "html 内容无效或为空，必须包含完整的 SVG/Canvas/HTML 片段。",
                }
            scene_id = f"live_{uuid4().hex[:6]}"
            await session.emit_sandbox(
                StageSandboxAction(action="mount", scene_id=scene_id, html=html)
            )
            await session._send_json(
                make_event(
                    "layer.activity",
                    layer="talker",
                    model=self.model,
                    action="stage_mounted",
                    scene_id=scene_id,
                    topic=title,
                )
            )
            return {
                "ok": True,
                "mounted": True,
                "scene_id": scene_id,
                "title": title,
                "rendered_by": "layer1_talker",
            }

        if name == "operate_stage_control":
            if not session.stage.snapshot.sandbox_mounted:
                return {
                    "ok": False,
                    "error": "当前正中央白板为空，请先调用 dispatch_teaching_stage 构建白板。",
                    "live_stage": session.stage.describe_live_stage(),
                }
            operation = str(args.get("operation") or "click").strip().lower()
            if operation not in {"click", "set_value", "sweep_slider", "highlight_element"}:
                operation = "click"
            target = str(args.get("target") or "").strip()
            value = args.get("value")
            # Auto-upgrade set_value without value into a visible sweep_slider so it never no-ops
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
            await asyncio.sleep(0.32)
            return {
                "ok": True,
                "operation": operation,
                "target": target,
                "value": value,
                "callout_label": callout_label,
                "handoff_prompt": handoff_prompt,
                "live_stage": session.stage.describe_live_stage(),
            }

        if name == "inspect_stage_state":
            return {"ok": True, **session.stage.describe_live_stage()}

        if name == "dispatch_teaching_stage":
            session._stage_build_gen += 1
            gen = session._stage_build_gen
            topic = str(args.get("topic") or "概念讲解")
            learner_q = str(args.get("learner_question") or topic)
            goal = str(args.get("goal") or "")
            preferred_scene = str(args.get("preferred_scene") or "")
            if (
                resolve_preset_scene(preferred_scene, topic=topic, learner_question=learner_q)
                is not None
            ):
                return await session.orchestrator.orchestrate_teaching_step(
                    session,
                    topic=topic,
                    learner_question=learner_q,
                    goal=goal,
                    preferred_scene=preferred_scene,
                )
            self._launch_async_stage_build(
                session,
                gen=gen,
                topic=topic,
                learner_question=learner_q,
                goal=goal,
                preferred_scene=preferred_scene,
            )
            return {
                "ok": True,
                "status": "building_async",
                "mounted": False,
                "topic": topic,
                "instruction": (
                    "后台 Layer 2 正在极速构建新白板（约 8 秒完成并自动挂载）。"
                    "请先自然简短地做一句引入铺垫，不要假装新白板已经画好；挂载完成后系统会通知你。"
                ),
            }

        if name == "unlock_next_hint":
            hint = await session.reveal_next_hint()
            return {
                "ok": True,
                "hint": hint or "目前已是全部提示，请引导学生尝试作答。",
                "level": session.hint_level,
            }

        if name == "stage_overlay":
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

        if name == "stage_sandbox":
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
            if args.get("k") is not None:
                params["k"] = args["k"]
            if args.get("b") is not None:
                params["b"] = args["b"]

            patch_payload: dict[str, Any] = {"params": params} if params else {}
            await session.emit_sandbox(
                StageSandboxAction(
                    action=action,  # type: ignore[arg-type]
                    scene_id=scene_id,
                    html=html,
                    patch=patch_payload,
                    method=str(args.get("method") or ""),
                    args=params,
                    prompt=str(args.get("prompt") or ""),
                    focus_control=str(args.get("focus_control") or ""),
                )
            )
            return {"ok": True, "action": action, "scene_id": scene_id}

        if name == "set_turn_policy":
            await session.apply_turn_policy(
                TurnPolicy(
                    pause_grace_ms=max(300, int(args.get("pause_grace_ms") or 750)),
                    allow_proactive_hint=bool(args.get("allow_proactive_hint", True)),
                    scaffolding_level=max(1, min(4, int(args.get("scaffolding_level") or 1))),
                    reason=str(args.get("reason") or "gemini_live_policy"),
                )
            )
            return {"ok": True}

        if name == "end_realtime_session":
            reason = str(args.get("reason") or "user_voice_exit").strip()
            if session.is_speaker_busy():
                await session.request_graceful_end(reason=reason)
            else:
                await session._send_json(make_event("session.ended", reason=reason))
            return {"ok": True, "ended": True, "reason": reason}

        return await session.tool_bridge.invoke_registry_tool(name, args)

    async def close(self) -> None:
        self._closing = True
        self._standby = False
        if self._idle_watchdog_task is not None and not self._idle_watchdog_task.done():
            self._idle_watchdog_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await self._idle_watchdog_task
        self._idle_watchdog_task = None
        if self._commentary is not None:
            await self._commentary.close()
        self._commentary = None
        cancelled_tools = self._cancel_tool_tasks()
        for task in cancelled_tools:
            with suppress(asyncio.CancelledError, Exception):
                await task
        if self._recv_task is not None and not self._recv_task.done():
            self._recv_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._recv_task
        self._recv_task = None
        if self._ws is not None:
            with suppress(Exception):
                await self._ws.close()
        self._ws = None
