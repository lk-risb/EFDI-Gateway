#!/usr/bin/env bash
# Moves a host from the old directory names to the current ones (layout rename, 2026-11-12). Idempotent and
# non-destructive: every old name is kept as a symlink to the new one, compose/.env is copied first.
# Dry run by default; `--execute` applies it. update.sh runs it with --execute after the code is pulled.
#
#   scripts/migrate-layout.sh              show what would move
#   scripts/migrate-layout.sh --execute    move it
#
# Steps (add new renames at the end, never reorder):
#   1. ${BUNDLE_DIR}/local          -> ${BUNDLE_DIR}/identity   (the pod's own certificate); .env EFDI_CERT_DIR follows
#   2. <repo>/.test-pod-state       -> <repo>/state             (the pod's state directory); .env POD_STATE_DIR follows
#   3. ${BUNDLE_DIR}/identity/efdi-ca-root-key.pem -> ${BUNDLE_DIR}/ca/   (out of the folder the console mounts; no link)
#
# Running containers and processes keep their open files (a rename does not change the inode) and the old name
# still resolves through the symlink, so nothing needs to stop first; they pick up the new path at their next start.

# A && B || C is used as a short if on purpose: `|| true` keeps `set -e` quiet when a step does not apply.
# shellcheck disable=SC2015
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"   # -P: the real folder, also when called through a symlink
ENV_FILE="${EFDI_ENV_FILE:-$ROOT/compose/.env}"
EXECUTE=0
[[ "${1:-}" == "--execute" ]] && EXECUTE=1

env_get() { [[ -f "$ENV_FILE" ]] && grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- | tr -d '[:space:]' || true; }
say() { printf '%s\n' "$*"; }
changed=0
backed_up=0

backup_env() {
    (( EXECUTE )) && (( ! backed_up )) && [[ -f "$ENV_FILE" ]] && cp -p "$ENV_FILE" "$ENV_FILE.bak-layout" && backed_up=1 || true
}

# move_dir <old> <new>: rename old to new and leave old as a symlink; refuses when both exist as real directories.
move_dir() {
    local old="$1" new="$2"
    if [[ -L "$old" ]]; then return 0; fi
    [[ -d "$old" ]] || return 0
    if [[ -e "$new" ]]; then
        # Docker makes an empty folder for a bind mount whose source is missing: that one holds nothing.
        if [[ -d "$new" && -z "$(ls -A "$old")" ]]; then
            changed=1
            say "link      $old (empty) -> $new"
            if (( EXECUTE )); then rmdir "$old"; ln -s "$(basename "$new")" "$old"; fi
            return 0
        fi
        say "CONFLICT  $old and $new both exist: left alone, merge by hand"
        return 0
    fi
    changed=1
    say "move      $old -> $new (old name kept as a link)"
    if (( EXECUTE )); then
        mv "$old" "$new"
        ln -s "$(basename "$new")" "$old"   # relative (same directory): survives moving the checkout
    fi
}

# set_env <key> <old suffix> <new suffix>: a path value that ends in the old suffix now ends in the new one.
set_env() {
    local key="$1" from="$2" to="$3" value
    value="$(env_get "$key")"
    [[ "$value" == *"$from" ]] || return 0
    changed=1
    say "env       $key=$value -> ${value%"$from"}$to"
    if (( EXECUTE )); then
        backup_env
        sed -i "s#^$key=.*#$key=${value%"$from"}$to#" "$ENV_FILE"
    fi
}

# 1. the pod identity directory
bundle="$(env_get BUNDLE_DIR)"
if [[ -n "$bundle" ]]; then
    move_dir "$bundle/local" "$bundle/identity"
    set_env EFDI_CERT_DIR "/local" "/identity"
fi

# 2. the pod state directory: the repo's own `.test-pod-state` (the install default until 2026-11-12) becomes `state`. Only that exact
#    default is moved; a POD_STATE_DIR that points anywhere else is the operator's choice and stays.
state="$(env_get POD_STATE_DIR)"
if [[ "$state" == "$ROOT/.test-pod-state" ]]; then
    move_dir "$ROOT/.test-pod-state" "$ROOT/state"
    set_env POD_STATE_DIR "/.test-pod-state" "/state"
fi

# 3. the start CA's private key leaves the identity folder (the console mounts it). In a dry run step 1 has not moved `local` yet.
if [[ -n "$bundle" ]]; then
    new="$bundle/ca/efdi-ca-root-key.pem"
    for old in "$bundle/identity/efdi-ca-root-key.pem" "$bundle/local/efdi-ca-root-key.pem"; do
        [[ -f "$old" ]] || continue
        if [[ -e "$new" ]] && ! cmp -s "$old" "$new"; then
            say "CONFLICT  $old and $new differ: left alone, keep the right one in $bundle/ca"
            break
        fi
        changed=1
        say "move      $old -> $new"
        if (( EXECUTE )); then
            mkdir -p "$bundle/ca"
            chmod 700 "$bundle/ca"
            mv -f "$old" "$new"
            chmod 600 "$new"
        fi
        break
    done
fi

if (( changed )); then
    (( EXECUTE )) || say "dry run: nothing changed. Run with --execute."
else
    say "layout already current"
fi
