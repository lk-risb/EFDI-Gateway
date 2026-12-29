# 06 — TAK ir SitaWare

## TAK Server

ATAK ir WinTAK gauna track'us tik per TAK Server.

1. TAK repozitorijoje paleiskite `make add-service NAME=<name>`. Sukuriami `certs/<name>/{ca,cert,key}.pem`.
2. Įkelkite juos Integration Settings, **TAK and CoT**: tris failus arba vieną aplanko zip. Atskiras failas viršesnis už zip.
3. Nustatykite `TAK_HOST`, `TAK_PORT=8089` ir `TAK_TLS=1`.
4. Paleiskite `tak_layer` (į TAK) ir, jei reikia, `tak-bridge` (iš TAK).

Naudokite TLS įėjimą. Į anoniminį 8087 įėjimą siunčiami event'ai nepasiekia 8089 klientų.
Kiti nustatymai: `TAK_CA`, `TAK_CERT`, `TAK_KEY`, `TAK_TLS_SERVER_NAME`, `TAK_DRAWING_STATE`.
Daugiau TAK serverių: pridėkite eilutes Runtime Control puslapyje. Įkėlimo klaida `Permission denied`: žr. [11](11-dazniausios-problemos.md).

## SitaWare: NVG feed'as į SitaWare

`sitaware_layer` teikia dabartinius track'us kaip vieną NVG 2.0.2 dokumentą. SitaWare jį skaito. SitaWare 6.22 ir naujesnė naudoja `https://<host>/sw`.

```bash
SITAWARE_HQ_NVG_ENABLE=1
SITAWARE_HQ_NVG_BIND=0.0.0.0            # tik IP adresas, niekada ne URL
SITAWARE_HQ_NVG_PORT=8088
SITAWARE_HQ_NVG_PATH=/nvg
SITAWARE_HQ_NVG_USER=<feed-user>
SITAWARE_HQ_NVG_PASS=<random-password>
SITAWARE_HQ_NVG_TLS_CERT=/path/to/server-cert.pem
SITAWARE_HQ_NVG_TLS_KEY=/path/to/server-key.pem
SITAWARE_HQ_NVG_STALE_S=120             # bent 2 kartus daugiau už lėčiausio šaltinio intervalą
SITAWARE_HQ_NVG_MAX_TRACKS=10000
```

Console kortelė **SitaWare HQ** įrašo tas pačias reikšmes. Pilkas tekstas lauke yra pavyzdys, ne išsaugota reikšmė.
`SITAWARE_HQ_NVG_ALLOW_ANONYMOUS=1` ir `SITAWARE_HQ_NVG_ALLOW_INSECURE_HTTP=1` skirti tik izoliuotam testiniam tinklui.

SitaWare'oje:

1. Sukurkite NVG layer'į su išjungtu **Persist tracks** (pavyzdžiui, `/efdi-live`).
2. **SitaWare Communication, NVG, NVG Import Subscriptions** pridėkite subscription'ą: `https://<gateway>:8088/nvg`, feed'o naudotojas, intervalas 10 s.
3. SitaWare host'e įdiekite feed'o sertifikato CA.

Patikra iš SitaWare host'o:

```powershell
curl.exe -u "<feed-user>:<password>" -sS -o NUL -w "%{http_code}`n" https://<gateway>:8088/nvg
```

| Simptomas | Sprendimas |
|---|---|
| Taškai nereaguoja į paspaudimą | Layer'yje nuimkite **Read Only** |
| Track'ai mirksi | Padidinkite `SITAWARE_HQ_NVG_STALE_S` ir layer expiration period |
| Lieka seni objektai | NVG neturi trynimo. Nukreipkite subscription'ą į naują layer'į, patikrinkite, seną ištrinkite. Niekada nevalykite bendro layer'io |
| Log'e `rejected unauthorized request` | Subscription'e nurodykite feed'o naudotoją ir slaptažodį |

## SitaWare: vienas adresas keliems gateway'ams

SitaWare kreipiasi vienu adresu. HAProxy kiekvieną užklausą siunčia gateway'ui, kuris tuo metu teikia feed'ą, todėl praradus gateway'ų vaizdas lieka.

```haproxy
frontend sitaware_feed
    mode http
    bind :8088
    acl internal src 10.0.0.0/16 100.64.0.0/10 127.0.0.0/8
    http-request deny if !internal
    default_backend sitaware_feed

backend sitaware_feed
    mode http
    option httpchk HEAD /feeding
    http-request set-header X-Feed-Failover 1
    retries 3
    option redispatch 1
    retry-on conn-failure empty-response response-timeout 503
    timeout server 5s
    default-server check inter 1s fall 2 rise 1 observe layer7 error-limit 1 on-error mark-down
    server gateway_1 <GATEWAY_1>:8088
    server gateway_2 <GATEWAY_2>:8088 backup
```

- `/feeding` login'o nereikia. Feed'ą teikiantis gateway'as atsako 200, budintis atsako 503.
- Be HAProxy budintis gateway'as atsako **tuščiu** dokumentu, ir SitaWare išvalo žemėlapį. Niekada nedėkite kelių gateway'ų vien po vienu DNS vardu.
- Gavęs header'į `X-Feed-Failover`, jis atsako 503, todėl tuščias dokumentas pro HAProxy nepraeina.
- Iš naujo paleistas gateway'as laukia 65 minutes (`C2_FEED_WARM_S`) ir tik tada perima feed'us ir edge router'ius: lėčiausias šaltinis siunčia kartą per valandą. Tuo metu feed'ą teikia kitas. Jei kito gateway'o nėra, feed'ą teikia iš karto, o lėti objektai grįžta, kai šaltinis juos vėl atsiunčia.
- Visi gateway'ai turi turėti tą patį feed'o naudotoją, slaptažodį, kelią ir port'ą ir būti narių sąraše (Gateway Sync arba `EFDI_LEASE_MEMBERS`).
- Feed'as per HTTPS: prie `bind` pridėkite `ssl crt <failas>`, prie kiekvieno `server` pridėkite `ssl verify required ca-file <CA failas>`.

## SitaWare: NVG importas iš SitaWare

`sitaware-nvg-bridge` skaito NVG 2.0 export'o URL (`…/track-server/rest/v1/nvg/export2.0/<id>`).
Pridėkite juos console'ėje: **Config, Integration Settings, SitaWare HQ, NVG import**.

| Laukas | Reikšmė |
|---|---|
| Name | Rakto ir žymeklio id dalis |
| Export'o adresas | **Slaptažodis.** Laikomas 0600 faile, nerodomas ir nerašomas į log'us. Nutekėjus sukurkite naują export'ą |
| Also areas and lines | Importuoti ir plotus bei linijas (numatyta išjungta) |
| Verify certificate, CA file | Naudokite CA failą, o ne išjunkite tikrinimą |

- Tik HTTPS. `SITAWARE_NVG_ALLOW_INSECURE_HTTP=1` leidžia HTTP testiniame tinkle.
- Skaitoma kas `SITAWARE_NVG_POLL_S` (10) sekundžių, persiunčiama kas `SITAWARE_NVG_REPUBLISH_S` (60).
- Eksportuokite layer'į su kitų naudotojų duomenimis, ne tą, kurį pildo šis gateway'as, ir ne agreguotą.
- SitaWare brėžiniai TAK'e rodomi su savo spalvomis. Šio gateway'o siųsti objektai praleidžiami.

## Brėžiniai iš TAK į SitaWare

`tak-bridge` skaito TAK brėžinių figūras, o SitaWare rodo jas naudotojo spalvomis. Ištrynus TAK'e, jos pašalinamos.
TAK įrenginiai ir žymekliai gauna raktus pagal tipą (`eud`, `hq`, `vehicle`, `sensor`, `equipment`, `installation`, `unit`). HQ esančiam TAK įrenginiui nustatykite HQ rolę.

## Pajėgų track'ai (NFFI ir FFI)

SitaWare neturi REST kvietimo vienetų pozicijoms. Pajėgų track'ai siunčiami NFFI (STANAG 5527) arba FFI (APP-11 D). TAK naudotojai į SitaWare patenka tik taip.

| Kryptis | SitaWare pusė (NFFI and FFI Manager) | Gateway'o pusė |
|---|---|---|
| TAK naudotojai į SitaWare | **IP1 Client** su tiksliniu layer'iu ir port'u | `FFI_LAYER_CONNECT=host:port`, paleiskite `ffi_layer` (arba `NFFI_LAYER_CONNECT`, `nffi_layer`). Tik vieną |
| SitaWare į TAK | **IP1 Classic Server** su šaltinio layer'iu, port'u ir **contract** šiam gateway'ui | `FFI_HOST`, `FFI_PORT`, paleiskite `ffi-bridge` (arba `NFFI_*`, `nffi-bridge`) |

- `NFFI_LAYER_VERSION` (1.3), `FFI_LAYER_SYMBOL_STANDARD` (`APP-6(B)`), `NFFI_LAYER_HEADER_SYSTEM`, `_SUBSYSTEM`, `_COUNTRY`.
- Pozicija 0,0 ir ranka padėti taškai nesiunčiami. TAK emergency nustato alert vėliavėlę.
- `NFFI_LAYER_FRAMING` (`ip1`), `NFFI_LAYER_C2` (console kortelė), `NFFI_SOURCE_ID`, `FFI_SOURCE_ID`, `NFFI_INPUT_TOPIC` (numatytasis `…/raw/nffi/*`).
- `SITAWARE_URL` tik pavadina SitaWare topologijos žemėlapyje.
- Serverio **System** ir **Sub System** įrašykite savo vardus; TAK juos rodo kaip feed'ą ir šaltinį.
- Iš SitaWare grįžtantys TAK naudotojai atmetami.

Formato pastabos: [NFFI](../transformer/docs/references/nffi/NFFI.md), [simbolika](../transformer/docs/references/symbology/SYMBOLOGY.md).

## Simboliai

| TAK'e | CoT tipas | Reikšmė |
|---|---|---|
| Savas radaras | `a-f-G-E-S-R` | Radaro vieta iš CAT-034 |
| Antžeminis vienetas: mėlynas, raudonas, žalias | `a-f-G-U-C`, `a-h-G-U-C`, `a-n-G-U-C` | Savas, priešiškas, neutralus |
| Orlaivis: mėlynas, raudonas | `a-f-A-M-F`, `a-h-A-M-F` | Savas, priešiškas |
| Laivas: mėlynas, raudonas | `a-f-S-X-L`, `a-h-S-X-L` | Savas, priešiškas |
| Sensoriaus dėžutė: žalia, raudona | `a-n-G-E-S`, `a-h-G-E-S` | dronuradaras sensorius: ramybėje arba aptinka |
| Geltonas orlaivis | `a-u-A` | Oro track'as be ICAO adreso ir klasės |

Simuliuotų taikinių vardai prasideda `SIM`, pratybų track'ų `EXERCISE`.
Orlaiviai su RU ar BY ICAO adresais ir laivai su RU ar BY MMSI laikomi priešiškais.
