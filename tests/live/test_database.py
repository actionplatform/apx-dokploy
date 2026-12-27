"""Against a real Dokploy (DOKPLOY_URL and DOKPLOY_API_KEY set, as the live workflow does); skipped elsewhere."""

import os
import time
import unittest
from dataclasses import replace

from action_platform.database_provider import DatabaseSpec

from apx_dokploy.database.provider import DokployDatabaseProvider

LIVE = bool(os.environ.get("DOKPLOY_URL") and os.environ.get("DOKPLOY_API_KEY"))
ATTEMPTS = 60
PAUSE = 5


@unittest.skipUnless(LIVE, "needs a Dokploy: DOKPLOY_URL and DOKPLOY_API_KEY")
class LiveDatabaseTest(unittest.TestCase):
    def test_a_database_is_created_once_and_deleted_with_its_volume(self):
        provider = DokployDatabaseProvider(
            {
                "url": os.environ["DOKPLOY_URL"],
                "api_key": os.environ["DOKPLOY_API_KEY"],
            }
        )
        spec = DatabaseSpec(
            organization="live",
            project="live-database",
            app="live-check",
            scope="ci",
            name="live_ci",
            username="live",
            password="live-check-password",
        )

        self.assertTrue(all(step.ok for step in provider.check()))

        info = provider.ensure(spec)
        spec = replace(spec, external_ref=info.external_ref)
        self.addCleanup(provider.delete, spec)

        for _ in range(ATTEMPTS):
            info = provider.status(spec)

            if info.state != "pending":
                break

            time.sleep(PAUSE)

        self.assertEqual(info.state, "ready", info.detail)
        self.assertEqual(provider.ensure(replace(spec, external_ref="")), info)

        provider.delete(spec)

        self.assertIn("does not exist", provider.status(spec).detail)
