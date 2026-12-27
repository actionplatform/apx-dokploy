import os
import unittest
from json import JSONDecodeError
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.exception import DeployError

from apx_dokploy.client.client import ApiError, Dokploy
from apx_dokploy.compose.target import DokployComposeTarget
from apx_dokploy.database.provider import DokployDatabaseProvider
from apx_dokploy.deploy.target import DokployTarget
from tests.fake import FakeDokploy

ENV = {"AP_DOKPLOY_URL": "https://d.test", "AP_DOKPLOY_API_KEY": "good"}
MAIN = "8.8.8.8"
REMOTE = {"serverId": "s1", "server": {"ipAddress": "8.8.4.4"}}


class OriginCase(unittest.TestCase):
    def setUp(self):
        self.home = TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.fake = FakeDokploy()
        self.fake.ip = MAIN
        self._patch(os, "environ", {"AP_HOME": self.home.name})
        self._patch(
            Dokploy,
            "_send",
            lambda api, method, target, body: self.fake.send(
                method, target, body, api.api_key
            ),
        )

    def _patch(self, obj, name, value):
        patcher = mock.patch.object(obj, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def application(self, project="shop", name="api", scope="prod", **fields):
        held = self.fake.project_create({"name": project})
        environment = self.fake.environment_create(
            {"name": scope, "projectId": held["projectId"]}
        )
        application = self.fake.application_create(
            {
                "name": name,
                "appName": f"{project}-{name}-{scope}",
                "environmentId": environment["environmentId"],
            }
        )
        application.update(fields)


class NetworkTest(OriginCase):
    def test_the_provider_reaches_what_the_targets_say(self):
        provider = DokployDatabaseProvider({"url": "https://D.test/", "api_key": "k"})

        for target in (DokployTarget, DokployComposeTarget):
            origin = target.origin({}, ENV)

            self.assertEqual(origin.network, "dokploy:d.test")
            self.assertTrue(provider.reach("private", origin).ok)

        self.assertEqual(self.fake.calls, [])

    def test_the_url_of_the_target_comes_first(self):
        origin = DokployTarget.origin({"url": "https://other.test"}, ENV)

        self.assertEqual(origin.network, "dokploy:other.test")

    def test_without_an_instance_nothing_is_said(self):
        for target in (DokployTarget, DokployComposeTarget):
            self.assertIsNone(target.origin({}, {}))


class ApplicationAddressesTest(OriginCase):
    def addresses(self, env=ENV, **options):
        return DokployTarget.addresses(options, env)

    def test_an_application_on_the_instance_itself(self):
        self.application()

        self.assertEqual(self.addresses(application="api"), (f"{MAIN}/32",))

    def test_an_application_on_a_remote_server(self):
        self.application(**REMOTE)

        self.assertEqual(self.addresses(application="api"), ("8.8.4.4/32",))

    def test_every_scope_counts(self):
        self.application()
        self.application(scope="dev", **REMOTE)

        self.assertEqual(
            self.addresses(application="api"), ("8.8.4.4/32", f"{MAIN}/32")
        )

    def test_the_job_names_the_application_and_its_project(self):
        self.application(project="other", **REMOTE)
        self.application()

        env = {**ENV, "AP_APP": "acme/shop/api"}

        self.assertEqual(self.addresses(env), (f"{MAIN}/32",))

    def test_one_still_to_be_created_goes_to_the_instance(self):
        self.fake.servers = [{"serverId": "s1"}]

        self.assertEqual(self.addresses(application="api"), (f"{MAIN}/32",))

    def test_an_unnamed_one_is_known_only_without_other_servers(self):
        self.assertEqual(self.addresses(), (f"{MAIN}/32",))

        self.fake.servers = [{"serverId": "s1"}]

        with self.assertRaisesRegex(DeployError, "more than one server"):
            self.addresses()

    def test_a_server_without_a_public_address_is_an_error(self):
        for address in ("", "10.0.0.4"):
            self.fake.ip = address

            with self.assertRaisesRegex(DeployError, "no public IP"):
                self.addresses(application="api")

    def test_an_instance_that_cannot_be_asked_is_an_error(self):
        for env in ({}, {**ENV, "AP_DOKPLOY_API_KEY": "bad"}):
            with self.assertRaises(DeployError):
                self.addresses(env)

        for error in (JSONDecodeError("no", "", 0), KeyError("x"), ApiError(500, "x")):
            with (
                mock.patch.object(self.fake, "send", side_effect=error),
                self.assertRaises(DeployError),
            ):
                self.addresses(application="api")


class ComposeAddressesTest(OriginCase):
    def setUp(self):
        super().setUp()
        self.compose = {"composeId": "c1", "name": "stack"}
        held = self.fake.project_create({"name": "shop"})
        held["environments"][0]["compose"] = [self.compose]
        self._patch_one(lambda query: self.compose)

    def _patch_one(self, answer):
        patcher = mock.patch.object(self.fake, "compose_one", answer, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def addresses(self, **options):
        return DokployComposeTarget.addresses(options, ENV)

    def test_the_server_it_runs_on(self):
        self.assertEqual(self.addresses(compose="stack"), (f"{MAIN}/32",))

        self.compose.update(REMOTE)

        self.assertEqual(self.addresses(compose="stack"), ("8.8.4.4/32",))

    def test_one_that_cannot_be_read_is_an_error(self):
        with self.assertRaisesRegex(DeployError, "no compose service"):
            self.addresses(compose="other")

        def refuse(query):
            raise ApiError(500, "down")

        self._patch_one(refuse)

        with self.assertRaisesRegex(DeployError, "down"):
            self.addresses(compose="stack")


if __name__ == "__main__":
    unittest.main()
