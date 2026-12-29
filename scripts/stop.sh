#!/usr/bin/env bash
# stop.sh — stop native bridges/layers started by start.sh
#
# Usage:
#   ./stop.sh           # stop everything (bridges + protocols + layers + zenoh)
#   ./stop.sh native    # stop every PID-managed process; leave Docker infrastructure
#   ./stop.sh bridges   # stop source-specific bridges only
#   ./stop.sh protocols # stop reusable input protocols only
#   ./stop.sh layers    # stop TAK and SitaWare layers only
#   ./stop.sh zenoh     # stop zenoh router only
#   ./stop.sh <service> # stop one service of compose/services.list; asterix = its bridge and every category, asterix-cat48 = one of them

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"   # -P: the real folder, also when called through a symlink
COMPOSE_DIR="$SCRIPT_DIR/compose"
ENV_FILE="$SCRIPT_DIR/compose/.env"
MODE="${1:-all}"

# ── Load .env (safe — no shell re-parsing of values, same as start.sh) ────
if [[ -f "$ENV_FILE" ]]; then
    while IFS= read -r line || [[ -n "$line" ]]; do
        line="${line%%$'\r'}"
        [[ -z "$line" || "$line" == \#* ]] && continue
        [[ "$line" != *=* ]] && continue
        key="${line%%=*}"
        val="${line#*=}"
        [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
        printf -v "$key" '%s' "$val"
        # shellcheck disable=SC2163  # $key holds a variable NAME (set above via printf -v),
        # not the value to export — exporting by that name is the intended idiom here.
        export "$key"
    done < "$ENV_FILE"
fi

# Must match start.sh's in-repo default.
PID_DIR="${POD_STATE_DIR:-$SCRIPT_DIR/compose/state}/.pids"

# Canonical form of an absolute path (symlinks resolved, the file need not exist); anything else unchanged. Process paths are
# compared in this form: a service started before the install folder moved keeps the old path in its command line, and the old
# path is a symlink to the new one. An exact string match took
# such a process for a stranger, so start.sh launched a second copy of every service and stop.sh could not stop the first.
_canon() {
    if [[ "$1" == /* ]]; then realpath -m -- "$1"; else printf '%s\n' "$1"; fi
}

is_bridge_pid() {
    local pid="$1" arg compose script_dir
    [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null && [[ -r "/proc/$pid/cmdline" ]] || return 1
    compose=$(_canon "$COMPOSE_DIR"); script_dir=$(_canon "$SCRIPT_DIR")
    while IFS= read -r -d '' arg; do
        arg=$(_canon "$arg")
        # transformer/: routes run compose/../transformer/main.py, outside compose/ once resolved
        [[ "$arg" == "$compose/"* || "$arg" == "$script_dir/scripts/"* || "$arg" == "$script_dir/transformer/"* ]] && return 0
    done < "/proc/$pid/cmdline"
    return 1
}

# SIGTERM, wait up to 10 s, then SIGKILL. A service that hangs in its shutdown path
# (e.g. a Zenoh session that cannot close while its link is down) used to survive a
# plain `kill`; its PID file was removed anyway, leaving an orphan that start.sh and
# the supervisor could no longer see, running next to its own replacement.
stop_pid() {
    local pid="$1" waited=0 grace="${STOP_GRACE_S:-10}"
    kill "$pid" 2>/dev/null || return 0
    while kill -0 "$pid" 2>/dev/null && (( waited < grace * 2 )); do
        sleep 0.5
        waited=$((waited + 1))
    done
    if kill -0 "$pid" 2>/dev/null; then
        kill -9 "$pid" 2>/dev/null
        sleep 0.2
        echo "  [kill] pid $pid ignored SIGTERM for ${grace} s - sent SIGKILL"
    fi
}

stop_scripts() {
    local pattern="${1:-*}"
    if [[ ! -d "$PID_DIR" ]]; then return; fi
    for pid_file in "$PID_DIR"/$pattern.pid; do
        [[ -f "$pid_file" ]] || continue
        name="$(basename "$pid_file" .pid)"
        pid="$(cat "$pid_file")"
        if is_bridge_pid "$pid"; then
            echo "  [stop] $name (pid $pid)"
            stop_pid "$pid"
        else
            echo "  [gone] $name PID file is stale or belongs to another process"
        fi
        rm -f "$pid_file"
    done
}

stop_zenoh() {
    echo "  [stop] zenoh-router (Docker)"
    docker compose -f "$SCRIPT_DIR/compose/docker-compose.yml" stop zenoh-router 2>/dev/null || true
}

# Read only where a mode needs the names: "all" and "native" must stop everything even if the list cannot be read.
read_services() {
    # shellcheck source=scripts/_services.sh
    . "$SCRIPT_DIR/scripts/_services.sh"
    efdi_read_services "$COMPOSE_DIR/services.list" || exit 1
}

# stop_set <flag|group>  -> stops every service of compose/services.list that has this flag or is in this group
stop_set() {
    local name
    read_services
    for name in "${SERVICES[@]}"; do
        [[ " ${SVC_FLAGS[$name]} " == *" $1 "* || "${SVC_CAT[$name]}" == "$1" ]] && stop_scripts "$name"
    done
}

case "$MODE" in
    all)
        echo "=== Stopping all ==="
        stop_scripts "*"
        stop_zenoh
        ;;
    native)
        echo "=== Stopping native bridges and layers ==="
        stop_scripts "*"
        ;;
    bridges)
        echo "=== Stopping source-specific bridges ==="
        stop_set stop-bridges
        stop_scripts asterix-bridge
        ;;
    protocols)
        echo "=== Stopping input protocols ==="
        stop_scripts "asterix-cat*"
        stop_set Protocols
        ;;
    layers)
        echo "=== Stopping TAK and SitaWare layers ==="
        stop_set "C2 outputs"
        ;;
    zenoh)
        stop_zenoh
        ;;
    asterix-bridge|asterix-cat[0-9]*)      # one process of the asterix bundle, not a service of its own
        stop_scripts "$MODE"
        ;;
    *)
        read_services
        for name in "${SERVICES[@]}"; do
            [[ "$name" == "$MODE" ]] || continue
            echo "=== Stopping $MODE ==="
            stop_scripts "$MODE"
            [[ "$MODE" == "asterix" ]] && stop_scripts "asterix-*"
            [[ "$MODE" == "relay-bridge" ]] && stop_scripts "partner-*"
            echo "Done."
            exit 0
        done
        echo "Usage: $0 [all|native|bridges|protocols|layers|zenoh|<service>]"
        exit 1
        ;;
esac

echo "Done."
