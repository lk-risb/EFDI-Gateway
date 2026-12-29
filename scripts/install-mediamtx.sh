#!/usr/bin/env bash
# Install mediamtx (the video server) in the version pinned here. install.sh and update.sh run it; a machine that already has this version is left alone.
# The file comes from the project's GitHub release and is checked against the SHA-256 below before anything is replaced.
# To move to a new version: change VERSION and both checksums (checksums.sha256 of the release), then run the tests.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"   # -P: the real folder, also when called through a symlink
VERSION=v1.22.1    # at least v1.22.1: older ones carry DTLS holes (CVE-2026-135388, -135389, -135390, -135392)
case "$(uname -m)" in
    x86_64)  ARCH=amd64; SHA256=654fefeaefacec7af6b439ab918cddef24189111a50a6df23ee29aa0c0c31d13 ;;
    aarch64) ARCH=arm64; SHA256=8e87db9faa4f875a1edbae708cfc817ded30ea24a0a249a7f30ae46015d53bf7 ;;
    *) echo "unsupported architecture $(uname -m)" >&2; exit 1 ;;
esac
TARGET="$ROOT/compose/bridges/vendors/mediamtx/mediamtx"

if [ -x "$TARGET" ] && [ "$("$TARGET" --version 2>/dev/null | head -1)" = "$VERSION" ]; then
    echo "mediamtx $VERSION is already installed"
    exit 0
fi

NAME="mediamtx_${VERSION}_linux_${ARCH}.tar.gz"
WORK="$(mktemp -d)"
trap 'rm -r "$WORK"; rm -f "$TARGET.new"' EXIT
curl -fsSL --retry 3 --retry-delay 2 -o "$WORK/$NAME" "https://github.com/bluenviron/mediamtx/releases/download/${VERSION}/${NAME}"
echo "${SHA256}  ${WORK}/${NAME}" | sha256sum -c - >/dev/null || { echo "checksum mismatch, nothing installed" >&2; exit 1; }
tar -xzf "$WORK/$NAME" -C "$WORK" mediamtx
# A rename, not a copy: a running mediamtx keeps the old file until its next start.
install -m 755 "$WORK/mediamtx" "$TARGET.new"
mv -f "$TARGET.new" "$TARGET"
echo "mediamtx $VERSION installed; restart the mediamtx service to use it"
