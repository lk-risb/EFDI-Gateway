# 05 — Operations

## Start and stop

```bash
./scripts/start.sh                    # menu; restores the last selection, starts after 5 s ('c' changes it)
./scripts/start.sh --check-all        # which services are ready or blocked
./scripts/start.sh --service <name>   # start one service
./scripts/start.sh --restore          # start the saved selection, no questions
./scripts/stop.sh                     # stop everything
./scripts/stop.sh native              # stop host processes, keep containers
```

The console can also start, stop and restart services and show their logs (Runtime Control page).

## Check

```bash
./scripts/health.sh                   # repair and check the running gateway
POD_STATE_DIR=$(grep '^POD_STATE_DIR=' compose/.env | cut -d= -f2-)
ls "$POD_STATE_DIR"/.pids/            # running services
tail -f "$POD_STATE_DIR"/logs/<service>.log
docker compose -f compose/docker-compose.yml ps
tests/c2_preflight.sh                 # TAK and SitaWare paths
```

In a terminal `health.sh` also offers to reset the administrator password, restart a container and check state files.
Developers check the code with `tools/check.sh`. Faults: [11](11-troubleshooting.md).

`GET /api/metrics` gives Prometheus text (use a read-only user's token).

## Update

```bash
./scripts/update.sh                   # newest commit of the branch; asks before it applies
./scripts/update.sh --to <tag>        # a signed release tag
./scripts/update.sh --rollback        # the version before the last update
./scripts/update.sh --os              # code, then OS packages
./scripts/update.sh --os-only         # OS packages only
```

At the end the script checks that every selected service runs, each radar receiver too. A selected service without its settings does not count. It waits a minute, then names the ones that are down and the update fails.

- `--yes` (or `EFDI_UPDATE_YES=1`) skips the question.
- A tag needs a signers file (`EFDI_ALLOWED_SIGNERS` or the console) and a signature from one of its keys.
- When the containers, the router or the services of the new version do not run, the update goes back to the version before by itself and ends with an error.
  When only the check at the end finds something, the new version stays.
- A tag with another history (another repository of the same program) is accepted only when its files are the same as the ones here. The remote address then becomes the public repository.
- A rollback moves code only, not data. Make a backup first. It needs no git server.
- The images are built while the old services still run. They stop only for the restart.
- The script never reboots. It reports when a reboot is needed.
- The console can declare a release. The gateway then updates itself in `GATEWAY_UPDATE_WINDOW` (default `02:00-05:00`) ([12](12-zenoh-admin-gui.md)).

### Updating from a private repository

The script asks for a username and a read-only access token and keeps them in memory only. Never put a token in the remote URL.

The program in `transformer/` comes from GitHub, without a login. If it cannot be fetched, the update stops before anything is stopped, and the gateway stays on its version. For a host that cannot reach GitHub, name your mirror once:

```bash
git config --global url."https://git.example.org/efdi/transformer.git".insteadOf https://github.com/lk-risb/transformer.git
```

`scripts/reinstall.sh` removes local images and containers and builds them again. It keeps certificates and data.

## Back up

```bash
./scripts/backup.sh                   # encrypted archive
./scripts/backup.sh list
./scripts/backup.sh restore <archive>
```

The archive holds private keys and is encrypted. Without the passphrase it is useless; keep the passphrase off this host.
It excludes logs, the live database files (it holds a dump) and radar positions.
Settings: `BACKUP_DIR`, `BACKUP_KEEP` (14), `BACKUP_SCP`, `BACKUP_SCP_KEY`, `BACKUP_PASSPHRASE_FILE`, `BACKUP_YES`.

## Alerts

The `ntfy-alerts` service starts when `NTFY_URL` is set. It reports a silent edge router, a policy signer near its end and a full disk.
Use your own ntfy server. The public `ntfy.sh` needs `NTFY_ALLOW_PUBLIC=1`, plain HTTP needs `NTFY_ALLOW_HTTP=1`.
Settings: `NTFY_TOKEN`, `NTFY_TOPIC` (`EFDI`), `NTFY_EDGE_GRACE_S`, `NTFY_SIGNER_DAYS`, `NTFY_DISK_PCT`, `NTFY_MAX_EDGE_ALERTS`.
`health.sh` warns when delivery fails.

## Data volume

The Dashboard shows network, disk and payload volume, and each feed against its usual rate (`GET /api/data-volume?days=N`).
`LOW` or `SILENT` means a feed stopped or slowed down.

## Service isolation

The service user is in the `docker` group, which equals root. Therefore `scripts/confine.sh` starts each service without Docker, `sudo`
or admin secrets, and with a read-only disk. `admin-control`, `supervisor`, `router-watchdog` and the certificate renewers are not confined.
A service that writes a new state file must be listed in `scripts/confine.sh`.

## Releases

```bash
tools/release.sh [major|minor|patch] [--yes] [--dry-run]
```

Run it on the maintainer's computer, on a clean `main` with an SSH signing key. It runs all tests (a skipped test stops it),
signs the tag, pushes it and prints the line for the signers file. After a release run `tools/schema-baseline.py` and commit the result.

## Dependencies

- `compose/requirements.lock` pins Python packages with hashes. After a requirement change run `tools/relock.sh`.
