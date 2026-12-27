"""The Dokploy REST API (`/api/<router>.<procedure>`, `x-api-key`) over httpx."""

from __future__ import annotations

import json
from typing import Any
from urllib import parse

import httpx
from action_platform.core.exception import DeployError

from apx_dokploy.client.abc import Api

TIMEOUT = 30


class ApiError(DeployError):
    def __init__(self, status: int, detail: str) -> None:
        hint = (
            " (a wrong key, or one whose rate limit ran out: create it without a rate limit under Settings > API Keys)"
            if status == 401
            else ""
        )
        super().__init__(f"dokploy answered {status}: {detail}{hint}")
        self.status = status
        self.detail = detail


class Dokploy(Api):
    """One Dokploy instance: `get` and `post` against its API with the key."""

    def __init__(self, url: str, api_key: str, timeout: int = TIMEOUT) -> None:
        self.url = url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def get(self, procedure: str, **query: Any) -> Any:
        target = f"{self.url}/api/{procedure}"

        if query:
            target += "?" + parse.urlencode(query)

        return self._send("GET", target, None)

    def post(self, procedure: str, body: dict[str, Any] | None = None) -> Any:
        return self._send("POST", f"{self.url}/api/{procedure}", body or {})

    def _send(self, method: str, target: str, body: dict[str, Any] | None) -> Any:
        headers = {"x-api-key": self.api_key, "accept": "application/json"}

        try:
            with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
                response = client.request(method, target, json=body, headers=headers)
                response.raise_for_status()
                text = response.text
        except httpx.HTTPStatusError as e:
            raise ApiError(e.response.status_code, e.response.text[:500]) from e
        except httpx.HTTPError as e:
            raise DeployError(f"dokploy unreachable at {self.url}: {e}") from e

        return json.loads(text) if text.strip() else None
