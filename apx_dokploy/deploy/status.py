"""What a Dokploy application says about the version it runs."""

from __future__ import annotations

from action_platform.core.context import Diagnosis

from apx_dokploy.client.abc import Record
from apx_dokploy.deploy.spec import Location


def version_of(app: Record) -> str | None:
    """The version the application is pointed at."""
    if app.get("sourceType") == "git":
        return str(app.get("customGitBranch") or "").lstrip("v") or None

    image = str(app.get("dockerImage") or "")

    return image.rsplit(":", 1)[1] if ":" in image else None


def is_deployed(app: Record, version: str) -> bool:
    """Whether `version` is what the application runs, and it finished deploying."""
    if app.get("sourceType") == "git":
        deployed = str(app.get("customGitBranch") or "").lstrip("v") == version
    else:
        deployed = str(app.get("dockerImage") or "").endswith(f":{version}")

    return deployed and app.get("applicationStatus") == "done"


def diagnosis_of(name: str, app: Record, where: Location, url: str | None) -> Diagnosis:
    """The diagnosis of an application that exists."""
    status = str(app.get("applicationStatus") or "unknown")
    image = str(app.get("dockerImage") or "")
    ref = str(app.get("customGitBranch") or "")

    return Diagnosis(
        ok=status == "done",
        target=name,
        status=status,
        version=version_of(app),
        url=url,
        details={
            "application": app["appName"],
            "image": image or ref,
            "project": where.project,
            "environment": where.environment,
        },
    )
