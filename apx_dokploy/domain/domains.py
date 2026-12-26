"""The scope's domain from `[deploy.domains]` over HTTPS; without one, a host Dokploy generates, so every deploy reports a URL. The manual domains the platform hands a deploy are bound next to it."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit

from apx_dokploy.client.abc import Api, Record
from apx_dokploy.deploy.spec import Spec
from apx_dokploy.domain.abc import Domains

ACTIVE = "active"
PENDING = "pending"
FAILED = "failed"


def binding(hostname: str, state: str, detail: str = "", target: str = "") -> Record:
    """What the platform reads for a hostname it handed the deploy."""
    return {"hostname": hostname, "state": state, "detail": detail, "target": target}


class DokployDomains(Domains):
    def __init__(self, api: Api) -> None:
        self.api = api

    def ensure(self, app: Record, spec: Spec) -> None:
        """Without `[deploy.domains]` for the scope, and while an application that serves HTTP has none, Dokploy generates `<app>.<ip>.traefik.me` (plain HTTP); a worker (`health = ""` and no port) gets none."""
        host = spec.domain
        existing = [d for d in self._of(app) if d.get("host") not in spec.borrowed]

        if host:
            if any(d.get("host") == host for d in existing):
                return
        elif existing or not spec.serves:
            return
        else:
            host = str(
                self.api.post("domain.generateDomain", {"appName": app["appName"]})
            )

        secure = host in spec.domains.values()
        self._create(app, spec, host, secure)

    def bind(self, app: Record, spec: Spec) -> list[Record]:
        """A hostname Dokploy refuses is answered `failed` with its reason and never fails the deploy."""
        if not spec.hostnames:
            return []

        if not spec.serves:
            return [
                binding(h, FAILED, "the application serves no port")
                for h in spec.hostnames
            ]

        try:
            existing = {str(d.get("host")).lower(): d for d in self._of(app)}
            address = self._address(app)
        except DeployError as e:
            return [binding(h, FAILED, str(e)) for h in spec.hostnames]

        return [
            self._bind(app, spec, hostname, existing.get(hostname), address)
            for hostname in spec.hostnames
        ]

    def _bind(
        self,
        app: Record,
        spec: Spec,
        hostname: str,
        found: Record | None,
        address: str,
    ) -> Record:
        """The domain starts on plain HTTP and takes its Let's Encrypt certificate once its record reaches the server: Traefik does not ask again for a certificate refused before that."""
        waiting = f"{hostname} must resolve to {address or 'the Dokploy server'} before its certificate is requested"

        try:
            if found is None:
                self._create(app, spec, hostname, secure=False)

                return binding(hostname, PENDING, waiting, address)

            if not found.get("https"):
                unreached = self._unreached(app, hostname, address)

                if unreached:
                    return binding(
                        hostname, PENDING, f"{waiting}: {unreached}", address
                    )

                self._secure(spec, hostname, found)
        except DeployError as e:
            emit(f"dokploy: the domain {hostname} is not bound: {e}")

            return binding(hostname, FAILED, str(e))

        return binding(hostname, ACTIVE, target=address)

    def _create(self, app: Record, spec: Spec, host: str, secure: bool) -> None:
        self.api.post(
            "domain.create",
            {
                "host": host,
                "applicationId": app["applicationId"],
                **self._route(spec, secure),
            },
        )
        emit(f"dokploy: domain {host} -> {app['appName']}:{spec.port}")

    def _secure(self, spec: Spec, host: str, found: Record) -> None:
        self.api.post(
            "domain.update",
            {
                "host": host,
                "domainId": found["domainId"],
                **self._route(spec, secure=True),
            },
        )
        emit(f"dokploy: domain {host} asks for its certificate")

    @staticmethod
    def _route(spec: Spec, secure: bool) -> dict[str, Any]:
        return {
            "port": spec.port,
            "https": secure,
            "certificateType": "letsencrypt" if secure else "none",
            "domainType": "application",
        }

    def _address(self, app: Record) -> str:
        """The IP of the server the application runs on; empty when Dokploy does not know it."""
        server = app.get("server") or {}

        return str(server.get("ipAddress") or self.api.get("settings.getIp") or "")

    def _unreached(self, app: Record, hostname: str, address: str) -> str | None:
        """Why Dokploy does not see `hostname` reaching the server, None when it does, a CDN in front included."""
        query = {
            "domain": hostname,
            "serverIp": address,
            "serverId": app.get("serverId"),
        }
        answer = self.api.post(
            "domain.validateDomain", {k: v for k, v in query.items() if v}
        )

        if answer.get("isValid") and not answer.get("ipMismatch"):
            return None

        return str(answer.get("error") or "its record does not reach the server")

    def url_of(
        self, app: Record, borrowed: Collection[str] = frozenset()
    ) -> str | None:
        """The application's address, HTTPS first; a `borrowed` hostname is never it, since its record points at that address."""
        try:
            domains = self._of(app)
        except DeployError:
            return None

        for domain in sorted(domains, key=lambda d: not d.get("https")):
            if domain.get("host") and domain["host"] not in borrowed:
                scheme = "https" if domain.get("https") else "http"

                return f"{scheme}://{domain['host']}{domain.get('path') or ''}"

        return None

    def _of(self, app: Record) -> list[Record]:
        return (
            self.api.get("domain.byApplicationId", applicationId=app["applicationId"])
            or []
        )
