"""How the application is reached."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from apx_dokploy.client.abc import Record
    from apx_dokploy.deploy.spec import Spec


class Domains(ABC):
    """How the application is reached."""

    @abstractmethod
    def ensure(self, app: Record, spec: Spec) -> None: ...

    @abstractmethod
    def url_of(self, app: Record) -> str | None: ...
