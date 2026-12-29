#!/usr/bin/env bash
# install-boot-unit.sh: start the native services again after a reboot.
#
# The Docker containers come back by their restart policy, but the native bridges and layers are
# started only by scripts/start.sh. Nothing ran it at boot, so after a reboot the gateway had its
# router and console up and fed nothing (seen on 2026-11-19). This installs and enables
# efdi-start.service, which runs `start.sh --restore` (the saved selection, no questions) once at
# boot, after Docker and NetBird, and `stop.sh native` at shutdown. It only enables the unit; it
# does not start it, because install.sh and update.sh start the services themselves right before.
# start.sh skips services that already run, so starting the unit by hand later is harmless.
#
# Usage: scripts/install-boot-unit.sh            install (or refresh) and enable the unit
#        scripts/install-boot-unit.sh --print    print the unit, change nothing
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"   # -P: the real folder, also when called through a symlink
UNIT="efdi-start.service"
UNIT_DIR="${EFDI_SYSTEMD_DIR:-/etc/systemd/system}"
RUN_USER="${SUDO_USER:-$(id -un)}"

case "$ROOT$RUN_USER" in
    *[[:space:]]*) echo "install-boot-unit.sh: the repository path or user name contains a space; systemd needs it quoted, so the unit is not installed" >&2; exit 2 ;;
esac

unit_text() {
    cat <<EOF
# Written by scripts/install-boot-unit.sh; re-run it after moving the checkout.
[Unit]
Description=EFDI native services (scripts/start.sh --restore)
Wants=network-online.target docker.service
After=network-online.target docker.service netbird.service

[Service]
Type=oneshot
RemainAfterExit=yes
User=$RUN_USER
WorkingDirectory=$ROOT
Environment=EFDI_NONINTERACTIVE=1
ExecStart=$ROOT/scripts/start.sh --restore
ExecStop=$ROOT/scripts/stop.sh native
TimeoutStartSec=900
TimeoutStopSec=120

[Install]
WantedBy=multi-user.target
EOF
}

if [[ "${1:-}" == "--print" ]]; then
    unit_text
    exit 0
fi

command -v systemctl >/dev/null 2>&1 || { echo "install-boot-unit.sh: no systemd here; start the services after each boot with scripts/start.sh --restore" >&2; exit 1; }
SUDO=""
[[ "$(id -u)" -eq 0 ]] || SUDO="sudo"
unit_text | $SUDO tee "$UNIT_DIR/$UNIT" >/dev/null
$SUDO systemctl daemon-reload
$SUDO systemctl enable "$UNIT" >/dev/null 2>&1
echo "install-boot-unit.sh: $UNIT enabled (runs start.sh --restore at boot as $RUN_USER)"
