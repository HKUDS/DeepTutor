// PocketBase 0.22.46 verification module. No routes or hooks are registered here.
// scope is authenticated server context, not request data. readLease must read
// the authoritative lease using the supplied transaction DAO (never Redis or HTTP).
function createNativeTurn(dao, scope, request, readLease) {
    const { session_ref, request_id, prompt, capability, owner_id, fence } = request;
    const { accountId, workspaceId } = scope;
    const validKey = (value) => typeof value === "string" && /^[\w-]{1,128}$/.test(value);
    if (!accountId || !workspaceId || typeof session_ref !== "string" ||
        !/^[a-z0-9]{15}$/.test(session_ref) || !validKey(request_id) ||
        !validKey(capability) || !validKey(owner_id) ||
        typeof prompt !== "string" || !prompt.trim() || prompt.length > 10000 ||
        !Number.isSafeInteger(fence) || fence <= 0) {
        return { status: 400, body: { error: "invalid_request" } };
    }

    let reply;
    dao.runInTransaction((tx) => {
        const sessions = tx.findRecordsByFilter(
            "sessions",
            "id = {:ref} && user_id = {:account} && preferences_json.workspace_id = {:workspace} && deleted_at = 0",
            "", 1, 0, { ref: session_ref, account: accountId, workspace: workspaceId },
        );
        if (sessions.length !== 1 || !sessions[0].getString("session_id")) {
            reply = { status: 404, body: { error: "session_unavailable" } };
            return;
        }
        const session = sessions[0];
        const lease = readLease(tx, session.id);
        if (!lease || lease.getString("session_ref") !== session.id ||
            lease.getString("user_id") !== accountId ||
            lease.getString("workspace_id") !== workspaceId ||
            lease.getString("owner_id") !== owner_id || lease.getFloat("fence") !== fence ||
            !(lease.getFloat("expires_ms") > Date.now())) {
            reply = { status: 409, body: { error: "lease_unavailable" } };
            return;
        }

        // The fixture's unique (session_ref, request_id) index backs this lookup.
        // Unbound legacy rows never qualify, even with the same textual IDs.
        const turns = tx.findRecordsByFilter(
            "turns", "session_ref = {:ref} && request_id = {:request}",
            "", 1, 0, { ref: session.id, request: request_id },
        );
        if (turns.length) {
            const turn = turns[0];
            reply = turn.getString("prompt") === prompt && turn.getString("capability") === capability
                ? { status: 200, body: { id: turn.id } }
                : { status: 409, body: { error: "request_conflict" } };
            return;
        }

        const turn = new Record(tx.findCollectionByNameOrId("turns"), {
            session_id: session.getString("session_id"),
            session_ref: session.id,
            request_id,
            prompt,
            capability,
            owner_id: lease.getString("owner_id"),
            status: "running",
        });
        tx.saveRecord(turn);
        reply = { status: 201, body: { id: turn.id } };
    });
    return reply;
}

module.exports = { createNativeTurn };
