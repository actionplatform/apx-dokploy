"""How the proxy in front of the application reaches it."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from apx_dokploy.client.abc import Record
    from apx_dokploy.deploy.spec import Spec


class Proxy(ABC):
    @abstractmethod
    def apply(self, app: Record, spec: Spec) -> None:
        """Bring the application's own route to the proxy options of the scope; never a setting other applications share."""
