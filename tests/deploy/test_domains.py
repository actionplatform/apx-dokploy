"""The manual domains the platform hands a deploy: created on the application, secured once their record reaches the server, answered as bindings."""

from __future__ import annotations

from apx_dokploy.client.client import ApiError
from apx_dokploy.deploy.target import DokployTarget
from tests.deploy.test_target import TargetCase

HOSTNAME = "api.example.com"
SERVER = "203.0.113.7"
GENERATED = "http://shop-prod-x1y2z3-1a2b3c-203-0-113-7.traefik.me"


class BindTest(TargetCase):
    def handed(self, *hostnames, bind_only=False, **kwargs):
        ctx = self.ctx(**kwargs)
        ctx.hostnames = hostnames
        ctx.bind_only = bind_only

        return ctx

    def calls(self, procedure):
        return [c[2] for c in self.fake.calls if c[1] == procedure]

    def domain(self, hostname=HOSTNAME):
        return next(d for d in self.fake.domains["ashop-prod"] if d["host"] == hostname)

    def test_a_handed_hostname_is_created_and_waits_for_its_record(self):
        result = DokployTarget(port=9000).deploy(self.handed(HOSTNAME))

        (row,) = result.domains
        self.assertTrue(result.ok, result.error)
        self.assertEqual(row["hostname"], HOSTNAME)
        self.assertEqual(row["state"], "pending")
        self.assertEqual(row["target"], SERVER)
        self.assertIn(SERVER, row["detail"])
        self.assertEqual(self.domain()["port"], 9000)
        self.assertFalse(self.domain()["https"])
        self.assertEqual(self.calls("domain.validateDomain"), [])

    def test_a_hostname_that_reaches_the_server_gets_its_certificate(self):
        target = DokployTarget()
        target.deploy(self.handed(HOSTNAME))
        self.fake.resolves[HOSTNAME] = SERVER

        result = target.deploy(self.handed(HOSTNAME, version="1.3.0"))

        (row,) = result.domains
        self.assertEqual((row["state"], row["target"]), ("active", SERVER))
        self.assertTrue(self.domain()["https"])
        self.assertEqual(self.domain()["certificateType"], "letsencrypt")

    def test_a_bound_hostname_is_left_alone(self):
        target = DokployTarget()
        self.fake.resolves[HOSTNAME] = SERVER
        target.deploy(self.handed(HOSTNAME))
        target.deploy(self.handed(HOSTNAME))
        self.fake.calls.clear()

        result = target.deploy(self.handed(HOSTNAME, version="1.3.0"))

        self.assertEqual(result.domains[0]["state"], "active")
        self.assertEqual(self.calls("domain.create"), [])
        self.assertEqual(self.calls("domain.update"), [])

    def test_a_record_elsewhere_keeps_the_hostname_pending(self):
        target = DokployTarget()
        target.deploy(self.handed(HOSTNAME))
        self.fake.resolves[HOSTNAME] = "198.51.100.1"

        result = target.deploy(self.handed(HOSTNAME))

        self.assertEqual(result.domains[0]["state"], "pending")
        self.assertIn("198.51.100.1", result.domains[0]["detail"])
        self.assertFalse(self.domain()["https"])

    def test_the_url_stays_the_address_of_the_application(self):
        target = DokployTarget()
        self.fake.resolves[HOSTNAME] = SERVER
        first = target.deploy(self.handed(HOSTNAME))
        second = target.deploy(self.handed(HOSTNAME))

        self.assertEqual(first.url, GENERATED)
        self.assertEqual(second.url, GENERATED)
        self.assertEqual(target.url("1.2.0", "prod"), GENERATED)
        self.assertEqual(len(self.calls("domain.generateDomain")), 1)

    def test_a_handed_hostname_sits_next_to_the_configured_one(self):
        target = DokployTarget(domains={"prod": "shop.example.com"})

        result = target.deploy(self.handed(HOSTNAME))

        hosts = [d["host"] for d in self.fake.domains["ashop-prod"]]
        self.assertEqual(hosts, ["shop.example.com", HOSTNAME])
        self.assertEqual(result.url, "https://shop.example.com")

    def test_a_hostname_configured_and_handed_is_created_once(self):
        target = DokployTarget(domains={"prod": HOSTNAME})

        result = target.deploy(self.handed(HOSTNAME))

        self.assertEqual(len(self.calls("domain.create")), 1)
        self.assertEqual(result.url, f"https://{HOSTNAME}")
        self.assertEqual(result.domains[0]["state"], "active")

    def test_a_bind_retry_answers_without_deploying(self):
        target = DokployTarget()
        target.deploy(self.handed(HOSTNAME))
        self.fake.resolves[HOSTNAME] = SERVER
        self.fake.calls.clear()

        result = target.deploy(self.handed(HOSTNAME, bind_only=True))

        self.assertTrue(result.ok)
        self.assertEqual(result.url, GENERATED)
        self.assertEqual(result.domains[0]["state"], "active")
        self.assertEqual(self.calls("application.deploy"), [])

    def test_a_bind_retry_of_a_version_that_does_not_run_deploys_it(self):
        target = DokployTarget()
        target.deploy(self.handed(HOSTNAME))
        self.fake.calls.clear()

        target.deploy(self.handed(HOSTNAME, version="1.3.0", bind_only=True))

        self.assertEqual(len(self.calls("application.deploy")), 1)

    def test_a_refused_hostname_is_reported_and_the_deploy_stands(self):
        create = self.fake.domain_create

        def refuse(body):
            if body["host"] == HOSTNAME:
                raise ApiError(400, "domain not allowed")

            return create(body)

        self.fake.domain_create = refuse

        result = DokployTarget().deploy(self.handed(HOSTNAME, "www.example.com"))

        self.assertTrue(result.ok, result.error)
        self.assertEqual([d["state"] for d in result.domains], ["failed", "pending"])
        self.assertIn("domain not allowed", result.domains[0]["detail"])

    def test_a_worker_gets_no_domain(self):
        result = DokployTarget(health="").deploy(self.handed(HOSTNAME))

        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.calls("domain.create"), [])
        self.assertEqual(result.domains[0]["state"], "failed")

    def test_no_hostname_answers_no_binding(self):
        result = DokployTarget().deploy(self.ctx())

        self.assertEqual(result.domains, [])
        self.assertEqual(self.calls("settings.getIp"), [])
