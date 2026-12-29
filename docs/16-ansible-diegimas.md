# 16. Ansible

Paketas `ansible/` skirtas gateway'ų diegimui ir vieną gateway'ų padaro edge router'ių control node'u. Komandos: [ansible/README.md](../ansible/README.md).

## Playbook'ai

| Playbook'as | Ką daro |
|---|---|
| `gateway.yml` | paleidžia penkias roles, po vieną gateway'ų |
| `gateway-status.yml` | nuskaito versiją, laikrodį, diską, konteinerius |
| `control-node.yml` | padaro gateway'ų control node'u |
| `vm-test.yml`, `checkout-test.yml` | testai laikinoje VM |

## Rolės

| Rolė | Ką daro |
|---|---|
| `gateway_base` | paketai, saugumo update'ai be automatinio reboot, hostname, chrony; firewall'as tik su `gateway_manage_firewall: true` |
| `netbird` | praleidžiama, kai `efdi_overlay: none`. Įdiegia NetBird; su setup key prijungia prie mesh ir patikrina peer'io tapatybę |
| `docker` | Docker iš Docker repozitorijos |
| `efdi_gateway` | naujame serveryje: kodas (iš repozitorijos arba jūsų checkout), tada `scripts/install.sh` be klausimų. Įdiegtame: tik įrenginių vardai |
| `gateway_verify` | router'is ir database'as sveiki, konsolės API atsako, pradinis slaptažodis dingo, boot unit įjungtas; išvardija jungtis ir pasako, jei trūksta sertifikato |
| `control_node` | user'is `efdi-ansible` su savo SSH raktu, fiksuotos versijos `ansible-core` kataloge `/opt/efdi-ansible/venv`, EFDI-Edge checkout, `efdi-inventory` |

## Tik diegimas

Naujoje mašinoje `--check` tik parodo, kad mašina pasiekiama ir kad joje nėra gateway'o: paketų dar nėra.

Ansible įdiegia. Atnaujina pasirašyti release'ai. Įdiegtame gateway'e playbook'as kodo nejudina ir state katalogo nekeičia.

Naujas gateway'as nėra prijungtas: nėra Gateway Sync, gateway peer'ių, swarm dial ir C2 išvesties. Kintamasis `efdi_connect` nurodo, prie ko serveris gali būti prijungtas.

Laikrodis turi būti teisingas: pasirašyta komanda atmetama, jei laikrodis skiriasi daugiau nei 5 minutėmis.

`efdi-inventory` įrašo grupę `edges` iš NetBird peer'ių, kurių vardai baigiasi `-edge`. Atjungto edge router'io per SSH pasiekti negalima.

## Sertifikatai

Ansible niekada neturi step-ca provisioner slaptažodžio nei root rakto.

| Sertifikatas | Kaip jį padaryti |
|---|---|
| Gateway'o | po diegimo: konsolėje, Certificates puslapyje, su vienkartiniu token'u iš `scripts/pki/new-token.sh`. Token'as baigiasi anksčiau nei diegimas. Arba `efdi_certificate: own`: gateway'as susikuria savo CA ([17](17-savarankiskas-gateway.md)) |
| Policy signer'is | `scripts/pki/init-policy-signer.sh` ten, kur yra router CA raktas; galioja 30 dienų |
| Edge router'io | EFDI-Edge paketas, po vienkartinį token'ą kiekvienam router'iui |

Router'io sertifikatus atnaujina `cert-renewer`.

## Diegimas be klausimų rankiniu būdu

`scripts/install.sh` atsakymus ima iš aplinkos kintamųjų:

```bash
EFDI_INSTALL_UNATTENDED=1 EFDI_INSTALL_YES=1 EFDI_INSTALL_ACTION=reconfigure EFDI_INSTALL_MODE=<production|testing> \
EFDI_INSTALL_CONNECT=no POD_STATE_DIR=<dir> PARTNER_NAMESPACE=<name> NAMESPACE_PREFIX=<prefix> \
ZENOH_ADMIN_FIRST_USER=<user> ZENOH_ADMIN_FIRST_PASS=<password> scripts/install.sh
```
