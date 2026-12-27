"""The proxy options of a scope on the application's own Traefik file: applied on every deploy, undone when cleared, never on what others share."""

from __future__ import annotations

from types import SimpleNamespace

import yaml

from apx_dokploy.client.client import ApiError
from apx_dokploy.compose.target import DokployComposeTarget
from apx_dokploy.deploy.target import DokployTarget
from tests.deploy.test_target import TargetCase

APP = "shop-prod-x1y2z3"
HOSTNAME = "api.example.com"


def proxy(protocol="", connect_timeout=0, response_timeout=0):
    return SimpleNamespace(
        protocol=protocol,
        connect_timeout=connect_timeout,
        response_timeout=response_timeout,
    )


class ProxyTest(TargetCase):
    def deploy(self, options=None, *hostnames, bind_only=False):
        ctx = self.ctx()
        ctx.proxy = options
        ctx.hostnames = hostnames
        ctx.bind_only = bind_only

        return DokployTarget().deploy(ctx)

    def http(self):
        return yaml.safe_load(self.fake.traefik[APP])["http"]

    def balancers(self):
        return [s["loadBalancer"] for s in self.http()["services"].values()]

    def urls(self):
        return [b["servers"][0]["url"] for b in self.balancers()]

    def written(self):
        return [c for c in self.fake.calls if c[1] == "application.updateTraefikConfig"]

    def test_h2c_reaches_every_domain_of_the_application(self):
        result = self.deploy(proxy("h2c"), HOSTNAME)

        self.assertTrue(result.ok, result.error)
        self.assertEqual(self.urls(), [f"h2c://{APP}:8000"] * 2)

    def test_timeouts_go_on_a_transport_of_the_application(self):
        self.deploy(proxy(connect_timeout=5, response_timeout=120))

        (balancer,) = self.balancers()
        transport = self.http()["serversTransports"][balancer["serversTransport"]]

        self.assertEqual(self.urls(), [f"http://{APP}:8000"])
        self.assertEqual(
            transport["forwardingTimeouts"],
            {"dialTimeout": "5s", "responseHeaderTimeout": "120s"},
        )

    def test_the_same_options_are_written_once(self):
        self.deploy(proxy("h2c"))
        self.deploy(proxy("h2c"))

        self.assertEqual(len(self.written()), 1)

    def test_a_route_dokploy_wrote_again_gets_them_back(self):
        self.deploy(proxy("h2c"), HOSTNAME)
        self.fake.resolves[HOSTNAME] = "203.0.113.7"

        result = self.deploy(proxy("h2c"), HOSTNAME, bind_only=True)

        self.assertEqual(result.domains[0]["state"], "active")
        self.assertEqual(self.urls(), [f"h2c://{APP}:8000"] * 2)

    def test_cleared_options_are_undone(self):
        self.deploy(proxy("h2c", 5, 9))
        self.deploy(proxy())

        (balancer,) = self.balancers()
        self.assertEqual(self.urls(), [f"http://{APP}:8000"])
        self.assertNotIn("serversTransport", balancer)
        self.assertNotIn("serversTransports", self.http())

    def test_what_a_person_wrote_stays_when_the_scope_sets_nothing(self):
        self.deploy()
        by_hand = self.fake.traefik[APP].replace("http://", "h2c://")
        self.fake.traefik[APP] = by_hand

        self.deploy(proxy())
        self.deploy()

        self.assertEqual(self.fake.traefik[APP], by_hand)
        self.assertEqual(self.written(), [])

    def test_a_refused_write_fails_the_deploy_with_the_reason(self):
        self._refuse("application_updateTraefikConfig")

        result = self.deploy(proxy("h2c"))

        self.assertFalse(result.ok)
        self.assertIn("proxy options", result.error)
        self.assertIn("403", result.error)

    def test_an_unreadable_route_does_not_matter_when_nothing_is_set(self):
        self._refuse("application_readTraefikConfig")

        self.assertTrue(self.deploy(proxy()).ok)

    def test_nothing_shared_is_read_or_written(self):
        self.deploy(proxy("h2c", 5, 9), HOSTNAME)

        shared = [c[1] for c in self.fake.calls if "raefik" in c[1]]
        self.assertEqual(
            set(shared),
            {"application.readTraefikConfig", "application.updateTraefikConfig"},
        )

    def test_a_compose_service_does_not_claim_them(self):
        self.assertFalse(getattr(DokployComposeTarget, "proxy_options", None))

    def _refuse(self, procedure):
        def refused(_):
            raise ApiError(403, "FORBIDDEN")

        self._patch(self.fake, procedure, refused)
