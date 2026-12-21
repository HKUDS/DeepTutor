"""Transport for PocketBase's protected resource candidate snapshot."""

from typing import Any

_RESOURCE_CANDIDATES_PATH = "/api/deeptutor/ownership/v1/resource-candidates"


def read_resource_candidates(
    client: Any, *, user_id: str, workspace_id: str, session_id: str | None = None
) -> list[dict[str, Any]]:
    """Read a verified snapshot using the admin client and server-resolved scope."""
    body = {"user_id": user_id, "workspace_id": workspace_id}
    if session_id is not None:
        body["session_id"] = session_id
    reply = client.send(_RESOURCE_CANDIDATES_PATH, {"method": "POST", "body": body})
    if (
        not isinstance(reply, dict)
        or type(reply.get("version")) is not int
        or reply["version"] != 1
        or reply.get("history_coverage") != "verified_only"
        or not isinstance(reply.get("rows"), list)
        or not all(isinstance(row, dict) for row in reply["rows"])
    ):
        raise RuntimeError("Invalid response from PocketBase resource candidates")
    return reply["rows"]
