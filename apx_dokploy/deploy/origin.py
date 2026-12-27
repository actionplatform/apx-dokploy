"""Where the workloads of a target connect from: the private network of their Dokploy instance and the public addresses of the servers they run on."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import httpx
from action_platform.abc.network import Origin
from action_platform.core.exception import DeployError

from apx_dokploy.client.abc import Api, Record
from apx_dokploy.client.client import Dokploy
from apx_dokploy.client.instance import address_of, blocks_of, network_of
from apx_dokploy.client.settings import setting


def origin_of(url: str | None) -> Origin | None:
    network = network_of(url or "")

    return Origin(network=network) if network else None


@contextmanager
def asking(
    url: str | None, env: Mapping[str, str], key: str | None = None
) -> Iterator[Api]:
    """The target's instance; whatever goes wrong while it is asked is a DeployError, never an address left out."""
    found = setting("api_key", key, env)

    if not url or not found:
        raise DeployError(
            "dokploy: the url and the API key are needed to know the application's address"
        )

    try:
        yield Dokploy(url, found)
    except (httpx.InvalidURL, ValueError, LookupError, TypeError, AttributeError) as e:
        raise DeployError(
            f"dokploy: the instance did not say where the application runs ({type(e).__name__})"
        ) from e


def addresses_of(api: Api, services: list[Record] | None) -> tuple[str, ...]:
    """The addresses of the servers `services` run on. A service still to be created goes to Dokploy's own server; None, when it is not known which one it is, says something only while the instance has no other server."""
    if services is None and api.get("server.all"):
        raise DeployError(
            "dokploy: the target does not name its service and the instance has more than one server, so its address is not known"
        )

    found = blocks_of(address_of(api, service) for service in services or [{}])

    if not found:
        raise DeployError(
            "dokploy: the server the app runs on has no public IP in Dokploy: set it in the server's settings"
        )

    return found


def applications(
    api: Api, options: Mapping[str, Any], env: Mapping[str, str]
) -> list[Record] | None:
    """The applications of the target, one per scope; None when neither the options nor the job name it."""
    path = [part for part in str(env.get("AP_APP") or "").split("/") if part]
    name = _slug(options.get("application") or (path[-1] if path else ""))
    platform = path[1] if len(path) == 3 else ""
    project = str(options.get("project") or "") or _slug(platform)

    if not name:
        return None

    homes = {project, name} if project else set()

    return [
        api.get("application.one", applicationId=found["applicationId"])
        for held in api.get("project.all") or []
        if not homes or held.get("name") in homes
        for environment in held.get("environments") or []
        for found in environment.get("applications") or []
        if found.get("name") == name
    ]


def _slug(name: object) -> str:
    return str(name).strip().lower().replace(" ", "-")
