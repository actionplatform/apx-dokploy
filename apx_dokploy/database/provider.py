"""The `dokploy` database provider: a Postgres service in the Dokploy environment of the app's scope, reached on `dokploy-network` by its service name."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from json import JSONDecodeError
from typing import ClassVar

import httpx
from action_platform.abc import Option
from action_platform.core.exception import DeployError
from action_platform.database_provider import (
    DatabaseInfo,
    DatabaseProvider,
    DatabaseProviderError,
    DatabaseSpec,
    Step,
)

from apx_dokploy.client import connection
from apx_dokploy.client.abc import Api
from apx_dokploy.client.client import Dokploy
from apx_dokploy.database.service import PostgresService
from apx_dokploy.deploy.provision import DokployProvisioner


class DokployDatabaseProvider(DatabaseProvider):
    slug = "dokploy"
    name = "Dokploy"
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
            info = self._service().ensure(spec)

        return replace(info, detail=self._redacted(info.detail, spec))

    def status(self, spec: DatabaseSpec) -> DatabaseInfo:
        with self._failures(spec):
            return self._service().status(spec)

    def delete(self, spec: DatabaseSpec) -> None:
        with self._failures(spec):
            self._service().remove(spec)

    def api(self) -> Api:
        url = str(self.settings.get("url") or "").strip()
        key = str(self.settings.get("api_key") or "").strip()

        if not url or not key:
            raise DatabaseProviderError("dokploy: set the connection's url and api_key")

        return Dokploy(url, key)

    def _service(self) -> PostgresService:
        api = self.api()

        return PostgresService(api, DokployProvisioner(api))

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
