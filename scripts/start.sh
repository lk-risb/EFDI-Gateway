#!/usr/bin/env bash
# start.sh — interactive EFDI service launcher
# Usage: ./start.sh [--restore]

# Intended patterns: colour escapes live in variables that are part of the printf format (SC2059), and A && B || C is used as a short if (SC2015).
# shellcheck disable=SC2059,SC2015

# A terminal this host has no terminfo entry for (kitty over ssh) makes tput/clear print "unknown terminal type" on every screen.
tput -T "${TERM:-dumb}" longname >/dev/null 2>&1 || export TERM=xterm-256color

# ── OS facts first, in the RutOS login-banner layout ─────────────────────
# shellcheck source=/dev/null
. "$(dirname "${BASH_SOURCE[0]}")/_deps.sh"
_b="$(dirname "${BASH_SOURCE[0]}")/_banner.sh"
# shellcheck source=/dev/null
[[ -f "$_b" ]] && { . "$_b"; os_banner; }

# ── Startup banner (an ASCII splash) ──────
if [[ -t 1 ]]; then
    # NATO flag blue #004990: exact on a truecolor terminal, the nearest 256-colour entry (24) on an xterm-256color one, standard blue on a plain console (the Proxmox/Linux console has no 24-bit colour and would show cyan)
    case "${COLORTERM:-}" in *truecolor*|*24bit*) _NB='\033[38;2;0;73;144m' ;; *) if [ "$(tput colors 2>/dev/null || echo 8)" -ge 256 ] 2>/dev/null; then _NB='\033[38;5;24m'; else _NB='\033[0;34m'; fi ;; esac
    echo -e "$_NB"
fi
cat <<'BANNER'
=====================================================================
 _____ _____ ____ ___    ____    _  _____ _______        ___ __   __
| ____|  ___|  _ \_ _|  / ___|  / \|_   _| ____\ \      / / \\ \ / /
|  _| | |_  | | | | |  | |  _  / _ \ | | |  _|  \ \ /\ / / _ \\ V /
| |___|  _| | |_| | |  | |_| |/ ___ \| | | |___  \ V  V / ___ \| |
|_____|_|   |____/___|  \____/_/   \_\_| |_____|  \_/\_/_/   \_\_|
=====================================================================
BANNER
if [[ -t 1 ]]; then
    echo -e '\033[0m'
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"   # -P: the real folder, also when called through a symlink
COMPOSE_DIR="$SCRIPT_DIR/compose"
ENV_FILE="$SCRIPT_DIR/compose/.env"
VENV="$COMPOSE_DIR/venv"

# ── Load .env (safe — no shell re-parsing of values) ──────────────────────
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

# Wrong values (a port of 70000, a latitude of 95, a bad address) are named here instead of misbehaving later; EFDI_CONFIG_STRICT=1 stops the start.
if [[ -f "$ENV_FILE" ]] && ! python3 "$COMPOSE_DIR/control/config_check.py" "$ENV_FILE"; then
    [[ "${EFDI_CONFIG_STRICT:-0}" == "1" ]] && { echo "Fix compose/.env first (EFDI_CONFIG_STRICT=1)." >&2; exit 1; }
fi

if [[ -z "${EFDI_CONTROL_TOKEN:-}" && -n "${ZENOH_ADMIN_SECRET_KEY:-}" ]]; then
    EFDI_CONTROL_TOKEN="$(printf 'efdi-control-v1:%s' "$ZENOH_ADMIN_SECRET_KEY" | sha256sum | awk '{print $1}')"
    export EFDI_CONTROL_TOKEN
fi

export ZENOH_LOCAL_ENDPOINT="${ZENOH_LOCAL_ENDPOINT:-tcp/127.0.0.1:7448}"
# Exported (not just used to derive EFDI_CERT_DIR) so native Python bridges and
# the containerized admin can share the same certificate location. Defaults
# inside the repo, under compose/certs/ — gitignored, admins drop the router's
# certificates here rather than scattering them somewhere in $HOME.
export BUNDLE_DIR="${BUNDLE_DIR:-$SCRIPT_DIR/compose/certs}"
# A checkout pulled by hand (not through update.sh) still has the old directory names: move them before anything reads them.
[[ -x "$SCRIPT_DIR/scripts/migrate-layout.sh" ]] && "$SCRIPT_DIR/scripts/migrate-layout.sh" --execute >/dev/null 2>&1 || true
export EFDI_CERT_DIR="$BUNDLE_DIR/identity"    # the folder the console mounts as /certs/efdi; never from .env, where one value would stand for both

# Runtime state (logs, PID files, Zenoh's own config/certs under
# ${POD_STATE_DIR}/zenoh/...) defaults inside the repo, under compose/state/ —
# gitignored, keeps every path a dev needs to find in one place instead of
# scattered across $HOME. Exported (not just a local default) because
# `docker compose` (invoked later for zenoh-router) needs it in the real
# environment to interpolate ${POD_STATE_DIR} in volume paths — it has no
# access to this script's own defaulting logic.
export POD_STATE_DIR="${POD_STATE_DIR:-$SCRIPT_DIR/compose/state}"
# The console shows the services' counters from this folder; without it they went to a folder nothing reads.
export EFDI_STATS_DIR="${EFDI_STATS_DIR:-$POD_STATE_DIR/stats}"
# Host-launched bridges read the same prefix state file the admin writes.
export NAMESPACE_PREFIX_FILE="${POD_STATE_DIR}/namespace-prefix"
export DATA_NAMESPACE_PREFIX_FILE="${POD_STATE_DIR}/data-topic-prefix"
export PYTHONPATH="$COMPOSE_DIR/../transformer:$COMPOSE_DIR/../transformer/control:$COMPOSE_DIR/generated:$COMPOSE_DIR/generated/protocols:$COMPOSE_DIR:$COMPOSE_DIR/control${PYTHONPATH:+:$PYTHONPATH}"
export TRANSLATOR_CHECKS_MODULE="${TRANSLATOR_CHECKS_MODULE:-protocols.vendors.random.fusion_checks}"   # the gateway's fusion checks; transformer/ stays identical to the partners' copy
LOG_DIR="$POD_STATE_DIR/logs"
PID_DIR="$POD_STATE_DIR/.pids"
LAUNCHER_STATE_FILE="$POD_STATE_DIR/launcher-state.env"
mkdir -p "$LOG_DIR" "$PID_DIR" "$EFDI_STATS_DIR"
# mediamtx (native process, run as this user) writes recordings here; the
# zenoh-admin container bind-mounts the same path read-only for the Streams
# tab. Created up front so Docker never auto-creates it as root first —
# that would leave mediamtx unable to write into its own recording dir.
mkdir -p "$COMPOSE_DIR/bridges/vendors/mediamtx/recordings"

# ── Ensure venv ────────────────────────────────────────────────────────────
if [[ ! -x "$VENV/bin/python3" ]]; then
    echo "Creating venv at $VENV…"
    python3 -m venv "$VENV"
    pip_dep_args "$SCRIPT_DIR" "$COMPOSE_DIR/requirements.txt"
    "$VENV/bin/python3" -m pip install --quiet "${PIP_DEP_ARGS[@]}"
    echo "Venv ready."
fi
PYTHON="$VENV/bin/python3"
if ! "$PYTHON" -c 'import grpc_tools.protoc, google.protobuf, zenoh, defusedxml' 2>/dev/null; then
    pip_dep_args "$SCRIPT_DIR" "$COMPOSE_DIR/requirements.txt"
    "$PYTHON" -m pip install --quiet "${PIP_DEP_ARGS[@]}"
fi
EFDI_PROTOC_PYTHON="$PYTHON" "$SCRIPT_DIR/scripts/generate-protobuf.sh" >/dev/null

# ── ANSI colors (only when stdout is a terminal) ───────────────────────────
if [[ -t 1 ]]; then
    R='\033[0m' BOLD='\033[1m' DIM='\033[2m'
    GREEN='\033[32m' YELLOW='\033[33m' NATO_BLUE="$_NB"
else
    R='' BOLD='' DIM='' GREEN='' YELLOW='' NATO_BLUE=''
fi

# ── Service registry ───────────────────────────────────────────────────────
# Names, groups and descriptions: compose/services.list. What each needs to start (svc_ready) and its command (launch) are below.
# shellcheck source=scripts/_services.sh
. "$SCRIPT_DIR/scripts/_services.sh"
efdi_read_services "$COMPOSE_DIR/services.list" || exit 1

# Restore only non-secret launcher choices. Explicit compose/.env values win;
# remembered addresses are fallbacks for values that were left blank there.
# The file is parsed as data, never sourced, so punctuation in a URL cannot be
# evaluated as shell syntax.
REMEMBERED_SERVICES=""
load_launcher_state() {
    [[ -f "$LAUNCHER_STATE_FILE" ]] || return
    local line key val
    while IFS= read -r line || [[ -n "$line" ]]; do
        line="${line%%$'\r'}"
        [[ -z "$line" || "$line" == \#* || "$line" != *=* ]] && continue
        key="${line%%=*}"
        val="${line#*=}"
        case "$key" in
            SELECTED_SERVICES)
                REMEMBERED_SERVICES="$val"
                ;;
            TAK_HOST|TAK_HOST_FALLBACK|TAK_HOST_TAILSCALE|TAK_TLS_SERVER_NAME|\
            STANAG4609_SRT_URL|STANAG4609_SOURCE|\
            SAPIENT_HOST|STANAG4586_HOST|STANAG4586_PROFILE|NFFI_HOST|NFFI_PORT)
                if [[ -z "${!key:-}" ]]; then
                    printf -v "$key" '%s' "$val"
                    # shellcheck disable=SC2163  # $key names the variable to export.
                    export "$key"
                fi
                ;;
        esac
    done < "$LAUNCHER_STATE_FILE"
}

save_launcher_state() {
    local tmp="${LAUNCHER_STATE_FILE}.tmp.$$" selected="" svc key
    for svc in "${SERVICES[@]}"; do
        [[ "${sel[$svc]:-0}" == "1" ]] || continue
        selected+="${selected:+,}$svc"
    done

    umask 077
    {
        printf '# EFDI launcher memory: selections and endpoint addresses only.\n'
        printf 'SELECTED_SERVICES=%s\n' "$selected"
        for key in TAK_HOST TAK_HOST_FALLBACK TAK_HOST_TAILSCALE TAK_TLS_SERVER_NAME \
                   STANAG4609_SRT_URL STANAG4609_SOURCE \
                   SAPIENT_HOST STANAG4586_HOST STANAG4586_PROFILE NFFI_HOST NFFI_PORT; do
            # A URL with user-info may contain credentials. Use it for this run,
            # but never copy it into persistent launcher memory.
            [[ -n "${!key:-}" && "${!key}" != *://*@* ]] && \
                printf '%s=%s\n' "$key" "${!key}"
        done
    } > "$tmp"
    mv -f "$tmp" "$LAUNCHER_STATE_FILE"
}

load_launcher_state
RESTORE_ONLY=0
if [[ "${1:-}" == "--restore" ]]; then
    RESTORE_ONLY=1
    export EFDI_NONINTERACTIVE=1
fi

# ── Ready check — 0=can start, 1=missing config ───────────────────────────
# Services listed in EFDI_DISABLED_SERVICES (space or comma separated, set in compose/.env) are
# never started by this script or by the supervisor, so one can be kept off across restarts
# without editing the code, e.g. EFDI_DISABLED_SERVICES="mqtt tak_alert_layer".
svc_disabled() {
    local d
    for d in ${EFDI_DISABLED_SERVICES//,/ }; do
        [[ "$d" == "$1" ]] && return 0
    done
    return 1
}

tak_address_set() { [[ -n "${TAK_HOST:-}${TAK_HOST_FALLBACK:-}${TAK_HOST_TAILSCALE:-}" ]]; }

# Ready means: launch() below starts it without a question. A selected service that is not ready is no fault for the check after an update.
svc_ready() {
    svc_disabled "$1" && return 1
    case "$1" in
        zenoh|meteolt|\
        dronuradaras|dangausakis|deepstate|mapa|dronestrikemap|geoconfirmed|nffi|ffi|track-fusion|\
        cap|sensor-health|mission-route)
            return 0 ;;
        admin-control) [[ -n "${ZENOH_ADMIN_SECRET_KEY:-}" || -n "${EFDI_CONTROL_TOKEN:-}" ]] ;;
        swarm-cert-renewer)
            [[ "${EFDI_SWARM_CA_URL:-}" == https://* && -f "${POD_STATE_DIR}/zenoh/tls/swarm/connect-cert.pem" &&
               -f "${POD_STATE_DIR}/zenoh/tls/swarm/connect-key.pem" && -f "${POD_STATE_DIR}/zenoh/tls/swarm/efdi-ca-root.pem" ]] ;;
        cert-renewer)
            [[ -n "${EFDI_STEP_CA_URL:-}" &&
               "${EFDI_STEP_CA_URL}" == https://* &&
               -f "${EFDI_STEP_RENEW_CERT_PATH:-${EFDI_CERT_DIR}/${PARTNER_NAMESPACE}-cert.pem}" &&
               -f "${EFDI_STEP_RENEW_KEY_PATH:-${EFDI_CERT_DIR}/${PARTNER_NAMESPACE}-key.pem}" ]]
            ;;
        asterix) asterix_configured ;;
        presence) [[ -n "${PARTNER_NAMESPACE:-}" ]] ;;
        router-watchdog) [[ "${ROUTER_WATCHDOG:-1}" != "0" ]] ;;
        ntfy-alerts)  [[ -n "${NTFY_URL:-}" ]] ;;
        mqtt)         return 0 ;;
        mqtt-raw)     [[ "${MQTT_HOST:-}" ]] ;;
        sapient-raw|stanag4586-raw) return 0 ;;  # TCP listeners, default ports 7001 and 4586
        stanag4609-raw) [[ "${STANAG4609_SRT_URL:-}" ]] ;;
        stanag5516-raw) return 0 ;;  # UDP listener, default port 3010
        tak_layer|tak_alert_layer|tak-bridge) tak_address_set ;;
        nffi-bridge)  [[ -n "${NFFI_HOST:-}" && -n "${NFFI_PORT:-}" ]] ;;
        ffi-bridge)   [[ -n "${FFI_HOST:-}" && -n "${FFI_PORT:-}" ]] ;;
        sapient) return 0 ;;
        cot-in) [[ "${COT_UDP_PORT:-}" || "${COT_TCP_PORT:-}" ]] ;;
        stanag4586) [[ "${STANAG4586_PROFILE:-}" == "legacy_ed3_approx" &&
                       ( "${STANAG4586_ZENOH_RAW:-}" == "1" || -n "${STANAG4586_HOST:-}" ) ]] ;;
        stanag4609) [[ "${STANAG4609_SRT_URL:-}" ]] ;;
        stanag5516) return 0 ;;  # UDP listener, default port 3010
        # sitaware_layer serves a feed, so it needs a port to listen on.
        sitaware_layer) [[ -n "${SITAWARE_HQ_NVG_PORT:-}" ]] ;;
        nffi_layer) [[ -n "${NFFI_LAYER_PORT:-}" || -n "${NFFI_LAYER_CONNECT:-}" ]] ;;
        ffi_layer) [[ -n "${FFI_LAYER_PORT:-}" || -n "${FFI_LAYER_CONNECT:-}" ]] ;;
        # its API and its config run commands (runOn*): never without the API password, never with a command in the config
        mediamtx) [[ -n "${MEDIAMTX_API_PASS:-}" && -n "${MEDIAMTX_PUBLISH_PASS:-}" ]] && ! grep -qiE '^[[:space:]]*runOn' "$COMPOSE_DIR/bridges/vendors/mediamtx/mediamtx.yml" ;;
        generic_json) return 0 ;;  # always ready; no-op until something publishes on its raw input topic
        geojson) return 0 ;;  # same as generic_json
        camera_sites) return 0 ;;  # same as generic_json/geojson
        video-zenoh-bridge)
            # install.sh/update.sh/health.sh each run scripts/ensure-gst-zenoh.sh
            # to provision this automatically (GStreamer + a built
            # gst-plugin-zenoh) — best-effort, so a host where that hasn't
            # completed yet (or failed) just reports not-ready here instead
            # of start.sh crashing trying to launch it.
            command -v "${VIDEO_ZENOH_GST_LAUNCH_BIN:-gst-launch-1.0}" >/dev/null 2>&1 || return 1
            GST_PLUGIN_PATH="${VIDEO_ZENOH_PLUGIN_PATH:-}${VIDEO_ZENOH_PLUGIN_PATH:+:}${GST_PLUGIN_PATH:-}" \
                gst-inspect-1.0 zenohsrc >/dev/null 2>&1
            ;;
        video-autodetect)
            command -v "${VIDEO_AUTODETECT_FFMPEG:-ffmpeg}" >/dev/null 2>&1       # needs ffmpeg; mediamtx itself is a separate service
            ;;
        video-klv)
            command -v "${VIDEO_KLV_FFMPEG:-ffmpeg}" >/dev/null 2>&1               # needs ffmpeg and mediamtx's API (loopback)
            ;;
        translated-ingest)
            return 0                                                               # always ready: it also adopts the partner roots the relay-bridge creates
            ;;
        *)        return 0 ;;
    esac
}

# Short config note shown in status column when not ready
svc_hint() {
    local _n
    svc_disabled "$1" && { echo "disabled by EFDI_DISABLED_SERVICES"; return; }
    case "$1" in
        mediamtx) [[ -n "${MEDIAMTX_API_PASS:-}" && -n "${MEDIAMTX_PUBLISH_PASS:-}" ]] || { echo "needs MEDIAMTX_API_PASS and MEDIAMTX_PUBLISH_PASS in compose/.env (scripts/update.sh adds them)"; return; }
                  grep -qiE '^[[:space:]]*runOn' "$COMPOSE_DIR/bridges/vendors/mediamtx/mediamtx.yml" \
                      && { echo "mediamtx.yml holds a runOn* command: refused (the console never writes one; check who did)"; return; } ;;
        asterix) asterix_configured && echo "ASTERIX family bundle" || echo "no radar port or address set (CAT<N>_PORT, ASTERIX_PORT, CAT62_HOST)" ;;
        ntfy-alerts) echo "NTFY_URL not set" ;;
        nffi-bridge) echo "NFFI_HOST and NFFI_PORT not set" ;;
        ffi-bridge) echo "FFI_HOST and FFI_PORT not set" ;;
        mqtt-raw) echo "MQTT_HOST not set" ;;
        sapient-raw) echo "TCP port ${SAPIENT_RAW_PORT:-7001}" ;;
        stanag4586-raw) echo "TCP port ${STANAG4586_RAW_PORT:-4586}" ;;
        stanag4609-raw) echo "STANAG4609_SRT_URL not set" ;;
        stanag5516-raw) echo "UDP port ${STANAG5516_PORT:-3010}" ;;
        sapient)
            # This function only DESCRIBES a service — it must never launch one.
            # A stray _start here (copy-pasted from launch()) meant that merely
            # asking sapient for its status hint started it.
            if [[ "${SAPIENT_ZENOH_RAW:-}" == "1" ]]; then
                echo "zenoh raw ${SAPIENT_RAW_TOPIC:-(default topic)}"
            elif [[ "${SAPIENT_LISTEN_PORT:-}" ]]; then
                echo "listen ${SAPIENT_BIND:-127.0.0.1}:${SAPIENT_LISTEN_PORT}"
            elif [[ "${SAPIENT_HOST:-}" ]]; then
                echo "${SAPIENT_HOST}:${SAPIENT_PORT:-7001}"
            else
                echo "will prompt for address"
            fi ;;
        cot-in)
            if [[ "${COT_UDP_PORT:-}" ]]; then
                echo "UDP ${COT_BIND:-127.0.0.1}:${COT_UDP_PORT}"
            elif [[ "${COT_TCP_PORT:-}" ]]; then
                echo "TCP ${COT_BIND:-127.0.0.1}:${COT_TCP_PORT}"
            else
                echo "COT_UDP_PORT or COT_TCP_PORT not set"
            fi ;;
        stanag4586) echo "set STANAG4586_PROFILE=legacy_ed3_approx plus a 4586 source" ;;
        stanag4609) echo "STANAG4609_SRT_URL not set (ingest via stanag4609-raw)" ;;
        stanag5516) echo "UDP port ${STANAG5516_PORT:-3010}" ;;
        sitaware_layer)
            if [[ -n "${SITAWARE_HQ_NVG_PORT:-}" ]]; then
                echo "serving ${SITAWARE_HQ_NVG_BIND:-127.0.0.1}:${SITAWARE_HQ_NVG_PORT}${SITAWARE_HQ_NVG_PATH:-/nvg}"
            else
                echo "SITAWARE_HQ_NVG_PORT not set"
            fi ;;
        nffi_layer)
            if [[ -n "${NFFI_LAYER_CONNECT:-}" ]]; then
                echo "connecting out to ${NFFI_LAYER_CONNECT}"
            elif [[ -n "${NFFI_LAYER_PORT:-}" ]]; then
                echo "serving NFFI on ${NFFI_LAYER_BIND:-127.0.0.1}:${NFFI_LAYER_PORT}"
            else
                echo "NFFI_LAYER_CONNECT or NFFI_LAYER_PORT not set"
            fi ;;
        ffi_layer)
            if [[ -n "${FFI_LAYER_CONNECT:-}" ]]; then
                echo "connecting out to ${FFI_LAYER_CONNECT}"
            elif [[ -n "${FFI_LAYER_PORT:-}" ]]; then
                echo "serving FFI on ${FFI_LAYER_BIND:-127.0.0.1}:${FFI_LAYER_PORT}"
            else
                echo "FFI_LAYER_CONNECT or FFI_LAYER_PORT not set"
            fi ;;
        tak-bridge)
            if [[ "${TAK_HOST:-}" ]]; then
                _n=0; [[ "${TAK_HOST_FALLBACK:-}" ]] && ((_n++)); [[ "${TAK_HOST_TAILSCALE:-}" ]] && ((_n++))
                ((_n)) && echo "${TAK_HOST}:${TAK_INGEST_PORT:-${TAK_PORT:-8089}} (+${_n} fallback)" || echo "${TAK_HOST}:${TAK_INGEST_PORT:-${TAK_PORT:-8089}}"
            else
                echo "TAK_HOST not set (a start from the terminal asks for it)"
            fi ;;
        tak_layer|tak_alert_layer)
            if [[ "${TAK_HOST:-}" ]]; then
                _n=0; [[ "${TAK_HOST_FALLBACK:-}" ]] && ((_n++)); [[ "${TAK_HOST_TAILSCALE:-}" ]] && ((_n++))
                ((_n)) && echo "${TAK_HOST}:${TAK_INGEST_PORT:-${TAK_PORT:-8089}} (+${_n} fallback)" || echo "${TAK_HOST}:${TAK_INGEST_PORT:-${TAK_PORT:-8089}}"
            else
                echo "TAK_HOST not set (a start from the terminal asks for it)"
            fi ;;
        *)        echo "" ;;
    esac
}

# Canonical form of an absolute path (symlinks resolved, the file need not exist); anything else unchanged. Process paths are
# compared in this form: a service started before the install folder moved keeps the old path in its command line, and the old
# path is a symlink to the new one. An exact string match took
# such a process for a stranger, so start.sh launched a second copy of every service and stop.sh could not stop the first.
_canon() {
    if [[ "$1" == /* ]]; then realpath -m -- "$1"; else printf '%s\n' "$1"; fi
}

is_bridge_pid() {
    local pid="$1" expected_script="${2:-}" arg compose script_dir want_compose="" want_root=""
    [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null && [[ -r "/proc/$pid/cmdline" ]] || return 1
    compose=$(_canon "$COMPOSE_DIR"); script_dir=$(_canon "${SCRIPT_DIR:-}")
    # The expected path goes through the same _canon: a transformer route runs compose/../transformer/main.py, which is outside
    # compose/ once resolved (and the venv python3 resolves to /usr/bin), so both compose/ and transformer/ count as ours.
    [[ -n "$expected_script" ]] && { want_compose=$(_canon "$COMPOSE_DIR/$expected_script"); want_root=$(_canon "${SCRIPT_DIR:-}/$expected_script"); }
    local efdi_process=1
    while IFS= read -r -d '' arg; do
        arg=$(_canon "$arg")
        if [[ -n "$expected_script" ]]; then
            [[ "$arg" == "$want_compose" || "$arg" == "$want_root" ]] && return 0
        elif [[ "$arg" == "$compose/"* || "$arg" == "$script_dir/transformer/"* ]]; then
            return 0
        fi
        [[ "$arg" == "$compose/"* || "$arg" == "$script_dir/transformer/"* ]] && efdi_process=0
    done < "/proc/$pid/cmdline"
    # A service's implementation may change during an upgrade (for example, a
    # service's script moving between layers/ and bridges/). Treat
    # the PID-file's still-live EFDI process as running until an explicit stop
    # or restart removes it; otherwise a normal launcher run can duplicate the
    # same Zenoh subscriber.
    [[ "$efdi_process" == "0" ]]
}

# True when some OTHER service's pidfile already claims this PID. Several
# services run the SAME script with different arguments — asterix runs cat.py
# once per --category — so a bare script match is not enough to decide ownership.
pid_claimed_by_other() {
    local candidate="$1" own_file="$2" other other_pid
    for other in "$PID_DIR"/*.pid; do
        [[ -f "$other" && "$other" != "$own_file" ]] || continue
        IFS= read -r other_pid < "$other" || continue
        [[ "$other_pid" == "$candidate" ]] && return 0
    done
    return 1
}

pid_has_args() {
    local pid="$1"
    shift
    local expected arg found
    local -a actual=()
    [[ -r "/proc/$pid/cmdline" ]] || return 1
    while IFS= read -r -d '' arg; do
        actual+=("$arg")
    done < "/proc/$pid/cmdline"
    for expected in "$@"; do
        [[ -n "$expected" ]] || continue
        found=1
        for arg in "${actual[@]}"; do
            if [[ "$arg" == "$expected" ]]; then
                found=0
                break
            fi
        done
        (( found == 0 )) || return 1
    done
}

is_running() {
    local f="$PID_DIR/$1.pid" pid cmd live_pid
    if [[ "$1" == "asterix" && -z "${2:-}" ]]; then
        local child
        for child in "$PID_DIR"/asterix-*.pid; do
            [[ -f "$child" ]] && is_running "$(basename "$child" .pid)" && return 0
        done
        return 1
    fi
    if [[ -f "$f" ]]; then
        IFS= read -r pid < "$f"
        # A PID another service already owns is not this service's process; the
        # pidfile is stale from a previous mis-adoption. Fall through to the
        # scan below rather than reporting a sibling's process as ours.
        if ! pid_claimed_by_other "$pid" "$f" &&
           is_bridge_pid "$pid" "${2:-}" &&
           pid_has_args "$pid" "${@:3}"; then
            return 0
        fi
    fi
    cmd="${2:-}"
    [[ -n "$cmd" ]] || return 1
    while IFS= read -r live_pid; do
        # Never adopt a process another service started. Without this, the
        # second service sharing a script is reported "already running" and is
        # silently never launched.
        pid_claimed_by_other "$live_pid" "$f" && continue
        if is_bridge_pid "$live_pid" "$cmd" &&
           pid_has_args "$live_pid" "${@:3}"; then
            printf '%s\n' "$live_pid" > "$f"
            return 0
        fi
    done < <(pgrep -f "$cmd" 2>/dev/null || true)
    return 1
}

# Prompt for a single server address (blank to skip). One flat network routed
# entirely over the VPN mesh here, so there's no separate LAN-vs-NetBird
# address to ask for.
#   _prompt_address <label> <addr_var>
_prompt_address() {
    local label="$1" addr_var="$2"
    if [[ "${EFDI_NONINTERACTIVE:-}" == "1" ]]; then
        printf -v "$addr_var" '%s' ""
        return
    fi
    local addr_in
    read -rp "$(printf "  ${BOLD}${label} IP/URL${R} (blank to skip): ")" addr_in
    printf -v "$addr_var" '%s' "$addr_in"
}

_prompt_secret() {
    local label="$1" value_var="$2" value
    if [[ "${EFDI_NONINTERACTIVE:-}" == "1" ]]; then
        printf -v "$value_var" '%s' ""
        return
    fi
    read -rsp "$(printf "  ${BOLD}%s${R} (blank to skip): " "$label")" value
    echo
    printf -v "$value_var" '%s' "$value"
}

# The services see the program read-only (confine.sh) and so cannot keep compiled files themselves: do it here (0.1 s when nothing changed).
"$PYTHON" -m compileall -q "$COMPOSE_DIR"/{bridges,protocols,layers,control,generated} "$SCRIPT_DIR/transformer" >/dev/null 2>&1 || true

# ── Launch helpers ─────────────────────────────────────────────────────────
# Nearly every registered service opens a Zenoh session within its first few
# lines (protocols.gateway.open_session()) and, until this existed, each one
# discovered a not-yet-ready router the hard way: a failed connect, then its
# own internal "retry in 10s" loop, logged as an alarming-looking error. The
# launcher's own `zenoh)` case already waits up to 20s for the router's
# Docker healthcheck before this function is ever reached *when start.sh
# drives the whole startup sequence itself* — but at least one other,
# unidentified mechanism also launches these same services at boot (found
# live: every native service already running within a minute of a VM
# reboot, with nothing in systemd/cron/rc.local/cloud-init/qemu-guest-agent
# hooks to explain it), and that path does not share this ordering. Rather
# than chase an unknown caller, every spawn path converges here — so this
# is where the wait belongs, regardless of who's asking. Cheap when the
# router's already up (one instant TCP connect); only actually waits during
# the exact startup race this is for.
_wait_for_zenoh() {
    local host="127.0.0.1" port="${ZENOH_LOCAL_TCP_PORT:-7448}" waited=0
    while (( waited < 15 )); do
        (exec 3<>"/dev/tcp/$host/$port") 2>/dev/null && { exec 3>&-; return 0; }
        sleep 0.5
        waited=$((waited + 1))
    done
    return 1  # Give up quietly — the service's own reconnect loop is still the backstop.
}

# SIGTERM, wait up to 10 s, then SIGKILL (same as stop.sh's stop_pid).
stop_pid() {
    local pid="$1" waited=0 grace="${STOP_GRACE_S:-10}"
    kill "$pid" 2>/dev/null || return 0
    while kill -0 "$pid" 2>/dev/null && (( waited < grace * 2 )); do
        sleep 0.5
        waited=$((waited + 1))
    done
    kill -0 "$pid" 2>/dev/null && kill -9 "$pid" 2>/dev/null
    return 0
}

# Stop leftover copies of a service whose script moved (layers/tak_layer.py ->
# layers/vendors/tak/tak_layer.py): same file name under $COMPOSE_DIR at a different
# path, same arguments, owned by no pidfile. is_running() and the supervisor only look
# for the CURRENT path, so such a copy is invisible to them and would keep publishing
# next to the new one (two tak_layers = duplicate markers and two TAK sessions that
# evict each other).
#   retire_moved_instances <name> <rel-script-path> [args...]
retire_moved_instances() {
    local name="$1" script="$2" base pid arg moved compose
    shift 2
    base="${script##*/}"
    compose=$(_canon "$COMPOSE_DIR")
    while IFS= read -r pid; do
        [[ "$pid" =~ ^[0-9]+$ && "$pid" != "$$" && -r "/proc/$pid/cmdline" ]] || continue
        pid_claimed_by_other "$pid" "$PID_DIR/$name.pid" && continue
        moved=1
        while IFS= read -r -d '' arg; do
            arg=$(_canon "$arg")
            [[ "$arg" == "$compose/"*"/$base" && "$arg" != "$compose/$script" ]] && moved=0
        done < "/proc/$pid/cmdline"
        (( moved == 0 )) || continue
        pid_has_args "$pid" "$@" || continue
        printf "  ${DIM}[retire]${R} %-16s pid %s runs a moved copy of this script\n" "$name" "$pid"
        stop_pid "$pid"
    done < <(pgrep -f "/$base" 2>/dev/null || true)
}

# A service whose code moved to another script while it was running: the old process is still in memory, owns the pid
# file and, for the TAK layer, holds the one TAK session its client certificate may have. Stop it before the new
# script starts, or two senders evict each other. tak_layer.py (sender) became tak_bridge.py --direction out.
retire_legacy_script() {   # retire_legacy_script <name>
    local legacy pid
    case "$1" in
        tak_layer) legacy="layers/vendors/tak/tak_layer.py" ;;
        sitaware_layer) legacy="layers/vendors/tak/systematic/sitaware_layer.py" ;;
        *) return 0 ;;
    esac
    while IFS= read -r pid; do
        [[ "$pid" =~ ^[0-9]+$ && "$pid" != "$$" && -r "/proc/$pid/cmdline" ]] || continue
        pid_claimed_by_other "$pid" "$PID_DIR/$1.pid" && continue
        tr '\0' '\n' < "/proc/$pid/cmdline" | grep -qx "$COMPOSE_DIR/$legacy" || continue
        printf "  ${DIM}[retire]${R} %-16s pid %s runs the old %s\n" "$1" "$pid" "$legacy"
        stop_pid "$pid"
    done < <(pgrep -f "$COMPOSE_DIR/$legacy" 2>/dev/null || true)
}

# The units poll (sitaware_bridge.py in any direction but `out`) is not a service any more, so no `_start` ever replaces a
# running one: stop it here, both the single service and the console's per-target rows, and drop their pid files.
retire_units_poll() {
    local want pid arg args is_poll
    want=$(_canon "$COMPOSE_DIR/bridges/vendors/sitaware/sitaware_bridge.py")
    while IFS= read -r pid; do
        [[ "$pid" =~ ^[0-9]+$ && "$pid" != "$$" && -r "/proc/$pid/cmdline" ]] || continue
        args=()
        while IFS= read -r -d '' arg; do args+=("$arg"); done < "/proc/$pid/cmdline"
        [[ "${args[0]:-}" =~ (^|/)python[^/]*$ ]] || continue            # not an editor or a pager holding the file
        is_poll=0
        for arg in "${args[@]:1}"; do
            [[ "$arg" == out || "$arg" == --direction=out ]] && { is_poll=0; break; }   # the NVG feed
            [[ "$(_canon "$arg")" == "$want" ]] && is_poll=1
        done
        (( is_poll )) || continue
        printf "  ${DIM}[retire]${R} %-16s pid %s\n" sitaware "$pid"
        stop_pid "$pid"
    done < <(pgrep -f "/sitaware_bridge.py" 2>/dev/null || true)
    rm -f "$PID_DIR"/sitaware.pid "$PID_DIR"/sitaware-ingress-*.pid "$PID_DIR"/sitaware-ingress-*.hash
}

_start() {   # _start <name> <rel-script-path> [args…]
    local name="$1"; shift
    local script="$1"; shift
    retire_legacy_script "$name"
    local pid_file="$PID_DIR/$name.pid"
    if is_running "$name" "$script" "$@"; then
        printf "  ${DIM}[skip]${R}  %-16s already running (pid %s)\n" "$name" "$(cat "$pid_file")"
        return
    fi
    rm -f "$pid_file"
    retire_moved_instances "$name" "$script" "$@"
    _wait_for_zenoh
    ( exec setsid "$SCRIPT_DIR/scripts/confine.sh" "$name" "$PYTHON" "$COMPOSE_DIR/$script" "$@" >> "$LOG_DIR/$name.log" 2>&1 ) &
    echo $! > "$pid_file"
    printf "  ${GREEN}[start]${R} %-16s pid %s\n" "$name" "$!"
}

# Same as _start but execs a native binary directly — no Python interpreter.
# is_bridge_pid() only checks that "$COMPOSE_DIR/$script" appears literally in
# the process's argv, so this is a drop-in for any registered service whose
# implementation isn't a Python script.
_start_bin() {   # _start_bin <name> <rel-binary-path> [args…]
    local name="$1"; shift
    local script="$1"; shift
    local pid_file="$PID_DIR/$name.pid"
    if is_running "$name" "$script" "$@"; then
        printf "  ${DIM}[skip]${R}  %-16s already running (pid %s)\n" "$name" "$(cat "$pid_file")"
        return
    fi
    if [[ ! -x "$COMPOSE_DIR/$script" ]]; then
        printf "  ${YELLOW}[skip]${R}  %-16s binary missing: compose/%s (run scripts/install-mediamtx.sh)\n" "$name" "$script"
        return
    fi
    rm -f "$pid_file"
    retire_moved_instances "$name" "$script" "$@"
    _wait_for_zenoh
    ( cd "$(dirname "$COMPOSE_DIR/$script")" && exec setsid "$SCRIPT_DIR/scripts/confine.sh" "$name" "$COMPOSE_DIR/$script" "$@" >> "$LOG_DIR/$name.log" 2>&1 ) &
    echo $! > "$pid_file"
    printf "  ${GREEN}[start]${R} %-16s pid %s\n" "$name" "$!"
}

asterix_category_uses_raw() {
    local wanted="$1" item
    [[ -n "${ASTERIX_PORT:-}" ||
       -n "${ASTERIX_ZENOH_UPSTREAM_ENDPOINT:-}" ]] || return 1
    IFS=',' read -r -a _asterix_categories <<< "${ASTERIX_CATEGORIES:-34,48}"
    for item in "${_asterix_categories[@]}"; do
        item="${item//[[:space:]]/}"
        [[ "$item" == "$wanted" ]] && return 0
    done
    return 1
}

ASTERIX_CATEGORIES_READ=(1 2 4 7 8 9 10 11 15 16 17 18 19 20 21 23 25 32 33 34 48 61 63 65 129 150 151 152 153 204 205 237 238 239 240 244 247 253 62)

# How the receiver of one category gets its data (a source of its route); 1 when nothing is set for it. Category 62 can also dial a tracker.
asterix_source() {
    local port="CAT$1_PORT" tcp="CAT$1_TCP" host="${CAT62_HOST:-${RADAR_HOST:-}}"
    if [[ "$1" == 62 ]]; then
        if [[ -n "$host" && "$host" != "127.0.0.1" ]]; then echo tcp_connect
        elif [[ "${CAT62_UDP:-}" == "1" ]]; then echo udp_listen
        else return 1; fi
    elif [[ -z "${!port:-}" ]]; then return 1
    elif [[ "${!tcp:-}" == "1" ]]; then echo tcp_listen
    else echo udp_listen; fi
}

asterix_configured() {
    local category
    [[ -z "${ASTERIX_ZENOH_UPSTREAM_ENDPOINT:-}" ]] || return 0
    for category in "${ASTERIX_CATEGORIES_READ[@]}"; do
        if asterix_category_uses_raw "$category" || asterix_source "$category" >/dev/null; then return 0; fi
    done
    return 1
}

_start_asterix_bundle() {
    local category source host pid_file

    for pid_file in "$PID_DIR"/asterix-*.pid; do      # of a receiver that is switched off now: the supervisor would start the bundle again and again
        [[ ! -f "$pid_file" ]] || kill -0 "$(< "$pid_file")" 2>/dev/null || rm -f "$pid_file"
    done

    if [[ -n "${ASTERIX_ZENOH_UPSTREAM_ENDPOINT:-}" ]]; then
        _start asterix-bridge bridges/vendors/asterix/asterix_bridge.py
    fi

    host="${CAT62_HOST:-${RADAR_HOST:-}}"
    if source="$(asterix_source 62)"; then      # the route reads them
        [[ "$source" != tcp_connect ]] || export CAT62_HOST="$host" CAT62_PORT="${CAT62_PORT:-${RADAR_PORT:-50062}}"
        export CAT62_PORT="${CAT62_PORT:-50062}"
    fi
    for category in "${ASTERIX_CATEGORIES_READ[@]}"; do
        if asterix_category_uses_raw "$category"; then
            _start "asterix-cat${category}-raw" ../transformer/main.py "cat${category}@zenoh"
        fi
        if source="$(asterix_source "$category")"; then
            _start "asterix-cat${category}" ../transformer/main.py "cat${category}@${source}"   # the port is CAT<N>_PORT, read by the route
        elif ! asterix_category_uses_raw "$category"; then
            printf "  ${YELLOW}[skip]${R}  asterix-cat%-2s    set %s to enable\n" "$category" \
                "$([[ "$category" == 62 ]] && echo "CAT62_HOST or CAT62_UDP=1" || echo "CAT${category}_PORT")"
        fi
    done
}

# The pid file of a program that is not set up (any more) and does not run. Left there, it says "died" to the supervisor and to the updater.
forget_unset_services() {
    local svc
    for svc in "${SERVICES[@]}"; do
        [[ ! -f "$PID_DIR/$svc.pid" ]] || svc_ready "$svc" || is_running "$svc" || rm -f "$PID_DIR/$svc.pid"
    done
}

launch() {
    local name="$1"
    # A service in EFDI_DISABLED_SERVICES is never started, even when it is in the saved selection or was running before an update.
    if svc_disabled "$name"; then
        printf "  ${YELLOW}[skip]${R}  %-16s disabled by EFDI_DISABLED_SERVICES\n" "$name"
        return
    fi
    case "$name" in

        zenoh)
            if docker compose -f "$SCRIPT_DIR/compose/docker-compose.yml" ps zenoh-router \
                    --format "{{.Status}}" 2>/dev/null | grep -q "healthy\|Up"; then
                printf "  ${DIM}[skip]${R}  zenoh-router already running\n"
            else
                printf "  ${GREEN}[start]${R} zenoh-router (Docker)\n"
                docker compose -f "$SCRIPT_DIR/compose/docker-compose.yml" up -d zenoh-router
                printf "  Waiting for zenoh-router"
                for _ in $(seq 1 20); do
                    sleep 1
                    if docker compose -f "$SCRIPT_DIR/compose/docker-compose.yml" ps zenoh-router \
                            --format "{{.Status}}" 2>/dev/null | grep -q "healthy"; then
                        echo " OK"; return
                    fi
                    printf "."
                done
                echo " (timeout — continuing)"
            fi
            ;;

        admin-control)
            if [[ -z "${ZENOH_ADMIN_SECRET_KEY:-}" && -z "${EFDI_CONTROL_TOKEN:-}" ]]; then
                printf "  ${YELLOW}[skip]${R}  admin-control requires ZENOH_ADMIN_SECRET_KEY or EFDI_CONTROL_TOKEN\n"
                return 1
            fi
            if is_running "admin-control" "control/admin_control.py"; then
                printf "  ${DIM}[skip]${R}  %-16s already running (pid %s)\n" "admin-control" "$(cat "$PID_DIR/admin-control.pid")"
                return
            fi
            rm -f "$PID_DIR/admin-control.pid"
            ( exec setsid "$PYTHON" "$COMPOSE_DIR/control/admin_control.py" \
                >> "$LOG_DIR/admin-control.log" 2>&1 ) &
            echo $! > "$PID_DIR/admin-control.pid"
            printf "  ${GREEN}[start]${R} %-16s pid %s\n" "admin-control" "$!"
            ;;

        supervisor)
            if is_running "supervisor" "control/supervisor.py"; then
                printf "  ${DIM}[skip]${R}  %-16s already running (pid %s)\n" "supervisor" "$(cat "$PID_DIR/supervisor.pid")"
                return
            fi
            rm -f "$PID_DIR/supervisor.pid"
            ( exec setsid "$PYTHON" "$COMPOSE_DIR/control/supervisor.py" \
                >> "$LOG_DIR/supervisor.log" 2>&1 ) &
            echo $! > "$PID_DIR/supervisor.pid"
            printf "  ${GREEN}[start]${R} %-16s pid %s\n" "supervisor" "$!"
            ;;

        router-watchdog)
            _start router-watchdog control/router_watchdog.py
            ;;
        ntfy-alerts)
            if [[ -z "${NTFY_URL:-}" ]]; then
                printf "  ${YELLOW}[skip]${R}  ntfy-alerts      set NTFY_URL\n"
                return
            fi
            _start ntfy-alerts control/ntfy_alerts.py
            ;;
        presence)
            _start presence control/presence.py
            ;;

        cert-renewer)
            local renew_cert renew_key renew_root renew_url
            renew_cert="${EFDI_STEP_RENEW_CERT_PATH:-${EFDI_CERT_DIR}/${PARTNER_NAMESPACE}-cert.pem}"
            renew_key="${EFDI_STEP_RENEW_KEY_PATH:-${EFDI_CERT_DIR}/${PARTNER_NAMESPACE}-key.pem}"
            renew_root="${EFDI_STEP_RENEW_ROOT_PATH:-${POD_STATE_DIR}/pki/step-ca/certs/root_ca.crt}"
            # A certificate asked for directly from a step-ca (WebUI, Certificates) leaves the CA root next to it.
            [[ -f "$renew_root" || ! -f "${EFDI_CERT_DIR}/efdi-ca-root.pem" ]] || renew_root="${EFDI_CERT_DIR}/efdi-ca-root.pem"
            renew_url="$EFDI_STEP_CA_URL"
            if [[ -z "$renew_url" || "$renew_url" != https://* ]]; then
                printf "  ${YELLOW}[skip]${R}  cert-renewer requires an https:// EFDI_STEP_CA_URL\n"
                return 1
            fi
            export EFDI_STEP_RENEW_RUNTIME_CERT_PATH="${EFDI_STEP_RENEW_RUNTIME_CERT_PATH:-${POD_STATE_DIR}/zenoh/tls/pod-cert.pem}"
            if is_running "cert-renewer" "scripts/pki/renew-step-identities.sh"; then
                printf "  ${DIM}[skip]${R}  %-16s already running (pid %s)\n" "cert-renewer" "$(cat "$PID_DIR/cert-renewer.pid")"
                return
            fi
            ( exec setsid "$SCRIPT_DIR/scripts/pki/renew-step-identities.sh" --daemon \
                "$renew_url" "$renew_root" "$renew_cert:$renew_key" \
                >> "$LOG_DIR/cert-renewer.log" 2>&1 ) &
            echo $! > "$PID_DIR/cert-renewer.pid"
            printf "  ${GREEN}[start]${R} %-16s pid %s\n" "cert-renewer" "$!"
            ;;

        swarm-cert-renewer)
            # The swarm uplink pair (SWARM_TLS in api/router_config.py) from the node CA, 30 days: this node's CA
            # first (EFDI_SWARM_CA_URL), then the others (EFDI_SWARM_CA_URLS). Not the pod identity: no runtime copy to pod-cert.pem.
            local sw="${POD_STATE_DIR}/zenoh/tls/swarm"
            if [[ "${EFDI_SWARM_CA_URL:-}" != https://* ]]; then
                printf "  ${YELLOW}[skip]${R}  swarm-cert-renewer requires an https:// EFDI_SWARM_CA_URL\n"
                return 1
            fi
            if is_running "swarm-cert-renewer" "scripts/pki/renew-step-identities.sh"; then
                printf "  ${DIM}[skip]${R}  %-16s already running (pid %s)\n" "swarm-cert-renewer" "$(cat "$PID_DIR/swarm-cert-renewer.pid")"
                return
            fi
            # The policy signer joins once a node CA issued it (since 2026-12-10: a step-ca leaf, renewed in the same CA mesh, and the
            # renewer restarts the admin, which mounts it); a signer from init-policy-signer.sh (the old router CA) is renewed by hand.
            local ps="${POD_STATE_DIR}/pki" signer_pair=()
            openssl x509 -in "$ps/policy-signer-cert.pem" -noout -issuer 2>/dev/null | grep -q "CN *= *EFDI Node CA" &&
                signer_pair=("$ps/policy-signer-cert.pem:$ps/policy-signer-key.pem")
            ( exec setsid env -u EFDI_STEP_RENEW_RUNTIME_CERT_PATH EFDI_STEP_CA_URLS="${EFDI_SWARM_CA_URLS:-}" \
                "$SCRIPT_DIR/scripts/pki/renew-step-identities.sh" --daemon \
                "$EFDI_SWARM_CA_URL" "$sw/efdi-ca-root.pem" "$sw/connect-cert.pem:$sw/connect-key.pem" "${signer_pair[@]}" \
                >> "$LOG_DIR/swarm-cert-renewer.log" 2>&1 ) &
            echo $! > "$PID_DIR/swarm-cert-renewer.pid"
            printf "  ${GREEN}[start]${R} %-16s pid %s\n" "swarm-cert-renewer" "$!"
            ;;

        meteolt)
            _start meteolt bridges/vendors/meteolt/meteolt_forecast_bridge.py
            ;;

        asterix)
            _start_asterix_bundle
            ;;

        mqtt-raw)
            if [[ -z "${MQTT_HOST:-}" ]]; then
                _prompt_address "MQTT broker" MQTT_HOST
                if [[ -z "${MQTT_HOST:-}" ]]; then
                    printf "  ${YELLOW}[skip]${R}  mqtt-raw         no broker address entered\n"
                    return
                fi
                export MQTT_HOST
            fi
            _start mqtt-raw bridges/vendors/random/mqtt_bridge.py
            ;;

        mediamtx)
            # _start_bin cd's into the binary's own directory first, so mediamtx
            # picks up ./mediamtx.yml there with no explicit config-path arg.
            # Users from the environment, so the passwords stay out of the tracked mediamtx.yml:
            #   anyone may read and play back (TAK/SitaWare RTSP; the console's WHEP is behind Caddy's login);
            #   the gateway's own bridges publish from loopback; anyone else publishes only as efdi-pub with MEDIAMTX_PUBLISH_PASS;
            #   only efdi-api with MEDIAMTX_API_PASS from loopback may use the API (any local process could otherwise add a path whose
            #   runOnInit runs a command as this user, seen on v1.21.1).
            # ..._IPS is one comma list: mediamtx silently ignores ..._IPS_0, which left publishing open to every address.
            MTX_AUTHINTERNALUSERS_0_USER=any MTX_AUTHINTERNALUSERS_0_PERMISSIONS_0_ACTION=read \
            MTX_AUTHINTERNALUSERS_0_PERMISSIONS_1_ACTION=playback \
            MTX_AUTHINTERNALUSERS_1_USER=any MTX_AUTHINTERNALUSERS_1_IPS=127.0.0.1,::1 \
            MTX_AUTHINTERNALUSERS_1_PERMISSIONS_0_ACTION=publish \
            MTX_AUTHINTERNALUSERS_2_USER=efdi-pub MTX_AUTHINTERNALUSERS_2_PASS="$MEDIAMTX_PUBLISH_PASS" \
            MTX_AUTHINTERNALUSERS_2_PERMISSIONS_0_ACTION=publish \
            MTX_AUTHINTERNALUSERS_3_USER=efdi-api MTX_AUTHINTERNALUSERS_3_PASS="$MEDIAMTX_API_PASS" \
            MTX_AUTHINTERNALUSERS_3_IPS=127.0.0.1 MTX_AUTHINTERNALUSERS_3_PERMISSIONS_0_ACTION=api \
                _start_bin mediamtx bridges/vendors/mediamtx/mediamtx
            ;;

        sapient-raw)
            _start sapient-raw bridges/vendors/sapient/flex335_bridge.py --tcp --port "${SAPIENT_RAW_PORT:-7001}"
            ;;

        stanag4586-raw)
            _start stanag4586-raw bridges/vendors/milspec/4586_bridge.py --tcp --port "${STANAG4586_RAW_PORT:-4586}"
            ;;

        stanag4609-raw)
            if [[ -z "${STANAG4609_SRT_URL:-}" ]]; then
                printf "  ${YELLOW}[skip]${R}  stanag4609-raw   set STANAG4609_SRT_URL (srt://host:port)\n"
                return
            fi
            _start stanag4609-raw bridges/vendors/milspec/4609_bridge.py
            ;;

        stanag5516-raw)
            _start stanag5516-raw bridges/vendors/milspec/5516_bridge.py --port "${STANAG5516_PORT:-3010}"
            ;;

        cap)
            _start cap ../transformer/main.py cap
            ;;

        mqtt)
            _start mqtt ../transformer/main.py mqtt
            ;;

        sensor-health)
            _start sensor-health ../transformer/main.py sensor-health
            ;;

        mission-route)
            _start mission-route ../transformer/main.py mission-route
            ;;

        nffi)
            _start nffi ../transformer/main.py nffi
            ;;

        ffi)
            _start ffi ../transformer/main.py ffi
            ;;

        sapient)
            # The source is chosen by the route file from the environment: a listen port, a host to dial, else the Zenoh raw key.
            if [[ "${SAPIENT_LISTEN_PORT:-}" ]]; then
                _start sapient ../transformer/main.py sapient
                return
            fi
            if [[ -z "${SAPIENT_HOST:-}" ]]; then
                if [[ "${EFDI_NONINTERACTIVE:-}" == "1" ]]; then
                    SAPIENT_HOST="" _start sapient ../transformer/main.py sapient
                    return
                fi
                local sapient_host
                _prompt_address "SAPIENT source" sapient_host
                if [[ -z "$sapient_host" ]]; then
                    printf "  ${YELLOW}[skip]${R}  sapient           no address entered\n"
                    return
                fi
                export SAPIENT_HOST="$sapient_host"
            fi
            _start sapient ../transformer/main.py sapient
            ;;

        cot-in)
            # The source is chosen by the route file from the environment: COT_UDP_PORT (UDP) before COT_TCP_PORT (TCP). Closed unless
            # COT_BIND and COT_ALLOW are set; a COT_ALLOW entry name=address names the sensor in every record.
            if [[ -z "${COT_UDP_PORT:-}${COT_TCP_PORT:-}" ]]; then
                printf "  ${YELLOW}[skip]${R}  cot-in           set COT_UDP_PORT or COT_TCP_PORT, COT_BIND and COT_ALLOW\n"
                return
            fi
            _start cot-in ../transformer/main.py cot-in
            ;;

        stanag4586)
            if [[ "${STANAG4586_PROFILE:-}" != "legacy_ed3_approx" ]]; then
                printf "  ${YELLOW}[skip]${R}  stanag4586       validate the VSM ICD, then set STANAG4586_PROFILE=legacy_ed3_approx\n"
                return
            fi
            if [[ "${STANAG4586_ZENOH_RAW:-}" == "1" || -n "${STANAG4586_HOST:-}" ]]; then
                _start stanag4586 ../transformer/main.py stanag4586      # source from the route: STANAG4586_ZENOH_RAW=1 the raw key, else the VSM at STANAG4586_HOST
            else
                printf "  ${YELLOW}[skip]${R}  stanag4586       set STANAG4586_HOST or STANAG4586_ZENOH_RAW=1\n"
            fi
            ;;

        stanag4609)
            if [[ -z "${STANAG4609_SRT_URL:-}" ]]; then
                printf "  ${YELLOW}[skip]${R}  stanag4609       set STANAG4609_SRT_URL (ingest runs as stanag4609-raw)\n"
                return
            fi
            _start stanag4609 ../transformer/main.py stanag4609
            ;;

        stanag5516)
            _start stanag5516 ../transformer/main.py stanag5516          # UDP ${STANAG5516_PORT:-3010}, or the raw key when STANAG5516_ZENOH_RAW=1
            ;;

        dronuradaras)
            _start dronuradaras bridges/vendors/mainline/dronuradaras_bridge.py
            ;;

        deepstate)
            _start deepstate bridges/vendors/deepstate/deepstate_bridge.py
            ;;
        mapa)
            _start mapa bridges/vendors/mapa/mapa_bridge.py
            ;;
        dronestrikemap)
            _start dronestrikemap bridges/vendors/dronestrikemap/dronestrikemap_bridge.py
            ;;
        geoconfirmed)
            _start geoconfirmed bridges/vendors/geoconfirmed/geoconfirmed_bridge.py
            ;;
        dangausakis)
            _start dangausakis bridges/vendors/dangausakis/dangausakis_bridge.py
            ;;

        tak_layer)
            local tak_host="${TAK_HOST:-}"
            local tak_host2="${TAK_HOST_FALLBACK:-}"
            local tak_host3="${TAK_HOST_TAILSCALE:-}"
            if ! tak_address_set; then
                _prompt_address "TAK Server" tak_host
                if [[ -z "$tak_host" ]]; then
                    printf "  ${YELLOW}[skip]${R}  tak_layer          no address entered\n"
                    return
                fi
                export TAK_HOST="$tak_host"
            fi
            local tcp_hosts=(); [[ -n "$tak_host"  ]] && tcp_hosts+=(--host "$tak_host")
            [[ -n "$tak_host2" ]] && tcp_hosts+=(--host "$tak_host2")
            [[ -n "$tak_host3" ]] && tcp_hosts+=(--host "$tak_host3")
            local tcp_args=("${tcp_hosts[@]}" --port "${TAK_PORT:-8089}")
            if [[ "${TAK_TLS:-}" == "1" ]]; then
                tcp_args+=(--tls --cert "${TAK_CERT:-}" --key "${TAK_KEY:-}" --ca "${TAK_CA:-}")
            fi
            _start tak_layer bridges/vendors/tak/tak_bridge.py --direction out "${tcp_args[@]}"
            ;;

        tak_alert_layer)
            # Same TAK egress connection as tak_layer (TAK_HOST/PORT/TLS) — a
            # separate process/subscriber, opt-in (not in the default
            # selection below), broadcasting acoustic sensor (dronuradaras)
            # detection GeoChat alerts independently of CoT translation.
            local alert_host="${TAK_HOST:-}"
            local alert_host2="${TAK_HOST_FALLBACK:-}"
            local alert_host3="${TAK_HOST_TAILSCALE:-}"
            if ! tak_address_set; then
                _prompt_address "TAK Server" alert_host
                if [[ -z "$alert_host" ]]; then
                    printf "  ${YELLOW}[skip]${R}  tak_alert_layer    no address entered\n"
                    return
                fi
                export TAK_HOST="$alert_host"
            fi
            local alert_hosts=(); [[ -n "$alert_host"  ]] && alert_hosts+=(--host "$alert_host")
            [[ -n "$alert_host2" ]] && alert_hosts+=(--host "$alert_host2")
            [[ -n "$alert_host3" ]] && alert_hosts+=(--host "$alert_host3")
            local alert_args=("${alert_hosts[@]}" --port "${TAK_PORT:-8089}")
            if [[ "${TAK_TLS:-}" == "1" ]]; then
                alert_args+=(--tls --cert "${TAK_CERT:-}" --key "${TAK_KEY:-}" --ca "${TAK_CA:-}")
            fi
            _start tak_alert_layer layers/vendors/tak/tak_alert_layer.py "${alert_args[@]}"
            ;;

        tak-bridge)
            local tak_ingest_host="${TAK_HOST:-}"
            local tak_ingest_host2="${TAK_HOST_FALLBACK:-}"
            local tak_ingest_host3="${TAK_HOST_TAILSCALE:-}"
            if ! tak_address_set; then
                _prompt_address "TAK Server CoT feed" tak_ingest_host
                if [[ -z "$tak_ingest_host" ]]; then
                    printf "  ${YELLOW}[skip]${R}  tak-bridge       no address entered\n"
                    return
                fi
                export TAK_HOST="$tak_ingest_host"
            fi
            local tak_ingest_args=()
            [[ -n "$tak_ingest_host"  ]] && tak_ingest_args+=(--host "$tak_ingest_host")
            [[ -n "$tak_ingest_host2" ]] && tak_ingest_args+=(--host "$tak_ingest_host2")
            [[ -n "$tak_ingest_host3" ]] && tak_ingest_args+=(--host "$tak_ingest_host3")
            # The same mTLS connection as tak_layer (TAK_PORT, TAK_TLS and the service account certificate) unless
            # TAK_INGEST_PORT / TAK_INGEST_TLS / TAK_INGEST_CERT say otherwise: TAK's plaintext 8087 is loopback only.
            tak_ingest_args+=(--port "${TAK_INGEST_PORT:-${TAK_PORT:-8089}}")
            _start tak-bridge bridges/vendors/tak/tak_bridge.py --direction in "${tak_ingest_args[@]}"
            ;;

        nffi-bridge)
            # No default host or port exists for this one — unlike TAK
            # Server's documented CoreConfig 8087, no equivalent default is
            # known for a partner's NFFI/FFI server (see nffi_bridge.py's
            # own module docstring: this bridge is an untested shell until
            # a real endpoint's connection details are confirmed).
            local nffi_host="${NFFI_HOST:-}"
            if [[ -z "$nffi_host" ]]; then
                _prompt_address "NFFI/FFI server" nffi_host
                if [[ -z "$nffi_host" ]]; then
                    printf "  ${YELLOW}[skip]${R}  nffi-bridge      no address entered\n"
                    return
                fi
                export NFFI_HOST="$nffi_host"
            fi
            local nffi_port="${NFFI_PORT:-}"
            if [[ -z "$nffi_port" && "${EFDI_NONINTERACTIVE:-}" != "1" ]]; then
                read -rp "$(printf "  ${BOLD}NFFI/FFI server port${R}: ")" nffi_port
            fi
            if [[ -z "$nffi_port" ]]; then
                printf "  ${YELLOW}[skip]${R}  nffi-bridge      no port entered\n"
                return
            fi
            export NFFI_PORT="$nffi_port"
            local nffi_args=(--host "$nffi_host" --port "$nffi_port")
            [[ "${NFFI_TLS:-}" == "1" ]] && nffi_args+=(--tls --cert "${NFFI_CERT:-}" --key "${NFFI_KEY:-}" --ca "${NFFI_CA:-}")
            _start nffi-bridge bridges/vendors/nffi/nffi_bridge.py "${nffi_args[@]}"
            ;;

        ffi-bridge)
            # The FFI counterpart of nffi-bridge: a SitaWare IP1 Classic Server set to the FFI payload, with a contract for this host.
            # Settings only (FFI_HOST, FFI_PORT), nothing to prompt for.
            if [[ -z "${FFI_HOST:-}" || -z "${FFI_PORT:-}" ]]; then
                printf "  ${YELLOW}[skip]${R}  ffi-bridge       set FFI_HOST and FFI_PORT\n"
                return
            fi
            local ffi_args=(--host "$FFI_HOST" --port "$FFI_PORT")
            [[ "${FFI_TLS:-}" == "1" ]] && ffi_args+=(--tls --cert "${FFI_CERT:-}" --key "${FFI_KEY:-}" --ca "${FFI_CA:-}")
            _start ffi-bridge bridges/vendors/nffi/ffi_bridge.py "${ffi_args[@]}"
            ;;

        sitaware-nvg-bridge)
            # The export URLs and their on/off switches live in the WebUI (Config, SitaWare HQ, NVG import); the bridge
            # reads that file itself every cycle, so there is nothing to ask for here.
            _start sitaware-nvg-bridge bridges/vendors/sitaware/sitaware_nvg_bridge.py
            ;;

        sitaware_layer)
            # Serves the NVG feed SitaWare's Import Subscription polls, so it
            # takes a listen address and has nothing to prompt for.
            if [[ -z "${SITAWARE_HQ_NVG_PORT:-}" ]]; then
                printf "  ${YELLOW}[skip]${R}  sitaware_layer          set SITAWARE_HQ_NVG_PORT\n"
                return
            fi
            _start sitaware_layer bridges/vendors/sitaware/sitaware_bridge.py --direction out
            ;;

        nffi_layer)
            # Feeds SitaWare's NFFI and FFI Manager (its IP1 client waits on a port, so this connects out to it; or listens): nothing to prompt for.
            if [[ -z "${NFFI_LAYER_PORT:-}" && -z "${NFFI_LAYER_CONNECT:-}" ]]; then
                printf "  ${YELLOW}[skip]${R}  nffi_layer              set NFFI_LAYER_CONNECT or NFFI_LAYER_PORT\n"
                return
            fi
            _start nffi_layer layers/vendors/sitaware/nffi_layer.py
            ;;

        ffi_layer)
            # The same feed as nffi_layer as APP-11(D) FFI messages; run one of the two against a client.
            if [[ -z "${FFI_LAYER_PORT:-}" && -z "${FFI_LAYER_CONNECT:-}" ]]; then
                printf "  ${YELLOW}[skip]${R}  ffi_layer               set FFI_LAYER_CONNECT or FFI_LAYER_PORT\n"
                return
            fi
            _start ffi_layer layers/vendors/sitaware/ffi_layer.py
            ;;


        generic_json)
            _start generic_json ../transformer/main.py generic_json
            ;;

        geojson)
            _start geojson ../transformer/main.py geojson
            ;;

        camera_sites)
            _start camera_sites ../transformer/main.py camera_sites
            ;;

        video-zenoh-bridge)
            _start video-zenoh-bridge bridges/vendors/random/video_zenoh_bridge.py
            ;;

        video-autodetect)
            _start video-autodetect bridges/vendors/random/video_autodetect_bridge.py
            ;;

        video-klv)
            _start video-klv bridges/vendors/random/video_klv_bridge.py
            ;;

        translated-ingest)
            _start translated-ingest bridges/vendors/random/translated_ingest_bridge.py
            ;;

        relay-bridge)
            _start relay-bridge bridges/vendors/random/relay_bridge.py
            ;;

        track-fusion)
            _start track-fusion protocols/vendors/random/fusion.py
            ;;

    esac
}

# Prerequisite report for the admin-control agent, one line per service:
#
#   <name><TAB>ready|blocked<TAB><hint>
#
# The web UI needs to know that a service cannot start BEFORE offering a Start
# button, otherwise an unconfigured service spawns, exits immediately and shows
# up as CRASHED with no reason. That answer lives in svc_ready/svc_hint, and
# re-implementing those tables in Python would leave two copies to drift apart,
# so the agent asks this script instead. Reporting only — starts nothing.
if [[ "${1:-}" == "--check-all" ]]; then
    for svc in "${SERVICES[@]}"; do
        if svc_ready "$svc"; then
            printf '%s\tready\t%s\n' "$svc" "$(svc_hint "$svc")"
        else
            printf '%s\tblocked\t%s\n' "$svc" "$(svc_hint "$svc")"
        fi
    done
    exit 0
fi

# Non-interactive entrypoint used by the localhost admin-control agent.  It
# reuses the exact same launch table as the human menu, including environment
# validation and PID handling, without opening a terminal prompt.
# Docker starts no container at boot that was stopped before. update.sh notes the ones that it stops, and a power cut then leaves the note.
start_stopped_containers() {
    local note="$POD_STATE_DIR/update-stopped"
    grep -q "[a-z]" "$note" 2>/dev/null || return 0      # an empty list would start every container
    # shellcheck disable=SC2046  # a list of service names with spaces
    docker compose -f "$COMPOSE_DIR/docker-compose.yml" --env-file "$ENV_FILE" --profile '*' up -d $(cat "$note") && rm -f "$note" ||
        echo "  the containers that an update had stopped do not start: $(cat "$note")" >&2
}

retire_units_poll
forget_unset_services

if [[ "${1:-}" == "--service" ]]; then
    requested="${2:-}"
    for svc in "${SERVICES[@]}"; do
        if [[ "$svc" == "$requested" ]]; then
            launch "$requested"
            exit $?
        fi
    done
    echo "Unknown service: $requested" >&2
    exit 2
fi
start_stopped_containers

# ── Interactive menu ───────────────────────────────────────────────────────
declare -A sel

select_service() {
    local service="$1"
    sel[$service]=1
}

# Restore the last valid selection. On first use, default to zenoh + the main
# output layers, plus ASTERIX when its input is configured.
for svc in "${SERVICES[@]}"; do sel[$svc]=0; done
restored=0
# update.sh stops everything first and hands over the services that were running, so a service
# started by hand (not in the saved selection) comes back too.
[[ -n "${EFDI_RESTORE_RUNNING:-}" ]] && REMEMBERED_SERVICES="${REMEMBERED_SERVICES:+$REMEMBERED_SERVICES,}$EFDI_RESTORE_RUNNING"
if [[ -n "$REMEMBERED_SERVICES" ]]; then
    IFS=',' read -r -a remembered_services <<< "$REMEMBERED_SERVICES"
    for remembered in "${remembered_services[@]}"; do
        for svc in "${SERVICES[@]}"; do
            if [[ "$remembered" == "$svc" ]]; then
                sel[$svc]=1
                restored=1
                break
            fi
        done
    done
fi
# A previous launcher run or manual native-process start may have launched
# services that are not yet present in launcher memory. Show those processes as
# selected too, then persist the merged set after this run. This keeps the menu
# faithful to the actual PID-managed runtime instead of merely labeling an
# unchecked item as RUNNING.
for svc in "${SERVICES[@]}"; do
    if is_running "$svc"; then
        sel[$svc]=1
        restored=1
    fi
done
# A safety service must not depend on what an older launcher saved: a gateway restored from a
# selection written before router-watchdog existed would never run it, and a router that stops
# accepting sessions would then black out every feed until someone restarts it by hand.
if svc_ready router-watchdog; then
    sel[router-watchdog]=1
fi
if (( restored == 0 )); then
    for svc in zenoh admin-control tak_layer track-fusion asterix; do
        sel[$svc]=1
    done
fi
# The web UI's native-process control plane is always kept selected so an old
# launcher-state file cannot leave Runtime Control disconnected after upgrade.
sel[admin-control]=1
sel[supervisor]=1
svc_ready cert-renewer && sel[cert-renewer]=1 || true
svc_ready swarm-cert-renewer && sel[swarm-cert-renewer]=1 || true

draw_menu() {
    clear
    printf "${BOLD}╔══════════════════════════════════════════════════════════════════╗${R}\n"
    printf "${BOLD}║           EFDI Bridge Launcher  —  select services to start      ║${R}\n"
    printf "${BOLD}╚══════════════════════════════════════════════════════════════════╝${R}\n"

    local prev_cat="" idx=0
    for svc in "${SERVICES[@]}"; do
        (( idx++ ))
        local cat="${SVC_CAT[$svc]}"
        [[ "$cat" == "Raw ingress" ]] && cat="Sensor bridges"   # listed between them: one heading in the menu

        if [[ "$cat" != "$prev_cat" ]]; then
            printf "\n  ${NATO_BLUE}${BOLD}%s${R}\n" "$cat"
            printf "  ${DIM}──────────────────────────────────────────────────────────${R}\n"
            prev_cat="$cat"
        fi

        # Status
        local stat scol
        if is_running "$svc"; then
            stat="RUNNING" scol="$GREEN"
        elif svc_ready "$svc"; then
            stat="ready" scol="$DIM"
        else
            stat="$(svc_hint "$svc")" scol="$YELLOW"
        fi

        # Checkbox
        local chk ccol
        if [[ "${sel[$svc]}" == "1" ]]; then chk="✓" ccol="$GREEN"
        else chk=" " ccol="$DIM"; fi

        printf "  ${DIM}[%2d]${R} ${ccol}[%s]${R} %-16s ${DIM}%-42s${R}  ${scol}%s${R}\n" \
            "$idx" "$chk" "$svc" "${SVC_DESC[$svc]}" "$stat"
    done

    printf "\n  ${DIM}──────────────────────────────────────────────────────────────${R}\n"
    printf "  ${DIM}Toggle: type number(s)   a=select all   n=clear all   q=quit${R}\n"
    printf "  ${DIM}Press Enter with no input to start the selected services.${R}\n\n"
}

change_selection=1
if (( RESTORE_ONLY == 1 )); then
    change_selection=0
fi
if (( restored == 1 )) && [[ -t 0 ]]; then
    draw_menu
    printf "  ${GREEN}Saved selection restored.${R} Auto-starting in 5 seconds.\n"
    printf "  Press ${BOLD}c${R} to change settings, ${BOLD}q${R} to quit, or Enter to start now: "
    saved_action=""
    if read -r -t 5 saved_action; then
        case "$saved_action" in
            c|C) change_selection=1 ;;
            q|Q) exit 0 ;;
            *)   change_selection=0 ;;
        esac
    else
        echo
        change_selection=0
    fi
fi

while (( change_selection == 1 )); do
    draw_menu
    printf "${BOLD}> ${R}"
    read -r input || { echo; exit 0; }

    case "$input" in
        q|Q)
            exit 0
            ;;
        a|A)
            for svc in "${SERVICES[@]}"; do
                svc_ready "$svc" && select_service "$svc" || true
            done
            ;;
        n|N)
            for svc in "${SERVICES[@]}"; do sel[$svc]=0; done
            ;;
        "")
            # Confirm at least one selected
            any=0
            for svc in "${SERVICES[@]}"; do [[ "${sel[$svc]}" == "1" ]] && { any=1; break; }; done
            if (( any == 0 )); then
                printf "\n  ${YELLOW}Nothing selected — pick at least one service.${R}\n"
                sleep 1
                continue
            fi
            break
            ;;
        *)
            # Toggle by number (space-separated)
            for tok in $input; do
                if [[ "$tok" =~ ^[0-9]+$ ]] && (( tok >= 1 && tok <= ${#SERVICES[@]} )); then
                    svc="${SERVICES[$((tok-1))]}"
                    [[ "${sel[$svc]}" == "1" ]] && sel[$svc]=0 || select_service "$svc"
                fi
            done
            ;;
    esac
done

# ── Start ──────────────────────────────────────────────────────────────────
printf "\n${BOLD}Starting selected services…${R}\n\n"

for svc in "${SERVICES[@]}"; do
    [[ "${sel[$svc]}" == "1" ]] || continue
    launch "$svc"
done

save_launcher_state

printf "\n${BOLD}Done.${R}  Logs → ${LOG_DIR}/   Stop → ./stop.sh\n"
