# 17 — A gateway on its own

A gateway needs no other CA, mesh VPN, swarm router or Ansible. It can make its own CA and sign the certificates of the routers that connect to it.

## Install

On a new Debian 13 machine, as a user with `sudo`:

```bash
sudo apt update && sudo apt install -y git
git clone --recurse-submodules https://github.com/lk-risb/EFDI-Gateway.git
cd EFDI-Gateway
./scripts/install.sh
```

| Question | Answer |
|---|---|
| Install mode | Production |
| Mesh VPN | none |
| Make a CA on this machine | yes |
| Name of this gateway | a short name, for example `gateway1` |
| Addresses or DNS names that other routers dial | the address of this machine |

If the installer stops for a reboot or a new login, do that and run it again.

Without questions (the same command again after a stop):

```bash
EFDI_INSTALL_UNATTENDED=1 EFDI_INSTALL_YES=1 EFDI_INSTALL_ACTION=reconfigure EFDI_INSTALL_MODE=production EFDI_INSTALL_CONNECT=no EFDI_OVERLAY=none \
EFDI_INSTALL_CERTIFICATE=own EFDI_OWN_CERT_NAMES="192.0.2.5 gateway.example.org" \
PARTNER_NAMESPACE=gateway1 NAMESPACE_PREFIX=xx/org ZENOH_ADMIN_FIRST_PASS=<password> scripts/install.sh
```

With Ansible: set `efdi_overlay: none` and `efdi_certificate: own` ([16](16-ansible.md)).

## Certificates

| Task | Command |
|---|---|
| Renew the certificate of this gateway | `scripts/pki/own-certificate.sh <name> <address ...>` |
| Make a certificate for another router | `scripts/pki/own-certificate.sh --for <router name> <address ...>` |

The CA is in `<state>/certs/own-ca/`. Its key signs every router that this gateway trusts. Keep it private and in the backup. The CA lives 10 years.

A certificate lives 825 days and **nothing renews it by itself**. The Dashboard warns before it ends. Give the same name and addresses again. Then run `sudo scripts/service-perms.sh`.

## Connect an EFDI-Edge router

> While **Trusted peers** is empty, every certificate of this CA can read and write all data of the gateway. Do step 1 before you make a certificate for another router.

1. In the console, on Router settings, tab Access, enter the name of this gateway in **Trusted peers**. Then a router that is not listed gets nothing.
2. On the gateway, run `scripts/pki/own-certificate.sh --for site-a-edge`. The name must end in `-edge`.
3. Copy the three files to `<POD_STATE_DIR>/certs/efdi/` on the router. Then delete the folder on the gateway.
4. Install [EFDI-Edge](https://github.com/lk-risb/EFDI-Edge) on the router. Give it the address `tls/<gateway address>:7447`.
5. In the console, on Router settings, tab Access, add `<namespace prefix>/site-a-edge` to **Edge routers**. Now the router can send its data.

Signed commands to routers need a policy signer: [12](12-zenoh-admin-gui.md#certificates). Use `own-ca/identity/efdi-ca-root.pem` as the root certificate and `own-ca/ca/efdi-ca-root-key.pem` as the root key.

## What is missing on its own

- Access from outside your network. Use your own VPN, or open port 7447 to the routers only.
- Certificate revocation. To shut a router out, remove it in the console. This works only with step 1 above.
