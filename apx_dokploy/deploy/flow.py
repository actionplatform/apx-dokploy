"""The deploy sequence: provision, point at the version, wait, check health, report."""

from __future__ import annotations

from action_platform.core.context import DeployResult
from action_platform.core.exception import DeployError
from action_platform.runtime import dispatch
from action_platform.runtime.logging import emit, logger

from apx_dokploy.client.abc import Record
from apx_dokploy.deploy.abc import Health
from apx_dokploy.deploy.parts import Parts
from apx_dokploy.deploy.spec import Spec
from apx_dokploy.deploy.status import is_deployed


def warn_duplicates(parts: Parts, spec: Spec, app: Record) -> None:
    """Say which other applications of the scope were left alone."""
    for extra in parts.provisioner.duplicates(spec):
        emit(
            f"dokploy: {parts.provisioner.locate(spec)}/{spec.application} also holds application {extra['applicationId']}; "
            f"deploying {app['applicationId']}, delete the other in Dokploy"
        )


def begin(parts: Parts, spec: Spec, app: Record, name: str) -> None:
    """Ask for the deployment, unless an earlier attempt of this job already did: that one is followed."""
    journal = dispatch.current()
    entry = {"application": app["applicationId"], "version": spec.version}

    if journal is not None and journal.known(name) == entry:
        emit(f"dokploy: following the deployment of {spec.version} again")

        return

    parts.deployments.start(app, spec)

    if journal is not None:
        journal.started(name, entry)


def settle(
    parts: Parts, health: Health, spec: Spec, app: Record, name: str
) -> tuple[bool, str, str | None, str | None]:
    """Run the deployment and judge it: ok, final status, reason, url."""
    parts.domains.ensure(app, spec)
    begin(parts, spec, app, name)

    status = parts.deployments.wait(app)
    ok = status == "done"
    journal = dispatch.current()

    if not ok and journal is not None:
        journal.started(name, {})

    reason = None if ok else parts.deployments.failure(app)
    url = parts.domains.url_of(app, spec.borrowed)

    if ok:
        try:
            parts.proxy.apply(app, spec)
        except DeployError as e:
            ok, status, reason = False, "without its proxy options", str(e)

    if ok and url and spec.health:
        unhealthy = health.answers(url.rstrip("/") + spec.health, alive=spec.alive)

        if unhealthy:
            ok, status, reason = False, "unhealthy", unhealthy

    return ok, status, reason, url


def failure_of(status: str, reason: str | None) -> str:
    """The error a failed deployment reports."""
    return f"dokploy deployment ended {status}" + (
        f": {reason.splitlines()[0]}" if reason else ""
    )


def ship(parts: Parts, health: Health, spec: Spec, name: str) -> DeployResult:
    """Deploy `spec` through `parts`."""
    app = parts.provisioner.ensure(spec)

    warn_duplicates(parts, spec, app)

    ok, status, reason, url = settle(parts, health, spec, app, name)

    if reason:
        emit(f"dokploy: {reason}")
    logger.info(
        "dokploy: %s %s to %s",
        spec.version,
        "deployed" if ok else "failed",
        spec.stage,
    )

    result = DeployResult(
        ok=ok,
        target=name,
        version=spec.version,
        url=url,
        error=None if ok else failure_of(status, reason),
    )

    return bound(parts, spec, app, result) if ok else result


def bound(parts: Parts, spec: Spec, app: Record, result: DeployResult) -> DeployResult:
    """`result` with the bindings of the hostnames the platform handed, each on a route with the scope's proxy options."""
    bindings = parts.domains.bind(app, spec)

    if not bindings:
        return result

    result.domains = bindings

    try:
        parts.proxy.apply(app, spec)
    except DeployError as e:
        result.ok, result.error = False, str(e)

    return result


def rebind(parts: Parts, spec: Spec, name: str) -> DeployResult | None:
    """Answer the bindings of the version that already runs, without deploying it again; None when the application has to be deployed."""
    app = parts.provisioner.find(spec)

    if app is None or not is_deployed(app, spec.version):
        return None

    url = parts.domains.url_of(app, spec.borrowed)

    if url is None:
        return None

    result = DeployResult(ok=True, target=name, version=spec.version, url=url)

    return bound(parts, spec, app, result)
