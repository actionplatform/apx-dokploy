"""The contracts of the database context."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Literal

Answer = Literal["tls", "plaintext", "none"]


class Probe(ABC):
    """What a Postgres server answers to a client outside its network."""

    @abstractmethod
    def ask(self, host: str, port: int, seconds: float) -> Answer:
        """`tls` when it takes TLS and refuses a plaintext session, `plaintext` when it does not, `none` when nothing answered for `seconds`."""
