# 01 — Architektūra

## Duomenų kelias

```mermaid
flowchart LR
  S[Sensoriai, feed'ai, edge router'iai] --> B[Bridge'ai ir decoder'iai]
  C[TAK Server, SitaWare] --> I[C2 įėjimai]
  B --> Z((Zenoh router'is))
  I --> Z
  Z --> L[Layer'iai]
  L --> C
  Z <-->|mTLS| U[Kiti Zenoh router'iai]
```

1. Šaltinis siunčia duomenis. Bridge'as arba edge router'is juos publikuoja Zenoh'e.
2. Decoder'is paverčia juos į track'ą: pozicija, laikas, tapatybė, priklausomybė ir šaltinis.
3. Decoder'is publikuoja track'ą po raktu, kuris jį aprašo ([13](13-eiliu-taksonomija.md)).
4. Layer'is nupiešia track'ą, o jo bridge'as siunčia jį į TAK Server arba SitaWare.
5. C2 įėjimai grąžina TAK ir SitaWare track'us į Zenoh. Loop apsaugos stabdo aidus.

## Pavadinimai

| Pavadinimas | Reikšmė |
|---|---|
| bridge | Procesas, kuris jungiasi: prie sensoriaus, feed'o, C2 sistemos |
| layer | Kodas, kuris iš track'ų daro C2 objektus |
| protocol | Grynas decode ir encode kodas be tinklo įvesties ir išvesties |
| route | `.route.json` failas šalia protocol'o: jo įėjimas ir išėjimas |

## Kas kur veikia

| Kur | Kas |
|---|---|
| Konteineriai (`compose/docker-compose.yml`) | `zenoh-router`, `zenoh-admin`, `zenoh-admin-db` (PostgreSQL), `zenoh-admin-proxy` (Caddy) |
| Host'o procesai | Visi bridge'ai, decoder'iai ir layer'iai, juos paleidžia `scripts/start.sh` |

- Kiekvienas host'o procesas turi PID failą `${POD_STATE_DIR}/.pids/` ir log'ą `${POD_STATE_DIR}/logs/`.
- `supervisor` paleidžia iš naujo nulūžusį procesą. Sustabdytas servisas lieka sustabdytas.
- Host'o procesai jungiasi prie `ZENOH_LOCAL_ENDPOINT`: paprastas TCP per loopback. Niekada neatverkite šio port'o į tinklą.
- Console neturi prieigos prie Docker. Ji prašo host'o proceso `admin-control`.
- `scripts/confine.sh` paleidžia servisus be Docker, `sudo` ir paslapčių ([05](05-paleidimas-ir-eksploatacija.md)).

## Router'is

| Tema | Faktas |
|---|---|
| Image | `efdi-zenoh-router:1.10.2-pq-crl-acl-3`: zenohd 1.10.2 su patch'ais iš `compose/zenoh-router/patches/` |
| Raktų apsikeitimas | Pirma siūlo hibridines post-quantum grupes (X25519MLKEM768), kitaip naudoja X25519. Sertifikatai yra ECDSA X.509 |
| Atšaukimas | Kai nustatytas `EFDI_CRL_MIRRORS`, router'is atmeta atšauktus sertifikatus ([03](03-diegimas-ir-paruosimas.md)) |
| Prieigos taisyklės | Sertifikato vardas lemia, ką router'is gali skaityti ir rašyti. Taisykles daro Router settings puslapis ([12](12-zenoh-admin-valdymo-skydas.md)) |
| Draudimo taisyklės | Įrašas, kuris paliečia uždraustą raktą, atmetamas, taip pat ir wildcard įrašas |
| Kliento biblioteka | Python `eclipse-zenoh==1.9.0`. Laikykitės šios versijos |

Router'is jungiasi prie upstream router'ių (`ZENOH_FABRIC_ENDPOINTS`) per mTLS. Edge router'iai jungiasi prie gateway'o.

## Track'o vaizdai

Vienas taško track'as turi tris vaizdus. Plotai ir linijos turi tik JSON.

| Vaizdas | Rakto galas | Formatas |
|---|---|---|
| JSON (darbinis vaizdas) | `…/{id}/tracks/v1` | JSON |
| SAPIENT | `…/{id}/sapient/tracks/v1` | BSI Flex 335 v2 protobuf |
| Protobuf | `…/{id}/proto/tracks/v1` | protobuf, message vardas yra Zenoh encoding'e |

Oro track'ai gali turėti ir ASTERIX CAT-062 vaizdą. Raw vaizdas yra ten, kur saugomi originalūs baitai.
Rakto vardus sudaro `transformer/protocols/vendors/random/track_views.py`.

## Transformer

`transformer/` turi engine (`engine.py`, `main.py`), protocol'us, route'us ir TAK bei SitaWare piešimo kodą.
EFDI-Edge ir EFDI-Allies naudoja tuos pačius failus. `tools/check-shared.sh` randa skirtumus. `tools/sync-shared.sh --apply` juos nukopijuoja.
Tik gateway'ui skirtos patikros (dublikatai, aidai, perdavimo taisyklės) yra `compose/protocols/`.

## Kodo pavyzdžiai

`examples/` turi mažas publikavimo ir prenumeratos programas. Jos rodo pristatymo patikrą, save aprašantį encoding'ą, subscriber'į, kuris po ryšio
trūkio pasiveja duomenis, publisher'į su cache ir liveliness presence. Router'io endpoint'ą ir sertifikatus nustatykite taip, kaip nurodyta failo antraštėje.
