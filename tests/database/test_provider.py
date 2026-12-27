import unittest
from dataclasses import replace
from importlib.metadata import entry_points
from json import JSONDecodeError
from unittest import mock

from action_platform.core.exception import DeployError
from action_platform.database_provider import (
    GROUP,
    DatabaseProviderError,
    DatabaseSpec,
)

from apx_dokploy.client.client import ApiError, Dokploy
from apx_dokploy.database import service
from apx_dokploy.database.provider import DokployDatabaseProvider
from tests.fake import FakeDokploy

PASSWORD = "s3cret-pass"
SPEC = DatabaseSpec(
    organization="acme",
    project="Shop",
    app="api",
    scope="dev",
    name="shop_dev",
    username="shop",
    password=PASSWORD,
)


class DatabaseCase(unittest.TestCase):
    def setUp(self):
        self.fake = FakeDokploy()
        self.provider = self.connected()
        self._patch(
            Dokploy,
            "_send",
            lambda api, method, target, body: self.fake.send(
                method, target, body, api.api_key
            ),
        )
        self._patch(service, "VOLUME_PAUSE", 0)

    def _patch(self, obj, name, value):
        patcher = mock.patch.object(obj, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def connected(self, key="good"):
        return DokployDatabaseProvider({"url": "https://d.test", "api_key": key})

    def refusing(self, procedure, error, before=lambda body: None):
        def refuse(body):
            before(body)

            raise error

        return mock.patch.object(self.fake, procedure, refuse, create=True)

    def written(self):
        return [c[1] for c in self.fake.writes()]

    def databases(self):
        return {
            f"{p['name']}/{e['name']}": [d["name"] for d in e["postgres"]]
            for p in self.fake.projects
            for e in p["environments"]
            if e.get("postgres")
        }


class ContractTest(DatabaseCase):
    def test_the_entry_point_names_the_provider(self):
        found = {e.name: e.value for e in entry_points(group=GROUP)}

        self.assertEqual(
            found.get("dokploy"),
            "apx_dokploy.database.provider:DokployDatabaseProvider",
        )

    def test_the_key_is_a_secret_and_both_options_are_required(self):
        options = {o.key: (o.kind, o.required) for o in self.provider.options}

        self.assertEqual(options, {"url": ("url", True), "api_key": ("secret", True)})


class CheckTest(DatabaseCase):
    def test_a_good_key_passes_every_step(self):
        steps = self.provider.check()

        self.assertEqual([s.name for s in steps], ["settings", "connection"])
        self.assertTrue(all(s.ok for s in steps))

    def test_a_bad_key_fails_the_connection(self):
        steps = self.connected(key="bad").check()

        self.assertEqual([s.ok for s in steps], [True, False])

    def test_missing_settings_ask_nothing(self):
        steps = DokployDatabaseProvider({}).check()

        self.assertEqual([(s.name, s.ok) for s in steps], [("settings", False)])
        self.assertEqual(self.fake.calls, [])

    def test_a_page_that_is_not_dokploy_fails_the_connection(self):
        with self.refusing("project_all", JSONDecodeError("Expecting value", "", 0)):
            steps = self.provider.check()

        self.assertFalse(steps[-1].ok)
        self.assertIn("Dokploy instance", steps[-1].detail)


class EnsureTest(DatabaseCase):
    def test_it_creates_the_project_the_environment_and_the_database(self):
        info = self.provider.ensure(SPEC)

        self.assertEqual(self.databases(), {"shop/dev": ["api-shop_dev"]})
        self.assertEqual(info.state, "ready")
        self.assertEqual((info.host, info.port), ("api-dev-db-x1y2z3", 5432))
        self.assertEqual(
            self.provider.url(SPEC, info),
            f"postgresql://shop:{PASSWORD}@api-dev-db-x1y2z3:5432/shop_dev",
        )

        created = next(c[2] for c in self.fake.calls if c[1] == "postgres.create")

        self.assertEqual(created["dockerImage"], "postgres:17")
        self.assertNotIn("serverId", created)

    def test_again_by_reference_or_by_name_changes_nothing(self):
        info = self.provider.ensure(SPEC)
        self.fake.calls.clear()

        by_name = self.provider.ensure(SPEC)
        by_reference = self.provider.ensure(
            replace(SPEC, external_ref=info.external_ref)
        )

        self.assertEqual([by_name, by_reference], [info, info])
        self.assertEqual(self.written(), [])

    def test_a_reference_follows_a_renamed_database(self):
        info = self.provider.ensure(SPEC)
        self.fake._postgres(info.external_ref)["name"] = "renamed"
        self.fake.calls.clear()

        again = self.provider.ensure(replace(SPEC, external_ref=info.external_ref))

        self.assertEqual(again, info)
        self.assertEqual(self.written(), [])

    def test_the_default_production_environment_is_used(self):
        self.provider.ensure(replace(SPEC, scope="production"))

        self.assertEqual(self.databases(), {"shop/production": ["api-shop_dev"]})
        self.assertNotIn("environment.create", self.written())

    def test_it_lands_beside_the_application_and_on_its_server(self):
        project = self.fake.project_create({"name": "api"})
        environment = self.fake.environment_create(
            {"name": "dev", "projectId": project["projectId"]}
        )
        application = self.fake.application_create(
            {
                "name": "api",
                "appName": "api-dev",
                "environmentId": environment["environmentId"],
            }
        )
        application["serverId"] = "s1"

        info = self.provider.ensure(SPEC)

        self.assertEqual(self.databases(), {"api/dev": ["api-shop_dev"]})
        self.assertEqual(self.fake._postgres(info.external_ref)["serverId"], "s1")
        self.assertEqual(self.provider.ensure(SPEC), info)

    def test_a_running_deployment_is_pending_and_not_asked_twice(self):
        self.fake.deploy_ends = "running"

        self.assertEqual(self.provider.ensure(SPEC).state, "pending")
        self.assertEqual(self.provider.ensure(SPEC).state, "pending")
        self.assertEqual(self.written().count("postgres.deploy"), 1)

    def test_a_request_that_times_out_while_the_image_is_pulled_is_pending(self):
        def start(body):
            self.fake._postgres(body["postgresId"])["applicationStatus"] = "running"

        with self.refusing("postgres_deploy", DeployError("timed out"), start):
            info = self.provider.ensure(SPEC)

        self.assertEqual((info.state, info.detail), ("pending", ""))

    def test_a_failed_deployment_says_why_without_the_password_and_is_retried(self):
        def fail(body):
            self.fake._postgres(body["postgresId"])["applicationStatus"] = "error"

        error = ApiError(500, f"no such image, POSTGRES_PASSWORD={PASSWORD}")

        with self.refusing("postgres_deploy", error, fail):
            info = self.provider.ensure(SPEC)

        self.assertEqual(info.state, "error")
        self.assertIn("no such image", info.detail)
        self.assertNotIn(PASSWORD, info.detail)

        again = self.provider.ensure(replace(SPEC, external_ref=info.external_ref))

        self.assertEqual(again.state, "ready")
        self.assertEqual(self.written().count("postgres.create"), 1)

    def test_other_credentials_are_an_error_and_nothing_is_touched(self):
        self.provider.ensure(SPEC)
        self.fake.calls.clear()

        info = self.provider.ensure(replace(SPEC, password="another-one"))

        self.assertEqual(info.state, "error")
        self.assertIn("another password", info.detail)
        self.assertNotIn(PASSWORD, info.detail)
        self.assertNotIn("another-one", info.detail)
        self.assertEqual(self.written(), [])

    def test_a_long_name_keeps_the_host_a_dns_label(self):
        info = self.provider.ensure(replace(SPEC, app="A_long.app" * 9))

        self.assertLessEqual(len(info.host), 63)
        self.assertRegex(info.host, r"^[a-z0-9][a-z0-9-]*[a-z0-9]$")

    def test_another_engine_is_refused_before_any_call(self):
        with self.assertRaisesRegex(DatabaseProviderError, "mysql"):
            self.provider.ensure(replace(SPEC, engine="mysql"))

        self.assertEqual(self.fake.calls, [])

    def test_errors_never_carry_the_key_or_the_password(self):
        error = ApiError(400, f"refused {PASSWORD} for good-key")

        self.fake.keys.add("good-key")

        with (
            self.refusing("postgres_create", error),
            self.assertRaises(DatabaseProviderError) as raised,
        ):
            self.connected(key="good-key").ensure(SPEC)

        self.assertIn("refused", str(raised.exception))
        self.assertNotIn(PASSWORD, str(raised.exception))
        self.assertNotIn("good-key", str(raised.exception))


class StatusTest(DatabaseCase):
    def test_a_missing_database_is_an_error_and_creates_nothing(self):
        info = self.provider.status(SPEC)

        self.assertEqual(info.state, "error")
        self.assertIn("does not exist", info.detail)
        self.assertEqual(self.written(), [])

    def test_a_stopped_database_is_answered_and_not_started(self):
        created = self.provider.ensure(SPEC)
        self.fake._postgres(created.external_ref)["applicationStatus"] = "idle"
        self.fake.calls.clear()

        info = self.provider.status(replace(SPEC, external_ref=created.external_ref))

        self.assertEqual(info.state, "error")
        self.assertIn("idle", info.detail)
        self.assertEqual(self.written(), [])


class DeleteTest(DatabaseCase):
    def test_only_that_database_and_its_volume_go(self):
        other = self.provider.ensure(replace(SPEC, app="web"))
        info = self.provider.ensure(SPEC)

        self.provider.delete(replace(SPEC, external_ref=info.external_ref))

        self.assertEqual(self.databases(), {"shop/dev": ["web-shop_dev"]})
        self.assertEqual(self.fake.volumes, {f"{other.host}-data"})
        self.assertNotIn("environment.remove", self.written())
        self.assertNotIn("project.remove", self.written())

    def test_nothing_there_is_not_an_error(self):
        self.provider.delete(SPEC)
        self.provider.delete(replace(SPEC, external_ref="gone"))

        self.assertEqual(self.written(), [])

    def test_a_gone_reference_never_reaches_another_database_of_the_name(self):
        self.provider.ensure(SPEC)

        self.provider.delete(replace(SPEC, external_ref="gone"))

        self.assertEqual(self.databases(), {"shop/dev": ["api-shop_dev"]})

    def test_a_name_with_other_credentials_is_not_deleted(self):
        self.provider.ensure(SPEC)

        with self.assertRaisesRegex(DatabaseProviderError, "not deleted"):
            self.provider.delete(replace(SPEC, password="another-one"))

        self.assertEqual(self.databases(), {"shop/dev": ["api-shop_dev"]})

    def test_a_volume_still_in_use_is_asked_again(self):
        self.provider.ensure(SPEC)
        remove = self.fake.dockerVolume_removeVolume
        answers = iter([ApiError(500, "volume is in use"), None])

        def busy(body):
            error = next(answers)

            if error is not None:
                raise error

            return remove(body)

        with mock.patch.object(self.fake, "dockerVolume_removeVolume", busy):
            self.provider.delete(SPEC)

        self.assertEqual(self.fake.volumes, set())

    def test_a_volume_that_stays_is_named(self):
        info = self.provider.ensure(SPEC)

        with (
            self.refusing("dockerVolume_removeVolume", ApiError(404, "NOT_FOUND")),
            self.assertRaisesRegex(DatabaseProviderError, f"{info.host}-data"),
        ):
            self.provider.delete(SPEC)
