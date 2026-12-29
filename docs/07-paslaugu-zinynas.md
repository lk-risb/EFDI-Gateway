# 07 — Servisų žinynas

Šiuos servisus paleidžia `scripts/start.sh`. `./scripts/start.sh --check-all` parodo, ko kiekvienam reikia.

## Infrastruktūra

| Servisas | Funkcija |
|---|---|
| `zenoh` | Zenoh router'io konteineris |
| `admin-control` | Console host'o agent'as |
| `cert-renewer`, `swarm-cert-renewer` | Atnaujina gateway'o ir uplink sertifikatus |
| `supervisor` | Iš naujo paleidžia nulūžusius servisus |
| `presence` | Liveliness token'as kiekvienam veikiančiam servisui (`{root}/_meta/alive/<service>`) |
| `router-watchdog` | Perkrauna router'į, kuris nepriima klientų (`ROUTER_WATCHDOG=0` išjungia) |
| `ntfy-alerts` | Pranešimai į jūsų ntfy serverį (`NTFY_URL`) |

## Atvirų duomenų šaltiniai

| Servisas | Šaltinis ir rezultatas |
|---|---|
| `meteolt` | meteo.lt orų stotys |
| `dangausakis` | dangausakis.lt regionų pavojai ir zonos, ADS-B orlaiviai, NEPTUN dronų ir raketų grėsmės, sausumos sienos ir pakrantės iš OpenStreetMap ir geoBoundaries |
| `deepstate` | deepstatemap.live vienetų ir puolimo žymekliai, kas valandą |
| `mapa` | mapa.ua oro grėsmių pranešimai su pėdsako linijomis |
| `dronestrikemap` | dronestrikemap.com smūgių vietos ir oro pavojaus regionai |
| `geoconfirmed` | geoconfirmed.org paskutinių dienų konflikto įvykiai |
| `dronuradaras` | dronuradaras.lt akustiniai sensoriai ir aptikimai |

Nustatymai: `DANGAUSAKIS_BORDERS`, `DANGAUSAKIS_COAST`, `DANGAUSAKIS_REGION_SPLIT`, `DANGAUSAKIS_BORDER_REFRESH_S`, `DEEPSTATE_POLL_S`, `DEEPSTATE_MARKERS`; daugiau `compose/.env.example`.
Tai savanorių ar vieši šaltiniai, ne radarai. Laikykitės jų licencijų ir nurodykite šaltinį.

## Sensorių įėjimai

| Servisas | Funkcija |
|---|---|
| `asterix` | Po decoder'į kiekvienai ASTERIX kategorijai (`CAT<N>_PORT` arba raw kadrai iš kito router'io) |
| `sapient-raw`, `sapient` | SAPIENT (BSI Flex 335) socket'as ir decoder'is |
| `stanag4586-raw`, `stanag4586` | STANAG 4586 UAV duomenys. `STANAG4586_HOST`, `STANAG4586_PORT`. Išjungta, kol nėra `STANAG4586_PROFILE=legacy_ed3_approx`; šį formatą patikrinkite pagal savo sąsajos dokumentą |
| `stanag4609-raw`, `stanag4609` | SRT video su KLV metaduomenimis į track'us |
| `stanag5516-raw`, `stanag5516` | Link 16 per JREAP-C; siuntėjai `STANAG5516_ALLOW` |
| `cot-in` | CoT XML iš sensorių: `COT_UDP_PORT`, `COT_TCP_PORT`, siuntėjai `COT_ALLOW` |
| `mqtt-raw`, `mqtt` | MQTT broker'is į Zenoh, tada JSON į track'us |
| `nffi`, `ffi` | NFFI ir FFI XML į savų pajėgų track'us |
| `cap` | CAP 1.2 pavojaus pranešimai |
| `sensor-health`, `mission-route` | Sensorių būsena; UAV maršrutai ir koridoriai |
| `generic_json`, `geojson`, `camera_sites` | JSON su pozicija, GeoJSON taškai, kamerų aptikimai |

`*-raw` servisai publikuoja baitus po `…/raw/…`. Decoder'is juos skaito iš Zenoh. Prijungimo detalės: [08](08-integracijos.md).

## C2

| Servisas | Funkcija |
|---|---|
| `tak_layer` | Track'ai į TAK Server. Perduodami `EDGE_RAW_ROOTS` edge'ų raw CoT ir NVG (tuščia = nieko), riba kiekvienam edge'ui `EDGE_RAW_RATE_PER_S` |
| `tak-bridge` | TAK Server į track'us |
| `tak_alert_layer` | Akustiniai aptikimai ir oro pavojai kaip TAK GeoChat (`TAK_ALERT_CHAT_COUNTRIES`) |
| `sitaware_layer` | NVG feed'as, kurį skaito SitaWare |
| `sitaware-nvg-bridge` | Skaito SitaWare NVG export'ą |
| `nffi_layer`, `ffi_layer` | TAK naudotojai kaip pajėgų track'ai į SitaWare |
| `nffi-bridge`, `ffi-bridge` | Pajėgų track'ai iš C2 sistemos |

## Track'ai, relay ir video

| Servisas | Funkcija |
|---|---|
| `track-fusion` | Sujungia vieno objekto kopijas, radarų track'ams suteikia vardus iš ADS-B |
| `relay-bridge` | Deda kitų organizacijų duomenis po `peer-<name>` šaknimis ir siunčia joms jūsų track'us |
| `translated-ingest` | Priima track'us, kuriuos jau iššifravo edge router'is (Router settings puslapis, **Edge routers**) |
| `mediamtx` | Video: RTMP į vidų, RTSP ir naršyklė į išorę |
| `video-autodetect` | Randa H.264, H.265 ar MJPEG bet kuriame rakte ir parodo video sienoje |
| `video-zenoh-bridge` | Video iš vieno Zenoh rakto į mediamtx |
| `video-klv` | Rodo KLV reikšmes video plytelėje |

## Fusion nustatymai

Pagal poziciją sujungiami tik ASTERIX radarų track'ai. Transponder vardui reikia to paties ICAO adreso arba unikalaus squawk. Du vieno objekto žymekliai geriau už klaidingą sujungimą.

| Nustatymas | Numatyta | Reikšmė |
|---|---|---|
| `FUSION_CROSS_SOURCE` | `1` | `0` išjungia jungimą pagal poziciją |
| `FUSION_CE_SOURCES` | | Šaltinio pozicijos paklaida metrais: `radar-x=150,radar-y=60` |
| `FUSION_CE_AIR_M`, `FUSION_CE_SURFACE_M` | `50`, `10` | Paklaida kitiems šaltiniams |
| `FUSION_MERGE_AIR_M`, `FUSION_MERGE_SURFACE_M` | `1500`, `150` | Toliau viena nuo kitos niekada nėra vienas objektas |
| `FUSION_MERGE_ALT_M` | `300` | Tas pats aukščiui |
| `FUSION_MERGE_CONFIRM_S`, `FUSION_MERGE_CONFIRM_N` | `5`, `2` | Laikas ir pranešimų skaičius prieš sujungiant |
| `FUSION_MERGE_AMBIGUITY` | `2.0` | Didesnė reikšmė jungia rečiau |
| `FUSION_MERGE_MAX_AGE_S`, `FUSION_MAX_AGE_S` | `30`, `60` | Kada pamirštama kopija; didžiausias ADS-B vardo amžius |
| `FUSION_NEPTUN_MIN_NM`, `FUSION_NEPTUN_MAX_NM` | `1.0`, `5.0` | Atstumas NEPTUN pastabai |
| `FUSION_STRIKE_M` | `100` | Sujungia dviejų šaltinių smūgių žymeklius |

## Video

| Kryptis | Protokolas | Port'as |
|---|---|---|
| Į vidų | RTMP | 1935 |
| Į išorę | RTSP (TCP) | 8554 |
| Į išorę | WebRTC per console | 8189/udp |

- Publikavimui reikia slaptažodžio: `rtmp://<gateway>:1935/<path>?user=efdi-pub&pass=<MEDIAMTX_PUBLISH_PASS>`. Skaitymas atviras.
- Įrašas: 1 minutės segmentai, laikoma 10 minučių.
- `STANAG4609_VIDEO_RELAY_ENABLE=1` siunčia STANAG 4609 video ir į mediamtx (`STANAG4609_VIDEO_PATH`).
- `video-autodetect` reikia `ffmpeg`. Jis konvertuoja H.265 ir MJPEG į H.264. Ribos: `VIDEO_AUTODETECT_MAX`, `VIDEO_AUTODETECT_MAX_CONVERT`, `VIDEO_AUTODETECT_IDLE_S`.
