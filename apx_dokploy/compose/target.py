"""The `dokploy/compose` deploy target: a release moves the images of its component on a compose service that already exists.

    [[deploy.targets]]
    name = "stack"
    kind = "dokploy/compose"
    compose = "shop"                        # the service's name in Dokploy, or its id; default: [project] name
    project = "shop"                        # its Dokploy project, when two services share the name
    images = { SHOP_API = "api", SHOP_WEB = "web" }  # variable of the compose's environment -> component; "" is the root
    env = { COMPOSE_PROFILES = "jobs" }     # written over the environment on every deploy
    file = "deploy/docker-compose.yml"      # the compose file, read from the release
    file_component = "api"                  # the component whose releases ship the file
    removes = ["old-worker"]                # services a release may drop; any other refuses the deploy
    health = "/health"                      # must answer 2xx on the service's domain; "" skips it
    health_timeout = 300
    prune_images = true                     # remove the server's unused images after a deploy

The url and the key come from the plugin's connection only. The deployment is kept in the deploy journal, so a deploy that replaces the worker running it is followed by the next worker to its end. A failure is reported and nothing is rolled back: the compose may have run its migrations.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from action_platform.abc import DeployTarget
from action_platform.abc.network import Origin
from action_platform.core.context import Check, Context, DeployResult, Diagnosis
from action_platform.core.exception import DeployError

from apx_dokploy.client.abc import Record
from apx_dokploy.client.client import Dokploy
from apx_dokploy.client.settings import setting
from apx_dokploy.compose.checks import (
    compose_check,
    images_check,
    release_check,
    settings_check,
)
from apx_dokploy.compose.environment import tag_of, values
from apx_dokploy.compose.flow import ComposeFlow, known
from apx_dokploy.compose.service import ComposeService, url_of
from apx_dokploy.compose.spec import HEALTH_TIMEOUT, ComposeOptions, ComposeSpec
from apx_dokploy.deploy import health as http
from apx_dokploy.deploy.abc import Registry
from apx_dokploy.deploy.origin import addresses_of, connected, origin_of
from apx_dokploy.deploy.registry import OciRegistry
from apx_dokploy.domain.domains import FAILED, binding

PRUNE_TIMEOUT = 900


class DokployComposeTarget(DeployTarget):
    name = "dokploy/compose"
    registry: Registry = OciRegistry()

    def __init__(
        self,
        compose: str | None = None,
        project: str | None = None,
        images: dict[str, str] | None = None,
        env: dict[str, str] | None = None,
        file: str | None = None,
        file_component: str | None = None,
        removes: list[str] | None = None,
        health: str | None = None,
        health_timeout: int | None = None,
        prune_images: bool = False,
        url: str | None = None,
        api_key: str | None = None,
        **_: object,
    ) -> None:
        self.written = bool(url or api_key)
        self.options = ComposeOptions(
            compose=str(compose or ""),
            project=str(project or ""),
            images={str(k): str(v) for k, v in (images or {}).items()},
            env={str(k): str(v) for k, v in (env or {}).items()},
            file=str(file or "").removeprefix("./"),
            file_component=str(file_component or ""),
            removes=tuple(str(s) for s in removes or ()),
            health=str(health or ""),
            health_timeout=int(health_timeout or HEALTH_TIMEOUT),
            prune_images=bool(prune_images),
        )
        self.variables: dict[str, str] = {}
        self._last: Context | None = None

    @classmethod
    def origin(
        cls, options: Mapping[str, Any], env: Mapping[str, str]
    ) -> Origin | None:
        """The private network of the connection's instance, where the compose runs."""
        return origin_of(setting("url", env=env))

    @classmethod
    def addresses(
        cls, options: Mapping[str, Any], env: Mapping[str, str]
    ) -> tuple[str, ...]:
        """The public address of the server the compose runs on; empty when Dokploy does not say."""
        try:
            api = connected(setting("url", env=env), env)
            name = str(options.get("compose") or "")
            project = str(options.get("project") or "")
            services = [ComposeService(api).find(name, project)] if name else None

            return addresses_of(api, services)
        except Exception:
            return ()

    def spec(self, ctx: Context) -> ComposeSpec:
        if self.written:
            raise DeployError(
                f"{self.name}: the url and the key come from the dokploy connection; remove them from the target"
            )

        self._last = ctx

        return ComposeSpec.of(ctx, self.options)

    def service(self, spec: ComposeSpec, timeout: int | None = None) -> ComposeService:
        if not spec.url or not spec.api_key:
            raise DeployError(settings_check(spec).detail)

        if timeout is None:
            return ComposeService(Dokploy(spec.url, spec.api_key))

        return ComposeService(Dokploy(spec.url, spec.api_key, timeout))

    def environment(self, ctx: Context, variables: dict[str, str]) -> None:
        """Merge `variables` into the compose's environment this deploy writes before it starts."""
        self.variables = {**self.variables, **variables}

    def resumes(self) -> bool:
        return bool((known(self.name) or {}).get("requested"))

    def lock_key(self, ctx: Context) -> str | None:
        return f"dokploy-compose:{self.options.project}/{self.options.compose}"

    def preflight(self, ctx: Context) -> None:
        """A deploy an earlier attempt started passed its checks then, and the compose is mid-deployment because of it."""
        if known(self.name) is not None:
            return

        blocking = [c for c in self.readiness(ctx) if c.blocking]

        if blocking:
            raise DeployError("; ".join(f"{c.id}: {c.detail}" for c in blocking))

    def readiness(self, ctx: Context) -> list[Check]:
        try:
            spec = self.spec(ctx)
        except DeployError as e:
            return [Check("compose.release", False, str(e))]

        checks = [settings_check(spec), release_check(spec)]

        if any(c.blocking for c in checks):
            return checks

        found, compose = compose_check(spec, self.service(spec))
        checks.append(found)

        if compose is not None:
            checks.append(images_check(spec, self.registry, compose))

        return checks

    def deploy(self, ctx: Context) -> DeployResult:
        result = DeployResult(
            ok=True,
            target=self.name,
            version=ctx.next_version,
            domains=[
                binding(h, FAILED, "a compose service keeps its own domains")
                for h in getattr(ctx, "hostnames", ())
            ],
        )

        if result.domains and getattr(ctx, "bind_only", False):
            return result

        try:
            spec = self.spec(ctx)
            flow = ComposeFlow(
                name=self.name,
                spec=spec,
                service=self.service(spec),
                pruner=self.service(spec, PRUNE_TIMEOUT),
                registry=self.registry,
                get=http.get,
                variables=self.variables,
            )
            result.url, verified = flow.run()
        except DeployError as e:
            result.ok, result.error = False, str(e)

            return result

        result.verified = verified or None

        return result

    def rollback(self, ctx: Context, to_version: str | None = None) -> None:
        raise NotImplementedError(
            f"{self.name} never rolls back, its migrations may have run: release the fix, or deploy the earlier release"
        )

    def diagnose(self, ctx: Context) -> Diagnosis:
        try:
            compose = self._current(ctx)
        except DeployError as e:
            return Diagnosis(
                ok=False,
                target=self.name,
                status="unreachable",
                details={"error": str(e)},
            )

        images = self._images(compose)
        status = str(compose.get("composeStatus") or "unknown")
        versions = sorted({tag_of(image) for image in images.values()} - {""})

        return Diagnosis(
            ok=status == "done",
            target=self.name,
            status=status,
            version=", ".join(versions) or None,
            url=url_of(compose),
            details=images,
        )

    def live_version(self, ctx: Context) -> str | None:
        """The version all the images share; None when they differ, since a deployment names the version of one component only."""
        compose = self._current(ctx)
        tags = {tag_of(image) for image in self._images(compose).values()}

        if compose.get("composeStatus") != "done" or len(tags) != 1:
            return None

        return tags.pop() or None

    def verify(self, version: str, stage: str | None = None) -> bool:
        """Whether an image of the compose is pinned at `version` and its last deployment ended well."""
        compose = self._current(self._context())
        tags = {tag_of(image) for image in self._images(compose).values()}

        return compose.get("composeStatus") == "done" and version in tags

    def url(self, version: str, stage: str | None = None) -> str | None:
        try:
            return url_of(self._current(self._context()))
        except DeployError:
            return None

    def _images(self, compose: Record) -> dict[str, str]:
        current = values(str(compose.get("env") or ""))

        return {name: current.get(name, "") for name in self.options.images}

    def _context(self) -> Context:
        """`verify` and `url` come without a context: the last one this target saw."""
        return self._last or Context(repo_root=Path.cwd())

    def _current(self, ctx: Context) -> Record:
        spec = self.spec(ctx)

        return self.service(spec).find(spec.compose, spec.options.project)
