import json
import unittest

import httpx
from action_platform.core.exception import DeployError

from apx_dokploy.client.client import ApiError, Dokploy
from apx_dokploy.deploy import health, registry
from tests.transport import plug


class DokployHttpTest(unittest.TestCase):
    def setUp(self):
        self.api = Dokploy("https://dokploy.test/", "key-1")
        self.seen: list[httpx.Request] = []

    def answer(self, status: int = 200, payload=None):
        def handler(request: httpx.Request) -> httpx.Response:
            self.seen.append(request)

            return httpx.Response(status, json=payload)

        return handler

    def test_a_get_carries_the_key_and_the_query(self):
        with plug(self.answer(payload={"ok": 1})):
            result = self.api.get("project.one", projectId="p 1")

        request = self.seen[0]
        self.assertEqual(result, {"ok": 1})
        self.assertEqual(request.method, "GET")
        self.assertEqual(
            str(request.url), "https://dokploy.test/api/project.one?projectId=p+1"
        )
        self.assertEqual(request.headers["x-api-key"], "key-1")
        self.assertEqual(request.headers["accept"], "application/json")
        self.assertNotIn("content-type", request.headers)

    def test_a_post_sends_its_body_as_json(self):
        with plug(self.answer(payload=[])):
            self.api.post("application.deploy", {"applicationId": "a"})
            self.api.post("application.deploy")

        bodies = [json.loads(r.content) for r in self.seen]
        self.assertEqual(bodies, [{"applicationId": "a"}, {}])
        self.assertEqual(self.seen[0].headers["content-type"], "application/json")

    def test_an_empty_answer_is_none(self):
        with plug(lambda request: httpx.Response(200)):
            self.assertIsNone(self.api.get("x.y"))

    def test_an_error_status_raises_an_api_error_with_the_body(self):
        with plug(lambda request: httpx.Response(401, text="UNAUTHORIZED")):
            with self.assertRaises(ApiError) as caught:
                self.api.get("x.y")

        self.assertEqual(caught.exception.status, 401)
        self.assertIn("UNAUTHORIZED", str(caught.exception))
        self.assertNotIn("key-1", str(caught.exception))

    def test_a_long_error_body_is_cut(self):
        with plug(lambda request: httpx.Response(500, text="x" * 900)):
            with self.assertRaises(ApiError) as caught:
                self.api.get("x.y")

        self.assertEqual(len(caught.exception.detail), 500)

    def test_an_unreachable_host_raises_a_deploy_error(self):
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        with plug(refuse), self.assertRaisesRegex(DeployError, "unreachable"):
            self.api.get("x.y")

    def test_a_timeout_raises_a_deploy_error(self):
        def stall(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow", request=request)

        with plug(stall), self.assertRaisesRegex(DeployError, "unreachable"):
            self.api.get("x.y")


class HealthHttpTest(unittest.TestCase):
    def test_the_status_of_the_answer_is_returned(self):
        with plug(lambda request: httpx.Response(204)):
            self.assertEqual(health.get("https://app.test/up"), 204)

        with plug(lambda request: httpx.Response(503)):
            self.assertEqual(health.get("https://app.test/up"), 503)

    def test_nothing_answering_is_zero(self):
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        with plug(refuse):
            self.assertEqual(health.get("https://app.test/up"), 0)


class RegistryHttpTest(unittest.TestCase):
    def test_a_head_asks_for_manifests_with_the_authorization(self):
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)

            return httpx.Response(200)

        with plug(handler):
            status, challenge = registry._head(
                "https://r.test/v2/a/manifests/1", "Bearer t"
            )

        self.assertEqual((status, challenge), (200, ""))
        self.assertEqual(seen[0].method, "HEAD")
        self.assertEqual(seen[0].headers["authorization"], "Bearer t")
        self.assertEqual(seen[0].headers["accept"], registry.MANIFEST_TYPES)

    def test_a_refusal_hands_back_its_challenge(self):
        challenge = 'Bearer realm="https://r.test/token"'

        with plug(
            lambda r: httpx.Response(401, headers={"www-authenticate": challenge})
        ):
            self.assertEqual(
                registry._head("https://r.test/v2/a/manifests/1", None),
                (401, challenge),
            )

    def test_an_unreachable_registry_raises_a_deploy_error(self):
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        with plug(refuse), self.assertRaisesRegex(DeployError, "unreachable"):
            registry._head("https://r.test/v2/a/manifests/1", None)

    def test_the_token_is_asked_with_basic_credentials(self):
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)

            return httpx.Response(200, json={"token": "abc"})

        challenge = 'Bearer realm="https://r.test/token",service="r",scope="pull",x="1"'

        with plug(handler):
            token = registry._token(challenge, "Zm9vOmJhcg==")

        self.assertEqual(token, "abc")
        self.assertEqual(str(seen[0].url), "https://r.test/token?service=r&scope=pull")
        self.assertEqual(seen[0].headers["authorization"], "Basic Zm9vOmJhcg==")

    def test_a_refused_token_names_the_credentials(self):
        with plug(lambda r: httpx.Response(403)):
            with self.assertRaisesRegex(registry.RegistryDenied, r"refused \(403\)"):
                registry._token('Bearer realm="https://r.test/token"', None)


if __name__ == "__main__":
    unittest.main()
