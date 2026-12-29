# 03 — Install

## Host

| | Minimum | Recommended |
|---|---|---|
| OS | Debian 13, or RHEL, Rocky or AlmaLinux 9 and 10 | Debian 13 |
| CPU / RAM | 2 vCPU / 4 GB | 4 vCPU / 8 GB |
| Disk | 20 GB free | 40 GB or more |
| Access | A normal user with `sudo`, outbound internet, `git` | |

## Install

```bash
git clone --recurse-submodules https://github.com/lk-risb/EFDI-Gateway.git
cd EFDI-Gateway
./scripts/install.sh
```

The installer updates the OS and installs Python, Docker with Compose, openssl and other packages it needs.
If the OS update needs a reboot, it stops. Reboot and run it again.
It also turns on automatic security updates on Debian (`EFDI_OS_AUTO_SECURITY=0` turns this off).

The `curl … scripts/install.sh | bash` form clones to `/gateway`. `EFDI_REPO_URL` sets another source.

## Packages by hand

If the installer cannot install a package, install it and run the installer again: `git`, Python 3.10+, Docker Engine with Compose v2, `openssl`, `gettext`.

## Install mode

| Mode | Certificates and network | State folder |
|---|---|---|
| Production | mTLS, with or without a mesh VPN | the folder you enter (default `$HOME/efdi-pod`); certificates in `<folder>/certs`. Use an encrypted disk |
| Testing | self-signed, plain local TCP, no other routers | `<repo>/state`; certificates in `compose/test-certs` |

`grep '^POD_STATE_DIR=' compose/.env` shows the folder of this gateway. You also set the console administrator name and password.

## NetBird

The installer asks for the mesh VPN: NetBird, Tailscale or none. For NetBird it installs the client from the signed NetBird repository,
asks for a peer name (`NETBIRD_PEER_NAME`), a setup key and, for your own server, `NETBIRD_MGMT_URL`, joins, and checks the connection. It connects no other VPN. Code: `scripts/_netbird.sh`.

## Certificates

A production install makes a self-signed start identity in `<state>/certs/identity/`. Replace it with a certificate from your CA.

| Way | How |
|---|---|
| During install | Paste a one-time step-ca token. Unattended: `EFDI_STEP_TOKEN`, `EFDI_STEP_CA_URL`, `EFDI_STEP_CA_FINGERPRINT`, `EFDI_STEP_CERT_NAME` |
| Later | Certificates page in the console ([12](12-zenoh-admin-gui.md)) |
| No CA of your own | Let the installer make one on this machine ([17](17-on-its-own.md)). Unattended: `EFDI_INSTALL_CERTIFICATE=own`, `EFDI_OWN_CERT_NAMES` |
| Development only | `scripts/gen-certs.sh <namespace> [address or name ...]` makes a local root CA and a certificate that names this machine. The root key goes to `certs/ca/`. Do not give it to anyone |

The holder of the CA provisioner password makes the token (`scripts/pki/new-token.sh`). The private key is made on the gateway.
The policy signer lives 30 days. Renew it with `scripts/pki/init-policy-signer.sh`; `health.sh` and the Dashboard warn before it ends.

## Firewall

The installer sets no firewall. Debian has none, so open only what you need.

| Port | For | From |
|---|---|---|
| 22/tcp | SSH | administrators |
| 443/tcp, 1414/tcp | console HTTPS (`ZENOH_ADMIN_HTTPS_PORT`, `ZENOH_ADMIN_PORT`) | administrators |
| 7447/tcp | Zenoh | routers |
| 8088/tcp | NVG feed, if SitaWare reads it | SitaWare |
| 1935/tcp, 8554/tcp, 8189/udp | video in, video out, video in browser | if used |
| `CAT<N>_PORT`, `COT_UDP_PORT` and others | sensor data | that sensor |

> Allow SSH before you enable ufw, or you lose access.

```bash
sudo apt install -y ufw
sudo ufw allow from <ADMIN_NETWORK> to any port 22,443,1414 proto tcp
sudo ufw allow 7447/tcp
sudo ufw allow from <SENSOR_ADDRESS> to any port 50048 proto udp
sudo ufw enable
```

ufw does not filter ports that Docker publishes. The gateway containers use the host network, so ufw covers them.
On RHEL use `firewall-cmd --permanent --add-port=...` and `firewall-cmd --reload`.

## What the installer adds

| Item | Script | Effect |
|---|---|---|
| `efdi-start.service` | `scripts/install-boot-unit.sh` | Starts the saved services at boot, stops them at shutdown. `--print` shows the unit |
| `efdi-logrotate.timer` | `scripts/install-logrotate.sh` | Hourly; cuts logs over 50 MB, keeps 7 compressed copies. Installs `logrotate` when it is missing. `--print` |
| `efdi-crl-fetch.timer` | `scripts/install-crl-fetch.sh` | Only with `EFDI_CRL_MIRRORS`; see below |
| Group `efdi` (gid 10001) | `scripts/service-perms.sh` | Lets services read files that the console writes. `--dry-run`, `--check` |
| mediamtx | `scripts/install-mediamtx.sh` | Video server, pinned version and checksum |

## Certificate revocation (CRL)

1. Set `EFDI_CRL_MIRRORS` (CRL server URLs) in `compose/.env`. Set `EFDI_CRL_CAS` to your CA list and `EFDI_CRL_ROOT` to your root certificate.
2. Run `scripts/install-crl-fetch.sh`. It fetches, verifies and writes `${POD_STATE_DIR}/zenoh/tls/crl.pem` every hour.
3. Apply the router config once on the Router settings page. The router then checks revocation.

Check: `systemctl list-timers efdi-crl-fetch.timer`, `journalctl -u efdi-crl-fetch`.

## Unattended install

Set `EFDI_INSTALL_UNATTENDED=1`. Each question then takes the environment variable with the name of its value, or the default.
A missing required value stops the install.

| Variable | Values |
|---|---|
| `EFDI_INSTALL_ACTION` | `reinstall`, `reconfigure`, `cancel` |
| `EFDI_INSTALL_MODE` | `production`, `testing` |
| `EFDI_OVERLAY` | `netbird`, `tailscale`, `none` |
| `EFDI_INSTALL_CERTIFICATE` | `own`, `later` |
| `EFDI_INSTALL_CONNECT` | `yes`, `no` |
| `EFDI_INSTALL_YES` | `1` |

Secrets (`NETBIRD_SETUP_KEY`, `ZENOH_ADMIN_FIRST_PASS`) have no default. Give them at run time and do not save them in a file.
