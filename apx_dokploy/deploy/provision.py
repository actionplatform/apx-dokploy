"""One Dokploy project per platform project, one environment per scope, one application per app — found where it already lives, or created when missing."""

from __future__ import annotations

import re

from action_platform.runtime.logging import emit

from apx_dokploy.client.abc import Api, Record
from apx_dokploy.deploy.abc import Provisioner
from apx_dokploy.deploy.spec import Location, Spec


class DokployProvisioner(Provisioner):
    def __init__(self, api: Api) -> None:
        self.api = api

    def find(self, spec: Spec) -> Record | None:
        matches = self._matches(spec)

        return self._full(matches[0]) if matches else None

    def duplicates(self, spec: Spec) -> list[Record]:
        return self._matches(spec)[1:]

    def locate(self, spec: Spec) -> Location:
        """The first place of `spec.locations` that holds the application, else where it is created."""
        for place in spec.locations:
            if self._applications(self._environment(self._project(place), place), spec):
                return place

        return spec.location

    def ensure(self, spec: Spec) -> Record:
        found = self._matches(spec)

        if found:
            return self._full(found[0])

        environment = self._place(spec.location, spec)

        app = self.api.post(
            "application.create",
            {
                "name": spec.application,
                "appName": spec.app_name,
                "environmentId": environment["environmentId"],
                "description": "Managed by Action Platform",
            },
        )
        emit(f"dokploy: created application {spec.app_name}")

        return app

    def environments(self, spec: Spec) -> list[Record]:
        found = [self._environment(self._project(p), p) for p in spec.locations]

        return [environment for environment in found if environment is not None]

    def ensure_environment(self, spec: Spec) -> Record:
        return self._place(self.locate(spec), spec)

    def _place(self, place: Location, spec: Spec) -> Record:
        return self._ensure_environment(self._ensure_project(place), place, spec)

    def _ensure_project(self, place: Location) -> Record:
        project = self._project(place)

        if project is not None:
            return project

        created = self.api.post(
            "project.create",
            {"name": place.project, "description": "Managed by Action Platform"},
        )
        emit(f"dokploy: created project {place.project}")

        return self._project(place) or created

    def _ensure_environment(
        self, project: Record, place: Location, spec: Spec
    ) -> Record:
        environment = self._environment(project, place)

        if environment is not None:
            return environment

        created = self.api.post(
            "environment.create",
            {
                "name": place.environment,
                "projectId": project["projectId"],
                "description": f"Scope {spec.stage}",
            },
        )
        emit(f"dokploy: created environment {place.environment}")

        return created

    def remove(self, spec: Spec) -> list[str]:
        """Every application of the scope; its environment once nothing else runs there (Dokploy's default one stays); the project once none of its environments holds a service."""
        gone = []
        place = self.locate(spec)

        for app in self._matches(spec):
            self.api.post("application.delete", {"applicationId": app["applicationId"]})
            gone.append(f"application {app['applicationId']}")

        project = self._project(place)
        environment = self._environment(project, place)

        if environment and not environment.get("isDefault") and _empty(environment):
            self.api.post(
                "environment.remove", {"environmentId": environment["environmentId"]}
            )
            gone.append(f"environment {place.environment}")
            project = self._project(place)

        if project and all(_empty(e) for e in project.get("environments") or []):
            self.api.post("project.remove", {"projectId": project["projectId"]})
            gone.append(f"project {place.project}")

        return gone

    def _project(self, place: Location) -> Record | None:
        for project in self.api.get("project.all") or []:
            if project.get("name") == place.project:
                return project

        return None

    @staticmethod
    def _environment(project: Record | None, place: Location) -> Record | None:
        for environment in (project or {}).get("environments") or []:
            if environment.get("name") == place.environment:
                return environment

        return None

    def _matches(self, spec: Spec) -> list[Record]:
        place = self.locate(spec)

        return self._applications(self._environment(self._project(place), place), spec)

    @staticmethod
    def _applications(environment: Record | None, spec: Spec) -> list[Record]:
        """The environment is the scope, so the application is the one named after it. `project.all` lists applications with `applicationId`, `name` and `applicationStatus` only; `appName` — which Dokploy suffixes (`shop-prod` becomes `shop-prod-x1y2z3`) — is matched when a response carries it."""
        if environment is None:
            return []

        app_name = re.compile(rf"{re.escape(spec.app_name)}(-[a-z0-9]{{6}})?")

        return [
            app
            for app in environment.get("applications") or []
            if app.get("name") == spec.application
            or app_name.fullmatch(str(app.get("appName") or ""))
        ]

    def _full(self, found: Record) -> Record:
        return self.api.get("application.one", applicationId=found["applicationId"])


SERVICES = (
    "applications",
    "compose",
    "libsql",
    "mariadb",
    "mongo",
    "mysql",
    "postgres",
    "redis",
)


def _empty(environment: Record) -> bool:
    return not any(environment.get(kind) for kind in SERVICES)
