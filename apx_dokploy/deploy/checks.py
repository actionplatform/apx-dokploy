"""Readiness: what a deploy needs, checked without changing anything — settings, the published image, the API key, the application's state."""

from __future__ import annotations

from action_platform.core.context import Check
from action_platform.core.exception import DeployError

from apx_dokploy.client.abc import Api, Record
from apx_dokploy.client.client import ApiError
from apx_dokploy.deploy.abc import Provisioner, Readiness, Registry
from apx_dokploy.deploy.registry import RegistryDenied
from apx_dokploy.deploy.spec import Spec

PULL_FIX = (
    "set the plugin's registry_username and registry_password options "
    "(plugins_options_update; a token with read:packages for ghcr.io) so Dokploy "
    "can pull the image, or make the package public in its registry settings"
)


class SettingsCheck(Readiness):
    id = "dokploy.settings"

    def run(self, spec: Spec) -> Check:
        missing = []

        if not spec.url:
            missing.append("url ([deploy] url, the plugin's url option or DOKPLOY_URL)")

        if not spec.api_key:
            missing.append("api key (the plugin's api_key option or DOKPLOY_API_KEY)")

        if not spec.image and not spec.source:
            missing.append(
                "image ([deploy] image or [source_host] repo) or a [deploy.source]"
            )

        if not missing:
            return Check(self.id, True, "url, api key and image or source are set")

        return Check(
            self.id,
            False,
            "missing " + ", ".join(missing),
            fix="set the plugin options on the platform, or DOKPLOY_URL and DOKPLOY_API_KEY on a machine",
        )


class ImageCheck(Readiness):
    id = "image.published"

    def __init__(self, registry: Registry) -> None:
        self.registry = registry

    def run(self, spec: Spec) -> Check:
        if bool(spec.registry_username) != bool(spec.registry_password):
            return Check(
                self.id,
                False,
                "registry_username and registry_password go together: only one is set",
                fix=PULL_FIX,
            )

        try:
            found = self.registry.exists(
                spec.image or "",
                spec.version,
                spec.registry_username,
                spec.registry_password,
            )
        except RegistryDenied as e:
            why = (
                str(e)
                if spec.registry_username
                else "the image is private or was never published, and no registry credentials are set"
            )

            return Check(
                self.id,
                False,
                f"the host cannot pull {spec.reference}: {why}",
                fix=PULL_FIX,
            )
        except DeployError as e:
            return Check(
                self.id,
                False,
                str(e),
                severity="warning",
                fix="check the registry and its credentials",
            )

        if found and spec.registry_username:
            return Check(
                self.id,
                True,
                f"{spec.reference} is in the registry and the host pulls it as {spec.registry_username}",
            )

        if found:
            return Check(self.id, True, f"{spec.reference} is in the registry")

        return Check(
            self.id,
            False,
            f"{spec.reference} is not in the registry yet",
            fix="let the image workflow finish on the release tag, then ask for readiness again",
        )


class ApiCheck(Readiness):
    id = "dokploy.credentials"

    def __init__(self, api: Api) -> None:
        self.api = api

    def run(self, spec: Spec) -> Check:
        try:
            self.api.get("project.all")
        except ApiError as e:
            fix = (
                "generate a key without a rate limit under Settings > API Keys in Dokploy and set the plugin's api_key option"
                if e.status in (401, 403)
                else None
            )

            return Check(self.id, False, str(e), fix=fix)
        except DeployError as e:
            return Check(
                self.id,
                False,
                str(e),
                fix="check [deploy] url and that the instance is reachable from the worker",
            )

        return Check(self.id, True, f"{spec.url} accepts the key")


class ApplicationCheck(Readiness):
    id = "dokploy.application"

    def __init__(self, provisioner: Provisioner) -> None:
        self.provisioner = provisioner

    def run(self, spec: Spec) -> Check:
        app = self.provisioner.find(spec)
        label = f"{self.provisioner.locate(spec)}/{spec.application}"

        if app is None:
            return Check(
                self.id,
                True,
                f"{label} does not exist yet; the deploy creates it",
                severity="warning",
            )

        status = app.get("applicationStatus")
        extra = self.provisioner.duplicates(spec)

        if extra:
            return self._duplicated(app, extra, label)

        if status == "running":
            return Check(
                self.id,
                False,
                f"{label} is mid-deployment",
                fix="wait for the running deployment to finish",
            )

        return Check(self.id, True, f"{label} is {status}")

    def _duplicated(self, app: Record, extra: list[Record], label: str) -> Check:
        ids = ", ".join(a["applicationId"] for a in extra)

        return Check(
            self.id,
            True,
            f"{label} has {len(extra) + 1} applications; the deploy uses {app['applicationId']}",
            severity="warning",
            fix=f"delete the others in Dokploy: {ids}",
        )
