"""A Postgres service of a Dokploy instance: found by id or by name, created beside the scope's application, deployed, read back and removed with its volume."""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING

from action_platform.core.exception import DeployError
from action_platform.database_provider import DatabaseInfo
from action_platform.runtime.logging import emit

from apx_dokploy.client.client import ApiError
from apx_dokploy.database.record import (
    conflicts_of,
    deploying,
    info_of,
    read,
    state_of,
)
from apx_dokploy.database.tls import blocks
from apx_dokploy.deploy.spec import Location, Spec

if TYPE_CHECKING:
    from action_platform.database_provider import DatabaseSpec

    from apx_dokploy.client.abc import Api, Record
    from apx_dokploy.database.public import Publisher
    from apx_dokploy.deploy.abc import Provisioner

APP_NAME_LENGTH = 56
VOLUME_ATTEMPTS = 10
VOLUME_PAUSE = 2


class PostgresService:
    def __init__(
        self, api: Api, provisioner: Provisioner, publisher: Publisher
    ) -> None:
        self.api = api
        self.provisioner = provisioner
        self.publisher = publisher

    def find(self, spec: DatabaseSpec) -> Record | None:
        """The database `external_ref` names; by name when there is no reference or nothing is left under it."""
        if spec.external_ref:
            found = self._read(spec.external_ref)

            if found is not None:
                return found

        return self._named(spec)

    def ensure(self, spec: DatabaseSpec) -> DatabaseInfo:
        """The database of the scope, created and deployed when it is missing; one that holds other credentials is answered as an error and left alone."""
        if spec.access == "public":
            blocks(spec.sources)

        record = self.find(spec) or self._create(spec)

        if conflicts_of(record, spec):
            return info_of(record, spec)

        if spec.access == "public":
            return self.publisher.ensure(read(self.api, record), spec)

        if state_of(record) != "error":
            return info_of(record, spec)

        current, reason = deploying(self.api, "postgres.deploy", record)

        return info_of(current, spec, reason)

    def status(self, spec: DatabaseSpec) -> DatabaseInfo:
        record = self.find(spec)

        if record is None:
            return _missing(spec)

        if spec.access == "public" and not conflicts_of(record, spec):
            return self.publisher.status(record, spec)

        return info_of(record, spec)

    def narrow(self, spec: DatabaseSpec) -> DatabaseInfo:
        """The public database with the sources of `spec`, deployed again when they changed; a missing one is never created."""
        blocks(spec.sources)
        record = self.find(spec)

        if record is None:
            return _missing(spec)

        if conflicts_of(record, spec):
            return info_of(record, spec)

        return self.publisher.ensure(read(self.api, record), spec)

    def remove(self, spec: DatabaseSpec) -> None:
        """Only the database referenced, never another of the same name; without a reference, the one of that name when it holds the spec's credentials."""
        if spec.external_ref:
            record = self._read(spec.external_ref)
        else:
            record = self._named(spec)

            if record is not None and conflicts_of(record, spec):
                raise DeployError(f"not deleted: {info_of(record, spec).detail}")

        if record is None:
            return

        self.api.post("postgres.remove", {"postgresId": record["postgresId"]})
        emit(f"dokploy: deleted database {record['appName']}")
        self._remove_volume(record)

    def _create(self, spec: DatabaseSpec) -> Record:
        place = placement(spec)
        application = self.provisioner.find(place) or {}
        environment = self.provisioner.ensure_environment(place)
        body = {
            "name": name_of(spec),
            "appName": app_name_of(spec),
            "databaseName": spec.name,
            "databaseUser": spec.username,
            "databasePassword": spec.password,
            "dockerImage": f"postgres:{spec.version}",
            "environmentId": environment["environmentId"],
            "description": "Managed by Action Platform",
            **_server_of(application),
        }
        created = self.api.post("postgres.create", body)
        emit(f"dokploy: created database {created['appName']}")

        return created

    def _read(self, postgres_id: str) -> Record | None:
        try:
            return self.api.get("postgres.one", postgresId=postgres_id)
        except ApiError as e:
            if e.status == 404:
                return None

            raise

    def _named(self, spec: DatabaseSpec) -> Record | None:
        name = name_of(spec)

        for environment in self.provisioner.environments(placement(spec)):
            for found in environment.get("postgres") or []:
                if found.get("name") == name:
                    return self._read(found["postgresId"])

        return None

    def _remove_volume(self, record: Record) -> None:
        """Dokploy keeps the volume of a removed database; it can go once Docker has stopped the container."""
        volume = f"{record['appName']}-data"
        reason = ""

        if not any(m.get("volumeName") == volume for m in record.get("mounts") or []):
            return

        for attempt in range(VOLUME_ATTEMPTS):
            if attempt:
                time.sleep(VOLUME_PAUSE)

            try:
                self.api.post(
                    "dockerVolume.removeVolume",
                    {"volumeName": volume, **_server_of(record)},
                )

                return
            except ApiError as e:
                if "no such volume" in e.detail.lower():
                    return

                reason = str(e)

                if e.status in (401, 403, 404):
                    break

        raise DeployError(
            f"the database is deleted and its volume {volume} is not, remove it in Dokploy: {reason}"
        )


def placement(spec: DatabaseSpec) -> Spec:
    """The deploy target's view of the scope, so both resolve the same project and environment."""
    application = _slug(spec.app)

    return Spec(
        stage=spec.scope,
        version="",
        url=None,
        api_key=None,
        image=None,
        project=_slug(spec.project),
        application=application,
        port=0,
        domains={},
        registry_username=None,
        registry_password=None,
        environment=spec.scope,
        legacy=Location(application, spec.scope),
    )


def name_of(spec: DatabaseSpec) -> str:
    return f"{_slug(spec.app)}-{spec.name}"


def app_name_of(spec: DatabaseSpec) -> str:
    """The database's hostname before the suffix Dokploy adds, short enough for a DNS label with it."""
    name = re.sub(r"[^a-z0-9]+", "-", f"{spec.app}-{spec.scope}".lower())

    return f"{name[: APP_NAME_LENGTH - 3].strip('-')}-db"


def _missing(spec: DatabaseSpec) -> DatabaseInfo:
    return DatabaseInfo(
        external_ref=spec.external_ref,
        state="error",
        detail="the database does not exist in Dokploy",
    )


def _server_of(record: Record) -> Record:
    return {"serverId": record["serverId"]} if record.get("serverId") else {}


def _slug(name: str) -> str:
    return name.strip().lower().replace(" ", "-")
