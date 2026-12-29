# 03 — Diegimas

## Host'as

| | Minimumas | Rekomenduojama |
|---|---|---|
| OS | Debian 13 arba RHEL, Rocky, AlmaLinux 9 ir 10 | Debian 13 |
| CPU / RAM | 2 vCPU / 4 GB | 4 vCPU / 8 GB |
| Diskas | 20 GB laisvų | 40 GB ar daugiau |
| Prieiga | Paprastas naudotojas su `sudo`, išeinantis internetas, `git` | |

## Diegimas

```bash
git clone --recurse-submodules https://github.com/lk-risb/EFDI-Gateway.git
cd EFDI-Gateway
./scripts/install.sh
```

Diegimo script'as atnaujina OS ir įdiegia Python, Docker su Compose, openssl ir kitus reikalingus paketus.
Jei po OS atnaujinimo reikia perkrovimo, script'as sustoja. Perkraukite ir paleiskite jį dar kartą.
Debian'e jis taip pat įjungia automatinius saugumo atnaujinimus (`EFDI_OS_AUTO_SECURITY=0` juos išjungia).

Forma `curl … scripts/install.sh | bash` klonuoja į `/gateway`. `EFDI_REPO_URL` nustato kitą šaltinį.

## Paketai rankomis

Jei diegimo script'as negali įdiegti paketo, įdiekite jį patys ir paleiskite script'ą dar kartą: `git`, Python 3.10+, Docker Engine su Compose v2, `openssl`, `gettext`.

## Diegimo režimas

| Režimas | Sertifikatai ir tinklas | Būsenos aplankas |
|---|---|---|
| Production | mTLS, su mesh VPN arba be jo | jūsų įvestas aplankas (numatytasis `$HOME/efdi-pod`); sertifikatai `<aplankas>/certs`. Naudokite šifruotą diską |
| Testing | savo pasirašyti, paprastas vietinis TCP, be kitų router'ių | `<repo>/state`; sertifikatai `compose/test-certs` |

`grep '^POD_STATE_DIR=' compose/.env` parodo šio gateway'o aplanką. Diegimo metu taip pat nustatote console administratoriaus vardą ir slaptažodį.

## NetBird

Script'as paklausia, kurį mesh VPN naudoti: NetBird, Tailscale ar nė vieno. NetBird atveju jis įdiegia klientą iš pasirašytos NetBird repozitorijos,
paklausia peer vardo (`NETBIRD_PEER_NAME`), setup key ir, savo serveriui, `NETBIRD_MGMT_URL`, prisijungia ir patikrina ryšį. Kito VPN jis neprijungia. Kodas: `scripts/_netbird.sh`.

## Sertifikatai

Production diegimas sukuria savo pasirašytą pradinę tapatybę `<state>/certs/identity/`. Pakeiskite ją savo CA sertifikatu.

| Būdas | Kaip |
|---|---|
| Diegimo metu | Įklijuokite vienkartinį step-ca token'ą. Unattended: `EFDI_STEP_TOKEN`, `EFDI_STEP_CA_URL`, `EFDI_STEP_CA_FINGERPRINT`, `EFDI_STEP_CERT_NAME` |
| Vėliau | Certificates puslapis console'ėje ([12](12-zenoh-admin-valdymo-skydas.md)) |
| Savo CA neturite | Leiskite installer'iui sukurti ją šioje mašinoje ([17](17-savarankiskas-gateway.md)). Unattended: `EFDI_INSTALL_CERTIFICATE=own`, `EFDI_OWN_CERT_NAMES` |
| Tik kūrimui | `scripts/gen-certs.sh <namespace> [adresas ar vardas ...]` sukuria vietinę root CA ir sertifikatą su šios mašinos vardais. Root raktas yra `certs/ca/`. Jo niekam neduokite |

Token'ą sukuria tas, kas turi CA provisioner slaptažodį (`scripts/pki/new-token.sh`). Privatus raktas sukuriamas gateway'e.
Policy signer galioja 30 dienų. Atnaujinkite jį su `scripts/pki/init-policy-signer.sh`; `health.sh` ir Dashboard įspėja prieš pabaigą.

## Firewall'as

Diegimo script'as firewall'o nenustato. Debian jo neturi, todėl atverkite tik tai, ko reikia.

| Port'as | Kam | Iš kur |
|---|---|---|
| 22/tcp | SSH | administratoriai |
| 443/tcp, 1414/tcp | console HTTPS (`ZENOH_ADMIN_HTTPS_PORT`, `ZENOH_ADMIN_PORT`) | administratoriai |
| 7447/tcp | Zenoh | router'iai |
| 8088/tcp | NVG feed'as, jei SitaWare jį skaito | SitaWare |
| 1935/tcp, 8554/tcp, 8189/udp | video į vidų, video į išorę, video naršyklėje | jei naudojama |
| `CAT<N>_PORT`, `COT_UDP_PORT` ir kiti | sensoriaus duomenys | tas sensorius |

> Leiskite SSH prieš įjungdami ufw, kitaip prarasite prieigą.

```bash
sudo apt install -y ufw
sudo ufw allow from <ADMIN_NETWORK> to any port 22,443,1414 proto tcp
sudo ufw allow 7447/tcp
sudo ufw allow from <SENSOR_ADDRESS> to any port 50048 proto udp
sudo ufw enable
```

ufw nefiltruoja port'ų, kuriuos publikuoja Docker. Gateway'o konteineriai naudoja host'o tinklą, todėl ufw juos apima.
RHEL'e naudokite `firewall-cmd --permanent --add-port=...` ir `firewall-cmd --reload`.

## Ką prideda diegimas

| Elementas | Script'as | Poveikis |
|---|---|---|
| `efdi-start.service` | `scripts/install-boot-unit.sh` | Paleidžia išsaugotus servisus įjungiant host'ą, sustabdo išjungiant. `--print` parodo unit'ą |
| `efdi-logrotate.timer` | `scripts/install-logrotate.sh` | Kas valandą apkarpo didesnius nei 50 MB log'us, laiko 7 suspaustas kopijas. Jei `logrotate` nėra, jį įdiegia. `--print` |
| `efdi-crl-fetch.timer` | `scripts/install-crl-fetch.sh` | Tik su `EFDI_CRL_MIRRORS`; žr. žemiau |
| Grupė `efdi` (gid 10001) | `scripts/service-perms.sh` | Leidžia servisams skaityti console įrašytus failus. `--dry-run`, `--check` |
| mediamtx | `scripts/install-mediamtx.sh` | Video serveris, fiksuota versija ir kontrolinė suma |

## Sertifikatų atšaukimas (CRL)

1. `compose/.env` nustatykite `EFDI_CRL_MIRRORS` (CRL serverių URL). Į `EFDI_CRL_CAS` įrašykite savo CA sąrašą, į `EFDI_CRL_ROOT` savo root sertifikatą.
2. Paleiskite `scripts/install-crl-fetch.sh`. Jis kas valandą parsisiunčia, patikrina ir įrašo `${POD_STATE_DIR}/zenoh/tls/crl.pem`.
3. Vieną kartą Router settings puslapyje pritaikykite router'io config'ą. Tada router'is tikrina atšaukimą.

Patikra: `systemctl list-timers efdi-crl-fetch.timer`, `journalctl -u efdi-crl-fetch`.

## Unattended diegimas

Nustatykite `EFDI_INSTALL_UNATTENDED=1`. Tada kiekvienas klausimas ima environment kintamąjį tokiu pat vardu kaip jo reikšmė arba numatytąją reikšmę.
Trūkstant privalomos reikšmės, diegimas sustoja.

| Kintamasis | Reikšmės |
|---|---|
| `EFDI_INSTALL_ACTION` | `reinstall`, `reconfigure`, `cancel` |
| `EFDI_INSTALL_MODE` | `production`, `testing` |
| `EFDI_OVERLAY` | `netbird`, `tailscale`, `none` |
| `EFDI_INSTALL_CERTIFICATE` | `own`, `later` |
| `EFDI_INSTALL_CONNECT` | `yes`, `no` |
| `EFDI_INSTALL_YES` | `1` |

Paslaptys (`NETBIRD_SETUP_KEY`, `ZENOH_ADMIN_FIRST_PASS`) numatytųjų reikšmių neturi. Perduokite jas paleidimo metu ir nesaugokite faile.
