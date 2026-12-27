"""What a Postgres service of Dokploy says about itself, and the calls that deploy it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from action_platform.core.exception import DeployError
from action_platform.database_provider import DatabaseInfo, DatabaseState

if TYPE_CHECKING:
    from action_platform.database_provider import DatabaseSpec

    from apx_dokploy.client.abc import Api, Record

PORT = 5432
STATES: dict[str, DatabaseState] = {"done": "ready", "running": "pending"}
CREDENTIALS = {
    "databaseName": ("name", "name"),
    "databaseUser": ("username", "user"),
    "databasePassword": ("password", "password"),
}


def read(api: Api, record: Record) -> Record:
    return api.get("postgres.one", postgresId=record["postgresId"])


def deploying(
    api: Api, procedure: str, record: Record, **fields: Any
) -> tuple[Record, str]:
    """Dokploy answers once the container runs, which outlasts the request while the image is pulled: a request that fails is judged by the status it left, answered with the reason."""
    reason = ""

    try:
        api.post(procedure, {"postgresId": record["postgresId"], **fields})
    except DeployError as e:
        reason = str(e)

    return read(api, record), reason


def state_of(record: Record) -> DatabaseState:
    return STATES.get(str(record.get("applicationStatus")), "error")


def conflicts_of(record: Record, spec: DatabaseSpec) -> list[str]:
    """What the database holds that the spec does not say, by name and never by value."""
    return [
        label
        for key, (field, label) in CREDENTIALS.items()
        if key in record and record[key] != getattr(spec, field)
    ]


def info_of(record: Record, spec: DatabaseSpec, reason: str = "") -> DatabaseInfo:
    state = state_of(record)
    detail = ""

    if state == "error":
        status = record.get("applicationStatus") or "unknown"
        detail = reason or f"the database is {status} in Dokploy"

    conflicts = conflicts_of(record, spec)

    if conflicts:
        state = "error"
        detail = f"the database {record['name']} in Dokploy has another {', '.join(conflicts)}"

    return DatabaseInfo(
        external_ref=record["postgresId"],
        state=state,
        host=record["appName"],
        port=PORT,
        detail=detail,
    )
