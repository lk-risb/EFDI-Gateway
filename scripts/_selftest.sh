# shellcheck shell=bash
# Shared live deployment self-test. Source after scripts/_spinner.sh.

# Every selected service runs, with all its parts (a receiver of one radar category too). A start takes a moment, and the supervisor brings
# back what died: up to a minute for both.
efdi_services_up() {
    local down="" state
    state="$(grep '^POD_STATE_DIR=' "$ENV_FILE" | head -1 | cut -d= -f2- | tr -d '[:space:]')"
    [ -n "$state" ] || { warn "Self-test FAILED: POD_STATE_DIR is not set in $ENV_FILE"; return 1; }
    for _ in $(seq 1 30); do
        down="$(POD_STATE_DIR="$state" "$PYTHON" "$ROOT/compose/control/supervisor.py" --check 2>&1)" && return 0
        sleep 2
    done
    while IFS= read -r line; do warn "Self-test FAILED: service $line"; done <<<"$down"
    return 1
}

efdi_selftest() {
    local dc=(docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE")
    local failed=0 container

    info "Self-test: checking EFDI infrastructure..."

    for service in zenoh-router zenoh-admin-db zenoh-admin zenoh-admin-proxy; do
        container="$("${dc[@]}" ps -q "$service" 2>/dev/null)"
        if [ -z "$container" ] || [ "$(docker inspect -f '{{.State.Running}}' "$container" 2>/dev/null)" != "true" ]; then
            warn "Self-test FAILED: $service is not running"
            failed=1
        fi
    done

    container="$("${dc[@]}" ps -q zenoh-admin-db 2>/dev/null)"
    local db_user db_port
    db_user="$(grep '^ZENOH_ADMIN_DB_USER=' "$ENV_FILE" | head -1 | cut -d= -f2-)"
    # docker-compose.yml's own default (see the zenoh-admin-db command:
    # override) is 5433, not Postgres' standard 5432 — pg_isready assumes
    # 5432 when -p is omitted, so this reported a false "not ready" on any
    # deployment using that default (or any other non-5432 override) even
    # with a genuinely healthy database.
    db_port="$(grep '^ZENOH_ADMIN_DB_PORT=' "$ENV_FILE" | head -1 | cut -d= -f2-)"
    db_port="${db_port:-5433}"
    if [ -n "$container" ] && ! docker exec "$container" \
        pg_isready -U "$db_user" -d admin -p "$db_port" >/dev/null 2>&1; then
        warn "Self-test FAILED: PostgreSQL is not ready"
        failed=1
    fi

    local api_ready=0 api_error=""
    for _ in $(seq 1 60); do
        if api_error="$("$PYTHON" - <<'PY' 2>&1 >/dev/null
import urllib.request
urllib.request.urlopen("http://127.0.0.1:8895/auth/oidc/config", timeout=3).read(1)   # a public API route (the docs are off by default)
PY
)"
        then
            api_ready=1
            break
        fi
        sleep 2
    done
    if [ "$api_ready" -ne 1 ]; then
        warn "Self-test FAILED: zenoh-admin API is not reachable on loopback (last error: $(printf '%s' "$api_error" | tail -1 | cut -c1-200))"
        failed=1
    fi

    efdi_services_up || failed=1

    if [ "$failed" -eq 0 ]; then
        ok "Live EFDI self-test passed"
        return 0
    fi
    return 1
}
