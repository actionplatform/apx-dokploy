"""The `dokploy` database provider: a Postgres service in the Dokploy environment of the app's scope, reached on `dokploy-network` by its service name or, when it is public, on an external port with TLS."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from json import JSONDecodeError
from typing import ClassVar

import httpx
from action_platform.abc import Option
from action_platform.abc.network import Origin
from action_platform.core.exception import DeployError
from action_platform.database_provider import (
    Access,
    DatabaseInfo,
    DatabaseProvider,
    DatabaseProviderError,
    DatabaseSpec,
    Reach,
    Step,
)

from apx_dokploy.client import connection
from apx_dokploy.client.abc import Api
from apx_dokploy.client.client import TIMEOUT, Dokploy
from apx_dokploy.client.instance import network_of
from apx_dokploy.database.abc import Probe
from apx_dokploy.database.probe import PostgresProbe
from apx_dokploy.database.public import Publisher
from apx_dokploy.database.service import PostgresService
from apx_dokploy.deploy.provision import DokployProvisioner

PUBLISH_TIMEOUT = 120


class DokployDatabaseProvider(DatabaseProvider):
    slug = "dokploy"
    name = "Dokploy"
    access: ClassVar[tuple[Access, ...]] = ("private", "public")
    probe: Probe = PostgresProbe()
    options: ClassVar[tuple[Option, ...]] = (
        Option(
            "url",
            "Dokploy URL",
            "url",
            help="Where the Dokploy dashboard answers, https://dokploy.example.com.",
            required=True,
        ),
        Option(
            "api_key",
            "API key",
            "secret",
            help="Generated under Settings > API Keys in Dokploy, without a rate limit. Creates and deletes databases on your behalf.",
            required=True,
            action_label="Generate key in Dokploy",
            action_url="{url}/dashboard/settings/profile",
        ),
    )

    def reach(self, access: Access, origin: Origin) -> Reach:
        network = network_of(str(self.settings.get("url") or ""))

        if access == "public" or (network and origin.network == network):
            return Reach(True)

        return Reach(
            False,
            "a private Dokploy database answers only to apps deployed to the same Dokploy instance, at the same url",
        )

    def check(self) -> list[Step]:
        try:
            with self._failures():
                found = connection.check(self.settings)
        except DatabaseProviderError as e:
            return [Step("connection", False, str(e))]

        notes = filter(None, (found.detail, found.facts.get("warning")))
        detail = self._redacted("; ".join(notes))

        if found.status == "not_configured":
            return [Step("settings", False, detail)]

        return [
            Step("settings", True),
            Step("connection", found.status == "connected", detail),
        ]

    def ensure(self, spec: DatabaseSpec) -> DatabaseInfo:
        if spec.engine not in self.engines:
            raise DatabaseProviderError(
                f"dokploy keeps no {spec.engine} database: use {', '.join(self.engines)}"
            )

        with self._failures(spec):
            info = self._service(spec).ensure(spec)

        return replace(info, detail=self._redacted(info.detail, spec))

    def status(self, spec: DatabaseSpec) -> DatabaseInfo:
        with self._failures(spec):
            info = self._service(spec).status(spec)

        return replace(info, detail=self._redacted(info.detail, spec))

    def narrow(self, spec: DatabaseSpec) -> DatabaseInfo | None:
        """The public database closed to the addresses of `spec`; None for a private one or without addresses."""
        if spec.access != "public" or not spec.sources:
            return None

        with self._failures(spec):
            info = self._service(spec).narrow(spec)

        return replace(info, detail=self._redacted(info.detail, spec))

    def delete(self, spec: DatabaseSpec) -> None:
        with self._failures(spec):
            self._service(spec).remove(spec)

    def url(self, spec: DatabaseSpec, info: DatabaseInfo) -> str:
        host = f"[{info.host}]" if ":" in info.host else info.host

        return super().url(spec, replace(info, host=host))

    def api(self, timeout: int = TIMEOUT) -> Api:
        url = str(self.settings.get("url") or "").strip()
        key = str(self.settings.get("api_key") or "").strip()

        if not url or not key:
            raise DatabaseProviderError("dokploy: set the connection's url and api_key")

        return Dokploy(url, key, timeout)

    def _service(self, spec: DatabaseSpec) -> PostgresService:
        """Dokploy looks for a free port and deploys within one request, which takes longer than any other."""
        api = self.api(PUBLISH_TIMEOUT if spec.access == "public" else TIMEOUT)
        publisher = Publisher(api, self.probe, str(self.settings.get("url") or ""))

        return PostgresService(api, DokployProvisioner(api), publisher)

    @contextmanager
    def _failures(self, spec: DatabaseSpec | None = None) -> Iterator[None]:
        """Whatever goes wrong with the instance, as the contract's error and without the key or the password."""
        try:
            yield
        except (JSONDecodeError, httpx.InvalidURL):
            raise DatabaseProviderError(
                "dokploy: the url does not answer as a Dokploy instance"
            ) from None
        except DeployError as e:
            raise DatabaseProviderError(self._redacted(str(e), spec)) from None

    def _redacted(self, text: str, spec: DatabaseSpec | None = None) -> str:
        secrets = (self.settings.get("api_key"), spec.password if spec else "")

        for secret in filter(None, secrets):
            text = text.replace(secret, "***")

        return text
