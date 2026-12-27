"""The OCI registry the image lives in: a manifest HEAD tells whether a tag was published, following the bearer challenge ghcr.io and Docker Hub send."""

from __future__ import annotations

import base64
import json
import re
from urllib import parse

import httpx
from action_platform.core.exception import DeployError

from apx_dokploy.deploy.abc import Registry

TIMEOUT = 30
DOCKER_HUB = "registry-1.docker.io"
DOCKER_HUB_NAMES = ("docker.io", "index.docker.io", DOCKER_HUB)
MANIFEST_TYPES = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)


class RegistryDenied(DeployError):
    """The registry refused the credentials, or refused an anonymous pull of a private image."""


class OciRegistry(Registry):
    def exists(
        self,
        image: str,
        tag: str,
        username: str | None = None,
        password: str | None = None,
    ) -> bool:
        return image_exists(image, tag, username, password)


def host_of(image: str) -> str:
    """The registry an image reference names: `ghcr.io` for `ghcr.io/acme/shop`, Docker Hub for a bare name."""
    return _split(image)[0]


def image_exists(
    image: str,
    tag: str,
    username: str | None = None,
    password: str | None = None,
) -> bool:
    """Whether `image:tag` is in its registry — a manifest HEAD, with the bearer token the registry asks for when it asks for one."""
    registry, name = _split(image)
    target = f"https://{registry}/v2/{name}/manifests/{tag}"
    basic = (
        base64.b64encode(f"{username}:{password}".encode()).decode()
        if username and password
        else None
    )
    status, challenge = _head(target, "Basic " + basic if basic else None)

    if status == 401 and challenge:
        token = _token(challenge, basic)
        status, _ = _head(target, f"Bearer {token}")

    if status == 200:
        return True

    if status == 404:
        return False

    if status in (401, 403):
        raise RegistryDenied(f"registry {registry} answered {status} for {name}:{tag}")

    raise DeployError(f"registry {registry} answered {status} for {name}:{tag}")


def _split(image: str) -> tuple[str, str]:
    head, _, rest = image.partition("/")

    if rest and head in DOCKER_HUB_NAMES:
        return DOCKER_HUB, rest if "/" in rest else f"library/{rest}"

    if rest and ("." in head or ":" in head or head == "localhost"):
        return head, rest

    name = image if "/" in image else f"library/{image}"

    return DOCKER_HUB, name


def _head(target: str, authorization: str | None) -> tuple[int, str]:
    headers = {"accept": MANIFEST_TYPES}

    if authorization:
        headers["authorization"] = authorization

    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as client:
            response = client.head(target, headers=headers)
    except httpx.HTTPError as e:
        raise DeployError(f"registry unreachable: {e}") from e

    if response.status_code >= 400:
        return response.status_code, response.headers.get("www-authenticate", "")

    return response.status_code, ""


def _token(challenge: str, basic: str | None) -> str:
    fields = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
    realm = fields.get("realm")

    if not realm:
        raise DeployError(f"registry challenge not understood: {challenge}")

    query = {k: v for k, v in fields.items() if k in ("service", "scope")}
    headers = {"authorization": f"Basic {basic}"} if basic else {}

    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as client:
            response = client.get(f"{realm}?{parse.urlencode(query)}", headers=headers)
            response.raise_for_status()
            data = json.loads(response.text)
    except httpx.HTTPStatusError as e:
        raise RegistryDenied(
            f"registry token refused ({e.response.status_code}): check the credentials"
        ) from e
    except httpx.HTTPError as e:
        raise DeployError(f"registry unreachable: {e}") from e

    return data.get("token") or data.get("access_token") or ""
