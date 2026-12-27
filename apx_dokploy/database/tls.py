"""How a public database's container starts: a certificate made inside it, and a Postgres that refuses every connection from outside without TLS."""

from __future__ import annotations

import ipaddress
import shlex
from collections.abc import Sequence

from action_platform.core.exception import DeployError

from apx_dokploy.client.abc import Record

COMMAND = "bash -c"
DIRECTORY = "/etc/postgresql-tls"
ROUTES = "/proc/net/route"
LOCAL = (
    "local all all trust",
    "host all all 127.0.0.1/32 trust",
    "host all all ::1/128 trust",
)
PRIVATE = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
SCRIPT = """\
set -euo pipefail
directory={directory}
install -d -m 0700 "$directory"
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj /CN=postgres -keyout "$directory/server.key" -out "$directory/server.crt"
printf '%s\\n' {local} > "$directory/pg_hba.conf"
{gateway}printf '%s\\n' {remote} >> "$directory/pg_hba.conf"
chmod 0600 "$directory"/*
chown -R postgres:postgres "$directory"
exec docker-entrypoint.sh postgres -c ssl=on -c "ssl_cert_file=$directory/server.crt" -c "ssl_key_file=$directory/server.key" -c "hba_file=$directory/pg_hba.conf"
"""
GATEWAY = """\
found=no
while read -r _ destination gateway _; do
  if [ "$destination" = 00000000 ] && [ "$gateway" != 00000000 ]; then
    printf 'host all all %d.%d.%d.%d/32 reject\\n' "0x${{gateway:6:2}}" "0x${{gateway:4:2}}" "0x${{gateway:2:2}}" "0x${{gateway:0:2}}" >> "$directory/pg_hba.conf"
    found=yes
  fi
done < {routes}
[ "$found" = yes ]
"""


def blocks(sources: Sequence[str]) -> list[str]:
    """The CIDR blocks a database is opened to, each one checked."""
    found = []

    for source in sources:
        try:
            found.append(str(ipaddress.ip_network(source)))
        except ValueError:
            raise DeployError(f"{source!r} is not a CIDR block") from None

    return sorted(set(found))


def script(
    sources: Sequence[str], directory: str = DIRECTORY, routes: str = ROUTES
) -> str:
    """The container's script. With `sources`, only they and the private networks are let in, and never the host's gateway: Docker's own proxy hands it as the address of clients it hides, those over IPv6 included."""
    limited = blocks(sources)
    remote = [
        f"hostssl all all {block} scram-sha-256"
        for block in ([*limited, *PRIVATE] if limited else ["all"])
    ]
    gateway = GATEWAY.format(routes=shlex.quote(routes)) if limited else ""

    return SCRIPT.format(
        directory=shlex.quote(directory),
        local=shlex.join(LOCAL),
        gateway=gateway,
        remote=shlex.join(remote),
    )


def is_configured(record: Record, script: str) -> bool:
    return record.get("command") == COMMAND and record.get("args") == [script]
