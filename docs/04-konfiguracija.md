# 04 — Konfigūracija

Nustatymai yra `compose/.env` (šablonas: `compose/.env.example`). Daugumą keičia console ([12](12-zenoh-admin-valdymo-skydas.md)).
Niekada nedėkite `.env` į git. `start.sh` išvardija klaidingas reikšmes (`EFDI_CONFIG_STRICT=1` sustabdo paleidimą).

## Pagrindiniai nustatymai

| Nustatymas | Reikšmė |
|---|---|
| `POD_STATE_DIR` | Log'ai, PID failai, router'io config'as ir sertifikatai |
| `BUNDLE_DIR` | Sertifikatų aplankas |
| `EFDI_DB_DATA_DIR` | Console duomenų bazė, numatytoji `<POD_STATE_DIR>/zenoh-admin/postgres` |
| `PARTNER_NAMESPACE`, `NAMESPACE_PREFIX` | Šio gateway'o Zenoh raktų šaknis, nustatoma Router settings puslapyje |
| `ZENOH_LOCAL_ENDPOINT` | Vietinis router'is host'o procesams, numatytasis `tcp/127.0.0.1:7448` |
| `EFDI_OVERLAY` | `netbird`, `tailscale` arba `none` |
| `EFDI_DISABLED_SERVICES` | Niekada nepaleidžiami servisai, atskirti tarpais arba kableliais |

## ASTERIX

| Nustatymas | Reikšmė |
|---|---|
| `CAT<N>_PORT` | N kategorijos decoder'io port'as. UDP arba TCP su `CAT<N>_TCP=1` |
| `CAT62_HOST`, `CAT62_UDP=1` | CAT-062 per TCP prisijungimą arba UDP |
| `ASTERIX_ZENOH_UPSTREAM_ENDPOINT`, `ASTERIX_ZENOH_UPSTREAM_ROOT` | Skaityti raw ASTERIX iš kitų router'ių. Skaitomi visi sąrašo **Edge routers** router'iai; šaknis prideda kitus, per kablelį |
| `ASTERIX_CATEGORIES` | Iš tų router'ių skaitomos kategorijos, numatytosios `34,48` |
| `CAT34_RADAR_LAT`, `CAT34_RADAR_LON` | Radaro pozicija, kai feed'as jos nesiunčia (tik vienas radaras). Gyva CAT-034 pozicija viršesnė |
| `CAT34_RADAR_NAME`, `CAT34_RADAR_RANGE_M` | Žymeklio vardas ir didžiausias nuotolis |

Port'ą, transportą ir kategorijos leidimą patikrinkite sensoriaus sąsajos dokumente.
Be radaro pozicijos radaro vietos žymeklis nepiešiamas. `python3 tools/asterix_probe.py --port <port>` parodo, kas ateina į UDP port'ą.

## Duomenų bazės diskas

`EFDI_DB_DATA_DIR` laikykite vietiniame diske. Tinklo ar FUSE failų sistema (pavyzdžiui, JuiceFS) sugadina duomenų bazės patvarumą.
`install.sh` ir `update.sh` tokią atmeta. Jei `POD_STATE_DIR` yra prijungtoje failų sistemoje, nustatykite, kad Docker startuotų po prijungimo.
