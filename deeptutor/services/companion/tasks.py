"""持久化委托。只有持有来源事件租约的执行者可以代用户操作。"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import sqlite3
from typing import TYPE_CHECKING

from .channels import Channels
from .events import Event, insert_event
from .queue import QueuedEvent
from .scheduler import Defer, Outcome

if TYPE_CHECKING:
    from .runtime import CompanionRuntime


def _key(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:32]


def result_files(row):
    steps = json.loads(row["progress_json"])
    return list({item["url"]: item for step in steps for item in step.get("files", [])}.values())


def _receipt(row: sqlite3.Row) -> dict:
    steps = json.loads(row["progress_json"])
    return {
        "last_tool": steps[-1]["tool"] if steps else "",
        "revision": row["revision"],
        "applied_revision": row["applied"],
        "steps": len(steps),
        "result_ref": row["reply_event"],
        "task_id": row["task_id"],
        "status": row["status"],
        "goal": json.loads(row["request_json"])["goal"],
        "topic": row["topic"],
    }


class TaskService:
    def __init__(self, runtime: CompanionRuntime):
        self.runtime = runtime
        self.store = runtime.store

    def _owner(self, conn: sqlite3.Connection, event: QueuedEvent) -> tuple[str, ...]:
        if event.kind != "user_message" or not self.runtime.queue.owns_current(conn, event):
            raise PermissionError("A current user turn is required")
        if not conn.execute(
            "SELECT 1 FROM events WHERE event_id=? AND kind='user_message' AND user_id=? AND companion_id=? AND topic=? AND COALESCE(json_extract(payload_json,'$.workspace_id'),'')=?",
            (
                event.event_id,
                event.user_id,
                event.companion_id,
                event.topic,
                event.payload.get("workspace_id", ""),
            ),
        ).fetchone():
            raise PermissionError("This turn belongs to a different conversation")
        Channels(self.store, event.user_id, event.companion_id).require(event.topic, conn)
        return (
            event.user_id,
            event.companion_id,
            event.topic,
            event.payload.get("workspace_id", ""),
        )

    def list(self, source: QueuedEvent, task_id: str = "") -> list[dict]:
        with self.store.tx() as conn:
            owner = self._owner(conn, source)
            return [
                _receipt(row)
                for row in conn.execute(
                    "SELECT * FROM background_tasks WHERE user_id=? AND companion_id=? AND topic=?"
                    " AND workspace_id=? AND (?='' OR task_id=?) ORDER BY created_at_ms DESC,rowid DESC LIMIT 30",
                    (*owner, task_id, task_id),
                )
            ]

    def delegate(
        self,
        source: QueuedEvent,
        operation_id: str,
        goal: str,
        *,
        context: str = "",
        materials: dict | None = None,
    ) -> dict:
        if not operation_id or not goal.strip():
            raise ValueError("A goal and operation ID are required")
        request = json.dumps(
            {"goal": goal.strip(), "context": context.strip(), **(materials or {})},
            ensure_ascii=False,
        )
        task_id = _key(source.event_id, operation_id)
        with self.store.tx() as conn:
            owner = self._owner(conn, source)
            now = self.runtime.now_ms()
            created = conn.execute(
                "INSERT INTO background_tasks(task_id,user_id,companion_id,topic,workspace_id,"
                "source_event,request_json,start_event,created_at_ms) VALUES(?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(task_id) DO NOTHING",
                (task_id, *owner, source.event_id, request, f"start:{task_id}:1", now),
            ).rowcount
            row = conn.execute(
                "SELECT * FROM background_tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            if row["request_json"] != request:
                raise ValueError("This operation already has a different goal")
            if created:
                insert_event(
                    conn,
                    source.target,
                    Event("task_start", {"task_id": task_id}),
                    event_id=f"start:{task_id}:1",
                    lane_key=f"task:{task_id}",
                    scheduled_at_ms=now,
                    now_ms=now,
                )
        self.runtime.wake_worker()
        return _receipt(row)

    def _get(self, conn, source, task_id):
        row = conn.execute(
            "SELECT * FROM background_tasks WHERE user_id=? AND companion_id=? AND topic=? AND workspace_id=? AND task_id=?",
            (*self._owner(conn, source), task_id),
        ).fetchone()
        if not row:
            raise PermissionError("Task not available in this conversation")
        return row

    def update(
        self, source: QueuedEvent, task_id: str, instruction: str, *, operation_id: str = ""
    ) -> dict:
        if not instruction.strip():
            raise ValueError("An instruction is required")
        with self.store.tx() as conn:
            row = self._get(conn, source, task_id)
            if row["status"] in {"cancelled", "cancelling"}:
                raise ValueError("Task already stopped")
            version = row["revision"] + 1
            now = self.runtime.now_ms()
            lane = f"task:{task_id}"
            update_id = "update:" + _key(source.event_id, operation_id, task_id, instruction)
            if not insert_event(
                conn,
                source.target,
                Event(
                    "task_update", {"task_id": task_id, "revision": version, "content": instruction}
                ),
                event_id=update_id,
                lane_key=lane,
                scheduled_at_ms=now,
                now_ms=now,
            ):
                return _receipt(row)
            # 补充由当前执行者读取，永远不作为新一轮独立领取。
            conn.execute("UPDATE events SET status='input' WHERE event_id=?", (update_id,))
            start = row["start_event"]
            status = row["status"]
            if status in {"completed", "failed"}:
                if status == "failed" and row["result"] == "effects_unknown":
                    raise ValueError("Verify the prior operation before requesting another task")
                status = "queued"
                start = f"start:{task_id}:{version}"
                insert_event(
                    conn,
                    source.target,
                    Event("task_start", {"task_id": task_id}),
                    event_id=start,
                    lane_key=lane,
                    scheduled_at_ms=now,
                    now_ms=now,
                )
            conn.execute(
                "UPDATE background_tasks SET revision=?,status=?,start_event=?,reply_event=NULL WHERE task_id=?",
                (version, status, start, task_id),
            )
            receipt = _receipt(self._get(conn, source, task_id))
        self.runtime.wake_worker()
        return receipt

    def cancel(self, source: QueuedEvent, task_id: str) -> dict:
        with self.store.tx() as conn:
            row = self._get(conn, source, task_id)
            if row["status"] in {"cancelled", "cancelling"}:
                return _receipt(row)
            if (
                row["reply_event"]
                and conn.execute(
                    "SELECT 1 FROM outbox WHERE event_id=? AND web_at_ms IS NOT NULL",
                    (row["reply_event"],),
                ).fetchone()
            ):
                # 已经发布的结果仍可追溯，撤回尚未发送的提醒。
                conn.execute(
                    """UPDATE outbox SET error_code='task_cancelled',
                       next_try_ms=CASE WHEN im_status='unknown' THEN next_try_ms ELSE 0 END
                       WHERE event_id=? AND (im_status IN ('pending','retry') OR
                            (im_status='unknown' AND next_try_ms>0))""",
                    (row["reply_event"],),
                )
                return _receipt(row)
            running = conn.execute(
                "SELECT 1 FROM events WHERE event_id=? AND status='running'", (row["start_event"],)
            ).fetchone()
            status = "cancelling" if running else "cancelled"
            conn.execute(
                "UPDATE background_tasks SET status=?,reply_event=NULL WHERE task_id=?",
                (status, task_id),
            )
            conn.execute(
                "UPDATE events SET status='skipped',detail='cancelled',finished_at_ms=?"
                " WHERE lane_key=? AND status IN ('pending','input')",
                (self.runtime.now_ms(), f"task:{task_id}"),
            )
            return _receipt(self._get(conn, source, task_id))

    def open(self, event: QueuedEvent) -> TaskRun | None:
        report = event.trigger_type == "task_completed"
        with self.store.tx() as conn:
            row = conn.execute(
                "SELECT * FROM background_tasks WHERE task_id=? AND user_id=? AND companion_id=?"
                " AND topic=? AND CASE WHEN ? THEN reply_event ELSE start_event END=?",
                (
                    event.payload.get("task_id"),
                    event.user_id,
                    event.companion_id,
                    event.topic,
                    report,
                    event.event_id,
                ),
            ).fetchone()
            if not row or not self.runtime.queue.owns_current(conn, event):
                return None
            Channels(self.store, event.user_id, event.companion_id).require(event.topic, conn)
            if not report:
                if row["status"] not in {"queued", "running"}:
                    return None
                conn.execute(
                    "UPDATE background_tasks SET status='running' WHERE task_id=?",
                    (row["task_id"],),
                )
            brief = json.loads(row["request_json"])
            if report:
                brief = {
                    "goal": brief["goal"],
                    "status": row["status"],
                    "handoff_tools": [
                        step["tool"] for step in brief.get("handoff", {}).get("steps", [])
                    ],
                    "result": row["result"],
                    "files": result_files(row),
                }
            else:
                brief["steps"] = json.loads(row["progress_json"])
                if row["result"]:
                    brief["previous_result"] = row["result"]
            job = TaskRun(self, event, row["workspace_id"], brief, report, row["revision"])
            if not report:
                brief["updates"] = [item["content"] for item in job.adopt(conn, 0)]
            else:
                brief["updates"] = [item["content"] for item in job.updates(conn, 0)]
            return job

    def commit(self, event: QueuedEvent, result: Outcome | Defer) -> Outcome | Defer:
        """持有执行权时，确认首信、保存成果和给频道发信一起提交。"""
        with self.store.tx() as conn:
            if not self.runtime.queue.owns_current(conn, event):
                return Outcome(event.event_id, "lost_lease")
            row = conn.execute(
                "SELECT * FROM background_tasks WHERE start_event=?", (event.event_id,)
            ).fetchone()
            if not row:
                self.runtime.queue.finish(event, "skipped", detail="unknown_task", conn=conn)
                return Outcome(event.event_id, "skipped", "unknown_task")
            now = self.runtime.now_ms()
            effects = conn.execute(
                "SELECT effects_started FROM events WHERE event_id=?", (event.event_id,)
            ).fetchone()[0]
            if row["status"] in {"cancelling", "cancelled"}:
                outcome = Outcome(event.event_id, "skipped", "cancelled")
                conn.execute(
                    "UPDATE background_tasks SET status='cancelled' WHERE start_event=?",
                    (event.event_id,),
                )
            else:
                if effects:
                    result = Outcome(event.event_id, "failed", "effects_unknown")
                elif row["applied"] < row["revision"] and row["status"] == "running":
                    return Defer(now, "updated", superseded=True)
                elif isinstance(result, Defer):
                    return result
                outcome = result
                # 详细异常保留在事件记录里，交付回合只接收可解释的失败原因。
                if isinstance(result, TaskResult):
                    text = result.text
                else:
                    text = (
                        result.detail
                        if result.detail
                        in {"effects_unknown", "permission_changed", "empty_result"}
                        else "execution_failed"
                    )
                _save_result(conn, row, outcome.status, text, now)
            if not self.runtime.queue.finish(
                event, outcome.status, detail=outcome.detail, conn=conn
            ):
                raise RuntimeError("Task lease expired during commit")
        self.runtime.wake_worker()
        return outcome


@dataclass(frozen=True, kw_only=True)
class TaskResult(Outcome):
    text: str = field(repr=False)


def recover_tasks(conn: sqlite3.Connection, now: int):
    """与收件箱回收在同一事务中结束已取消或可能已产生外部影响的任务。"""
    expired = conn.execute(
        "SELECT b.* FROM events e JOIN background_tasks b ON b.start_event=e.event_id"
        " WHERE e.status='running' AND e.lease_until_ms<=?"
        " AND (e.effects_started=1 OR b.status='cancelling')",
        (now,),
    ).fetchall()
    for row in expired:
        if row["status"] == "cancelling":
            conn.execute(
                "UPDATE background_tasks SET status='cancelled' WHERE task_id=?", (row["task_id"],)
            )
            conn.execute(
                "UPDATE events SET status='skipped',detail='cancelled',finished_at_ms=?,"
                " lease_token='',lease_until_ms=0 WHERE event_id=?",
                (now, row["start_event"]),
            )
        else:
            _save_result(conn, row, "failed", "effects_unknown", now)


def _save_result(conn, row, status, text, now):
    from .events import Target

    conn.execute(
        "UPDATE events SET status='skipped',detail='not_applied',finished_at_ms=?"
        " WHERE lane_key=? AND status='input'",
        (now, "task:" + row["task_id"]),
    )
    reply_id = f"complete:{row['task_id']}:{row['revision']}"
    conn.execute(
        "UPDATE background_tasks SET status=?,result=?,reply_event=? WHERE task_id=?",
        (status, text, reply_id, row["task_id"]),
    )
    insert_event(
        conn,
        Target(row["user_id"], row["companion_id"], row["topic"]),
        Event("task_completed", {"task_id": row["task_id"], "revision": row["revision"]}),
        event_id=reply_id,
        scheduled_at_ms=now,
        now_ms=now,
    )


@dataclass
class TaskRun:
    service: TaskService
    event: QueuedEvent
    workspace_id: str
    brief: dict
    report: bool
    revision: int
    tools: set[str] = field(default_factory=set)

    def updates(self, conn, after):
        return [
            {"command_id": row["event_id"], "content": row["content"]}
            for row in conn.execute(
                "SELECT event_id,json_extract(payload_json,'$.content') AS content FROM events WHERE lane_key=?"
                " AND trigger_type='task_update' AND json_extract(payload_json,'$.revision')>? ORDER BY rowid",
                ("task:" + self.event.payload["task_id"], after),
            )
        ]

    def adopt(self, conn, after):
        inputs = self.updates(conn, after)
        conn.execute(
            "UPDATE events SET status='completed',detail='adopted',finished_at_ms=? WHERE lane_key=? AND status='input'",
            (self.service.runtime.now_ms(), self.event.lane_key),
        )

        conn.execute(
            "UPDATE background_tasks SET applied=? WHERE start_event=?",
            (self.revision, self.event.event_id),
        )

        return inputs

    def _current(self, conn):
        if not self.service.runtime.queue.owns_current(conn, self.event):
            raise PermissionError("The task lease has expired")
        if self.report:
            return self.revision
        row = conn.execute(
            "SELECT revision FROM background_tasks WHERE start_event=? AND status='running'",
            (self.event.event_id,),
        ).fetchone()
        if not row:
            raise PermissionError("Task stopped")
        return row[0]

    def drain(self):
        with self.service.store.tx() as conn:
            previous = self.revision
            self.revision = self._current(conn)
            return self.adopt(conn, previous) if self.revision != previous else []

    def check(self):
        with self.service.store.tx() as conn:
            if self._current(conn) != self.revision:
                raise PermissionError("Task instructions have changed")

    def checkpoint(self, steps: list[dict]):
        """只凭当前租约记录已返回的工具回执。刚收到的补充在下轮采用。"""
        if self.report or not steps:
            return
        with self.service.store.tx() as conn:
            if not self.service.runtime.queue.owns_current(conn, self.event):
                raise PermissionError("The task lease has expired")
            saved = self.brief["steps"] + steps
            conn.execute(
                "UPDATE background_tasks SET progress_json=? WHERE start_event=?",
                (json.dumps(saved, ensure_ascii=False), self.event.event_id),
            )
            conn.execute(
                "UPDATE events SET effects_started=0 WHERE event_id=?", (self.event.event_id,)
            )
        self.brief["steps"] = saved

    def begin_tool(self, name):
        if self.report or name not in self.tools:
            return False
        with self.service.store.tx() as conn:
            if self._current(conn) != self.revision:
                return False
            conn.execute(
                "UPDATE events SET effects_started=1 WHERE event_id=?", (self.event.event_id,)
            )
            return True
