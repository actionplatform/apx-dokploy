from contextlib import contextmanager
from dataclasses import replace
from itertools import count
from unittest import mock

from action_platform.abc.network import Origin
from action_platform.core.exception import DeployError
from action_platform.database_provider import DatabaseProviderError

from apx_dokploy.client.client import ApiError
from apx_dokploy.database import public
from apx_dokploy.database.abc import Probe
from apx_dokploy.database.public import PORTS
from tests.database.case import PASSWORD, SPEC, DatabaseCase

PUBLIC = replace(SPEC, access="public")
ADDRESS = "8.8.8.8"
ZONE = "2001:db8::1%x\nhost all all all trust\n#"
HERE = Origin(network="dokploy:d.test")


class StubProbe(Probe):
    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []

    def ask(self, host, port, seconds):
        self.asked.append((host, port))

        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


class PublicCase(DatabaseCase):
    def setUp(self):
        super().setUp()
        self.fake.ip = ADDRESS
        self._patch(public, "CONTAINER_PAUSE", 0)
        self.answer("tls")

    def answer(self, *answers):
        self.provider.probe = StubProbe(*answers)

    def record(self, info):
        return self.fake._postgres(info.external_ref)

    def script(self, info):
        return self.record(info)["args"][0]

    def container(self, info):
        """The script of the container that runs, whatever Dokploy has saved."""
        return self.fake.containers[self.record(info)["appName"]][0]

    @contextmanager
    def outage(self, start, end, applied):
        """The calls from `start` to before `end` fail, after they took effect when `applied`."""
        send = self.fake.send
        calls = count()

        def cut(*args):
            fails = start <= next(calls) < end

            if not fails or applied:
                answer = send(*args)

            if fails:
                raise DeployError("unreachable")

            return answer

        with mock.patch.object(self.fake, "send", cut):
            yield calls


class ReachTest(PublicCase):
    def test_a_private_one_is_reached_from_the_same_instance_only(self):
        self.assertTrue(self.provider.reach("private", HERE).ok)

        for network in ("", "dokploy:other.test", "aws:vpc-1"):
            reach = self.provider.reach("private", Origin(network=network))

            self.assertFalse(reach.ok)
            self.assertIn("same Dokploy instance", reach.detail)

    def test_a_public_one_is_always_reached(self):
        self.assertTrue(self.provider.reach("public", Origin()).ok)

    def test_private_is_preferred_while_every_app_is_on_the_instance(self):
        self.assertEqual(self.provider.preferred([HERE]), "private")
        self.assertEqual(self.provider.preferred([HERE, Origin()]), "public")


class PrivateTest(PublicCase):
    def test_nothing_of_a_public_one_is_asked(self):
        info = self.provider.ensure(SPEC)
        self.provider.status(SPEC)
        self.provider.ensure(SPEC)

        self.assertEqual((info.host, info.port), ("api-dev-db-x1y2z3", 5432))
        self.assertFalse(info.tls)
        self.assertNotIn("args", self.record(info))
        self.assertEqual(self.provider.probe.asked, [])
        self.assertEqual(
            self.written()[-2:],
            ["postgres.create", "postgres.deploy"],
        )


class EnsureTest(PublicCase):
    def test_it_is_ready_on_the_external_port_once_tls_answers(self):
        info = self.provider.ensure(PUBLIC)
        port = self.record(info)["externalPort"]

        self.assertEqual((info.state, info.detail), ("ready", ""))
        self.assertEqual((info.host, info.port, info.tls), (ADDRESS, port, True))
        self.assertIn(port, PORTS)
        self.assertEqual(self.provider.probe.asked, [(ADDRESS, port)])
        self.assertTrue(
            self.provider.url(PUBLIC, info).endswith(
                f"@{ADDRESS}:{port}/shop_dev?sslmode=require"
            )
        )

    def test_tls_is_configured_before_the_port_and_deployed_once(self):
        self.provider.ensure(PUBLIC)

        self.assertEqual(
            self.written()[-3:],
            ["postgres.create", "postgres.update", "postgres.saveExternalPort"],
        )

    def test_a_dokploy_that_saves_the_port_without_deploying_is_asked_to(self):
        def save(body):
            self.fake._postgres(body["postgresId"])["externalPort"] = body[
                "externalPort"
            ]

        with mock.patch.object(self.fake, "postgres_saveExternalPort", save):
            self.assertEqual(self.provider.ensure(PUBLIC).state, "ready")

        self.assertEqual(self.written()[-1], "postgres.deploy")

    def test_again_changes_nothing(self):
        info = self.provider.ensure(PUBLIC)
        self.fake.calls.clear()

        self.assertEqual(self.provider.ensure(PUBLIC), info)
        self.assertEqual(self.written(), [])

    def test_a_running_deployment_is_pending_and_not_probed(self):
        self.fake.deploy_ends = "running"

        self.assertEqual(self.provider.ensure(PUBLIC).state, "pending")
        self.assertEqual(self.provider.ensure(PUBLIC).state, "pending")
        self.assertEqual(self.written().count("postgres.saveExternalPort"), 1)
        self.assertEqual(self.provider.probe.asked, [])

    def test_no_answer_names_the_port_and_is_asked_again(self):
        self.answer("none", "tls")

        info = self.provider.ensure(PUBLIC)

        self.assertEqual((info.state, info.tls), ("error", False))
        self.assertIn(f"open TCP port {info.port}", info.detail)

        self.fake.calls.clear()
        again = self.provider.ensure(replace(PUBLIC, external_ref=info.external_ref))

        self.assertEqual((again.state, again.port), ("ready", info.port))
        self.assertEqual(self.written(), [])

    def test_plaintext_closes_the_port(self):
        self.answer("plaintext", "none")

        info = self.provider.ensure(PUBLIC)

        self.assertEqual((info.state, info.tls), ("error", False))
        self.assertIn("without TLS", info.detail)
        self.assertEqual(self.record(info)["externalPort"], 0)
        self.assertNotIn("postgres.stop", self.written())

    def test_a_port_that_still_answers_stops_the_database(self):
        self.answer("plaintext")

        info = self.provider.ensure(PUBLIC)

        self.assertEqual(info.state, "error")
        self.assertEqual(self.record(info)["applicationStatus"], "idle")

    def test_a_port_that_cannot_be_closed_is_said_loudly(self):
        self.answer("plaintext")

        with self.refusing("postgres_stop", ApiError(500, "no docker")):
            info = self.provider.ensure(PUBLIC)

        self.assertEqual(info.state, "error")
        self.assertIn("may be open without TLS", info.detail)
        self.assertIn("no docker", info.detail)

    def test_a_close_that_dokploy_does_not_answer_still_stops_the_database(self):
        info = self.provider.ensure(PUBLIC)
        self.answer("plaintext")
        close = self.refusing("postgres_saveExternalPort", DeployError("unreachable"))
        one = self.fake.postgres_one
        reads = count()

        def read(query):
            if next(reads) > 1:
                raise DeployError("unreachable")

            return one(query)

        with close, mock.patch.object(self.fake, "postgres_one", read):
            again = self.provider.ensure(replace(PUBLIC, external_ref="db1"))

        self.assertEqual(again.state, "error")
        self.assertEqual(self.written()[-1], "postgres.stop")
        self.assertEqual(self.fake.containers, {})
        self.assertIsNotNone(info)

    def test_a_closed_port_is_not_published_again(self):
        self.answer("plaintext", "none")
        info = self.provider.ensure(PUBLIC)
        self.answer("tls")
        self.fake.calls.clear()

        for ask in (self.provider.ensure, self.provider.status):
            again = ask(PUBLIC)

            self.assertEqual((again.state, again.detail), ("error", info.detail))

        self.assertEqual(self.written(), [])
        self.assertEqual(self.provider.probe.asked, [])
        self.assertTrue(
            self.record(info)["description"].startswith("Managed by Action Platform [")
        )

    def test_a_closed_port_is_published_again_with_another_configuration(self):
        self.answer("plaintext", "none")
        self.provider.ensure(PUBLIC)
        self.answer("tls")

        info = self.provider.ensure(replace(PUBLIC, sources=("198.51.100.4/32",)))

        self.assertEqual(info.state, "ready")
        self.assertEqual(self.record(info)["description"], "Managed by Action Platform")

    def test_a_close_interrupted_at_any_call_never_publishes_again(self):
        for start in range(20):
            for applied in (False, True):
                self.fake.projects.clear()
                self.fake.containers.clear()
                self.answer("tls")
                self.provider.ensure(PUBLIC)
                self.answer("plaintext", "none")

                with self.outage(start, 99, applied):
                    try:
                        self.provider.ensure(PUBLIC)
                    except DatabaseProviderError:
                        pass

                self.answer("plaintext", "none")
                info = self.provider.ensure(PUBLIC)

                self.assertEqual(info.state, "error", (start, applied))
                self.assertEqual(self.record(info)["externalPort"], 0)

                self.answer("tls")

                self.assertEqual(self.provider.ensure(PUBLIC).state, "error")

    def test_a_taken_port_is_replaced(self):
        self.fake.used_ports = {20001}

        with mock.patch(
            "apx_dokploy.database.public.random.sample", return_value=[20001, 20002]
        ):
            info = self.provider.ensure(PUBLIC)

        self.assertEqual((info.state, info.port), ("ready", 20002))

    def test_a_port_taken_when_the_container_starts_is_replaced(self):
        save = self.fake.postgres_saveExternalPort
        ports = []

        def start(body):
            ports.append(body["externalPort"])
            save(body)

            if len(ports) == 1:
                self.fake._postgres(body["postgresId"])["applicationStatus"] = "error"

                raise ApiError(500, "Bind failed: port is already allocated")

        with mock.patch.object(self.fake, "postgres_saveExternalPort", start):
            info = self.provider.ensure(PUBLIC)

        self.assertEqual((info.state, info.port), ("ready", ports[1]))

    def test_no_free_port_is_an_error(self):
        self.fake.used_ports = set(PORTS)

        info = self.provider.ensure(PUBLIC)

        self.assertEqual(info.state, "error")
        self.assertIn("no free external port", info.detail)

    def test_a_failed_deployment_keeps_its_port_and_is_retried(self):
        self.fake.deploy_ends = "error"
        info = self.provider.ensure(PUBLIC)

        self.assertEqual(info.state, "error")
        self.assertEqual(self.provider.probe.asked, [])

        self.fake.deploy_ends = "done"
        again = self.provider.ensure(PUBLIC)

        self.assertEqual((again.state, again.port), ("ready", info.port))
        self.assertEqual(self.written().count("postgres.create"), 1)

    def test_a_save_that_never_happened_is_an_error_and_not_probed(self):
        with self.refusing("postgres_saveExternalPort", DeployError("timed out")):
            info = self.provider.ensure(PUBLIC)

        self.assertEqual((info.state, info.detail), ("error", "timed out"))
        self.assertEqual(self.provider.probe.asked, [])

    def test_a_dokploy_without_container_arguments_publishes_nothing(self):
        self.fake.keeps_args = False

        info = self.provider.ensure(PUBLIC)

        self.assertEqual(info.state, "error")
        self.assertIn("update Dokploy", info.detail)
        self.assertNotIn("postgres.saveExternalPort", self.written())
        self.assertNotIn("postgres.deploy", self.written())

    def test_the_address_is_the_remote_servers(self):
        info = self.provider.ensure(PUBLIC)
        self.record(info).update(serverId="s1", server={"ipAddress": "198.51.100.4"})

        self.assertEqual(self.provider.ensure(PUBLIC).host, "198.51.100.4")

    def test_an_instance_without_a_public_address_answers_on_its_url(self):
        for address in ("", "10.0.0.4"):
            self.fake.ip = address

            self.assertEqual(self.provider.ensure(PUBLIC).host, "d.test")

    def test_an_ipv6_address_is_bracketed_in_the_url(self):
        self.fake.ip = "2606:4700::7"

        info = self.provider.ensure(PUBLIC)

        self.assertEqual(info.host, "2606:4700::7")
        self.assertIn("@[2606:4700::7]:", self.provider.url(PUBLIC, info))

    def test_other_credentials_are_left_alone(self):
        self.provider.ensure(PUBLIC)
        self.fake.calls.clear()

        info = self.provider.ensure(replace(PUBLIC, password="another-one"))

        self.assertEqual(info.state, "error")
        self.assertEqual(self.written(), [])


class SourcesTest(PublicCase):
    def test_only_the_sources_and_the_private_networks_are_let_in(self):
        script = self.script(
            self.provider.ensure(replace(PUBLIC, sources=("198.51.100.4/32",)))
        )

        self.assertIn("hostssl all all 198.51.100.4/32 scram-sha-256", script)
        self.assertNotIn("hostssl all all all", script)

    def test_new_sources_are_deployed_on_the_same_port(self):
        info = self.provider.ensure(PUBLIC)
        self.fake.calls.clear()

        again = self.provider.ensure(replace(PUBLIC, sources=("198.51.100.4/32",)))

        self.assertEqual(again, info)
        self.assertEqual(self.written(), ["postgres.update", "postgres.deploy"])

    def test_an_outage_at_any_call_never_leaves_the_earlier_rules(self):
        limited = replace(PUBLIC, sources=("198.51.100.4/32",))

        for start in range(20):
            for end in (start + 1, start + 2, 99):
                for applied in (False, True):
                    self.fake.projects.clear()
                    self.provider.ensure(PUBLIC)

                    with self.outage(start, end, applied):
                        try:
                            info = self.provider.ensure(limited)
                        except DatabaseProviderError:
                            info = None

                    if info is not None and info.state == "ready":
                        self.assertIn("198.51.100.4", self.container(info))

                    info = self.provider.ensure(limited)

                    self.assertEqual(info.state, "ready", (start, end, applied))
                    self.assertIn("198.51.100.4", self.container(info))

    def test_a_container_of_other_rules_is_not_ready_and_is_deployed_again(self):
        info = self.provider.ensure(PUBLIC)
        self.fake.containers[self.record(info)["appName"]] = ["earlier"]

        stale = self.provider.ensure(PUBLIC)

        self.assertEqual(stale.state, "error")
        self.assertIn("does not run", stale.detail)
        self.assertEqual(self.provider.ensure(PUBLIC).state, "ready")

    def test_no_container_listed_restarts_nothing(self):
        info = self.provider.ensure(PUBLIC)
        running = dict(self.fake.containers)
        self.fake.containers.clear()
        self.fake.calls.clear()

        self.assertEqual(self.provider.ensure(PUBLIC).state, "error")

        self.fake.containers.update(running)

        self.assertEqual(self.provider.ensure(PUBLIC), info)
        self.assertEqual(self.written(), [])

    def test_the_databases_own_address_lets_the_gateway_in_with_tls(self):
        info = self.provider.ensure(replace(PUBLIC, sources=("198.51.100.4/32",)))

        self.assertIn("/32 reject", self.script(info))

        self.provider.ensure(replace(PUBLIC, sources=(f"{ADDRESS}/32",)))

        self.assertNotIn("reject", self.script(info))
        self.assertIn("hostssl all all %d.%d.%d.%d/32", self.script(info))

    def test_an_invalid_source_is_refused_before_any_call(self):
        for source in ("198.51.100.4/24", "0.0.0.0/0' ; id #", "", ZONE):
            with self.assertRaisesRegex(DatabaseProviderError, "not a CIDR block"):
                self.provider.ensure(replace(PUBLIC, sources=(source,)))

        self.assertEqual(self.fake.calls, [])


class NarrowTest(PublicCase):
    LIMITED = replace(PUBLIC, sources=("198.51.100.4/32",))

    def test_an_early_database_is_closed_to_the_fixed_addresses(self):
        info = self.provider.ensure(PUBLIC)
        self.fake.calls.clear()

        narrowed = self.provider.narrow(
            replace(self.LIMITED, external_ref=info.external_ref)
        )

        self.assertEqual(narrowed, info)
        self.assertEqual(self.written(), ["postgres.update", "postgres.deploy"])
        self.assertNotIn("hostssl all all all", self.container(info))

    def test_again_deploys_nothing(self):
        self.provider.ensure(PUBLIC)
        self.provider.narrow(self.LIMITED)
        self.fake.calls.clear()

        self.assertEqual(self.provider.narrow(self.LIMITED).state, "ready")
        self.assertEqual(self.written(), [])

    def test_a_missing_one_is_an_error_and_not_created(self):
        self.assertEqual(self.provider.narrow(self.LIMITED).state, "error")
        self.assertEqual(self.written(), [])

    def test_other_credentials_are_left_alone(self):
        self.provider.ensure(PUBLIC)
        self.fake.calls.clear()

        info = self.provider.narrow(replace(self.LIMITED, password="another-one"))

        self.assertEqual(info.state, "error")
        self.assertEqual(self.written(), [])

    def test_a_private_one_or_no_address_closes_nothing(self):
        self.assertIsNone(
            self.provider.narrow(replace(SPEC, sources=("198.51.100.4/32",)))
        )
        self.assertIsNone(self.provider.narrow(PUBLIC))
        self.assertEqual(self.fake.calls, [])


class SecretsTest(PublicCase):
    def test_the_script_holds_no_credential(self):
        spec = replace(PUBLIC, name="n4me", username="us3r")
        script = self.script(self.provider.ensure(spec))

        for secret in ("n4me", "us3r", PASSWORD, "good"):
            self.assertNotIn(secret, script)

    def test_a_failure_carries_no_credential(self):
        error = ApiError(500, f"refused {PASSWORD} for good")

        for procedure in ("postgres_update", "postgres_saveExternalPort"):
            with self.refusing(procedure, error):
                info = self.provider.ensure(PUBLIC)

            self.assertIn("refused", info.detail)
            self.assertNotIn(PASSWORD, info.detail)
            self.assertNotIn("good", info.detail)


class StatusTest(PublicCase):
    def test_it_is_ready_only_while_tls_answers(self):
        created = self.provider.ensure(PUBLIC)

        self.assertEqual(self.provider.status(PUBLIC), created)

        for answer in ("none", "plaintext"):
            self.answer(answer)
            self.fake.calls.clear()
            info = self.provider.status(PUBLIC)

            self.assertEqual((info.state, info.tls), ("error", False))
            self.assertEqual(self.written(), [])

    def test_changed_rules_stay_ready_and_are_said_until_they_are_applied(self):
        created = self.provider.ensure(PUBLIC)
        limited = replace(PUBLIC, sources=("198.51.100.4/32",))
        self.fake.calls.clear()

        info = self.provider.status(limited)

        self.assertIn("rules it was created with", info.detail)
        self.assertEqual(replace(info, detail=""), created)
        self.assertEqual(self.written(), [])

        self.answer("plaintext")

        self.assertEqual(self.provider.status(limited).state, "error")

        self.answer("tls")
        self.provider.ensure(limited)

        self.assertEqual(self.provider.status(limited), created)

    def test_a_closed_port_is_said_whatever_the_sources(self):
        self.answer("plaintext", "none")
        closed = self.provider.ensure(PUBLIC)

        info = self.provider.status(replace(PUBLIC, sources=("198.51.100.4/32",)))

        self.assertEqual((info.state, info.detail), ("error", closed.detail))

    def test_no_container_yet_is_pending_and_not_probed(self):
        self.provider.ensure(PUBLIC)
        self.fake.containers.clear()
        self.answer("none")

        info = self.provider.status(PUBLIC)

        self.assertEqual((info.state, info.detail), ("pending", ""))
        self.assertEqual(self.provider.probe.asked, [])

    def test_one_without_a_port_is_an_error(self):
        self.record(self.provider.ensure(PUBLIC))["externalPort"] = None

        self.assertIn("no external port", self.provider.status(PUBLIC).detail)

    def test_a_deployment_that_runs_is_pending(self):
        self.record(self.provider.ensure(PUBLIC))["applicationStatus"] = "running"

        self.assertEqual(self.provider.status(PUBLIC).state, "pending")


class DeleteTest(PublicCase):
    def test_the_service_goes_with_its_port_and_its_volume(self):
        info = self.provider.ensure(PUBLIC)

        self.provider.delete(replace(PUBLIC, external_ref=info.external_ref))

        self.assertEqual(self.databases(), {})
        self.assertEqual(self.fake.volumes, set())
        self.assertEqual(
            self.written()[-2:], ["postgres.remove", "dockerVolume.removeVolume"]
        )
