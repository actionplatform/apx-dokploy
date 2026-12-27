"""Asks a Postgres server, in its own protocol and without credentials, whether it takes TLS and refuses plaintext."""

from __future__ import annotations

import struct
import time

from action_platform.core.exception import DeployError
from action_platform.core.security.destination import DestinationError, connect

from apx_dokploy.database.abc import Answer, Probe

SSL_REQUEST = struct.pack("!ii", 8, 80877103)
PROTOCOL = 196608
STARTING = b"57P03"
TIMEOUT = 5
PAUSE = 2
ANSWER_SIZE = 1024


class PostgresProbe(Probe):
    def ask(self, host: str, port: int, seconds: float) -> Answer:
        deadline = time.monotonic() + seconds

        while True:
            answer = self._once(host, port)

            if answer != "none" or time.monotonic() + PAUSE > deadline:
                return answer

            time.sleep(PAUSE)

    def _once(self, host: str, port: int) -> Answer:
        try:
            offered = _exchange(host, port, SSL_REQUEST)

            if offered[:1] in (b"", b"E"):
                return "none"

            if offered != b"S":
                return "plaintext"

            refused = _exchange(host, port, startup())
        except DestinationError as e:
            raise DeployError(str(e)) from None
        except OSError:
            return "none"

        if refused[:1] == b"R":
            return "plaintext"

        if refused[:1] != b"E" or STARTING in refused:
            return "none"

        return "tls"


def startup() -> bytes:
    """The first message of a session without TLS, for a user that does not exist."""
    body = struct.pack("!i", PROTOCOL) + b"user\0probe\0database\0probe\0\0"

    return struct.pack("!i", len(body) + 4) + body


def _exchange(host: str, port: int, message: bytes) -> bytes:
    with connect((host, port), TIMEOUT) as connection:
        connection.settimeout(TIMEOUT)
        connection.sendall(message)

        return connection.recv(ANSWER_SIZE)
