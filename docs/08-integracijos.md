# 08. Integracijos

## Integracijos

| Katalogas | Kas jame |
|---|---|
| `compose/bridges/` | programos, kurios apklausia produktą ar paslaugą arba prie jų jungiasi |
| `transformer/` | protokolų decoder'iai ir encoder'iai, po vieną route failą; TAK ir SitaWare išvaizdos layer'iai |
| `compose/layers/` | SitaWare NFFI/FFI ir TAK perspėjimų layer'iai |

Publikuotas track'as TAK'e ir SitaWare atsiranda pats. Nustatykite vertes konsolėje (Integration settings) arba faile `compose/.env`, tada pasirinkite paslaugą `./scripts/start.sh`. Kiekvienos paslaugos log'as yra Logs puslapyje. Naują sensorių pridėkite pagal [10 dok.](10-naujo-sensoriaus-pridejimas.md).

## Sensorių įvestys

### Sensorių sistemos prijungimas (pagal interface'ą)

Paklauskite, kokį interface'ą ir leidimą sistema siunčia, ir įrašykite tikros išvesties pavyzdį.

| Interface'as | Įvestis | Nustatymai | Pastaba |
|---|---|---|---|
| ASTERIX per UDP arba TCP | gateway'o listener'is kiekvienai kategorijai arba edge router'is | `CAT<N>_PORT`, `CAT<N>_TCP=1`, `CAT<N>_BIND`, `CAT<N>_ALLOW` | kiekvienam šaltiniui duokite unikalų SAC/SIC; kol `CAT<N>_ALLOW` nenurodo siuntėjų, listener'is skaito tik loopback |
| SAPIENT (BSI Flex 335) | paslauga `sapient`: sensoriai prisijungia patys arba pod'as jungiasi prie vieno | `SAPIENT_LISTEN_PORT`, `SAPIENT_BIND`, `SAPIENT_ALLOW_PEER` arba `SAPIENT_HOST`, `SAPIENT_PORT` (7001) | status pranešimas publikuoja paties sensoriaus poziciją kaip žymeklį |
| CoT XML | paslauga `cot-in` | `COT_UDP_PORT` arba `COT_TCP_PORT`, `COT_BIND`, `COT_ALLOW`, `COT_TIMEOUT_S` | tik XML, ne binary TAK protokolas |
| Link 16 per JREAP-C | paslauga `stanag5516`, UDP | `STANAG5516_PORT` (3010), `STANAG5516_BIND`, `STANAG5516_ALLOW` | kol nėra `STANAG5516_ALLOW`, tik loopback; header'is ir J-series išdėstymas nepatikrinti pagal standartus |
| Aaronia AARTOS | edge router'is tame pačiame kompiuteryje | gateway'uje nieko | žr. AARTOS žemiau |
| JSON, GeoJSON, MQTT | `generic_json`, `geojson`, `mqtt` | raktai `raw/ingest/<source>` | žr. JSON žemiau |

- TCP listener'is vienu metu aptarnauja iki 32 sensorių. UDP listener'is skaito visus leidžiamus siuntėjus.
- Allow sąrašo įrašas gali turėti vardą: `COT_ALLOW=sensor-a=192.0.2.10,site-b=198.51.100.0/24`. CoT atveju vardas tampa `_src` (`cot:sensor-a`) ir kiekvieno uid pradžia. Sensorius be vardo yra `cot-in`.
- CoT sensorius siųskite į `cot-in`, niekada į edge router'io UDP dump port'ą. Iš ten CoT keliauja į TAK ir SitaWare nepakeistas, be vardo ir release rule'ų.
- Įrašymas: `scripts/capture-radar-udp.sh any <file>.pcap` (UDP), `tcpdump -i any -w <file>.pcap tcp port <port>` (TCP).

### ASTERIX

Kiekviena kategorija yra vienas route (`cat<N>` faile `transformer/protocols/vendors/asterix/cat.route.json`), paleidžiamas kaip `transformer/main.py cat<N>@zenoh|udp_listen|tcp_listen`. Kategorijos: 1, 2, 4, 7, 8, 9, 10, 11, 15, 16, 17, 18, 19, 20, 21, 23, 25, 32, 33, 34, 48, 61, 62, 63, 65, 129, 150, 151, 152, 153, 204, 205, 237, 238, 239, 240, 244, 247, 253. ASTERIX port'ų numerių neapibrėžia: juos pasirenkate jūs. Pirma patikrinkite siuntėjo leidimą ir UAP.

| Kategorija | Turinys | Leidimas |
|---|---|---|
| 001, 048 | monoradaro plot'ai ir track'ai | 1.4, 1.32 |
| 002, 034 | radaro tarnybiniai pranešimai | 1.2, 1.29 |
| 004 | safety net perspėjimai | 1.13 |
| 008, 009 | orai | 1.3, 2.1 |
| 010, 011 | aerodromo paviršius, A-SMGCS track'ai | 1.1, 1.3 |
| 015, 016 | nekooperuojantis stebėjimas, jo konfigūracija | 1.2, 1.0 |
| 019, 020 | multilateration statusas, pranešimai | 1.3, 1.11 |
| 021, 023, 033 | ADS-B pranešimai, antžeminės stoties pranešimai, FAA ADS-B pranešimai | 2.7, 1.3, 1.1 |
| 062, 063, 065 | sistemos track'ai, sensorių statusas, paslaugos statusas | 1.21, 1.7, 1.6 |
| 129 | dronų identifikavimas (remote ID): serijos numeris, pozicija, aukštis | 1.2 |
| 204 | atpažintas oro vaizdas (RAP): track'ai su puse | 1.0 |
| 240 | radaro video (ne žemėlapio feed'as) | 1.3 |

Dekoduojamos ir kitos kategorijos: 007, 017, 018, 025, 032, 061, 150–153, 205, 237, 238, 239, 244 (sugalvotas testinis eismas, piešiamas kaip `SIM`), 247, 253.
Kategorijos 061, 151–153, 237–239 ir 253 yra pranešimai: jos išeina tik JSON pavidalu, žemėlapiai jų nepiešia.

| Reikia | Nustatykite |
|---|---|
| Susieti polar ar cartesian pranešimus su koordinatėmis | `CAT1_RADAR_LAT/LON`, `CAT7_RADAR_LAT/LON`, `CAT<N>_SITE_LAT/LON` (10, 11, 15, 18, 205), `CAT48_RADAR_LAT/LON` |
| Radaro duomenis CAT-34 | pirmenybė gyvam I034/120; kitaip `CAT34_RADAR_LAT/LON`, `CAT34_RADAR_NAME`, `CAT34_RADAR_RANGE_M`, `CAT34_RADAR_PASSIVE=1` |
| Civiliniai radarai (piešiami neutraliai) | `ASTERIX_CIVIL_RADARS` (`SAC-SIC` sąrašas) |
| Frame'ai iš kito Zenoh router'io | `ASTERIX_ZENOH_UPSTREAM_ENDPOINT`, `ASTERIX_ZENOH_UPSTREAM_ROOT` (sąrašas per kablelį; **Edge routers** skaitomi ir be jo); paleidžia `asterix_bridge.py`, kuris skaito `<root>/raw/asterix/cat<N>` |
| Feed'as iš edge router'io | endpoint'as `tcp/127.0.0.1:7448`, root `<edge root>`; pridėkite ACL taisyklę `<edge root>/**` |
| Dekoduoti iš raw rakto | `CAT<N>_ZENOH_RAW=1` |
| Kategorijos, dekoduojamos iš raw raktų, kai nustatytas upstream endpoint'as | `ASTERIX_CATEGORIES` (numatyta `34,48`) |
| CAT-062 įvestis | `CAT62_HOST`, `CAT62_PORT` (50062) jungtis prie tracker'io arba `CAT62_UDP=1` klausyti (`CAT62_BIND`, `CAT62_ALLOW`) |

Nešifruotas `tcp/...:7448` skirtas tik izoliuotam testavimui. Kai keli radarai dalijasi vienu feed'u, `CAT34_RADAR_NAME` palikite tuščią.

Įrankiai, paleidžiami ranka, ne pod'o dalis:

```bash
python3 tools/asterix_probe.py --port 30001           # siuntėjas, port'as, kategorija, SAC/SIC, dažnis; dar --multicast-group/--multicast-interface
python3 tools/asterix_relay.py --dest 192.0.2.10:30048 # persiunčia radaro UDP nepakeistą
py .\radar_udp_relay.py --listen-port 50048            # scripts/radar_udp_relay.py Windows kompiuteryje; --destination-host nukreipkite į savo edge router'į (port'as 50000)
```

### Radaro vietos privatumas

Monoradaro pranešime yra atstumas ir azimutas nuo radaro. Turint juos arba radaro poziciją, radarą galima surasti. Todėl gateway'as juos slepia visiems radarams.

- Radaro pozicija lieka faile `${POD_STATE_DIR}/integrations/radar/sites.json` (mode 600). Ji niekada nepublikuojama.
- Statusas ir track'ai netenka vietos, coverage, vietos greičio ir krypties bei `range_nm`, `range_m`, `azimuth_deg`, `rho_nm`, `theta_deg`, `x_nm`, `y_nm`, `cart_x_*`, `cart_y_*`. Raw vaizdas nepublikuojamas. CAT-34 statusas tik JSON. TAK ir SitaWare nepiešia nei radaro žymeklio, nei spindulio. Track'ai lieka.
- Galioja CAT-001, 007, 010, 011, 015, 016, 018, 019, 025, 034, 048, 062 ir 205.
- Parodyti radarą (superadmin): Router settings puslapis, „Radars shown on C2“, pagal SAC/SIC. Failas `${POD_STATE_DIR}/integrations/radar/visibility.json`; jei jo nėra ar jo neįmanoma perskaityti, visi radarai paslėpti. Kiekvienas pakeitimas audituojamas. Niekada nekopijuokite šio failo į edge router'į.
- Track'ai žemėlapyje vis tiek rodo coverage plotą. AARTOS sensorių vietos publikuojamos.
- JSON ir MQTT įrašai, kurie sako, kad yra sensoriai (`type`, `kind`, `role`, `entity`, `device.type`; MQTT dar `sensor_type`, `label`, `name`), slepiami, kol jų šaltinis neįrašytas toje pačioje kortelėje („JSON sensors“, `/api/radar-sites/sources`). Taikiniai niekada neslepiami.

Translator'iaus kodas yra `transformer/checks.py` (`radar_site`, `radar_privacy`, `sensor_privacy`); gateway'as, edge router'iai ir EFDI-Allies naudoja tą patį kodą.

### AARTOS

Pats gateway'as prie AARTOS nesijungia. Kompiuteryje, kuriame veikia RTSA-Suite PRO (Windows, Linux ar macOS), įdiekite edge router'į (EFDI-Edge). Jo installer'is pats randa programą, verčia duomenis vietoje ir siunčia paruoštus track'us. Gateway'uje patvirtinkite router'į Edge routers puslapyje arba įrašykite jį į **Edge routers**; daugiau nieko nustatyti nereikia.

### JSON, GeoJSON, MQTT, kameros

| Paslauga | Skaito | Pastaba |
|---|---|---|
| `generic_json` | `raw/ingest/**` | plokščias ar vieno lygio JSON su pozicija; taip pat `{"tracks":[...]}` paketai. `"simulated": true` duoda `SIM <id>` |
| `geojson` | `raw/ingest/**` | GeoJSON Point Feature bet kokiame gylyje |
| `camera_sites` | `raw/ingest/**` | kamerų aptikimai, vieta iš fiksuotos lentelės |
| `mqtt` / `mqtt-raw` | MQTT broker'is | `MQTT_HOST`, `MQTT_PORT` (1883), `MQTT_TOPIC` (`sensors/#`), `MQTT_USER`, `MQTT_PASS`, `MQTT_TLS` |

`FEED_DROP_REGEX` atmeta testinius objektus pagal uid, šaukinį ar label. Iš bendro formato išverstas feed'as turi `derived`; TAK ir SitaWare rodo `DERIVED from <format>`. Uid'ai: `INGEST-<feed>:<id>`, `MQTT-<topic>:<id>`, `HEALTH-<feed>:<id>`, `LINK16-TN-` arba `LINK16-STN-`.

### Kiti protokolai

| Paslauga | Įvestis | Nustatymai |
|---|---|---|
| `nffi`, `ffi` | pilnas XML ant `raw/nffi/{source-id}` (NFFI, FFI APP-11(D)) | `NFFI_INPUT_TOPIC` |
| `nffi-bridge`, `ffi-bridge` | jungiasi prie SitaWare NFFI/FFI serverio | `NFFI_HOST`, `NFFI_PORT`, `NFFI_SOURCE_ID`, `NFFI_TLS`, `NFFI_CERT`, `NFFI_KEY`, `NFFI_CA`; `FFI_*` analogiškai |
| `cap` | CAP 1.2 XML | `CAP_INPUT_TOPIC`, `CAP_ACTIVE_ONLY`. Cancel pašalina perspėjimą. Test ar Exercise niekada nėra aktyvus |
| `sensor-health`, `mission-route` | Zenoh | `SENSOR_HEALTH_INPUT_TOPIC`, `MISSION_ROUTE_INPUT_TOPIC`. Health publikuojamas be pozicijos, nebent sensorius įrašytas |
| `stanag4586` | TCP į VSM | `STANAG4586_HOST`, `STANAG4586_PORT`, `STANAG4586_PROFILE=legacy_ed3_approx` (pirma palyginkite su savo ICD) arba `STANAG4586_ZENOH_RAW=1` |
| `stanag4607` | `raw/stanag_4607/**` (GMTI) | |
| `stanag4609` | KLV (MISB ST 0601) | `STANAG4609_SRT_URL`, `STANAG4609_SOURCE`, `STANAG4609_VIDEO_RELAY_ENABLE`, `STANAG4609_VIDEO_PATH` |
| `*-raw` | raw socket į Zenoh | `SAPIENT_RAW_PORT`, `STANAG4586_RAW_PORT`. Klauso visuose adresuose be siuntėjo tikrinimo: uždarykite firewall'u |

Nepaleiskite `-raw` paslaugos ir jos decoder'io tame pačiame UDP port'e.

### Atvirų duomenų bridge'ai

| Paslauga | Šaltinis | Nustatymai |
|---|---|---|
| `meteolt` | meteo.lt orai | |
| `dronuradaras` | dronuradaras.lt akustinis tinklas; žymeklis dingsta po 3 minučių offline | |
| `dangausakis` | oro pavojaus perspėjimai, zonos, ADS-B, NEPTUN grėsmės, valstybių sienos | `DANGAUSAKIS_*` (`POLL_S`, `COUNTRIES`, `ZONES`, `COUNTRY_ZONES`, `COMMUNITY`, `EVENTS`, `DIRECT_SOURCES`, `BORDERS`, `REGION_SPLIT`, `COAST`), `NEPTUN_*` |
| `deepstate` | DeepStateMap fronto linija | `DEEPSTATE_*` |
| `mapa` | MAPA.UA oro grėsmės | `MAPA_*` |
| `geoconfirmed` | GeoConfirmed įvykiai | `GC_*` |
| `dronestrikemap` | Drone Strike Map | `DSM_*` |

Visi nustatymai ir numatytosios vertės yra `compose/.env.example`. Nepavykęs skaitymas niekada nepašalina žymeklių. Laikykitės kiekvieno šaltinio sąlygų (nuoroda, apklausos dažnis). NEPTUN reikalauja matomos nuorodos į `https://neptun.in.ua/` ir apklausiamas ne dažniau kaip kas 5 s. Sienos iš OpenStreetMap (ODbL). `dangausakis` ir `dronuradaras` dar publikuoja gautą atsakymą po `<root>/raw/<source>/<feed>`.

### Video

`mediamtx` priima RTMP (1935) ir atiduoda RTSP (8554) bei WebRTC. Įdiekite su `scripts/install-mediamtx.sh`. Jam reikia `MEDIAMTX_API_PASS` ir `MEDIAMTX_PUBLISH_PASS`, o `mediamtx.yml` negali būti `runOn*` eilutės. Publikuojant iš kito host'o reikia `?user=efdi-pub&pass=<password>`.

| Paslauga | Ką daro |
|---|---|
| `video-autodetect` | randa H.264, H.265, MJPEG ir dronų vaizdą (MPEG-TS, STANAG 4609) bet kuriame vietiniame rakte ir siunčia į mediamtx (`VIDEO_AUTODETECT_MAX`, `_MAX_CONVERT`) |
| `video-zenoh-bridge` | Zenoh video prototipas; reikia `gst-plugin-zenoh` |
| `video-klv` | video plytelėse rodo KLV vertes (`VIDEO_KLV_MAX`) |

## C2 išvestys ir įvestys

Sąranka: [06 dok.](06-atak-ir-sitaware-saranka.md) ir [09 dok.](09-c2-zenoh-instrukcija.md). Išvestis ir įvestis yra atskiros paslaugos.

| Paslauga | Kryptis |
|---|---|
| `tak_layer` | track'ai į TAK (CoT per TCP/mTLS) |
| `tak-bridge` | TAK CoT į Zenoh |
| `tak_alert_layer` | perspėjimai į TAK GeoChat (įjungiama atskirai; chat'as šalims `TAK_ALERT_CHAT_COUNTRIES`, numatyta `LT,LV,EE,PL`) |
| `sitaware_layer` | track'ai į SitaWare (NVG feed'as, SitaWare pati ima) |
| `sitaware-nvg-bridge` | SitaWare NVG export URL į Zenoh |
| `nffi_layer`, `ffi_layer` | TAK user'iai į SitaWare force tracking |

Pagrindiniai nustatymai: `TAK_HOST`, `TAK_PORT`, `TAK_TLS`, `TAK_CERT`, `TAK_KEY`, `TAK_CA`, `TAK_TLS_SERVER_NAME`, `TAK_HOST_FALLBACK`, `TAK_INGEST_*`, `SITAWARE_HQ_NVG_*`, `NFFI_LAYER_*`, `FFI_LAYER_*`. TAK user'is SitaWare pasiekia tik per NFFI arba FFI.

- CoT įvykis su apostrofu uid'e sulaužo WinTAK: layer'is nesaugius simbolius percent-encode'ina.
- TAK „suspect“ piešiamas kaip priešiškas; joker ir faker yra priešiški su `EXERCISE`. Simuliuotų taikinių vardai prasideda `SIM`, pratybų track'ų `EXERCISE`.
- Radaro spindulys ir keepalive: `TAK_RADAR_BEAM_HZ` (5), `TAK_RADAR_KEEPALIVE_S` (60). Tylintis radaras lieka `RADAR_SILENT_HOLD_S` (600).
- SitaWare radaro spindulį gauna tokį, koks jis feed'o paėmimo momentu.
- Kas nejuda ir nesikeičia, į TAK nesiunčiama kas pranešimą. Vėl siunčiama, kai pasikeičia tai, ką mato user'is, po reconnect'o ir kaip keepalive kas `TAK_KEEPALIVE_S` (60, `0` = siųsti kiekvieną pranešimą). Tai galioja antžeminiams sensoriams, radarų site'ams ir nubraižytoms figūroms (nuo antro vienodo pranešimo) ir bet kuriam track'ui be greičio (nuo trečio). Toks objektas client'uose gyvena tris keepalive periodus. Kai šaltinis tyli ilgiau nei jo paties stale laikas, layer'is objektą ištrina. Vėliau prisijungęs TAK client'as objektą gauna su kitu keepalive. Jei `tak_layer` sustoja, objektas gali likti iki to laiko pabaigos (180 s).
- SitaWare force tracking (`nffi_layer`, `ffi_layer`) taip pat elgiasi su stovinčiu TAK user'iu: siunčia, kai pasikeičia kas nors kita nei laikas, naujam connection iš karto, o šiaip kas `NFFI_LAYER_KEEPALIVE_S` (`FFI_LAYER_KEEPALIVE_S`; 60, `0` = kiekvieną pranešimą). Todėl SitaWare rodomas tokio user'io pozicijos laikas gali būti tiek senas: reikšmę laikykite mažesnę už laiką, po kurio SitaWare pašalina tylintį track'ą. NVG feed'ą SitaWare pasiima pats, ir jame visada yra visi objektai.

### Keli TAK serveriai

TAK serverius pridėkite eilutėmis Runtime Control, Integration settings (vardas, adresas, fallback'as, port'as, TLS, `alerts`, `receive`, savas sertifikatas arba gateway'o). Kiekviena eilutė yra atskiras procesas (`ep-tak-<name>-<role>`); control agent'as iš naujo paleidžia sustojusius. `.env` serveris veikia toliau: nepridėkite jo dar ir kaip eilutės.

Kai `receive` įjungtas, vieno TAK serverio user'iai keliauja į kitus TAK serverius, niekada atgal į savo. Release rule šaltiniui `tak`, kurioje tik `sitaware`, palieka user'ius savame serveryje. SitaWare importas neperduodamas į jokią SitaWare išvestį.

### Edge CoT ir NVG

Edge router'is savo UDP port'e pažymi CoT ir NVG kaip `raw/cot` ir `raw/nvg`. Nustatykite `EDGE_RAW_ROOTS` (edge namespace'ai per kablelį) ir `EDGE_RAW_RATE_PER_S` (200).

- CoT į TAK keliauja baitas į baitą po patikrų (64 kB, be DTD, teisingas uid, tipas, laikai, pozicija; stale per 7 dienas). Netinkantis įvykis atmetamas ir suskaičiuojamas.
- SitaWare gauna NVG elementus bendrame feed'e, kuris sudaromas iš naujo. Naujausias kiekvieno edge'o dokumentas dar atiduodamas nepakeistas adresu `<feed path>/edge/<name>`.
- Edge router'is su `EDGE_TRANSLATE=1` savo CoT taikinius siunčia ir kaip track'us. TAK'e jau raw nukeliavęs taikinys antrą kartą iš track'o nepiešiamas. SitaWare gauna tik track'ą.

### Release rules

Release rule apriboja, kur keliauja vienas šaltinis. Be taisyklės jis keliauja į visus C2.

- Router settings puslapio kortelė „Onward release (C2)“ arba `GET/PUT /api/release-rules` (superadmin, audituojama). Failas: `${POD_STATE_DIR}/integrations/release/rules.json`.
- `source` yra track'o `_src` pradžia (`ingest:` apima visus ingest feed'us). Laimi ilgiausias atitikmuo. Pasirinktinė `affiliation` taisyklė tikrinama pirma. `to` išvardija `tak`, `sitaware` ar partnerio target'us `out-<name>`; tuščias sąrašas sulaiko šaltinį.
- Taisyklė tik sustabdo piešimą. Duomenys lieka Zenoh.

## Publikavimas į Zenoh

### Išvesties eilės: `/sapient`, `/json`, `/proto`, `/raw`

Kiekvienas taško track'as turi vieną objekto raktą su šiais vaizdais. Žr. [13 dok.](13-eiliu-taksonomija.md).

| Vaizdas | Raktas | Turinys |
|---|---|---|
| JSON | `…/{id}/tracks/v1` | plokščias JSON; iš jo piešia TAK ir SitaWare |
| SAPIENT | `…/{id}/sapient/tracks/v1` | BSI Flex 335 v2 `SapientMessage`: mainų sutartis su kitomis sistemomis |
| Protobuf | `…/{id}/proto/tracks/v1` | protokolo pranešimas |
| ASTERIX | `…/{id}/asterix/tracks/v1` | oro track'ai, CAT 062 |
| Raw | `…/{id}/raw/tracks/v1` | pradiniai baitai `RawEnvelope` viduje |

Plotai ir linijos tik JSON. `/raw` yra vienintelis vaizdas, niekada neprarandantis laukų; laukas, kurio vaizdas neperneša, atmetamas ir įrašomas į log'ą (`[translate] ... does not carry`).

SAPIENT vaizdas `uid`, šaltinį ir affiliation laiko `efdi_*` object_info įrašuose. Decoder'is juos atkuria tik iš patikimų node'ų (`SAPIENT_NODE_ID`, `SAPIENT_TRUSTED_NODES`). Node id yra etiketė, ne credential: kas gali publikuoti, sprendžia Zenoh ACL.

Radaro track'o numeris naudojamas pakartotinai. Po 60 s be pranešimo arba po neįmanomo šuolio numeris tampa nauju taikiniu (`track_generation`, uid `<sac>-<sic>-<number>-g<n>`).

Dažni feed'ai registruose su tiksliais raktais naudoja vieną collection raktą, o id yra payload'e (`publish_collection()`).

SAPIENT `.proto` failai kataloge `transformer/protocols/vendors/sapient/sapient_msg/` nukopijuoti nepakeisti iš [dstl/SAPIENT-Proto-Files](https://github.com/dstl/SAPIENT-Proto-Files) (Apache 2.0; standartas priklauso BSI). Jų neredaguokite.

### Encoder'iai

Protokolų moduliai dekoduoja ir koduoja tame pačiame faile. Polar ASTERIX kategorijos (1, 7, 34, 48) rašo tik polar vertes: niekada nenaudokite jų C2 išvesčiai. Elementai su radaro pozicija niekada nerašomi. ASTERIX encoder'iai prie išvesčių neprijungti, išskyrus CAT 062 vaizdą.

## Keli šaltiniai ir keli gateway'ai

### Fusion: kas tampa vienu žymekliu

Du žymekliai vienam objektui priimtini; vienas žymeklis dviem objektams ne.

| Atvejis | Vienas žymeklis? |
|---|---|
| Radaras ir ADS-B | tik pagal tapatybę: tas pats ICAO adresas arba tas pats squawk tame pačiame aukštyje iki 2 NM, vienas kandidatas. Bendri squawk (7000, 2000, `xx00`) niekada neskaičiuojami |
| Du ASTERIX radarai (skirtingi SAC/SIC) | pagal poziciją ir judėjimą; niekada taikinys su transponderiu ir be jo |
| Taip sako įrenginys | SAPIENT fusion node'o track'as pakeičia jo išvardytus aptikimus; peer'io kopija su mūsų track'o ICAO adresu užleidžia vietą |
| Tas pats adresas ar išskirtinis vardas su kitu id | skurdesnė kopija sulaikoma |
| TAK, SitaWare, NEPTUN, peer'iai | niekada pagal poziciją |

Skirtingas aukštis, greitis, kryptis, vardas, pusė ar klasė palieka du track'us atskirus. Paliktas žymeklis rašo `ALSO REPORTED BY`. Visos kopijos lieka Zenoh. Kiekvienas route nurodo `kind` (`radar`, `mlat`, `adsb`, `system`, `detection`, `telemetry`); track'as be jo niekada nesujungiamas. Taisyklės yra `transformer/fusion/track_merge.py`, jas vykdo `track-fusion` (atskirai `direct.py --merge`). `FUSION_CROSS_SOURCE=0` išjungia. Nustatymai: [07 dok.](07-paslaugu-zinynas.md).

### Partneriai ir peer'iai (relay-bridge)

Router'is pats duomenų raktų nekeičia. `relay-bridge` kopijuoja, kas ateina po kitais raktais, į peer'io savą root `<prefix>/peer-<name>`.

| Nustatymas | Reikšmė |
|---|---|
| `RELAY_KEYS` | tuščias (numatyta) = kiekvienas ne mūsų raktas yra peer'is, pavadintas pirmu segmentu (po `from/`: `<šalis>-<organizacija>`). `<prefix>/forces/<name>/**` ir `<prefix>/routerin<N>/<name>/**` (kitos mūsų pajėgos už RouterIN) yra peer'is `<name>`. `name=key` įrašai susiaurina |
| `RELAY_SKIP` | papildomi ignoruojami root'ai |
| `RELAY_ALIASES` | `<segment>=<name>,...` skaitomi vardai |
| `RELAY_MAX_PEERS` | 64 |

| Peer'io duomenys | Kur keliauja |
|---|---|
| ASTERIX frame'ai | `raw/asterix/cat<N>`, su atskiru decoder'io procesu kiekvienai kategorijai ir savo state |
| NFFI, FFI, CAP, SAPIENT, STANAG | to protokolo route (kiekvienas modulis turi `sniff()`) |
| baigtas track'as mūsų raktų tvarka (`<root>/<domain>/<source>/…/<affiliation>/…/tracks/v1`, bet kuris siuntėjas su transformer'iu) | tas pats raktas po peer'io root'u, nepakeistas. Jo SAPIENT ir ASTERIX vaizdai skaitomi tik tada, kai peer'is nesiunčia JSON |
| kitas JSON, JSON CoT (`tak_cot`) | `raw/ingest/<key>`, `raw/cot-json/<key>` |
| CoT, NVG | `raw/cot`, `raw/nvg` ir dekoduojami į pažymėtus track'us |
| visa kita | `raw/other/<key>`, skaičiuojama kaip nedekoduota |

Peer'io track'ai pažymėti `_src: peer-<name>:…`, uid `peer-<name>-…`; `translated-ingest` perima tik JSON vaizdą. Peer'io raw CoT ar NVG niekada nekeliauja į TAK ar SitaWare. Mūsų root'as, admin raktai, `raw`, `ctl`, `_meta`, `_history`, `_backfill`, edge root'ai ir didesni nei 1 MB payload'ai neperduodami. Patikra: `GET /api/peers` arba Live traffic puslapis („Peer feeds“).

Griežtą prieigos kontrolę tiesiogiai prisijungusiam svetimam router'iui duoda Partners laukas Router settings puslapyje ([12 dok.](12-zenoh-admin-valdymo-skydas.md)).

**Dalijimasis mūsų track'ais.** `${POD_STATE_DIR}/integrations/release/out-targets.json`: `{"targets": [{"name", "key", "format": "tak_cot", "ping", "site", "min_s"}]}`. Kiekvienas target'as turi savo sesiją, raktą ir release vardą `out-<name>`. Galioja release rules ir twin sulaikymas. Peer'io paties track'ai niekada negrąžinami. Visiems gateway'ams duokite tuos pačius target'us: kiekvienas siunčia savo root'o track'us. Raktams nustatykite Router settings lauką „Shared keys (to a partner)“.

### Edge'ų išversti track'ai

Edge router'is gali pats išversti savo duomenis ir publikuoti paruoštus track'us po savo root'u. `translated-ingest` perima visų Router settings puslapio sąrašo **Edge routers** router'ių track'us nepakeistus, be `raw`, `ctl`, `_meta`, `_history`, `_backfill` ir radaro vietos laukų. Sąrašo pakeitimas veikia iš karto, be paleidimo iš naujo. `TRANSLATED_ROOTS` nurodo papildomus root'us, kurių sąraše nėra.

Edge'as, kuris pats verčia ASTERIX (jame `EDGE_TRANSLATE=1`), įrašomas ir į `EDGE_TRANSLATES_ROOTS`. Tada `asterix-bridge` praleidžia jo raw frame'us; kitaip jo radarų track'ai atsirastų du kartus. Neįrašykite edge, kuris verčia tik AARTOS: dingtų jo radarų duomenys.

### Edge komandos ir buferiuoti duomenys

`POST /api/edge-control/send` (superadmin) siunčia pasirašytą komandą; žr. [12 dok.](12-zenoh-admin-valdymo-skydas.md).

- Nutrūkus ryšiui edge'as buferiuoja sample'us (`EDGE_BUFFER_SAMPLES`). Gateway'as atkuria `…/raw/…` eiles, nebent `EFDI_RECOVER_RAW=0` (`EFDI_RECOVER_RAW_MAX_AGE_S`, 120). Prarasti sample'ai: `GET /api/data-stats` (`missed`), `/api/metrics` (`efdi_samples_missed_total`).
- Kas netelpa į buferį, prarandama: nei edge'as, nei gateway'as duomenų diske nesaugo.

### Keli gateway'ai vienam C2

Į kiekvieną C2 instanciją siunčia tik vienas gateway'as. Kiti laukia ir perima. Siunčia žemiausias gyvas lease token'as `<prefix>/_lease/c2-feeder/<target>/<priority>-<name>` (`C2_FEED_PRIORITY`, numatyta 100, laimi mažesnis). Per TLS TAK lease susiejamas su serverio sertifikatu. Per plain TCP kiekviename gateway'e nustatykite tą patį `TAK_FEED_ID` (`SITAWARE_FEED_ID`, `NFFI_FEED_ID`, `FFI_FEED_ID`). Jei gateway'ai vienas kito nemato, siunčia abu. SitaWare IP1 Client priima vieną connection, todėl prie jo jungiasi tik siunčiantis gateway'as. SitaWare duokite po vieną NVG prenumeratą kiekvienam gateway'ui arba vieną adresą per HAProxy ([06](06-atak-ir-sitaware-saranka.md), keli gateway'ai). Tie patys lease (`translate`, `C2_FEED_SETTLE_S`) leidžia tik vienam gateway'ui perrašyti raktus kiekvienam peer ar edge šaltiniui. Iš naujo paleistas gateway'as savo token'ų neskelbia, kol nepraeina `C2_FEED_WARM_S` (3900 s) arba kol lease neturi joks kitas gateway'as. Todėl feed'ai ir šaltiniai pereina kartu: feed'e yra tik tai, ką perrašo jo paties gateway'as.

## Prieš prijungiant feed'ą

Gaukite: protokolą, kategoriją, leidimą ir framing'ą; adresą, port'ą ir kas jungiasi; autentifikaciją; pavyzdinius pranešimus su create, update ir delete; koordinačių ir aukščio sistemą, vienetus; laiko bazę, dažnį, pastovius id, delete taisykles; affiliation ir confidence reikšmę; didžiausią dydį ir dažnį. Jei leidimas, framing'as ar koordinačių sistema nežinomi, nespėliokite.
