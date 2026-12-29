# 13. Eilių taksonomija

## Raktas

```
{prefix}/{pod}/{domain}/{source}/{modality}/{affiliation}/{entity}/{type}/{id}[/{view}]/tracks/v1
```

```
xx/org/gateway1/air/partner-adsb/adsb/civ/aircraft/b738/ly-abc/tracks/v1
xx/org/gateway1/air/010-042/radar/unknown/aircraft/unknown/cat48-010-042-4211/sapient/tracks/v1
```

| Segmentas | Reikšmė | Vertės |
|---|---|---|
| `prefix` | organizacijos prefiksas (`NAMESPACE_PREFIX`) | `xx/org` |
| `pod` | publikuojantis pod'as (`PARTNER_NAMESPACE`) | `gateway1` |
| `domain` | fizinė sritis | `air`, `land`, `sea`, `space`, `env` |
| `source` | kas pamatė: sensorius arba feed'as | `010-042`, `partner-adsb` |
| `modality` | kaip pamatyta | žr. žemiau |
| `affiliation` | priklausomybė | `civ`, `mil`, `friendly`, `hostile`, `neutral`, `unknown` |
| `entity` | objekto rūšis | `aircraft`, `uav`, `vessel`, `person`, `vehicle`, `unit`, `sensor` |
| `type` | konkretus tipas; `unknown`, jei sensorius negali žinoti | `b738` |
| `id` | pastovi tapatybė | pirmas iš `registration`, `icao24`, `mmsi`, `uid`, `callsign`, `track_num`, `track_number`, `radar_id`, `object_id` |

Publikuojami track'ų raktai visada baigiasi `/tracks/v1`. C2 layer'iai ir federacija prenumeruoja pagal šią galūnę. Raktą sudaro `semantic_topic()` faile `transformer/protocols/vendors/random/track_views.py`: publisher'is duoda dalį iki `entity`, funkcija prideda `type` ir `id`.

## Vaizdai

| Raktas | Turinys | Encoding |
|---|---|---|
| `…/{id}/tracks/v1` | plokščias JSON, darbinis vaizdas | `application/json` |
| `…/{id}/sapient/tracks/v1` | BSI Flex 335 v2 `SapientMessage` | `application/protobuf;…SapientMessage` |
| `…/{id}/proto/tracks/v1` | protokolo protobuf, visos detalės | `application/protobuf;<Message.full_name>` |
| `…/{id}/asterix/tracks/v1` | tik oro track'ai, ASTERIX CAT 062: pozicija, aukštis, laikas, greitis, šaukinys, squawk, track'o numeris (iki 4095); be uid, affiliation ir source. `EFDI_ASTERIX_VIEW=0` išjungia; `ASTERIX_OUT_SAC`, `ASTERIX_OUT_SIC` nustato šaltinį | `application/octet-stream` |
| `…/{id}/raw/tracks/v1` | pradiniai baitai `RawEnvelope` viduje | `application/protobuf;…RawEnvelope` |

## Source ir modality

`source` sako, kas pranešė. Du feed'ai ar du radarai turi likti atskiri. `modality` sako, kaip pamatyta: pagal tai filtruoja C2 vartotojas. ASTERIX atveju source yra `{SAC:03d}-{SIC:03d}` iš kiekvieno įrašo.

Modality vertės seka SAPIENT `NodeType` (`radar`, `lidar`, `camera`, `seismic`, `acoustic`, `passive_rf`, `human` ir kitos), papildomai `adsb`, `mlat`, `c2`, `telemetry`, `fused`, `unknown`.

| ASTERIX kategorija | modality |
|---|---|
| CAT-010, 034, 048 | `radar` |
| CAT-021 | `adsb` |
| CAT-020 | `mlat` |
| CAT-062 | `fused` |

Atėjusio SAPIENT node'o `NodeType` nustato jo modality.

## Kitos raktų šeimos

| Raktas | Reikšmė |
|---|---|
| `{prefix}/{pod}/_meta/alive/<service>` | veikiančio feed'o liveliness token'as; topologijos žemėlapyje nupiešia pod'ą kaip node'ą (`compose/control/presence.py`) |
| `{prefix}/{pod}/@topology` | gateway'o topologijos faktas |

## Prenumerata

| Key expression | Ką gaunate |
|---|---|
| `**/air/**` | viską ore |
| `**/radar/**` | viską, ką pamatė radaras |
| `**/010-042/**` | vieną radarą |
| `**/hostile/**` | priešiškus kontaktus |
| `…/{id}/sapient/tracks/v1` | vieną objektą, SAPIENT |
| `**/sapient/tracks/v1` | visus objektus, SAPIENT |

Galinis `/**` apima ir `tracks/v1` galūnę. Radaras pats save pavadina, todėl source segmente rašykite `*` (`…/air/*/radar/**`).

## Ribos

- Jei track'o `type` sužinomas vėliau, jis persikelia į naują raktą.
- Kiekvienam objektui yra atskiras raktas, todėl storage laiko po vieną paskutinę vertę objektui.
- Prenumerata pagal modality gali pagauti jūsų pačių išvestį. `fusion` atmeta savo prefiksą.

Router'io ACL laiko duomenų raktus po `${DATA_TOPIC_ROOT}/**`.
