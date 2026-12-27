"""The proxy options of a scope on the application's own Traefik file, the one Dokploy keeps per application. The Traefik settings every application of the server shares, its entrypoints and their read timeout among them, are never read nor written."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import yaml
from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit, logger

from apx_dokploy.client.abc import Api, Record
from apx_dokploy.deploy.spec import ProxyOptions, Spec
from apx_dokploy.proxy.abc import Proxy

CONNECT_TIMEOUT = 30
IDLE_CONNECTIONS = 200


class TraefikProxy(Proxy):
    def __init__(self, api: Api) -> None:
        self.api = api

    def apply(self, app: Record, spec: Spec) -> None:
        """Written only when it changes something: Dokploy writes a route again whenever its domain changes, which drops the options."""
        if spec.proxy is None:
            return

        try:
            changed = self._apply(app, spec.proxy)
        except DeployError as e:
            if spec.proxy.any:
                raise DeployError(
                    f"the proxy options of {spec.stage} were not applied: {e}"
                ) from e

            logger.info("dokploy: the route of %s was not read: %s", spec.stage, e)

            return

        if changed:
            emit(f"dokploy: route of {app['appName']}: {spec.proxy}")

    def _apply(self, app: Record, options: ProxyOptions) -> bool:
        found = _parsed(
            self.api.get(
                "application.readTraefikConfig", applicationId=app["applicationId"]
            )
        )
        name = str(app["appName"])

        if options.any and not _services(found, name):
            raise DeployError("the application has no route: it needs a domain")

        wanted = routed(found, name, options)

        if wanted == found:
            return False

        self.api.post(
            "application.updateTraefikConfig",
            {
                "applicationId": app["applicationId"],
                "traefikConfig": yaml.safe_dump(wanted, sort_keys=False),
            },
        )

        return True


def _parsed(text: Any) -> dict[str, Any]:
    try:
        found = yaml.safe_load(str(text or "")) or {}
    except yaml.YAMLError as e:
        raise DeployError("its Traefik file is not valid YAML") from e

    if not isinstance(found, dict):
        raise DeployError("its Traefik file is not a table")

    return found


def _services(config: dict[str, Any], app_name: str) -> list[dict[str, Any]]:
    """The load balancers Dokploy keeps for the application's domains."""
    services = (config.get("http") or {}).get("services") or {}

    return [
        service["loadBalancer"]
        for name, service in services.items()
        if name.startswith(f"{app_name}-service-") and service.get("loadBalancer")
    ]


def routed(
    config: dict[str, Any], app_name: str, options: ProxyOptions
) -> dict[str, Any]:
    """`config` with `options` on every service of the application. The name of the transport says what the platform set before, so an option cleared on the scope is undone and what a person wrote stays."""
    config = deepcopy(config)
    plain, h2c = f"{app_name}-platform", f"{app_name}-platform-h2c"
    transport = _transport(options)
    name = h2c if options.protocol == "h2c" else plain

    for balancer in _services(config, app_name):
        before = balancer.get("serversTransport")
        protocol = options.protocol or ("http" if before == h2c else "")

        if protocol:
            for server in balancer.get("servers") or []:
                server["url"] = _reached(str(server.get("url") or ""), protocol)

        if transport:
            balancer["serversTransport"] = name
        elif before in (plain, h2c):
            del balancer["serversTransport"]

    http = config.get("http") or {}
    kept = {
        key: value
        for key, value in (http.get("serversTransports") or {}).items()
        if key not in (plain, h2c)
    }

    if transport:
        kept[name] = transport

    if kept:
        http["serversTransports"] = kept
    else:
        http.pop("serversTransports", None)

    return config


def _transport(options: ProxyOptions) -> dict[str, Any] | None:
    """The transport that carries the timeouts and marks an h2c route as the platform's, on Traefik's defaults for the rest; None when neither is set."""
    if options.protocol != "h2c" and not options.timed:
        return None

    timeouts = {"dialTimeout": f"{options.connect_timeout or CONNECT_TIMEOUT}s"}

    if options.response_timeout:
        timeouts["responseHeaderTimeout"] = f"{options.response_timeout}s"

    return {"maxIdleConnsPerHost": IDLE_CONNECTIONS, "forwardingTimeouts": timeouts}


def _reached(url: str, protocol: str) -> str:
    _, separator, address = url.partition("://")

    return f"{protocol}://{address}" if separator else url
