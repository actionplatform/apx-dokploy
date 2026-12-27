"""Readiness of a compose deploy: the connection, the released component, the service and the images, checked without changing anything."""

from __future__ import annotations

from action_platform.core.context import Check
from action_platform.core.exception import DeployError

from apx_dokploy.client.abc import Record
from apx_dokploy.compose.environment import pinned, repository_of
from apx_dokploy.compose.service import ComposeService, services_of
from apx_dokploy.compose.spec import ComposeSpec
from apx_dokploy.deploy.abc import Registry
from apx_dokploy.deploy.registry import RegistryDenied


def settings_check(spec: ComposeSpec) -> Check:
    settings = {"url": spec.url, "api_key": spec.api_key}
    missing = [name for name, found in settings.items() if not found]

    if missing:
        return Check(
            "dokploy.settings",
            False,
            f"the dokploy connection has no {' and no '.join(missing)}",
            fix="set the dokploy plugin's url and api_key options",
        )

    return Check("dokploy.settings", True, "url and api key are set")


def release_check(spec: ComposeSpec) -> Check:
    if spec.variables:
        return Check(
            "compose.release", True, f"{spec.tag} moves {', '.join(spec.variables)}"
        )

    return Check(
        "compose.release",
        False,
        f"no image of the target belongs to {spec.component or 'the root release'}",
        fix='map a variable to the component: images = { SHOP_API = "api" }',
    )


def problems_of(
    spec: ComposeSpec, service: ComposeService, compose: Record
) -> list[str]:
    """Why the release's compose file cannot replace the one that runs."""
    if spec.file_text is None:
        return []

    names = set(services_of(spec.file_text))
    domains = compose.get("domains") or []
    routed = {str(d["serviceName"]) for d in domains if d.get("serviceName")}
    dropped = set(service.services(compose)) - names - set(spec.options.removes)
    found = [
        f"a domain routes to {name}, which the compose of {spec.tag} does not define"
        for name in sorted(routed - names)
    ]

    if dropped:
        found.append(
            f"the compose of {spec.tag} drops {', '.join(sorted(dropped))}: name them in the target's removes to accept it"
        )

    return found


def compose_check(
    spec: ComposeSpec, service: ComposeService
) -> tuple[Check, Record | None]:
    """The check of the service, and the service when the release can be pinned on it."""
    try:
        compose = service.find(spec.compose, spec.options.project)
        pinned(str(compose.get("env") or ""), spec.variables, spec.version)

        if spec.file_text is not None:
            service.source(compose, spec.tag, spec.options.file, spec.file_text)

        problems = problems_of(spec, service, compose)
    except DeployError as e:
        return Check("compose.service", False, str(e)), None

    if problems:
        return Check("compose.service", False, "; ".join(problems)), compose

    if compose.get("composeStatus") == "running":
        busy = Check(
            "compose.service",
            False,
            f"{spec.compose} is mid-deployment",
            severity="warning",
            fix="Dokploy runs this deploy after it",
        )

        return busy, compose

    return Check("compose.service", True, f"{spec.compose} takes {spec.tag}"), compose


def published(spec: ComposeSpec, registry: Registry, image: str) -> bool:
    """Whether the registry has `image` at the release's version; the saved credential is sent only to a registry that refuses to answer without one."""
    name = repository_of(image)

    try:
        return registry.exists(name, spec.version)
    except RegistryDenied:
        if not (spec.registry_username and spec.registry_password):
            raise

    return registry.exists(
        name, spec.version, spec.registry_username, spec.registry_password
    )


def unpublished(spec: ComposeSpec, registry: Registry, images: list[str]) -> list[str]:
    """The images of the release the registry does not have yet."""
    return [i for i in sorted(set(images)) if not published(spec, registry, i)]


def images_check(spec: ComposeSpec, registry: Registry, compose: Record) -> Check:
    """A missing image only warns: the targets this one runs after publish it in the same deploy. A registry that refuses to answer blocks."""
    env = str(compose.get("env") or "")
    images = sorted(set(pinned(env, spec.variables, spec.version).values()))

    try:
        missing = unpublished(spec, registry, images)
    except RegistryDenied as e:
        return Check(
            "image.published",
            False,
            str(e),
            fix="save a registry_username and registry_password that can read the images",
        )
    except DeployError as e:
        return Check("image.published", False, str(e), severity="warning")

    if missing:
        return Check(
            "image.published",
            False,
            f"not in the registry yet: {', '.join(missing)}",
            severity="warning",
            fix="the deploy waits for the pipeline that publishes them",
        )

    return Check("image.published", True, f"in the registry: {', '.join(images)}")
