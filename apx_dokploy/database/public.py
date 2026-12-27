"""A Postgres service of a Dokploy instance opened to the internet: TLS first, then the external port, which stays only while the server refuses plaintext."""

from __future__ import annotations

import random
import re
import time
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Literal

from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit

from apx_dokploy.client.instance import address_of, host_of, is_public, is_within
from apx_dokploy.database.record import (
    PORT,
    deploying,
    info_of,
    read,
    state_of,
)
from apx_dokploy.database.tls import (
    COMMAND,
    blocks,
    digest,
    is_configured,
    script,
)

if TYPE_CHECKING:
    from action_platform.database_provider import DatabaseInfo, DatabaseSpec

    from apx_dokploy.client.abc import Api, Record
    from apx_dokploy.database.abc import Probe

PORTS = range(20000, 30000)
PORT_ATTEMPTS = 10
TAKEN = ("already in use", "already allocated")
ENSURE_SECONDS = 60
STATUS_SECONDS = 10
CONTAINER_ATTEMPTS = 15
CONTAINER_PAUSE = 3
CLOSED = "the database took connections without TLS, so its port was closed: it stays closed until its configuration changes or it is deleted"
EARLIER = "it runs with the access rules it was created with, not the current ones"
CLOSED_MARK = re.compile(r"\s*\[closed without TLS: [0-9a-f]+\]")

Container = Literal["current", "other", "none"]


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
            host = self._host(record)
            wanted = self._script(spec, host)

            if is_closed(record, wanted):
                return self._kept_closed(record, spec)

            current, reason = self._start(record, wanted)

            if state_of(current) != "ready":
                return public_info(current, spec, reason)

            return self._verified(current, spec, host, wanted)
        except DeployError as e:
            return failed(record, spec, str(e))

    def status(self, record: Record, spec: DatabaseSpec) -> DatabaseInfo:
        """The database as it answers. One that still runs with earlier access rules is ready and says so: only `ensure` applies the current ones."""
        host = self._host(record)
        port = port_of(record)

        if CLOSED_MARK.search(str(record.get("description"))):
            return failed(record, spec, CLOSED)

        if state_of(record) != "ready":
            return public_info(record, spec)

        if not port:
            return failed(record, spec, "the database has no external port in Dokploy")

        running = self._running(record, self._script(spec, host))

        if running == "none":
            return replace(public_info(record, spec), state="pending")

        answer = self.probe.ask(host, port, STATUS_SECONDS)

        if answer == "tls":
            detail = EARLIER if running == "other" else ""

            return replace(public_info(record, spec, host=host), detail=detail)

        if answer == "plaintext":
            return failed(record, spec, f"port {port} takes connections without TLS")

        return failed(record, spec, silent(host, port))

    @staticmethod
    def _script(spec: DatabaseSpec, host: str) -> str:
        """An application on the database's own server reaches its public address through Docker's proxy, as the host's gateway."""
        return script(spec.sources, gateway=is_within(host, blocks(spec.sources)))

    def _start(self, record: Record, wanted: str) -> tuple[Record, str]:
        """Bring the database to the wanted script and a port, deploying whatever Dokploy does not say it deployed."""
        if not is_configured(record, wanted):
            record = self._configure(record, wanted)

        if not port_of(record):
            return self._publish(record)

        if state_of(record) == "ready":
            return record, ""

        current, reason = deploying(self.api, "postgres.deploy", record)

        return self._publish(record) if is_taken(reason) else (current, reason)

    def _save(self, record: Record, **fields: Any) -> None:
        """Save `fields` as not deployed, in one write: Dokploy says `done` again only once a deployment of them ends."""
        self.api.post(
            "postgres.update",
            {
                "postgresId": record["postgresId"],
                "applicationStatus": "idle",
                **fields,
            },
        )

    def _configure(self, record: Record, wanted: str) -> Record:
        self._save(record, command=COMMAND, args=[wanted], description=unmarked(record))
        saved = read(self.api, record)

        if not is_configured(saved, wanted) or state_of(saved) == "ready":
            raise DeployError(
                "this Dokploy does not keep the arguments of a database's container, which TLS needs: update Dokploy; the database was not published"
            )

        return saved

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

    def _verified(
        self, record: Record, spec: DatabaseSpec, host: str, wanted: str
    ) -> DatabaseInfo:
        """Ready once the container that runs is the one of the wanted script and its port answers with TLS only."""
        running = self._settled(record, wanted)

        if running == "other":
            self._save(record)

        if running != "current":
            return failed(
                record,
                spec,
                "the container with the current access rules does not run: read the database's log in Dokploy and try again",
            )

        port = port_of(record)
        answer = self.probe.ask(host, port, ENSURE_SECONDS)

        if answer == "tls":
            return public_info(record, spec, host=host)

        if answer == "none":
            return failed(record, spec, silent(host, port))

        self._close(record, host, wanted)

        return failed(record, spec, CLOSED)

    def _settled(self, record: Record, wanted: str) -> Container:
        """What runs once the wanted script does, else at the last look."""
        running = self._running(record, wanted)

        for _ in range(CONTAINER_ATTEMPTS - 1):
            if running == "current":
                break

            time.sleep(CONTAINER_PAUSE)
            running = self._running(record, wanted)

        return running

    def _running(self, record: Record, wanted: str) -> Container:
        """`current` when every running container of the service was started with the wanted script, `other` when one was not, `none` when Dokploy lists none it can read."""
        server = {"serverId": record["serverId"]} if record.get("serverId") else {}
        name = record["appName"]
        found = self.api.get(
            "docker.getContainersByAppNameMatch", appName=name, **server
        )
        running = [
            container["containerId"]
            for container in found or []
            if container.get("state") == "running"
            and str(container.get("name")).startswith(f"{name}.")
        ]
        details = [
            self.api.get("docker.getConfig", containerId=container, **server)
            for container in running
        ]
        started = [detail["Config"].get("Cmd") for detail in details if detail]

        if not started:
            return "none"

        return "current" if all(cmd == [wanted] for cmd in started) else "other"

    def _close(self, record: Record, host: str, wanted: str) -> None:
        """Take the external port away and remember why; a database that is not seen closed is stopped."""
        port = port_of(record)
        mark = {"externalPort": 0, "description": marked(record, wanted)}
        saved = self._is_saved(record, mark)

        if not self._is_closing(record, host):
            self._stop(record)

        if saved:
            return

        try:
            self._save(record, **mark)
        except DeployError as e:
            raise DeployError(
                f"port {port} took connections without TLS and was closed, and Dokploy did not keep the reason: {e}"
            ) from None

    def _is_saved(self, record: Record, fields: Record) -> bool:
        try:
            self._save(record, **fields)
        except DeployError:
            return False

        return True

    def _is_closing(self, record: Record, host: str) -> bool:
        try:
            current, _ = deploying(
                self.api, "postgres.saveExternalPort", record, externalPort=0
            )

            if state_of(current) != "ready" or port_of(current):
                return False

            return self.probe.ask(host, port_of(record), 0) == "none"
        except DeployError:
            return False

    def _kept_closed(self, record: Record, spec: DatabaseSpec) -> DatabaseInfo:
        """A port taken away and not seen deployed may still be open, so the database is stopped."""
        if state_of(record) != "ready" or port_of(record):
            self._stop(record)

        return failed(record, spec, CLOSED)

    def _stop(self, record: Record) -> None:
        try:
            self.api.post("postgres.stop", {"postgresId": record["postgresId"]})
        except DeployError as e:
            raise DeployError(
                f"the external port of {record['appName']} may be open without TLS and could not be closed, stop the database in Dokploy now: {e}"
            ) from None

    def _host(self, record: Record) -> str:
        """The address of the database's server; on Dokploy's own server the host of its url when the instance names no public address."""
        address = address_of(self.api, record)

        if record.get("serverId") or is_public(address):
            return address

        return host_of(self.url) or address


def unmarked(record: Record) -> str:
    return CLOSED_MARK.sub("", str(record.get("description") or ""))


def marked(record: Record, wanted: str) -> str:
    """The service's description, keeping its text, with the script whose port was closed."""
    return f"{unmarked(record)} [closed without TLS: {digest(wanted)}]".strip()


def is_closed(record: Record, wanted: str) -> bool:
    return f"[closed without TLS: {digest(wanted)}]" in str(record.get("description"))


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
