"""Against a real Dokploy (DOKPLOY_URL and DOKPLOY_API_KEY set, as the live workflow does); skipped elsewhere."""

import os
import time
import unittest
from dataclasses import replace

import psycopg
from action_platform.database_provider import DatabaseSpec

from apx_dokploy.database.probe import PostgresProbe
from apx_dokploy.database.provider import DokployDatabaseProvider

LIVE = bool(os.environ.get("DOKPLOY_URL") and os.environ.get("DOKPLOY_API_KEY"))
ATTEMPTS = 60
PAUSE = 5
LOCALHOST = "127.0.0.1"
SPEC = DatabaseSpec(
    organization="live",
    project="live-database",
    app="live-check",
    scope="ci",
    name="live_ci",
    username="live",
    password="live-check-password",
)


class LocalProbe(PostgresProbe):
    """Asks the runner itself: nothing reaches its public address from outside."""

    def ask(self, host, port, seconds):
        return super().ask(LOCALHOST, port, seconds)


@unittest.skipUnless(LIVE, "needs a Dokploy: DOKPLOY_URL and DOKPLOY_API_KEY")
class LiveDatabaseTest(unittest.TestCase):
    def setUp(self):
        self.provider = DokployDatabaseProvider(
            {
                "url": os.environ["DOKPLOY_URL"],
                "api_key": os.environ["DOKPLOY_API_KEY"],
            }
        )
        self.provider.probe = LocalProbe()

    def settled(self, ask, spec):
        for _ in range(ATTEMPTS):
            info = ask(spec)

            if info.state != "pending":
                break

            time.sleep(PAUSE)

        self.assertEqual(info.state, "ready", info.detail)

        return info

    def select(self, spec, info, sslmode):
        with psycopg.connect(
            host=LOCALHOST,
            port=info.port,
            dbname=spec.name,
            user=spec.username,
            password=spec.password,
            sslmode=sslmode,
            connect_timeout=PAUSE,
        ) as connection:
            return connection.execute("select 1").fetchone()

    def test_a_database_is_created_once_and_deleted_with_its_volume(self):
        provider = self.provider

        self.assertTrue(all(step.ok for step in provider.check()))

        info = provider.ensure(SPEC)
        spec = replace(SPEC, external_ref=info.external_ref)
        self.addCleanup(provider.delete, spec)
        info = self.settled(provider.status, spec)

        self.assertFalse(info.tls)
        self.assertEqual(provider.ensure(replace(spec, external_ref="")), info)

        provider.delete(spec)

        self.assertIn("does not exist", provider.status(spec).detail)

    def test_a_public_database_takes_tls_only_and_then_only_its_sources(self):
        provider = self.provider
        spec = replace(SPEC, name="live_public", access="public")
        self.addCleanup(provider.delete, spec)

        info = self.settled(provider.ensure, spec)

        self.assertTrue(info.tls)
        self.assertTrue(info.host)
        self.assertEqual(self.select(spec, info, "require"), (1,))

        with self.assertRaisesRegex(psycopg.OperationalError, "no encryption"):
            self.select(spec, info, "disable")

        self.assertEqual(provider.ensure(spec), info)
        self.assertEqual(provider.status(spec), info)

        limited = replace(spec, sources=("198.51.100.4/32",))

        self.assertEqual(self.settled(provider.ensure, limited).port, info.port)
        self.assertIn("pg_hba.conf rejects", self.refusal(limited, info))

        provider.delete(spec)

        self.assertIn("does not exist", provider.status(spec).detail)
        self.assertEqual(provider.probe.ask(LOCALHOST, info.port, 0), "none")

    def refusal(self, spec, info):
        """What the server says once the container with the new rules has replaced the earlier one."""
        said = ""

        for _ in range(ATTEMPTS):
            try:
                self.select(spec, info, "require")
            except psycopg.OperationalError as e:
                said = str(e)

                if "pg_hba.conf" in said:
                    break

            time.sleep(PAUSE)

        return said
