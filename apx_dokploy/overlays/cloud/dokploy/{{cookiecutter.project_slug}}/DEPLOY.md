# Deploy — Dokploy

Overlay `cloud/dokploy`. {% if cookiecutter.ci == "github" %}The CI builds the image on every release and Dokploy pulls it; the platform tells Dokploy which tag to run.{% else %}Your {{ cookiecutter.ci }} pipeline builds the image on every release and Dokploy pulls it; this overlay adds no pipeline for {{ cookiecutter.ci }}. The platform tells Dokploy which tag to run.{% endif %}

| | |
|---|---|
{% if cookiecutter.ci == "github" -%}
| Image | `ghcr.io/{{ cookiecutter.github_owner }}/{{ cookiecutter.project_slug }}:<version>` — `.github/workflows/docker-publish.yml`, on every published release |
{%- else -%}
| Image | `<image>:<version>`, pushed by your {{ cookiecutter.ci }} pipeline on every release |
{%- endif %}
| Dokploy project | the platform project of the app; `[deploy] project` overrides |
| Dokploy environment | one per scope: `dev`, `prod`; `[deploy.environments]` maps a scope to another name |
| Application | `{{ cookiecutter.project_slug }}`, one per scope, listens on port 8000 |

## Set up once

1. In Dokploy, Settings → API Keys: create a key. Put it and the instance url in the plugin's options (Plugins → Dokploy → Configure on the platform; `DOKPLOY_URL` and `DOKPLOY_API_KEY` on a machine).
{% if cookiecutter.ci == "github" -%}
2. Is the GitHub package private? Give the plugin a registry username and a token with `read:packages`, or make the package public under the repository's Packages settings.
{%- else -%}
2. Publish the image. The pipeline has to build the `Dockerfile` and push `<image>:<version>` (the tag without its `v`) on every release. Set `image` in the plugin's options to that repository; when it is private, give the plugin a registry username and a token that can pull it.
{%- endif %}
{% if cookiecutter.ci == "jenkins" %}
   The `Jenkinsfile` loads a shared pipeline library; it has to exist on the Jenkins server (Manage Jenkins → System → Global Trusted Pipeline Libraries) before the first build.
{% endif %}3. The app's configuration on the platform:

```toml
[deploy]
target = "dokploy"

[deploy.domains]
prod = "{{ cookiecutter.project_slug }}.example.com"
```

The first deploy creates the project, the environment, the application and the domain (Let's Encrypt). Point the DNS record at the Dokploy server before that.

## Every release

```bash
action-platform release minor        # tags vX.Y.Z; {% if cookiecutter.ci == "github" %}the workflow{% else %}your pipeline{% endif %} publishes the image
action-platform deploy --dry-run     # readiness: settings, image published, key accepted, application state
action-platform deploy               # saveDockerProvider(<image>:<version>) + deploy, followed to done
```

`rollback` redeploys the previous version from the application's deployment history; `diagnose` reports the status, the image and the url.

## Locally

```bash
docker compose up --build            # http://localhost:8000
```
