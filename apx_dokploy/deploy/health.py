"""After Dokploy says done, the application has to answer: a GET on its health route, retried while the container comes up."""

from __future__ import annotations

import httpx
from action_platform.runtime import dispatch

from apx_dokploy.deploy.abc import Health

ATTEMPTS = 12
PAUSE = 5
TIMEOUT = 10


class HttpHealth(Health):
    def answers(self, url: str, alive: bool = False) -> str | None:
        last = "no answer"

        for attempt in range(ATTEMPTS):
            status = get(url)

            if 200 <= status < 300 or (alive and 0 < status < 500):
                return None

            last = f"answered {status}" if status else "no answer"

            if attempt < ATTEMPTS - 1:
                dispatch.pause(PAUSE)

        return f"{url} {last} after {ATTEMPTS * PAUSE}s"


def get(url: str) -> int:
    """The status of a GET on `url`; 0 when nothing answered."""
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as client:
            return client.get(url).status_code
    except (httpx.HTTPError, OSError):
        return 0
