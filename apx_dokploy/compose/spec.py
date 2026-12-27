"""What one compose deploy is about, resolved once from the target's options, the release and the plugin's connection."""

from __future__ import annotations

from dataclasses import dataclass, field

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.core.release.tags import split_tag

from apx_dokploy.client.settings import setting
from apx_dokploy.deploy.spec import manifest_of, read_text

HEALTH_TIMEOUT = 300


@dataclass(frozen=True)
class ComposeOptions:
    """What `[[deploy.targets]]` in platform.toml passes to the target."""

    compose: str = ""
    project: str = ""
    images: dict[str, str] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    file: str = ""
    file_component: str = ""
    removes: tuple[str, ...] = ()
    health: str = ""
    health_timeout: int = HEALTH_TIMEOUT
    prune_images: bool = False


@dataclass(frozen=True)
class ComposeSpec:
    stage: str
    tag: str
    component: str
    version: str
    url: str | None
    api_key: str | None
    registry_username: str | None
    registry_password: str | None
    compose: str
    options: ComposeOptions
    file_text: str | None = None

    @classmethod
    def of(cls, ctx: Context, options: ComposeOptions) -> ComposeSpec:
        tag = ctx.tag or f"v{ctx.next_version}"
        component, _ = split_tag(tag)
        name = options.compose or str(
            manifest_of(ctx).get("project", {}).get("name") or ""
        )
        ships_file = bool(options.file) and options.file_component == component
        text = read_text(ctx, options.file) if ships_file else None

        if ships_file and text is None:
            raise DeployError(f"{tag} has no {options.file}")

        return cls(
            stage=ctx.stage or "",
            tag=tag,
            component=component,
            version=ctx.next_version,
            url=setting("url", env=ctx.env),
            api_key=setting("api_key", env=ctx.env),
            registry_username=setting("registry_username", env=ctx.env),
            registry_password=setting("registry_password", env=ctx.env),
            compose=name,
            options=options,
            file_text=text,
        )

    @property
    def variables(self) -> list[str]:
        """The variables of the compose's environment that name an image of the released component."""
        return [k for k, c in self.options.images.items() if c == self.component]
