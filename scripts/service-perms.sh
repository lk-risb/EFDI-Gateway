#!/usr/bin/env bash
# The admin container (uid/gid 10001) and the native services (the service user, e.g. gateway4) share files under
# POD_STATE_DIR: the admin writes the TAK package, the SitaWare NVG import, the endpoint rows and secrets; the native
# services read them and write their own state next to them. This puts the service user in group 10001 and makes the
# shared directories group-readable/writable, so neither side locks the other out (found 2026-12-09: TAK went dark
# because the TAK key was 10001-owned, mode 600, after the services moved from root to a service user).
#
# usage: service-perms.sh [--dry-run | --check] [service user]
#   (default user: owner of this checkout)  --check lists files the service user cannot read, exits 1 if any.
# Needs root except --check run as the service user itself. Idempotent.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
GID=10001
MODE=apply
case "${1:-}" in --dry-run|--check) MODE="${1#--}"; shift ;; esac
SVC_USER="${1:-${EFDI_SERVICE_USER:-$(stat -c %U "$ROOT")}}"
STATE="${POD_STATE_DIR:-}"
if [ -z "$STATE" ] && [ -f "$ROOT/compose/.env" ]; then
    STATE="$(sed -n 's/^POD_STATE_DIR=//p' "$ROOT/compose/.env" | tail -1)"
fi
STATE="${STATE:-$ROOT/state}"
BUNDLE="${BUNDLE_DIR:-}"
if [ -z "$BUNDLE" ] && [ -f "$ROOT/compose/.env" ]; then
    BUNDLE="$(sed -n 's/^BUNDLE_DIR=//p' "$ROOT/compose/.env" | tail -1)"
fi
# What the native services read or write; the admin's database, the router's own TLS and backups stay as they are.
SHARED=("$STATE/zenoh" "$STATE/integrations")

run() { if [ "$MODE" = dry-run ]; then echo "would: $*"; else "$@"; fi; }

if [ "$MODE" = check ]; then
    bad=0
    for d in "${SHARED[@]}"; do
        [ -d "$d" ] || continue
        while IFS= read -r f; do echo "not readable by $SVC_USER: $f"; bad=1; done < <(
            if [ "$(id -un)" = "$SVC_USER" ]; then find "$d" -path "$STATE/zenoh/tls/backbone" -prune -o -type f ! -readable -print
            else sudo -u "$SVC_USER" find "$d" -path "$STATE/zenoh/tls/backbone" -prune -o -type f ! -readable -print; fi 2>/dev/null)
    done
    exit "$bad"
fi

[ "$SVC_USER" != root ] || { echo "service user is root: nothing to do"; exit 0; }
[ "$MODE" = dry-run ] || [ "$(id -u)" -eq 0 ] || { echo "run as root (or --dry-run / --check)" >&2; exit 1; }
id "$SVC_USER" >/dev/null 2>&1 || { echo "no such user: $SVC_USER" >&2; exit 1; }

group="$(getent group "$GID" | cut -d: -f1 || true)"
if [ -z "$group" ]; then
    group=efdi
    run groupadd -g "$GID" "$group"
fi
if ! id -nG "$SVC_USER" | tr ' ' '\n' | grep -qx "$group"; then
    run usermod -aG "$group" "$SVC_USER"
    [ "$MODE" = dry-run ] || echo "added $SVC_USER to group $group ($GID): restart the native services (scripts/start.sh --restore) so they get it"
fi
for d in "${SHARED[@]}"; do
    [ -d "$d" ] || continue
    run chgrp -R "$GID" "$d"
    run find "$d" -type d -exec chmod g+rwx {} +      # the services write state files beside the admin's
    run find "$d" -type f -exec chmod g+r {} +
done
# The services write here. The containers start first and mount both folders: Docker makes a missing one as root.
[ "$MODE" = dry-run ] || mkdir -p "$STATE/logs" "$STATE/stats"
run chown -R "$SVC_USER" "$STATE/logs" "$STATE/stats"
# What the console writes outside those folders: its own certificate (the folder only, the keys in it keep their rights) and the two prefix files.
if [ -n "$BUNDLE" ] && [ -d "$BUNDLE/identity" ]; then
    run chgrp "$GID" "$BUNDLE/identity"
    run chmod g+rwx "$BUNDLE/identity"
fi
for f in "$STATE/namespace-prefix" "$STATE/data-topic-prefix"; do
    [ -f "$f" ] || continue
    run chgrp "$GID" "$f"
    run chmod g+rw "$f"
done
echo "service permissions: $SVC_USER in $group ($GID), shared state group-readable"
