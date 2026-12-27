"""Every responsibility of a deploy, wired to one Dokploy instance."""

from __future__ import annotations

from dataclasses import dataclass

from apx_dokploy.client.abc import Api
from apx_dokploy.deploy.abc import Deployments, Provisioner
from apx_dokploy.domain.abc import Domains
from apx_dokploy.proxy.abc import Proxy


@dataclass(frozen=True)
class Parts:
    """Every responsibility wired to one instance."""

    api: Api
    provisioner: Provisioner
    domains: Domains
    deployments: Deployments
    proxy: Proxy
