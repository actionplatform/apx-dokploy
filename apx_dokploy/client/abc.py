"""The contract of the Dokploy API every context reaches through."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

Record = dict[str, Any]


class Api(ABC):
    """A Dokploy instance's API: procedures read with `get`, changed with `post`."""

    @abstractmethod
    def get(self, procedure: str, **query: Any) -> Any: ...

    @abstractmethod
    def post(self, procedure: str, body: dict[str, Any] | None = None) -> Any: ...
