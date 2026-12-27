"""What one deploy call is about, resolved once from the target's options, `platform.toml` and the settings chain — no state kept between calls."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.plugins import machine_env

from apx_dokploy.client.settings import setting

MANIFEST = "platform.toml"
DEFAULT_PORT = 8000
EXPOSE = re.compile(r"^\s*EXPOSE\s+(\d+)", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class Location:
    """Where an application lives on Dokploy: a project and one of its environments."""

    project: str
    environment: str

    def __str__(self) -> str:
        return f"{self.project}/{self.environment}"


@dataclass(frozen=True)
class Source:
    """Where a build-from-git deploy takes the code: a repository, the ref to check out and how Dokploy builds it."""

    url: str
    ref: str
    dockerfile: str = "Dockerfile"
    context: str = "."
    ssh_key_id: str | None = None

    @classmethod
    def of(cls, raw: dict[str, Any], manifest: dict[str, Any], version: str) -> Source:
        provider = str(raw.get("provider") or "git")

        if provider != "git":
            raise DeployError(
                f'dokploy source provider {provider!r} is not supported: use "git"'
            )

        host = manifest.get("source_host", {})
        repo = str(host.get("repo") or "")
        fallback = (
            f"https://github.com/{repo}.git"
            if repo and host.get("kind") == "github"
            else ""
        )
        url = str(raw.get("url") or fallback)

        if not url:
            raise DeployError(
                "dokploy source has no repository: set [deploy.source] url"
            )

        key = raw.get("ssh_key_id")

        return cls(
            url=url,
            ref=str(raw.get("branch") or f"v{version}"),
            dockerfile=str(raw.get("dockerfile") or "Dockerfile"),
            context=str(raw.get("context") or "."),
            ssh_key_id=str(key) if key else None,
        )


@dataclass(frozen=True)
class ProxyOptions:
    """What the scope sets for the proxy in front of the application; an empty protocol and a timeout of 0 are not set."""

    protocol: str = ""
    connect_timeout: int = 0
    response_timeout: int = 0

    @classmethod
    def of(cls, ctx: Context) -> ProxyOptions | None:
        """None when the platform does not say: a scope it does not know, or an action-platform before the options."""
        found = getattr(ctx, "proxy", None)

        if found is None:
            return None

        return cls(found.protocol, found.connect_timeout, found.response_timeout)

    @property
    def timed(self) -> bool:
        return bool(self.connect_timeout or self.response_timeout)

    @property
    def any(self) -> bool:
        return bool(self.protocol) or self.timed

    def __str__(self) -> str:
        said = [
            self.protocol,
            f"connect timeout {self.connect_timeout}s" if self.connect_timeout else "",
            f"response timeout {self.response_timeout}s"
            if self.response_timeout
            else "",
        ]

        return ", ".join(s for s in said if s) or "the proxy's defaults"


@dataclass(frozen=True)
class Options:
    """What `[deploy]` in platform.toml passes to the target."""

    url: str | None = None
    api_key: str | None = None
    image: str | None = None
    project: str | None = None
    application: str | None = None
    port: int | None = None
    domains: dict[str, str] = field(default_factory=dict)
    environments: dict[str, str] = field(default_factory=dict)
    registry_username: str | None = None
    registry_password: str | None = None
    health: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    source: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Spec:
    stage: str
    version: str
    url: str | None
    api_key: str | None
    image: str | None
    project: str
    application: str
    port: int
    domains: dict[str, str]
    registry_username: str | None
    registry_password: str | None
    environment: str = ""
    legacy: Location | None = None
    health: str = "/health"
    alive: bool = False
    env: dict[str, str] = field(default_factory=dict)
    source: Source | None = None
    serves: bool = True
    hostnames: tuple[str, ...] = ()
    proxy: ProxyOptions | None = None

    @classmethod
    def of(cls, ctx: Context, options: Options) -> Spec:
        manifest = manifest_of(ctx)
        name = _name(ctx, manifest, options)
        stage = ctx.stage or "prod"
        project = options.project or _platform_project(ctx) or name
        home = options.project or name
        environment = options.environments.get(stage) or stage
        repo = str(manifest.get("source_host", {}).get("repo") or "")
        image = options.image or (f"ghcr.io/{repo.lower()}" if repo else None)
        source = (
            Source.of(options.source, manifest, ctx.next_version)
            if options.source
            else None
        )
        dockerfile = source.dockerfile if source else "Dockerfile"

        declared = options.port or exposed(ctx, dockerfile)
        port = int(declared or DEFAULT_PORT)

        return cls(
            stage=stage,
            version=ctx.next_version,
            url=setting("url", options.url, ctx.env),
            api_key=setting("api_key", options.api_key, ctx.env),
            image=image,
            project=project,
            environment=environment,
            legacy=Location(home, stage),
            application=options.application or name,
            port=port,
            domains=dict(options.domains),
            registry_username=setting(
                "registry_username", options.registry_username, ctx.env
            ),
            registry_password=setting(
                "registry_password", options.registry_password, ctx.env
            ),
            health="/health" if options.health is None else options.health,
            alive=options.health is None,
            env={str(k): str(v) for k, v in options.env.items()},
            source=source,
            serves=bool(declared) or options.health != "",
            hostnames=_hostnames(ctx),
            proxy=ProxyOptions.of(ctx),
        )

    @property
    def location(self) -> Location:
        return Location(self.project, self.environment)

    @property
    def locations(self) -> list[Location]:
        """Where the application may live: the mapped place first, then where an earlier version of this plugin provisioned it."""
        found = [self.location]

        if self.legacy is not None and self.legacy not in found:
            found.append(self.legacy)

        return found

    @property
    def app_name(self) -> str:
        """The appName asked for; Dokploy stores it with a random suffix."""
        return f"{self.application}-{self.stage}"

    @property
    def reference(self) -> str:
        if self.source is not None:
            return f"{self.source.url}@{self.source.ref}"

        return f"{self.image}:{self.version}"

    @property
    def domain(self) -> str | None:
        return self.domains.get(self.stage)

    @property
    def borrowed(self) -> set[str]:
        """The handed hostnames `[deploy.domains]` does not name: never the application's own address."""
        return set(self.hostnames) - {self.domain}


def _hostnames(ctx: Context) -> tuple[str, ...]:
    """The scope's manual domains the platform hands the deploy; none from an action-platform before them."""
    handed = getattr(ctx, "hostnames", None) or ()

    return tuple(dict.fromkeys(h.lower().rstrip(".") for h in handed if h))


def read_text(ctx: Context, name: str) -> str | None:
    """A file of the release through `ctx.files` when the context has it, else from `ctx.repo_root` (action-platform before it)."""
    files = getattr(ctx, "files", None)

    if files is not None:
        return files.read_text(name)

    path = Path(ctx.repo_root) / name

    return path.read_text(encoding="utf-8") if path.is_file() else None


def manifest_of(ctx: Context) -> dict[str, Any]:
    text = read_text(ctx, MANIFEST)

    return tomllib.loads(text) if text else {}


def exposed(ctx: Context, dockerfile: str) -> int | None:
    """The port the app's Dockerfile declares with its last `EXPOSE`, the one of the stage that runs; None without one."""
    found = EXPOSE.findall(read_text(ctx, dockerfile) or "")

    return int(found[-1]) if found else None


def _app_path(ctx: Context) -> list[str]:
    """`AP_APP` = `<org>/<project>/<app>`, as the platform hands it to a deploy job."""
    app = str(ctx.env.get("AP_APP") or machine_env().get("AP_APP") or "")

    return [part for part in app.strip("/").split("/") if part]


def _platform_project(ctx: Context) -> str | None:
    path = _app_path(ctx)

    if len(path) != 3:
        return None

    return path[1].strip().lower().replace(" ", "-") or None


def _name(ctx: Context, manifest: dict[str, Any], options: Options) -> str:
    """`[project] name`, else the app the platform deploys; never a directory's name, which on the platform is a temporary one."""
    path = _app_path(ctx)
    found = manifest.get("project", {}).get("name") or (path[-1] if path else "")

    if found:
        return str(found).strip().lower().replace(" ", "-")

    if options.project and options.application:
        return options.application

    raise DeployError(
        "no name for the Dokploy project and application: set [project] name in platform.toml, "
        "or the target's project and application options"
    )
