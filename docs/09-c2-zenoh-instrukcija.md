# 09. TAK ir SitaWare su Zenoh

Kryptys nepriklausomos. Sukonfigūruokite reikalingas, tada pasirinkite jų paslaugas `./scripts/start.sh`. Visa TAK ir SitaWare sąranka: [06 dok.](06-atak-ir-sitaware-saranka.md).

| Kryptis | Paslauga |
|---|---|
| Iš Zenoh į TAK | `tak_layer` |
| Iš TAK į Zenoh | `tak-bridge` |
| Iš Zenoh į SitaWare | `sitaware_layer` (NVG feed'as; SitaWare pati ima) |
| Iš SitaWare į Zenoh | `sitaware-nvg-bridge` |

Visus adapterius laikykite prie vietinio router'io: `ZENOH_LOCAL_ENDPOINT=tcp/127.0.0.1:7448`. `ZENOH_FABRIC_ENDPOINT` (arba JSON masyvą `ZENOH_FABRIC_ENDPOINTS`) naudoja tik router'is. Įrašai iš C2 sistemos keliauja po jūsų namespace.

## TAK Server, abi kryptys

```dotenv
TAK_HOST=<tak-server>
TAK_PORT=8089
TAK_TLS=1
TAK_TLS_SERVER_NAME=<dns-san-in-the-tak-server-certificate>
TAK_CERT=<path>/efdi-bridge.pem
TAK_KEY=<path>/efdi-bridge-key.pem
TAK_CA=<path>/tak-ca.pem
```

- Naudokite TAK išduotus credential'us. Zenoh sertifikatas TAK Server'iui netinka.
- Jei serverio sertifikate kitas DNS vardas, nustatykite `TAK_TLS_SERVER_NAME`. Neišjunkite vardo tikrinimo.
- TAK Server'yje sukurkite atskirą user'į (ne žmogaus), priskirkite mission group'es, į kurias publikuojama ir kurias reikia matyti, ir eksportuokite jo sertifikatą, raktą ir CA.
- `tak_layer` tik siunčia. Atgaliniam keliui pridėkite `tak-bridge`. Bridge pažymi, kas perskaityta iš TAK, todėl tai atgal nesiunčiama.

## SitaWare

NVG feed'ui nustatykite faile `compose/.env`:

```dotenv
SITAWARE_HQ_NVG_ENABLE=1
SITAWARE_HQ_NVG_BIND=<address SitaWare reaches>
SITAWARE_HQ_NVG_PORT=8088
SITAWARE_HQ_NVG_PATH=/nvg
SITAWARE_HQ_NVG_USER=<feed user>
SITAWARE_HQ_NVG_PASS=<password>
SITAWARE_HQ_NVG_TLS_CERT=<path>
SITAWARE_HQ_NVG_TLS_KEY=<path>
```

SitaWare HQ: **SitaWare Communication → NVG → NVG Import Subscriptions**. Pirma sukurkite NVG layer'į `EFDI Live Tracks`, tada prenumeratą:

| Laukas | Vertė |
|---|---|
| Remote Endpoint | `https://<gateway>:8088/nvg` |
| Target Layer | EFDI Live Tracks |
| Request NVG periodically | yes |
| Polling Interval | 10 sekundžių |
| Reconnect Delay | 90 sekundžių |
| Authentication | įjungta, feed'o user'is |

Windows'e pasitikėkite feed'o sertifikato CA.

Atgalinis kelias: Runtime Control, Integration settings įrašykite HQ NVG 2.0 export URL (URL yra slaptažodis). SitaWare neturi REST užklausos vienetų pozicijoms. Pajėgų track'ai keliauja per NFFI arba FFI (`nffi_layer`, `ffi_layer`, `nffi-bridge`, `ffi-bridge`).

## Patikra

| Patikra | Ko tikėtis |
|---|---|
| TAK Server klientų sąrašas | EFDI tapatybė prisijungusi |
| TAK arba SitaWare žemėlapis | matosi track'ai |
| [Live traffic puslapis](12-zenoh-admin-valdymo-skydas.md) | raktai po jūsų namespace |

Router'io ACL apriboja pagal namespace, ne pagal žmones ar roles.
