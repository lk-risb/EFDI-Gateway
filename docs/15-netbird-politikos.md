# 15. NetBird politikos ir port'ai

NetBird politika nustato, kas gali atidaryti ryšį su kuo. Politiką vykdo paskirties peer'is, atsakymus jis praleidžia. Antras prieigos layer'is yra Zenoh ACL ([12 dok.](12-zenoh-admin-valdymo-skydas.md)).

Kiekvieną politiką darykite vienos krypties, nebent abi pusės jungiasi viena prie kitos. TCP politika neleidžia `ping` (ICMP).

## Port'ai pagal rolę

| Iš | Į | Port'as | Pastaba |
|---|---|---|---|
| Edge router'is | gateway'as | 7447/tcp; 7449/udp, jei įjungtas QUIC listener'is | Zenoh, abipusis TLS |
| Edge router'is | edge router'is | 7447/tcp, abiem kryptimis | tik edge mesh relay'ui |
| Gateway'as, edge router'is | upstream router'is | 7447/tcp | arba endpoint'e nurodytas port'as |
| Administratorius | gateway'as | 1414/tcp, 443/tcp | web konsolė |
| Administratorius | gateway'as, edge router'is | 22/tcp | SSH |
| Gateway'as, edge router'is | step-ca | 9000/tcp | sertifikatų išdavimas ir atnaujinimas |
| Gateway'as | TAK Server | 8089/tcp | abipusis TLS |
| Telefonai, WinTAK | TAK Server | 8089/tcp | |
| SitaWare | gateway'as | 8088/tcp (`SITAWARE_HQ_NVG_PORT`) | SitaWare pati ima NVG feed'ą |
| Gateway'as | SitaWare | NFFI/FFI port'as; NVG export URL port'as | tik jei juos naudojate |
| SAPIENT sensorius | gateway'as | `SAPIENT_LISTEN_PORT`/tcp | nustatykite ir `SAPIENT_ALLOW_PEER` |
| CoT sensorius | gateway'as | `COT_UDP_PORT`/udp arba `COT_TCP_PORT`/tcp | nustatykite ir `COT_ALLOW` |
| Link 16 JREAP-C šaltinis | gateway'as | `STANAG5516_PORT`/udp (3010) | nustatykite ir `STANAG5516_ALLOW` |
| Radaras (ASTERIX) | gateway'as | `CAT<N>_PORT`/udp | nustatykite ir `CAT<N>_ALLOW` |
| Visi peer'ai | DNS serveris | 53/udp ir 53/tcp | politika turi vieną protokolą: sukurkite dvi |

Port'as 7448 yra nešifruotas vietinis listener'is. Niekada neatidarykite jo NetBird'e. `ss -ltn | grep 7448` turi rodyti `127.0.0.1`.

Dronų video (mediamtx: RTMP 1935/tcp, RTSP 8554/tcp, WebRTC media 8189/udp) politikos reikia tik tada, kai siuntėjas arba žiūrovas yra NetBird peer'is.

Jei įrenginys niekada neprisijungia, o serveris nieko nerašo į log'us, dažniausiai trūksta politikos. Patikrinkite paskirties mašinoje: `tcpdump -ni any port <port>`.
