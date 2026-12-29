# 10. Sensoriaus ar protokolo pridėjimas

Pirmiausia peržiūrėkite [Sensorių sistemos prijungimą](08-integracijos.md#sensorių-sistemos-prijungimas-pagal-interfaceą): ASTERIX, SAPIENT, CoT, Link 16 per JREAP-C ir JSON sensoriams reikia tik nustatymų.

## 1. Pasirinkite rūšį

| Rūšis | Kada | Kur |
|---|---|---|
| Protokolas | dekoduojate wire formatą | `transformer/protocols/vendors/<vendor>/<name>.py` ir `<name>.route.json` |
| Bridge | jungiatės prie produkto ar paslaugos (API apklausa, gamintojo socket) | `compose/bridges/vendors/<vendor>/<name>_bridge.py` |

Protokolo modulis yra švarus: `decode(data, origin)` grąžina `[(record, hints)]`, `encode` yra tame pačiame faile. Jokio Zenoh, socket'ų, raktų ar environment. Route failas nurodo įvestį (raktą, `tcp_listen`, `tcp_connect`, `udp_listen`) ir išvestis. Paleidimas: `python3 transformer/main.py <route>`.

Apklausiantis bridge naudoja `PollBridge` iš `compose/protocols/vendors/random/poll_runner.py`: jūs duodate `fetch()` (`None` reiškia „nepavyko perskaityti“ ir nieko neištrina), `put` ir `retract`.

## 2. Įrašas ir schema

Judančiam objektui reikia `_ts`, `_src`, `uid`, `lat_deg`, `lon_deg`, pasirinktinai `speed_ms`, `heading_deg`, `geo_alt_m`, `callsign`. Tam tinka `NormalizedTrack` (`transformer/protocols/vendors/random/proto/normalized_track.proto`).

Naują `.proto` rašykite tik struktūrai, kuri netelpa (pvz., plotui), kataloge `transformer/protocols/vendors/random/proto/`. Tada paleiskite `scripts/generate-protobuf.sh`. Sugeneruoti failai nekomituojami.

## 3. Publikavimas

Taškus publikuokite su `publish_dual(session, topic, record, message_class)` iš `protocols.vendors.random.gateway`. Jis įrašo JSON, SAPIENT ir protobuf vaizdus ([13 dok.](13-eiliu-taksonomija.md)). Eilę duokite iki `entity`: `{domain}/{source}/{modality}/{affiliation}/{entity}`. TAK ir SitaWare išvestys prenumeruoja pačios.

Kiekvienas host, port, URL ir credential ateina iš environment kintamojo. Kiekvieną įrašykite į `compose/.env.example`.

## 4. Paslaugos registravimas

| Failas | Ką pridėti |
|---|---|
| `compose/services.list` | vieną eilutę: vardas, grupė, scenarijus, kryptis, žymos, aprašymas |
| `scripts/start.sh` | atvejį `launch()` funkcijoje (protokolui `_start <name> ../transformer/main.py <route>`) ir `svc_ready()` |

## 5. Testai

Pridėkite golden vector'ius: `transformer/tests/vectors/<route>/<case>.json` su `input` (arba `input_hex`), `origin` ir `expect` (įrašai; `[]` reiškia „ne track'as“). Pasirinktinai `env` ir `before_hex`. `transformer/tests/test_protocol_vectors.py` reikalauja vector'iaus kiekvienam route. `transformer/tests/vectors/SOURCES.md` pažymi vector'ius iš viešos specifikacijos ir iš dabartinės išvesties.

| Įrankis | Ką rodo |
|---|---|
| `transformer/tools/loss-matrix.py [--detail]` | kiek dekoduotų laukų pasiekia kiekvieną išvestį |
| `transformer/tools/field-report.py` | kokius laukus duoda protokolas ir kurių SAPIENT vaizdas neperneša |
| `transformer/tools/asterix-cross-check.py` | ASTERIX vertes palygina su `asterix_decoder` paketu |
| `transformer/tools/asterix-spec-vectors.py --specs <dir> --write` | vector'iai iš ASTERIX specifikacijų failų |

Route su neviešu formatu nustato `"distribution": "controlled"`. Build'as su `EFDI_MAX_DISTRIBUTION=public` jo neįkelia.

`transformer/` yra git submodule'is: repozitorija [transformer](https://github.com/lk-risb/transformer), kurią naudoja ir EFDI-Edge bei EFDI-Allies. Protokolą keiskite ir išleiskite ten, o `tools/release.sh` paims naują versiją. Jei pakeitimą norite pirma išbandyti čia, taisykite jį kataloge `transformer/` ir commit'ą darykite iš to katalogo.

Kiti bendri failai turi būti vienodi EFDI-Edge ir EFDI-Allies (`tools/check-shared.sh`, `tools/sync-shared.sh --apply`).

```bash
./scripts/start.sh --service <name>
```

Tada patikrinkite raktą Live traffic puslapyje ir objektą TAK ar SitaWare žemėlapyje.

## 6. Simbolis žemėlapyje ir dokumentacija

Jei jūsų affiliation ir entity neatitinka jokios taisyklės, pridėkite CoT tipą į `_TOPIC_COT` faile `transformer/layers/vendors/tak/tak_layer.py` ir simbolį į `_TOPIC_SIDC` faile `transformer/layers/vendors/sitaware/sitaware_layer.py`. Be taisyklės ta išvestis track'ą atmeta.

Nustatymus įrašykite į [08 dok.](08-integracijos.md).
