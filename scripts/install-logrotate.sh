#!/usr/bin/env bash
# install-logrotate.sh: keep the native services' logs in ${POD_STATE_DIR}/logs bounded.
#
# Nothing trimmed them: on 2026-12-07 the gateway held 2.3 GB of logs (video-zenoh-bridge.log
# 1.6 GB, a dead sensor's retry lines 60 MB), and every WebUI endpoint row adds a log.
# This installs a logrotate file of our own plus an hourly systemd timer that runs only that
# file: a log is cut at 50 MB (checked every hour, so it overshoots by at most one hour of
# growth) or once a day, and 7 compressed copies are kept (these logs compress about 80x).
# copytruncate, because every service holds its log open in append mode and is never told to
# reopen it. The file is not in /etc/logrotate.d on purpose: Debian's daily logrotate run keeps
# its own state file, and two runs judging "daily" separately would rotate twice a day.
#
# Usage: scripts/install-logrotate.sh            install (or refresh) and enable the hourly timer
#        scripts/install-logrotate.sh --print    print the three files, change nothing
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"   # -P: the real folder, also when called through a symlink
UNIT_DIR="${EFDI_SYSTEMD_DIR:-/etc/systemd/system}"
CONF="${EFDI_LOGROTATE_CONF:-/etc/efdi-logrotate.conf}"
STATE="/var/lib/logrotate/efdi.status"
LOGROTATE="${EFDI_LOGROTATE_BIN:-/usr/sbin/logrotate}"
ENV_FILE="$ROOT/compose/.env"

# Same rule as start.sh: the environment, then compose/.env, then the in-repo default.
if [[ -z "${POD_STATE_DIR:-}" && -f "$ENV_FILE" ]]; then
    POD_STATE_DIR="$(grep '^POD_STATE_DIR=' "$ENV_FILE" | head -1 | cut -d= -f2- | tr -d '[:space:]')"
fi
POD_STATE_DIR="${POD_STATE_DIR:-$ROOT/compose/state}"
LOG_DIR="$POD_STATE_DIR/logs"

case "$LOG_DIR$CONF" in
    *[[:space:]]*) echo "install-logrotate.sh: the log directory or config path contains a space; not installed" >&2; exit 2 ;;
esac

conf_text() {
    cat <<EOF
# Written by scripts/install-logrotate.sh; run by efdi-logrotate.timer every hour.
$LOG_DIR/*.log {
    daily
    maxsize 50M
    rotate 7
    compress
    copytruncate
    missingok
    notifempty
}
EOF
}

service_text() {
    cat <<EOF
# Written by scripts/install-logrotate.sh.
[Unit]
Description=Rotate the EFDI service logs ($LOG_DIR)

[Service]
Type=oneshot
ExecStart=$LOGROTATE --state $STATE $CONF
Nice=10
IOSchedulingClass=idle
EOF
}

timer_text() {
    cat <<EOF
# Written by scripts/install-logrotate.sh.
[Unit]
Description=Rotate the EFDI service logs every hour

[Timer]
OnCalendar=hourly
RandomizedDelaySec=300
Persistent=true

[Install]
WantedBy=timers.target
EOF
}

if [[ "${1:-}" == "--print" ]]; then
    echo "### $CONF"; conf_text
    echo "### $UNIT_DIR/efdi-logrotate.service"; service_text
    echo "### $UNIT_DIR/efdi-logrotate.timer"; timer_text
    exit 0
fi

command -v systemctl >/dev/null 2>&1 || { echo "install-logrotate.sh: no systemd here; the logs in $LOG_DIR are not rotated" >&2; exit 1; }
SUDO=""
[[ "$(id -u)" -eq 0 ]] || SUDO="sudo"
if [[ ! -x "$LOGROTATE" ]] && command -v apt-get >/dev/null 2>&1; then      # a clean Debian has none
    $SUDO apt-get update -qq || true
    $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq logrotate >/dev/null || true
fi
[[ -x "$LOGROTATE" ]] || { echo "install-logrotate.sh: logrotate is not installed (apt install logrotate); the logs are not rotated" >&2; exit 1; }

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
conf_text > "$tmp"
# logrotate's own check (dry run) before the file goes live.
# Checked as the caller: logrotate run as root ignores a config file it does not own, and $tmp belongs to the caller.
"$LOGROTATE" --debug --state /dev/null "$tmp" >/dev/null 2>&1 \
    || { echo "install-logrotate.sh: logrotate rejected the generated config; nothing installed" >&2; exit 1; }
$SUDO install -m 0644 "$tmp" "$CONF"
service_text | $SUDO tee "$UNIT_DIR/efdi-logrotate.service" >/dev/null
timer_text | $SUDO tee "$UNIT_DIR/efdi-logrotate.timer" >/dev/null
$SUDO systemctl daemon-reload
$SUDO systemctl enable --now efdi-logrotate.timer >/dev/null 2>&1
echo "install-logrotate.sh: efdi-logrotate.timer enabled (hourly; $LOG_DIR/*.log cut at 50 MB or daily, 7 kept)"
