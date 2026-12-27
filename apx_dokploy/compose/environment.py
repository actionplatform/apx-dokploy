"""The compose's environment read, and the image references in it moved to a release."""

from __future__ import annotations

import re

from action_platform.core.exception import DeployError

LINE = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)")


def values(env: str) -> dict[str, str]:
    found = {}

    for line in env.splitlines():
        match = LINE.match(line)

        if match:
            found[match.group(1)] = match.group(2).strip().strip("\"'")

    return found


def repository_of(reference: str) -> str:
    """An image reference without its tag and digest."""
    head, slash, last = reference.split("@", 1)[0].rpartition("/")

    return f"{head}{slash}{last.split(':', 1)[0]}"


def tag_of(reference: str) -> str:
    return reference.split("@", 1)[0].rpartition("/")[2].partition(":")[2]


def pinned(env: str, variables: list[str], version: str) -> dict[str, str]:
    """Each variable with the repository it names now, at `version`."""
    current = values(env)
    unset = [name for name in variables if not current.get(name)]

    if unset:
        raise DeployError(
            f"the compose's environment does not set {', '.join(unset)}: set the image once in Dokploy, the deploys move its tag"
        )

    return {name: f"{repository_of(current[name])}:{version}" for name in variables}
