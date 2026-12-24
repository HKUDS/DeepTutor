// This is an internal, admin-authenticated transport. Only the DeepTutor
// backend resolves the account and current content workspace for public APIs.
routerAdd("POST", "/api/deeptutor/ownership/v1/resource-candidates", (c) => {
    const scope = $apis.requestInfo(c).data;
    if (typeof scope.user_id !== "string" || !scope.user_id ||
        typeof scope.workspace_id !== "string" ||
        (scope.session_id != null &&
            (typeof scope.session_id !== "string" || !scope.session_id))) {
        throw new BadRequestError("Invalid resource candidate scope");
    }

    const bind = { userId: scope.user_id, workspaceId: scope.workspace_id };
    // Only fixed SQL fragments are interpolated. Separate the scoped detail
    // lookup so its exact session ID remains available to the query planner.
    const sessionFilter = scope.session_id == null ? "" : "AND s.session_id = {:sessionId}";
    if (scope.session_id != null) bind.sessionId = scope.session_id;
    // Materialize only identifiers and timestamps from authorized assistant turns
    // before either candidate source can read a child payload.
    const trusted = `
        WITH trusted AS MATERIALIZED (
            SELECT s.session_id, s.title AS session_title, m.id AS message_id,
                   t.id AS turn_ref, t.turn_id, t.turn_created_at AS turn_timestamp,
                   m.msg_created_at AS message_timestamp
            FROM sessions s
            CROSS JOIN turns t ON t.session_ref = s.id AND t.session_id = s.session_id
            CROSS JOIN messages m ON m.id = t.assistant_message_id AND m.session_ref = s.id
                                 AND m.session_id = s.session_id AND m.role = 'assistant'
            WHERE s.user_id = {:userId} AND s.deleted_at = 0
              AND s.resource_ownership_version = 1 AND s.session_id <> ''
              AND s.session_id NOT LIKE 'imported!_%' ESCAPE '!'
              ${sessionFilter}
              AND CASE WHEN json_valid(s.preferences_json) THEN
                    json_type(s.preferences_json) = 'object' AND
                    COALESCE(json_extract(s.preferences_json, '$.workspace_id'), '') = {:workspaceId}
                  ELSE 0 END
        )`;
    const projection = `a.session_id AS session_id, a.session_title AS session_title,
                        a.message_id AS message_id, a.turn_id AS turn_id,
                        a.turn_timestamp AS turn_timestamp, a.message_timestamp AS message_timestamp`;
    const eventProjection = `${projection}, e.event_timestamp AS timestamp,
                             e.source AS source, e.type AS type, e.seq AS seq,
                             COALESCE(CAST(e.metadata_json AS TEXT), 'null') AS metadata`;
    const eventSQL = `${trusted}
        SELECT ${eventProjection} FROM trusted a
        CROSS JOIN turn_events e ON e.turn_ref = a.turn_ref
        WHERE e.type = 'result'
          AND e.turn_id = a.turn_id AND e.session_id = a.session_id
        UNION ALL
        SELECT ${eventProjection} FROM trusted a
        CROSS JOIN turn_events e ON e.turn_ref = a.turn_ref
        WHERE e.type = 'tool_result'
          AND CASE WHEN e.type = 'tool_result' AND e.turn_id = a.turn_id
                        AND e.session_id = a.session_id
                   THEN CASE WHEN json_valid(e.metadata_json)
                             THEN json_extract(e.metadata_json, '$.tool') = 'geogebra_analysis'
                             ELSE 0 END ELSE 0 END
        ORDER BY type, turn_id, seq`;
    const attachmentsSQL = `${trusted}
        SELECT ${projection}, CAST(m.attachments_json AS TEXT) AS attachments
        FROM trusted a CROSS JOIN messages m ON m.id = a.message_id
        WHERE CASE WHEN json_valid(m.attachments_json) THEN
            json_type(m.attachments_json) = 'array' AND EXISTS (
                SELECT 1 FROM json_each(m.attachments_json) entry
                WHERE CASE WHEN entry.type = 'object'
                           THEN json_type(entry.value, '$.generated') = 'true' ELSE 0 END
            ) ELSE 0 END
        ORDER BY message_id`;

    const common = {
        session_id: "", session_title: "", message_id: "", turn_id: "",
        // A non-integer initializer asks the JSVM for a floating-point field.
        turn_timestamp: 0.5, message_timestamp: 0.5,
    };
    const events = arrayOf(new DynamicModel({
        ...common, timestamp: 0.5, source: "", type: "", seq: 0, metadata: "",
    }));
    const attachments = arrayOf(new DynamicModel({ ...common, attachments: "" }));
    try {
        const ownership = require(__hooks + "/ownership.js");
        $app.dao().runInTransaction((tx) => {
            ownership.assertReady(tx);
            tx.db().newQuery(eventSQL).bind(bind).all(events);
            tx.db().newQuery(attachmentsSQL).bind(bind).all(attachments);
        });
    } catch (_) {
        return c.json(503, { error: "resource_candidates_unavailable" });
    }

    // PocketBase optional number fields represent an unset timestamp as zero.
    const rows = [...events, ...attachments].map((row) => ({
        ...row,
        ...(row.type === undefined ? {} : { timestamp: row.timestamp || null }),
        turn_timestamp: row.turn_timestamp || null,
        message_timestamp: row.message_timestamp || null,
    }));
    return c.json(200, { version: 1, history_coverage: "verified_only", rows });
}, $apis.requireAdminAuth());
