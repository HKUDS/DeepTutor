"""Redis Streams coordinator for multiple Uvicorn worker processes."""

from __future__ import annotations

from bisect import bisect_right
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import time
from typing import Any

from .types import BackgroundCommand, LeaderLease, TurnCommand, TurnLease


class CoordinationUnavailableError(RuntimeError):
    """Raised when Redis cannot uphold the runtime coordination contract."""


_ACQUIRE_TURN_LUA = """
local session_key = KEYS[1]
local turn_key = KEYS[2]
local fence_key = KEYS[3]
local leases_key = KEYS[4]
local turn_id = ARGV[1]
local session_id = ARGV[2]
local owner_id = ARGV[3]
local ttl_ms = tonumber(ARGV[4])
if redis.call('EXISTS', session_key) == 1 and redis.call('PTTL', session_key) > 0 then
  return nil
end
redis.call('DEL', session_key)
local token = redis.call('INCR', fence_key)
local now = redis.call('TIME')
local expires = (tonumber(now[1]) * 1000) + math.floor(tonumber(now[2]) / 1000) + ttl_ms
redis.call('HSET', session_key, 'turn_id', turn_id, 'session_id', session_id,
  'owner_id', owner_id, 'fencing_token', token)
redis.call('HSET', turn_key, 'turn_id', turn_id, 'session_id', session_id,
  'owner_id', owner_id, 'fencing_token', token)
redis.call('PEXPIRE', session_key, ttl_ms)
redis.call('PEXPIRE', turn_key, ttl_ms)
redis.call('ZADD', leases_key, expires, turn_id)
return {token, expires}
"""

_RENEW_TURN_LUA = """
local turn_key = KEYS[1]
local session_key = KEYS[2]
local leases_key = KEYS[3]
local turn_id = ARGV[1]
local session_id = ARGV[2]
local owner_id = ARGV[3]
local token = ARGV[4]
local ttl_ms = tonumber(ARGV[5])
if redis.call('HGET', turn_key, 'owner_id') ~= owner_id or
   redis.call('HGET', turn_key, 'fencing_token') ~= token or
   redis.call('HGET', turn_key, 'session_id') ~= session_id or
   redis.call('HGET', session_key, 'turn_id') ~= turn_id then
  return nil
end
local now = redis.call('TIME')
local expires = (tonumber(now[1]) * 1000) + math.floor(tonumber(now[2]) / 1000) + ttl_ms
redis.call('PEXPIRE', turn_key, ttl_ms)
redis.call('PEXPIRE', session_key, ttl_ms)
redis.call('ZADD', leases_key, expires, turn_id)
return expires
"""

_RELEASE_TURN_LUA = """
local turn_key = KEYS[1]
local session_key = KEYS[2]
local leases_key = KEYS[3]
local turn_id = ARGV[1]
local owner_id = ARGV[2]
local token = ARGV[3]
if redis.call('HGET', turn_key, 'owner_id') ~= owner_id or
   redis.call('HGET', turn_key, 'fencing_token') ~= token then
  return 0
end
if redis.call('HGET', session_key, 'turn_id') == turn_id then
  redis.call('DEL', session_key)
end
redis.call('DEL', turn_key)
redis.call('ZREM', leases_key, turn_id)
return 1
"""

_PUBLISH_EVENT_LUA = """
local stream_key = KEYS[1]
local payload_key = KEYS[2]
local seq_key = KEYS[3]
local requested_seq = tonumber(ARGV[1])
local raw_payload = ARGV[2]
local retention = tonumber(ARGV[3])
local seq
if requested_seq > 0 then
  seq = requested_seq
  local current = tonumber(redis.call('GET', seq_key) or '0')
  if seq > current then redis.call('SET', seq_key, seq) end
else
  seq = redis.call('INCR', seq_key)
end
local existing = redis.call('HGET', payload_key, tostring(seq))
if existing then return {-1, existing} end
-- Python supplies a JSON object without seq and with turn_id populated.
-- Splice in the atomically allocated sequence without a cjson round trip:
-- Redis Lua otherwise changes [] to {} and rounds large integer payloads.
local encoded = '{"seq":' .. tostring(seq) .. ',' .. string.sub(raw_payload, 2)
redis.call('HSET', payload_key, tostring(seq), encoded)
redis.call('XADD', stream_key, '*', 'seq', tostring(seq), 'payload', encoded)
redis.call('EXPIRE', stream_key, retention)
redis.call('EXPIRE', payload_key, retention)
redis.call('EXPIRE', seq_key, retention)
return {seq, encoded}
"""

_SUBMIT_COMMAND_LUA = """
local stream_key = KEYS[1]
local dedupe_key = KEYS[2]
local retention = tonumber(ARGV[1])
local payload = ARGV[2]
if not redis.call('SET', dedupe_key, '1', 'EX', retention, 'NX') then return nil end
local stream_id = redis.call('XADD', stream_key, '*', 'payload', payload)
redis.call('EXPIRE', stream_key, retention)
return stream_id
"""

_ACQUIRE_LEADER_LUA = """
local leader_key = KEYS[1]
local fence_key = KEYS[2]
local owner_id = ARGV[1]
local ttl_ms = tonumber(ARGV[2])
if redis.call('EXISTS', leader_key) == 1 and redis.call('PTTL', leader_key) > 0 then
  return nil
end
redis.call('DEL', leader_key)
local token = redis.call('INCR', fence_key)
local now = redis.call('TIME')
local expires = (tonumber(now[1]) * 1000) + math.floor(tonumber(now[2]) / 1000) + ttl_ms
redis.call('HSET', leader_key, 'owner_id', owner_id, 'fencing_token', token)
redis.call('PEXPIRE', leader_key, ttl_ms)
return {token, expires}
"""

_RENEW_LEADER_LUA = """
local leader_key = KEYS[1]
local owner_id = ARGV[1]
local token = ARGV[2]
local ttl_ms = tonumber(ARGV[3])
if redis.call('HGET', leader_key, 'owner_id') ~= owner_id or
   redis.call('HGET', leader_key, 'fencing_token') ~= token then
  return nil
end
local now = redis.call('TIME')
local expires = (tonumber(now[1]) * 1000) + math.floor(tonumber(now[2]) / 1000) + ttl_ms
redis.call('PEXPIRE', leader_key, ttl_ms)
return expires
"""

_RELEASE_LEADER_LUA = """
if redis.call('HGET', KEYS[1], 'owner_id') ~= ARGV[1] or
   redis.call('HGET', KEYS[1], 'fencing_token') ~= ARGV[2] then
  return 0
end
redis.call('DEL', KEYS[1])
return 1
"""

_ACK_BACKGROUND_COMMAND_LUA = """
local leader_key = KEYS[1]
local cursor_key = KEYS[2]
local stream_id = ARGV[1]
local owner_id = ARGV[2]
local token = ARGV[3]
if owner_id ~= '' and (
   redis.call('HGET', leader_key, 'owner_id') ~= owner_id or
   redis.call('HGET', leader_key, 'fencing_token') ~= token) then
  return 0
end
redis.call('SET', cursor_key, stream_id)
return 1
"""


def _decode(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


@dataclass(frozen=True, slots=True)
class _StreamCheckpoint:
    """Verified stream boundary where every entry <= stream_id has seq <= max_seq."""

    max_seq: int
    parsed_id: tuple[int, int]
    stream_id: str
    boundary_seq: int
    boundary_payload_sha256: bytes


def _parse_stream_id(stream_id: str) -> tuple[int, int] | None:
    if "-" not in stream_id:
        return None
    ms_part, seq_part = stream_id.split("-", 1)
    if not (ms_part.isascii() and ms_part.isdigit() and seq_part.isascii() and seq_part.isdigit()):
        return None
    return (int(ms_part), int(seq_part))


def _field_value(fields: dict[Any, Any], byte_key: bytes, str_key: str, default: Any = None) -> Any:
    raw = fields.get(byte_key)
    if raw is not None:
        return raw
    return fields.get(str_key, default)


def _payload_digest(raw_payload: Any) -> bytes:
    if isinstance(raw_payload, bytes):
        data = raw_payload
    elif isinstance(raw_payload, (bytearray, memoryview)):
        data = bytes(raw_payload)
    else:
        data = str(raw_payload).encode("utf-8")
    return hashlib.sha256(data).digest()


def _matches_boundary(row: tuple[Any, dict[Any, Any]], checkpoint: _StreamCheckpoint) -> bool:
    raw_stream_id, fields = row
    if _decode(raw_stream_id) != checkpoint.stream_id:
        return False
    raw_seq = _field_value(fields, b"seq", "seq", None)
    if raw_seq is None:
        return False
    try:
        seq = int(_decode(raw_seq))
    except (TypeError, ValueError):
        return False
    if seq != checkpoint.boundary_seq:
        return False
    raw_payload = _field_value(fields, b"payload", "payload", None)
    if raw_payload is None:
        return False
    return _payload_digest(raw_payload) == checkpoint.boundary_payload_sha256


class RedisCoordinator:
    mode = "redis"
    _MAX_TRACKED_TURNS = 1024
    _MAX_CHECKPOINTS_PER_TURN = 128
    _CHECKPOINT_STRIDE = 32
    _RECENT_CHECKPOINTS_KEPT = 32

    def __init__(
        self,
        redis_url: str,
        *,
        key_prefix: str = "deeptutor",
        lease_ttl_seconds: float = 30.0,
        stream_retention_seconds: int = 86_400,
        client: Any | None = None,
    ) -> None:
        if not redis_url and client is None:
            raise ValueError("redis_url is required for Redis coordination")
        self.redis_url = redis_url
        self.key_prefix = key_prefix.strip(":") or "deeptutor"
        self.lease_ttl_seconds = float(lease_ttl_seconds)
        self.stream_retention_seconds = max(60, int(stream_retention_seconds))
        self._owns_client = client is None
        if client is None:
            from redis.asyncio import Redis  # type: ignore[import-untyped]

            client = Redis.from_url(redis_url, decode_responses=False)
        self.client = client
        self._stream_checkpoints: OrderedDict[str, list[_StreamCheckpoint]] = OrderedDict()
        self._cache_epoch = 0

    def _key(self, *parts: str) -> str:
        return ":".join((self.key_prefix, *parts))

    @property
    def _ttl_ms(self) -> int:
        return max(1, round(self.lease_ttl_seconds * 1000))

    async def acquire_turn(self, turn_id: str, session_id: str, owner_id: str) -> TurnLease | None:
        try:
            result = await self.client.eval(
                _ACQUIRE_TURN_LUA,
                4,
                self._key("lease", "session", session_id),
                self._key("lease", "turn", turn_id),
                self._key("fence", "turn"),
                self._key("leases", "turns"),
                turn_id,
                session_id,
                owner_id,
                self._ttl_ms,
            )
        except Exception as exc:
            raise CoordinationUnavailableError("Redis turn lease acquisition failed") from exc
        if not result:
            return None
        return TurnLease(
            turn_id,
            session_id,
            owner_id,
            int(result[0]),
            int(result[1]) / 1000,
        )

    async def renew_turn(self, lease: TurnLease) -> TurnLease | None:
        try:
            expires = await self.client.eval(
                _RENEW_TURN_LUA,
                3,
                self._key("lease", "turn", lease.turn_id),
                self._key("lease", "session", lease.session_id),
                self._key("leases", "turns"),
                lease.turn_id,
                lease.session_id,
                lease.owner_id,
                lease.fencing_token,
                self._ttl_ms,
            )
        except Exception as exc:
            raise CoordinationUnavailableError("Redis turn lease renewal failed") from exc
        return replace_lease_expiry(lease, expires) if expires else None

    async def release_turn(self, lease: TurnLease) -> bool:
        try:
            released = await self.client.eval(
                _RELEASE_TURN_LUA,
                3,
                self._key("lease", "turn", lease.turn_id),
                self._key("lease", "session", lease.session_id),
                self._key("leases", "turns"),
                lease.turn_id,
                lease.owner_id,
                lease.fencing_token,
            )
            return bool(released)
        except Exception as exc:
            raise CoordinationUnavailableError("Redis turn lease release failed") from exc

    async def get_lease(self, turn_id: str) -> TurnLease | None:
        key = self._key("lease", "turn", turn_id)
        try:
            values, ttl = await self.client.hgetall(key), await self.client.pttl(key)
        except Exception as exc:
            raise CoordinationUnavailableError("Redis turn lease lookup failed") from exc
        if not values or int(ttl) <= 0:
            return None
        decoded = {_decode(key): _decode(value) for key, value in values.items()}
        return TurnLease(
            turn_id=decoded.get("turn_id", turn_id),
            session_id=decoded.get("session_id", ""),
            owner_id=decoded.get("owner_id", ""),
            fencing_token=int(decoded.get("fencing_token", 0)),
            expires_at=time.time() + int(ttl) / 1000,
        )

    async def list_expired_turn_ids(self) -> list[str]:
        try:
            turn_ids = await self.client.zrangebyscore(
                self._key("leases", "turns"), "-inf", int(time.time() * 1000)
            )
            expired: list[str] = []
            for raw_turn_id in turn_ids:
                turn_id = _decode(raw_turn_id)
                if not await self.client.exists(self._key("lease", "turn", turn_id)):
                    expired.append(turn_id)
            return sorted(expired)
        except Exception as exc:
            raise CoordinationUnavailableError("Redis recovery scan failed") from exc

    async def acknowledge_expired_turn(self, turn_id: str) -> None:
        try:
            await self.client.zrem(self._key("leases", "turns"), turn_id)
        except Exception as exc:
            raise CoordinationUnavailableError("Redis recovery acknowledgement failed") from exc

    async def publish_event(self, turn_id: str, event: dict[str, Any]) -> dict[str, Any]:
        requested_seq = int(event.get("seq") or 0)
        payload = dict(event)
        payload.pop("seq", None)
        payload["turn_id"] = payload.get("turn_id") or turn_id
        try:
            result = await self.client.eval(
                _PUBLISH_EVENT_LUA,
                3,
                self._key("events", turn_id),
                self._key("event_payloads", turn_id),
                self._key("event_seq", turn_id),
                requested_seq,
                json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str),
                self.stream_retention_seconds,
            )
        except Exception as exc:
            raise CoordinationUnavailableError("Redis event publication failed") from exc
        persisted = json.loads(_decode(result[1]))
        if int(result[0]) == -1:
            candidate = dict(event)
            candidate["turn_id"] = candidate.get("turn_id") or turn_id
            candidate["seq"] = requested_seq
            if candidate != persisted:
                raise ValueError(f"Turn event conflict: {turn_id} seq={requested_seq}")
        return persisted

    @classmethod
    def _compact_checkpoints(cls, checkpoints: list[_StreamCheckpoint]) -> list[_StreamCheckpoint]:
        while len(checkpoints) > cls._MAX_CHECKPOINTS_PER_TURN:
            cutoff = len(checkpoints) - cls._RECENT_CHECKPOINTS_KEPT
            checkpoints = checkpoints[:cutoff:2] + checkpoints[cutoff:]
        return checkpoints

    @classmethod
    def _append_checkpoint(
        cls,
        checkpoints: list[_StreamCheckpoint],
        item: _StreamCheckpoint,
    ) -> list[_StreamCheckpoint]:
        if checkpoints:
            prev = checkpoints[-1]
            if item.parsed_id <= prev.parsed_id:
                return checkpoints
            if item.max_seq <= prev.max_seq:
                checkpoints[-1] = _StreamCheckpoint(
                    max_seq=prev.max_seq,
                    parsed_id=item.parsed_id,
                    stream_id=item.stream_id,
                    boundary_seq=item.boundary_seq,
                    boundary_payload_sha256=item.boundary_payload_sha256,
                )
                return checkpoints
        checkpoints.append(item)
        if len(checkpoints) > cls._MAX_CHECKPOINTS_PER_TURN:
            return cls._compact_checkpoints(checkpoints)
        return checkpoints

    def _lookup_stream_checkpoint(self, turn_id: str, cursor: int) -> _StreamCheckpoint | None:
        if cursor <= 0:
            return None
        checkpoints = self._stream_checkpoints.get(turn_id)
        if not checkpoints:
            return None
        self._stream_checkpoints.move_to_end(turn_id)
        index = bisect_right(checkpoints, cursor, key=lambda item: item.max_seq) - 1
        if index < 0:
            return None
        return checkpoints[index]

    def _invalidate_turn_checkpoints(self, turn_id: str) -> None:
        self._stream_checkpoints.pop(turn_id, None)
        self._cache_epoch += 1

    def _record_stream_checkpoints(
        self,
        turn_id: str,
        updates: list[_StreamCheckpoint],
        *,
        full_scan: bool,
        start_epoch: int,
        start_tip: tuple[int, int] | None,
    ) -> None:
        if self._cache_epoch != start_epoch:
            return
        existing = self._stream_checkpoints.get(turn_id)
        current_tip = existing[-1].parsed_id if existing else None
        if full_scan:
            changed_concurrently = current_tip != start_tip
            if not updates:
                if not changed_concurrently and turn_id in self._stream_checkpoints:
                    self._invalidate_turn_checkpoints(turn_id)
                return
            if (
                changed_concurrently
                and current_tip is not None
                and current_tip >= updates[-1].parsed_id
            ):
                return
            if (
                not changed_concurrently
                and current_tip is not None
                and updates[-1].parsed_id < current_tip
            ):
                self._cache_epoch += 1
            merged = self._compact_checkpoints(updates)
        else:
            if not updates or existing is None:
                return
            merged = existing
            for item in updates:
                merged = self._append_checkpoint(merged, item)
        self._stream_checkpoints[turn_id] = merged
        self._stream_checkpoints.move_to_end(turn_id)
        while len(self._stream_checkpoints) > self._MAX_TRACKED_TURNS:
            self._stream_checkpoints.popitem(last=False)

    async def read_events(self, turn_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        cursor = max(0, int(after_seq))
        stream_key = self._key("events", turn_id)
        checkpoint = self._lookup_stream_checkpoint(turn_id, cursor)
        start_epoch = self._cache_epoch
        existing = self._stream_checkpoints.get(turn_id)
        start_tip = existing[-1].parsed_id if existing else None
        full_scan = checkpoint is None
        running_max = 0

        if checkpoint is not None:
            try:
                rows = await self.client.xrange(stream_key, min=checkpoint.stream_id, max="+")
            except Exception as exc:
                raise CoordinationUnavailableError("Redis event replay failed") from exc
            if rows and _matches_boundary(rows[0], checkpoint):
                scan_rows = rows[1:]
                running_max = checkpoint.max_seq
            else:
                # Cached boundary is missing or changed (eviction, recreation,
                # or rollback): drop stale checkpoints and run an authoritative scan.
                self._invalidate_turn_checkpoints(turn_id)
                start_epoch = self._cache_epoch
                start_tip = None
                full_scan = True
                try:
                    scan_rows = await self.client.xrange(stream_key, min="-", max="+")
                except Exception as exc:
                    raise CoordinationUnavailableError("Redis event replay failed") from exc
        else:
            try:
                scan_rows = await self.client.xrange(stream_key, min="-", max="+")
            except Exception as exc:
                raise CoordinationUnavailableError("Redis event replay failed") from exc

        events: list[dict[str, Any]] = []
        updates: list[_StreamCheckpoint] = []
        last_index = len(scan_rows) - 1
        cache_valid = True
        for index, (raw_stream_id, fields) in enumerate(scan_rows):
            stream_id = _decode(raw_stream_id)
            parsed_id = _parse_stream_id(stream_id)
            if parsed_id is None:
                cache_valid = False
            raw_seq = _field_value(fields, b"seq", "seq", 0)
            seq = int(_decode(raw_seq))
            if seq > running_max:
                running_max = seq
            if (
                cache_valid
                and parsed_id is not None
                and (index == last_index or (index + 1) % self._CHECKPOINT_STRIDE == 0)
            ):
                raw_payload = _field_value(fields, b"payload", "payload", None)
                if raw_payload is None:
                    cache_valid = False
                else:
                    updates = self._append_checkpoint(
                        updates,
                        _StreamCheckpoint(
                            max_seq=running_max,
                            parsed_id=parsed_id,
                            stream_id=stream_id,
                            boundary_seq=seq,
                            boundary_payload_sha256=_payload_digest(raw_payload),
                        ),
                    )
            if seq > cursor:
                raw_payload = _field_value(fields, b"payload", "payload", None)
                if raw_payload is None:
                    raise KeyError("payload")
                events.append(json.loads(_decode(raw_payload)))

        if cache_valid:
            self._record_stream_checkpoints(
                turn_id,
                updates,
                full_scan=full_scan,
                start_epoch=start_epoch,
                start_tip=start_tip,
            )
        events.sort(key=lambda event: int(event["seq"]))
        return events

    async def submit_command(
        self,
        turn_id: str,
        kind: str,
        payload: dict[str, Any] | None = None,
        *,
        command_id: str | None = None,
    ) -> TurnCommand | None:
        command = TurnCommand.create(turn_id, kind, payload, command_id=command_id)
        encoded = json.dumps(
            {
                "command_id": command.command_id,
                "turn_id": command.turn_id,
                "kind": command.kind,
                "payload": command.payload,
                "created_at": command.created_at,
            },
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        )
        try:
            stream_id = await self.client.eval(
                _SUBMIT_COMMAND_LUA,
                2,
                self._key("commands", turn_id),
                self._key("command_dedupe", command.command_id),
                self.stream_retention_seconds,
                encoded,
            )
        except Exception as exc:
            raise CoordinationUnavailableError("Redis command submission failed") from exc
        return command if stream_id else None

    async def read_commands(
        self, turn_id: str, after_id: str = "0-0"
    ) -> list[tuple[str, TurnCommand]]:
        minimum = "-" if after_id == "0-0" else f"({after_id}"
        try:
            rows = await self.client.xrange(self._key("commands", turn_id), min=minimum, max="+")
        except Exception as exc:
            raise CoordinationUnavailableError("Redis command replay failed") from exc
        commands: list[tuple[str, TurnCommand]] = []
        for raw_stream_id, fields in rows:
            decoded = {_decode(key): _decode(value) for key, value in fields.items()}
            payload = json.loads(decoded["payload"])
            commands.append(
                (
                    _decode(raw_stream_id),
                    TurnCommand(
                        command_id=payload["command_id"],
                        turn_id=payload["turn_id"],
                        kind=payload["kind"],
                        payload=payload.get("payload") or {},
                        created_at=float(payload["created_at"]),
                    ),
                )
            )
        return commands

    async def submit_background_command(
        self,
        kind: str,
        payload: dict[str, Any] | None = None,
        *,
        command_id: str | None = None,
    ) -> BackgroundCommand | None:
        command = BackgroundCommand.create(kind, payload, command_id=command_id)
        encoded = json.dumps(
            {
                "command_id": command.command_id,
                "kind": command.kind,
                "payload": command.payload,
                "created_at": command.created_at,
            },
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        )
        try:
            stream_id = await self.client.eval(
                _SUBMIT_COMMAND_LUA,
                2,
                self._key("commands", "background"),
                self._key("command_dedupe", command.command_id),
                self.stream_retention_seconds,
                encoded,
            )
        except Exception as exc:
            raise CoordinationUnavailableError(
                "Redis background command submission failed"
            ) from exc
        return command if stream_id else None

    async def read_background_commands(
        self, after_id: str = "0-0"
    ) -> list[tuple[str, BackgroundCommand]]:
        try:
            persisted = await self.client.get(self._key("commands", "background_cursor"))
            cursor = _decode(persisted) if persisted else "0-0"
            minimum_id = cursor if after_id == "0-0" else after_id
            minimum = "-" if minimum_id == "0-0" else f"({minimum_id}"
            rows = await self.client.xrange(
                self._key("commands", "background"), min=minimum, max="+"
            )
        except Exception as exc:
            raise CoordinationUnavailableError("Redis background command replay failed") from exc
        commands: list[tuple[str, BackgroundCommand]] = []
        for raw_stream_id, fields in rows:
            decoded = {_decode(key): _decode(value) for key, value in fields.items()}
            payload = json.loads(decoded["payload"])
            commands.append(
                (
                    _decode(raw_stream_id),
                    BackgroundCommand(
                        command_id=payload["command_id"],
                        kind=payload["kind"],
                        payload=payload.get("payload") or {},
                        created_at=float(payload["created_at"]),
                    ),
                )
            )
        return commands

    async def acknowledge_background_command(
        self, stream_id: str, lease: LeaderLease | None = None
    ) -> bool:
        try:
            acknowledged = await self.client.eval(
                _ACK_BACKGROUND_COMMAND_LUA,
                2,
                self._key("lease", "leader"),
                self._key("commands", "background_cursor"),
                stream_id,
                lease.owner_id if lease is not None else "",
                lease.fencing_token if lease is not None else "",
            )
        except Exception as exc:
            raise CoordinationUnavailableError(
                "Redis background command acknowledgement failed"
            ) from exc
        return bool(acknowledged)

    async def acquire_leader(self, owner_id: str) -> LeaderLease | None:
        try:
            result = await self.client.eval(
                _ACQUIRE_LEADER_LUA,
                2,
                self._key("lease", "leader"),
                self._key("fence", "leader"),
                owner_id,
                self._ttl_ms,
            )
        except Exception as exc:
            raise CoordinationUnavailableError("Redis leader acquisition failed") from exc
        if not result:
            return None
        return LeaderLease(owner_id, int(result[0]), int(result[1]) / 1000)

    async def renew_leader(self, lease: LeaderLease) -> LeaderLease | None:
        try:
            expires = await self.client.eval(
                _RENEW_LEADER_LUA,
                1,
                self._key("lease", "leader"),
                lease.owner_id,
                lease.fencing_token,
                self._ttl_ms,
            )
        except Exception as exc:
            raise CoordinationUnavailableError("Redis leader renewal failed") from exc
        return (
            LeaderLease(lease.owner_id, lease.fencing_token, int(expires) / 1000)
            if expires
            else None
        )

    async def release_leader(self, lease: LeaderLease) -> bool:
        try:
            result = await self.client.eval(
                _RELEASE_LEADER_LUA,
                1,
                self._key("lease", "leader"),
                lease.owner_id,
                lease.fencing_token,
            )
            return bool(result)
        except Exception as exc:
            raise CoordinationUnavailableError("Redis leader release failed") from exc

    async def leader_id(self) -> str | None:
        try:
            owner_id = await self.client.hget(self._key("lease", "leader"), "owner_id")
            return _decode(owner_id) if owner_id else None
        except Exception as exc:
            raise CoordinationUnavailableError("Redis leader lookup failed") from exc

    async def health(self) -> bool:
        try:
            return bool(await self.client.ping())
        except Exception:
            return False

    async def close(self) -> None:
        self._stream_checkpoints.clear()
        self._cache_epoch += 1
        if self._owns_client:
            await self.client.aclose()


def replace_lease_expiry(lease: TurnLease, expires_ms: Any) -> TurnLease:
    return TurnLease(
        lease.turn_id,
        lease.session_id,
        lease.owner_id,
        lease.fencing_token,
        int(expires_ms) / 1000,
    )


__all__ = [
    "CoordinationUnavailableError",
    "RedisCoordinator",
]
