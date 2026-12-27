import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.runtime import dispatch

from apx_dokploy.client.client import ApiError, Dokploy
from apx_dokploy.compose import flow
from apx_dokploy.compose.target import DokployComposeTarget
from apx_dokploy.deploy import health, registry

FILE = "deploy/docker-compose.yml"
COMPOSE = "services:\n  api:\n    image: x\n  web:\n    image: x\nvolumes:\n  data:\n"
SETTINGS = "\n".join(
    [
        "SECRET=kept",
        "SHOP_API=acme/shop-api:1.0.0",
        "SHOP_WORKER=ghcr.io:443/acme/shop-worker:1.0.0@sha256:abc",
        "SHOP_WEB=acme/shop-web:2.0.0",
    ]
)
OPTIONS = {
    "compose": "shop",
    "images": {"SHOP_API": "api", "SHOP_WORKER": "api", "SHOP_WEB": "web"},
    "env": {"COMPOSE_PROFILES": "sandbox"},
    "file": FILE,
    "file_component": "api",
    "health": "/health",
}


class Journal:
    def __init__(self):
        self.runs = {}
        self.stopping = False

    def known(self, target):
        return self.runs.get(target)

    def started(self, target, run):
        self.runs[target] = run

    def wait(self, seconds):
        return self.stopping


class Instance:
    """One raw compose service; a deploy ends with `statuses`, one per read."""

    def __init__(self):
        self.compose = {
            "composeId": "c1",
            "name": "shop",
            "appName": "shop-x1",
            "sourceType": "raw",
            "composeFile": COMPOSE,
            "composePath": "./docker-compose.yml",
            "composeStatus": "done",
            "env": SETTINGS,
            "deployments": [
                {"deploymentId": "d0", "status": "done", "createdAt": "2026-01-01"}
            ],
            "domains": [{"host": "shop.test", "https": True, "serviceName": "web"}],
        }
        self.projects = [
            {
                "name": "acme",
                "environments": [{"name": "prod", "compose": [self.row()]}],
            }
        ]
        self.statuses = ["running", "done"]
        self.error = None
        self.moves = True
        self.calls = []
        self.updates = []

    @staticmethod
    def row():
        return {"composeId": "c1", "name": "shop", "composeStatus": "done"}

    def send(self, api, method, target, body):
        procedure = target.split("/api/")[1].split("?")[0]
        self.calls.append(procedure)

        return getattr(self, procedure.replace(".", "_"))(body or {}, target)

    def count(self, procedure):
        return self.calls.count(procedure)

    def project_all(self, _, __):
        return self.projects

    def compose_one(self, _, __):
        for deployment in self.compose["deployments"]:
            if deployment["deploymentId"] != "d0" and deployment["status"] != "done":
                deployment["status"] = (
                    self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
                )
                deployment["errorMessage"] = self.error

        return {
            **self.compose,
            "deployments": [dict(d) for d in self.compose["deployments"]],
        }

    def compose_update(self, body, _):
        self.updates.append(body)
        self.compose.update(body)

        return {}

    def compose_deploy(self, body, _):
        n = len(self.compose["deployments"])
        self.compose["deployments"].insert(
            0,
            {
                "deploymentId": f"d{n}",
                "status": "queued",
                "createdAt": f"2026-01-0{n + 1}",
                "title": body["title"],
            },
        )

        return {}

    def compose_loadServices(self, _, __):
        return ["api", "web"]

    def docker_getContainersByAppNameMatch(self, _, __):
        return [
            {"containerId": name, "state": "running"}
            for name in ("SHOP_API", "SHOP_WORKER", "SHOP_WEB")
        ]

    def docker_getConfig(self, _, target):
        source = self.compose["env"] if self.moves else SETTINGS
        name = target.split("containerId=")[1]

        return {
            "Config": {
                "Image": next(
                    line.split("=", 1)[1]
                    for line in source.splitlines()
                    if line.startswith(f"{name}=")
                )
            }
        }

    def deployment_readLogs(self, _, __):
        return "migration 7 failed"

    def settings_cleanUnusedImages(self, _, __):
        return {}


class ComposeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "deploy").mkdir()
        (self.root / "platform.toml").write_text('[project]\nname = "shop"\n')
        self.file = self.root / FILE
        self.file.write_text(COMPOSE)
        self.instance = Instance()
        self.journal = Journal()
        self.published = {"1.1.0", "2.1.0"}

        for obj, name, value in (
            (Dokploy, "_send", lambda api, *a: self.instance.send(api, *a)),
            (registry, "image_exists", lambda image, tag, *a: tag in self.published),
            (health, "get", lambda url: 200),
            (os, "environ", {"AP_HOME": str(self.root / "home")}),
        ):
            patcher = mock.patch.object(obj, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def ctx(self, tag="api/v1.1.0", **extra):
        settings = {
            "AP_DOKPLOY_URL": "https://dokploy.test",
            "AP_DOKPLOY_API_KEY": "good",
        }

        return Context(
            repo_root=self.root,
            stage="production",
            next_version=tag.split("/v")[-1],
            tag=tag,
            env=settings,
            **extra,
        )

    def with_credential(self):
        ctx = self.ctx()
        ctx.env = {
            **ctx.env,
            "AP_DOKPLOY_REGISTRY_USERNAME": "bot",
            "AP_DOKPLOY_REGISTRY_PASSWORD": "token",
        }

        return ctx

    @staticmethod
    def private(image, tag, username=None, password=None):
        if not username:
            raise registry.RegistryDenied("registry answered 401")

        return True

    def target(self, **changes):
        return DokployComposeTarget(**{**OPTIONS, **changes})

    def deploy(self, target=None, ctx=None):
        with dispatch.journal(self.journal):
            return (target or self.target()).deploy(ctx or self.ctx())

    def variables(self):
        return dict(
            line.split("=", 1) for line in self.instance.compose["env"].splitlines()
        )


class DeployTest(ComposeCase):
    def test_a_release_moves_the_images_of_its_component_only(self):
        result = self.deploy()

        self.assertTrue(result.ok, result.error)
        self.assertTrue(result.verified)
        self.assertEqual(result.url, "https://shop.test")
        self.assertEqual(
            self.variables(),
            {
                "SECRET": "kept",
                "SHOP_API": "acme/shop-api:1.1.0",
                "SHOP_WORKER": "ghcr.io:443/acme/shop-worker:1.1.0",
                "SHOP_WEB": "acme/shop-web:2.0.0",
                "COMPOSE_PROFILES": "sandbox",
            },
        )

    def test_the_file_comes_from_a_release_of_its_component(self):
        self.file.write_text(COMPOSE + "# next\n")

        self.deploy()

        self.assertEqual(self.instance.updates[0]["composeFile"], COMPOSE + "# next\n")
        self.assertFalse(self.instance.updates[0]["autoDeploy"])

    def test_another_component_leaves_the_file(self):
        result = self.deploy(ctx=self.ctx("web/v2.1.0"))

        self.assertTrue(result.ok, result.error)
        self.assertNotIn("composeFile", self.instance.updates[0])
        self.assertEqual(self.variables()["SHOP_WEB"], "acme/shop-web:2.1.0")
        self.assertEqual(self.variables()["SHOP_API"], "acme/shop-api:1.0.0")

    def test_a_cloned_compose_is_pointed_at_the_tag(self):
        self.instance.compose.update(sourceType="git", composePath=f"./{FILE}")

        result = self.deploy()

        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.instance.updates[0]["customGitBranch"], "api/v1.1.0")
        self.assertNotIn("composeFile", self.instance.updates[0])

    def test_the_workload_environment_is_written_with_the_images(self):
        target = self.target()
        target.environment(self.ctx(), {"TOKEN": "t"})

        self.deploy(target)

        self.assertEqual(self.variables()["TOKEN"], "t")

    def test_the_images_are_waited_for(self):
        self.published = set()
        self.journal.wait = lambda seconds: self.published.add("1.1.0")

        result = self.deploy()

        self.assertTrue(result.ok, result.error)

    def test_a_public_image_is_asked_without_the_saved_credential(self):
        asked = []

        with mock.patch.object(
            registry, "image_exists", lambda *a: asked.append(a) or True
        ):
            result = self.deploy(ctx=self.with_credential())

        self.assertTrue(result.ok, result.error)
        self.assertEqual({a[2:] for a in asked}, {(None, None)})

    def test_the_saved_credential_goes_to_a_registry_that_asks_for_one(self):
        with mock.patch.object(registry, "image_exists", self.private):
            result = self.deploy(ctx=self.with_credential())

        self.assertTrue(result.ok, result.error)

    def test_a_registry_that_refuses_blocks_before_the_deploy(self):
        with mock.patch.object(registry, "image_exists", self.private):
            checks = {c.id: c for c in self.target().readiness(self.ctx())}

        self.assertTrue(checks["image.published"].blocking)

    def test_images_that_never_come_leave_the_compose_alone(self):
        self.published = set()

        with mock.patch.object(flow, "IMAGE_WAIT", 0):
            result = self.deploy()

        self.assertIn("not in the registry", result.error)
        self.assertEqual(self.instance.updates, [])

    def test_a_failed_deployment_says_why_and_is_not_undone(self):
        self.instance.statuses = ["error"]
        self.instance.error = "exit 1\ndetails"

        result = self.deploy()

        self.assertFalse(result.ok)
        self.assertEqual(result.error, "dokploy deployment ended error: exit 1")
        self.assertEqual(self.instance.count("compose.deploy"), 1)
        self.assertEqual(self.variables()["SHOP_API"], "acme/shop-api:1.1.0")

    def test_an_unhealthy_compose_fails(self):
        with (
            mock.patch.object(health, "get", lambda url: 502),
            mock.patch("time.monotonic", side_effect=range(0, 100000, 400)),
        ):
            result = self.deploy()

        self.assertEqual(
            result.error, "https://shop.test/health answered 502 after 300s"
        )

    def test_containers_left_on_the_earlier_release_fail(self):
        self.instance.moves = False

        with mock.patch("time.monotonic", side_effect=range(0, 100000, 400)):
            result = self.deploy()

        self.assertIn("no running container has acme/shop-api:1.1.0", result.error)

    def test_containers_that_cannot_be_read_leave_it_unverified(self):
        def refused(*_):
            raise ApiError(404, "no procedure")

        self.instance.docker_getContainersByAppNameMatch = refused

        result = self.deploy()

        self.assertTrue(result.ok, result.error)
        self.assertIsNone(result.verified)

    def test_unused_images_go_when_asked(self):
        self.deploy(self.target(prune_images=True))

        self.assertEqual(self.instance.count("settings.cleanUnusedImages"), 1)

    def test_binding_a_domain_does_not_deploy(self):
        result = self.deploy(ctx=self.ctx(hostnames=("a.test",), bind_only=True))

        self.assertTrue(result.ok)
        self.assertEqual(result.domains[0]["state"], "failed")
        self.assertEqual(self.instance.calls, [])


class ResumeTest(ComposeCase):
    def suspend(self):
        self.instance.statuses = ["running"]
        self.journal.stopping = True

        with self.assertRaises(dispatch.Suspended):
            self.deploy()

        self.journal.stopping = False
        self.instance.compose["composeStatus"] = "running"

    def test_the_next_worker_follows_the_same_deployment(self):
        self.suspend()
        self.instance.statuses = ["done"]
        target = self.target()

        with dispatch.journal(self.journal):
            target.preflight(self.ctx())
            self.assertTrue(target.resumes())

        result = self.deploy(target)

        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.instance.count("compose.deploy"), 1)
        self.assertEqual(self.instance.count("compose.update"), 1)

    def test_the_next_worker_reports_the_failure(self):
        self.suspend()
        self.instance.statuses = ["error"]

        self.assertEqual(self.deploy().error, "dokploy deployment ended error")
        self.assertEqual(self.instance.count("compose.deploy"), 1)

    def test_a_worker_lost_before_it_asked_leaves_the_deploy_to_the_next(self):
        self.suspend()
        self.instance.compose["deployments"].pop(0)
        self.journal.runs["dokploy/compose"]["requested"] = None
        self.instance.statuses = ["done"]
        target = self.target()

        with dispatch.journal(self.journal):
            self.assertFalse(target.resumes())

        result = self.deploy(target)

        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.instance.count("compose.deploy"), 2)

    def test_an_instance_that_does_not_answer_is_asked_again(self):
        self.suspend()
        self.instance.statuses = ["done"]
        read = self.instance.compose_one
        answers = [ApiError(502, "bad gateway")]

        def flaky(*args):
            if answers:
                raise answers.pop()

            return read(*args)

        self.instance.compose_one = flaky

        self.assertTrue(self.deploy().ok)

    def test_a_deployment_that_never_ends_fails(self):
        self.suspend()

        with mock.patch.object(flow, "DEPLOY_WAIT", 0):
            result = self.deploy()

        self.assertIn("still running", result.error)


class ReadinessTest(ComposeCase):
    def checks(self, target=None, ctx=None):
        found = (target or self.target()).readiness(ctx or self.ctx())

        return {c.id: c for c in found}

    def test_a_ready_release(self):
        checks = self.checks()

        self.assertTrue(all(c.ok for c in checks.values()), checks)
        self.assertEqual(self.instance.updates, [])

    def test_images_still_to_build_only_warn(self):
        self.published = set()

        check = self.checks()["image.published"]

        self.assertFalse(check.ok)
        self.assertFalse(check.blocking)

    def test_a_component_without_images_is_refused(self):
        check = self.checks(ctx=self.ctx("docs/v1.1.0"))["compose.release"]

        self.assertTrue(check.blocking)

    def test_a_dropped_service_is_refused_until_it_is_named(self):
        self.instance.compose["composeFile"] = COMPOSE.replace(
            "  web:", "  old:\n    image: x\n  web:"
        )

        self.assertIn("drops old", self.checks()["compose.service"].detail)
        self.assertTrue(self.checks(self.target(removes=["old"]))["compose.service"].ok)

    def test_a_routed_service_the_file_lacks_is_refused(self):
        self.instance.compose["domains"][0]["serviceName"] = "ap-web"

        self.assertIn("routes to ap-web", self.checks()["compose.service"].detail)

    def test_a_shared_name_asks_for_the_project(self):
        self.instance.projects.append(
            {
                "name": "other",
                "environments": [{"name": "dev", "compose": [Instance.row()]}],
            }
        )

        self.assertIn("acme/prod, other/dev", self.checks()["compose.service"].detail)
        self.assertTrue(self.checks(self.target(project="acme"))["compose.service"].ok)

    def test_an_unset_image_is_refused(self):
        self.instance.compose["env"] = "SHOP_API=acme/shop-api:1.0.0"

        self.assertIn("SHOP_WORKER", self.checks()["compose.service"].detail)

    def test_the_connection_is_the_only_source_of_the_key(self):
        target = self.target(url="https://elsewhere.test")

        with self.assertRaises(DeployError):
            target.preflight(self.ctx())

        self.assertEqual(self.instance.calls, [])


class ReadBackTest(ComposeCase):
    def test_diagnose_verify_and_url(self):
        target = self.target()
        found = target.diagnose(self.ctx())

        self.assertTrue(found.ok)
        self.assertEqual(found.version, "1.0.0, 2.0.0")
        self.assertTrue(target.verify("2.0.0"))
        self.assertFalse(target.verify("3.0.0"))
        self.assertEqual(target.url("2.0.0"), "https://shop.test")

    def test_live_version_only_when_the_images_agree(self):
        target = self.target()

        self.assertIsNone(target.live_version(self.ctx()))

        self.instance.compose["env"] = SETTINGS.replace("web:2.0.0", "web:1.0.0")

        self.assertEqual(target.live_version(self.ctx()), "1.0.0")

        self.instance.compose["composeStatus"] = "error"

        self.assertIsNone(target.live_version(self.ctx()))

    def test_rollback_is_refused(self):
        with self.assertRaises(NotImplementedError):
            self.target().rollback(self.ctx())
