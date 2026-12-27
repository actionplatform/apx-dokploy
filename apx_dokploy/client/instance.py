"""What identifies a Dokploy instance and the servers it runs services on: its private network and their public addresses."""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from urllib.parse import SplitResult, urlsplit

from apx_dokploy.client.abc import Api, Record

KIND = "dokploy"
DEFAULT_PORTS = {"http": 80, "https": 443}


def network_of(url: str) -> str:
    """The private network of the instance at `url`, `dokploy:<host[:port]>`; empty when the url names none."""
    parts = _split(url)
    host = parts.hostname or ""

    try:
        port = parts.port
    except ValueError:
        return ""

    if not host:
        return ""

    if ":" in host:
        host = f"[{host}]"

    if port is None or port == DEFAULT_PORTS.get(parts.scheme):
        return f"{KIND}:{host}"

    return f"{KIND}:{host}:{port}"


def host_of(url: str) -> str:
    return _split(url).hostname or ""


def address_of(api: Api, record: Record) -> str:
    """The IP of the server a service runs on; empty when Dokploy does not know it."""
    server = record.get("server") or {}

    return str(server.get("ipAddress") or api.get("settings.getIp") or "")


def is_public(address: str) -> bool:
    try:
        return "%" not in address and ipaddress.ip_address(address).is_global
    except ValueError:
        return False


def is_within(address: str, blocks: Iterable[str]) -> bool:
    """Whether one of the CIDR `blocks` holds the address; a host name is in none."""
    try:
        found = ipaddress.ip_address(address)
    except ValueError:
        return False

    return any(found in ipaddress.ip_network(block) for block in blocks)


def blocks_of(addresses: Iterable[str]) -> tuple[str, ...]:
    """The addresses as CIDR blocks of one address each; empty when any of them is not a public one."""
    found = sorted(set(addresses))

    if not all(is_public(address) for address in found):
        return ()

    return tuple(str(ipaddress.ip_network(address)) for address in found)


def _split(url: str) -> SplitResult:
    text = url.strip()

    try:
        return urlsplit(text if "//" in text else f"//{text}")
    except ValueError:
        return urlsplit("")
