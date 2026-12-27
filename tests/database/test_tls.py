import os
import stat
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from apx_dokploy.database.tls import script

ROUTES = """\
Iface\tDestination\tGateway \tFlags
eth1\t00000000\t010012AC\t0003
eth0\t0000000A\t00000000\t0001
"""
LOCAL = [
    "local all all trust",
    "host all all 127.0.0.1/32 trust",
    "host all all ::1/128 trust",
]


class ScriptTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.directory = self.root / "tls"
        self.routes = self.root / "route"
        self.routes.write_text(ROUTES)
        self.stub("chown", "exit 0")
        self.stub("docker-entrypoint.sh", 'printf "%s\\n" "$@"')

    def stub(self, name, body):
        held = self.root / "bin"
        held.mkdir(exist_ok=True)
        (held / name).write_text(f"#!/bin/sh\n{body}\n")
        (held / name).chmod(0o755)

    def start(self, *sources, gateway=False):
        text = script(sources, gateway, str(self.directory), str(self.routes))

        return subprocess.run(
            ["bash", "-c", text],
            env={**os.environ, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}"},
            capture_output=True,
            text=True,
        )

    def rules(self):
        return (self.directory / "pg_hba.conf").read_text().splitlines()

    def test_postgres_starts_with_the_certificate_and_the_rules(self):
        done = self.start()

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(
            done.stdout.split(),
            [
                "postgres",
                "-c",
                "ssl=on",
                "-c",
                f"ssl_cert_file={self.directory}/server.crt",
                "-c",
                f"ssl_key_file={self.directory}/server.key",
                "-c",
                f"hba_file={self.directory}/pg_hba.conf",
            ],
        )
        self.assertIn("PRIVATE KEY", (self.directory / "server.key").read_text())
        self.assertIn("CERTIFICATE", (self.directory / "server.crt").read_text())

    def test_nobody_else_reads_the_key(self):
        self.start()

        self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), 0o700)
        self.assertEqual(
            stat.S_IMODE((self.directory / "server.key").stat().st_mode), 0o600
        )

    def test_any_address_is_let_in_with_tls_only(self):
        self.start()

        self.assertEqual(self.rules(), [*LOCAL, "hostssl all all all scram-sha-256"])

    def test_sources_are_let_in_and_the_hosts_gateway_is_not(self):
        done = self.start("198.51.100.4/32", "2001:db8::/48")

        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(
            self.rules(),
            [
                *LOCAL,
                "host all all 172.18.0.1/32 reject",
                "hostssl all all 198.51.100.4/32 scram-sha-256",
                "hostssl all all 2001:db8::/48 scram-sha-256",
                "hostssl all all 10.0.0.0/8 scram-sha-256",
                "hostssl all all 172.16.0.0/12 scram-sha-256",
                "hostssl all all 192.168.0.0/16 scram-sha-256",
            ],
        )

    def test_the_hosts_gateway_is_let_in_with_tls_when_asked(self):
        self.start("198.51.100.4/32", gateway=True)

        self.assertEqual(self.rules()[3], "hostssl all all 172.18.0.1/32 scram-sha-256")
        self.assertNotIn("reject", " ".join(self.rules()))

    def test_it_does_not_start_when_a_step_fails(self):
        for name in ("openssl", "chown"):
            self.stub(name, "exit 1")
            done = self.start()

            self.assertNotEqual(done.returncode, 0)
            self.assertEqual(done.stdout, "")
            (self.root / "bin" / name).unlink()

    def test_it_does_not_start_limited_without_knowing_the_gateway(self):
        self.stub("chown", "exit 0")
        self.routes.write_text(ROUTES.splitlines()[0] + "\n")

        done = self.start("198.51.100.4/32")

        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, "")


if __name__ == "__main__":
    unittest.main()
