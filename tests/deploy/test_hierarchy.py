import unittest
from dataclasses import replace

from apx_dokploy.deploy.target import DokployTarget
from tests.deploy.test_target import TargetCase


class HierarchyCase(TargetCase):
    def at(self, app="acme/shop/web", **kwargs):
        ctx = self.ctx(**kwargs)

        return replace(ctx, env={**ctx.env, "AP_APP": app})

    def layout(self):
        return {
            p["name"]: {
                e["name"]: [a["name"] for a in e["applications"]]
                for e in p["environments"]
                if e["applications"]
            }
            for p in self.fake.projects
        }

    def seed(self, project="shop", environment="prod", name="shop"):
        created = self.fake.project_create({"name": project})
        env = self.fake.environment_create(
            {"name": environment, "projectId": created["projectId"]}
        )
        self.fake.application_create(
            {
                "name": name,
                "appName": f"{name}-{environment}",
                "environmentId": env["environmentId"],
            }
        )
        self.fake.calls.clear()

    def procedures(self):
        return [c[1] for c in self.fake.calls]

    def place(self, target, ctx):
        spec = target.spec(ctx)

        return str(target.parts(spec).provisioner.locate(spec))


class DefaultMappingTest(HierarchyCase):
    def test_the_platform_project_is_the_dokploy_project(self):
        DokployTarget().deploy(self.at())

        self.assertEqual(self.layout(), {"shop": {"prod": ["shop"]}})

    def test_the_project_slug_not_the_app_names_it(self):
        DokployTarget().deploy(self.at(app="acme/storefront/web"))

        self.assertEqual(self.layout(), {"storefront": {"prod": ["shop"]}})

    def test_two_apps_of_one_platform_project_share_one_dokploy_project(self):
        DokployTarget(application="api").deploy(self.at(app="acme/shop/api"))
        DokployTarget(application="web").deploy(self.at(app="acme/shop/web"))

        self.assertEqual(self.layout(), {"shop": {"prod": ["api", "web"]}})
        self.assertEqual(len(self.fake.projects), 1)

    def test_without_the_platform_the_manifest_name_is_the_project(self):
        DokployTarget().deploy(self.ctx())

        self.assertEqual(self.layout(), {"shop": {"prod": ["shop"]}})

    def test_deploy_project_override_wins(self):
        DokployTarget(project="custom").deploy(self.at(app="acme/other/web"))

        self.assertEqual(self.layout(), {"custom": {"prod": ["shop"]}})

    def test_deploy_application_override_wins(self):
        DokployTarget(application="api").deploy(self.at())

        self.assertEqual(self.layout(), {"shop": {"prod": ["api"]}})


class EnvironmentMappingTest(HierarchyCase):
    def test_a_mapped_scope_uses_the_mapped_environment(self):
        DokployTarget(environments={"prod": "live"}).deploy(self.at(stage="prod"))

        self.assertEqual(self.layout(), {"shop": {"live": ["shop"]}})

    def test_an_unmapped_scope_keeps_its_name(self):
        DokployTarget(environments={"prod": "live"}).deploy(self.at(stage="dev"))

        self.assertEqual(self.layout(), {"shop": {"dev": ["shop"]}})

    def test_an_existing_environment_is_used_not_created(self):
        self.fake.project_create({"name": "shop"})

        DokployTarget(environments={"prod": "production"}).deploy(self.at())

        self.assertEqual(self.layout(), {"shop": {"production": ["shop"]}})
        self.assertEqual(len(self.fake.projects), 1)
        self.assertNotIn("environment.create", self.procedures())

    def test_a_missing_project_and_environment_are_created(self):
        DokployTarget(environments={"prod": "live"}).deploy(self.at())

        created = [p for p in self.procedures() if p.endswith("create")]

        self.assertEqual(
            created[:3],
            ["project.create", "environment.create", "application.create"],
        )


class ExistingApplicationTest(HierarchyCase):
    def test_an_app_under_the_old_project_is_found_and_not_moved(self):
        self.seed(project="shop")
        ctx = self.at(app="acme/platformproj/shop")

        DokployTarget().deploy(ctx)

        self.assertEqual(self.layout(), {"shop": {"prod": ["shop"]}})

        for procedure in (
            "project.create",
            "environment.create",
            "application.create",
            "application.delete",
            "project.remove",
        ):
            self.assertNotIn(procedure, self.procedures())

    def test_the_new_location_wins_when_both_hold_the_app(self):
        self.seed(project="shop")
        self.seed(project="platformproj")

        self.assertEqual(
            self.place(DokployTarget(), self.at(app="acme/platformproj/shop")),
            "platformproj/prod",
        )

    def test_an_old_app_is_found_when_the_scope_is_now_mapped(self):
        self.seed(project="shop", environment="prod")
        target = DokployTarget(environments={"prod": "production"})
        ctx = self.at(app="acme/platformproj/shop")
        spec = target.spec(ctx)

        self.assertIsNotNone(target.parts(spec).provisioner.find(spec))
        self.assertEqual(self.place(target, ctx), "shop/prod")

    def test_an_app_that_exists_nowhere_is_placed_in_the_new_location(self):
        self.assertEqual(
            self.place(DokployTarget(), self.at(app="acme/platformproj/shop")),
            "platformproj/prod",
        )


class SameResolutionTest(HierarchyCase):
    def setUp(self):
        super().setUp()
        self.seed(project="shop")
        self.old = self.at(app="acme/platformproj/shop")
        self.target = DokployTarget()

    def test_readiness_names_the_old_location(self):
        checks = {c.id: c for c in self.target.readiness(self.old)}

        self.assertIn("shop/prod/shop", checks["dokploy.application"].detail)
        self.assertNotIn("platformproj", checks["dokploy.application"].detail)

    def test_diagnose_reports_the_old_location(self):
        diagnosis = self.target.diagnose(self.old)

        self.assertEqual(diagnosis.status, "idle")
        self.assertEqual(diagnosis.details["project"], "shop")
        self.assertEqual(diagnosis.details["environment"], "prod")

    def test_rollback_deploys_on_the_old_location(self):
        self.target.deploy(replace(self.old, next_version="1.1.0"))
        self.target.deploy(replace(self.old, next_version="1.3.0"))

        self.target.rollback(replace(self.old, next_version="1.3.0"))

        self.assertTrue(self.target.verify("1.1.0", "prod"))
        self.assertEqual(self.layout(), {"shop": {"prod": ["shop"]}})

    def test_delete_removes_the_old_location_only(self):
        self.target.delete(self.old)

        self.assertEqual(self.fake.projects, [])
        self.assertEqual(self.target.diagnose(self.old).status, "missing")

    def test_a_new_scope_goes_to_the_new_project_while_the_old_one_stays(self):
        self.target.deploy(replace(self.old, stage="dev"))

        self.assertEqual(
            self.layout(),
            {"shop": {"prod": ["shop"]}, "platformproj": {"dev": ["shop"]}},
        )


if __name__ == "__main__":
    unittest.main()
