# 05 — Eksploatacija

## Paleidimas ir stabdymas

```bash
./scripts/start.sh                    # meniu; atkuria paskutinį pasirinkimą, paleidžia po 5 s ('c' jį keičia)
./scripts/start.sh --check-all        # kurie servisai paruošti ar blokuoti
./scripts/start.sh --service <name>   # paleisti vieną servisą
./scripts/start.sh --restore          # paleisti išsaugotą pasirinkimą be klausimų
./scripts/stop.sh                     # sustabdyti viską
./scripts/stop.sh native              # sustabdyti host'o procesus, konteinerius palikti
```

Console taip pat paleidžia, stabdo ir perkrauna servisus bei rodo jų log'us (Runtime Control puslapis).

## Patikra

```bash
./scripts/health.sh                   # sutaisyti ir patikrinti veikiantį gateway'ų
POD_STATE_DIR=$(grep '^POD_STATE_DIR=' compose/.env | cut -d= -f2-)
ls "$POD_STATE_DIR"/.pids/            # veikiantys servisai
tail -f "$POD_STATE_DIR"/logs/<service>.log
docker compose -f compose/docker-compose.yml ps
tests/c2_preflight.sh                 # TAK ir SitaWare kryptys
```

Terminale `health.sh` taip pat siūlo pakeisti administratoriaus slaptažodį, perkrauti konteinerį ir patikrinti būsenos failus.
Programuotojai kodą tikrina su `tools/check.sh`. Gedimai: [11](11-dazniausios-problemos.md).

`GET /api/metrics` grąžina Prometheus tekstą (naudokite tik skaitymo teisę turinčio naudotojo token'ą).

## Atnaujinimas

```bash
./scripts/update.sh                   # naujausias šakos commit'as; paklausia prieš taikydamas
./scripts/update.sh --to <tag>        # pasirašytas release tag'as
./scripts/update.sh --rollback        # versija prieš paskutinį atnaujinimą
./scripts/update.sh --os              # kodas, tada OS paketai
./scripts/update.sh --os-only         # tik OS paketai
```

Pabaigoje script'as patikrina, ar veikia visi pasirinkti servisai, taip pat kiekvienas radaro imtuvas. Pasirinktas servisas be savo nustatymų neskaičiuojamas. Laukia minutę, tada išvardija neveikiančius, ir atnaujinimas nepavyksta.

- `--yes` (arba `EFDI_UPDATE_YES=1`) praleidžia klausimą.
- Tag'ui reikia pasirašytojų failo (`EFDI_ALLOWED_SIGNERS` arba console) ir vieno iš jo raktų parašo.
- Jei naujos versijos konteineriai, router'is ar servisai neveikia, atnaujinimas pats grįžta prie ankstesnės versijos ir baigia su klaida.
  Jei ką nors randa tik patikra pabaigoje, nauja versija lieka.
- Tag'as su kita istorija (kita tos pačios programos repozitorija) priimamas tik tada, kai jo failai tokie patys kaip čia. Tada remote adresas tampa viešosios repozitorijos adresu.
- Rollback grąžina tik kodą, ne duomenis. Pirma pasidarykite atsarginę kopiją. Git serverio jam nereikia.
- Image'ai sukuriami dar veikiant senosioms tarnyboms. Jos sustoja tik trumpam, kol persileidžia.
- Script'as niekada neperkrauna host'o. Jis praneša, kai perkrauti reikia.
- Console gali paskelbti release'ą. Tada gateway'as atsinaujina pats per `GATEWAY_UPDATE_WINDOW` (numatytasis `02:00-05:00`) ([12](12-zenoh-admin-valdymo-skydas.md)).

### Atnaujinimas iš privačios repozitorijos

Script'as paklausia naudotojo vardo ir tik skaitymo access token'o ir laiko juos tik atmintyje. Niekada nedėkite token'o į remote URL.

Programa kataloge `transformer/` atsiunčiama iš GitHub, prisijungti nereikia. Jei jos atsiųsti nepavyksta, atnaujinimas sustoja dar nieko neišjungęs, ir gateway'as lieka savo versijoje. Jei host'as nepasiekia GitHub, vieną kartą nurodykite savo mirror'ą:

```bash
git config --global url."https://git.example.org/efdi/transformer.git".insteadOf https://github.com/lk-risb/transformer.git
```

`scripts/reinstall.sh` pašalina vietinius image'us ir konteinerius ir sukuria juos iš naujo. Sertifikatai ir duomenys lieka.

## Atsarginės kopijos

```bash
./scripts/backup.sh                   # šifruotas archyvas
./scripts/backup.sh list
./scripts/backup.sh restore <archive>
```

Archyve yra privatūs raktai, todėl jis šifruotas. Be passphrase'o jis nenaudingas; laikykite passphrase'ą ne šiame host'e.
Į jį nepatenka log'ai, gyvi duomenų bazės failai (yra jos dump'as) ir radarų pozicijos.
Nustatymai: `BACKUP_DIR`, `BACKUP_KEEP` (14), `BACKUP_SCP`, `BACKUP_SCP_KEY`, `BACKUP_PASSPHRASE_FILE`, `BACKUP_YES`.

## Pranešimai

Servisas `ntfy-alerts` startuoja, kai nustatytas `NTFY_URL`. Jis praneša apie tylintį edge router'į, besibaigiantį policy signer ir pilną diską.
Naudokite savo ntfy serverį. Viešam `ntfy.sh` reikia `NTFY_ALLOW_PUBLIC=1`, paprastam HTTP reikia `NTFY_ALLOW_HTTP=1`.
Nustatymai: `NTFY_TOKEN`, `NTFY_TOPIC` (`EFDI`), `NTFY_EDGE_GRACE_S`, `NTFY_SIGNER_DAYS`, `NTFY_DISK_PCT`, `NTFY_MAX_EDGE_ALERTS`.
`health.sh` įspėja, kai pranešimų nepavyksta pristatyti.

## Duomenų kiekis

Dashboard rodo tinklo, disko ir payload kiekį bei kiekvieną feed'ą lyginant su įprastu jo greičiu (`GET /api/data-volume?days=N`).
`LOW` arba `SILENT` reiškia, kad feed'as sustojo ar sulėtėjo.

## Servisų izoliacija

Servisų naudotojas yra `docker` grupėje, o tai prilygsta root. Todėl `scripts/confine.sh` paleidžia kiekvieną servisą be Docker, `sudo`
ir admin paslapčių, su tik skaitymui atvertu disku. `admin-control`, `supervisor`, `router-watchdog` ir sertifikatų atnaujinimo servisai neizoliuoti.
Servisą, kuris rašo naują būsenos failą, reikia įrašyti į `scripts/confine.sh`.

## Release'ai

```bash
tools/release.sh [major|minor|patch] [--yes] [--dry-run]
```

Vykdykite prižiūrėtojo kompiuteryje, švarioje `main` šakoje su SSH pasirašymo raktu. Jis vykdo visus testus (praleistas testas jį sustabdo),
pasirašo tag'ą, jį išsiunčia ir išveda eilutę pasirašytojų failui. Po release'o paleiskite `tools/schema-baseline.py` ir padarykite rezultato commit'ą.

## Priklausomybės

- `compose/requirements.lock` fiksuoja Python paketus su hash'ais. Pakeitę priklausomybę, paleiskite `tools/relock.sh`.
