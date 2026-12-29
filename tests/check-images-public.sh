#!/usr/bin/env bash
# check-images-public.sh — assert every image referenced in compose/docker-compose.yml is
# ANONYMOUSLY pullable. The host has no private-registry credentials, so a private
# image stops an install. Run it before a release.
#
# Uses the registry HTTP API (no docker daemon needed): for each image, fetch an anonymous
# pull token and HEAD the manifest. 200 = public, 401/403 = private.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE="${HERE}/compose/docker-compose.yml"
[ -f "$COMPOSE" ] || { echo "no compose file at $COMPOSE"; exit 2; }

# Extract the `image:` ref of every service that PULLS its image (POSIX char classes — \s is not portable to BSD sed on macOS).
# A service with `build:` makes its image on the host from this repository (zenoh-router, zenoh-admin), so nothing is pulled
# and its local tag (`${EFDI_ZENOH_ROUTER_TAG:-efdi-zenoh-router:1.10.2-pq-crl-acl-3}`) is skipped: it was reported as a private image before.
# Assumes the compose layout of this repo: services at two spaces, their keys at four.
mapfile -t IMAGES < <(awk '
  function flush() { if (img != "" && !bld) print img; img = ""; bld = 0 }
  /^services:/ { s = 1; next }
  s && /^[^[:space:]#]/ { flush(); s = 0 }
  s && /^  [A-Za-z0-9_.-]+:[[:space:]]*$/ { flush(); next }
  s && /^    build:/ { bld = 1 }
  s && /^    image:/ { sub(/^    image:[[:space:]]*/, ""); sub(/[[:space:]]+#.*/, ""); img = $0 }
  END { flush() }
' "$COMPOSE")

fail=0
for ref in "${IMAGES[@]}"; do
  # ref forms: registry/repo:tag@sha256:... | repo:tag | repo@sha256:...
  # Resolve registry + repo + reference (digest or tag).
  digest=""; case "$ref" in *@sha256:*) digest="sha256:${ref##*@sha256:}";; esac
  noref="${ref%@*}"                      # drop @digest
  case "$noref" in
    *.*/*|*:*/*) reg="${noref%%/*}"; repo="${noref#*/}";;   # has a registry host
    */*)         reg="docker.io"; repo="$noref";;
    *)           reg="docker.io"; repo="library/$noref";;
  esac
  tag="latest"; case "$repo" in *:*) tag="${repo##*:}"; repo="${repo%%:*}";; esac
  manref="${digest:-$tag}"

  # Normalize docker.io → registry-1.docker.io.
  host="$reg"; [ "$reg" = "docker.io" ] && host="registry-1.docker.io"

  # Anonymous token (ghcr + dockerhub both use token auth realms).
  case "$host" in
    ghcr.io)              token=$(curl -fsSL "https://ghcr.io/token?scope=repository:${repo}:pull" 2>/dev/null | sed -E 's/.*"token":"([^"]+)".*/\1/');;
    registry-1.docker.io) token=$(curl -fsSL "https://auth.docker.io/token?service=registry.docker.io&scope=repository:${repo}:pull" 2>/dev/null | sed -E 's/.*"token":"([^"]+)".*/\1/');;
    *)                    token="";;
  esac

  code=$(curl -fsS -o /dev/null -w '%{http_code}' \
    -H "Authorization: Bearer ${token}" \
    -H "Accept: application/vnd.oci.image.index.v1+json" \
    -H "Accept: application/vnd.docker.distribution.manifest.list.v2+json" \
    -H "Accept: application/vnd.docker.distribution.manifest.v2+json" \
    "https://${host}/v2/${repo}/manifests/${manref}" 2>/dev/null || true)

  if [ "$code" = "200" ]; then
    echo "PUBLIC  $ref"
  else
    echo "PRIVATE/UNREACHABLE ($code)  $ref"
    fail=1
  fi
done

if [ "$fail" -ne 0 ]; then
  echo
  echo "FAIL: at least one pod image is not anonymously pullable. A partner pod cannot pull it."
  echo "      Make the image public in its registry:"
  echo "      https://github.com/orgs/lk-risb/packages/container/<image>/settings (Danger Zone → Public)"
  exit 1
fi
echo
echo "OK: all pod images are anonymously pullable."
