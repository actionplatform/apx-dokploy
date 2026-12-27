"""A compose service of a Dokploy instance: found by name, updated, deployed and read back."""

from __future__ import annotations

import re

from action_platform.core.exception import DeployError
from action_platform.runtime.logging import emit

from apx_dokploy.client.abc import Api, Record

SERVICE = re.compile(r"^  ([A-Za-z0-9_.-]+):\s*(?:#.*)?$")
REF_FIELDS = {"git": "customGitBranch", "github": "branch"}
LOG_TAIL = 30


def services_of(text: str) -> list[str]:
    """The services a compose file defines."""
    names = []
    inside = False

    for line in text.splitlines():
        match = SERVICE.match(line)

        if line.startswith("services:"):
            inside = True
        elif line and line[0] not in " #":
            inside = False
        elif inside and match:
            names.append(match.group(1))

    return names


class ComposeService:
    def __init__(self, api: Api) -> None:
        self.api = api

    def find(self, name: str, project: str = "") -> Record:
        """The one compose service called `name`, or with that id, in `project` when it is named."""
        if not name:
            raise DeployError("the target names no compose service: set compose")

        found = [
            (f"{p.get('name')}/{e.get('name')}", c["composeId"])
            for p in self.api.get("project.all") or []
            if not project or p.get("name") == project
            for e in p.get("environments") or []
            for c in e.get("compose") or []
            if name in (c.get("name"), c.get("composeId"))
        ]

        if not found:
            where = f" in project {project}" if project else ""

            raise DeployError(f"no compose service {name}{where} on Dokploy")

        if len(found) > 1:
            places = ", ".join(place for place, _ in found)

            raise DeployError(
                f"{len(found)} compose services are called {name} ({places}): set the target's project, or the service's id as compose"
            )

        return self.read(found[0][1])

    def read(self, compose_id: str) -> Record:
        return self.api.get("compose.one", composeId=compose_id)

    def services(self, compose: Record) -> list[str]:
        """The services the compose runs now; empty when Dokploy cannot tell."""
        if compose.get("sourceType") == "raw":
            return services_of(str(compose.get("composeFile") or ""))

        try:
            found = self.api.get(
                "compose.loadServices", composeId=compose["composeId"], type="cache"
            )
        except DeployError as e:
            emit(f"dokploy: the services that run now are unknown: {e}")

            return []

        return [str(name) for name in found or []]

    def source(self, compose: Record, tag: str, path: str, text: str) -> Record:
        """The fields that make the compose run the file of the release: the text of a raw one, the tag of one Dokploy clones."""
        kind = str(compose.get("sourceType") or "")

        if kind == "raw":
            return {"sourceType": "raw", "composeFile": text}

        if kind not in REF_FIELDS:
            raise DeployError(
                f"the compose's source {kind!r} is not supported: use git, github or raw"
            )

        kept = str(compose.get("composePath") or "").removeprefix("./")

        if kept != path:
            raise DeployError(
                f"the compose reads {kept or 'no file'} from its repository, the target ships {path}"
            )

        return {REF_FIELDS[kind]: tag}

    def update(self, compose: Record, fields: Record) -> None:
        self.api.post(
            "compose.update",
            {"composeId": compose["composeId"], "autoDeploy": False, **fields},
        )

    def deploy(self, compose: Record, title: str, description: str) -> None:
        self.api.post(
            "compose.deploy",
            {
                "composeId": compose["composeId"],
                "title": title,
                "description": description,
            },
        )

    def log(self, deployment: Record) -> str:
        """The last lines of a deployment's log; empty on a Dokploy that cannot read it."""
        try:
            found = self.api.get(
                "deployment.readLogs",
                deploymentId=deployment["deploymentId"],
                tail=LOG_TAIL,
            )
        except DeployError:
            return ""

        return str(found or "").strip()

    def running(self, compose: Record) -> set[str]:
        """The images of the compose's running containers."""
        server = _server_of(compose)
        containers = self.api.get(
            "docker.getContainersByAppNameMatch",
            appName=compose["appName"],
            appType="docker-compose",
            **server,
        )
        images = set()

        for container in containers or []:
            if container.get("state") != "running":
                continue

            details = self.api.get(
                "docker.getConfig", containerId=container["containerId"], **server
            )
            images.add(str(((details or {}).get("Config") or {}).get("Image") or ""))

        return images

    def prune(self, compose: Record) -> None:
        """Remove the images nothing on the server uses."""
        self.api.post("settings.cleanUnusedImages", _server_of(compose))


def _server_of(compose: Record) -> Record:
    return {"serverId": compose["serverId"]} if compose.get("serverId") else {}


def deployment_ids(compose: Record) -> list[str]:
    return [d["deploymentId"] for d in compose.get("deployments") or []]


def newest_of(compose: Record, known: list[str]) -> Record | None:
    """The latest deployment of the compose that is not in `known`."""
    fresh = [
        d for d in compose.get("deployments") or [] if d["deploymentId"] not in known
    ]

    return max(fresh, key=lambda d: str(d.get("createdAt") or ""), default=None)


def url_of(compose: Record) -> str | None:
    """The compose's address, HTTPS first."""
    domains = sorted(compose.get("domains") or [], key=lambda d: not d.get("https"))

    for domain in domains:
        if domain.get("host"):
            scheme = "https" if domain.get("https") else "http"

            return f"{scheme}://{domain['host']}"

    return None
