# 02 — Repository structure

| Path | Content |
|---|---|
| `scripts/` | Install, start, stop, update, health, backup and certificate scripts (`scripts/pki/`) |
| `compose/` | The gateway: containers, bridges, control processes, console |
| `transformer/` | Translation program, a git submodule ([transformer](https://github.com/lk-risb/transformer)) ([01](01-architecture.md)) |
| `ansible/` | Ansible roles and playbooks ([16](16-ansible.md)) |
| `examples/` | Router config template that the console renders |
| `tools/` | Developer tools: checks, releases, shared files, ASTERIX probe |
| `tests/` | Gateway tests. The transformer tests are in `transformer/tests/` |
| `docs/` | These documents |

## `compose/`

| Path | Content |
|---|---|
| `docker-compose.yml` | Router, console, database and proxy |
| `.env.example` | Settings template. `.env` holds your values and is not in git |
| `zenoh-router/` | Router image and patches |
| `zenoh-admin/` | Console: `api/` (backend), `ui/` (frontend) |
| `bridges/vendors/` | One folder per source or C2 system |
| `layers/vendors/` | NFFI, FFI and TAK alert layers |
| `protocols/vendors/` | Gateway-only modules: fusion service, release rules, feed lease, border data |
| `control/` | `supervisor`, `admin_control`, `presence`, alerts, backup, updates |
| `certs/`, `state/`, `venv/`, `generated/` | Made on the host, not in git |

## `transformer/`

| Path | Content |
|---|---|
| `engine.py`, `main.py` | Runs routes: `transformer/main.py <route>` |
| `direct.py` | Runs a decoder to C2 without Zenoh |
| `protocols/vendors/` | ASTERIX, SAPIENT, STANAG, NFFI, FFI, CoT, NVG, AARTOS and generic formats, their routes and `.proto` files |
| `layers/vendors/` | How TAK and SitaWare objects look |
| `fusion/` | Rules that decide when two tracks are one object |
| `control/` | Namespace and Zenoh authentication helpers |
