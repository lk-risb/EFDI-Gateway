# 17 — Savarankiškas gateway'as

Gateway'ui nereikia kitos CA, mesh VPN, swarm router'io ar Ansible. Jis gali susikurti savo CA ir pasirašyti prie jo jungiamų router'ių sertifikatus.

## Diegimas

Naujoje Debian 13 mašinoje, kaip vartotojas su `sudo`:

```bash
sudo apt update && sudo apt install -y git
git clone --recurse-submodules https://github.com/lk-risb/EFDI-Gateway.git
cd EFDI-Gateway
./scripts/install.sh
```

| Klausimas | Atsakymas |
|---|---|
| Install mode | Production |
| Mesh VPN | none |
| Make a CA on this machine | yes |
| Name of this gateway | trumpas vardas, pavyzdžiui, `gateway1` |
| Addresses or DNS names that other routers dial | šios mašinos adresas |

Jei script'as sustoja ir prašo perkrauti mašiną ar prisijungti iš naujo, padarykite tai ir paleiskite jį dar kartą.

Be klausimų (po sustojimo ta pati komanda dar kartą):

```bash
EFDI_INSTALL_UNATTENDED=1 EFDI_INSTALL_YES=1 EFDI_INSTALL_ACTION=reconfigure EFDI_INSTALL_MODE=production EFDI_INSTALL_CONNECT=no EFDI_OVERLAY=none \
EFDI_INSTALL_CERTIFICATE=own EFDI_OWN_CERT_NAMES="192.0.2.5 gateway.example.org" \
PARTNER_NAMESPACE=gateway1 NAMESPACE_PREFIX=xx/org ZENOH_ADMIN_FIRST_PASS=<password> scripts/install.sh
```

Su Ansible: nustatykite `efdi_overlay: none` ir `efdi_certificate: own` ([16](16-ansible-diegimas.md)).

## Sertifikatai

| Užduotis | Komanda |
|---|---|
| Atnaujinti šio gateway'o sertifikatą | `scripts/pki/own-certificate.sh <vardas> <adresas ...>` |
| Sukurti sertifikatą kitam router'iui | `scripts/pki/own-certificate.sh --for <router'io vardas> <adresas ...>` |

CA yra aplanke `<state>/certs/own-ca/`. Jos raktas pasirašo kiekvieną router'į, kuriuo šis gateway'as pasitiki. Saugokite jį ir laikykite atsarginėje kopijoje. CA galioja 10 metų.

Sertifikatas galioja 825 dienas ir **pats neatsinaujina**. Dashboard įspėja prieš pabaigą. Nurodykite tą patį vardą ir tuos pačius adresus. Tada paleiskite `sudo scripts/service-perms.sh`.

## EFDI-Edge router'io prijungimas

> Kol **Trusted peers** tuščias, kiekvienas šios CA sertifikatas gali skaityti ir rašyti visus gateway'o duomenis. 1 žingsnį atlikite prieš kurdami sertifikatą kitam router'iui.

1. Console'ėje, Router settings puslapio kortelėje Access, į **Trusted peers** įrašykite šio gateway'o vardą. Tada į sąrašą neįtrauktas router'is negauna nieko.
2. Gateway'e paleiskite `scripts/pki/own-certificate.sh --for site-a-edge`. Vardas turi baigtis `-edge`.
3. Nukopijuokite tris failus į router'io aplanką `<POD_STATE_DIR>/certs/efdi/`. Tada ištrinkite aplanką gateway'e.
4. Router'yje įdiekite [EFDI-Edge](https://github.com/lk-risb/EFDI-Edge). Nurodykite adresą `tls/<gateway'o adresas>:7447`.
5. Console'ėje, Router settings puslapio kortelėje Access, į **Edge routers** įrašykite `<namespace prefix>/site-a-edge`. Dabar router'is gali siųsti savo duomenis.

Pasirašytoms komandoms router'iams reikia policy signer'io: [12](12-zenoh-admin-valdymo-skydas.md). Kaip root sertifikatą naudokite `own-ca/identity/efdi-ca-root.pem`, kaip root raktą – `own-ca/ca/efdi-ca-root-key.pem`.

## Ko savarankiškas gateway'as neturi

- Prieigos iš kito tinklo. Naudokite savo VPN arba atverkite port'ą 7447 tik router'iams.
- Sertifikatų atšaukimo. Kad router'is nebeprisijungtų, pašalinkite jį console'ėje. Tai veikia tik atlikus 1 žingsnį.
