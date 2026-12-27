import socket
import threading
import unittest
from unittest import mock

from action_platform.core.exception import DeployError
from action_platform.core.security import destination
from action_platform.core.security.destination import NetworkPolicy

from apx_dokploy.database import probe
from apx_dokploy.database.probe import SSL_REQUEST, PostgresProbe, startup

NO_ENTRY = b"E\0\0\0\x20SFATAL\0C28000\0Mno pg_hba.conf entry\0\0"
STARTING = b"E\0\0\0\x20SFATAL\0C57P03\0Mthe database system is starting up\0\0"
PASSWORD_ASKED = b"R\0\0\0\x08\0\0\0\x03"


class Server:
    """Answers each connection with the next of `answers`, the last one for good."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.received = []
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return

            with client:
                self.received.append(client.recv(1024))
                last = len(self.answers) == 1
                client.sendall(self.answers[0] if last else self.answers.pop(0))


class ProbeTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(probe, "PAUSE", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def ask(self, *answers, seconds=0):
        self.server = Server(*answers)
        self.addCleanup(self.server.listener.close)

        return PostgresProbe().ask("127.0.0.1", self.server.port, seconds)

    def test_tls_with_plaintext_refused(self):
        self.assertEqual(self.ask(b"S", NO_ENTRY), "tls")
        self.assertEqual(self.server.received, [SSL_REQUEST, startup()])
        self.assertEqual(SSL_REQUEST, b"\0\0\0\x08\x04\xd2\x16\x2f")

    def test_a_server_without_tls(self):
        self.assertEqual(self.ask(b"N"), "plaintext")

    def test_a_server_that_takes_both(self):
        self.assertEqual(self.ask(b"S", PASSWORD_ASKED), "plaintext")

    def test_a_server_that_starts_is_asked_again(self):
        self.assertEqual(
            self.ask(b"", b"S", STARTING, b"S", NO_ENTRY, seconds=5), "tls"
        )

    def test_a_plaintext_session_without_an_answer_proves_nothing(self):
        self.assertEqual(self.ask(b"S", b""), "none")
        self.assertEqual(self.ask(b"S", b"", b"S", NO_ENTRY, seconds=5), "tls")

    def test_silence_is_none(self):
        self.assertEqual(self.ask(b""), "none")
        self.server.listener.close()
        self.assertEqual(PostgresProbe().ask("127.0.0.1", self.server.port, 0), "none")

    def test_the_platform_reaches_no_private_address(self):
        policy = [NetworkPolicy(enforce=True)]

        with (
            mock.patch.object(destination, "POLICY", policy),
            self.assertRaisesRegex(DeployError, "private or internal"),
        ):
            self.ask(b"S")


if __name__ == "__main__":
    unittest.main()
