"""The compose deploy sequence, kept in the deploy journal: a worker this deploy replaces hands the job back, and the next one follows the same Dokploy deployment instead of starting another."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from action_platform.core.exception import DeployError
from action_platform.runtime import dispatch
from action_platform.runtime.logging import emit

from apx_dokploy.client.abc import Record
from apx_dokploy.client.client import ApiError
from apx_dokploy.compose.checks import unpublished
from apx_dokploy.compose.environment import pinned
from apx_dokploy.compose.service import (
    ComposeService,
    deployment_ids,
    newest_of,
    url_of,
)
from apx_dokploy.compose.spec import ComposeSpec
from apx_dokploy.deploy.abc import Registry
from apx_dokploy.deploy.deployments import merged

POLL = 5
IMAGE_POLL = 15
IMAGE_WAIT = 1800
DEPLOY_WAIT = 1800
FINAL = ("done", "error", "cancelled")


def known(name: str) -> dict[str, Any] | None:
    """What an earlier attempt of this deploy left in the journal for target `name`."""
    journal = dispatch.current()

    return journal.known(name) if journal else None


@dataclass
class ComposeFlow:
    name: str
    spec: ComposeSpec
    service: ComposeService
    pruner: ComposeService
    registry: Registry
    get: Callable[[str], int]
    variables: dict[str, str] = field(default_factory=dict)

    def run(self) -> tuple[str | None, bool]:
        """The compose's url, and whether its containers were seen on the release's images; a DeployError says what failed."""
        entry = known(self.name)

        if entry is None:
            entry = self._start()
        else:
            entry = self._resume(entry)

        self._follow(entry)

        compose = self.service.read(entry["compose"])
        verified = self._live(compose, list(entry["images"]))

        if self.spec.options.prune_images:
            self._prune(compose)

        return url_of(compose), verified

    def _keep(self, entry: dict[str, Any]) -> None:
        journal = dispatch.current()

        if journal is not None:
            journal.started(self.name, dict(entry))

    def _images(self, compose: Record) -> dict[str, str]:
        env = str(compose.get("env") or "")

        return pinned(env, self.spec.variables, self.spec.version)

    def _start(self) -> dict[str, Any]:
        compose = self.service.find(self.spec.compose, self.spec.options.project)
        images = sorted(set(self._images(compose).values()))
        self._published(images)

        compose = self.service.read(compose["composeId"])
        entry = {
            "compose": compose["composeId"],
            "tag": self.spec.tag,
            "seen": deployment_ids(compose),
            "images": images,
            "requested": None,
        }
        self._keep(entry)

        return self._request(entry, compose)

    def _resume(self, entry: dict[str, Any]) -> dict[str, Any]:
        """A deployment already asked for is followed; one the lost worker never got to ask for is asked for now."""
        if entry.get("requested"):
            emit(f"dokploy: following the deployment of {entry['tag']} again")

            return entry

        return self._request(entry, self.service.read(entry["compose"]))

    def _request(self, entry: dict[str, Any], compose: Record) -> dict[str, Any]:
        images = self._images(compose)
        wanted = {**self.spec.options.env, **self.variables, **images}
        fields = {"env": merged(str(compose.get("env") or ""), wanted)}

        if self.spec.file_text is not None:
            fields |= self.service.source(
                compose, self.spec.tag, self.spec.options.file, self.spec.file_text
            )

        self.service.update(compose, fields)
        emit(f"dokploy: {self.spec.compose} env {', '.join(sorted(wanted))}")

        self.service.deploy(
            compose,
            self.spec.tag,
            f"action-platform deploy of {self.spec.tag} to {self.spec.stage}",
        )
        emit(f"dokploy: {self.spec.compose} <- {', '.join(entry['images'])}")

        asked = {**entry, "requested": datetime.now(timezone.utc).isoformat()}
        self._keep(asked)

        return asked

    def _published(self, images: list[str]) -> None:
        """Wait for the images of the release: the pipeline that builds them may still run."""
        deadline = time.monotonic() + IMAGE_WAIT
        said = False

        while missing := unpublished(self.spec, self.registry, images):
            if time.monotonic() >= deadline:
                raise DeployError(
                    f"not in the registry after {IMAGE_WAIT}s: {', '.join(missing)}"
                )

            if not said:
                emit(f"dokploy: waiting for {', '.join(missing)}")
                said = True

            dispatch.pause(IMAGE_POLL)

    def _follow(self, entry: dict[str, Any]) -> None:
        """Poll the deployment until it ends, `DEPLOY_WAIT` after it was asked for at most; asked at least once, however long the platform was down."""
        asked = datetime.fromisoformat(entry["requested"]).timestamp()
        said = None

        while True:
            deployment = self._deployment(entry)
            status = str((deployment or {}).get("status") or "queued")

            if status != said:
                emit(f"dokploy: the deployment of {self.spec.compose} is {status}")
                said = status

            if deployment is not None and status in FINAL:
                self._judge(deployment, status)

                return

            if time.time() >= asked + DEPLOY_WAIT:
                raise DeployError(
                    f"the dokploy deployment is still {status} after {DEPLOY_WAIT}s"
                )

            dispatch.pause(POLL)

    def _deployment(self, entry: dict[str, Any]) -> Record | None:
        """The deployment that was asked for; None while Dokploy has not started it or does not answer."""
        try:
            return newest_of(self.service.read(entry["compose"]), entry["seen"])
        except ApiError as e:
            if e.status < 500 and e.status != 429:
                raise

            emit(f"dokploy: {e}")
        except DeployError as e:
            emit(f"dokploy: {e}")

        return None

    def _judge(self, deployment: Record, status: str) -> None:
        if status == "done":
            return

        log = self.service.log(deployment)

        if log:
            emit(log)

        reason = str(deployment.get("errorMessage") or "").strip()

        raise DeployError(
            f"dokploy deployment ended {status}"
            + (f": {reason.splitlines()[0]}" if reason else "")
        )

    def _live(self, compose: Record, images: list[str]) -> bool:
        """Wait until the running containers have the release's images and the health route answers 2xx; whether the containers could be read."""
        base = url_of(compose)
        path = self.spec.options.health
        limit = self.spec.options.health_timeout
        deadline = time.monotonic() + limit

        if path and not base:
            raise DeployError(f"{self.spec.compose} has no domain to ask {path} on")

        while True:
            missing, readable = self._stale(compose, images)
            status = self.get(f"{base}{path}") if path else 200

            if not missing and 200 <= status < 300:
                return readable

            if time.monotonic() >= deadline:
                break

            dispatch.pause(POLL)

        if missing:
            raise DeployError(
                f"no running container has {', '.join(missing)} after {limit}s"
            )

        answer = f"answered {status}" if status else "did not answer"

        raise DeployError(f"{base}{path} {answer} after {limit}s")

    def _stale(self, compose: Record, images: list[str]) -> tuple[list[str], bool]:
        """The images no running container has, and whether the containers could be read."""
        try:
            running = self.service.running(compose)
        except DeployError as e:
            emit(f"dokploy: the containers are unknown: {e}")

            return [], False

        return [image for image in images if image not in running], True

    def _prune(self, compose: Record) -> None:
        try:
            self.pruner.prune(compose)
        except DeployError as e:
            emit(f"dokploy: unused images were not removed: {e}")

            return

        emit("dokploy: unused images removed")
