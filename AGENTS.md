# AGENTS.md

Rules an AI agent (or a new contributor) follows in this repository.

## What this is

`apx-dokploy`, an Action Platform plugin: the `dokploy` deploy target, its cloud overlay, `dokploy_*` tools, `action-platform dokploy` commands, the `dokploy` database provider (`database/provider.py`, built from its own connection settings) and the `dokploy` access provider (`access/access.py`, returned by `DokployPlugin.access(options)`, which reads `options` only, never the environment). The contract every plugin follows is `SPEC.md` in [apx-example](https://github.com/actionplatform/apx-example); read it before changing the shape of anything here.

## How a deploy works

The CI publishes `<image>:<version>` on every release (`docker-publish.yml` from the overlay). The target never builds: it points the Dokploy application at that tag (`application.saveDockerProvider`), asks for a deploy (`application.deploy`) and follows `applicationStatus` to `done` or `error`. One Dokploy project per platform project (`AP_APP`, or `[deploy] project`), one environment per scope (`[deploy.environments]`), one application per app; an application provisioned under the old project name is found there, never moved. The API key is a plugin option, never a file in a repository.

## Code

- Python 3.11+, `ruff check . && ruff format --check .`, `pytest` green before a commit.
- No comments inside function bodies; no test docstrings. Module docstrings say what the module is for.
- `register` declares only — no I/O at import or in `register`.
- Never monkey-patch `action_platform.*`.
- Talk to Dokploy through `client.client.Dokploy` only; tests drive `tests/fake.py`, never the network.
- One folder per context (`client`, `deploy`, `compose`, `domain`, `proxy`, `database`, `access`, `tools`), each a package with its own `abc.py` where it has contracts: `Api` (`client/client.py`), `Registry` (`deploy/registry.py`), `Provisioner` (`deploy/provision.py`), `Domains` (`domain/domains.py`), `Proxy` (`proxy/traefik.py`), `Deployments` (`deploy/deployments.py`), `Health` (`deploy/health.py`), `Probe` (`database/probe.py`), `Readiness` (`deploy/checks.py`). `deploy/target.py` only composes them through `DokployTarget.parts()`; a new behaviour goes in the module that owns it, not in the target.
- Settings are resolved once per call into a frozen `spec.Spec`; nothing is cached on the target but the last context `verify` and `url` need.
- `needs` lists every host and environment variable the plugin touches.

## Commits and branches

[Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/): `type(scope): description`; one commit per concern. Git-flow: `<kind>/<issue>-<slug>` from `master`, kinds `feature bugfix hotfix release chore docs refactor test ci perf`; never commit on `master`. One pull request per issue.

## Release

`releases_create` cuts the tag and the release and never publishes; the publish is a deploy of the `pypi` scope (`deployments_create`), which dispatches the `Package PyPI` workflow on the release tag; then a PR to `plugins-index` with the new `latest`.

## No AI references

Never mention AI or AI tools in commit messages, pull request or issue text, code, comments, documentation, templates or skills: no Claude, Claude Code, Codex, Gemini, ChatGPT, Copilot, no `Co-Authored-By` trailer for an AI, no "Generated with", no "AI-assisted" badge.
