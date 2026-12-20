import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.security import destination
from action_platform.core.security.destination import NetworkPolicy
from action_platform.plugins import FileOptions

from apx_dokploy.client import settings
from apx_dokploy.client.settings import setting

PLAIN = {"DOKPLOY_URL": "https://worker.test", "DOKPLOY_API_KEY": "worker-key"}


def on_platform():
    return mock.patch.object(destination, "POLICY", [NetworkPolicy(enforce=True)])


class SettingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.options = FileOptions("dokploy", Path(self.tmp.name))

    def test_a_machine_falls_back_on_the_plain_names(self):
        with mock.patch.dict(os.environ, PLAIN, clear=True):
            self.assertEqual(setting("url"), "https://worker.test")
            self.assertEqual(setting("api_key"), "worker-key")

    def test_the_prefixed_name_comes_before_the_plain_one(self):
        env = {**PLAIN, "AP_DOKPLOY_URL": "https://prefixed.test"}

        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(setting("url"), "https://prefixed.test")

    def test_the_deploy_job_comes_before_the_process(self):
        job = {"AP_DOKPLOY_URL": "https://org.test"}

        with mock.patch.dict(os.environ, PLAIN, clear=True):
            self.assertEqual(setting("url", env=job), "https://org.test")

    def test_the_platform_reads_the_organizations_values_only(self):
        job = {"AP_DOKPLOY_URL": "https://org.test"}

        with on_platform(), mock.patch.dict(os.environ, PLAIN, clear=True):
            self.assertEqual(setting("url", env=job), "https://org.test")
            self.assertIsNone(setting("api_key", env=job))

    def test_the_platform_reads_the_options_handed_over(self):
        self.options.set("api_key", "org-key")

        with on_platform(), mock.patch.dict(os.environ, PLAIN, clear=True):
            self.assertEqual(setting("api_key", options=self.options), "org-key")

    def test_the_platform_never_reads_an_options_file(self):
        with (
            on_platform(),
            mock.patch("action_platform.plugins.environment.FileOptions") as file,
        ):
            self.assertIsNone(setting("url"))

        file.assert_not_called()

    def test_connect_on_the_platform_without_options_is_refused(self):
        with on_platform(), mock.patch.dict(os.environ, PLAIN, clear=True):
            with self.assertRaisesRegex(Exception, "options on the platform"):
                settings.connect()


if __name__ == "__main__":
    unittest.main()
