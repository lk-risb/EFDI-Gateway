# 16. Ansible

The pack in `ansible/` installs gateways and makes one gateway the control node for edge routers. Commands: [ansible/README.md](../ansible/README.md).

## Playbooks

| Playbook | Does |
|---|---|
| `gateway.yml` | runs the five roles below, one gateway at a time |
| `gateway-status.yml` | reads version, clock, disk, containers |
| `control-node.yml` | makes a gateway the control node |
| `vm-test.yml`, `checkout-test.yml` | tests on a throwaway VM |

## Roles

| Role | Does |
|---|---|
| `gateway_base` | packages, security updates without automatic reboot, hostname, chrony; a firewall only with `gateway_manage_firewall: true` |
| `netbird` | skipped with `efdi_overlay: none`. Installs NetBird; with a setup key, joins the mesh and checks the peer identity |
| `docker` | Docker from Docker's repository |
| `efdi_gateway` | on a new machine: code (from the repository or your checkout), then `scripts/install.sh` unattended. On an installed machine: device names only |
| `gateway_verify` | router and database healthy, console API answers, bootstrap password gone, boot unit on; lists the connections and says if the certificate is missing |
| `control_node` | user `efdi-ansible` with its own SSH key, pinned `ansible-core` in `/opt/efdi-ansible/venv`, EFDI-Edge checkout, `efdi-inventory` |

## Install only

On a new machine `--check` only shows that the machine is reachable and has no gateway: the packages are not there yet.

Ansible installs. Signed releases update. On an installed gateway the play moves no code and does not change the state folder.

A new gateway is not connected: no Gateway Sync, gateway peers, swarm dial or C2 output. `efdi_connect` names what a host may be connected to.

The clock must be correct: a signed command is refused if the clock is off by more than 5 minutes.

`efdi-inventory` writes the `edges` group from the NetBird peers whose names end in `-edge`. An edge router that is cut off cannot be reached by SSH.

## Certificates

Ansible never holds the step-ca provisioner password or the root key.

| Certificate | How you make it |
|---|---|
| Gateway | console, Certificates page, with a one-time token from `scripts/pki/new-token.sh`, after the install. A token expires before an install ends. Or `efdi_certificate: own`: the gateway makes its own CA ([17](17-on-its-own.md)) |
| Policy signer | `scripts/pki/init-policy-signer.sh` where the router CA key is; 30 days |
| Edge router | the EFDI-Edge pack, one one-time token for each router |

`cert-renewer` renews the router certificates.

## Unattended install by hand

`scripts/install.sh` answers from the environment:

```bash
EFDI_INSTALL_UNATTENDED=1 EFDI_INSTALL_YES=1 EFDI_INSTALL_ACTION=reconfigure EFDI_INSTALL_MODE=<production|testing> \
EFDI_INSTALL_CONNECT=no POD_STATE_DIR=<dir> PARTNER_NAMESPACE=<name> NAMESPACE_PREFIX=<prefix> \
ZENOH_ADMIN_FIRST_USER=<user> ZENOH_ADMIN_FIRST_PASS=<password> scripts/install.sh
```
