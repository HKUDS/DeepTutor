// PocketBase 0.22.46; load only as a server-side module.
const VERSION = 1;
const MARKER = "resource_ownership_version";
const GATE = "dt_ownership_write_gate";
const TABLE = `CREATE TABLE ${GATE} (id INTEGER PRIMARY KEY CHECK (id = 1))`;
const FIELDS = {
    sessions: [MARKER, "number"],
    messages: ["session_ref", "relation", "sessions"],
    turns: ["session_ref", "relation", "sessions"],
    turn_events: ["turn_ref", "relation", "turns"],
};
const BASE_FIELDS = {
    sessions: { session_id: "text", user_id: "text", preferences_json: "json", deleted_at: "number",
        title: "text", status: "text", session_created_at: "number", session_updated_at: "number" },
    messages: { session_id: "text", role: "text", content: "text", capability: "text", events_json: "json",
        attachments_json: "json", metadata_json: "json", msg_created_at: "number" },
    turns: { turn_id: "text", session_id: "text", capability: "text", status: "text", error: "text",
        turn_created_at: "number", turn_updated_at: "number", finished_at: "number", owner_id: "text",
        fencing_token: "number", state_version: "number", failure_code: "text", retryable: "bool", assistant_message_id: "text" },
    turn_events: { turn_id: "text", session_id: "text", seq: "number", type: "text", source: "text", stage: "text",
        content: "text", metadata_json: "json", event_timestamp: "number" },
};
const PHYSICAL_TYPES = { number: "NUMERIC", text: "TEXT", json: "JSON", bool: "BOOLEAN", relation: "TEXT" };
const INDEXES = {
    dt_ownership_sessions_scope: `ON sessions(user_id, json_extract(preferences_json, '$.workspace_id'), session_id) WHERE ${MARKER} = 1 AND deleted_at = 0`,
    dt_ownership_sessions_text: "ON sessions(session_id)",
    dt_ownership_messages_text: "ON messages(session_id)",
    dt_ownership_turns_text: "ON turns(session_id)",
    dt_ownership_events_session_text: "ON turn_events(session_id)",
    dt_ownership_turns_session: "ON turns(session_ref)",
    dt_ownership_messages_session: "ON messages(session_ref)",
    dt_ownership_result: "ON turn_events(turn_ref,seq) WHERE type = 'result'",
    dt_ownership_tool_result: "ON turn_events(turn_ref,seq) WHERE type = 'tool_result'",
    dt_ownership_events_ref_seq: "ON turn_events(turn_ref,seq) WHERE turn_ref <> ''",
};
const statements = { [GATE]: TABLE };
for (const name of Object.keys(INDEXES)) statements[name] = `CREATE INDEX ${name} ${INDEXES[name]}`;
const marked = (row) => `${row}.${MARKER} IS NOT 0`;
const bound = (row) => `EXISTS (SELECT 1 FROM sessions s WHERE s.session_id = ${row}.session_id AND s.${MARKER} = 1)`;
const protectedTurn = (row) => `EXISTS (SELECT 1 FROM turns t WHERE t.turn_id = ${row}.turn_id AND t.session_ref <> '')`;
for (const [table, [field]] of Object.entries(FIELDS)) {
    const sensitive = (row) => table === "sessions" ? marked(row) : `${row}.${field} IS NOT '' OR ${bound(row)}${table === "turn_events" ? ` OR ${protectedTurn(row)}` : ""}`;
    for (const operation of ["insert", "update", "delete"]) {
        const name = `dt_ownership_${table}_${operation}`;
        let relevant = operation === "insert" ? sensitive("NEW") : sensitive("OLD");
        if (operation === "update" && table === "sessions") {
            relevant = `(NEW.${MARKER} IS NOT OLD.${MARKER}) OR (((${sensitive("OLD")}) OR ${bound("NEW")}) AND (NEW.id IS NOT OLD.id OR NEW.session_id IS NOT OLD.session_id OR NEW.user_id IS NOT OLD.user_id OR NEW.deleted_at IS NOT OLD.deleted_at OR json_extract(NEW.preferences_json, '$.workspace_id') IS NOT json_extract(OLD.preferences_json, '$.workspace_id'))) `;
        } else if (operation === "update") {
            relevant += ` OR ${sensitive("NEW")}`;
        } else if (operation === "insert" && table === "sessions") {
            relevant += ` OR ${bound("NEW")}`;
        }
        statements[name] = `CREATE TRIGGER ${name} BEFORE ${operation.toUpperCase()} ON ${table} WHEN (${relevant}) AND NOT EXISTS (SELECT 1 FROM ${GATE}) BEGIN SELECT RAISE(ABORT, 'protected DeepTutor ownership'); END`;
    }
}

function rows(tx, sql, params = {}, defaults = { id: "" }) {
    const result = arrayOf(new DynamicModel(defaults));
    tx.db().newQuery(sql).bind(params).all(result);
    return result;
}
function execute(tx, sql) { tx.db().newQuery(sql).execute(); }
function unavailable(reason) { return new ApiError(503, `PocketBase ownership unavailable: ${reason}`); }
function schema(tx, add) {
    if (!$app.rootCmd || $app.rootCmd.version !== "0.22.46") throw unavailable("unsupported PocketBase build");
    const collections = {};
    for (const name of Object.keys(FIELDS)) collections[name] = tx.findCollectionByNameOrId(name);
    for (const [name, [field, type, parent]] of Object.entries(FIELDS)) {
        const collection = collections[name];
        const columns = rows(tx, `SELECT name, type FROM pragma_table_info('${name}')`, {}, { name: "", type: "" });
        const actual = Object.fromEntries(Array.from(columns, ({ name, type }) => [name, type]));
        const expected = add ? BASE_FIELDS[name] : { ...BASE_FIELDS[name], [field]: type };
        if (collection.name !== name || collection.type !== "base" || actual.id !== "TEXT") throw unavailable(`incompatible ${name} collection`);
        for (const [column, kind] of Object.entries(expected)) {
            const model = collection.schema.getFieldByName(column);
            if (!model || model.type !== kind || actual[column] !== PHYSICAL_TYPES[kind]) {
                throw unavailable(`missing or incompatible ${name}.${column}`);
            }
        }
        const fieldModel = collection.schema.getFieldByName(field);
        const existing = fieldModel && JSON.parse(fieldModel.string());
        const options = parent ? { collectionId: collections[parent].id, maxSelect: 1, minSelect: 0, cascadeDelete: false } : {};
        if (!existing && add) {
            const next = new SchemaField();
            next.unmarshalJSON(JSON.stringify({ name: field, type, options }));
            collection.schema.addField(next);
            tx.saveCollection(collection);
        } else if (!existing || existing.name !== field || existing.type !== type || existing.required || existing.system ||
            Object.entries(options).some(([key, value]) => existing.options[key] !== value)) {
            throw unavailable(`incompatible ${name}.${field}`);
        }
    }
}
function assertReady(tx) {
    schema(tx, false);
    const installed = rows(tx, "SELECT name, sql FROM sqlite_master WHERE name GLOB 'dt_ownership_*'", {}, { name: "", sql: "" });
    const byName = Object.fromEntries(Array.from(installed, ({ name, sql }) => [name, sql]));
    const mismatch = Object.entries(statements).find(([key, sql]) => byName[key] !== sql);
    if (mismatch) throw unavailable(`missing or changed database guard ${mismatch[0]}`);
    if (rows(tx, `SELECT id FROM ${GATE}`, {}, { id: 0 }).length) throw unavailable("write gate is not empty");
}
function install(tx) {
    // Never recreate dropped protections over data that was already marked.
    if (rows(tx, "SELECT name AS id FROM sqlite_master WHERE name GLOB 'dt_ownership_*' LIMIT 1").length) {
        assertReady(tx);
        return;
    }
    schema(tx, true);
    for (const [name, [field]] of Object.entries(FIELDS)) {
        const empty = name === "sessions" ? "0" : "''";
        if (rows(tx, `SELECT id FROM ${name} WHERE ${field} IS NOT ${empty} LIMIT 1`).length) throw unavailable(`preexisting uncertified ${name}.${field}`);
    }
    for (const sql of Object.values(statements)) execute(tx, sql);
    assertReady(tx);
}

function record(tx, table, filter, params) {
    const found = tx.findRecordsByFilter(table, filter, "", 2, 0, params);
    if (found.length > 1) throw new ApiError(409, "Ambiguous PocketBase ownership");
    return found[0] || null;
}
const key = (s) => typeof s === "string" && /^[a-zA-Z0-9_-]{1,255}$/.test(s);
const active = new Set(["queued", "running", "waiting_input"]);
const terminal = new Set(["completed", "failed", "cancelled"]);
function conflict(code, extra = {}) { return { status: 409, body: { code, ...extra } }; }
function ok(value) { return { status: 200, body: { value } }; }
function create(tx, name, data) {
    const row = new Record(tx.findCollectionByNameOrId(name), data);
    tx.saveRecord(row);
    return row;
}
function json(row, name, fallback) {
    const value = row.getString(name);
    return value ? JSON.parse(value) : fallback;
}
function canonical(value) {
    if (Array.isArray(value)) return value.map(canonical);
    if (!value || typeof value !== "object") return value;
    return Object.fromEntries(Object.keys(value).sort().map((k) => [k, canonical(value[k])]));
}

function write(tx, request) {
    const { action, user_id, workspace_id, session_id, turn_id, owner_id, fencing_token, payload } = request;
    if (!key(user_id) || (workspace_id !== "" && !key(workspace_id)) || !payload ||
        (session_id !== undefined && !key(session_id)) || (turn_id !== undefined && !key(turn_id))) {
        throw new BadRequestError("Invalid trusted write context");
    }
    // The gate exists only inside our write transaction. SQLite serializes
    // writers; generic writers can never observe an open committed gate.
    assertReady(tx);
    execute(tx, `INSERT INTO ${GATE} (id) VALUES (1)`);
    const reply = perform(tx, { action, user_id, workspace_id, session_id, turn_id, owner_id, fencing_token, payload });
    execute(tx, `DELETE FROM ${GATE}`);
    return reply;
}

function perform(tx, req) {
    const { action, user_id, workspace_id, session_id, turn_id, owner_id, fencing_token, payload } = req;
    if (action === "create_session") {
        for (const table of Object.keys(FIELDS)) {
            if (rows(tx, `SELECT id FROM ${table} WHERE session_id = {:id} LIMIT 1`, { id: session_id }).length) return conflict("session_id_unavailable");
        }
        const session = create(tx, "sessions", {
            session_id, user_id, title: payload.title, preferences_json: { workspace_id }, status: "idle",
            session_created_at: payload.now, session_updated_at: payload.now, [MARKER]: VERSION,
        });
        return ok({ id: session.id, session_id, title: payload.title, preferences_json: { workspace_id },
            session_created_at: payload.now, session_updated_at: payload.now, status: "idle" });
    }
    let turn = turn_id ? record(tx, "turns", "turn_id = {:tid}", { tid: turn_id }) : null;
    const sid = session_id || (turn && turn.getString("session_id"));
    let session;
    if (turn && action !== "begin_turn") {
        if (!turn.getString("session_ref")) return conflict("turn_unavailable");
        session = record(tx, "sessions", "id = {:id}", { id: turn.getString("session_ref") });
    } else if (sid) {
        session = record(tx, "sessions", "session_id = {:sid} && user_id = {:uid}", { sid, uid: user_id });
    }
    if (!session || session.getFloat(MARKER) !== VERSION || session.getString("user_id") !== user_id ||
        session.getString("session_id") !== sid || (json(session, "preferences_json", {}).workspace_id || "") !== workspace_id || session.getFloat("deleted_at")) return conflict("session_unavailable");
    if (!key(turn_id) || !Number.isSafeInteger(fencing_token) || fencing_token < 0 ||
        (owner_id !== undefined && (typeof owner_id !== "string" || owner_id.length > 512))) return conflict("stale_generation");
    const generationMatches = turn && turn.getString("session_ref") === session.id &&
        turn.getString("session_id") === sid && turn.getFloat("fencing_token") === fencing_token &&
        (owner_id === undefined || turn.getString("owner_id") === owner_id);
    if (action === "begin_turn") {
        if (turn) {
            return generationMatches && turn.getString("capability") === payload.capability && active.has(turn.getString("status"))
                ? ok(turn.getFloat("turn_created_at")) : conflict("turn_id_unavailable");
        }
        const current = record(tx, "turns", "session_ref = {:ref} && (status = 'queued' || status = 'running' || status = 'waiting_input')", { ref: session.id });
        if (current) return conflict("active_turn", { turn_id: current.getString("turn_id") });
        // Do not adopt orphaned legacy event IDs, even when all new references are native.
        if (rows(tx, "SELECT id FROM turn_events WHERE turn_id = {:tid} LIMIT 1", { tid: turn_id }).length) return conflict("turn_id_unavailable");
        create(tx, "turns", { turn_id, session_id: sid, session_ref: session.id, capability: payload.capability, status: "running",
            turn_created_at: payload.now, turn_updated_at: payload.now, owner_id: owner_id || "", fencing_token, state_version: 1 });
        return ok(payload.now);
    }
    if (!generationMatches) return conflict("stale_generation");
    const status = turn.getString("status");
    if (action === "add_message") {
        if (!active.has(status) || !["user", "assistant"].includes(payload.role) || payload.replace) return conflict("message_write_unavailable");
        const metadata = { ...payload.metadata_json, _resource_turn_ref: turn.id };
        if (metadata._parent_message_id) {
            const parent = record(tx, "messages", "id = {:id} && session_ref = {:ref}", { id: metadata._parent_message_id, ref: session.id });
            if (!parent) return conflict("parent_unavailable");
        }
        const now = Math.max(payload.msg_created_at, session.getFloat("session_updated_at") + 0.000001);
        const row = create(tx, "messages", { session_id: sid, session_ref: session.id, role: payload.role,
            content: payload.content, capability: payload.capability, events_json: payload.events_json,
            attachments_json: payload.attachments_json, metadata_json: metadata, msg_created_at: now });
        session.set("session_updated_at", now);
        tx.saveRecord(session);
        return ok(row.id);
    }
    if (action === "link_turn_message") {
        const linked = turn.getString("assistant_message_id");
        if (linked) return ok(linked === payload.message_id);
        if (!active.has(status)) return conflict("turn_unavailable");
        const message = record(tx, "messages", "id = {:id} && session_ref = {:ref} && role = 'assistant'", { id: payload.message_id, ref: session.id });
        if (!message || json(message, "metadata_json", {})._resource_turn_ref !== turn.id) return conflict("message_unavailable");
        turn.set("assistant_message_id", message.id);
        turn.set("turn_updated_at", payload.now);
        tx.saveRecord(turn);
        return ok(true);
    }
    if (action === "transition_turn" || action === "cancel_turn") {
        if ((!active.has(payload.status) && !terminal.has(payload.status)) ||
            (payload.expected_status && status !== payload.expected_status) || (terminal.has(status) && status !== payload.status)) return ok(false);
        let result = true;
        if (action === "cancel_turn") {
            if (!active.has(status)) return conflict("turn_unavailable");
            const done = payload.done;
            if (!done || done.type !== "done" || done.metadata.status !== payload.status ||
                (payload.status !== "cancelled" && !(payload.status === "failed" && payload.failure_code === "server_shutdown"))) {
                throw new BadRequestError("Invalid protected cancellation event");
            }
            [result] = append(tx, turn, sid, status, [done], true);
        }
        turn.set("status", payload.status);
        turn.set("error", payload.error);
        turn.set("failure_code", payload.failure_code);
        turn.set("retryable", payload.retryable);
        turn.set("state_version", Math.max(1, turn.getFloat("state_version")) + 1);
        turn.set("turn_updated_at", payload.now);
        turn.set("finished_at", terminal.has(payload.status) ? payload.now : 0);
        tx.saveRecord(turn);
        return ok(result);
    }
    if (action === "append_events") {
        return ok(append(tx, turn, sid, status, payload.events));
    }
    throw new BadRequestError("Unknown trusted write action");
}

function append(tx, turn, sid, status, events, requireNext = false) {
    const tid = turn.getString("turn_id");
    const params = { ref: turn.id };
    const last = rows(tx, "SELECT seq FROM turn_events WHERE turn_ref = {:ref} AND turn_ref <> '' ORDER BY seq DESC LIMIT 1", params, { seq: 0 });
    let next = last.length ? last[0].seq + 1 : 1;
    const result = [];
    for (const event of events) {
        if ((event.turn_id && event.turn_id !== tid) || (event.session_id && event.session_id !== sid)) throw new ApiError(409, "Event scope mismatch");
        if (requireNext && event.seq !== next) throw new ApiError(409, "Cancellation prefix is not at the durable journal tail");
        const seq = event.seq > 0 ? event.seq : next;
        next = Math.max(next, seq + 1);
        if (!Number.isSafeInteger(seq)) throw new BadRequestError("Invalid event sequence");
        const existing = record(tx, "turn_events", "turn_ref = {:ref} && seq = {:seq}", { ...params, seq });
        const data = { type: event.type, source: event.source, stage: event.stage, content: event.content };
        if (existing) {
            if (Object.entries(data).some(([name, value]) => existing.getString(name) !== value) ||
                JSON.stringify(canonical(json(existing, "metadata_json", {}))) !== JSON.stringify(canonical(event.metadata))) throw new ApiError(409, "Conflicting event replay");
        } else {
            const recovery = status === "failed" && turn.getString("failure_code") === "worker_lost" && event.source === "turn_recovery";
            if (terminal.has(status) && !["done", "session_meta"].includes(event.type) && !recovery) throw new ApiError(409, "Turn no longer accepts events");
            create(tx, "turn_events", { ...data, turn_id: tid, session_id: sid, turn_ref: turn.id,
                seq, event_timestamp: event.timestamp, metadata_json: event.metadata });
        }
        result.push({ ...event, turn_id: tid, session_id: sid, seq, timestamp: existing ? existing.getFloat("event_timestamp") : event.timestamp });
    }
    return result;
}

module.exports = { assertReady, install, write };
