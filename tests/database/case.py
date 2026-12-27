import unittest
from unittest import mock

from action_platform.database_provider import DatabaseSpec

from apx_dokploy.client.client import Dokploy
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
