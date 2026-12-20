import asyncio
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.scaffold.catalog import Matrix, with_plugin_clouds
from action_platform.plugins import Loaded, Plugins, PluginState, registry

from apx_dokploy import DokployPlugin
from apx_dokploy.client.client import Dokploy
from tests.fake import FakeDokploy


class PluginTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.plugins = Plugins(
            [Loaded(DokployPlugin(), "apx-dokploy", "0.1.0")],
            PluginState(file=Path(self.tmp.name) / "plugins.json"),
        )
        registry._current = self.plugins
        self.addCleanup(registry.reset)
        self.addCleanup(self.tmp.cleanup)

    def test_tools_are_prefixed_and_read_the_instance(self):
        from action_platform.mcp import server

        fake = FakeDokploy()
        fake.project_create({"name": "shop"})
        mcp = server.build()
        names = {t.name for t in asyncio.run(mcp.list_tools())}

        self.assertTrue(
            {"dokploy_projects", "dokploy_applications", "dokploy_deployments"} <= names
        )

        env = {"DOKPLOY_URL": "https://dokploy.test", "DOKPLOY_API_KEY": "good"}
        with (
            mock.patch.dict("os.environ", env),
            mock.patch.object(
                Dokploy, "_send", lambda api, m, t, b: fake.send(m, t, b, api.api_key)
            ),
        ):
            result = asyncio.run(mcp.call_tool("dokploy_projects", {}))

        self.assertEqual(json.loads(result.content[0].text)["name"], "shop")

    def test_applications_read_the_full_record(self):
        from apx_dokploy.client.client import Dokploy as Api
        from apx_dokploy.tools.tools import applications_of

        fake = FakeDokploy()
        project = fake.project_create({"name": "shop"})
        fake.application_create(
            {
                "name": "shop",
                "appName": "shop-production",
                "environmentId": project["environments"][0]["environmentId"],
            }
        )
        api = Api("https://dokploy.test", "good")

        with mock.patch.object(
            Api, "_send", lambda a, m, t, b: fake.send(m, t, b, a.api_key)
        ):
            apps = applications_of(api)

        self.assertEqual(apps[0].app_name, "shop-production-x1y2z3")
        self.assertEqual(apps[0].environment, "production")

    def test_overlay_joins_the_matrix_for_every_language(self):
        merged = with_plugin_clouds(Matrix.from_dict({"clouds": []}))
        cloud = merged.cloud("dokploy")

        self.assertEqual(cloud.source, "dokploy")
        self.assertIn("go", cloud.languages)

    def test_options_declare_the_key_as_a_secret(self):
        kinds = {o.key: o.kind for o in DokployPlugin.options}

        self.assertEqual(kinds["api_key"], "secret")
        self.assertEqual(kinds["url"], "url")


class CheckConnectionTest(unittest.TestCase):
    def check(self, values, key="good", fake=None):
        from action_platform.plugins.options import Options

        class Stored(Options):
            slug = "dokploy"

            def get(self, key, default=None):
                return values.get(key, default)

            def set(self, key, value):
                pass

            def delete(self, key):
                pass

            def all(self):
                return values

        from apx_dokploy.client import connection
        from tests.fake import FakeApi

        fake = fake or FakeDokploy()
        fake.project_create({"name": "api"})

        with mock.patch.object(connection, "Dokploy", lambda url, k: FakeApi(fake, k)):
            return DokployPlugin().check_connection(Stored(), None)

    def test_nothing_saved_is_not_configured(self):
        self.assertEqual(self.check({}).status, "not_configured")
        self.assertEqual(self.check({"url": "https://d.test"}).status, "not_configured")

    def test_a_key_the_instance_accepts_reports_version_and_projects(self):
        got = self.check({"url": "https://d.test", "api_key": "good"})

        self.assertEqual(got.status, "connected")
        self.assertEqual(got.facts["projects"], "1")
        self.assertEqual(got.facts["version"], "v0.26.1")
        self.assertNotIn("warning", got.facts)

    def test_a_key_the_instance_refuses_is_unauthorized(self):
        got = self.check({"url": "https://d.test", "api_key": "bad"})

        self.assertEqual(got.status, "unauthorized")
        self.assertIn("401", got.detail)

    def test_an_unreachable_instance_is_an_error(self):
        from action_platform.core.exception import DeployError

        from apx_dokploy.client import connection

        class Down:
            def get(self, *a, **k):
                raise DeployError("dokploy unreachable at https://d.test")

        with mock.patch.object(connection, "Dokploy", lambda u, k: Down()):
            got = connection.check({"url": "https://d.test", "api_key": "k"})

        self.assertEqual(got.status, "error")
        self.assertIn("unreachable", got.detail)

    def test_plain_http_and_a_bare_ip_with_a_port_carry_a_warning(self):
        for url in ("http://dokploy.example.com", "https://177.7.40.226:3000"):
            got = self.check({"url": url, "api_key": "good"})

            self.assertEqual(got.status, "connected")
            self.assertIn("warning", got.facts, url)


class GenerateKeyTest(unittest.TestCase):
    def test_the_key_option_links_to_the_page_of_the_url_in_the_form(self):
        key = next(o for o in DokployPlugin.options if o.key == "api_key")

        self.assertEqual(key.action_label, "Generate key in Dokploy")
        self.assertEqual(key.action_url, "{url}/dashboard/settings/profile")
