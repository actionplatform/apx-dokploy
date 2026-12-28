import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError
from action_platform.plugins.options import FileOptions
from action_platform.runtime import dispatch

from apx_dokploy.client.client import Dokploy
from apx_dokploy.deploy import deployments, flow, health, registry
from apx_dokploy.deploy.target import DokployTarget
from tests.fake import FakeDokploy

CONFIGURATION = {
    "project": {"name": "shop", "type": "web", "language": "python"},
    "source_host": {"kind": "github", "repo": "Acme/Shop"},
    "deploy": {"target": "dokploy"},
}


class TargetCase(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.configuration = dict(CONFIGURATION)
        self.fake = FakeDokploy()
        self.addCleanup(self.tmp.cleanup)
        self._patch(
            Dokploy,
            "_send",
            lambda api, method, target, body: self.fake.send(
                method, target, body, api.api_key
            ),
        )
        self._patch(registry, "image_exists", lambda *a, **k: True)
        self._patch(deployments, "POLL", 0)
        self._patch(health, "get", lambda url: 200)
        self._patch(health, "PAUSE", 0)
        self.home = TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self._patch(os, "environ", {"AP_HOME": self.home.name})

    def _patch(self, obj, name, value):
        patcher = mock.patch.object(obj, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def ctx(
        self, stage="prod", version="1.2.0", key="good", url="https://dokploy.test"
    ):
        env = {"AP_DOKPLOY_URL": url, "AP_DOKPLOY_API_KEY": key} if key else {}

        return Context(
            repo_root=self.root,
            stage=stage,
            next_version=version,
            env=env,
            configuration=self.configuration,
        )


class ReadinessTest(TargetCase):
    def test_missing_settings_is_the_only_check(self):
        checks = DokployTarget().readiness(self.ctx(key=None, url=None))

        self.assertEqual([c.id for c in checks], ["dokploy.settings"])
        self.assertFalse(checks[0].ok)
        self.assertIn("api key", checks[0].detail)

    def test_bad_key_names_the_fix(self):
        checks = {c.id: c for c in DokployTarget().readiness(self.ctx(key="bad"))}

        self.assertFalse(checks["dokploy.credentials"].ok)
        self.assertIn("API Keys", checks["dokploy.credentials"].fix)
        self.assertNotIn("dokploy.application", checks)

    def test_unpublished_image_blocks(self):
        self._patch(registry, "image_exists", lambda *a, **k: False)

        checks = {c.id: c for c in DokployTarget().readiness(self.ctx())}

        self.assertTrue(checks["image.published"].blocking)
        self.assertIn("ghcr.io/acme/shop:1.2.0", checks["image.published"].detail)

    def test_a_private_image_without_credentials_blocks_naming_the_options(self):
        def denied(*a, **k):
            raise registry.RegistryDenied("registry ghcr.io answered 401")

        self._patch(registry, "image_exists", denied)

        checks = {c.id: c for c in DokployTarget().readiness(self.ctx())}

        self.assertTrue(checks["image.published"].blocking)
        self.assertIn("cannot pull", checks["image.published"].detail)
        self.assertIn(
            "no registry credentials are set", checks["image.published"].detail
        )
        self.assertIn("registry_password", checks["image.published"].fix)
        self.assertIn("plugins_options_update", checks["image.published"].fix)

    def test_credentials_the_registry_refuses_block(self):
        def denied(*a, **k):
            raise registry.RegistryDenied("registry token refused (401)")

        self._patch(registry, "image_exists", denied)
        ctx = self.ctx()
        ctx.env.update(
            {
                "AP_DOKPLOY_REGISTRY_USERNAME": "bot",
                "AP_DOKPLOY_REGISTRY_PASSWORD": "tok",
            }
        )

        checks = {c.id: c for c in DokployTarget().readiness(ctx)}

        self.assertTrue(checks["image.published"].blocking)

    def test_a_private_image_the_credentials_reach_names_the_pull_user(self):
        ctx = self.ctx()
        ctx.env.update(
            {
                "AP_DOKPLOY_REGISTRY_USERNAME": "bot",
                "AP_DOKPLOY_REGISTRY_PASSWORD": "tok",
            }
        )

        checks = {c.id: c for c in DokployTarget().readiness(ctx)}

        self.assertTrue(checks["image.published"].ok)
        self.assertIn("pulls it as bot", checks["image.published"].detail)

    def test_half_a_credential_blocks(self):
        ctx = self.ctx()
        ctx.env["AP_DOKPLOY_REGISTRY_USERNAME"] = "bot"

        checks = {c.id: c for c in DokployTarget().readiness(ctx)}

        self.assertTrue(checks["image.published"].blocking)
        self.assertIn("go together", checks["image.published"].detail)

    def test_a_refused_key_names_the_rate_limit(self):
        checks = {c.id: c for c in DokployTarget().readiness(self.ctx(key="bad"))}

        self.assertIn("rate limit", checks["dokploy.credentials"].detail)
        self.assertIn("without a rate limit", checks["dokploy.credentials"].fix)

    def test_absent_application_is_a_warning(self):
        checks = {c.id: c for c in DokployTarget().readiness(self.ctx())}

        self.assertTrue(checks["dokploy.application"].ok)
        self.assertEqual(checks["dokploy.application"].severity, "warning")
        self.assertIn("shop/prod/shop", checks["dokploy.application"].detail)

    def test_duplicate_applications_are_a_warning_naming_them(self):
        target = DokployTarget()
        target.deploy(self.ctx())
        env = self.fake.projects[0]["environments"][1]
        self.fake.application_create(
            {
                "name": "shop",
                "appName": "shop-prod",
                "environmentId": env["environmentId"],
            }
        )
        env["applications"][1]["applicationId"] = "second"

        checks = {c.id: c for c in target.readiness(self.ctx())}

        self.assertEqual(checks["dokploy.application"].severity, "warning")
        self.assertIn("2 applications", checks["dokploy.application"].detail)
        self.assertIn("second", checks["dokploy.application"].fix)

    def test_preflight_raises_on_a_blocking_check(self):
        with self.assertRaises(DeployError) as raised:
            DokployTarget().preflight(self.ctx(key="bad"))

        self.assertIn("dokploy.credentials", str(raised.exception))


class DeployTest(TargetCase):
    def test_first_deploy_creates_project_environment_application_and_domain(self):
        target = DokployTarget(domains={"prod": "shop.example.com"})

        result = target.deploy(self.ctx())

        self.assertTrue(result.ok)
        self.assertEqual(result.version, "1.2.0")
        self.assertEqual(result.url, "https://shop.example.com")
        procedures = [c[1] for c in self.fake.calls]
        self.assertEqual(
            [p for p in procedures if p.endswith("create")],
            [
                "project.create",
                "environment.create",
                "application.create",
                "domain.create",
            ],
        )
        app = self.fake.projects[0]["environments"][1]["applications"][0]
        self.assertEqual(app["appName"], "shop-prod-x1y2z3")
        self.assertEqual(app["dockerImage"], "ghcr.io/acme/shop:1.2.0")
        deploy = next(c for c in self.fake.calls if c[1] == "application.deploy")
        self.assertEqual(deploy[2]["title"], "v1.2.0")

    def test_second_deploy_reuses_what_exists(self):
        target = DokployTarget()
        target.deploy(self.ctx())
        self.fake.calls.clear()

        target.deploy(self.ctx(version="1.3.0"))

        self.assertFalse([c for c in self.fake.calls if c[1].endswith("create")])
        self.assertTrue(target.verify("1.3.0", "prod"))
        self.assertFalse(target.verify("1.2.0", "prod"))

    def test_without_a_domain_dokploy_generates_one_once(self):
        target = DokployTarget()

        result = target.deploy(self.ctx())
        target.deploy(self.ctx(version="1.3.0"))

        self.assertEqual(
            result.url, "http://shop-prod-x1y2z3-1a2b3c-203-0-113-7.traefik.me"
        )
        generated = [c for c in self.fake.calls if c[1] == "domain.generateDomain"]
        self.assertEqual(len(generated), 1)
        created = next(c for c in self.fake.calls if c[1] == "domain.create")
        self.assertFalse(created[2]["https"])

    def test_a_configured_domain_reaches_an_application_that_already_exists(self):
        DokployTarget().deploy(self.ctx())

        result = DokployTarget(domains={"prod": "shop.example.com"}).deploy(
            self.ctx(version="1.3.0")
        )

        hosts = [d["host"] for d in self.fake.domains["ashop-prod"]]
        self.assertIn("shop.example.com", hosts)
        self.assertEqual(result.url, "https://shop.example.com")

    def test_deploys_reuse_the_application_dokploy_renamed(self):
        target = DokployTarget()
        target.deploy(self.ctx())
        target.deploy(self.ctx(version="1.3.0"))

        creates = [c for c in self.fake.calls if c[1] == "application.create"]
        self.assertEqual(len(creates), 1)

    def test_failed_deployment_is_reported_with_its_reason(self):
        self.fake.deploy_ends = "error"

        with mock.patch.object(flow, "emit") as said:
            result = DokployTarget().deploy(self.ctx())

        self.assertFalse(result.ok)
        self.assertIn("container exited with code 1", result.error)
        self.assertIn("address already in use", said.call_args.args[0])

    def test_an_unpublished_image_stops_the_deploy_before_dokploy(self):
        self._patch(registry, "image_exists", lambda *a, **k: False)

        with self.assertRaises(DeployError) as raised:
            DokployTarget().deploy(self.ctx())

        self.assertIn(
            "ghcr.io/acme/shop:1.2.0 is not in the registry", str(raised.exception)
        )
        self.assertFalse([c for c in self.fake.calls if c[1] == "application.deploy"])

    def test_an_app_that_never_answers_fails_the_deploy(self):
        self._patch(health, "get", lambda url: 502)

        result = DokployTarget().deploy(self.ctx())

        self.assertFalse(result.ok)
        self.assertIn("/health answered 502", result.error)

    def test_an_app_without_a_health_route_is_alive_when_it_answers(self):
        self._patch(health, "get", lambda url: 404)

        self.assertTrue(DokployTarget().deploy(self.ctx()).ok)

    def test_a_health_route_set_by_the_project_must_answer_2xx(self):
        self._patch(health, "get", lambda url: 404)

        result = DokployTarget(health="/ready").deploy(self.ctx())

        self.assertFalse(result.ok)
        self.assertIn("/ready answered 404", result.error)

    def test_an_empty_health_route_skips_the_check(self):
        self._patch(health, "get", lambda url: 502)

        self.assertTrue(DokployTarget(health="").deploy(self.ctx()).ok)

    def test_deploy_env_is_written_over_what_the_application_has(self):
        target = DokployTarget(env={"LOG_LEVEL": "debug", "WORKERS": 2})
        target.deploy(self.ctx())
        app = self.fake.projects[0]["environments"][1]["applications"][0]
        app["env"] = "LOG_LEVEL=info\nDATABASE_URL=postgres://db"

        target.deploy(self.ctx(version="1.3.0"))

        self.assertEqual(
            app["env"], "LOG_LEVEL=debug\nDATABASE_URL=postgres://db\nWORKERS=2"
        )

    def test_the_workload_environment_reaches_the_application_on_every_deploy(self):
        target = DokployTarget(env={"LOG_LEVEL": "debug"})
        target.environment(self.ctx(), {"AP_RUNTIME_TOKEN": "apsr_one"})
        target.deploy(self.ctx())
        app = self.fake.projects[0]["environments"][1]["applications"][0]

        self.assertIn("AP_RUNTIME_TOKEN=apsr_one", app["env"])
        self.assertIn("LOG_LEVEL=debug", app["env"])

        target.environment(self.ctx(), {"AP_RUNTIME_TOKEN": "apsr_two"})
        target.deploy(self.ctx(version="1.3.0"))

        self.assertIn("AP_RUNTIME_TOKEN=apsr_two", app["env"])
        self.assertNotIn("apsr_one", app["env"])

    def test_the_deploy_output_names_the_variables_never_their_values(self):
        target = DokployTarget()
        target.environment(self.ctx(), {"AP_RUNTIME_TOKEN": "apsr_secret"})

        with mock.patch.object(deployments, "emit") as emitted:
            target.deploy(self.ctx())

        printed = " ".join(str(c) for c in emitted.call_args_list)
        self.assertIn("AP_RUNTIME_TOKEN", printed)
        self.assertNotIn("apsr_secret", printed)

    def test_apply_environment_writes_over_the_current_env_without_deploying(self):
        DokployTarget().deploy(self.ctx())
        app = self.fake.projects[0]["environments"][1]["applications"][0]
        app["env"] = "LOG_LEVEL=info\nAP_API_URL=old"
        self.fake.calls.clear()

        DokployTarget().apply_environment(
            self.ctx(), {"AP_API_URL": "https://platform.test", "AP_RUNTIME_TOKEN": "t"}
        )

        self.assertEqual(
            app["env"],
            "LOG_LEVEL=info\nAP_API_URL=https://platform.test\nAP_RUNTIME_TOKEN=t",
        )
        self.assertEqual(
            [c[1] for c in self.fake.writes()], ["application.saveEnvironment"]
        )

    def test_apply_environment_creates_the_application_when_missing(self):
        DokployTarget().apply_environment(self.ctx(), {"AP_RUNTIME_TOKEN": "t"})
        app = self.fake.projects[0]["environments"][1]["applications"][0]

        self.assertEqual(app["env"], "AP_RUNTIME_TOKEN=t")
        self.assertNotIn("application.deploy", [c[1] for c in self.fake.calls])

    def test_apply_environment_without_variables_calls_nothing(self):
        DokployTarget().apply_environment(self.ctx(), {})

        self.assertEqual(self.fake.calls, [])

    def test_apply_environment_names_the_variables_never_their_values(self):
        with mock.patch.object(deployments, "emit") as emitted:
            DokployTarget().apply_environment(
                self.ctx(), {"AP_RUNTIME_TOKEN": "apsr_secret"}
            )

        printed = " ".join(str(c) for c in emitted.call_args_list)
        self.assertIn("AP_RUNTIME_TOKEN", printed)
        self.assertNotIn("apsr_secret", printed)

    def test_without_deploy_env_the_application_env_is_left_alone(self):
        DokployTarget().deploy(self.ctx())

        self.assertFalse(
            [c for c in self.fake.calls if c[1] == "application.saveEnvironment"]
        )

    def test_stages_are_separate_environments(self):
        target = DokployTarget()
        target.deploy(self.ctx(stage="dev"))
        target.deploy(self.ctx(stage="prod"))

        names = [e["name"] for e in self.fake.projects[0]["environments"]]
        self.assertEqual(names, ["production", "dev", "prod"])

    def test_private_registry_credentials_reach_the_provider(self):
        ctx = self.ctx()
        ctx.env.update(
            {
                "AP_DOKPLOY_REGISTRY_USERNAME": "bot",
                "AP_DOKPLOY_REGISTRY_PASSWORD": "tok",
            }
        )

        DokployTarget().deploy(ctx)

        provider = next(
            c for c in self.fake.calls if c[1] == "application.saveDockerProvider"
        )
        self.assertEqual(
            (provider[2]["username"], provider[2]["password"]), ("bot", "tok")
        )
        self.assertEqual(provider[2]["registryUrl"], "ghcr.io")

    def test_a_public_image_sends_no_registry(self):
        DokployTarget().deploy(self.ctx())

        provider = next(
            c for c in self.fake.calls if c[1] == "application.saveDockerProvider"
        )
        self.assertIsNone(provider[2]["registryUrl"])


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


class HandBackTest(TargetCase):
    def setUp(self):
        super().setUp()
        self.journal = Journal()

    def deploy(self, version="1.2.0"):
        with dispatch.journal(self.journal):
            return DokployTarget().deploy(self.ctx(version=version))

    def asked(self):
        return len([c for c in self.fake.calls if c[1] == "application.deploy"])

    def test_a_stopping_worker_hands_the_deploy_back_and_the_next_one_follows_it(self):
        self.fake.deploy_ends = "running"
        self.journal.stopping = True

        with self.assertRaises(dispatch.Suspended):
            self.deploy()

        self.journal.stopping = False

        for project in self.fake.projects:
            for environment in project["environments"]:
                for app in environment["applications"]:
                    app["applicationStatus"] = "done"

        self.assertTrue(self.deploy().ok)
        self.assertEqual(self.asked(), 1)

    def test_a_failed_deploy_is_asked_for_again(self):
        self.fake.deploy_ends = "error"

        self.assertFalse(self.deploy().ok)

        self.fake.deploy_ends = "done"

        self.assertTrue(self.deploy().ok)
        self.assertEqual(self.asked(), 2)

    def test_another_version_is_asked_for(self):
        self.deploy()
        self.deploy("1.3.0")

        self.assertEqual(self.asked(), 2)


class SourceTest(TargetCase):
    def target(self, **source):
        return DokployTarget(source={"provider": "git", **source})

    def calls(self, procedure):
        return [c[2] for c in self.fake.calls if c[1] == procedure]

    def test_a_tag_is_built_from_git_not_pulled_as_an_image(self):
        result = self.target().deploy(self.ctx())

        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.calls("application.saveDockerProvider"), [])

        (git,) = self.calls("application.saveGitProvider")
        (build,) = self.calls("application.saveBuildType")

        self.assertEqual(git["customGitUrl"], "https://github.com/Acme/Shop.git")
        self.assertEqual(git["customGitBranch"], "v1.2.0")
        self.assertEqual(build["buildType"], "dockerfile")
        self.assertEqual(build["dockerfile"], "Dockerfile")

    def test_the_git_provider_is_saved_with_empty_watch_paths(self):
        self.target().deploy(self.ctx())

        (git,) = self.calls("application.saveGitProvider")

        self.assertEqual(git["watchPaths"], [])

    def test_a_worker_gets_no_generated_domain(self):
        result = DokployTarget(health="", source={"provider": "git"}).deploy(self.ctx())

        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.calls("domain.generateDomain"), [])
        self.assertEqual(self.calls("domain.create"), [])

    def test_a_declared_port_keeps_the_generated_domain_without_a_health_route(self):
        DokployTarget(health="", port=8080, source={"provider": "git"}).deploy(
            self.ctx()
        )

        self.assertEqual(len(self.calls("domain.generateDomain")), 1)

    def test_the_branch_dockerfile_context_and_key_are_options(self):
        self.target(
            url="git@github.com:acme/shop.git",
            branch="release",
            dockerfile="docker/api.Dockerfile",
            context="api",
            ssh_key_id="k1",
        ).deploy(self.ctx())

        (git,) = self.calls("application.saveGitProvider")
        (build,) = self.calls("application.saveBuildType")

        self.assertEqual(git["customGitUrl"], "git@github.com:acme/shop.git")
        self.assertEqual(git["customGitBranch"], "release")
        self.assertEqual(git["customGitBuildPath"], "api")
        self.assertEqual(git["customGitSSHKeyId"], "k1")
        self.assertEqual(build["dockerfile"], "docker/api.Dockerfile")

    def test_the_registry_is_never_asked_about_a_built_image(self):
        asked = []
        self._patch(registry, "image_exists", lambda *a, **k: asked.append(a) or False)

        checks = self.target().readiness(self.ctx())

        self.assertNotIn("image.published", [c.id for c in checks])
        self.assertTrue(all(c.ok for c in checks))
        self.assertEqual(self.target().deploy(self.ctx()).ok, True)
        self.assertEqual(asked, [])

    def test_a_provider_other_than_git_is_refused(self):
        with self.assertRaises(DeployError):
            DokployTarget(source={"provider": "docker"}).deploy(self.ctx())

    def test_a_source_without_a_repository_is_refused(self):
        self.configuration["source_host"] = {"kind": "gitlab", "repo": "Acme/Shop"}

        with self.assertRaises(DeployError):
            self.target().deploy(self.ctx())

    def test_diagnose_and_verify_read_the_ref_the_build_came_from(self):
        target = self.target()
        target.deploy(self.ctx())
        diagnosis = target.diagnose(self.ctx())

        self.assertEqual(diagnosis.version, "1.2.0")
        self.assertTrue(target.verify("1.2.0", "prod"))
        self.assertFalse(target.verify("1.3.0", "prod"))

    def test_without_a_source_the_image_provider_stays(self):
        DokployTarget().deploy(self.ctx())

        self.assertEqual(self.calls("application.saveGitProvider"), [])
        self.assertEqual(len(self.calls("application.saveDockerProvider")), 1)


class LifecycleTest(TargetCase):
    def test_rollback_goes_to_the_previous_done_version(self):
        target = DokployTarget()
        target.deploy(self.ctx(version="1.0.0"))
        target.deploy(self.ctx(version="1.1.0"))

        target.rollback(self.ctx(version="1.1.0"))

        self.assertTrue(target.verify("1.0.0", "prod"))

    def test_rollback_without_history_refuses(self):
        with self.assertRaises(DeployError):
            DokployTarget().rollback(self.ctx())

    def test_diagnose_and_delete(self):
        target = DokployTarget()
        self.assertEqual(target.diagnose(self.ctx()).status, "missing")

        target.deploy(self.ctx())
        diagnosis = target.diagnose(self.ctx())

        self.assertTrue(diagnosis.ok)
        self.assertEqual(diagnosis.version, "1.2.0")
        self.assertEqual(diagnosis.details["application"], "shop-prod-x1y2z3")

        target.delete(self.ctx())

        self.assertEqual(target.diagnose(self.ctx()).status, "missing")
        target.delete(self.ctx())

    def test_deleting_the_last_scope_removes_environment_and_project(self):
        target = DokployTarget()
        target.deploy(self.ctx(stage="dev"))
        target.deploy(self.ctx(stage="prod"))

        target.delete(self.ctx(stage="dev"))

        self.assertEqual(
            [e["name"] for e in self.fake.projects[0]["environments"]],
            ["production", "prod"],
        )

        target.delete(self.ctx(stage="prod"))

        self.assertEqual(self.fake.projects, [])

    def test_a_project_holding_another_service_stays(self):
        target = DokployTarget()
        target.deploy(self.ctx())
        self.fake.projects[0]["environments"][0]["postgres"] = [{"postgresId": "db"}]

        target.delete(self.ctx())

        self.assertEqual(len(self.fake.projects), 1)

    def test_options_from_platform_toml_win(self):
        target = DokployTarget(
            project="acme", application="api", image="registry.example.com/acme/api"
        )
        spec = target.spec(self.ctx())

        self.assertEqual(spec.project, "acme")
        self.assertEqual(spec.app_name, "api-prod")
        self.assertEqual(spec.image, "registry.example.com/acme/api")


class SettingsTest(TargetCase):
    def test_options_file_is_the_last_resort(self):
        FileOptions("dokploy").set("url", "https://file.test")
        FileOptions("dokploy").set("api_key", "good")

        checks = {
            c.id: c for c in DokployTarget().readiness(self.ctx(key=None, url=None))
        }

        self.assertTrue(checks["dokploy.credentials"].ok)
        self.assertIn("file.test", checks["dokploy.credentials"].detail)

    def test_job_env_wins_over_the_file(self):
        FileOptions("dokploy").set("api_key", "bad")

        checks = {c.id: c for c in DokployTarget().readiness(self.ctx())}

        self.assertTrue(checks["dokploy.credentials"].ok)


class RegistryTest(unittest.TestCase):
    def test_bearer_challenge_is_followed(self):
        answers = iter(
            [
                (
                    401,
                    'Bearer realm="https://ghcr.io/token",service="ghcr.io",scope="repository:acme/shop:pull"',
                ),
                (200, ""),
            ]
        )
        with (
            mock.patch.object(registry, "_head", lambda target, auth: next(answers)),
            mock.patch.object(registry, "_token", lambda challenge, basic: "t"),
        ):
            self.assertTrue(registry.image_exists("ghcr.io/acme/shop", "1.0.0"))

    def test_missing_tag_is_false_and_other_statuses_raise(self):
        with mock.patch.object(registry, "_head", lambda target, auth: (404, "")):
            self.assertFalse(registry.image_exists("ghcr.io/acme/shop", "1.0.0"))

        with mock.patch.object(registry, "_head", lambda target, auth: (500, "")):
            with self.assertRaises(DeployError):
                registry.image_exists("ghcr.io/acme/shop", "1.0.0")

    def test_docker_hub_and_custom_registries_split(self):
        self.assertEqual(
            registry._split("nginx"), ("registry-1.docker.io", "library/nginx")
        )
        self.assertEqual(
            registry._split("acme/shop"), ("registry-1.docker.io", "acme/shop")
        )
        self.assertEqual(
            registry._split("docker.io/acme/shop"),
            ("registry-1.docker.io", "acme/shop"),
        )
        self.assertEqual(
            registry._split("index.docker.io/nginx"),
            ("registry-1.docker.io", "library/nginx"),
        )
        self.assertEqual(registry._split("ghcr.io/acme/shop"), ("ghcr.io", "acme/shop"))
        self.assertEqual(
            registry._split("localhost:5000/shop"), ("localhost:5000", "shop")
        )


class PartsTest(TargetCase):
    def test_one_responsibility_is_swapped_without_touching_the_rest(self):
        from dataclasses import replace as swap

        from apx_dokploy.deploy.abc import Deployments

        class Instant(Deployments):
            def start(self, app, spec):
                self.started = spec.reference

            def environment(self, app, variables):
                return None

            def wait(self, app):
                return "done"

            def previous_version(self, app):
                return None

            def failure(self, app):
                return None

        instant = Instant()

        class Target(DokployTarget):
            def parts(self, spec):
                return swap(super().parts(spec), deployments=instant)

        result = Target().deploy(self.ctx())

        self.assertTrue(result.ok)
        self.assertEqual(instant.started, "ghcr.io/acme/shop:1.2.0")
        self.assertFalse([c for c in self.fake.calls if c[1] == "application.deploy"])
