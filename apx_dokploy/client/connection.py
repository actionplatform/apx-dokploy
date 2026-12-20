"""Whether the organization's saved url and key work: one call to the instance with the key, the version and the projects it answers with."""

from __future__ import annotations

import ipaddress
from collections.abc import Callable
from urllib.parse import urlsplit

from action_platform.abc import ConnectionCheck, Options
from action_platform.core.exception import DeployError

from apx_dokploy.client.abc import Api
from apx_dokploy.client.client import ApiError, Dokploy


def warning_of(url: str) -> str:
    parts = urlsplit(url if "//" in url else f"//{url}")
    host = parts.hostname or ""

    try:
        ipaddress.ip_address(host)
        bare = True
    except ValueError:
        bare = False

    if parts.scheme == "http":
        return "the key travels unencrypted over plain http: use the instance's https domain"

    if bare and parts.port:
        return "the url is an IP address and a port: use the instance's https domain"

    return ""


def version_of(api: Api) -> str:
    try:
        found = api.get("settings.getDokployVersion")
    except Exception:
        return ""

    return str(found).strip() if isinstance(found, str) else ""


def check(
    options: Options, connect: Callable[[str, str], Api] | None = None
) -> ConnectionCheck:
    url = str(options.get("url") or "").strip()
    key = str(options.get("api_key") or "").strip()

    if not url or not key:
        return ConnectionCheck(
            "not_configured", "the url and the API key are not both saved"
        )

    facts = {"url": url}
    warning = warning_of(url)

    if warning:
        facts["warning"] = warning

    api = (connect or Dokploy)(url, key)

    try:
        projects = api.get("project.all")
    except ApiError as e:
        status = "unauthorized" if e.status in (401, 403) else "error"

        return ConnectionCheck(status, str(e), facts)
    except DeployError as e:
        return ConnectionCheck("error", str(e), facts)

    count = len(projects or [])
    version = version_of(api)
    facts["projects"] = str(count)

    if version:
        facts["version"] = version

    seen = f"Dokploy {version}, " if version else ""

    return ConnectionCheck("connected", f"{seen}{count} projects", facts)
