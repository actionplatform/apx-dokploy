import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from action_platform.core.scaffold.renderer import TemplateRenderer
from action_platform.plugins import Loaded, Plugins, PluginState, registry

from apx_dokploy import DokployPlugin

OVERLAYS = Path(__file__).resolve().parent.parent / "apx_dokploy" / "overlays"
WORKFLOW = ".github/workflows/docker-publish.yml"


def render(ci: str) -> tuple[Path, str]:
    tmp = TemporaryDirectory()
    root = Path(tmp.name)
    TemplateRenderer().overlay(
        OVERLAYS,
        "cloud/dokploy",
        root,
        {
            "project_name": "shop",
            "github_owner": "acme",
            "language": "python",
            "type": "web",
            "ci": ci,
            "runtime": "",
        },
    )

    return tmp, (root / "DEPLOY.md").read_text(encoding="utf-8")


class OverlayTest(unittest.TestCase):
    def setUp(self):
        state = TemporaryDirectory()
        self.addCleanup(state.cleanup)
        registry._current = Plugins(
            [Loaded(DokployPlugin(), "apx-dokploy", "0.1.0")],
            PluginState(file=Path(state.name) / "plugins.json"),
        )
        self.addCleanup(registry.reset)

    def rendered(self, ci: str) -> tuple[Path, str]:
        tmp, text = render(ci)
        self.addCleanup(tmp.cleanup)

        return Path(tmp.name), text

    def test_github_gets_the_workflow_and_the_text_that_names_it(self):
        root, text = self.rendered("github")

        self.assertTrue((root / WORKFLOW).is_file())
        self.assertIn("docker-publish.yml", text)
        self.assertIn("ghcr.io/acme/shop:<version>", text)

    def test_other_cis_get_no_workflow_and_the_text_does_not_name_one(self):
        for ci in ("gitlab", "jenkins"):
            with self.subTest(ci=ci):
                root, text = self.rendered(ci)

                self.assertFalse((root / ".github").exists())
                self.assertNotIn("docker-publish", text)
                self.assertNotIn("ghcr.io", text)
                self.assertIn(f"Your {ci} pipeline", text)
                self.assertIn("Set `image` in the plugin's options", text)

    def test_only_jenkins_is_told_about_the_pipeline_library(self):
        self.assertIn("shared pipeline library", self.rendered("jenkins")[1])
        self.assertNotIn("shared pipeline library", self.rendered("gitlab")[1])
        self.assertNotIn("shared pipeline library", self.rendered("github")[1])
