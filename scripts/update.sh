#!/usr/bin/env bash
# Fast-forward update with TAK-style cache verification and automatic recovery.
#
#   update.sh                 move to the tip of this branch's upstream (shows the changes and asks first when run from a terminal)
#   update.sh --to <tag>      move to a release tag (for example v0.9.0, or stable); checked with git verify-tag against a signers file
#                             (EFDI_ALLOWED_SIGNERS or $POD_STATE_DIR/zenoh/allowed_signers); refused without one
#   update.sh --rollback      go back to the version this checkout was on before the last update
#   --os                      also patch the host OS (apt upgrade) AFTER the code update; a failure there only warns
#   --os-only                 patch the host OS and nothing else (no fetch)
#   --yes (or EFDI_UPDATE_YES=1) skips the question
#   --force                   rebuild and restart even when nothing changed (without it, an update that finds the checkout on the commit
#                             of the last COMPLETED update stops there: no shutdown, no rebuild, no restart)
# The OS has its own track (unattended security upgrades, fleet os_update); by default this script moves the code only.

# A helper is called without arguments on purpose.
# shellcheck disable=SC2119
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"   # -P: the real folder, also when called through a symlink
ENV_FILE="$ROOT/compose/.env"
COMPOSE_FILE="$ROOT/compose/docker-compose.yml"
PYTHON="$ROOT/compose/venv/bin/python3"

ORIG_ARGS=("$@")          # kept for the restart below, when update.sh itself changed
TARGET_TAG="" ROLLBACK=0 ASSUME_YES="${EFDI_UPDATE_YES:-0}" OS_PATCH=0 OS_ONLY=0 FORCE=0
while [ $# -gt 0 ]; do
    case "$1" in
        --to) [ $# -ge 2 ] || { echo "update.sh: --to needs a tag" >&2; exit 2; }; TARGET_TAG="$2"; shift 2 ;;
        --rollback) ROLLBACK=1; shift ;;
        --yes|-y) ASSUME_YES=1; shift ;;
        --os) OS_PATCH=1; shift ;;
        --os-only) OS_ONLY=1; shift ;;
        --force) FORCE=1; shift ;;
        *) echo "usage: update.sh [--to <tag> | --rollback] [--yes] [--os | --os-only] [--force]" >&2; exit 2 ;;
    esac
done
[ -z "$TARGET_TAG" ] || [ "$ROLLBACK" = 0 ] || { echo "update.sh: use --to or --rollback, not both" >&2; exit 2; }

# shellcheck source=scripts/_spinner.sh
. "$ROOT/scripts/_spinner.sh"
# shellcheck source=scripts/_release.sh
. "$ROOT/scripts/_release.sh"
# shellcheck source=scripts/_os.sh
. "$ROOT/scripts/_os.sh"
# shellcheck source=scripts/_deps.sh
. "$ROOT/scripts/_deps.sh"
# shellcheck source=scripts/_selftest.sh
. "$ROOT/scripts/_selftest.sh"
# shellcheck source=scripts/scrub_admin_secret.sh
. "$ROOT/scripts/scrub_admin_secret.sh"
# shellcheck source=scripts/cleanup_stale_pycache.sh
. "$ROOT/scripts/cleanup_stale_pycache.sh"
# shellcheck source=scripts/check_docker_disk_space.sh
. "$ROOT/scripts/check_docker_disk_space.sh"

# ── OS facts first, in the RutOS login-banner layout ─────────────────────
# shellcheck source=scripts/_banner.sh
[[ -f "$ROOT/scripts/_banner.sh" ]] && { . "$ROOT/scripts/_banner.sh"; os_banner; }

# ── Startup banner ──────
echo -e "${C}"
cat <<'BANNER'
=====================================================================
 _____ _____ ____ ___    ____    _  _____ _______        ___ __   __
| ____|  ___|  _ \_ _|  / ___|  / \|_   _| ____\ \      / / \\ \ / /
|  _| | |_  | | | | |  | |  _  / _ \ | | |  _|  \ \ /\ / / _ \\ V /
| |___|  _| | |_| | |  | |_| |/ ___ \| | | |___  \ V  V / ___ \| |
|_____|_|   |____/___|  \____/_/   \_\_| |_____|  \_/\_/_/   \_\_|
=====================================================================
BANNER
echo -e "${NC}"

# Numbered, framed step banners (
# "====\n[N/TOTAL] Title...\n====" style), overriding _spinner.sh's plain
# underlined section() for this script only.
TOTAL_STEPS=$(( $(grep -c '^section "' "${BASH_SOURCE[0]}") + OS_PATCH ))
STEP=0
SECTION_TITLE=""
_SECTION_RULE="$(printf '=%.0s' $(seq 1 70))"
section() {
    STEP=$((STEP + 1))
    SECTION_TITLE="$*"
    echo -e "\n${C}${_SECTION_RULE}${NC}"
    echo -e "${C}[$STEP/$TOTAL_STEPS] ${SECTION_TITLE}...${NC}"
    echo -e "${C}${_SECTION_RULE}${NC}\n"
}
section_done() { ok "[$STEP/$TOTAL_STEPS] ${SECTION_TITLE} COMPLETED."; }

section "Pre-flight checks"
[ -f "$ENV_FILE" ] || fail "compose/.env not found — run ./scripts/install.sh first"
[ -d "$ROOT/.git" ] || fail "Not a git repo — clone via git, not a manual download"
cd "$ROOT"

# Same check as reinstall.sh: if install.sh never finished, the Zenoh router
# config doesn't exist yet — `docker compose up` doesn't error on a missing
# bind-mount source, Docker silently creates an empty directory there
# instead, and zenohd then crashes with a confusing "Is a directory" instead
# of the real problem. Catch it here with an actionable message.
POD_STATE_DIR="$(grep '^POD_STATE_DIR=' "$ENV_FILE" | head -1 | cut -d= -f2- | tr -d '[:space:]')"
ZENOH_CONFIG="${POD_STATE_DIR}/zenoh/config.json5"
# The router runs as uid/gid 10001 since the efdi-zenoh-router 1.10.2-pq image (upstream's ran as root): its config, TLS files and
# plugins must be group-readable by 10001. Group only: private keys stay closed to everyone else.
for _p in "$POD_STATE_DIR/zenoh/tls" "$POD_STATE_DIR/zenoh/plugins" "$ZENOH_CONFIG"; do
    [ -e "$_p" ] || continue
    find "$_p" -xdev -type d -exec chgrp 10001 {} + -exec chmod g+rx {} + 2>/dev/null || true
    find "$_p" -xdev -type f -exec chgrp 10001 {} + -exec chmod g+r {} + 2>/dev/null || true
done
if [ -d "$ZENOH_CONFIG" ]; then
    rmdir "$ZENOH_CONFIG" 2>/dev/null || true
fi
# The radar visibility directory is bind-mounted into the admin container (api/radar_sites.py); pods installed before it existed lack it,
# and Docker would create it root-owned and unwritable for the admin.
mkdir -p "$POD_STATE_DIR/integrations/radar"
chgrp 10001 "$POD_STATE_DIR/integrations/radar" 2>/dev/null || true
chmod 775 "$POD_STATE_DIR/integrations/radar" 2>/dev/null || true
mkdir -p "$POD_STATE_DIR/integrations/release"
chgrp 10001 "$POD_STATE_DIR/integrations/release" 2>/dev/null || true
chmod 775 "$POD_STATE_DIR/integrations/release" 2>/dev/null || true
[ -f "$ZENOH_CONFIG" ] || fail "Zenoh config not found at $ZENOH_CONFIG — this deployment was never fully installed. Run ./scripts/install.sh and choose Full reconfigure first."

# Same stray-directory bug, same fix, for the two other individually
# bind-mounted state files (see docker-compose.yml) — an install predating
# either file's introduction leaves Docker's empty-directory placeholder
# behind, which then breaks every config/cert apply with "Is a directory".
for state_file in namespace-prefix data-topic-prefix; do
    path="${POD_STATE_DIR}/${state_file}"
    if [ -d "$path" ]; then
        rmdir "$path" 2>/dev/null || true
    fi
    [ -f "$path" ] || printf 'EFDI\n' >"$path"
    # the console (group 10001) writes both. Here too, not only in service-perms.sh: an update at night has no root, and the owner may do this
    chgrp 10001 "$path" 2>/dev/null || true
    chmod g+rw "$path" 2>/dev/null || true
done

# zenoh-admin bind-mounts BUNDLE_DIR/identity :rw so the Certificates page can
# write its own uploaded/rotated identity (api/certs_bootstrap.py), but the
# container always runs as the fixed non-root uid/gid 10001 — a directory
# created before this self-heal existed (or by scripts/gen-certs.sh, which
# runs as the host operator) stays owned by the wrong uid with no group-write,
# so every cert upload/rotation fails with a bare "Operation failed" (a 500
# with no detail, since Caddy has nothing useful to relay). Safe to re-run;
# best-effort since a non-root host operator may not be able to chgrp to an
# arbitrary gid — the group must already exist or map via /etc/subgid.
BUNDLE_DIR="$(grep '^BUNDLE_DIR=' "$ENV_FILE" | head -1 | cut -d= -f2- | tr -d '[:space:]')"
if [ -n "$BUNDLE_DIR" ] && [ -d "${BUNDLE_DIR}/identity" ]; then
    chgrp 10001 "${BUNDLE_DIR}/identity" 2>/dev/null || true
    chmod 775 "${BUNDLE_DIR}/identity" 2>/dev/null || true
fi
section_done

if [ "$OS_ONLY" = 1 ]; then
    section "Host OS patching"
    os_patch || true
    section_done
    exit 0
fi

section "Zenoh-native video prototype (optional)"
# gst-plugin-zenoh (zenohsrc/zenohsink) for video_zenoh_bridge.py — idempotent,
# skips straight through once installed. Best-effort: a failure here never
# fails the update, it just leaves that one service unavailable (see
# start.sh's video-zenoh-bridge svc_ready()).
bash "$ROOT/scripts/ensure-gst-zenoh.sh" \
    || warn "gst-plugin-zenoh setup failed — video-zenoh-bridge unavailable for now. Re-run scripts/ensure-gst-zenoh.sh later."
section_done

section "Pulling latest changes"
branch="$(release_branch)" || fail "Cannot tell which branch to follow (see above)"
upstream="$(git rev-parse --abbrev-ref "${branch}@{upstream}" 2>/dev/null)" \
    || fail "Branch '$branch' has no upstream configured"
old_head="$(git rev-parse HEAD)"

# This pod's checkout is a deployment target, not a place for hand-edited
# tracked files — the only intended local state is .env / PID / state dirs
# (all untracked). But live troubleshooting sometimes leaves a tracked file
# hand-patched here (e.g. over SSH) ahead of the matching commit landing
# upstream, and previously that made this fast-forward hard-fail with a
# manual-intervention wall of text every single time, on every subsequent
# ./update.sh run, until someone ran `git checkout -- <files>` by hand.
# Stash any tracked modifications out of the way first so the pull always
# goes through; the stash is discarded (not restored) afterward, since a
# hand-patch on this pod is superseded, by definition, the moment the real
# commit is pulled — this pod is never the place such a change should live.
autostash=0
if [ -n "$(git status --porcelain --untracked-files=no --ignore-submodules=all)" ]; then
    warn "Tracked files were locally modified on this pod — stashing them so the pull can proceed (they will be discarded, not restored, since this pod's checkout should always match the repo):"
    git status --porcelain --untracked-files=no --ignore-submodules=all
    git stash push -q -m "update.sh-autostash-$(date +%s)"
    autostash=1
fi

# The gateway's resolver (NetBird's) drops a lookup now and then (docs: troubleshooting, DNS); give the remote's name a few
# chances to resolve before git is blamed. Never fails by itself: git reports a name that really does not resolve.
_remote_host="$(git remote get-url origin 2>/dev/null | sed -nE 's#^[a-z+]+://([^@/]*@)?([^/:]+).*#\2#p')"
if [[ -n "$_remote_host" ]]; then
    for _try in 1 2 3 4 5; do
        getent hosts "$_remote_host" >/dev/null 2>&1 && break
        sleep 3
    done
fi

# A private remote asks for a username and a password (or token). Ask before the spinner starts so the prompt is visible, and keep the
# answer in memory only (git credential-cache, wiped when this script ends): nothing is written to disk, even when the host has a credential
# helper such as `store` configured (the empty helper below resets it). Without a terminal, never prompt.
_git_cred=(-c "credential.helper=" -c "credential.helper=cache --timeout=300")
_ledger_to=""
STOPPED=0   # 1 while the containers and services are down: whatever ends the script then, they are started again
_update_exit() {
    local rc=$?
    git credential-cache exit >/dev/null 2>&1 || true
    [ "$STOPPED" = 0 ] || restore_previous
    rm -f "${POD_STATE_DIR}/update-stopped"
    [ -z "$_ledger_to" ] || release_ledger "${POD_STATE_DIR}/update-history.jsonl" end "$_ledger_from" "$_ledger_to" "$_ledger_mode" "$rc"
}
trap _update_exit EXIT
if [ "$ROLLBACK" = 0 ] && [ -t 0 ] && [ -t 1 ]; then
    _ls_err="$(mktemp)"
    if ! git "${_git_cred[@]}" ls-remote origin >/dev/null 2>"$_ls_err"; then
        cat "$_ls_err" >&2
        if grep -qE 'returned error: 5[0-9][0-9]' "$_ls_err"; then
            _code="$(grep -oE 'returned error: 5[0-9][0-9]' "$_ls_err" | head -1 | grep -oE '5[0-9][0-9]')"
            rm -f "$_ls_err"
            fail "The git server answered HTTP ${_code}: the server or its proxy is down or restarting. Your username and token are not the problem; try again in a few minutes, or check the Forgejo host."
        elif grep -qE 'returned error: 40[13]|Authentication failed' "$_ls_err"; then
            rm -f "$_ls_err"
            fail "The git server refused the username or token (docs: Updating from a private repository)"
        fi
        rm -f "$_ls_err"
        fail "Could not reach the git remote (no network, DNS, or a wrong address); see the git message above (docs: Updating from a private repository)"
    fi
    rm -f "$_ls_err"
else
    export GIT_TERMINAL_PROMPT=0
fi

pull_log="$(mktemp)"
spin_start "Fetching latest changes ($upstream)"
# The way back needs no server: the version before is in this checkout.
if [ "$ROLLBACK" = 0 ] && ! git "${_git_cred[@]}" fetch --prune --tags --force >"$pull_log" 2>&1; then
    spin_stop ""
    cat "$pull_log"
    rm -f "$pull_log"
    fail "git fetch failed — an authentication or 'repository not found' message above means the username or token was refused (docs: Updating from a private repository); otherwise check network and the remote"
fi
_signers="${EFDI_ALLOWED_SIGNERS:-}"
# The gateway's console writes the signers it was given next to the router config; an edge gets its own copy from the fleet intent.
[ -n "$_signers" ] || { [ -r "${POD_STATE_DIR}/zenoh/allowed_signers" ] && _signers="${POD_STATE_DIR}/zenoh/allowed_signers"; } || true
_previous_file="${POD_STATE_DIR}/previous-version"
if ! target="$(release_target "$upstream" "$TARGET_TAG" "$ROLLBACK" "$_previous_file" "$_signers" 2>>"$pull_log")"; then
    spin_stop ""
    cat "$pull_log"
    rm -f "$pull_log"
    fail "Cannot choose the version to move to (see above)"
fi
_ledger_from="$(git describe --tags --always "$old_head" 2>/dev/null || echo "$old_head")"
_ledger_to="$(git describe --tags --always "$target" 2>/dev/null || echo "$target")"
_ledger_mode="update"; [ "$ROLLBACK" = 1 ] && _ledger_mode="rollback"; [ -z "$TARGET_TAG" ] || _ledger_mode="to-tag"
release_ledger "${POD_STATE_DIR}/update-history.jsonl" start "$_ledger_from" "$_ledger_to" "$_ledger_mode"
if [ "$target" != "$old_head" ]; then
    spin_stop "Now at $(release_describe); moving to $(git describe --tags --always "$target")"
    git --no-pager log --oneline --max-count=25 "$old_head..$target" 2>/dev/null || true
    if git merge-base --is-ancestor "$target" "$old_head"; then warn "This moves BACK to an older version"; fi
    if [ "$ASSUME_YES" != 1 ] && [ -t 0 ] && [ -t 1 ]; then
        read -rp "  Proceed? [Y/n]: " _go
        if ! [[ "${_go:-Y}" =~ ^[Yy] ]]; then
            [ "$autostash" = "1" ] && git stash pop -q
            rm -f "$pull_log"
            fail "Cancelled; nothing was changed"
        fi
    fi
    spin_start "Moving to $(git describe --tags --always "$target")"
fi
named=1; [ -n "$TARGET_TAG" ] || [ "$ROLLBACK" = 1 ] || named=0      # the tip of a branch carries no signature
if ! release_apply "$target" "$named" >>"$pull_log" 2>&1; then
    spin_stop ""
    cat "$pull_log"
    rm -f "$pull_log"
    fail "Could not move to the chosen version (see above)"
fi
# Not on a rollback: this script starts itself again after the move, and the version just left would then be the next target, for ever.
[ "$ROLLBACK" = 1 ] || [ "$old_head" = "$(git rev-parse HEAD)" ] || release_remember "$old_head" "$_previous_file"
rm -f "$pull_log"
if [ "$autostash" = "1" ]; then
    warn "Discarding the stashed local modifications (superseded by the pull above)"
    git stash drop -q
fi
spin_stop "Up to date: $(git log -1 --format='%h %s')"

if [ "$old_head" != "$(git rev-parse HEAD)" ]; then
    git --no-pager diff --stat "$old_head" HEAD
    cleanup_stale_pycache "$old_head" HEAD
    cleanup_stale_service_state "$old_head" HEAD "$POD_STATE_DIR"
    # This script AND every file it sources are already loaded in the old version; a change to any of them restarts it. (The old check named `update.sh`,
    # a path that does not exist at the repository root, so it never fired.)
    # shellcheck disable=SC2016  # the single quotes are a sed program, not a shell expansion
    mapfile -t _self_files < <({ echo scripts/update.sh; sed -n 's|^\. "\$ROOT/\(scripts/[A-Za-z0-9_]*\.sh\)".*|\1|p' "$ROOT/scripts/update.sh"; })
    if ! git diff --quiet "$old_head" HEAD -- "${_self_files[@]}"; then
        info "update.sh or a script it loads changed — restarting from the updated version"
        exec bash "$ROOT/scripts/update.sh" "${ORIG_ARGS[@]}"
    fi
else
    dim "No changes — already up to date."
fi
section_done

# Nothing new since the last update that COMPLETED: stop here (no shutdown, rebuild or restart). The marker is written only at the very end, so an
# update that was interrupted after the pull is finished by the next run instead of being skipped.
_deployed_file="${POD_STATE_DIR}/deployed-commit"
if [ "$FORCE" = 0 ] && [ -f "$_deployed_file" ] && [ "$(cat "$_deployed_file")" = "$(git rev-parse HEAD)" ]; then
    if [ "$OS_PATCH" = 1 ]; then
        section "Host OS patching"
        os_patch || true
        section_done
    fi
    ok "Nothing to update: services left running on $(git log -1 --format='%h %s') (--force rebuilds anyway)"
    exit 0
fi

# After the pull on purpose: when this script itself changed it has been restarted from the new version by now, so a new step runs on the same update.
section "System packages"
# Only what is MISSING is installed (one list in _os.sh); nothing is upgraded here. OS patching is --os / --os-only.
os_ensure_packages
# A host installed before the OS track existed gets the unattended security upgrades once (EFDI_OS_AUTO_SECURITY=0 leaves it alone).
[ "${EFDI_OS_AUTO_SECURITY:-1}" != 1 ] || [ -f /etc/apt/apt.conf.d/52efdi-unattended ] || os_auto_security || true
section_done

section "Directory layout"
# Old directory names (certs/local ...) become the current ones; old names stay as links. Idempotent.
"$ROOT/scripts/migrate-layout.sh" --execute
# The service user and the admin container (gid 10001) share the state files: group them (scripts/service-perms.sh). Root, else sudo.
if [ "$(id -u)" -eq 0 ]; then
    "$ROOT/scripts/service-perms.sh" || warn "Shared state permissions were not set: run scripts/service-perms.sh as root."
elif command -v sudo >/dev/null 2>&1; then
    sudo "$ROOT/scripts/service-perms.sh" || warn "Shared state permissions were not set: run scripts/service-perms.sh as root."
else
    warn "Neither root nor sudo: shared state permissions were not set (run scripts/service-perms.sh as root)."
fi
section_done

section "Environment backfill"
chmod 600 "$ENV_FILE"
backfill() {
    local key="$1" value="$2"
    if ! grep -q "^${key}=." "$ENV_FILE"; then
        sed -i "/^${key}=/d" "$ENV_FILE"
        printf '%s=%s\n' "$key" "$value" >>"$ENV_FILE"
        ok "Added $key"
    fi
}
backfill ZENOH_ADMIN_DB_USER zenoh_admin
backfill ZENOH_ADMIN_DB_PASSWORD "$(openssl rand -hex 24)"
backfill ZENOH_ADMIN_DB_PORT 5433
backfill EFDI_DB_DATA_DIR "${POD_STATE_DIR}/zenoh-admin/postgres"
backfill ZENOH_ADMIN_SECRET_KEY "$(openssl rand -hex 32)"
backfill ZENOH_ADMIN_FIRST_USER admin
backfill EFDI_CONTROL_TOKEN "$(openssl rand -hex 32)"
backfill MEDIAMTX_API_PASS "$(openssl rand -hex 24)"
backfill MEDIAMTX_PUBLISH_PASS "$(openssl rand -hex 16)"
grep -q '^ZENOH_ADMIN_FIRST_PASS=' "$ENV_FILE" \
    || printf 'ZENOH_ADMIN_FIRST_PASS=\n' >>"$ENV_FILE"
section_done

section "Docker storage preflight"
EFDI_DB_DATA_DIR="$(grep '^EFDI_DB_DATA_DIR=' "$ENV_FILE" | head -1 | cut -d= -f2- | tr -d '[:space:]')"
mkdir -p "$EFDI_DB_DATA_DIR"
# Same FUSE guard as install.sh — the database must never end up on the
# JuiceFS-backed POD_STATE_DIR. See docs/04-configuration.md.
_db_data_fstype="$(stat -f -c %T "$EFDI_DB_DATA_DIR" 2>/dev/null || echo unknown)"
case "$_db_data_fstype" in
    fuseblk|fuse*|juicefs)
        fail "EFDI_DB_DATA_DIR ($EFDI_DB_DATA_DIR) is on a FUSE filesystem ($_db_data_fstype). Set it to a local path in compose/.env before continuing."
        ;;
esac

check_docker_disk_space
section_done

section "Image build"
# While the old services still run: building the router takes minutes, and a build that fails has changed nothing.
GIT_COMMIT="$(git rev-parse HEAD)"
export GIT_COMMIT
APP_VERSION="$(git describe --tags --always 2>/dev/null || printf %s "$GIT_COMMIT")"
export APP_VERSION
run_spin "Building updated infrastructure" "Infrastructure image built" \
    docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" build \
    || fail "Infrastructure build failed"
section_done

section "Shutdown"
# Stop everything before anything is changed, remembering what was on, so the update never swaps files
# or containers under a running service and the same set comes back afterwards. Data volumes and the
# saved launcher selection are kept.
PID_DIR="${POD_STATE_DIR}/.pids"
RUNNING_NATIVE=""
for pid_file in "$PID_DIR"/*.pid; do
    [ -f "$pid_file" ] || continue
    kill -0 "$(cat "$pid_file" 2>/dev/null)" 2>/dev/null || continue
    name="$(basename "$pid_file" .pid)"
    RUNNING_NATIVE="${RUNNING_NATIVE:+$RUNNING_NATIVE,}$name"
done
# When a failed update goes back (below), only a part of it runs, or nothing: what ran before that update belongs to the lists too.
EFDI_RESTORE_RUNNING="$(tr ', ' '\n' <<<"$RUNNING_NATIVE,${EFDI_RESTORE_RUNNING:-}" | sort -u | sed '/^$/d' | paste -sd,)"
export EFDI_RESTORE_RUNNING
RUNNING_INFRA="$(docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" --profile '*' ps --orphans=false --services --status running 2>/dev/null | tr '\n' ' ')"
RUNNING_INFRA="$(tr ' ' '\n' <<<"$RUNNING_INFRA ${EFDI_RESTORE_INFRA:-}" | sort -u | sed '/^$/d' | paste -sd' ')"
export EFDI_RESTORE_INFRA="$RUNNING_INFRA"
info "Running before the update — native: ${RUNNING_NATIVE:-none}; infrastructure: ${RUNNING_INFRA:-none}"
# Called by _update_exit: no step after this point may leave the pod down.
restore_previous() {
    # The database stays: a version only adds columns with a default (ADDED_COLUMNS in api/main.py), so the one before runs on it. A failed self-test
    # alone does not come here: the pod runs then.
    local good
    if [ "$ROLLBACK" = 0 ] && good="$(release_before "$_previous_file" "$_deployed_file")" && [ -n "$good" ]; then
        warn "This version does not run here — going back to $(git describe --tags --always "$good" 2>/dev/null)"
        printf '%s\n' "$good" > "$_previous_file"
        rm -f "$_deployed_file"     # else the run below finds nothing to do
        if bash "$ROOT/scripts/update.sh" --rollback --yes; then
            # an older update.sh does not know the lists of before: what a person had started by hand
            # shellcheck disable=SC2086  # RUNNING_INFRA is a space-separated list of service names
            [ -z "$RUNNING_INFRA" ] || docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" --profile '*' up -d $RUNNING_INFRA >/dev/null 2>&1 || true
            EFDI_NONINTERACTIVE=1 "$ROOT/scripts/start.sh" --restore >/dev/null 2>&1 || true
            warn "Not updated. The version before runs again: $(release_describe)"
            return
        fi
    fi
    warn "Update step failed — starting the previous services again"
    # shellcheck disable=SC2086  # RUNNING_INFRA is a space-separated list of service names
    [ -z "$RUNNING_INFRA" ] || docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" --profile '*' up -d $RUNNING_INFRA >/dev/null 2>&1 || true
    EFDI_NONINTERACTIVE=1 "$ROOT/scripts/start.sh" --restore >/dev/null 2>&1 || true
}
STOPPED=1
echo "$RUNNING_INFRA" > "${POD_STATE_DIR}/update-stopped"      # for start.sh at boot, when the power goes before they run again
sync "${POD_STATE_DIR}/update-stopped"
"$ROOT/scripts/stop.sh" native
docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" --profile '*' stop >/dev/null 2>&1 || true
ok "Everything stopped"
section_done

section "Python dependencies"
if [ ! -x "$PYTHON" ]; then
    python3 -m venv "$ROOT/compose/venv"
fi
pip_dep_args "$ROOT" "$ROOT/compose/requirements.txt" "$ROOT/compose/zenoh-admin/requirements.txt"
run_spin "Synchronizing Python dependencies" "Python dependencies synchronized" \
    "$PYTHON" -m pip install --disable-pip-version-check "${PIP_DEP_ARGS[@]}" \
    || fail "Python dependency installation failed"
section_done

section "Infrastructure restart"
info "Starting the infrastructure (changed containers are recreated, the rest start as they were)..."
docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" up -d --remove-orphans \
    || { dump_service_logs "$COMPOSE_FILE" "$ENV_FILE"; fail "Infrastructure restart failed"; }
if [ -n "$RUNNING_INFRA" ]; then
    # shellcheck disable=SC2086  # RUNNING_INFRA is a space-separated list of service names
    docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" --profile '*' up -d $RUNNING_INFRA \
        || { dump_service_logs "$COMPOSE_FILE" "$ENV_FILE"; fail "Restarting the previously running infrastructure failed"; }
fi
for _ in $(seq 1 60); do
    [ "$(docker inspect -f '{{.State.Health.Status}}' "${ROUTER_WATCHDOG_CONTAINER:-efdi-pod-zenoh-router}" 2>/dev/null)" = "healthy" ] && break
    sleep 2
done
ok "Infrastructure started"

# Rebuilding retags the image, which leaves the previous build behind as an untagged ("dangling")
# image, and BuildKit keeps growing its layer cache. Remove the dangling images (never one a
# container uses, never a volume) and cap the cache so repeated updates cannot fill the disk.
# The cache is kept up to EFDI_BUILD_CACHE_KEEP (default 3gb) so the next update stays incremental.
docker image prune -f >/dev/null 2>&1 || true
docker builder prune -f --keep-storage "${EFDI_BUILD_CACHE_KEEP:-3gb}" >/dev/null 2>&1 || true
ok "Old images removed, build cache capped at ${EFDI_BUILD_CACHE_KEEP:-3gb}"

"$ROOT/scripts/install-mediamtx.sh" || warn "mediamtx (video) was not installed or updated: run scripts/install-mediamtx.sh again; everything else works without it."
info "Starting the native bridges and layers that were running (plus the saved selection)..."
EFDI_NONINTERACTIVE=1 "$ROOT/scripts/start.sh" --restore
ok "Native runtime restored"
"$ROOT/scripts/install-boot-unit.sh" || warn "The boot unit (efdi-start.service) was not installed: after a reboot run scripts/start.sh --restore by hand."
"$ROOT/scripts/install-logrotate.sh" || warn "Log rotation (efdi-logrotate.timer) was not installed: the logs in ${POD_STATE_DIR}/logs keep growing."
"$ROOT/scripts/install-crl-fetch.sh" || warn "The CRL fetch (efdi-crl-fetch.timer) was not installed: the router checks no revoked certificates."

scrub_admin_bootstrap_secret "$ENV_FILE" \
    || fail "Admin bootstrap credential could not be removed safely"

info "Restarting zenoh-admin-proxy to refresh the backend connection..."
docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" restart zenoh-admin-proxy \
    || fail "zenoh-admin-proxy restart failed"
_dead="$(release_dead "$PID_DIR" "$EFDI_RESTORE_RUNNING")"
# a container that ran before, that this version still has, and that does not run
_dead="$_dead $(comm -12 <(tr ' ' '\n' <<<"$RUNNING_INFRA" | sort -u) <(comm -23 \
    <(docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" --profile '*' config --services 2>/dev/null | sort -u) \
    <(docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" --profile '*' ps --services --status running 2>/dev/null | sort -u)) | paste -sd' ')"
[ -z "${_dead// /}" ] || fail "These programs ran before the update and do not run now: $_dead (see ${POD_STATE_DIR}/logs, or docker logs)"
STOPPED=0
ok "zenoh-admin-proxy restarted"
section_done

section "Router session check"
# `docker compose up -d` leaves an unchanged router running, and a router can keep listening
# while it refuses every new Zenoh session (the bridges then loop on "Unable to connect to any of
# [tcp/127.0.0.1:7448]"). Open a real session the way a bridge does; if that fails, restart the
# router and the native services once so an update never ends with every feed dark.
router_session_ok() {
    PYTHONPATH="$ROOT/transformer:$ROOT/transformer/control:$ROOT/compose/generated:$ROOT/compose/generated/protocols:$ROOT/compose:$ROOT/compose/control" timeout 20 "$PYTHON" -c \
        'from protocols.vendors.random.gateway import open_session; open_session().close()' >/dev/null 2>&1
}
router_ok=0
for _ in 1 2 3 4; do
    router_session_ok && { router_ok=1; break; }
    sleep 5
done
if [ "$router_ok" -eq 1 ]; then
    ok "Zenoh router accepts sessions"
else
    warn "Zenoh router refuses new sessions — restarting it and the native services"
    STOPPED=1
    docker restart "${ROUTER_WATCHDOG_CONTAINER:-efdi-pod-zenoh-router}" >/dev/null \
        || fail "Zenoh router restart failed"
    _until=$((SECONDS + 90))      # an attempt itself may take 20 s
    while (( SECONDS < _until )); do router_session_ok && { router_ok=1; break; }; sleep 2; done
    [ "$router_ok" -eq 1 ] || fail "Zenoh router still refuses sessions after a restart"
    "$ROOT/scripts/stop.sh" native
    EFDI_NONINTERACTIVE=1 "$ROOT/scripts/start.sh" --restore
    STOPPED=0
    ok "Zenoh router restarted, native runtime restored"
fi
section_done

section "Self-test"
if ! efdi_selftest; then
    warn "Self-test failed — escalating to health.sh for automatic recovery"
    EFDI_NONINTERACTIVE=1 bash "$ROOT/scripts/health.sh" || fail "Health check failed — see output above"
fi
section_done

if [ "$OS_PATCH" = 1 ]; then
    section "Host OS patching"
    os_patch || true
    section_done
fi

# ── Done ─────
git rev-parse HEAD > "${POD_STATE_DIR}/deployed-commit"    # what the next run compares against (see "Nothing to update" above)
sync
echo -e "\n${G}${_SECTION_RULE}${NC}"
echo -e "${G}${BOLD}  EFDI UPDATE COMPLETED SUCCESSFULLY${NC}"
echo -e "${G}${_SECTION_RULE}${NC}\n"
printf '  Version: %s   (go back: scripts/update.sh --rollback)\n' "$(release_describe)"
printf '  %bLogs:%b  tail -f "%s"\n\n' \
    "$DIM" "$NC" "\${POD_STATE_DIR}/logs/<service>.log"
