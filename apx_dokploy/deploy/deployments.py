"""Running a version: the application points at the image tag, Dokploy deploys it, the target waits for the end."""

from __future__ import annotations

import time

from action_platform.core.exception import DeployError
from action_platform.runtime import dispatch
from action_platform.runtime.logging import emit

from apx_dokploy.client.abc import Api, Record
from apx_dokploy.deploy.abc import Deployments
from apx_dokploy.deploy.registry import host_of
from apx_dokploy.deploy.spec import Source, Spec

POLL = 5
WAIT = 900
FINAL = ("done", "error")
LOG_TAIL = 30


class DokployDeployments(Deployments):
    def __init__(self, api: Api) -> None:
        self.api = api

    def start(self, app: Record, spec: Spec) -> None:
        if spec.source is None:
            self._image(app, spec)
        else:
            self._git(app, spec.source)

        emit(f"dokploy: {app['appName']} <- {spec.reference}")

        if spec.env:
            self.environment(app, spec.env)

        self.api.post(
            "application.deploy",
            {
                "applicationId": app["applicationId"],
                "title": f"v{spec.version}",
                "description": f"action-platform deploy of {spec.version} to {spec.stage}",
            },
        )

    def environment(self, app: Record, variables: dict[str, str]) -> None:
        self.api.post(
            "application.saveEnvironment",
            {
                "applicationId": app["applicationId"],
                "env": merged(str(app.get("env") or ""), variables),
                "buildArgs": app.get("buildArgs") or "",
                "buildSecrets": app.get("buildSecrets") or "",
                "createEnvFile": bool(app.get("createEnvFile", True)),
            },
        )
        emit(f"dokploy: {app['appName']} env {', '.join(sorted(variables))}")

    def _image(self, app: Record, spec: Spec) -> None:
        self.api.post(
            "application.saveDockerProvider",
            {
                "applicationId": app["applicationId"],
                "dockerImage": spec.reference,
                "username": spec.registry_username,
                "password": spec.registry_password,
                "registryUrl": host_of(spec.image or "")
                if spec.registry_username
                else None,
            },
        )

    def _git(self, app: Record, source: Source) -> None:
        self.api.post(
            "application.saveGitProvider",
            {
                "applicationId": app["applicationId"],
                "customGitUrl": source.url,
                "customGitBranch": source.ref,
                "customGitBuildPath": source.context,
                "customGitSSHKeyId": source.ssh_key_id,
                "enableSubmodules": False,
                "watchPaths": [],
            },
        )
        self.api.post(
            "application.saveBuildType",
            {
                "applicationId": app["applicationId"],
                "buildType": "dockerfile",
                "dockerfile": source.dockerfile,
                "dockerContextPath": source.context,
                "dockerBuildStage": "",
                "herokuVersion": None,
                "railpackVersion": None,
            },
        )

    def wait(self, app: Record) -> str:
        deadline = time.monotonic() + WAIT
        seen = None

        while time.monotonic() < deadline:
            current = self.api.get(
                "application.one", applicationId=app["applicationId"]
            )
            status = str(current.get("applicationStatus") or "idle")

            if status != seen:
                emit(f"dokploy: {current.get('appName')} is {status}")
                seen = status

            if status in FINAL:
                return status

            dispatch.pause(POLL)

        return "timeout"

    def previous_version(self, app: Record) -> str | None:
        history = (
            self.api.get("deployment.all", applicationId=app["applicationId"]) or []
        )
        current = str(app.get("dockerImage") or "").rsplit(":", 1)[-1]
        versions = [
            str(d.get("title") or "")[1:]
            for d in history
            if d.get("status") == "done" and str(d.get("title") or "").startswith("v")
        ]

        for version in versions:
            if version != current:
                return version

        return None

    def failure(self, app: Record) -> str | None:
        """`errorMessage` and the log's last lines of the newest deployment; `readLogs` is missing on older Dokploy, which then gives the error alone."""
        history = (
            self.api.get("deployment.all", applicationId=app["applicationId"]) or []
        )

        if not history:
            return None

        latest = history[0]
        lines = [str(latest.get("errorMessage") or "").strip()]

        try:
            log = self.api.get(
                "deployment.readLogs",
                deploymentId=latest["deploymentId"],
                tail=LOG_TAIL,
            )
        except DeployError:
            log = ""

        lines.append(str(log or "").strip())
        reason = "\n".join(line for line in lines if line)

        return reason or None


def merged(current: str, wanted: dict[str, str]) -> str:
    """`current` (Dokploy's KEY=value lines) with `wanted` written over it; the other lines stay as they are."""
    lines = []
    seen = set()

    for line in current.splitlines():
        key = line.split("=", 1)[0].strip()

        if key in wanted:
            lines.append(f"{key}={wanted[key]}")
            seen.add(key)
        else:
            lines.append(line)

    lines.extend(f"{k}={v}" for k, v in wanted.items() if k not in seen)

    return "\n".join(lines)
