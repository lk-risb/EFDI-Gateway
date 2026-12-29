#!/usr/bin/env bash
# EFDI — self-issued mTLS certs for the Zenoh fabric.
#
# No external CA, no vendor bundle/portal: this script generates (once) an EFDI root CA at
# compose/certs/identity/efdi-ca-root.pem + compose/certs/ca/efdi-ca-root-key.pem (gitignored, keep this
# key safe — it signs every pod's leaf cert; the console mounts identity/, never ca/), then signs a leaf cert+key for the given
# namespace. Re-running for a new namespace reuses the existing root CA; it is only generated
# once.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"   # -P: the real folder, also when called through a symlink
BUNDLE_ROOT="${BUNDLE_DIR:-${SCRIPT_DIR}/compose/certs}"
CERT_DIR="${BUNDLE_ROOT}/identity"
NAMESPACE="${1:-}"
[ $# -eq 0 ] || shift

usage() {
  echo "usage: $0 <namespace> [address or DNS name of this machine ...]   e.g. $0 release/example-partner 192.0.2.7"
  exit 2
}
[ -n "$NAMESPACE" ] || usage
command -v openssl >/dev/null 2>&1 || { echo "openssl not found on PATH"; exit 2; }

mkdir -p "$CERT_DIR"
# zenoh-admin's own client identity lives here and it bind-mounts this
# directory :rw (see docker-compose.yml) so the Certificates page can write
# an uploaded/rotated identity itself (api/certs_bootstrap.py) — but the
# container always runs as the fixed non-root uid/gid 10001 (see its
# Dockerfile), while this directory is created here as the host operator.
# Without group-write for that gid, every such write fails with EACCES.
chgrp 10001 "$CERT_DIR" 2>/dev/null || true
chmod 775 "$CERT_DIR"

CA_CERT="${CERT_DIR}/efdi-ca-root.pem"
CA_KEY="${BUNDLE_ROOT}/ca/efdi-ca-root-key.pem"
mkdir -p "$(dirname "$CA_KEY")"
chmod 700 "$(dirname "$CA_KEY")"
# A key from before it had its own folder: move it, or a new CA would replace the one every certificate names.
_old_key="${CERT_DIR}/efdi-ca-root-key.pem"
if [ -f "$_old_key" ] && [ ! -e "$CA_KEY" ]; then mv "$_old_key" "$CA_KEY"; chmod 600 "$CA_KEY"; fi

if [ -f "$CA_CERT" ] && [ -f "$CA_KEY" ]; then
  echo "==> reusing existing EFDI root CA at ${CA_CERT}"
else
  echo "==> [1/2] generating EFDI root CA (once — reused for every pod namespace after this)"
  openssl ecparam -name prime256v1 -genkey -noout -out "$CA_KEY"
  openssl req -x509 -new -key "$CA_KEY" -sha256 -days 3650 \
    -subj "/O=EFDI/CN=efdi-root-ca" -out "$CA_CERT"
  chmod 600 "$CA_KEY"
fi

# Namespace can contain slashes (e.g. release/<partner>) — the bridges build the cert path as
# os.path.join(EFDI_CERT_DIR, PARTNER_NAMESPACE + "-cert.pem"), so a slash in the namespace means
# a real subdirectory, not a flattened filename. Keep that exact layout here.
LEAF_CERT="${CERT_DIR}/${NAMESPACE}-cert.pem"
LEAF_KEY="${CERT_DIR}/${NAMESPACE}-key.pem"
mkdir -p "$(dirname "$LEAF_CERT")"
CSR="$(mktemp)"

# The names a client may dial: with them it can leave the server name check on.
SAN="DNS:localhost,IP:127.0.0.1"
[ -n "${GEN_CERTS_OTHER_MACHINE:-}" ] || set -- "$(uname -n)" "$@"      # set: the certificate is for another machine (own-certificate.sh --for)
for name in "$@"; do
  if [[ "$name" =~ ^[0-9.]+$ || "$name" == *:* ]]; then SAN+=",IP:$name"; else SAN+=",DNS:$name"; fi
done

echo "==> [2/2] issuing leaf cert for namespace '${NAMESPACE}'"
openssl ecparam -name prime256v1 -genkey -noout -out "$LEAF_KEY"
openssl req -new -key "$LEAF_KEY" -subj "/O=EFDI/CN=${NAMESPACE}" -out "$CSR"
openssl x509 -req -in "$CSR" -CA "$CA_CERT" -CAkey "$CA_KEY" -CAcreateserial \
  -days 825 -sha256 -out "$LEAF_CERT" \
  -extfile <(printf 'subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\nsubjectAltName=%s\n' "$SAN")   # OpenSSL 4 no longer adds them; the strict chain checks need them
rm -f "$CSR"
chmod 600 "$LEAF_KEY"
# Group-readable by the fixed non-root GID the EFDI containers run as (compose/zenoh-admin/Dockerfile, compose/zenoh-router):
# they open this key themselves for their own mTLS identity, and must not need root or the key's owner for that.
chgrp 10001 "$LEAF_KEY" 2>/dev/null || true
chmod 640 "$LEAF_KEY"

echo "==> done:"
echo "    CA root:  ${CA_CERT}"
echo "    leaf cert: ${LEAF_CERT}"
echo "    leaf key:  ${LEAF_KEY}"
echo "    set PARTNER_NAMESPACE=${NAMESPACE} in compose/.env to match"
