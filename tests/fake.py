"""A Dokploy instance in memory: the procedures the target uses, the calls it made."""

from __future__ import annotations

from typing import Any
from urllib import parse

import yaml

from apx_dokploy.client.abc import Api
from apx_dokploy.client.client import ApiError


class FakeDokploy:
    def __init__(self, deploy_ends: str = "done") -> None:
        self.projects: list[dict[str, Any]] = []
        self.domains: dict[str, list[dict[str, Any]]] = {}
        self.deployments: dict[str, list[dict[str, Any]]] = {}
        self.resolves: dict[str, str] = {}
        self.calls: list[tuple[str, str, Any]] = []
        self.traefik: dict[str, str] = {}
        self.deploy_ends = deploy_ends
        self.keys = {"good"}
        self.volumes: set[str] = set()
        self.members: list[dict[str, Any]] = []
        self.invitations: list[dict[str, Any]] = []
        self.servers: list[dict[str, Any]] = []
        self.ip = "203.0.113.7"
        self.used_ports: set[int] = set()
        self.keeps_args = True
        self.containers: dict[str, list[str]] = {}

    def send(self, method: str, target: str, body: dict | None, key: str) -> Any:
        procedure = target.split("/api/")[1].split("?")[0]
        query = dict(parse.parse_qsl(target.partition("?")[2]))
        self.calls.append((method, procedure, body or query))

        if key not in self.keys:
            raise ApiError(401, "UNAUTHORIZED")

        answer = getattr(self, procedure.replace(".", "_"))(body or query)

        return dict(answer) if procedure == "postgres.one" else answer

    def settings_getDokployVersion(self, _: dict) -> str:
        return "v0.26.1"

    def project_all(self, _: dict) -> list:
        """What Dokploy's project.all returns: an environment's applications carry applicationId, name and applicationStatus only."""
        keep = ("applicationId", "name", "applicationStatus")

        return [
            {
                **project,
                "environments": [
                    {
                        **env,
                        "applications": [
                            {k: a[k] for k in keep} for a in env["applications"]
                        ],
                        "postgres": [
                            {
                                k: d[k]
                                for k in ("postgresId", "name", "applicationStatus")
                                if k in d
                            }
                            for d in env.get("postgres", [])
                        ],
                    }
                    for env in project["environments"]
                ],
            }
            for project in self.projects
        ]

    def project_create(self, body: dict) -> dict:
        project = {
            "projectId": f"p{len(self.projects) + 1}",
            "name": body["name"],
            "environments": [],
        }
        self.projects.append(project)
        production = {
            "environmentId": f"{project['projectId']}-production",
            "name": "production",
            "isDefault": True,
            "applications": [],
        }
        project["environments"].append(production)

        return project

    def environment_create(self, body: dict) -> dict:
        project = next(p for p in self.projects if p["projectId"] == body["projectId"])
        env = {
            "environmentId": f"{project['projectId']}-{body['name']}",
            "name": body["name"],
            "applications": [],
        }
        project["environments"].append(env)

        return env

    def application_create(self, body: dict) -> dict:
        env = self._env(body["environmentId"])
        app = {
            "applicationId": f"a{body['appName']}",
            "name": body["name"],
            "appName": f"{body['appName']}-x1y2z3",
            "applicationStatus": "idle",
            "dockerImage": None,
        }
        env["applications"].append(app)

        return app

    def application_one(self, query: dict) -> dict:
        return self._app(query["applicationId"])

    def application_saveDockerProvider(self, body: dict) -> dict:
        app = self._app(body["applicationId"])
        app["dockerImage"] = body["dockerImage"]

        return app

    def application_saveGitProvider(self, body: dict) -> dict:
        app = self._app(body["applicationId"])
        app["sourceType"] = "git"
        app["customGitUrl"] = body["customGitUrl"]
        app["customGitBranch"] = body["customGitBranch"]
        app["customGitSSHKeyId"] = body["customGitSSHKeyId"]
        app["watchPaths"] = body["watchPaths"]

        return app

    def application_saveBuildType(self, body: dict) -> dict:
        app = self._app(body["applicationId"])
        app["buildType"] = body["buildType"]
        app["dockerfile"] = body["dockerfile"]
        app["dockerContextPath"] = body["dockerContextPath"]

        return app

    def application_saveEnvironment(self, body: dict) -> bool:
        self._app(body["applicationId"])["env"] = body["env"]

        return True

    def application_readTraefikConfig(self, query: dict) -> str | None:
        app = self._app(query["applicationId"])

        return self.traefik.get(app["appName"])

    def application_updateTraefikConfig(self, body: dict) -> bool:
        app = self._app(body["applicationId"])
        self.traefik[app["appName"]] = body["traefikConfig"]

        return True

    def _route(self, domain: dict) -> None:
        """Dokploy writes the service of a domain again each time it creates or updates it."""
        name = self._app(domain["applicationId"])["appName"]
        config = yaml.safe_load(self.traefik.get(name) or "") or {"http": {}}
        services = config["http"].setdefault("services", {})
        number = domain["domainId"].rpartition("-")[2]
        services[f"{name}-service-{number}"] = {
            "loadBalancer": {
                "servers": [{"url": f"http://{name}:{domain['port']}"}],
                "passHostHeader": True,
            }
        }
        self.traefik[name] = yaml.safe_dump(config)

    def application_deploy(self, body: dict) -> dict:
        app = self._app(body["applicationId"])
        app["applicationStatus"] = self.deploy_ends
        self.deployments.setdefault(app["applicationId"], []).insert(
            0,
            {
                "deploymentId": f"d{len(self.deployments.get(app['applicationId'], [])) + 1}",
                "title": body.get("title"),
                "status": self.deploy_ends,
                "createdAt": "now",
                "errorMessage": "container exited with code 1"
                if self.deploy_ends == "error"
                else None,
            },
        )

        return {}

    def application_delete(self, body: dict) -> dict:
        for p in self.projects:
            for e in p["environments"]:
                e["applications"] = [
                    a
                    for a in e["applications"]
                    if a["applicationId"] != body["applicationId"]
                ]

        return {}

    def postgres_create(self, body: dict) -> dict:
        held = self._env(body["environmentId"]).setdefault("postgres", [])
        app_name = f"{body['appName']}-x1y2z3"
        database = {
            "serverId": None,
            **body,
            "postgresId": f"db{len(self.volumes) + 1}",
            "appName": app_name,
            "applicationStatus": "idle",
            "mounts": [{"type": "volume", "volumeName": f"{app_name}-data"}],
        }
        held.append(database)
        self.volumes.add(f"{app_name}-data")

        return database

    def postgres_one(self, query: dict) -> dict:
        return self._postgres(query["postgresId"])

    def postgres_deploy(self, body: dict) -> dict:
        database = self._postgres(body["postgresId"])
        database["applicationStatus"] = self.deploy_ends

        if self.deploy_ends == "done":
            self.containers[database["appName"]] = database.get("args") or []

        return database

    def postgres_update(self, body: dict) -> bool:
        """An older Dokploy drops the fields it does not know without a word."""
        kept = {k: v for k, v in body.items() if self.keeps_args or k != "args"}
        self._postgres(body["postgresId"]).update(kept)

        return True

    def postgres_saveExternalPort(self, body: dict) -> dict:
        port = body["externalPort"]

        if port in self.used_ports:
            raise ApiError(
                409, f"Port {port} is already in use by a host-level service"
            )

        self._postgres(body["postgresId"])["externalPort"] = port

        return self.postgres_deploy(body)

    def docker_getContainersByAppNameMatch(self, query: dict) -> list:
        """Dokploy matches the beginning of the name, so a longer one is found too."""
        return [
            {"containerId": name, "name": f"{name}.1.x9", "state": "running"}
            for name in self.containers
            if name.startswith(query["appName"])
        ]

    def docker_getConfig(self, query: dict) -> dict:
        return {"Config": {"Cmd": self.containers[query["containerId"]]}}

    def postgres_stop(self, body: dict) -> dict:
        database = self._postgres(body["postgresId"])
        self.containers.pop(database["appName"], None)
        database["applicationStatus"] = "idle"

        return database

    def postgres_remove(self, body: dict) -> dict:
        database = self._postgres(body["postgresId"])

        for p in self.projects:
            for e in p["environments"]:
                if database in e.get("postgres", []):
                    e["postgres"].remove(database)

        return database

    def dockerVolume_removeVolume(self, body: dict) -> None:
        if body["volumeName"] not in self.volumes:
            raise ApiError(500, f"Error: No such volume: {body['volumeName']}")

        self.volumes.remove(body["volumeName"])

    def environment_remove(self, body: dict) -> dict:
        for p in self.projects:
            p["environments"] = [
                e
                for e in p["environments"]
                if e["environmentId"] != body["environmentId"]
            ]

        return {}

    def project_remove(self, body: dict) -> dict:
        self.projects = [
            p for p in self.projects if p["projectId"] != body["projectId"]
        ]

        return {}

    def deployment_all(self, query: dict) -> list:
        return self.deployments.get(query["applicationId"], [])

    def deployment_readLogs(self, query: dict) -> str:
        return "panic: listen tcp :8000: bind: address already in use"

    def domain_byApplicationId(self, query: dict) -> list:
        return self.domains.get(query["applicationId"], [])

    def domain_generateDomain(self, body: dict) -> str:
        return f"{body['appName']}-1a2b3c-203-0-113-7.traefik.me"

    def domain_create(self, body: dict) -> dict:
        held = self.domains.setdefault(body["applicationId"], [])
        domain = {**body, "domainId": f"{body['applicationId']}-{len(held) + 1}"}
        held.append(domain)
        self._route(domain)

        return domain

    def domain_update(self, body: dict) -> dict:
        domain = next(
            d
            for held in self.domains.values()
            for d in held
            if d["domainId"] == body["domainId"]
        )
        domain.update(body)
        self._route(domain)

        return domain

    def domain_validateDomain(self, body: dict) -> dict:
        found = self.resolves.get(body["domain"])

        if found is None:
            return {"isValid": False, "error": "queryA ENOTFOUND"}

        if found != body["serverIp"]:
            return {
                "isValid": True,
                "ipMismatch": True,
                "error": f"Domain resolves to {found}",
            }

        return {"isValid": True, "resolvedIp": found}

    def settings_getIp(self, _: dict) -> str:
        return self.ip

    def server_all(self, _: dict) -> list:
        return self.servers

    def _env(self, environment_id: str) -> dict:
        for p in self.projects:
            for e in p["environments"]:
                if e["environmentId"] == environment_id:
                    return e

        raise ApiError(404, "environment not found")

    def _postgres(self, postgres_id: str) -> dict:
        for p in self.projects:
            for e in p["environments"]:
                for d in e.get("postgres", []):
                    if d["postgresId"] == postgres_id:
                        return d

        raise ApiError(404, "Postgres not found")

    def _app(self, application_id: str) -> dict:
        for p in self.projects:
            for e in p["environments"]:
                for a in e["applications"]:
                    if a["applicationId"] == application_id:
                        return a

        raise ApiError(404, "application not found")

    def member(
        self, email: str, role: str, projects: list[str] | None = None
    ) -> dict[str, Any]:
        n = len(self.members) + 1
        row = {
            "id": f"m{n}",
            "userId": f"u{n}",
            "role": role,
            "user": {"id": f"u{n}", "email": email},
            "accessedProjects": list(projects or []),
            "accessedEnvironments": [],
            "accessedServices": [],
            "accessedGitProviders": [],
            "accessedServers": [],
            "canCreateProjects": False,
            "canAccessToDocker": False,
        }
        self.members.append(row)

        return row

    def writes(self) -> list[tuple[str, str, Any]]:
        return [c for c in self.calls if c[0] != "GET"]

    def user_all(self, _: dict) -> list:
        return self.members

    def organization_allInvitations(self, _: dict) -> list:
        return self.invitations

    def organization_inviteMember(self, body: dict) -> dict:
        self.invitations.append(
            {
                "id": f"i{len(self.invitations) + 1}",
                "email": body["email"],
                "role": body["role"],
                "status": "pending",
            }
        )

        return {}

    def organization_removeInvitation(self, body: dict) -> dict:
        self.invitations = [
            i for i in self.invitations if i["id"] != body["invitationId"]
        ]

        return {}

    def organization_updateMemberRole(self, body: dict) -> dict:
        next(m for m in self.members if m["id"] == body["memberId"])["role"] = body[
            "role"
        ]

        return {}

    def user_remove(self, body: dict) -> bool:
        self.members = [m for m in self.members if m["userId"] != body["userId"]]

        return True

    def user_assignPermissions(self, body: dict) -> None:
        member = next(m for m in self.members if m["userId"] == body["id"])
        member.update({k: v for k, v in body.items() if k != "id"})


class FakeApi(Api):
    def __init__(self, fake: FakeDokploy, key: str = "good") -> None:
        self.fake = fake
        self.key = key

    def get(self, procedure: str, **query: Any) -> Any:
        target = f"https://dokploy.test/api/{procedure}"

        if query:
            target += "?" + parse.urlencode(query)

        return self.fake.send("GET", target, None, self.key)

    def post(self, procedure: str, body: dict[str, Any] | None = None) -> Any:
        return self.fake.send(
            "POST", f"https://dokploy.test/api/{procedure}", body or {}, self.key
        )
