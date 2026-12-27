"""A Postgres service of a Dokploy instance opened to the internet: TLS first, then the external port, which stays only while the server refuses plaintext."""

from __future__ import annotations

import random
from dataclasses import replace
from typing import TYPE_CHECKING

from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit

from apx_dokploy.client.instance import address_of, host_of, is_public
from apx_dokploy.database.record import (
    PORT,
    deploying,
    info_of,
    read,
    state_of,
)
from apx_dokploy.database.tls import COMMAND, is_configured, script

if TYPE_CHECKING:
    from action_platform.database_provider import DatabaseInfo, DatabaseSpec

    from apx_dokploy.client.abc import Api, Record
    from apx_dokploy.database.abc import Probe

PORTS = range(20000, 30000)
PORT_ATTEMPTS = 10
TAKEN = ("already in use", "already allocated")
ENSURE_SECONDS = 60
STATUS_SECONDS = 10


class Publisher:
    def __init__(self, api: Api, probe: Probe, url: str) -> None:
        self.api = api
        self.probe = probe
        self.url = url

    def ensure(self, record: Record, spec: DatabaseSpec) -> DatabaseInfo:
        """The database answering on its external port with TLS. What fails is answered as an error and asked again by the next call, which creates nothing twice."""
        if state_of(record) == "pending":
            return public_info(record, spec)

        try:
            current, reason = self._start(record, script(spec.sources))

            if state_of(current) != "ready":
                return public_info(current, spec, reason)

            return self._verified(current, spec)
        except DeployError as e:
            return failed(record, spec, str(e))

    def status(self, record: Record, spec: DatabaseSpec) -> DatabaseInfo:
        if state_of(record) != "ready":
            return public_info(record, spec)

        port = port_of(record)

        if not port:
            return failed(record, spec, "the database has no external port in Dokploy")

        host = self._host(record)
        answer = self.probe.ask(host, port, STATUS_SECONDS)

        if answer == "tls":
            return public_info(record, spec, host=host)

        if answer == "plaintext":
            return failed(record, spec, f"port {port} takes connections without TLS")

        return failed(record, spec, silent(host, port))

    def _start(self, record: Record, wanted: str) -> tuple[Record, str]:
        """Bring the container to the wanted script and a port. A deployment Dokploy never began leaves the earlier script saved, so the next call deploys again."""
        changed = not is_configured(record, wanted)

        if changed:
            self._configure(record, wanted)

        if not port_of(record):
            return self._publish(record)

        if not changed and state_of(record) == "ready":
            return record, ""

        current, reason = deploying(self.api, "postgres.deploy", record)

        if is_taken(reason):
            return self._publish(record)

        if reason and state_of(current) == "ready":
            self._save(record, record.get("command") or "", record.get("args") or [])

            raise DeployError(reason)

        return current, reason

    def _save(self, record: Record, command: str, args: list[str]) -> None:
        self.api.post(
            "postgres.update",
            {"postgresId": record["postgresId"], "command": command, "args": args},
        )

    def _configure(self, record: Record, wanted: str) -> None:
        self._save(record, COMMAND, [wanted])

        if not is_configured(read(self.api, record), wanted):
            raise DeployError(
                "this Dokploy does not keep the arguments of a database's container, which TLS needs: update Dokploy; the database was not published"
            )

    def _publish(self, record: Record) -> tuple[Record, str]:
        """Save a free external port. Dokploy deploys the database with it, and a second deployment would interrupt a first start that is creating the data."""
        reason = ""

        for port in random.sample(PORTS, PORT_ATTEMPTS):
            current, reason = deploying(
                self.api, "postgres.saveExternalPort", record, externalPort=port
            )

            if is_taken(reason):
                continue

            if port_of(current) != port:
                raise DeployError(reason or "Dokploy did not save the external port")

            emit(f"dokploy: database {record['appName']} on port {port}")

            if current.get("applicationStatus") == "idle":
                return deploying(self.api, "postgres.deploy", record)

            return current, reason

        raise DeployError(f"no free external port after {PORT_ATTEMPTS}: {reason}")

    def _verified(self, record: Record, spec: DatabaseSpec) -> DatabaseInfo:
        port = port_of(record)
        host = self._host(record)
        answer = self.probe.ask(host, port, ENSURE_SECONDS)

        if answer == "tls":
            return public_info(record, spec, host=host)

        if answer == "none":
            return failed(record, spec, silent(host, port))

        self._close(record, host)

        return failed(
            record,
            spec,
            f"the database took connections without TLS on port {port}, so the port was closed",
        )

    def _close(self, record: Record, host: str) -> None:
        """Take the external port away; a database that is not seen closed is stopped."""
        port = port_of(record)
        current, reason = deploying(
            self.api, "postgres.saveExternalPort", record, externalPort=0
        )

        saved = state_of(current) == "ready" and not port_of(current)

        if saved and self.probe.ask(host, port, 0) == "none":
            return

        try:
            self.api.post("postgres.stop", {"postgresId": record["postgresId"]})
        except DeployError as e:
            raise DeployError(
                f"port {port} takes connections without TLS and could not be closed, stop the database in Dokploy now: {reason or e}"
            ) from None

    def _host(self, record: Record) -> str:
        """The address of the database's server; on Dokploy's own server the host of its url when the instance names no public address."""
        address = address_of(self.api, record)

        if record.get("serverId") or is_public(address):
            return address

        return host_of(self.url) or address


def port_of(record: Record) -> int:
    return int(record.get("externalPort") or 0)


def is_taken(reason: str) -> bool:
    return any(text in reason for text in TAKEN)


def silent(host: str, port: int) -> str:
    return f"nothing answers on {host}:{port}: open TCP port {port} in the server's firewall, or read the database's log in Dokploy, and try again"


def public_info(
    record: Record, spec: DatabaseSpec, reason: str = "", host: str = ""
) -> DatabaseInfo:
    """The database at its external address, `tls` once `host` answered with it."""
    return replace(
        info_of(record, spec, reason),
        host=host,
        port=port_of(record) or PORT,
        tls=bool(host),
    )


def failed(record: Record, spec: DatabaseSpec, detail: str) -> DatabaseInfo:
    return replace(public_info(record, spec), state="error", detail=detail)
