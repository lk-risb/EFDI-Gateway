#!/usr/bin/env bash
# Pull the gateway's service logs to this machine for the weekly report analysis.
#   scripts/export-logs.sh [dest-dir]
# Each run makes <dest-dir>/<year>-W<week>/ (default ~/EFDI-logs) and copies every log file into it, compressed on the wire.
# Lines written since the timestamp change start with an ISO local time, so they can be filtered by day:
#   grep -h '^2026-10-1[2-8]' ~/EFDI-logs/2026-W42/dangausakis.log
# GATEWAY (user@host, required), SSH_KEY (optional ssh identity file) and REMOTE_LOGS can be set in the environment.
set -euo pipefail
GATEWAY="${GATEWAY:?set GATEWAY=user@host, the gateway to pull the logs from}"
SSH_KEY="${SSH_KEY:-}"
REMOTE_LOGS="${REMOTE_LOGS:-/gateway/state/logs/}"
dest="${1:-$HOME/EFDI-logs}/$(date +%G-W%V)"
mkdir -p "$dest"
rsync -az --partial -e "ssh ${SSH_KEY:+-i $SSH_KEY }-o BatchMode=yes" "$GATEWAY:$REMOTE_LOGS" "$dest/"
echo "logs copied to $dest ($(du -sh "$dest" | cut -f1))"
