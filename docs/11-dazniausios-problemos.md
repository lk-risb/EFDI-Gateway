# 11. Dažniausios problemos

Pirmiausia paleiskite `scripts/health.sh`. Paslaugų log'ai yra `state/logs/<service>.log` ir Logs puslapyje. `.env` įkelkite su `set -a && source compose/.env && set +a`: paprastas `source` kintamųjų neeksportuoja.

## Ryšiai

### Nepavyksta Zenoh ryšys

Požymis: `zenoh.ZError: Unable to connect to any of [...]`.

```bash
docker compose -f compose/docker-compose.yml ps zenoh-router   # ar router'is sveikas?
echo $ZENOH_LOCAL_ENDPOINT                                     # turi būti tcp/127.0.0.1:7448
ls "$BUNDLE_DIR"/identity/*.pem                                # ar yra sertifikatai? (BUNDLE_DIR yra compose/.env)
```

### Ryšys į kitą router'į nieko nerodo, net klaidos

| Priežastis | Sprendimas |
|---|---|
| Konteineris nenaudoja host'o NetBird DNS (`network_mode: host` dalijasi tinklu, bet ne `/etc/resolv.conf`) | pridėkite `extra_hosts` įrašus compose paslaugai |
| Sertifikato tapatybė neatitinka endpoint'o CA | endpoint'ą ir TLS tapatybę rinkite kartu |

### Užklausos baigiasi „Temporary failure in name resolution“

Paslaugos kartoja po 1, 2 ir 4 sekundžių, tada naudoja paskutinį gerą atsakymą (ne senesnį nei para; `compose/dns_retry.py`, `EFDI_DNS_RETRY=0` išjungia). Naudokite resolver'ius, atsakančius iš jūsų tinklo. Neredaguokite `/etc/resolv.conf` ranka, kai jį valdo NetBird.

### Admin negali atidaryti vietinės Zenoh sesijos, žemėlapis tuščias

Router'io log'e port'ui 7448: „Received a close message instead of an OpenSyn“. Admin pateikė `local` credential iš `link-credentials.json` router'iui be `usrpwd`. Atnaujinkite gateway'ų arba pašalinkite `local` įrašą (pasilikite kopiją) ir iš naujo paleiskite admin.

### Edge router'io nematyti

Liveliness yra atskiras ACL pranešimų tipas. Anksčiau sugeneruotas router'is numeta jo token'us. Atnaujinkite edge router'į; tada edge'e `grep -c liveliness_token <POD_STATE_DIR>/zenoh/config.json5` turi rodyti 2 ar daugiau. Token'ai turi būti po `<prefix>/<partner>/_meta/alive/<service>`.

### Po sertifikato pritaikymo dingo upstream ryšiai ar edge'o prieigos taisyklė

Pritaikymas iš naujo generuoja router'io config iš šablono. Išlieka connect endpoint'ai, port'ai, QUIC listener'is, edge router'iai ir Trusted peers. Ranka į `config.json5` įrašyti dalykai prarandami. Atkurkite `config.json5.last-known-good`, patikrinkite laikinu `zenohd`, iš naujo paleiskite router'į. Endpoint'us ir taisykles įrašykite į Router settings puslapio laukus.

### Du router'iai elgiasi kaip vienas NetBird peer'is

NetBird peer'į atpažįsta pagal raktą `/etc/netbird/config.json`, ne pagal hostname. RutOS atsarginė kopija, atkurta kitame router'yje, jį nukopijuoja. Tik klone: sustabdykite NetBird, ištrinkite `/etc/netbird/config.json` ir `/var/lib/netbird/state.json`, nustatykite naują setup key, paleiskite. Patikrinkite, kad `wg show wt0 public-key` skiriasi, ir priskirkite peer'iui grupę. Niekada neatkurkite vieno router'io kopijos kitame.

## TAK

### ATAK nerodo track'ų

```bash
kill -0 $(cat $POD_STATE_DIR/.pids/tak_layer.pid) && echo running
ss -tn "( dport = :$TAK_PORT )"       # ryšys su TAK Server
```

Palyginkite `TAK_HOST`, `TAK_PORT`, `TAK_TLS` su serveriu.

### TAK nieko negauna, kai paslaugos nebeveikia kaip root

Požymis: socket į port'ą 8089 atidarytas, bet TLS handshake neprasideda (`ss -tin`: `bytes_acked:1`). Priežastis: admin konteineris (uid 10001) rašo failus, kurių paslaugų user'is neperskaito.

```bash
sudo scripts/service-perms.sh --dry-run   # parodo pakeitimus
sudo scripts/service-perms.sh             # arba nurodykite user'į: ... gateway1
scripts/start.sh --restore
scripts/service-perms.sh --check          # exit 1, jei failas dar neperskaitomas
```

### WinTAK nulūžta gavęs CoT įvykį

WinTAK 5.8 log'e matyti `SpatiaLiteDB::prepareStatement` lentelei `cotevents`. Uid su apostrofu sulaužo jo SQL. TAK layer'is uid'us percent-encode'ina: atnaujinkite ir iš naujo paleiskite.

### WinTAK piešia tik poligonų kontūrus arba senas figūras

WinTAK saugomas turinys pasenęs. WinTAK'e paspauskite **Clear content** ir leiskite gateway'ui nupiešti iš naujo. Tai padarykite prieš keisdami `_LEVEL_ALPHA` faile `tak_layer.py`.

### ATAK trūksta SitaWare vienetų, blogos ikonos ar pilkos linijos

NVG importo eilutė Runtime Control puslapyje rodo paskutinį rezultatą. Log'as: `sitaware-nvg-bridge.log`. TAK ikoną parenka pagal SIDC (`ground_unit.py`); nežinomi simboliai gauna bendrą draugiško vieneto ikoną.

### Sensoriaus žymeklis be Equipment > Sensor ikonos

ATAK/WinTAK priskiria kategoriją ne kiekvienai affiliation ir funkcijos porai (pvz., `a-u-G-E-S`). Naudokite tipą, kurį klientas priskiria.

### Nėra radaro žymeklio

Radaras neatsiuntė CAT-34 I034/120 arba radaras paslėptas (Router settings puslapis, „Radars shown on C2“). Įjunkite I034/120 arba vienam radarui nustatykite `CAT34_RADAR_LAT/LON`.

## SitaWare

### Track'ų nėra SitaWare HQ

```bash
tail -f $POD_STATE_DIR/logs/sitaware_layer.log
curl -u "$SITAWARE_HQ_NVG_USER:$SITAWARE_HQ_NVG_PASS" -o /dev/null -w '%{http_code} %{content_type}\n' \
  "http://127.0.0.1:${SITAWARE_HQ_NVG_PORT:-8088}${SITAWARE_HQ_NVG_PATH:-/nvg}"      # turi būti 200 application/xml
curl -ksS -u "$SITAWARE_HQ_NVG_USER:$SITAWARE_HQ_NVG_PASS" \
  "https://127.0.0.1:${SITAWARE_HQ_NVG_PORT:-8088}/healthz" | python3 -m json.tool
```

| `/healthz` ar testas | Reikšmė |
|---|---|
| `successful_requests` lieka 0 | HQ nepasiekia feed'o: maršrutas ar firewall'as |
| `unauthorized_requests` auga | blogi ar seni Basic credential'ai |
| HAProxy visus gateway'us rodo kaip neveikiančius | nė vienas gateway'as į `/feeding` neatsako 200: žr. lease eilutes faile `sitaware_layer.log` |
| HQ rodo Pending, užklausos sėkmingos | NVG parsing'as arba target layer'is |
| veikia tik su `curl -k` | HQ nepasitiki feed'o CA |

HQ NVG manager'yje patikrinkite: nepristabdyta, adresas yra gateway'o, target layer'is teisingas, **Latest replication** juda. Replikaciją sutvarkykite prieš keisdami layer'į.

### Force tracking nerodo TAK user'ių (IP1 Client rodo Connected, 0 objektų)

```bash
tail -5 $POD_STATE_DIR/logs/ffi_layer.log        # arba nffi_layer.log: neseniai "connected to <host>:<port>"
```

| Patikra | Detalė |
|---|---|
| Kuris feed'as | `ffi_layer` arba `nffi_layer`, ne abu; kiekvienam reikia `FFI_LAYER_CONNECT` arba `NFFI_LAYER_CONNECT` |
| Formatas | SitaWare 6.21 reikia 16 baitų header'io ir NFFI 1.3: `NFFI_LAYER_VERSION`, `NFFI_LAYER_FRAMING` |
| Kas siunčiama | TAK klientai su device, platform, team ar role, pozicija ne 0,0, matomi EFDI service account'ui |
| Laikas | klientai siunčia retai; bridge kartoja kas `TAK_INGEST_REPUBLISH_S` (30) s. Palaukite minutę |

### SitaWare serveris prisijungia ir užsidaro be duomenų

IP1 Classic Server rašo tik host'ui, turinčiam **contract**. NFFI and FFI Manager'yje atidarykite serverio **No contracts**, **Create New**, ir įrašykite adresą, kurį SitaWare mato klientui. Testas:

```bash
timeout 20 bash -c 'exec 3<>/dev/tcp/<sitaware-host>/<server-port>; head -c 64 <&3 | xxd'
```

Veikiantis serveris pradeda `04 00 00 00` (NFFI) arba `14 00 00 00` (FFI), tada `<?xml`.

### Track'as nupieštas kaip `?` arba tuščias rėmelis

SitaWare per FFI nepiešia skaitinio APP-6(D) individo simbolio. Naudokite `FFI_LAYER_SYMBOL_STANDARD=APP-6(B)` (numatyta). Jei lieka senas NVG objektas, išjunkite ir vėl įjunkite layer'į.

### Track'as rodomas du kartus

| Atvejis | Priežastis ir sprendimas |
|---|---|
| TAK user'is SitaWare du kartus | siunčia ir FFI, ir NFFI: palikite vieną |
| SitaWare track'as grįžta į SitaWare | `nffi-bridge`/`ffi-bridge` track'ai į NVG neeksportuojami |
| TAK user'is grįžta į TAK | naudokite SitaWare source layer'į tik su tikrais force track'ais |

### SitaWare Headquarters installer'is baigiasi MSI klaida 1603

Priežastis: SQL Server Express serveryje išjungtas TCP/IP. Log'e `C:\Distribution\Logs\SitaWareHQ-install.log` yra `not configured to listen with TCP/IP`.

```powershell
$t = 'HKLM:\SOFTWARE\Microsoft\Microsoft SQL Server\MSSQL13.SQLEXPRESS\MSSQLServer\SuperSocketNetLib\Tcp'
Set-ItemProperty $t -Name Enabled -Value 1
Set-ItemProperty "$t\IPAll" -Name TcpPort -Value '1433'
Set-ItemProperty "$t\IPAll" -Name TcpDynamicPorts -Value ''
Restart-Service 'MSSQL$SQLEXPRESS' -Force
Set-Service SQLBrowser -StartupType Automatic; Start-Service SQLBrowser
Get-NetTCPConnection -LocalPort 1433 -State Listen
```

`MSSQL13` yra SQL Server 2016. Jei kitas paleidimas skundžiasi, ištrinkite tuščius `SitaWare` ir `SitaWareHistory` database'us. Installer'is `sa` slaptažodį įrašo į log'us: pakeiskite jį ir ištrinkite log'us.

## Paslaugos

### Po reboot niekas nepasiekia TAK ar SitaWare

Konteineriai pasileidžia patys; native paslaugoms reikia boot unit'o. Vieną kartą paleiskite `scripts/install-boot-unit.sh` (install ir update tai daro). Dabar: `EFDI_NONINTERACTIVE=1 scripts/start.sh --restore`.

### Dubliuoti procesai

```bash
./scripts/stop.sh
./scripts/start.sh
```

### Kodo pataisa neveikia arba tebėra pašalinta paslauga

Veikiantis procesas laiko seną kodą. Paleiskite iš naujo. Jei `TypeError` mini parametrą, kurio šaltinyje nėra:

```bash
find compose transformer -name '__pycache__' -exec rm -rf {} +
# tada paleiskite iš naujo visus procesus, kurie importuoja modulį
```

### `pip install` baigiasi „externally-managed-environment“

Naudokite pod'o venv. Niekada nenaudokite `--break-system-packages`.

```bash
python3 -m venv compose/venv                      # tik jei jo nėra
compose/venv/bin/pip install -r compose/requirements.txt
```

### Bundle rodomas sustojęs, nors jo procesai veikia

Bundle (pvz., ASTERIX) kiekvienam vaikui rašo atskirą pid failą. Patikrinkite `state/.pids/asterix-cat*.pid`.

## WebUI ir state failai

### Bind-mounted state failas priklauso blogam user'iui

Požymis: išsaugant WebUI gaunama `[Errno 13] Permission denied` failams `namespace-prefix`, `data-topic-prefix` ar TAK/SitaWare įkėlimo katalogams. Admin veikia kaip uid/gid 10001. Paleiskite `scripts/health.sh`, rinkitės 3, arba:

```bash
chgrp 10001 "$POD_STATE_DIR/namespace-prefix" "$POD_STATE_DIR/data-topic-prefix"
chmod 664   "$POD_STATE_DIR/namespace-prefix" "$POD_STATE_DIR/data-topic-prefix"
chgrp 10001 "$POD_STATE_DIR/integrations/tak" "$BUNDLE_DIR/identity"
chmod 775   "$POD_STATE_DIR/integrations/tak" "$BUNDLE_DIR/identity"
```

### `OSError: [Errno 16] Device or resource busy` per apply

Vieno failo bind mount negalima pakeisti per rename. Kodas perrašo vietoje; jei matote klaidą, atnaujinkite gateway'ų.

### Du skirtingi „Save“ mygtukai

**Save and restart** Router settings puslapio apačioje taiko router'io nustatymus. Kiekviena Integration Settings kortelė (Runtime Control) turi savo Save, kuris rašo tik jos `.env` vertes.

### Formos laukas tyliai priima visai kitokios formos vertę

Bind adresas, pvz. `SITAWARE_HQ_NVG_BIND`, yra plikas IP (`0.0.0.0` visiems interface'ams, `127.0.0.1` vietiniam), niekada ne URL; port'as ir kelias atskiri. URL paleidžiant duoda `socket.gaierror`. Patikrinkite išsaugotą vertę (`grep KEY compose/.env`).

### Feed'as atmeta užklausas, nors pasiekiamas

Log'e: `rejected unauthorized request`. Kliente nustatykite tą patį user'į ir slaptažodį. Tik trumpam izoliuotam testui: `SITAWARE_HQ_NVG_ALLOW_ANONYMOUS=1`.

### „No routers discovered yet“ su „local router CA certificate is unavailable“

Pod'e neprijungtas router CA ar policy signer'is. Pod'as vis tiek įrašo savo pamatytus router'ius; managed trust neparuoštas, kol nėra failų ([12 dok.](12-zenoh-admin-valdymo-skydas.md)).

## Duomenys

### Nėra dronų aptikimų iš dronuradaras

Bridge atmeta senesnius nei 300 s aptikimus. Patikrinkite šviežumą:

```bash
curl -s -H "Origin: https://dronuradaras.lt" https://radar-api.mainline.inc/api/v1/public/detections
```

### Drono žymeklis dubliuojasi vietoje išnykimo

Sensorius, duodantis tam pačiam objektui naują id, siunčia senojo delete. Patikrinkite, kad delete uid sutampa su gyvo track'o uid ir eina į tą pačią eilę (affiliation ir domain).

### Žymeklis šokinėja, nors taikinys stovi

Sensoriaus pozicija ar greitis triukšmingi (pvz., prasta antenų geometrija), o TAK dead reckoning klaidą pratęsia. Praneškite sensoriaus operatoriui su nejudančio taikinio testu.

### Track'ai cikliškai dingsta ir vėl atsiranda

Feed'o stale laikas trumpesnis už šaltinio atnaujinimą. Stale laiką (`SITAWARE_HQ_NVG_STALE_S`) nustatykite bent dvigubai didesnį už lėčiausią atnaujinimą. Patikrinkite ir SitaWare layer expiration bei track persistence.

### AARTOS HTTP blokas nustojo atsakyti

Laptop'e paspauskite **Play** ir **Start System** bloke „DD Command center LIVE“. Jame veikiantis edge router'is prisijungs iš naujo pats.

### RTMP video persijungia kas kelias sekundes

Klaidos kaip `received type 3 chunk without previous chunk`. Patikrinkite `netbird status --detail`: `Relayed` ryšys prideda jitter. Sutvarkykite NAT ar firewall'ą siuntėjo pusėje.

## Log'ai

Kiekviena log'o eilutė prasideda vietiniu laiko žymekliu (`EFDI_LOG_STAMP=0` išjungia). Viena diena: `grep -h '^2026-01-31' <file>.log`. Nukopijuoti log'us į savo kompiuterį: `scripts/export-logs.sh [dest-dir]` (numatyta `~/EFDI-logs`).
