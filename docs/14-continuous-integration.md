# 14. Continuous integration

## Check on your machine

```bash
tools/check.sh
```

It runs the Python tests, shellcheck, the console type-check, lint and build, a whitespace check and gitleaks. It needs `shellcheck`, `pnpm`, `gitleaks` and a Python with our packages in `compose/zenoh-admin/.venv` (`PYTHON=<path>` picks another). Without the packages it prints the command that installs them. A missing tool is a failure.

To check a running gateway, use `scripts/health.sh` instead.

## Workflows

The files are in `.github/workflows/`. They run on pushes and pull requests to `main`.

| Workflow | Checks |
|---|---|
| `shellcheck.yml` | every `.sh` file (`-S warning`) |
| `compose-validate.yml` | `compose/docker-compose.yml` renders |
| `zenoh-admin-frontend.yml` | `pnpm build`, `type-check`, `lint` for `compose/zenoh-admin/ui` |
| `docker-build.yml` | the console image build; the router image build and the Zenoh identity and ACL loopback on that image |
| `python-tests.yml` | tests with PostgreSQL, compile check, launcher paths exist, advisory mypy |
| `security.yml` | gitleaks over the full history (every branch); trivy, pip-audit, pnpm audit (pull requests, weekly, on demand) |

On a git server without runners, run a workflow on your machine with [act](https://nektosact.com) and Docker, on a clean clone:

```bash
act push -W .github/workflows/python-tests.yml -P ubuntu-latest=catthehacker/ubuntu:act-24.04
```

`docker-build.yml` also needs `--container-options "-v /tmp:/tmp"`: the containers it starts read files from there. This image has no `shellcheck`, which `shellcheck.yml` needs.

CI does not run the bridges against real sources.
