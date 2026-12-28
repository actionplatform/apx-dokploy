<p align="center">
  <img src="https://raw.githubusercontent.com/actionplatform/action-platform/master/docs/assets/icon.svg" alt="Action Platform" width="120">
</p>

<h1 align="center">apx-dokploy</h1>

<p align="center">
  <strong>Deploy to Dokploy from Action Platform: every deployment is a release tag.</strong>
</p>

<p align="center">
  <a href="https://pypi.org/project/apx-dokploy/"><img alt="PyPI" src="https://img.shields.io/pypi/v/apx-dokploy?style=flat-square&logo=pypi&logoColor=white&color=2ea44f"></a>
  <a href="https://github.com/actionplatform/apx-dokploy/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/actionplatform/apx-dokploy?style=flat-square&logo=github&color=2ea44f"></a>
  <a href="https://github.com/actionplatform/apx-dokploy/actions/workflows/code-quality.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/actionplatform/apx-dokploy/code-quality.yml?branch=master&style=flat-square&label=ci"></a>
  <a href="https://github.com/actionplatform/apx-dokploy/blob/master/LICENSE"><img alt="License" src="https://img.shields.io/pypi/l/apx-dokploy?style=flat-square&color=blue"></a>
  <img alt="Python" src="https://img.shields.io/badge/python-%E2%89%A53.11-3776ab?style=flat-square&logo=python&logoColor=white">
</p>

---

Self-hosting on [Dokploy](https://dokploy.com) usually ends in a build running on the server, or a "latest" image nobody can trace to a release. **apx-dokploy** is the [Action Platform](https://github.com/actionplatform/action-platform) plugin that keeps the build out of it: the overlay's workflow publishes `ghcr.io/<owner>/<repo>:<version>` on every published release, and the `dokploy` deploy target tells Dokploy which tag to run and waits for the deployment to end. `apx-` is the prefix every Action Platform extension carries.

## What you get

- **The `dokploy` deploy target.** `deploy`, `rollback`, `diagnose` and `delete`; the build never runs on the platform or on Dokploy, every deployment references a release, and rolling back is pointing at the previous tag.
- **One overlay for every language** of the official `web/*` templates: `Dockerfile`, `.dockerignore`, `docker-compose.yml`, the image workflow and `DEPLOY.md`.
- **Provisioning.** Dokploy project, environment and application are created on the first deploy, the domain included when `[deploy.domains]` names one.
- **Readiness before the deploy.** Settings, image published at the registry, API key and application state, run by the platform after every release.
- **Access management.** Members, roles and project access of the instance's organization through the platform's service access.
- **Databases.** A Postgres database per scope, created next to the application, for the platform's database service: private on the instance's network, or public with TLS required.
- **Read tools.** `dokploy_projects`, `dokploy_applications` and `dokploy_deployments` for MCP, and `action-platform dokploy projects|applications|deployments` for the terminal.

## Install

```bash
action-platform plugin install dokploy
export DOKPLOY_URL=… DOKPLOY_API_KEY=…      # or Plugins → Dokploy → Configure on the platform
action-platform cloud set dokploy               # Dockerfile, compose file, image workflow
action-platform deploy --dry-run                # readiness: settings, image, key, application
action-platform deploy                          # point Dokploy at <image>:<version>, follow to done
action-platform diagnose
```

The variables are for a machine. On the hosted platform the plugin reads the organization's options only — never the worker's variables nor an options file.

## How it works

The build never runs on the platform or on Dokploy. The overlay's workflow publishes `ghcr.io/<owner>/<repo>:<version>` on every published release; the target tells Dokploy which tag to run and waits for the deployment to end. Every deployment therefore references a release, and rolling back is pointing at the previous tag.

| | |
|---|---|
| Overlay | `Dockerfile` (two stages on the [images-base](https://github.com/actionplatform/images-base) build and runtime images, `ap-build package`, port 8000), `.dockerignore`, `docker-compose.yml` for a machine, `.github/workflows/docker-publish.yml` (GitHub CI only), `DEPLOY.md`. One overlay for every language of the official `web/*` templates |
| Mapping | Dokploy project = the platform project the app belongs to; environment = the scope (`dev`, `prod`), or its name under `[deploy.environments]`; application = the app (`[project] name`), one per scope. Apps of one platform project share one Dokploy project. `[deploy] project` and `[deploy] application` override. `create` and the first `deploy` provision what is missing, the domain included when `[deploy.domains]` names one. See [Mapping](#mapping) |
| Readiness | `dokploy.settings` (url, key, image known), `image.published` (a manifest HEAD at the registry, following the bearer challenge; it also blocks when the host could not pull the image: a private image without registry credentials, credentials the registry refuses, or only one of username and password), `dokploy.credentials` (the key opens `project.all`), `dokploy.application` (exists, not mid-deployment). The platform runs it after every release and refuses a blocked deploy |
| Deploy | `application.saveDockerProvider` with `<image>:<version>`, `application.deploy` titled `v<version>`, then `application.one` until `done` or `error` (15 minutes at most). Every step reaches the platform's run log |
| Rollback | the previous `done` deployment titled `v<version>` in the history, or the version asked for, deployed again |
| Diagnose | status, image, version and url of the scope's application |
| Delete | `application.delete` of the scope's application; its environment and project once nothing else runs there |
| Tools | `dokploy_projects`, `dokploy_applications`, `dokploy_deployments` |
| Commands | `action-platform dokploy projects\|applications\|deployments` |
| Access | members, roles and project access of the instance's organization, managed through the platform's [service access](https://github.com/actionplatform/action-platform/blob/master/docs/concept_service_access.md) (see [Access](#access)) |

## Configuration

The app's configuration, which the platform keeps:

```toml
[deploy]
target = "dokploy"
# url = "https://dokploy.example.com"    # overrides the plugin option
# image = "ghcr.io/acme/shop"            # default: ghcr.io/<[source_host] repo>
# project = "shop"                       # default: the platform project of the app
# application = "shop"                   # default: [project] name
# port = 8000
# health = "/health"                    # checked after the deploy; "" skips it

[deploy.domains]
prod = "shop.example.com"
dev = "shop-dev.example.com"

[deploy.environments]                    # scope -> Dokploy environment name;
prod = "production"                      # a scope without an entry keeps its own name

[deploy.env]                             # set on the application before each deploy,
LOG_LEVEL = "info"                       # over what it already has
```

### Domains added on the platform

A domain added under **Services → Domains** needs nothing in the app's configuration: every deploy to its scope is handed the hostname and binds it to the application, next to its own address.

1. The deploy creates the domain in Dokploy on the application's port, over plain HTTP, and answers it `pending` with the server's IP, which the platform writes as the hostname's record.
2. The platform asks again a minute later, with backoff. Once Dokploy sees the hostname reach the server, the domain moves to HTTPS with a Let's Encrypt certificate and is answered `active`. These retries do not deploy the application again.
3. A hostname Dokploy refuses is answered `failed` with the reason and never fails the deploy.

The deploy URL stays the host of `[deploy.domains]`, or the one Dokploy generates. An application that serves no port gets no domain. A domain removed on the platform stays in Dokploy, without its record, until it is deleted there.

### Proxy options

The [proxy options](https://github.com/actionplatform/action-platform/blob/master/docs/concept_scopes.md#proxy-options) of the scope are applied on every deploy, once the new version runs, and again when a hostname is bound:

| Option | In the application's Traefik file |
|---|---|
| `protocol` | the scheme of every service: `http://` or `h2c://` |
| `connect_timeout` | `dialTimeout` of a transport of the application's own |
| `response_timeout` | `responseHeaderTimeout` of the same transport |

- The plugin reads the file with `application.readTraefikConfig` and writes it with `application.updateTraefikConfig`, only when something changes. The API key needs the permission to read and write Traefik files, which an owner or an admin has. An option that cannot be applied fails the deploy.
- An option cleared on the scope is undone on the next deploy. A scope that never set one is left as it is, with whatever was written in Dokploy.
- With `h2c`, the two timeouts take effect from Traefik 3.6.22 and 3.7.6, and on any 3.8; earlier versions ignore them there.
- **Not covered:** the read timeout of the entrypoint (`respondingTimeouts.readTimeout`, 60 seconds by default). Traefik has it per entrypoint, shared by every application of the server, so the plugin never changes it. A client stream or an upload that lasts longer needs it raised in Dokploy's Traefik settings.
- `dokploy/compose` does not apply them: a compose service keeps its own domains and routes in Dokploy.
- `health` is asked over the same route. A gRPC server that answers no plain GET needs `health = ""`, and `port` set or an `EXPOSE` in its Dockerfile, so it still gets a route.

### Build from git

By default the CI publishes the image and Dokploy pulls it. A team that builds on the Dokploy host sets a source, and the deploy of a tag builds from git instead:

```toml
[deploy.source]
provider = "git"                         # the only provider; the default
url = "https://github.com/acme/shop.git" # default: the [source_host] repository, on GitHub
branch = "main"                          # default: the release tag, v<version>
dockerfile = "Dockerfile"                # path of the Dockerfile in the repository
context = "."                            # build context and path inside the repository
ssh_key_id = "..."                       # a private repository: the id of an SSH key stored in Dokploy
```

- The deploy calls `application.saveGitProvider` and `application.saveBuildType` (Dockerfile build), then `application.deploy`; the `image.published` check does not run, and `image` is not needed.
- Without `branch`, the ref is the tag of the version being deployed, so a rollback builds the earlier tag again.
- `diagnose` and `verify` read the ref the application was last built from.
- A compose service has its own target, [`dokploy/compose`](#compose-services).

### Compose services

`dokploy/compose` rolls a release out on a compose service that already exists in Dokploy. It never creates or deletes one.

```toml
[[deploy.targets]]
name = "stack"
kind = "dokploy/compose"
stages = ["production"]
compose = "shop"                         # the service's name, or its id; default: [project] name
project = "shop"                         # its Dokploy project, when two services share the name
images = { SHOP_API = "api", SHOP_WEB = "web" }  # variable of the environment -> component
file = "deploy/docker-compose.yml"       # the compose file, read from the release
file_component = "api"                   # the component whose releases ship the file
health = "/health"                       # must answer 2xx on the service's domain
health_timeout = 300                     # seconds, 300 by default
prune_images = true                      # remove the server's unused images after a deploy
removes = ["old-worker"]                 # services a release may drop

[deploy.targets.env]                     # written over the environment on every deploy
COMPOSE_PROFILES = "jobs"
```

- **What moves.** A release of `api` moves the tag of every variable mapped to `api` and leaves the others. The repository of each image is the one the variable names now; the variable must be set once in Dokploy. `""` maps a variable to the root release.
- **The file.** Read from the release tag: a raw service gets its text, a git or GitHub one is pointed at the tag. A release whose file drops a running service, or a service a domain routes to, is refused; `removes` accepts a dropped one.
- **The end.** The deploy waits up to 30 minutes for the images, then for the Dokploy deployment, then until the running containers have the release's images and `health` answers. It is verified when the containers could be read.
- **The platform's own compose.** The Dokploy deployment is kept in the deploy journal. When the deploy replaces the worker that runs it, the job goes back to the queue and the next worker follows the same deployment to its end.
- **A failure** leaves the deployment failed with its reason. Nothing is rolled back, since the migrations may have run: `rollback` is refused.
- The url and the key come from the plugin's connection only; `url` and `api_key` on the target are refused.

Plugin options (Plugins → Dokploy → Configure on the platform; on a machine, the environment or `~/.action-platform/plugins/dokploy.json`):

| Option | Environment | |
|---|---|---|
| `url` | `DOKPLOY_URL` | where the dashboard answers. Order on a machine: `[deploy]`, `AP_DOKPLOY_URL`, `DOKPLOY_URL`, the options file |
| `api_key` | `DOKPLOY_API_KEY` | Settings → API Keys in Dokploy. Never in the app's configuration |
| `registry_username`, `registry_password` | `AP_DOKPLOY_REGISTRY_*` | only for a private image; a GitHub token with `read:packages` for ghcr.io. `dokploy/compose` asks the registry without them first |

A deploy job carries the options as `AP_DOKPLOY_<KEY>`. None of them names the Dokploy project: it comes from the platform project of the app, which the job receives as `AP_APP=<org>/<project>/<app>`.

## Mapping

| Dokploy | Default | Override |
|---|---|---|
| project | the platform project of the app (the middle part of `AP_APP`) | `[deploy] project` |
| environment | the scope name | `[deploy.environments]`: `<scope> = "<Dokploy environment>"` |
| application | the app, `[project] name` of its configuration | `[deploy] application` |

- Apps of the same platform project land in the same Dokploy project, each with its own application per scope.
- A scope without an entry in `[deploy.environments]` keeps its own name. A missing project or environment is created on the first deploy.
- Run from a machine without `AP_APP` (no platform job), the project falls back to `[project] name`, as before.
- Every lookup resolves the same place: `create`, `deploy`, `rollback`, `diagnose`, `delete` and the `dokploy.application` check. `dokploy_projects`, `dokploy_applications` and `dokploy_deployments` list what the instance holds and take names or ids as arguments.

### Apps provisioned before this mapping

Earlier versions put the application under a Dokploy project named after `[project] name` (or `[deploy] project`), in an environment named after the scope. Provisioning looks in the new place first and in that old place second, and uses the application where it finds it. It never moves, renames or deletes an application that exists in the old place: an existing app keeps deploying where it is, and `diagnose` and the `dokploy.application` check report that place. A scope whose application exists in neither place is created in the new one. To move an app to the new project, delete the old application in Dokploy and deploy again.

## Access

The plugin brings the `dokploy` service to the platform's service access: who belongs to the instance's organization, with which role, and which projects a member may open. It reads the plugin's `url` and `api_key` options only, and needs an API key created by an **owner** of the organization.

| Resource | Levels | Meaning |
|---|---|---|
| `org` | `member`, `admin`, `owner` | membership of the organization. The platform grants `member` and `admin`; the owner is read and never changed |
| `project/<name>` | `access` | the member may open that project and its environments. Owners and admins already see every project, so project grants for them are not kept |

- Accounts are user emails.
- Granting `org` sends an invitation. The invitation counts as access while it is pending and unexpired; project access can be granted once it is accepted.
- A role change updates the member's role.
- Revoking `org` from a pending invitation cancels it. Revoking it from an accepted member calls Dokploy's `user.remove`, which on a self-hosted instance **deletes the user** from the instance, not only from the organization.
- Granting or revoking `project/<name>` keeps the member's other permissions as they are.

## Databases

The `dokploy` database provider keeps an app's Postgres database on a Dokploy instance. Its connection asks for two values, separate from the plugin's options: `url` and `api_key` (a secret, created without a rate limit).

| Call | What it does in Dokploy |
|---|---|
| `check` | reads the projects and the version with the key |
| `ensure` | finds the database by its reference, else by name (`<app>-<database>`) in the scope's environment. When there is none, it creates the project and the environment the deploy target would use, then a Postgres service from `postgres:<version>`, and deploys it. A database that never started, was stopped or failed is deployed again on the same volume. It never recreates, resets or changes an existing one |
| `status` | reads it; `pending` while Dokploy deploys, `ready` once it is `done`, `error` otherwise |
| `delete` | removes the service, then its `<host>-data` volume. The environment, the project and every other service stay |

- A database whose name, user or password in Dokploy differs from the platform's is answered as an error and left alone.
- When Docker does not release the volume, `delete` fails and names it: remove that volume in Dokploy.
- A database is `private` or `public` from its creation on. The platform picks private when every app of the scope is deployed to the same Dokploy, at the same url as the connection, and public otherwise.
- The provider reads nothing of the app's configuration: `[deploy] project` and `[deploy.environments]` do not move the database. It stays reachable, since the network spans the projects of a server.

### How the app reaches a private one

A private database publishes no port. It answers without TLS at `<service name>:5432` on `dokploy-network`, the network of one Dokploy server. It is created on the server of the scope's application when there is one, else on Dokploy's own host.

| Target | Reaches the database |
|---|---|
| `dokploy` | yes: Dokploy puts every application on `dokploy-network`, unless it was detached from it |
| `dokploy/compose` | only the services on `dokploy-network`: those with a domain, those attached to it in Dokploy, and those whose compose file joins it |
| `dokploy/compose` with isolated deployment | no: Dokploy puts the services on the compose's own network only. The compose file has to join `dokploy-network` itself |

A compose service with no domain, or in an isolated deployment, joins the network in its file:

```yaml
services:
  api:
    networks: [default, dokploy-network]

networks:
  dokploy-network:
    external: true
```

### Public databases

A public database answers on an external port of its server, between 20000 and 29999, and only with TLS. `ensure` does it in this order:

1. It sets the container's command. The container makes a self-signed certificate each time it starts, and gives Postgres a `pg_hba.conf` that takes connections from outside with TLS and the password only. A container that cannot do so does not start.
2. It saves a free external port, and Dokploy deploys the database with it.
3. It checks that the container that runs is the one with these rules, then connects to the port and answers `ready` once the server offers TLS and refuses a session without it.

- **A server that takes plaintext** gets its port closed, and the database is stopped when the port is not seen closed. It stays closed, with the reason in the error and a mark in the service's description, until its configuration changes or it is deleted.
- **Open the port in the server's firewall.** When nothing answers within a minute, the error names the address and the port. Asking again tries the same port.
- **The address** is the one Dokploy holds for the server: the IP of the remote server, or the instance's own under its web server settings. Without a public one there, it is the host of the connection's url.
- **Who is let in.** An app with fixed public addresses is let in from those only; without fixed addresses, any address can try. Every connection needs TLS and the password. `ensure` applies changed addresses by deploying the database again on the same volume, with a short interruption; until then `status` answers it `ready` and says it runs with the rules it was created with. A database opened to any address before its app had a fixed one is closed the same way after the next deploy that ships every target of the scope.
- **Private networks are always let in**, with TLS and the password: `10.0.0.0/8`, `172.16.0.0/12` and `192.168.0.0/16`.
- **An app on the database's own server** reaches its public address through Docker's proxy, which shows the server's gateway instead of the client. The gateway is let in only when the server's own address is one of the app's, and then so is any other client the proxy hides, as it can do over IPv6: they still need TLS and the password.
- **Fixed addresses of an app on Dokploy** are those of the servers its application or compose service runs on, as Dokploy holds them. When Dokploy cannot be asked, holds no public IP for the server, or the target does not name its service on an instance with several servers, the platform gets an error and never opens the database to any address instead. A server that leaves by another address is not recognized: correct the IP in Dokploy.
- The API key needs to read Docker containers in Dokploy, which an owner or an admin can.

The certificate is self-signed, so it encrypts and does not prove which server answers. `DATABASE_URL` carries `sslmode=require`:

| Client | With `sslmode=require` |
|---|---|
| libpq, psycopg, asyncpg, pgx, postgres.js, Prisma up to 6 | connects |
| Node's `pg` 8, and Prisma 7 or newer over it | verifies the certificate and refuses it. Add `uselibpqcompat=true` to the url, or take `sslmode` out of it and pass `ssl: { rejectUnauthorized: false }`: an `sslmode` in the url overrides that option |

## Requirements

- Action Platform 0.116 or newer.
- Dokploy 0.20 or newer (projects with environments; `application.saveDockerProvider`).
- Dokploy 0.30 or newer for the [databases](#databases) (`postgres.create` without a server, `dockerVolume.removeVolume`). A public one needs a Dokploy that keeps the `args` of a container; an older one is refused and publishes nothing.
- An API key **without a rate limit** (Settings > API Keys): a deploy makes more calls than a limited key allows and gets 401 half-way.
- The image published before the deploy: on GitHub, the overlay's workflow does it on every release. Another CI publishes `<image>:<version>` itself; the `image.published` check waits for it.
- The container listens on `$PORT` (8000 in the overlay's Dockerfile).

## Development

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check . && pytest
```

Tests never reach the network: `tests/fake.py` is a Dokploy in memory.

| Module | Responsibility (ABC in the context's `abc.py`) |
|---|---|
| `deploy/target.py` | `DokployTarget`: the core's `DeployTarget` contract, composing the parts below |
| `deploy/flow.py` | the deploy sequence: provision, point at the version, wait, health, report |
| `deploy/spec.py` | `Spec`: options, the app's configuration, settings and the places an application may live, resolved once per call |
| `deploy/registry.py` | `Registry`: whether an image tag was published |
| `deploy/provision.py` | `Provisioner`: project → environment (scope) → application, found in the new place or the old one |
| `deploy/deployments.py` | `Deployments`: point at the tag, deploy, wait, previous version |
| `compose/target.py` | `DokployComposeTarget`: a release on a compose service that exists; `compose/flow.py` is its sequence, `compose/service.py` its API calls, `compose/checks.py` its readiness |
| `deploy/health.py` | `Health`: the app answers its health route after the deploy |
| `deploy/checks.py` | `Readiness`: settings, image, API key, application state |
| `client/client.py` | `Api`: the Dokploy REST API |
| `client/settings.py` | where a value comes from: argument, job env, process env, options file |
| `domain/domains.py` | `Domains`: the scope's domain, or one Dokploy generates |
| `database/provider.py` | `DokployDatabaseProvider`: the core's `DatabaseProvider` contract; `database/service.py` is its API calls, `database/public.py` opens a public one, `database/tls.py` is its container's script and `database/probe.py` the `Probe` that asks it for TLS |
| `deploy/origin.py` | where the workloads of both targets connect from: the instance's network, the servers' addresses |
| `access/access.py` | `DokployAccess`: the access provider (members, roles, project access) |
| `tools/tools.py`, `tools/cli.py` | read-only views for MCP and the terminal |

## How it fits in Action Platform

[Action Platform](https://github.com/actionplatform/action-platform) turns scaffold, CI, versioning and deploy into one set of verbs — `init`, `release`, `readiness`, `deploy`, `rollback`, `diagnose` — on a CLI, a web app and an MCP server. Everything cloud-specific is a plugin: this one is the `dokploy` deploy target behind the core's verbs, and its readiness checks run after every release. It is listed in [plugins-index](https://github.com/actionplatform/plugins-index); [apx-example](https://github.com/actionplatform/apx-example) is the template for writing another one.

## Contributing

Git-flow branches (`<kind>/<issue>-slug`), Conventional Commits and one pull request per change, as in the [main repository's guide](https://github.com/actionplatform/action-platform/blob/master/CONTRIBUTING.md). Rules for contributors and agents are in [`AGENTS.md`](AGENTS.md); see [Development](#development) for the test setup.

## License

Apache 2.0 — see [LICENSE](LICENSE).
