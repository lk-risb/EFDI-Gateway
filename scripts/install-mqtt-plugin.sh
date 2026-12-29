#!/usr/bin/env bash
# Install the official zenoh-plugin-mqtt library next to the router (dormant until "Enable MQTT listener" is
# switched on in the console Router settings page).
#
# The router image (efdi-zenoh-router, Debian 13, glibc) needs the gnu build of the SAME version as zenohd. The zip is downloaded
# from the project's GitHub release and checked against the pinned SHA-256 below before anything is unpacked.
# Usage: scripts/install-mqtt-plugin.sh   (reads POD_STATE_DIR from compose/.env; restart the router afterwards)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"   # -P: the real folder, also when called through a symlink
VERSION=1.10.2    # keep equal to ZENOH_TAG in compose/zenoh-router/Dockerfile
case "$(uname -m)" in
    x86_64)  ARCH=x86_64;  SHA256=a153289af7763db24809bbdada049a42dd7f22ba6b3423533ecfd0ed30a8ab94 ;;
    aarch64) ARCH=aarch64; SHA256=e81b6465cb9fe91de67f061d18813873177246a1bd64cf1e26aa9b4144838d24 ;;
    *) echo "unsupported architecture $(uname -m)" >&2; exit 1 ;;
esac

# shellcheck source=scripts/_env.sh
. "$ROOT/scripts/_env.sh"
efdi_load_env "$ROOT/compose/.env"
: "${POD_STATE_DIR:?set POD_STATE_DIR in compose/.env}"

NAME="zenoh-plugin-mqtt-${VERSION}-${ARCH}-unknown-linux-gnu-standalone.zip"
WORK="$(mktemp -d)"
trap 'rm -r "$WORK"' EXIT
curl -fsSL --retry 3 --retry-delay 2 -o "$WORK/$NAME" "https://github.com/eclipse-zenoh/zenoh-plugin-mqtt/releases/download/${VERSION}/${NAME}"
echo "${SHA256}  ${WORK}/${NAME}" | sha256sum -c - >/dev/null || { echo "checksum mismatch, nothing installed" >&2; exit 1; }

mkdir -p "$POD_STATE_DIR/zenoh/plugins"
python3 -I -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extract("libzenoh_plugin_mqtt.so", sys.argv[2])' \
    "$WORK/$NAME" "$POD_STATE_DIR/zenoh/plugins"
echo "installed $POD_STATE_DIR/zenoh/plugins/libzenoh_plugin_mqtt.so (${VERSION}, ${ARCH}); restart the router to load it"
