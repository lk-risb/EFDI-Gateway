# shellcheck shell=bash
# Where a shared file lives in a sibling repo. Sourced by check-shared.sh and sync-shared.sh.
# shared_path <repo> <path here>: prints the sibling's path, or fails when that repo does not carry the file.
shared_path() {
    local repo="$1" f="$2"
    [[ "$repo" == "EFDI-Allies" ]] || { printf '%s\n' "$f"; return 0; }
    case "$f" in
        compose/bridges/*|compose/layers/*|compose/protocols/*) printf 'c2/%s\n' "${f#compose/}" ;;
        tests/*) printf 'c2/%s\n' "$f" ;;
        scripts/run_c2.py|scripts/tak-credentials.sh) printf 'c2/%s\n' "${f#scripts/}" ;;
        c2.env.example) printf 'c2/c2.env.example\n' ;;
        *) return 1 ;;
    esac
}
