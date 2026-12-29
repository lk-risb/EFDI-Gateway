<div align="center">

# EFDI-Gateway

**Sensor and C2 data as one track picture, for TAK Server and SitaWare. It works on its own, or with other gateways and edge routers.**

[![License](https://img.shields.io/badge/License-EUPL--1.2-blue)](LICENSE)

</div>

The gateway reads sensor and C2 data, publishes it as tracks on [Zenoh](https://zenoh.io/), and sends the tracks to TAK Server and SitaWare.

```
sensors, feeds, edge routers --> bridges and decoders --> Zenoh router --> layers --> TAK Server, SitaWare
TAK Server, SitaWare        --> C2 inputs -------------->      |
                                                               +--> other Zenoh routers
```

## Parts

| Part | Folder | Runs as |
|---|---|---|
| Zenoh router (mTLS, access rules) | `compose/zenoh-router/` | container |
| Admin console and API | `compose/zenoh-admin/` | containers (app, PostgreSQL, Caddy) |
| Bridges (sources and C2 inputs) | `compose/bridges/` | host processes |
| Protocol decoders and C2 drawing | `transformer/` | host processes |
| Host control, supervisor, alerts | `compose/control/` | host processes |

## Install

Debian 13, or RHEL, Rocky or AlmaLinux 9 and 10.

```bash
git clone --recurse-submodules https://github.com/lk-risb/EFDI-Gateway.git
cd EFDI-Gateway
./scripts/install.sh
```

Then open `https://<gateway>` (port 443 or 1414). See [03](docs/03-bootstrap-and-install.md).
Without another CA or a VPN: [17](docs/17-on-its-own.md). Many gateways: [Ansible](ansible/README.md).

## Daily commands

```bash
./scripts/start.sh             # choose and start services
./scripts/stop.sh              # stop them
./scripts/health.sh            # repair and check the running gateway
./scripts/update.sh            # update the code
./scripts/backup.sh            # encrypted backup
tools/check.sh                 # developers: tests and linters
```

## Documents

English and Lithuanian. Start at [docs/00-start-here.md](docs/00-start-here.md) ([lietuviškai](docs/00-pradekite-cia.md)).

## License

EUPL-1.2, see [LICENSE](LICENSE). Security reports: [SECURITY.md](SECURITY.md). Contributions: [CONTRIBUTING.md](CONTRIBUTING.md).
