import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from action_platform.core.context import Context
from action_platform.core.exception import DeployError

from apx_dokploy.deploy.spec import Options, Spec


class Remote:
    """The release as a code host answers it: nothing on disk."""

    def __init__(self, files: dict[str, str]) -> None:
        self.files = files

    def exists(self, path: str) -> bool:
        return path in self.files

    def read_text(self, path: str) -> str | None:
        return self.files.get(path)


class NameTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(prefix="ap-view-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        patcher = mock.patch.dict(os.environ, {}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def ctx(self, files: dict[str, str] | None = None, app: str | None = None):
        ctx = Context(
            repo_root=self.root,
            stage="prod",
            next_version="1.0.0",
            env={"AP_APP": app} if app else {},
        )
        ctx.files = Remote(files) if files is not None else None

        return ctx

    def test_the_port_is_the_one_the_dockerfile_exposes(self):
        spec = Spec.of(
            self.ctx(
                {
                    "platform.toml": '[project]\nname = "shop"\n',
                    "Dockerfile": "FROM node AS build\nEXPOSE 9229\nFROM node\nEXPOSE 3000\n",
                }
            ),
            Options(),
        )

        self.assertEqual(spec.port, 3000)

    def test_without_expose_or_option_the_port_is_8000(self):
        spec = Spec.of(
            self.ctx({"platform.toml": '[project]\nname = "shop"\n'}), Options()
        )

        self.assertEqual(spec.port, 8000)

    def test_the_port_option_wins_over_the_dockerfile(self):
        spec = Spec.of(
            self.ctx(
                {
                    "platform.toml": '[project]\nname = "shop"\n',
                    "Dockerfile": "FROM node\nEXPOSE 3000\n",
                }
            ),
            Options(port=5000),
        )

        self.assertEqual(spec.port, 5000)

    def test_the_manifest_is_read_through_ctx_files(self):
        spec = Spec.of(
            self.ctx({"platform.toml": '[project]\nname = "My Shop"\n'}), Options()
        )

        self.assertEqual((spec.project, spec.application), ("my-shop", "my-shop"))

    def test_without_ctx_files_the_manifest_is_read_from_repo_root(self):
        (self.root / "platform.toml").write_text(
            '[project]\nname = "shop"\n', encoding="utf-8"
        )

        self.assertEqual(Spec.of(self.ctx(), Options()).project, "shop")

    def test_without_a_project_name_the_app_the_platform_deploys_names_it(self):
        spec = Spec.of(self.ctx({"platform.toml": ""}, app="acme/web/api"), Options())

        self.assertEqual((spec.project, spec.application), ("web", "api"))

    def test_the_manifest_name_stays_the_old_location(self):
        spec = Spec.of(
            self.ctx(
                {"platform.toml": '[project]\nname = "shop"\n'}, app="acme/web/api"
            ),
            Options(),
        )

        self.assertEqual(spec.project, "web")
        self.assertEqual([str(p) for p in spec.locations], ["web/prod", "shop/prod"])

    def test_a_malformed_app_path_falls_back_to_the_name(self):
        spec = Spec.of(self.ctx({"platform.toml": ""}, app="api"), Options())

        self.assertEqual((spec.project, spec.application), ("api", "api"))
        self.assertEqual([str(p) for p in spec.locations], ["api/prod"])

    def test_environments_map_a_scope(self):
        spec = Spec.of(
            self.ctx({"platform.toml": ""}, app="acme/web/api"),
            Options(environments={"prod": "production"}),
        )

        self.assertEqual(spec.environment, "production")
        self.assertEqual(spec.stage, "prod")

    def test_a_directory_name_never_names_it(self):
        with self.assertRaisesRegex(DeployError, r"\[project\] name"):
            Spec.of(self.ctx({"platform.toml": "[deploy]\n"}), Options())

        with self.assertRaisesRegex(DeployError, r"\[project\] name"):
            Spec.of(self.ctx(), Options())

    def test_explicit_options_need_no_name(self):
        spec = Spec.of(self.ctx({}), Options(project="p", application="a"))

        self.assertEqual((spec.project, spec.application), ("p", "a"))


if __name__ == "__main__":
    unittest.main()
