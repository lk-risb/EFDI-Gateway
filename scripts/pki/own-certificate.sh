#!/usr/bin/env bash
# Certificates from a CA that is made on this gateway, for a gateway without another CA (docs/17-on-its-own.md).
#
#   own-certificate.sh [name] [address or DNS name ...]        this gateway's certificate, given to its console: the router then takes mTLS
#                                                              connections. Run it again, with the same names, to renew it (it lives 825 days)
#   own-certificate.sh --for <name> [address or DNS name ...]  the three files for another router. Nothing changes on this gateway
#
# The CA is made once, in <BUNDLE_DIR>/own-ca/. Its key signs every router that this gateway trusts: it is mounted in no container, and it stays here.
# The console account comes from EFDI_ADMIN_USER and EFDI_ADMIN_PASS, else the script asks.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
# shellcheck source=scripts/_env.sh
. "$ROOT/scripts/_env.sh"
efdi_load_env "$ROOT/compose/.env"

other=0
if [ "${1:-}" = "--for" ]; then other=1; shift; else set -- "${1:-${PARTNER_NAMESPACE:-}}" "${@:2}"; fi
name="${1:-}"
[[ "$name" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ ]] || { sed -n '4,8s/^# \{0,1\}//p' "$0" >&2; exit 2; }
shift
[ -n "${BUNDLE_DIR:-}" ] || { echo "own-certificate.sh: no BUNDLE_DIR in compose/.env: install the gateway first" >&2; exit 2; }

own="$BUNDLE_DIR/own-ca"
made="$own/identity"
mkdir -p "$own"
chmod 700 "$own"
if [ "$other" = 1 ]; then
    BUNDLE_DIR="$own" GEN_CERTS_OTHER_MACHINE=1 bash "$ROOT/scripts/gen-certs.sh" "$name" "$@" >/dev/null
    folder="$own/routers/$name"
    mkdir -p "$folder"
    chmod 700 "$own/routers" "$folder"
    mv "$made/$name-cert.pem" "$made/$name-key.pem" "$folder/"
    cp "$made/efdi-ca-root.pem" "$folder/"
    echo "Copy these three files to $name over a safe way, then delete the folder: $folder"
    exit 0
fi
BUNDLE_DIR="$own" bash "$ROOT/scripts/gen-certs.sh" "$name" "$@" >/dev/null
if [ -z "${EFDI_ADMIN_PASS:-}" ]; then
    read -rp "Console user [admin]: " EFDI_ADMIN_USER
    read -rsp "Password: " EFDI_ADMIN_PASS
    echo
fi
export EFDI_ADMIN_USER="${EFDI_ADMIN_USER:-admin}" EFDI_ADMIN_PASS
python3 "$ROOT/scripts/pki/request-gateway-cert.py" --files "$made" "$name" "${NAMESPACE_PREFIX:-EFDI}"
