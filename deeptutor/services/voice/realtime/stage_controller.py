"""Hybrid Route-C stage controller (SVG overlay + Live HTML sandbox + Visualizer)."""

from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any

from .protocol import StageOverlayAction, StageSandboxAction, make_event


@dataclass(slots=True)
class StageStateSnapshot:
    """Tracks current shared stage owner, scene, params, visual feeds, and action log."""

    scene_id: str = ""
    owner: str = "idle"  # "ai" | "user" | "idle"
    handoff_prompt: str = ""
    sandbox_mounted: bool = False
    params: dict[str, Any] = field(default_factory=dict)
    overlay: dict[str, Any] | None = None
    live_dom: dict[str, Any] = field(default_factory=dict)
    last_visual_frame_ts: float = 0.0
    screen_share_active: bool = False
    camera_active: bool = False
    action_history: list[dict[str, Any]] = field(default_factory=list)


class StageController:
    """Synchronizes model-driven progressive stage actions and user UI events."""

    def __init__(self) -> None:
        self.snapshot = StageStateSnapshot()

    def build_overlay_event(self, action: StageOverlayAction) -> dict[str, Any]:
        payload = action.to_payload()
        self.snapshot.overlay = None if action.action == "clear" else payload
        event = make_event("stage.overlay", **payload)
        self._record("stage.overlay", payload)
        return event

    def build_sandbox_event(self, action: StageSandboxAction) -> dict[str, Any]:
        payload = action.to_payload()
        if action.action == "mount":
            if str(action.html or "").strip():
                self.snapshot.scene_id = action.scene_id or self.snapshot.scene_id or "default"
                self.snapshot.sandbox_mounted = True
                self.snapshot.owner = "ai"
                self.snapshot.handoff_prompt = ""
                self.snapshot.live_dom = {
                    "mounted": True,
                    "empty": False,
                    "scene_id": self.snapshot.scene_id,
                }
        elif action.action == "clear":
            self.snapshot.scene_id = ""
            self.snapshot.sandbox_mounted = False
            self.snapshot.live_dom = {}
            self.snapshot.owner = "idle"
            self.snapshot.handoff_prompt = ""
        elif action.action == "operate":
            self.snapshot.owner = "ai"
            self.snapshot.handoff_prompt = ""
        elif action.action == "patch":
            self.snapshot.owner = "ai"
            self.snapshot.handoff_prompt = ""
            if isinstance(action.patch.get("params"), dict):
                self.snapshot.params.update(action.patch["params"])
        elif action.action == "call":
            self.snapshot.owner = "ai"
            self.snapshot.handoff_prompt = ""
            if isinstance(action.args, dict):
                self.snapshot.params.update(action.args)
        elif action.action == "handoff":
            self.snapshot.owner = "user"
            self.snapshot.handoff_prompt = str(action.prompt or "").strip()
        event = make_event("stage.sandbox", **payload)
        self._record("stage.sandbox", payload)
        return event

    def build_visualizer_event(
        self,
        *,
        renderer: str,
        payload: dict[str, Any],
        presentation: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body = {
            "schema_version": "deeptutor.visualization/v1",
            "renderer": renderer,
            "payload": payload,
            "presentation": presentation or {},
        }
        self._record("stage.visualizer", body)
        return make_event("stage.visualizer", **body)

    def ingest_ui_event(self, event_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Update local stage state when the learner interacts with the stage."""
        self.snapshot.owner = "user"
        self.snapshot.handoff_prompt = ""
        if isinstance(payload, dict):
            for key, value in payload.items():
                if key in {
                    "k",
                    "b",
                    "theta",
                    "mass",
                    "spread_deg",
                    "weight",
                    "a",
                    "x0",
                    "mode",
                    "slope",
                    "intercept",
                    "revealed",
                    "index",
                    "answer",
                    "value",
                }:
                    self.snapshot.params[key] = value
            if isinstance(payload.get("params"), dict):
                self.snapshot.params.update(payload["params"])
        record = {"event": event_name, "payload": payload}
        self._record("ui.event", record)
        return record

    def ingest_stage_state(self, state: dict[str, Any]) -> None:
        """Merge periodic or explicit stage state snapshot from frontend."""
        if not isinstance(state, dict):
            return
        self.snapshot.live_dom = dict(state)
        if "mounted" in state:
            self.snapshot.sandbox_mounted = bool(state.get("mounted"))
            if not self.snapshot.sandbox_mounted:
                self.snapshot.scene_id = ""
        if state.get("scene_id"):
            self.snapshot.scene_id = str(state["scene_id"])
        if isinstance(state.get("params"), dict):
            self.snapshot.params.update(state["params"])

    def set_video_feed_status(self, *, source: str, active: bool) -> None:
        if source == "screen":
            self.snapshot.screen_share_active = active
        elif source == "camera":
            self.snapshot.camera_active = active

    def mark_visual_frame(self) -> None:
        """Record timestamp when a real whiteboard JPEG frame was forwarded to Layer 1."""
        self.snapshot.last_visual_frame_ts = time.time()

    def describe_live_stage(self) -> dict[str, Any]:
        """Return ground-truth live whiteboard state (including layout visibility) for Layer 1."""
        live_dom = self.snapshot.live_dom or {}
        mounted = bool(self.snapshot.sandbox_mounted)
        if "mounted" in live_dom:
            mounted = bool(live_dom.get("mounted"))
        visually_blank = not mounted or bool(live_dom.get("visually_blank", False))
        return {
            "mounted": mounted,
            "visually_blank": visually_blank,
            "scene_id": self.snapshot.scene_id if mounted else "",
            "owner": self.snapshot.owner,
            "live_dom": live_dom if mounted else {"mounted": False, "empty": True},
            "script_error": live_dom.get("script_error") or "",
            "screen_share_active": self.snapshot.screen_share_active,
            "camera_active": self.snapshot.camera_active,
            "has_recent_visual_frame": (
                self.snapshot.last_visual_frame_ts > 0
                and (time.time() - self.snapshot.last_visual_frame_ts) < 30.0
            ),
        }

    def _record(self, kind: str, payload: dict[str, Any]) -> None:
        self.snapshot.action_history.append({"kind": kind, "payload": payload})
        if len(self.snapshot.action_history) > 100:
            self.snapshot.action_history = self.snapshot.action_history[-100:]
