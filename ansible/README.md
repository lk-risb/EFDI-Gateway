# Ansible: install gateways and set up a control node

For Debian machines with SSH and `sudo`. Ansible installs. Signed releases update: a run changes no code on an installed gateway.

What each role does: [doc 16](../docs/16-ansible.md). The edge routers have their own pack in EFDI-Edge (`ansible/`).

On a new machine `--check` only shows that the machine is reachable and has no gateway. It cannot show the later steps: the packages are not there yet.

## Once, on your workstation

```bash
cd ansible
uv tool install ansible-core                  # or: pipx install ansible-core
ansible-galaxy collection install community.general     # only for the optional firewall tasks
cp inventory/hosts.example.yml inventory/hosts.yml
cp inventory/group_vars/gateways/vault.example.yml inventory/group_vars/gateways/vault.yml
ansible-vault encrypt inventory/group_vars/gateways/vault.yml       # after you fill it in
$EDITOR inventory/group_vars/gateways/site.yml   # your values (repository URL, namespace prefix, NetBird URL); they win over main.yml
```

## Install a gateway

```bash
ansible-playbook playbooks/gateway.yml --limit NAME --check --diff   # preview
ansible-playbook playbooks/gateway.yml --limit NAME                  # add --ask-vault-pass if you have a vault.yml
ansible-playbook playbooks/gateway-status.yml               # read only: version, clock, disk, containers
```

Give `--limit NAME` to install one gateway. Your own inventory script can replace `inventory/hosts.yml` (`-i <your script>`).

Accept the SSH host key of a new machine yourself first (`ssh <user>@<address>`).

| Setting | Meaning |
|---|---|
| `efdi_code_from: workstation` | the machine gets the commits of your checkout as a git bundle. It needs no repository access and no token. Uncommitted changes are refused |
| `efdi_overlay: none`, `efdi_certificate: own` | a gateway on its own: no mesh VPN, and a CA made on the gateway ([doc 17](../docs/17-on-its-own.md)) |
| `efdi_connect: []` | what a new gateway may be connected to: `fabric`, `swarm`, `peers`, `sync`, `tak`, `sitaware`. The play fails on any other connection |
| `efdi_reinstall=true` | runs the installer again: on an installed machine, or after a first install that stopped half way (the password file stays in use) |

Without `vault_admin_first_pass`, the gateway makes a random password in `/root/gateway-admin-password`. Read it with `sudo cat`, change it at the first login, then remove the file. Without `vault_netbird_setup_key`, the gateway is not joined to NetBird. You can join it later.

Without `efdi_certificate: own`, a new gateway has no real certificate. The last lines of the play give the next step.

## Control node

```bash
ansible-playbook playbooks/control-node.yml --ask-vault-pass       # from your workstation
# then, on the gateway:
sudo -u efdi-ansible efdi-ansible fleet-status.yml                 # any playbook of EFDI-Edge's ansible/playbooks
sudo -u efdi-ansible efdi-ansible edge.yml --limit NAME-edge
```

Put the vault password in `/opt/efdi-ansible/vault-pass` (mode 0600) yourself.

## Test on a throwaway VM

```bash
cp inventory/hosts.example.yml inventory/vm-test.yml       # one host: the VM, with ansible_user and its key
ansible-playbook -i inventory/vm-test.yml playbooks/vm-test.yml
ansible-playbook -i inventory/vm-test.yml playbooks/checkout-test.yml -e @~/forgejo-test.yml   # private checkout test
```

`vm-test.yml` copies your working tree to the VM, skips NetBird and installs in testing mode. It prints the installer output (`efdi_debug`), so use it only on a test machine. For `checkout-test.yml`, `forgejo-test.yml` holds `vault_forgejo_user` and `vault_forgejo_token` (read-only token, mode 0600, never committed).

## Rules

- Put secrets only in the vault. Every task that uses one has `no_log`.
- The `docker` and `netbird` roles are copies of EFDI-Edge's. Change both together.
