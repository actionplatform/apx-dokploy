"""The `dokploy` deploy target: the CI publishes `<image>:<version>`, the platform points the Dokploy application at that tag and asks it to deploy.

    [deploy]
    target = "dokploy"
    url = "https://dokploy.example.com"     # or the plugin option / AP_DOKPLOY_URL
    image = "ghcr.io/acme/shop"             # default: ghcr.io/<[source_host] repo>
    project = "shop"                        # Dokploy project; default: the platform project of the app
    application = "shop"                    # Dokploy application; default: [project] name
    port = 8000                             # what the container listens on; default: the Dockerfile's EXPOSE, else 8000
    health = "/health"                      # must answer 2xx after the deploy; "" skips it; unset: /health answering below 500

    [deploy.source]                         # optional: build on the host from git instead of pulling an image
    provider = "git"
    url = "https://github.com/acme/shop.git"  # default: the [source_host] repository on GitHub
    branch = "main"                         # default: the release tag, v<version>
    dockerfile = "Dockerfile"
    context = "."
    ssh_key_id = "..."                      # a private repository: the id of an SSH key stored in Dokploy

    [deploy.env]                            # set on the application before each deploy
    LOG_LEVEL = "info"

    [deploy.domains]                        # optional: without one, Dokploy generates
    prod = "shop.example.com"               # <app>.<server ip>.traefik.me (plain HTTP)
    dev = "shop-dev.example.com"            # a domain added on the platform needs no entry here

    [deploy.environments]                   # optional: scope -> Dokploy environment name
    prod = "production"                     # a scope without an entry keeps its own name

One Dokploy project per platform project, one Dokploy environment per scope (`ctx.stage`),
one application per app inside it; `create` provisions what is missing. The API key never
touches platform.toml: it is the plugin's `api_key` option (`AP_DOKPLOY_API_KEY` on
a deploy job) or `DOKPLOY_API_KEY` on a machine.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from action_platform.abc import DeployTarget
from action_platform.abc.network import Origin
from action_platform.core.context import Check, Context, DeployResult, Diagnosis
from action_platform.core.exception import DeployError
from action_platform.runtime.logging import logger

from apx_dokploy.client.abc import Record
from apx_dokploy.client.client import Dokploy
from apx_dokploy.client.settings import setting
from apx_dokploy.deploy.abc import Health, Readiness, Registry
from apx_dokploy.deploy.checks import (
    ApiCheck,
    ApplicationCheck,
    ImageCheck,
    SettingsCheck,
)
from apx_dokploy.deploy.deployments import DokployDeployments
from apx_dokploy.deploy.flow import rebind, ship
from apx_dokploy.deploy.health import HttpHealth
from apx_dokploy.deploy.origin import (
    addresses_of,
    applications,
    connected,
    origin_of,
)
from apx_dokploy.deploy.parts import Parts
from apx_dokploy.deploy.provision import DokployProvisioner
from apx_dokploy.deploy.registry import OciRegistry
from apx_dokploy.deploy.spec import Options, Spec
from apx_dokploy.deploy.status import diagnosis_of, is_deployed
from apx_dokploy.domain.domains import DokployDomains
from apx_dokploy.proxy.traefik import TraefikProxy


class DokployTarget(DeployTarget):
    name = "dokploy"
    proxy_options = frozenset({"protocol", "connect_timeout", "response_timeout"})
    registry: Registry = OciRegistry()
    health: Health = HttpHealth()

    def __init__(
        self,
        url: str | None = None,
        api_key: str | None = None,
        image: str | None = None,
        project: str | None = None,
        application: str | None = None,
        port: int | None = None,
        domains: dict[str, str] | None = None,
        environments: dict[str, str] | None = None,
        registry_username: str | None = None,
        registry_password: str | None = None,
        health: str | None = None,
        env: dict[str, str] | None = None,
        source: dict[str, Any] | None = None,
        **_: object,
    ) -> None:
        self.options = Options(
            url=url,
            api_key=api_key,
            image=image,
            project=project,
            application=application,
            port=int(port) if port else None,
            domains=dict(domains or {}),
            environments={str(k): str(v) for k, v in (environments or {}).items()},
            registry_username=registry_username,
            registry_password=registry_password,
            health=health,
            env=dict(env or {}),
            source=dict(source or {}),
        )
        self._last: Context | None = None

    @classmethod
    def origin(
        cls, options: Mapping[str, Any], env: Mapping[str, str]
    ) -> Origin | None:
        """The private network of the instance the application runs on."""
        return origin_of(setting("url", options.get("url"), env))

    @classmethod
    def addresses(
        cls, options: Mapping[str, Any], env: Mapping[str, str]
    ) -> tuple[str, ...]:
        """The public address of each server the application runs on; empty when Dokploy does not say."""
        try:
            url = setting("url", options.get("url"), env)
            api = connected(url, env, options.get("api_key"))

            return addresses_of(api, applications(api, options, env))
        except Exception:
            return ()

    def environment(self, ctx: Context, variables: dict[str, str]) -> None:
        """Merge `variables` into the application environment this deploy writes before it starts."""
        self.options = replace(self.options, env={**self.options.env, **variables})

    def apply_environment(self, ctx: Context, variables: dict[str, str]) -> None:
        """Write `variables` over the application's current environment now, without deploying: what a target run by a CI job needs."""
        if not variables:
            return

        spec = self.spec(ctx)
        parts = self.parts(spec)
        app = parts.provisioner.ensure(spec)

        parts.deployments.environment(app, dict(variables))

    def spec(self, ctx: Context) -> Spec:
        self._last = ctx

        return Spec.of(ctx, self.options)

    def parts(self, spec: Spec) -> Parts:
        """The Dokploy implementation of every responsibility; override to swap one."""
        if not spec.url or not spec.api_key:
            raise DeployError(
                "dokploy url or api key missing: see the dokploy.settings check"
            )

        api = Dokploy(spec.url, spec.api_key)

        return Parts(
            api=api,
            provisioner=DokployProvisioner(api),
            domains=DokployDomains(api),
            deployments=DokployDeployments(api),
            proxy=TraefikProxy(api),
        )

    def checks(self, spec: Spec) -> list[Readiness]:
        """Settings first; the rest only once there is an instance to ask."""
        settings = SettingsCheck()

        if not settings.run(spec).ok:
            return [settings]

        parts = self.parts(spec)

        published = [] if spec.source else [ImageCheck(self.registry)]

        return [
            settings,
            *published,
            ApiCheck(parts.api),
            ApplicationCheck(parts.provisioner),
        ]

    def preflight(self, ctx: Context) -> None:
        blocking = [c for c in self.readiness(ctx) if c.blocking]

        if blocking:
            raise DeployError("; ".join(f"{c.id}: {c.detail}" for c in blocking))

    def readiness(self, ctx: Context) -> list[Check]:
        spec = self.spec(ctx)
        results: list[Check] = []

        for check in self.checks(spec):
            if check.id == ApplicationCheck.id and not results[-1].ok:
                break

            results.append(check.run(spec))

        return results

    def create(self, ctx: Context) -> None:
        spec = self.spec(ctx)
        self.parts(spec).provisioner.ensure(spec)

    def deploy(self, ctx: Context) -> DeployResult:
        spec = self.spec(ctx)
        parts = self.parts(spec)

        if getattr(ctx, "bind_only", False) and spec.hostnames:
            answered = rebind(parts, spec, self.name)

            if answered is not None:
                return answered

        if spec.source is None:
            image = ImageCheck(self.registry).run(spec)

            if image.blocking:
                raise DeployError(f"{image.detail}: {image.fix}")

        return ship(parts, self.health, spec, self.name)

    def rollback(self, ctx: Context, to_version: str | None = None) -> None:
        spec = self.spec(ctx)
        parts = self.parts(spec)
        app = parts.provisioner.find(spec)

        if app is None:
            raise DeployError(f"no dokploy application for {spec.stage}")

        version = to_version or parts.deployments.previous_version(app)

        if not version:
            raise DeployError(
                "no earlier version in the deployment history to go back to"
            )

        result = self.deploy(replace(ctx, next_version=version))

        if not result.ok:
            raise DeployError(result.error or "rollback failed")

    def diagnose(self, ctx: Context) -> Diagnosis:
        spec = self.spec(ctx)

        try:
            parts = self.parts(spec)
            app = parts.provisioner.find(spec)
            where = parts.provisioner.locate(spec)
        except DeployError as e:
            return Diagnosis(
                ok=False,
                target=self.name,
                status="unreachable",
                details={"error": str(e)},
            )

        if app is None:
            return Diagnosis(ok=False, target=self.name, status="missing")

        return diagnosis_of(
            self.name, app, where, parts.domains.url_of(app, spec.borrowed)
        )

    def delete(self, ctx: Context) -> None:
        spec = self.spec(ctx)

        for gone in self.parts(spec).provisioner.remove(spec):
            logger.info("dokploy: deleted %s", gone)

    def verify(self, version: str, stage: str | None = None) -> bool:
        app = self._application(stage)

        if app is None:
            return False

        return is_deployed(app, version)

    def url(self, version: str, stage: str | None = None) -> str | None:
        spec = self._spec_for(stage)

        try:
            parts = self.parts(spec)
            app = parts.provisioner.find(spec)
        except DeployError:
            return None

        return parts.domains.url_of(app, spec.borrowed) if app else None

    def _application(self, stage: str | None) -> Record | None:
        spec = self._spec_for(stage)

        return self.parts(spec).provisioner.find(spec)

    def _spec_for(self, stage: str | None) -> Spec:
        """`verify` and `url` come without a context: the last one this target saw, on the stage asked for."""
        base = self._last or Context(repo_root=Path.cwd())

        return Spec.of(replace(base, stage=stage or base.stage or "prod"), self.options)
