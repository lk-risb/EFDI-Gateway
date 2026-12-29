#!/usr/bin/env bash
# Self-heal the deployment, then check that it runs. The checks of the code itself (tests, linters, console build) are tools/check.sh.

# A && B || C is used as a short if on purpose.
# shellcheck disable=SC2015
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"   # -P: the real folder, also when called through a symlink
ENV_FILE="$ROOT/compose/.env"
COMPOSE_FILE="$ROOT/compose/docker-compose.yml"
PYTHON="$ROOT/compose/venv/bin/python3"

# shellcheck source=scripts/_spinner.sh
. "$ROOT/scripts/_spinner.sh"
# shellcheck source=scripts/_deps.sh
. "$ROOT/scripts/_deps.sh"
# shellcheck source=scripts/_selftest.sh
. "$ROOT/scripts/_selftest.sh"
# shellcheck source=scripts/_ask.sh
. "$ROOT/scripts/_ask.sh"
# shellcheck source=scripts/reset_admin_password.sh
. "$ROOT/scripts/reset_admin_password.sh"
# shellcheck source=scripts/check_docker_disk_space.sh
. "$ROOT/scripts/check_docker_disk_space.sh"

[ -f "$ENV_FILE" ] || fail "compose/.env not found — run ./scripts/install.sh first"
[ -d "$ROOT/.git" ] || fail "Not a git repo — clone via git, not a manual download"
[ -x "$PYTHON" ] || PYTHON="$(command -v python3)"
cd "$ROOT"

banner "Health Check"

# gst-plugin-zenoh (zenohsrc/zenohsink) for video_zenoh_bridge.py — idempotent,
# skips straight through once installed. Best-effort: never escalates
# _HEALTH_FAILED, since this is a prototype-stage optional feature — a
# missing/broken build just leaves that one service unavailable (see
# start.sh's video-zenoh-bridge svc_ready()), not a health-check failure.
bash "$ROOT/scripts/ensure-gst-zenoh.sh" \
    || warn "gst-plugin-zenoh setup failed — video-zenoh-bridge unavailable for now. Re-run scripts/ensure-gst-zenoh.sh later."

git_commit="$(git rev-parse HEAD)"
admin_image="$(docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" images -q zenoh-admin 2>/dev/null)"
deployed_commit=""
if [ -n "$admin_image" ]; then
    deployed_commit="$(docker inspect --format \
        '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$admin_image" 2>/dev/null || true)"
fi
# On any compose failure below, show the actual container logs before
# bailing — `fail`'s message alone (e.g. "Infrastructure restart failed")
# gives no clue why; the real cause (a bad TLS key path, a crashed
# dependency, etc.) otherwise only surfaces by luck, if Docker happens to
# stream it to the terminal during the failed `up`/`build`/`restart` itself.
_dump_compose_logs() {
    warn "Recent logs from: $*"
    docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" logs --no-color --tail=50 "$@" 2>&1 || true
}

if [ "$deployed_commit" != "$git_commit" ]; then
    warn "Stale zenoh-admin image detected — rebuilding without cache"
    "$ROOT/scripts/migrate-layout.sh" --execute      # the console mounts certs/identity
    # --no-cache discards every reusable layer, so it needs more free space
    # than a normal cached build — check before attempting it rather than
    # failing mid-build with a bare "no space left on device".
    check_docker_disk_space full
    export GIT_COMMIT="$git_commit"
    APP_VERSION="$(git -C "$ROOT" describe --tags --always 2>/dev/null || printf %s "$git_commit")"
    export APP_VERSION
    docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" build --no-cache zenoh-admin \
        || fail "Clean zenoh-admin rebuild failed"
    # `docker compose images -q zenoh-admin` reports the image the *running
    # container* was created from, not the tag build just produced — checked
    # here, before recreation, it always reports the old (pre-rebuild) image
    # and this check would fail every single time even on a perfectly good
    # rebuild. Recreate first, then verify what the container actually runs.
    docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" up -d --remove-orphans \
        || { _dump_compose_logs zenoh-router zenoh-admin; fail "Infrastructure restart failed"; }
    docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" restart zenoh-admin-proxy \
        || { _dump_compose_logs zenoh-admin-proxy; fail "zenoh-admin-proxy restart failed"; }
    admin_image="$(docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" images -q zenoh-admin)"
    deployed_commit="$(docker inspect --format \
        '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$admin_image" 2>/dev/null || true)"
    [ "$deployed_commit" = "$git_commit" ] \
        || fail "Clean rebuild still does not carry revision ${git_commit:0:7} — the running container is not using the image just built"
    ok "Clean build now matches ${git_commit:0:7}"
else
    ok "Deployed zenoh-admin image matches ${git_commit:0:7}"
fi

info "Host discovery"
"$PYTHON" "$ROOT/scripts/detect-host.py"

# Every check from here on reports into this flag and keeps going: a broken deployment is when the menu at the end matters most.
_HEALTH_FAILED=0

info "Python packages"
pip_dep_args "$ROOT" "$ROOT/compose/requirements.txt" "$ROOT/compose/zenoh-admin/requirements.txt"
if "$PYTHON" -m pip install --quiet --disable-pip-version-check "${PIP_DEP_ARGS[@]}"; then
    ok "Python packages match the lock file"
else
    warn "Python packages could not be synchronized: run scripts/update.sh --force"
    _HEALTH_FAILED=1
fi

info "Disk space"
# A full disk stops builds, databases and services (the TAK VM was found at 100%): warn early, fail only when nearly full.
_seen_disks=""
for _p in / "$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"; do
    if [ -z "$_p" ] || [ ! -d "$_p" ]; then continue; fi
    _dev="$(df -P "$_p" | awk 'NR == 2 {print $1}')"
    case " $_seen_disks " in *" $_dev "*) continue ;; esac
    _seen_disks="$_seen_disks $_dev"
    _used="$(df -P "$_p" | awk 'NR == 2 {gsub("%", "", $5); print $5}')"
    [[ "$_used" =~ ^[0-9]+$ ]] || continue
    if (( _used >= 95 )); then
        warn "$_p is ${_used}% full ($_dev): builds and databases fail at 100%"
        docker system df 2>/dev/null || true
        _HEALTH_FAILED=1
    elif (( _used >= 85 )); then
        warn "$_p is ${_used}% full ($_dev)"
        docker system df 2>/dev/null || true
    else
        ok "$_p ${_used}% used ($_dev)"
    fi
done

info "Policy signer"
# The router CA and the policy signer are not renewed by cert-renewer: the signer lives 30 days and init-policy-signer.sh refuses to
# overwrite one. Without a valid signer managed trust is not ready (/api/pki/status) and nothing is signed, so warn well before it ends.
_env_value() { grep "^$1=" "$ROOT/compose/.env" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '[:space:]' || true; }
_signer="$(_env_value EFDI_POLICY_SIGNER_CERT_PATH)"
if [ -z "$_signer" ] && [ -n "$(_env_value POD_STATE_DIR)" ]; then _signer="$(_env_value POD_STATE_DIR)/pki/policy-signer-cert.pem"; fi
if [ -n "$_signer" ] && [ -r "$_signer" ] && command -v openssl >/dev/null 2>&1; then
    _signer_end="$(openssl x509 -enddate -noout -in "$_signer" | cut -d= -f2)"
    if ! openssl x509 -checkend 0 -noout -in "$_signer" >/dev/null; then
        warn "policy signer EXPIRED on $_signer_end: re-run scripts/pki/init-policy-signer.sh (docs/12)"
        _HEALTH_FAILED=1
    elif ! openssl x509 -checkend $((10 * 86400)) -noout -in "$_signer" >/dev/null; then
        warn "policy signer expires on $_signer_end (under 10 days): re-run scripts/pki/init-policy-signer.sh (docs/12)"
    else
        ok "policy signer valid until $_signer_end"
    fi
else
    info "No policy signer configured on this host (skipped)"
fi

info "Swarm connect certificate"
# The swarm uplink (api/router_config.py SWARM_TLS) dials with this certificate from the node CA; its renewer renews it 8 h before the end.
_swarm_cert="$(_env_value POD_STATE_DIR)/zenoh/tls/swarm/connect-cert.pem"
if [ -r "$_swarm_cert" ] && command -v openssl >/dev/null 2>&1; then
    _swarm_end="$(openssl x509 -enddate -noout -in "$_swarm_cert" | cut -d= -f2)"
    if ! openssl x509 -checkend 0 -noout -in "$_swarm_cert" >/dev/null; then
        warn "swarm connect certificate EXPIRED on $_swarm_end: the swarm link is down; renew it (scripts/pki/renew-step-identities.sh)"
        _HEALTH_FAILED=1
    elif ! openssl x509 -checkend $((6 * 3600)) -noout -in "$_swarm_cert" >/dev/null; then
        warn "swarm connect certificate ends on $_swarm_end (under 6 h): its renewer is not working"
    else
        ok "swarm connect certificate valid until $_swarm_end"
    fi
else
    info "No swarm connect certificate on this host (skipped)"
fi

info "Alert delivery (ntfy)"
# ntfy-alerts writes this file every cycle; a notifier that cannot deliver must be reported by something else, here.
_ntfy_status="$(_env_value POD_STATE_DIR)/ntfy-status.json"
if [ -n "$(_env_value NTFY_URL)" ] && [ -r "$_ntfy_status" ]; then
    _ntfy_fail="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("consecutive_failures", 0))' "$_ntfy_status" 2>/dev/null || echo 0)"
    if [ "${_ntfy_fail:-0}" -ge 3 ]; then
        warn "ntfy-alerts failed to deliver the last $_ntfy_fail notifications: operators are NOT being alerted (check NTFY_URL, the token and the server)"
    else
        ok "ntfy delivery ok"
    fi
else
    info "ntfy alerts not configured or no status yet (skipped)"
fi

info "Shared state permissions"
# The native services (service user) must read what the admin container (uid 10001) writes; a warning, not a failure.
_perm_lines="$("$ROOT/scripts/service-perms.sh" --check 2>&1 || true)"
if [ -n "$_perm_lines" ]; then
    printf '%s\n' "$_perm_lines" | head -n 10
    warn "Some shared state files are not readable by the service user: run scripts/service-perms.sh as root"
else
    ok "Shared state readable by the service user"
fi

info "Services cut off from Docker and sudo (scripts/confine.sh)"
_open_services=""
for _pid_file in "$(_env_value POD_STATE_DIR)"/.pids/*.pid; do
    [ -f "$_pid_file" ] || continue
    _name="$(basename "$_pid_file" .pid)"
    case "$_name" in admin-control|supervisor|router-watchdog|cert-renewer|swarm-cert-renewer|edge-control) continue ;; esac
    _status="/proc/$(cat "$_pid_file")/status"
    [ -r "$_status" ] || continue
    # Another user namespace is what hides Docker; compare with this shell's own.
    [ "$(readlink "${_status%/status}/ns/user" 2>/dev/null)" != "$(readlink /proc/self/ns/user)" ] || _open_services="$_open_services $_name"
done
if [ -n "$_open_services" ]; then
    warn "Not cut off:$_open_services. Restart them (scripts/stop.sh native, then scripts/start.sh --restore); if it stays, see their log"
    _HEALTH_FAILED=1
else
    ok "Every running service is cut off"
fi

info "Compose rendering"
if docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" config -q; then
    _COMPOSE_RENDER_OK=1
else
    _COMPOSE_RENDER_OK=0
fi
for overlay in docker-compose.child.yml docker-compose.grandchild.yml; do
    if [ -f "$ROOT/compose/$overlay" ]; then
        docker compose -f "$ROOT/compose/$overlay" --env-file "$ENV_FILE" config -q || _COMPOSE_RENDER_OK=0
    fi
done
if [ "$_COMPOSE_RENDER_OK" -eq 1 ]; then
    ok "Compose files render"
else
    warn "Compose file(s) failed to render (see above)"
    _HEALTH_FAILED=1
fi

info "C2 connections"
"$ROOT/tests/c2_preflight.sh" || { warn "A C2 connection is down (see above)"; _HEALTH_FAILED=1; }

if efdi_selftest; then
    :
else
    warn "Live EFDI self-test failed after self-heal"
    _HEALTH_FAILED=1
fi

info "Container status"
docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" ps \
    --format 'table {{.Name}}\t{{.Status}}'

printf '\n'
if [ "$_HEALTH_FAILED" -eq 0 ]; then
    printf '  %b┌────────────────────────────────────────────────┐%b\n' "$G" "$NC"
    printf '  %b│%b  %bHealth check passed%b                          %b│%b\n' \
        "$G" "$NC" "$W" "$NC" "$G" "$NC"
    printf '  %b└────────────────────────────────────────────────┘%b\n\n' "$G" "$NC"
else
    printf '  %b┌────────────────────────────────────────────────┐%b\n' "$R" "$NC"
    printf '  %b│%b  %bHealth check found issues — see above%b          %b│%b\n' \
        "$R" "$NC" "$W" "$NC" "$R" "$NC"
    printf '  %b└────────────────────────────────────────────────┘%b\n\n' "$R" "$NC"
fi

# Interactive troubleshooting menu — only when actually run by hand at a real
# terminal. update.sh/reinstall.sh call this script unattended as a self-test
# (see their own EFDI_NONINTERACTIVE=1 before invoking it); without both
# checks, one of those automated runs would hang forever on `read`.
if [ -t 0 ] && [ -z "${EFDI_NONINTERACTIVE:-}" ]; then
    section "Troubleshooting"
    echo "  [1] Reset the WebUI admin username/password"
    echo "  [2] Restart a container"
    echo "  [3] Check for missing/misconfigured state files"
    echo "  [Q] Done"
    read -rp "  Action [1/2/3/Q]: " _TS_ACTION
    case "${_TS_ACTION:-Q}" in
        1)
            _TS_CURRENT_USER="$(env_value ZENOH_ADMIN_FIRST_USER)"
            ask _TS_USER "Admin username" "${_TS_CURRENT_USER:-admin}"
            while true; do
                ask_secret _TS_PASS "New password (minimum 12 characters)"
                [ "${#_TS_PASS}" -ge 12 ] && break
                warn "Minimum 12 characters required."
            done
            if reset_admin_password "$COMPOSE_FILE" "$ENV_FILE" "$_TS_USER" "$_TS_PASS"; then
                ok "Admin credentials reset for '$_TS_USER'"
            else
                warn "Could not reset admin credentials — see output above"
            fi
            unset _TS_PASS
            ;;
        2)
            echo "  Services:"
            docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" ps --format '    {{.Service}}'
            ask _TS_SERVICE "Service name to restart"
            if docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" restart "$_TS_SERVICE"; then
                ok "Restarted $_TS_SERVICE"
            else
                warn "Could not restart '$_TS_SERVICE' — check the name matches exactly what's listed above"
            fi
            ;;
        3)
            info "Checking known state paths..."
            _TS_MISSING=0
            _TS_POD_STATE_DIR="$(grep '^POD_STATE_DIR=' "$ENV_FILE" | head -1 | cut -d= -f2- | tr -d '[:space:]')"
            _TS_BUNDLE_DIR="$(grep '^BUNDLE_DIR=' "$ENV_FILE" | head -1 | cut -d= -f2- | tr -d '[:space:]')"
            for f in "${_TS_POD_STATE_DIR}/zenoh/config.json5" "${_TS_POD_STATE_DIR}/namespace-prefix" "${_TS_POD_STATE_DIR}/data-topic-prefix"; do
                if [ -d "$f" ]; then
                    warn "$f is a directory, not a file (Docker's stray bind-mount placeholder) — removing empty directory"
                    rmdir "$f" 2>/dev/null || warn "  could not remove — not empty, needs manual attention"
                    _TS_MISSING=1
                elif [ ! -f "$f" ]; then
                    warn "$f is missing"
                    _TS_MISSING=1
                else
                    _TS_MODE="$(stat -c '%a' "$f" 2>/dev/null || echo '???')"
                    if [ "$_TS_MODE" != "664" ] && [ "$_TS_MODE" != "666" ]; then
                        warn "$f is mode $_TS_MODE, not group-writable — zenoh-admin (uid 10001) can't rewrite it, so Save & Restart fails with 'Permission denied'"
                        chgrp 10001 "$f" 2>/dev/null && chmod 664 "$f" 2>/dev/null \
                            && ok "  fixed" || warn "  could not fix automatically — chgrp/chmod by hand"
                        _TS_MISSING=1
                    fi
                fi
            done
            if [ -n "$_TS_BUNDLE_DIR" ] && [ -d "${_TS_BUNDLE_DIR}/identity" ]; then
                _TS_MODE="$(stat -c '%a' "${_TS_BUNDLE_DIR}/identity" 2>/dev/null || echo '???')"
                if [ "$_TS_MODE" != "775" ]; then
                    warn "${_TS_BUNDLE_DIR}/identity is mode $_TS_MODE, not 775 — Certificates page uploads may fail with a bare 500"
                    chgrp 10001 "${_TS_BUNDLE_DIR}/identity" 2>/dev/null && chmod 775 "${_TS_BUNDLE_DIR}/identity" 2>/dev/null \
                        && ok "  fixed" || warn "  could not fix automatically — chgrp/chmod by hand"
                    _TS_MISSING=1
                fi
            fi
            _TS_TAK_DIR="${_TS_POD_STATE_DIR}/integrations/tak"
            if [ -d "$_TS_TAK_DIR" ]; then
                _TS_MODE="$(stat -c '%a' "$_TS_TAK_DIR" 2>/dev/null || echo '???')"
                if [ "$_TS_MODE" != "775" ]; then
                    warn "$_TS_TAK_DIR is mode $_TS_MODE, not 775 — TAK credential uploads may fail with a bare 500"
                    chgrp 10001 "$_TS_TAK_DIR" 2>/dev/null && chmod 775 "$_TS_TAK_DIR" 2>/dev/null \
                        && ok "  fixed" || warn "  could not fix automatically — chgrp/chmod by hand"
                    _TS_MISSING=1
                fi
            fi
            [ "$_TS_MISSING" -eq 0 ] && ok "No known state-path issues found"
            ;;
        *) ;;
    esac
fi

exit "$_HEALTH_FAILED"
