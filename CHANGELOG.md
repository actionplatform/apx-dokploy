# Changelog

## v0.16.0 — 2026-12-28

### Features
- **database:** close early public databases to the app's fixed addresses (#132)

### Chores
- **deps:** bump the actions group across 1 directory with 4 updates (#92)

## v0.15.2 — 2026-12-28

### Bug Fixes
- **deploy:** read the app's configuration from the context (#130)

## v0.15.1 — 2026-12-28

### Bug Fixes
- **deploy:** hand an application deploy back when the worker stops (#127) (#128)

## v0.15.0 — 2026-12-27

### Features
- **database:** offer public Postgres databases with TLS required (#124) (#125)
- **proxy:** apply a scope's backend protocol and timeouts on every deploy (actionplatform/action-platform#3070) (#122)

### Bug Fixes
- **readiness:** say why a private image cannot be pulled and how to fix it (#121)

### Docs
- **proxy:** name the Traefik versions that apply the timeouts to h2c (actionplatform/action-platform#3070) (#123)

### Chores
- **platform:** remove platform.toml (#119) (#120)

## v0.14.0 — 2026-12-27

### Features
- **database:** keep an app's Postgres database on Dokploy (actionplatform/action-platform#3074) (#117)

## v0.13.2 — 2026-12-27

### Bug Fixes
- **compose:** answer a live version only when the images agree (#114) (#115)

## v0.13.1 — 2026-12-27

### Bug Fixes
- **compose:** ask for a public image without the saved registry credential (#111) (#112)

## v0.13.0 — 2026-12-27

### Features
- **compose:** deploy a release to a Dokploy compose service (#108) (#109)

## v0.12.1 — 2026-12-26

### Features
- **domain:** bind the manual domains the platform hands a deploy (#105) (#106)

## v0.12.0 — 2026-12-25

### Features
- **deploy:** apply the workload environment without deploying (#102) (#103)

## v0.11.5 — 2026-12-25

### Bug Fixes
- send watchPaths with saveGitProvider and skip the generated domain for a worker (#99) (#100)

## v0.11.4 — 2026-12-20

### Refactoring
- send requests through httpx instead of urllib (#96) (#97)

## v0.11.3 — 2026-12-20

### Refactoring
- group the modules into one package per context (#94)

### Chores
- conform to the library standard (#91)

## v0.11.2 — 2026-12-19

### Bug Fixes
- **overlay:** render the dokploy overlay for any language (#87) (#88)

## v0.11.1 — 2026-12-19

### Bug Fixes
- **target:** accept any answer below 500 on the default health route (#84) (#85)
- **spec:** take the container port from the app's Dockerfile (#82) (#83)

### CI
- publish to PyPI when a release tag is pushed (#78) (#80)
- skip duplicated test jobs on release branches (#79) (#81)

## v0.11.0 — 2026-12-19

### Features
- **deploy:** receive the workload environment on every deploy (#75) (#76)

### Bug Fixes
- align the platform.toml scope with the hosted platform (#73) (#74)

### Chores
- **platform:** declare scopes and the deploy target (#71)

## v0.10.0 — 2026-12-15

### Features
- **readiness:** check the host can pull the image (#1926) (#69)
- **deploy:** build from git with a source option (#1927) (#68)

### Docs
- **agents:** forbid AI references (#66) (#67)

## v0.9.1 — 2026-12-12

### Bug Fixes
- **overlay:** describe the image workflow only for the CI that gets it (#63) (#64)

## v0.9.0 — 2026-12-12

### Features
- **provision:** follow the platform project > app > scope hierarchy (#58) (#59)

### CI
- meet Dokploy strong password policy in live sign-up (#60) (#61)

## v0.8.0 — 2026-11-30

### Bug Fixes
- **settings:** read only the organization's options on the hosted platform (#55)
- import logging from action_platform.runtime.logging

### Chores
- **release:** 0.7.3 (#53)

## v0.7.3 — 2026-11-29

### Bug Fixes
- logging is imported from `action_platform.runtime.logging`, the supported path; `action_platform.logging` is removed in the next action-platform minor

## v0.7.2 — 2026-11-29

### Bug Fixes
- **spec:** the Dokploy project and application are named after `[project] name` in platform.toml, read through `ctx.files` when the context has it, else after the app the platform deploys (`AP_APP`); never after the repository's directory, which on the platform is a temporary checkout. With neither, and no `project` and `application` options, the deploy is refused (#47)

## v0.7.1 — 2026-11-28

### Documentation
- **readme:** the README leads with what the plugin does, how to install it and where it fits in Action Platform (#44)

## v0.7.0 — 2026-11-28

### Features
- **connection:** `check_connection` calls the instance with the organization's saved url and key: connected with the version and project count, unauthorized on 401 or 403, error when unreachable, and a warning for plain http or an IP with a port (#37)
- **options:** the `api_key` option has a "Generate key in Dokploy" action that opens the API keys page of the url typed in the form (#39)

## v0.6.0 — 2026-11-24

### Features
- **access:** manage members, roles and project access on a Dokploy instance

### Bug Fixes
- **access:** compare owner accounts without case in guard
- **access:** name the Dokploy call in an error, never the key

### Docs
- **access:** resources, levels, owner key and what removing a member does

### Tests
- **live:** read access and round-trip an invitation on the CI instance
- **access:** cover the provider and the plugin hook against the in-memory Dokploy

## v0.5.0 — 2026-09-27

### Bug Fixes
- **overlay:** take the package's architecture from the build stage

## v0.4.0 — 2026-09-27

### Features
- **provision:** deleting a scope removes what it leaves empty
- **deployments:** [deploy.env] sets the application's environment
- **health:** a deploy succeeds only once the app answers
- **provision:** report duplicate applications in a scope
- **deployments:** a failed deploy says why

### Bug Fixes
- **client:** a 401 names the API key's rate limit
- **deployments:** send the registry with private registry credentials
- **tools:** read an application's appName and image from application.one

### Refactoring
- one ABC per responsibility, the target composes them

### Tests
- create the CI API key without better-auth's rate limit
- probe the API key against Dokploy's routes
- show the shape of Dokploy's createApiKey answer
- run the target against a real Dokploy in CI

## v0.3.2 — 2026-09-27

### Bug Fixes
- **target:** find the application by name; project.all has no appName

## v0.3.1 — 2026-09-27

### Bug Fixes
- **target:** find the application Dokploy renamed with a suffix

## v0.3.0 — 2026-09-27

### Features
- **target:** every Dokploy deploy reports a URL

## v0.2.0 — 2026-09-27

### Features
- **overlay:** the Dockerfile names the language version

### Tests
- import the matrix from scaffold.catalog, where action-platform 0.32 keeps it

## v0.1.0 — 2026-09-21

### Features
- dokploy deploy target, overlay, readiness checks and read tools

### CI
- require action-platform 0.28.1, the newest on PyPI

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]
