#!/usr/bin/env bash
# install.sh — EFDI bridge stack installer
# Configures compose/.env, Python venv, and starts the Zenoh router.
# Run as the deployment user (not root) on a host that already has Docker.
#
# Unattended (Ansible, scripts): EFDI_INSTALL_UNATTENDED=1 stops every prompt reading the terminal; each answers from the environment
# variable named like the value it sets (see scripts/_ask.sh). The fixed questions have their own variables:
#   EFDI_INSTALL_ACTION=reinstall|reconfigure|cancel   (an existing installation was found)
#   EFDI_INSTALL_MODE=production|testing
#   EFDI_OVERLAY=netbird|tailscale|none                (the mesh VPN)
#   EFDI_INSTALL_CONNECT=yes|no                        (join NetBird now; the setup key comes from NETBIRD_SETUP_KEY)
#   EFDI_INSTALL_CERTIFICATE=own|later                 (own: from a CA made on this machine, for the addresses in EFDI_OWN_CERT_NAMES; EFDI_STEP_TOKEN: from a step-ca)
#   EFDI_INSTALL_YES=1                                 (accept the final "Proceed?")
# Secrets (NETBIRD_SETUP_KEY, ZENOH_ADMIN_FIRST_PASS) are never defaults: pass them at run time, do not store them in a file.
# The repository for the first clone is EFDI_REPO_URL (default: the public one on GitHub).

# Intended patterns: os-release is sourced from the host (SC1091), package lists are split on purpose (SC2086), and A && B || C is used as a short if (SC2015).
# shellcheck disable=SC1091,SC2086,SC2015

set -euo pipefail
case "${EFDI_INSTALL_CERTIFICATE:-later}" in own|later) ;; *) echo "EFDI_INSTALL_CERTIFICATE: own or later" >&2; exit 2 ;; esac

# $USER isn't always exported (minimal containers, some non-login shells) —
# with `set -u` that turns every usage below into a hard crash.
USER="${USER:-$(whoami)}"

REPO_URL="${EFDI_REPO_URL:-https://github.com/lk-risb/EFDI-Gateway.git}"
INSTALL_DIR="${INSTALL_DIR:-/gateway}"   # named after the role (/gateway, /edge, /router)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." 2>/dev/null && pwd -P || echo "$PWD")"
ENV_FILE="$SCRIPT_DIR/compose/.env"
COMPOSE_FILE="$SCRIPT_DIR/compose/docker-compose.yml"
VENV="$SCRIPT_DIR/compose/venv"

# ── OS package manager detection (Ubuntu/Debian apt, RHEL/Rocky/Alma dnf — the
# two families docs/03-bootstrap-and-install.md documents) — used throughout this script so a
# bare host with none of git/Python/Docker/openssl/gettext pre-installed can
# still complete `./install.sh` unattended, not just error out with a pointer
# to the manual doc. ─────────────────────────────────────────────────────────
PKG_MGR=""
if command -v apt-get >/dev/null 2>&1; then PKG_MGR="apt"
elif command -v dnf >/dev/null 2>&1; then PKG_MGR="dnf"
fi

# Docker publishes separate apt repos per distro (different signing metadata,
# different codename lists) — "apt" alone doesn't distinguish Debian from
# Ubuntu, so read the real distro ID for the one step that needs it.
DISTRO_ID=""
[ -f /etc/os-release ] && DISTRO_ID="$(. /etc/os-release && echo "$ID")"

# pkg_install <apt-package-list> <dnf-package-list> — either list may be empty
# when a package only exists under one distro family.
pkg_install() {
    local apt_pkgs="$1" dnf_pkgs="$2"
    case "$PKG_MGR" in
        apt) [ -n "$apt_pkgs" ] && sudo apt-get update -qq && sudo apt-get install -y -qq $apt_pkgs ;;
        dnf) [ -n "$dnf_pkgs" ] && sudo dnf install -y -q $dnf_pkgs ;;
        *) return 1 ;;
    esac
}

# Match TAK's curl-pipe bootstrap behavior: install into a normal git checkout,
# then re-exec the checked-in installer.
if [ ! -f "$COMPOSE_FILE" ]; then
    echo "Bootstrapping — cloning repo to $INSTALL_DIR ..."
    if ! command -v git >/dev/null 2>&1; then
        pkg_install git git
    fi
    command -v git >/dev/null 2>&1 || {
        echo "git is required to install EFDI and could not be auto-installed (no apt or dnf found)." >&2
        exit 1
    }
    # a top-level folder needs root once; it then belongs to the installing (service) user
    [ -d "$INSTALL_DIR" ] || sudo install -d -o "$USER" -g "$(id -gn)" -m 755 "$INSTALL_DIR"
    if [ -d "$INSTALL_DIR/.git" ]; then
        git -C "$INSTALL_DIR" pull --ff-only
    else
        git clone "$REPO_URL" "$INSTALL_DIR"
    fi
    git -C "$INSTALL_DIR" submodule update --init
    [ "${EFDI_INSTALL_UNATTENDED:-0}" != 1 ] || exec bash "$INSTALL_DIR/scripts/install.sh" </dev/null
    exec bash "$INSTALL_DIR/scripts/install.sh" </dev/tty
fi

# Safe here (never earlier): bash is now reading this script from a real file,
# not from the pipe `curl | bash` hands it — the branch above already re-execs
# with `</dev/tty` for that case. Reassigning stdin before this point would
# yank the script's own source out from under bash mid-read, breaking curl's
# write with an EPIPE (`curl: (23) Failure writing output to destination`).
[ -t 0 ] || exec < /dev/tty 2>/dev/null || true

# ── Colours ───────────────────────────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
# NATO flag blue #004990: exact on a truecolor terminal, the nearest 256-colour entry (24) on an xterm-256color one, standard blue on a plain console (the Proxmox/Linux console has no 24-bit colour and would show cyan)
case "${COLORTERM:-}" in *truecolor*|*24bit*) _NB='\033[38;2;0;73;144m' ;; *) if [ "$(tput colors 2>/dev/null || echo 8)" -ge 256 ] 2>/dev/null; then _NB='\033[38;5;24m'; else _NB='\033[0;34m'; fi ;; esac
NATO_BLUE="$_NB"; BOLD='\033[1m'; NC='\033[0m'
ok()      { echo -e "${GREEN}[✓]${NC} $*"; }
info()    { echo -e "${NATO_BLUE}[*]${NC} $*"; }
warn()    { echo -e "${YELLOW}[!]${NC} $*"; }
err()     { echo -e "${RED}[✗]${NC} $*"; exit 1; }
# Numbered, framed step banners (
# "====\n[N/TOTAL] Title...\n====" style) instead of a bare underlined
# heading — TOTAL_STEPS must match the number of section()/section_done()
# pairs actually reachable in a single run (see the calls below).
TOTAL_STEPS=13
STEP=0
SECTION_TITLE=""
_SECTION_RULE="$(printf '=%.0s' $(seq 1 70))"
section() {
    STEP=$((STEP + 1))
    SECTION_TITLE="$*"
    echo -e "\n${NATO_BLUE}${_SECTION_RULE}${NC}"
    echo -e "${NATO_BLUE}[$STEP/$TOTAL_STEPS] ${SECTION_TITLE}...${NC}"
    echo -e "${NATO_BLUE}${_SECTION_RULE}${NC}\n"
}
section_done() { ok "[$STEP/$TOTAL_STEPS] ${SECTION_TITLE} COMPLETED."; }

# A failed `docker compose up` only reports orchestration events
# ("dependency ... is unhealthy"), never the failing container's own
# stderr/stdout. Call this right before err() so the real reason (bad
# config, missing cert, port conflict) is visible in the same run instead
# of needing a manual `docker compose logs` round trip.
dump_service_logs() {
    echo -e "\n${NATO_BLUE}[*]${NC} Service logs (diagnosing the failure above):\n"
    docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" ps -a 2>&1 || true
    echo ""
    docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" logs --no-log-prefix --tail=80 2>&1 || true
}

# shellcheck source=scripts/_ask.sh
. "$SCRIPT_DIR/scripts/_ask.sh"
# shellcheck source=scripts/_netbird.sh
. "$SCRIPT_DIR/scripts/_netbird.sh"
# shellcheck source=scripts/_deps.sh
. "$SCRIPT_DIR/scripts/_deps.sh"
# shellcheck source=scripts/_release.sh
. "$SCRIPT_DIR/scripts/_release.sh"
# transformer/ is empty after a plain `git clone`
[ -f "$SCRIPT_DIR/transformer/main.py" ] || (cd "$SCRIPT_DIR" && release_modules) || err "transformer/ is missing: git submodule update --init"

_or() { printf '%s' "${1:-$2}"; }   # the first value unless it is empty

# ── OS facts first, in the RutOS login-banner layout ─────────────────────
# shellcheck source=scripts/_banner.sh
[[ -f "$SCRIPT_DIR/scripts/_banner.sh" ]] && { . "$SCRIPT_DIR/scripts/_banner.sh"; os_banner; }

# ── Banner ──────────────
echo -e "${NATO_BLUE}"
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
echo "  Sensor bridges: ASTERIX · SitaWare · dronuradaras"
echo ""

# Old directory names move first: the console mounts certs/identity, and nothing below may make that beside an old certs/local.
"$SCRIPT_DIR/scripts/migrate-layout.sh" --execute

# ── Existing installation ────────────────────────────────────────────────────
if [ -f "$ENV_FILE" ]; then
    _EXISTING_POD_STATE_DIR="$(env_value POD_STATE_DIR)"
    if [ -n "$_EXISTING_POD_STATE_DIR" ] && [ ! -f "${_EXISTING_POD_STATE_DIR}/zenoh/config.json5" ]; then
        # Reinstall only removes containers/images — it never writes this
        # file, so offering it here is a guaranteed dead end (a prior
        # install attempt never got this far, e.g. was interrupted).
        # Skip straight to the flow that actually generates it instead of
        # asking a question whose "wrong" answer (Reinstall, also the
        # blank-Enter default) leads nowhere.
        warn "compose/.env exists but this deployment was never fully installed"
        warn "(no ${_EXISTING_POD_STATE_DIR}/zenoh/config.json5) — reconfiguring instead of offering Reinstall."
    else
        # Not a numbered step (section()) — this is a pre-flow branch point,
        # not part of the linear 1..TOTAL_STEPS sequence below.
        echo -e "\n${NATO_BLUE}── Existing installation ──────────────────────────────────${NC}"
        echo "  [R] Reinstall (remove local images/containers, keep certs and data)"
        echo "  [C] Full reconfigure"
        echo "  [Q] Cancel"
        _EXISTING_ACTION="${EFDI_INSTALL_ACTION:-}"          # reinstall | reconfigure | cancel
        [ -n "$_EXISTING_ACTION" ] || read -rp "  Action [R/c/q]: " _EXISTING_ACTION
        # Whole words and single letters: "reconfigure" used to match [Rr]* (reinstall) and "cancel" matched [Cc]* (reconfigure).
        case "${_EXISTING_ACTION:-R}" in
            reinstall|[Rr]) exec bash "$SCRIPT_DIR/scripts/reinstall.sh" ;;
            reconfigure|[Cc]) ;;
            *) echo "Aborted."; exit 0 ;;
        esac
    fi
fi

# ── Install mode ──────────────────────────────────────────────────────────────
section "Install mode"
echo "  Production  — mTLS, with a certificate of your CA or of one made on this machine"
echo "  Testing     — generates self-signed certs, local Zenoh only (no fabric)"
echo ""
while true; do
    _MODE="${EFDI_INSTALL_MODE:-}"                           # production | testing
    [ -n "$_MODE" ] || read -rp "$(echo -e "  ${BOLD}Mode${NC} [P]roduction / [T]esting: ")" _MODE
    case "${_MODE:-}" in
        [Pp]*) INSTALL_MODE="production"; break ;;
        [Tt]*) INSTALL_MODE="testing";    break ;;
        *)     echo "    Enter P or T"; [ -z "${EFDI_INSTALL_MODE:-}" ] || exit 2 ;;
    esac
done
echo ""
if [ "$INSTALL_MODE" = "testing" ]; then
    echo -e "  ${YELLOW}Testing mode${NC}: self-signed certs will be generated, Zenoh runs over plain TCP."
    echo "  Bridges connect locally — no EFDI fabric, no certs required."
else
    echo -e "  ${GREEN}Production mode${NC}: other routers connect over mTLS, once this gateway has its certificate."
fi
section_done

# ── OS update ─────────────────────────────────────────────────────────────────
section "OS update"
case "$PKG_MGR" in
    apt) sudo apt-get update -qq && sudo apt-get upgrade -y -qq ;;
    dnf) sudo dnf upgrade -y -q ;;
    *) warn "No supported package manager (apt/dnf) found — skipping OS update." ;;
esac

REBOOT_NEEDED=0
[ -f /var/run/reboot-required ] && REBOOT_NEEDED=1
if [ "$PKG_MGR" = "dnf" ] && command -v needs-restarting &>/dev/null; then
    sudo needs-restarting -r &>/dev/null || REBOOT_NEEDED=1
fi
if (( REBOOT_NEEDED )); then
    ok "System updated."
    warn "A reboot is required (kernel or core library update) — reboot, then re-run ./install.sh to continue."
    ! _unattended || exit 3        # not installed yet
    exit 0
fi
ok "System up to date."
section_done

# ── Prerequisites ─────────────────────────────────────────────────────────────
section "Prerequisites"

# Sets PYTHON/PY_VER if a 3.10+ interpreter is found; returns 1 otherwise.
detect_python() {
    for py in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
        if command -v "$py" &>/dev/null; then
            PY_VER=$("$py" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null) || continue
            PY_MAJ=${PY_VER%%.*}; PY_MIN=${PY_VER#*.}
            if (( PY_MAJ > 3 || (PY_MAJ == 3 && PY_MIN >= 10) )); then
                PYTHON="$py"; return 0
            fi
        fi
    done
    return 1
}

if ! detect_python; then
    info "Python 3.10+ not found — installing…"
    # RHEL 9/Rocky/Alma ship Python 3.9 (too old); install 3.11 from AppStream
    # alongside it rather than replacing the system python3 (matches
    # docs/03-bootstrap-and-install.md's manual steps for this distro family).
    pkg_install "python3 python3-venv python3-pip" "python3.11 python3.11-pip" \
        || err "Python 3.10+ required and no supported package manager (apt/dnf) found — install it manually per docs/03-bootstrap-and-install.md and re-run."
    detect_python || err "Python 3.10+ still not found after installing — install it manually per docs/03-bootstrap-and-install.md and re-run."
fi
ok "Python ${PY_VER} ($PYTHON)"

# Debian/Ubuntu split venv+pip support out of the base python3 package —
# Debian 13 ships python3.13 by itself, so the branch above (which only
# installs python3-venv/python3-pip when Python is entirely missing) never
# runs on a host that already has Python. `python3 -m venv` then silently
# creates a venv missing pip (no error), which only surfaces later as
# "venv/bin/pip: No such file or directory". Ensure both unconditionally —
# idempotent, a no-op if already present.
if ! "$PYTHON" -m ensurepip --version &>/dev/null; then
    info "Installing venv/pip support for ${PYTHON}…"
    pkg_install "python3-venv python3-pip" "python3-pip" \
        || warn "Could not install python3-venv/python3-pip automatically — venv creation below may fail."
fi

DOCKER_JUST_INSTALLED=0
if ! command -v docker &>/dev/null; then
    info "Docker not found — installing from the official Docker repository (not distro-bundled docker.io)…"
    case "$PKG_MGR" in
        apt)
            # Docker publishes a separate apt repo per distro (Ubuntu vs
            # Debian) — default to the Debian repo, since Debian is this
            # project's primary target; only Ubuntu itself gets its own repo.
            _docker_apt_distro="debian"
            [ "$DISTRO_ID" = "ubuntu" ] && _docker_apt_distro="ubuntu"
            sudo install -m 0755 -d /etc/apt/keyrings
            # Docker's release key, the same one for Debian and Ubuntu (9DC8 5822 9FC7 DD38 854A  E2D8 8D81 803C 0EBF CD88).
            _key="$(mktemp)"
            curl -fsSL --retry 3 --retry-delay 2 "https://download.docker.com/linux/${_docker_apt_distro}/gpg" -o "$_key"
            echo "1500c1f56fa9e26b9b8f42452a553675796ade0807cdce11975eb98170b3a570  $_key" | sha256sum -c --status \
                || err "The Docker package key is not the one this script knows: nothing was installed. Check it at docker.com."
            sudo install -m 0644 "$_key" /etc/apt/keyrings/docker.asc
            rm -f -- "$_key"
            echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${_docker_apt_distro} $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
                | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
            sudo apt-get update -qq
            sudo apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
            ;;
        dnf)
            sudo dnf -y -q install dnf-plugins-core
            sudo dnf config-manager --add-repo https://download.docker.com/linux/rhel/docker-ce.repo
            sudo dnf install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
            sudo systemctl enable --now docker
            ;;
        *) err "Docker not found and no supported package manager (apt/dnf) found — install it manually per docs/03-bootstrap-and-install.md and re-run." ;;
    esac
    command -v docker &>/dev/null || err "Docker installation failed — install it manually per docs/03-bootstrap-and-install.md and re-run."
    sudo groupadd docker 2>/dev/null || true
    sudo usermod -aG docker "$USER"
    DOCKER_JUST_INSTALLED=1
fi
ok "Docker $(docker --version | awk '{print $3}' | tr -d ,)"

COMPOSE_VER=$(docker compose version --short 2>/dev/null || echo "")
if [ -z "$COMPOSE_VER" ]; then
    info "Docker Compose v2 plugin not found — installing…"
    pkg_install "docker-compose-plugin" "docker-compose-plugin" \
        || err "Docker Compose v2 plugin not found and no supported package manager (apt/dnf) found — install it manually and re-run."
    COMPOSE_VER=$(docker compose version --short 2>/dev/null || echo "")
fi
[ -n "$COMPOSE_VER" ] || err "Docker Compose v2 plugin still not found after install attempt."
ok "Docker Compose $COMPOSE_VER"

if [ "$INSTALL_MODE" = "production" ] && ! command -v envsubst &>/dev/null; then
    info "envsubst not found — installing (gettext)…"
    pkg_install "gettext-base" "gettext" \
        || warn "Could not auto-install envsubst (no apt/dnf found) — install gettext manually before generating Zenoh config."
fi

# Some Python dependencies (mgrs) have no wheel for this Python and are built from source: they need a C compiler and the Python headers.
if ! command -v gcc &>/dev/null && ! command -v cc &>/dev/null; then
    info "No C compiler found (needed to build the mgrs Python package) — installing…"
    pkg_install "build-essential python3-dev" "gcc python3-devel" \
        || err "A C compiler and the Python headers are required (build-essential and python3-dev, or gcc and python3-devel) and could not be auto-installed — install them and re-run."
fi

if [ "$INSTALL_MODE" = "testing" ] && ! command -v openssl &>/dev/null; then
    info "openssl not found — installing…"
    pkg_install "openssl" "openssl" \
        || err "openssl is required to generate test certificates and could not be auto-installed — install it manually and re-run."
fi
if [ "$INSTALL_MODE" = "testing" ]; then
    ok "openssl $(openssl version | awk '{print $2}')"
fi
# The OS has its own track from here on: unattended SECURITY upgrades, no automatic reboot (scripts/_os.sh). EFDI_OS_AUTO_SECURITY=0 leaves the host alone.
if [ "${EFDI_OS_AUTO_SECURITY:-1}" = 1 ] && [ "$PKG_MGR" = apt ]; then
    # shellcheck source=scripts/_os.sh
    . "$SCRIPT_DIR/scripts/_os.sh"
    os_auto_security || warn "Unattended security upgrades were not enabled; patch the OS yourself (update.sh --os)."
fi

# The user was just added to the docker group — that membership only applies
# to new login sessions, not this one, so any docker command below would fail
# with a permission error. Rather than fight that with newgrp/sg tricks in a
# non-interactive script, stop here and ask for a fresh session, same as the
# manual steps in docs/03-bootstrap-and-install.md.
if (( DOCKER_JUST_INSTALLED )); then
    echo ""
    ok "Docker installed — added $USER to the docker group."
    warn "Log out and back in (or reboot), then re-run ./install.sh to continue."
    ! _unattended || exit 3
    exit 0
fi
section_done

# ── Networking (NetBird mesh) ──────────────────────────────────────────────────
# Production mode only — testing mode is explicitly local-only, no fabric.
if [ "$INSTALL_MODE" = "production" ]; then
    section "Networking"
    # The mesh VPN this pod uses; the WebUI only shows the chosen one's settings (EFDI_OVERLAY in compose/.env).
    EFDI_OVERLAY="${EFDI_OVERLAY:-$(env_value EFDI_OVERLAY)}"
    ! _unattended || EFDI_OVERLAY="${EFDI_OVERLAY:-netbird}"
    while [ -z "${EFDI_OVERLAY:-}" ]; do
        read -rp "$(echo -e "  ${BOLD}Mesh VPN${NC} [N]etBird / [T]ailscale / [O]ther or none: ")" _OV
        case "${_OV:-N}" in
            [Nn]*) EFDI_OVERLAY=netbird ;;
            [Tt]*) EFDI_OVERLAY=tailscale ;;
            [Oo]*) EFDI_OVERLAY=none ;;
            *) echo "    Enter N, T or O" ;;
        esac
    done
    export EFDI_OVERLAY
    _NB_IP=$(ip addr show wt0 2>/dev/null | awk '/inet / {print $2}' | cut -d/ -f1 | head -1) || true

    if [ "$EFDI_OVERLAY" != "netbird" ]; then
        info "Mesh VPN: ${EFDI_OVERLAY} — NetBird is not installed or asked about. Connect the host to it yourself (for Tailscale: tailscale up)."
    elif [ -n "$_NB_IP" ]; then
        ok "NetBird connected ($_NB_IP)"
    else
        echo "  EFDI pods reach the fabric and each other over NetBird — the only"
        echo "  mesh VPN this project uses. NetBird is not connected on this host yet."
        echo ""
        while true; do
            _VPN_ACTION="${EFDI_INSTALL_CONNECT:-}"          # yes | no
            [ -n "$_VPN_ACTION" ] || read -rp "$(echo -e "  ${BOLD}Connect now?${NC} [Y]es / [N]o (manual/offline): ")" _VPN_ACTION
            case "${_VPN_ACTION:-Y}" in
                [Yy]*)
                    ask NETBIRD_PEER_NAME "NetBird peer name (how this machine is called on the mesh)" "$(hostname -s)"
                    ask_key NETBIRD_SETUP_KEY "NetBird setup key (NetBird dashboard → Setup Keys)"
                    ask_key NETBIRD_MGMT_URL "Self-hosted management URL (leave blank for NetBird Cloud)"
                    info "Installing NetBird and joining the mesh…"
                    nb_join "$NETBIRD_PEER_NAME" || err "NetBird step failed (see above); fix it and re-run."
                    ok "NetBird connected ($(nb_ip))"
                    break
                    ;;
                [Nn]*)
                    warn "Skipping — this pod will only reach a local Zenoh router until connected manually."
                    break
                    ;;
                *) echo "    Enter Y or N" ;;
            esac
        done
    fi
    section_done
fi

# ── EFDI certs / namespace ──────────────────────────────────────────────────────
# The pod always boots in plaintext/no-mTLS mode first (see the config.json5
# block below) so the Zenoh Admin WebUI comes up immediately with zero prior
# cert material. Real mTLS certs, PARTNER_NAMESPACE, and NAMESPACE_PREFIX are
# then set from the WebUI's Certificates page (uploads CA root/cert/key, which
# triggers a switch to mTLS and a router restart) — not typed at install time.
# A throwaway self-signed identity is generated below purely so the pod has
# *something* valid to boot with; it gets replaced entirely on first upload.
if [ "$INSTALL_MODE" = "production" ]; then
    section "Pod state directory"
    echo "  Zenoh router config and TLS material live here."
    echo "  Must be on the LUKS-encrypted volume in production."
    echo ""
    ask POD_STATE_DIR "POD_STATE_DIR" "$(_or "$(env_value POD_STATE_DIR)" "$HOME/efdi-pod")"
    _bundle_default="${POD_STATE_DIR}/certs"
    section_done
else
    # Testing mode — generate everything automatically
    section "Test namespace and directories"
    POD_STATE_DIR="$(_or "$(env_value POD_STATE_DIR)" "$SCRIPT_DIR/state")"
    _bundle_default="$SCRIPT_DIR/compose/test-certs"
    section_done
fi
# On a gateway that is already set up these belong to its Config and Certificates pages: the value in compose/.env stays. A first install takes
# them from the environment (Ansible), else a placeholder that the WebUI replaces.
PARTNER_NAMESPACE="$(_or "$(env_value PARTNER_NAMESPACE)" "${PARTNER_NAMESPACE:-$(gen_uuid)}")"
NAMESPACE_PREFIX="$(_or "$(env_value NAMESPACE_PREFIX)" "${NAMESPACE_PREFIX:-EFDI}")"
BUNDLE_DIR="$(_or "$(env_value BUNDLE_DIR)" "$_bundle_default")"
ZENOH_LOCAL_ENDPOINT="$(_or "$(env_value ZENOH_LOCAL_ENDPOINT)" "tcp/127.0.0.1:7448")"
info "Namespace: ${NAMESPACE_PREFIX}/${PARTNER_NAMESPACE} (change it on the WebUI's Router settings page)"
info "Certificates: ${BUNDLE_DIR}/identity"

# ── Sensor bridges ─────────────────────────────────────────────────────────────
# Which sensors/C2 systems to wire up (ASTERIX radar, SitaWare, TAK Server —
# hostnames, ports, credentials) is deployment-specific detail most people
# installing for the first time don't have on hand yet, and re-typing every
# field at every re-run doesn't scale. Configure these after first boot from
# the Zenoh Admin GUI's Integration Settings page instead — same UI-first
# convention the rest of post-setup config already follows.
section "Sensor and C2 integrations"
info "Configure ASTERIX radar, SitaWare, and TAK Server connections after"
info "first boot from the Zenoh Admin GUI (Integration Settings)."
section_done

# ── Admin credentials and generated secrets ──────────────────────────────────
section "Zenoh WebUI administrator"
ZENOH_ADMIN_FIRST_USER="$(env_value ZENOH_ADMIN_FIRST_USER)"
ZENOH_ADMIN_FIRST_USER="${ZENOH_ADMIN_FIRST_USER:-admin}"
# Always ask, testing mode included — an auto-generated password here used to
# get silently scrubbed from .env the moment the first login created the
# account (scrub_admin_secret.sh), with no other record of it anywhere. A
# password you chose yourself is one you can still type after that happens.
ask ZENOH_ADMIN_FIRST_USER "Admin username" "$ZENOH_ADMIN_FIRST_USER"
while true; do
    ask_secret ZENOH_ADMIN_FIRST_PASS "Admin password (minimum 12 characters)"
    [ "${#ZENOH_ADMIN_FIRST_PASS}" -ge 12 ] && break
    warn "Minimum 12 characters required."
    ! _unattended || exit 2
done
ZENOH_ADMIN_DB_USER="$(env_value ZENOH_ADMIN_DB_USER)"
ZENOH_ADMIN_DB_USER="${ZENOH_ADMIN_DB_USER:-zenoh_admin}"
ZENOH_ADMIN_DB_PASSWORD="$(env_value ZENOH_ADMIN_DB_PASSWORD)"
ZENOH_ADMIN_DB_PASSWORD="${ZENOH_ADMIN_DB_PASSWORD:-$(openssl rand -hex 24)}"
ZENOH_ADMIN_DB_PORT="$(_or "$(env_value ZENOH_ADMIN_DB_PORT)" 5433)"
EFDI_DB_DATA_DIR="$(env_value EFDI_DB_DATA_DIR)"
EFDI_DB_DATA_DIR="${EFDI_DB_DATA_DIR:-${POD_STATE_DIR}/zenoh-admin/postgres}"
mkdir -p "$EFDI_DB_DATA_DIR"
# The Postgres datadir must never sit on a FUSE-backed shared filesystem
# (e.g. JuiceFS on POD_STATE_DIR): writeback caching there breaks the fsync
# durability every database relies on, and if that FUSE mount's own metadata
# lives in a database, booting this one first becomes circular. Local disk
# only — fail loudly rather than let this go unnoticed.
_db_data_fstype="$(stat -f -c %T "$EFDI_DB_DATA_DIR" 2>/dev/null || echo unknown)"
case "$_db_data_fstype" in
    fuseblk|fuse*|juicefs)
        err "EFDI_DB_DATA_DIR ($EFDI_DB_DATA_DIR) is on a FUSE filesystem ($_db_data_fstype). The database must live on local disk — set EFDI_DB_DATA_DIR to a local path outside POD_STATE_DIR."
        ;;
esac
ZENOH_ADMIN_SECRET_KEY="$(env_value ZENOH_ADMIN_SECRET_KEY)"
ZENOH_ADMIN_SECRET_KEY="${ZENOH_ADMIN_SECRET_KEY:-$(openssl rand -hex 32)}"
EFDI_CONTROL_TOKEN="$(env_value EFDI_CONTROL_TOKEN)"
EFDI_CONTROL_TOKEN="${EFDI_CONTROL_TOKEN:-$(openssl rand -hex 32)}"
MEDIAMTX_API_PASS="$(env_value MEDIAMTX_API_PASS)"
MEDIAMTX_API_PASS="${MEDIAMTX_API_PASS:-$(openssl rand -hex 24)}"
MEDIAMTX_PUBLISH_PASS="$(env_value MEDIAMTX_PUBLISH_PASS)"
MEDIAMTX_PUBLISH_PASS="${MEDIAMTX_PUBLISH_PASS:-$(openssl rand -hex 16)}"
section_done

# ── Summary ────────────────────────────────────────────────────────────────────
echo ""
echo -e "${BOLD}── Summary ──────────────────────────────────────────────────────────${NC}"
echo "  Mode              : $INSTALL_MODE"
echo "  PARTNER_NAMESPACE : $PARTNER_NAMESPACE"
echo "  BUNDLE_DIR        : $BUNDLE_DIR"
echo "  POD_STATE_DIR     : $POD_STATE_DIR"
echo "  ZENOH_ENDPOINT    : $ZENOH_LOCAL_ENDPOINT"
[ -n "${CAT48_PORT:-}"    ] && echo "  CAT48_PORT        : $CAT48_PORT"
[ -n "${SITAWARE_URL:-}"  ] && echo "  SITAWARE_URL      : $SITAWARE_URL"
[ -n "${TAK_HOST:-}"      ] && echo "  TAK_HOST:PORT     : $TAK_HOST:${TAK_PORT:-8089}"
echo ""
if [ "${EFDI_INSTALL_YES:-0}" = 1 ]; then _CONFIRM=Y; else read -rp "$(echo -e "  ${BOLD}Proceed?${NC} [Y/n]: ")" _CONFIRM; fi
[[ "${_CONFIRM:-Y}" =~ ^[Yy] ]] || { echo "Aborted."; exit 0; }

# ── Generate a throwaway self-signed identity ──────────────────────────────────
# Needed on every install (not just testing) so the pod has *some* valid cert
# material to boot with under the bootstrap config below, and so zenoh-admin's
# own BUNDLE_DIR/identity/* bind mounts (docker-compose.yml) resolve to real files
# instead of Docker silently substituting empty directories. Production
# installs replace this entirely via the WebUI's Certificates page.
section "Generating self-signed bootstrap certificates"
mkdir -p "$BUNDLE_DIR/identity"
# zenoh-admin bind-mounts this directory :rw (docker-compose.yml) so the
# Certificates page can write an uploaded/rotated identity itself
# (api/certs_bootstrap.py) — but the container always runs as the fixed
# non-root uid/gid 10001 (see compose/zenoh-admin/Dockerfile), while this
# directory is owned by the installing host user. Without group-write for
# that gid, every such write fails with EACCES ("Operation failed" in the UI,
# no detail, since Caddy has nothing useful to relay). Best-effort: a
# non-root installer may not be able to chgrp to an arbitrary gid.
chgrp 10001 "$BUNDLE_DIR/identity" 2>/dev/null || true
chmod 775 "$BUNDLE_DIR/identity" 2>/dev/null || true

# Same non-root-uid bind-mount issue as above, for the TAK Server client
# credential upload (api/tak_package.py, docker-compose.yml's
# integrations/tak:rw mount) — without this, uploading a CA root/cert/key
# from the Integration Settings page fails with an unhandled PermissionError
# (bare HTTP 500, no detail).
mkdir -p "$POD_STATE_DIR/integrations/tak"
chgrp 10001 "$POD_STATE_DIR/integrations/tak" 2>/dev/null || true
chmod 775 "$POD_STATE_DIR/integrations/tak" 2>/dev/null || true

# Same for the radar visibility file the Router settings page writes (api/radar_sites.py, protocols/vendors/random/radar_privacy.py).
mkdir -p "$POD_STATE_DIR/integrations/radar"
chgrp 10001 "$POD_STATE_DIR/integrations/radar" 2>/dev/null || true
chmod 775 "$POD_STATE_DIR/integrations/radar" 2>/dev/null || true
mkdir -p "$POD_STATE_DIR/integrations/release"
chgrp 10001 "$POD_STATE_DIR/integrations/release" 2>/dev/null || true
chmod 775 "$POD_STATE_DIR/integrations/release" 2>/dev/null || true

# The CA key signs identities: it stays in a folder no container mounts.
CA_KEY="$BUNDLE_DIR/ca/efdi-ca-root-key.pem"
CA_CERT="$BUNDLE_DIR/identity/efdi-ca-root.pem"
NODE_KEY="$BUNDLE_DIR/identity/${PARTNER_NAMESPACE}-key.pem"
NODE_CSR="$BUNDLE_DIR/.node.csr"
NODE_CERT="$BUNDLE_DIR/identity/${PARTNER_NAMESPACE}-cert.pem"

if [ -s "$CA_CERT" ] && [ -s "$NODE_CERT" ] && [ -s "$NODE_KEY" ]; then
    ok "This gateway has its certificates already ($BUNDLE_DIR/identity): nothing generated"
else
if [ -n "$(ls -A "$BUNDLE_DIR/identity")" ]; then
    _aside="$BUNDLE_DIR/identity.before-$(date -u +%Y%m%dT%H%M%SZ)"
    cp -a "$BUNDLE_DIR/identity" "$_aside"
    warn "The certificates found were not complete: a copy of them is in $_aside"
fi
info "Generating CA key and self-signed certificate…"
mkdir -p "$(dirname "$CA_KEY")"
chmod 700 "$(dirname "$CA_KEY")"
[ ! -s "$CA_KEY" ] || mv "$CA_KEY" "$CA_KEY.before-$(date -u +%Y%m%dT%H%M%SZ)"
openssl genrsa -out "$CA_KEY" 2048 2>/dev/null
openssl req -new -x509 -key "$CA_KEY" -out "$CA_CERT" -days 3650 -nodes \
    -subj "/CN=efdi-bootstrap-ca/O=EFDI-Bootstrap" 2>/dev/null
chmod 600 "$CA_KEY"
ok "CA certificate: $CA_CERT"

info "Generating node key and certificate…"
openssl genrsa -out "$NODE_KEY" 2048 2>/dev/null
openssl req -new -key "$NODE_KEY" -out "$NODE_CSR" -nodes \
    -subj "/CN=${PARTNER_NAMESPACE}/O=EFDI-Bootstrap" 2>/dev/null
openssl x509 -req -in "$NODE_CSR" -CA "$CA_CERT" -CAkey "$CA_KEY" \
    -CAcreateserial -out "$NODE_CERT" -days 3650 2>/dev/null
rm -f "$NODE_CSR" "$BUNDLE_DIR/identity/efdi-ca-root.srl"
chmod 600 "$NODE_KEY"
ok "Node certificate: $NODE_CERT"
fi

if [ "$INSTALL_MODE" = "production" ]; then
    warn "Bootstrap certificates are a throwaway self-signed identity — upload real"
    warn "certs from the WebUI's Certificates page before trusting this pod."
else
    warn "Test certificates are NOT suitable for production — valid 10 years, self-signed."
fi
section_done

# ── Pod state dirs + Zenoh config (bootstrap — TCP, no mTLS) ───────────────────
# Every install boots plaintext first, regardless of mode. Real mTLS is turned
# on from the WebUI once real certs are uploaded (see api/certs_bootstrap.py).
section "Zenoh router config (bootstrap — TCP, no mTLS)"
mkdir -p "${POD_STATE_DIR}/zenoh/tls" "${POD_STATE_DIR}/zenoh/rocksdb"

# A prior interrupted attempt (pre-degraded-boot install.sh, which never wrote
# this file in production mode) can leave Docker's own stray artifact here: a
# missing bind-mount source silently becomes an empty directory. `cat >` can't
# redirect onto a directory ("Is a directory") — clear it first, same guard
# reinstall.sh/update.sh already carry for this exact failure mode.
if [ -d "${POD_STATE_DIR}/zenoh/config.json5" ]; then
    rmdir "${POD_STATE_DIR}/zenoh/config.json5" 2>/dev/null || true
fi

if [ -s "${POD_STATE_DIR}/zenoh/config.json5" ]; then
    ok "Router config kept: ${POD_STATE_DIR}/zenoh/config.json5 (change it on the WebUI's Router settings page)"
else
cat > "${POD_STATE_DIR}/zenoh/config.json5" << ZCFG
{
  mode: "router",
  listen: {
    endpoints: ["tcp/127.0.0.1:7448"],
  },
  plugins_loading: {
    enabled: true,
    search_dirs: ["/", "/opt/zenoh/plugins"],
  },
  plugins: {
    storage_manager: {
      storages: {
        efdi_live: {
          key_expr: "${NAMESPACE_PREFIX}/${PARTNER_NAMESPACE}/**",
          volume: { id: "memory" },
        },
      },
    },
  },
}
ZCFG
ok "Zenoh config written: ${POD_STATE_DIR}/zenoh/config.json5"
fi
# The admin container (uid and gid 10001) rewrites these two on every config save. They are mounted one by one: a missing one would become a folder.
for _name in namespace-prefix data-topic-prefix; do
    _file="${POD_STATE_DIR}/${_name}"
    [ -s "$_file" ] || printf '%s\n' "${NAMESPACE_PREFIX}" > "$_file"
    chgrp 10001 "$_file" 2>/dev/null || true
    chmod 664 "$_file" 2>/dev/null || true
done
section_done

# ── Write compose/.env ─────────────────────────────────────────────────────────
section "Writing compose/.env"

# The settings this installer decides, and the ones given at the call; every other line of an existing .env stays as it is.
SETTINGS=(
    "INSTALL_MODE=${INSTALL_MODE}" "POD_STATE_DIR=${POD_STATE_DIR}" "PARTNER_NAMESPACE=${PARTNER_NAMESPACE}" "NAMESPACE_PREFIX=${NAMESPACE_PREFIX}"
    "POD_ID=$(_or "$(env_value POD_ID)" efdi-pod)" "ZENOH_LOCAL_ENDPOINT=${ZENOH_LOCAL_ENDPOINT}" "ZENOH_LOG=$(_or "$(env_value ZENOH_LOG)" info)"
    "EFDI_OVERLAY=${EFDI_OVERLAY:-$(_or "$(env_value EFDI_OVERLAY)" netbird)}" "BUNDLE_DIR=${BUNDLE_DIR}"
    "ZENOH_ADMIN_DB_USER=${ZENOH_ADMIN_DB_USER}" "ZENOH_ADMIN_DB_PASSWORD=${ZENOH_ADMIN_DB_PASSWORD}" "ZENOH_ADMIN_DB_PORT=${ZENOH_ADMIN_DB_PORT}"
    "EFDI_DB_DATA_DIR=${EFDI_DB_DATA_DIR}" "ZENOH_ADMIN_SECRET_KEY=${ZENOH_ADMIN_SECRET_KEY}" "ZENOH_ADMIN_FIRST_USER=${ZENOH_ADMIN_FIRST_USER}"
    "ZENOH_ADMIN_FIRST_PASS=${ZENOH_ADMIN_FIRST_PASS}" "EFDI_CONTROL_TOKEN=${EFDI_CONTROL_TOKEN}" "MEDIAMTX_API_PASS=${MEDIAMTX_API_PASS}"
    "MEDIAMTX_PUBLISH_PASS=${MEDIAMTX_PUBLISH_PASS}"
)
for _key in CAT48_PORT CAT48_RADAR_SAC CAT48_RADAR_SIC CAT48_RADAR_NAME CAT48_RADAR_LAT CAT48_RADAR_LON CAT21_PORT CAT20_PORT \
            SITAWARE_URL TAK_HOST TAK_PORT; do
    [ -z "${!_key:-}" ] || SETTINGS+=("${_key}=${!_key}")
done
_kept=""
if [ -f "$ENV_FILE" ]; then
    _ours="$(printf '%s\n' "${SETTINGS[@]%%=*}" | paste -sd '|')"
    _kept="$(grep -Ev "^(#|[[:space:]]*\$)|^(${_ours})=" "$ENV_FILE" || true)"
    cp -p "$ENV_FILE" "$ENV_FILE.bak-install"
    chmod 600 "$ENV_FILE.bak-install"
fi
( umask 077
  { echo "# EFDI compose/.env — written by install.sh on $(date -u '+%Y-%m-%d %H:%M UTC'). Holds secrets: never commit it."
    printf '%s\n' "${SETTINGS[@]}"
    [ -z "$_kept" ] || printf '%s\n' "$_kept"
  } > "$ENV_FILE.new" )
mv "$ENV_FILE.new" "$ENV_FILE"
chmod 600 "$ENV_FILE"
ok "compose/.env written (mode 600)"
section_done

# ── Python venv ────────────────────────────────────────────────────────────────
section "Python virtual environment"
if [ ! -x "$VENV/bin/pip" ]; then
    # Also catches a venv left over from before the ensurepip fix above existed
    # (python3 present, pip missing) — re-running venv creation on an existing
    # directory doesn't wipe it, it just fills in what's missing, and ensurepip
    # is now guaranteed available system-wide.
    info "Creating venv at $VENV…"
    "$PYTHON" -m venv "$VENV"
fi
info "Synchronizing Python runtime dependencies…"
pip_dep_args "$SCRIPT_DIR" "$SCRIPT_DIR/compose/requirements.txt" "$SCRIPT_DIR/compose/zenoh-admin/requirements.txt"
"$VENV/bin/pip" install --quiet --disable-pip-version-check "${PIP_DEP_ARGS[@]}"
ok "Venv ready from compose/requirements.lock when present (hash-checked), else requirements.txt"
section_done

# ── Infrastructure ────────────────────────────────────────────────────────────
section "EFDI infrastructure"
GIT_COMMIT="$(git -C "$SCRIPT_DIR" rev-parse HEAD 2>/dev/null || printf unknown)"
export GIT_COMMIT
APP_VERSION="$(git -C "$SCRIPT_DIR" describe --tags --always 2>/dev/null || printf %s "$GIT_COMMIT")"
export APP_VERSION
info "Building locally maintained infrastructure…"
docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" build
info "Starting router, PostgreSQL, WebUI, and proxy…"
docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" up -d || {
    dump_service_logs
    err "Infrastructure startup failed — see logs above."
}

db_container="$(docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" ps -q zenoh-admin-db)"
for _ in $(seq 1 60); do
    if [ -n "$db_container" ] && docker exec "$db_container" \
        pg_isready -h 127.0.0.1 -p "${ZENOH_ADMIN_DB_PORT:-5433}" -U "$ZENOH_ADMIN_DB_USER" -d admin >/dev/null 2>&1; then
        break
    fi
    sleep 2
done
if [ -z "$db_container" ] || ! docker exec "$db_container" \
    pg_isready -h 127.0.0.1 -p "${ZENOH_ADMIN_DB_PORT:-5433}" -U "$ZENOH_ADMIN_DB_USER" -d admin >/dev/null 2>&1; then
    err "PostgreSQL did not become ready."
fi
ok "PostgreSQL ready"

# shellcheck source=scripts/scrub_admin_secret.sh
. "$SCRIPT_DIR/scripts/scrub_admin_secret.sh"
scrub_admin_bootstrap_secret "$ENV_FILE" \
    || err "Admin bootstrap credential could not be removed safely."

# The service user and the admin container (gid 10001) share the state files: group them (scripts/service-perms.sh). Root, else sudo.
if [ "$(id -u)" -eq 0 ]; then
    "$SCRIPT_DIR/scripts/service-perms.sh" || warn "Shared state permissions were not set: run scripts/service-perms.sh as root."
elif command -v sudo >/dev/null 2>&1; then
    sudo "$SCRIPT_DIR/scripts/service-perms.sh" || warn "Shared state permissions were not set: run scripts/service-perms.sh as root."
else
    warn "Neither root nor sudo: shared state permissions were not set (run scripts/service-perms.sh as root)."
fi
"$SCRIPT_DIR/scripts/install-mediamtx.sh" || warn "mediamtx (video) was not installed or updated: run scripts/install-mediamtx.sh again; everything else works without it."
EFDI_NONINTERACTIVE=1 "$SCRIPT_DIR/scripts/start.sh" --restore
ok "Infrastructure and saved native services started"
"$SCRIPT_DIR/scripts/install-boot-unit.sh" || warn "The boot unit (efdi-start.service) was not installed: after a reboot run scripts/start.sh --restore by hand."
"$SCRIPT_DIR/scripts/install-logrotate.sh" || warn "Log rotation (efdi-logrotate.timer) was not installed: the logs in ${POD_STATE_DIR}/logs keep growing."
"$SCRIPT_DIR/scripts/install-crl-fetch.sh" || warn "The CRL fetch (efdi-crl-fetch.timer) was not installed: the router checks no revoked certificates."
section_done

# ── Gateway certificate: from a step-ca (the one human part is the one-time token), from a CA of its own, or later ──────────────
# The token is made on the CA machine by the holder of the provisioner password (scripts/pki/new-token.sh); this script never makes one. Without a
# token the pod keeps its self-signed bootstrap identity and the Certificates page of the WebUI does the same job later.
STEP_CERT_DONE=0
if [ "$INSTALL_MODE" = "production" ]; then
    section "Gateway certificate"
    if [ -z "${EFDI_STEP_TOKEN:-}${EFDI_INSTALL_CERTIFICATE:-}" ] && ! _unattended; then
        echo "  No CA of your organisation? This machine can make its own. It then signs the certificates of the routers that connect here."
        ask_yes_no _OWN_CA "Make a CA on this machine"
        [ "$_OWN_CA" = 0 ] || EFDI_INSTALL_CERTIFICATE=own
    fi
    if [ "${EFDI_INSTALL_CERTIFICATE:-}" = own ] && [ -z "${EFDI_STEP_TOKEN:-}" ]; then
        _own_name="$PARTNER_NAMESPACE"
        [[ ! "$_own_name" =~ ^[0-9a-f]{32}$ ]] || _own_name="$(uname -n | cut -d. -f1)"      # the placeholder of a first install
        ask EFDI_OWN_CERT_NAME "Name of this gateway" "$_own_name"
        ask_opt EFDI_OWN_CERT_NAMES "Addresses or DNS names that other routers dial" "$(hostname -I 2>/dev/null | cut -d' ' -f1)"
        if EFDI_ADMIN_USER="$ZENOH_ADMIN_FIRST_USER" EFDI_ADMIN_PASS="$ZENOH_ADMIN_FIRST_PASS" \
            bash "$SCRIPT_DIR/scripts/pki/own-certificate.sh" "$EFDI_OWN_CERT_NAME" $EFDI_OWN_CERT_NAMES; then
            STEP_CERT_DONE=1
            ok "Certificate for $EFDI_OWN_CERT_NAME installed, from the CA in $BUNDLE_DIR/own-ca"
        else
            warn "The certificate was not installed (see above). Run scripts/pki/own-certificate.sh again."
        fi
        EFDI_STEP_TOKEN=""
    elif [ -z "${EFDI_STEP_TOKEN:-}" ] && ! _unattended; then
        echo "  Paste the one-time step-ca token for this gateway to get its real certificate now, or press Enter to do it later on the"
        echo "  WebUI Certificates page (the token is made on the CA machine: scripts/pki/new-token.sh)."
        ask_key EFDI_STEP_TOKEN "step-ca token (Enter to skip)"
    fi
    if [ -n "${EFDI_STEP_TOKEN:-}" ]; then
        ask EFDI_STEP_CA_URL "step-ca URL (https://...)" "${EFDI_STEP_CA_URL:-}"
        ask EFDI_STEP_CA_FINGERPRINT "step-ca root fingerprint (64 hex digits)" "${EFDI_STEP_CA_FINGERPRINT:-}"
        ask EFDI_STEP_CERT_NAME "Certificate name (the name the token was made for)" "${EFDI_STEP_CERT_NAME:-}"
        if EFDI_ADMIN_USER="$ZENOH_ADMIN_FIRST_USER" EFDI_ADMIN_PASS="$ZENOH_ADMIN_FIRST_PASS" EFDI_STEP_TOKEN="$EFDI_STEP_TOKEN" \
            python3 "$SCRIPT_DIR/scripts/pki/request-gateway-cert.py" "$EFDI_STEP_CA_URL" "$EFDI_STEP_CA_FINGERPRINT" "$EFDI_STEP_CERT_NAME" "${NAMESPACE_PREFIX:-EFDI}"; then
            STEP_CERT_DONE=1
            ok "Certificate for $EFDI_STEP_CERT_NAME installed"
        else
            warn "The certificate was not installed (see above). Make a fresh token and use the WebUI Certificates page."
        fi
        unset EFDI_STEP_TOKEN
    elif [ "$STEP_CERT_DONE" != 1 ]; then
        info "Skipped: certificate later on the WebUI Certificates page."
    fi
    section_done
fi

# ── Zenoh-native video prototype (optional) ─────────────────────────────────
# gst-plugin-zenoh (zenohsrc/zenohsink) for video_zenoh_bridge.py. Best-effort
# and never fatal to install — a failure here just leaves that one service
# unavailable (see start.sh's video-zenoh-bridge svc_ready()); every other
# service installed above is unaffected.
section "Zenoh-native video prototype (optional)"
bash "$SCRIPT_DIR/scripts/ensure-gst-zenoh.sh" \
    || warn "gst-plugin-zenoh setup failed — video-zenoh-bridge unavailable for now. Re-run scripts/ensure-gst-zenoh.sh later, or ignore if this prototype is unused."
section_done

# ── Done ─────
echo ""
echo -e "${GREEN}${_SECTION_RULE}${NC}"
if [ "$INSTALL_MODE" = "testing" ]; then
    echo -e "${YELLOW}${BOLD}  EFDI BRIDGE STACK INSTALLATION COMPLETED SUCCESSFULLY  [TESTING MODE]${NC}"
else
    echo -e "${GREEN}${BOLD}  EFDI BRIDGE STACK INSTALLATION COMPLETED SUCCESSFULLY${NC}"
fi
echo -e "${GREEN}${_SECTION_RULE}${NC}"
echo ""
echo "  Start bridges  : ./scripts/start.sh"
echo "  Stop bridges   : ./scripts/stop.sh"
echo "  Logs           : tail -f ${POD_STATE_DIR}/logs/<service>.log"
echo "  Config         : $ENV_FILE"
if [ "$INSTALL_MODE" = "testing" ]; then
    echo ""
    echo -e "  ${YELLOW}Test certs${NC} : $BUNDLE_DIR"
    echo -e "  ${YELLOW}Namespace${NC}  : $PARTNER_NAMESPACE"
    echo ""
    echo "  Full data flow is active in testing mode:"
    echo "    Sensor bridges → Zenoh (tcp/127.0.0.1:7448) → CoT layer → ATAK/WinTAK/iTAK"
    echo ""
    echo "  To deliver tracks to ATAK devices on your network, start.sh will:"
    echo "    • tak_layer  → TAK Server at TAK_HOST:TAK_PORT (if configured)"
    echo ""
    echo -e "  ${YELLOW}[!]${NC} No EFDI fabric connectivity — local pub/sub only."
    echo "      All bridges, Zenoh, and CoT delivery are fully functional."
fi
echo ""
if [ "$INSTALL_MODE" = "production" ]; then
    echo -e "  ${YELLOW}[!]${NC} Still to do by the CA holder, on the CA machine (the root key never leaves it):"
    echo "      scripts/pki/init-policy-signer.sh   makes the router CA and the policy signer (valid 30 days: renew it before it expires;"
    echo "      the Dashboard and scripts/health.sh warn under 10 days). Without them managed trust is not ready and nothing is signed."
    echo ""
fi
if [ "$INSTALL_MODE" = "production" ]; then
if [ "$STEP_CERT_DONE" != 1 ]; then
        echo -e "  ${YELLOW}[!]${NC} Running on a throwaway self-signed identity — the pod is NOT yet secured."
        echo "      Open the Zenoh Admin WebUI, log in, and go to Certificates to upload"
        echo "      your real CA root/cert/key and set PARTNER_NAMESPACE. Saving switches"
        echo "      the router to mTLS automatically."
fi
    echo ""
fi
