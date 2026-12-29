# 12. Web konsolė (Zenoh Admin)

Konsolė valdo pod'ą be SSH: statusas, paslaugos, konfigūracija, sertifikatai ir fleet'as.

## Sąranka ir paleidimas

Faile `compose/.env` nustatykite:

```bash
ZENOH_ADMIN_DB_USER=zenoh_admin
ZENOH_ADMIN_DB_PASSWORD=<random>
ZENOH_ADMIN_DB_PORT=5433
EFDI_DB_DATA_DIR=<local disk path>          # niekada tinklo ar JuiceFS kelias
ZENOH_ADMIN_SECRET_KEY=<openssl rand -hex 32>     # 32 simboliai ar daugiau
ZENOH_ADMIN_FIRST_USER=admin
ZENOH_ADMIN_FIRST_PASS=<password>           # sukuria pirmą superadmin tik kai nėra jokios paskyros
```

```bash
cd compose && docker compose up -d zenoh-admin-db zenoh-admin zenoh-admin-proxy
```

Atidarykite `https://<host>:1414` (arba `https://<host>`). Port'ai: `ZENOH_ADMIN_PORT` (1414), `ZENOH_ADMIN_HTTPS_PORT` (443). Caddy naudoja savo vietinį CA: naršyklė parodys įspėjimą (jį pašalina skyrius „Sertifikatas, kurį priima naršyklės“ žemiau). Pati aplikacija klauso tik `127.0.0.1:8895`. Konsolės database'as yra atskiras PostgreSQL konteineris; atsarginę kopiją darykite su `pg_dump`.

### Sertifikatas, kurį priima naršyklės

Gateway'uje į `/etc/efdi/console/` įdėkite vieną failą `console.pem`: sertifikatą, jo CA sertifikatus ir raktą. Jis galioja tiems vardams ir adresams, kurie
jame įrašyti. Visi kiti adresai ir toliau gauna Caddy sertifikatą. Savininkas `root`, teisės `0600`.

Pirmą kartą perkraukite proxy. Vaizdas nenutrūksta, nes per proxy jis neina:

```bash
docker restart efdi-pod-zenoh-admin-proxy
```

Po kiekvieno naujo failo, be perkrovimo:

```bash
docker exec efdi-pod-zenoh-admin-proxy caddy reload --force --config /etc/caddy/Caddyfile
```

Jei faile nėra sertifikato su raktu, Caddy jį atmeta ir palieka seną. Su tokiu failu proxy neperkraukite: jis nepasileis. Norėdami grįžti, ištrinkite failą ir
perkraukite proxy. Gateway Sync veikia su abiem. Pirma atnaujinkite visus gateway'us iki versijos su šiuo skyriumi: senesnis nepasieks konsolės, kuri
perėjo prie naujo sertifikato, kol nebus perkrauta jo paties konsolė.

Kompiuteris priima sertifikatą, kai pažįsta CA root sertifikatą. Failą gaukite iš žmogaus, kuris prižiūri CA, ir pirma palyginkite fingerprint'ą:

```bash
openssl x509 -in root.pem -noout -fingerprint -sha256
```

| Kur | Kaip |
|---|---|
| Firefox, Zen | Settings, Privacy & Security, View Certificates, Authorities, Import. Pasirinkite failą ir „Trust this CA to identify websites“ |
| Chrome Linux'e | `certutil -d sql:$HOME/.pki/nssdb -A -t C,, -n EFDI -i root.pem` (paketas `nss` arba `libnss3-tools`), tada paleiskite Chrome iš naujo |
| Windows: Chrome ir Edge | administratoriaus teisėmis: `certutil -addstore -f Root root.pem` |

## Login ir rolės

| Rolė | Gali |
|---|---|
| `readonly` | Overview puslapiai |
| `admin` | dar Operate puslapiai (peržiūrėti Router settings ir Edge routers) |
| `superadmin` | dar keisti ir iš naujo paleisti, visi Administration puslapiai |

Visiems API route'ams reikia login, išskyrus login ir single sign-on, branding failus ir tris router'io pasirašomus kvietimus (`/api/pki/enroll`, `/api/intent/fetch`, `/api/deploy-credentials/fetch`, su rate limit'u). API dokumentacija išjungta, nebent `EFDI_API_DOCS=1`. OIDC single sign-on: nustatykite `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`; `OIDC_ROLE_MAP` susieja grupes su rolėmis (žr. `compose/.env.example`).

### Slaptažodžiai ir sesijos

- Po penkių neteisingų slaptažodžių paskyra užrakinama 15 minučių. Tai galioja login'ui, Shell atrakinimui, slaptažodžio ir vardo keitimui.
- Užrakinta paskyra gauna tokį pat atsakymą kaip neteisingas slaptažodis. Anksčiau atrakinti galima taip: superadmin nustato jai naują slaptažodį.
- Sesija baigiasi praėjus 30 dienų nuo prisijungimo, net jei ja naudojatės kasdien. Ji baigiasi ir tada, kai paskyra išjungiama.
- Single sign-on: kiekvieno atnaujinimo metu (maždaug kas 15 minučių) klausiama identity provider'io. Jo atmestas vartotojas turi prisijungti iš naujo. Jei provider'is neatsako, sesija lieka. Sesija baigiasi ir tada, kai pasibaigia paties provider'io sesija arba refresh token'as, pavyzdžiui, po neveiklumo limito.
- Kai kurie provider'iai refresh token'ą duoda tik tada, kai `OIDC_SCOPES` yra `offline_access`. Be šio token'o single sign-on sesija baigiasi po 12 valandų.
- Nepavykęs single sign-on grąžina į login puslapį su `?error=oidc`, `disabled` arba `provider`. Priežastis yra admin konteinerio log'e.

## Išdėstymas

Viršutinė juosta ir šoninis meniu su grupėmis **Overview**, **Operate**, **Administration**. Jungiklis **EFDI | Cluster** perjungia į cluster'io peržiūrą (tik skaitymui). **WebUI Settings** (paskyros meniu): branding (superadmin), išvaizda, atnaujinimo intervalas, tema. Šoniniame meniu rodoma versija iš `git describe` (`APP_VERSION`).

Išsaugojimas neperrašo naujesnio pakeitimo senomis reikšmėmis. Jei po to, kai puslapis užsikrovė, nustatymus pakeitė kitas žmogus ar kitas gateway'as, konsolė atmeta išsaugojimą (409) ir nieko neįrašo. Perkraukite puslapį ir pakeiskite iš naujo. Tai galioja **Router settings**, neapdorotam config'o tekstui, release'ų taisyklėms, release'ų pasirašytojams, gateway'ų sąrašui ir fleet intent'ui. **Integrations** skirtukas siunčia tik tuos nustatymus, kuriuos pakeitėte. Media serverio nustatymai, branding'as, paslaugų pasirinkimas ir deklaruotas release'as taip netikrinami.

## Overview puslapiai

### Dashboard

Host'o būklė (CPU, RAM, diskas, apkrova, tinklas), pagrindinės paslaugos, maža topologija, subscriber'iai, queryable'ai, prijungti router'iai, duomenų kiekis pagal feed'ą (greitis, LOW, HIGH, SILENT), policy signer'io įspėjimas (liko mažiau nei 10 dienų), pasenę edge router'iai.

**Vulnerabilities**: Trivy kartą per parą ir paspaudus **Scan now** (admin) tikrina image'us ir fiksuotas priklausomybes. Tik HIGH ir CRITICAL; nieko neblokuoja. Trivy turi būti host'e ir turėti savo duomenų bazę (`TRIVY_SKIP_DB_UPDATE`, `TRIVY_CACHE_DIR`). Rezultatas: `${POD_STATE_DIR}/vuln/last.json`.

### Topology

Router'iai, kuriuos mato šis pod'as, ir jų ryšiai viso ekrano žemėlapyje (tempimas, zoom) su trimis vaizdais: **Device** (vienas įrenginys, jo ryšiai ir kas už jų), **Layers** (edge router'iai, gateway'as su C2 sistemomis, upstream router'iai) ir **Mesh**. Pasirinkta kortelė rodo detales ir srautą. Admin'ai gali nustatyti rodomą vardą (lieka tik šiame pod'e). Laukiami, bet negirdėti edge router'iai rodomi pilkais punktyrais. Router'iai vadinami NetBird peer vardais (`netbird status`); vardai ir adresai nepublikuojami.

Brūkšneliai ant ryšio juda ta kryptimi, kuria eina daugiausia duomenų; tylus ryšys nejuda, o užvedus pelę matomi abu greičiai. C2 sistema, kuri gauna mūsų vaizdą, visada rodoma kaip gavėja: TAK Server mums grąžina ir mūsų pačių takelius. Router'io vardas imamas iš `${POD_STATE_DIR}/zenoh/device-names.json` (`{"192.0.2.65": "router-a"}`, nebūtinas), tada iš NetBird; jei nėra nei vieno, rodomas router'io ID.

Pasirinkta kortelė rodo downstream: C2 push ir pull (150 s vidurkis) ir UDP srautus į edge router'į (praneša pats router'is, nepasirašyta).

### Live traffic

(admin) Kas dabar eina per vietinį router'į, laikoma atmintyje: įvykiai per sekundę, aktyviausi feed'ai, skirtingi raktai per 24 h ir nauji raktai per valandą, gyvas sąrašas. Eilutė atidaro payload'o peržiūrą (4 kB). Raktų su `raw`, `ctl`, `_meta`, `_history`, `_backfill` ar `@` payload'ai niekada nesaugomi.

| Panelė | Rodo |
|---|---|
| Edge routers | įvykius ir baitus pagal edge'ą; „nothing heard“ tylinčiam |
| History | pranešimus per valandą pagal feed'ą |
| Latency per stage | medianą, p95, blogiausią prieš 2 s biudžetą. `fabric:` apima laikrodžių skirtumą. SitaWare fetch eilutės pilkos: tai ne mūsų vėlinimas |
| Bandwidth, Network requirement | kbit/s pagal feed'ą; aktyviausia valanda ir sekundė linijai planuoti (pridėkite 20 %) |
| Peer feeds | pagal peer'į: sample'ai, rūšys, nedekoduoti |

API: `/api/flow/*`, `/api/latency`, `/api/peers`.

**Topics** skirtukas (visoms rolėms): registruotos ir pastebėtos eilės. **Register all published (N)** (superadmin) užregistruoja visus pastebėtus raktus, išskyrus `raw`, `ctl`, `_meta`, `_history`, `_backfill` ar `@`. Tai tik šio gateway'o vietinis katalogas.

### Terminal

Dronų video siena (WebRTC plytelės iš mediamtx). Video signalizacija eina per Caddy už login'o. Video media (UDP 8189) ir RTSP (8554) už login'o nėra.

### Applications ir Cluster

**Applications**: plytelės į kitus valdymo įrankius; admin'ai jas prideda, keičia ir šalina (`/api/app-links`). Taškas rodo, ar adresas atsako per 3 s. **Cluster**: Kubernetes cluster'io peržiūra tik skaitymui (`/api/cluster`).

## Gateways (Operate)

Skirtukai: **Status** (versija, **Update gateway now**, health check, log'ai, kiti gateway'ai), **Gateway Sync**, **Backups** ir **Maintenance** (vienkartinis sertifikato token'as, **Roll back gateway**, **Patch gateway OS**).

### Keli gateway'ai kaip vienas

Vieno prefikso gateway'ai lygūs. Jie dalijasi gateway'ų sąrašu, Edge routers, Partners, Shared keys, fleet intent, release rules, release signers, TAK serverių eilutėmis ir vietinėmis paskyromis. Sertifikatai, adresai, Trusted peers, Gateway peers, Upstream limits, SitaWare eilutės ir istorija lieka vietiniai.

1. Esančiame gateway'e pridėkite naują (sertifikato vardas = konsolės adresas).
2. Naujame gateway'e įrašykite esantį narį ir rinkitės **Join an existing group**. Jis perims to gateway'o nustatymus ir paskyras.

Dviejuose gateway'uose padaryti pakeitimai, kol jie dar nesusisiekė (tuo pačiu metu arba be ryšio), išlieka abu. Prarandamas tik tas nustatymas, kurį pakeitė abu: galioja didesnė `(version, origin)`, bet ištrynimas ar išjungta paskyra laimi visada. Pakeistas dokumentas išsaugomas (paskutiniai penki), ir kortelė tai parodo. Kol gateway'as priima nario nustatymus, jis neleidžia išsaugoti (409): perkraukite puslapį ir išsaugokite dar kartą. Account'as arba release rule, kurio vienas gateway'as negali priimti (single sign-on account'as tuo pačiu vardu, C2 target'as, kurio jis neturi), lieka grupėje. Daugiau nei 16 versijų atsilikęs gateway'as arba senesnio kodo gateway'as priima naujesnį dokumentą visą. Prieš prijungdami naują, atnaujinkite kiekvieną gateway'ų. Kiekviena eilutė rodo versiją, paslaugas, router'į, diską, sertifikatų dienas, ką jis maitina ir verčia, ir mygtukus Update, Roll back, OS patch, Restart services, Health check.

Gateway'ų veidrodinimui be swarm'o, įrašykite juos vieną kitam į Router settings lauką **Gateway peers**.

### Release'ai

1. Vieną kartą: įklijuokite eilutę, kurią išspausdina `tools/release.sh`, į **Release signers**. Gateway'as ir kiekvienas edge router'is ją išsaugo kaip `allowed_signers`.
2. Savo kompiuteryje: `tools/release.sh`, tada tag'ą įrašykite į Fleet intent.

`update.sh --to <tag>` atmeta tag'ą be signers failo arba su blogu parašu. Kai canary patvirtina, gateway'as atsinaujina pats lange `GATEWAY_UPDATE_WINDOW` (numatyta `02:00-05:00` arba `always`); nepavykęs tag'as nebebandomas (`logs/gateway-update.log`).

Kartą per dieną gateway'as ieško naujų Gateway, Edge ir T2 release'ų. Naujausius rodo Gateways puslapis, o ntfy apie kiekvieną atsiunčia vieną žinutę. Nieko neįdiegia. Klausia to git serverio, iš kurio gateway'as buvo klonuotas, todėl tinka ir jūsų pačių serveris. `RELEASE_SOURCES` (Runtime Control) nurodo kitus adresus arba `off`.

### Atsarginės kopijos ir host'o darbai

- **Backups**: **Back up now** su passphrase (12+ simbolių, klausiama kaskart, nesaugoma). **Restore** darbo metu sustabdo paslaugas ir konsolę. `BACKUP_DIR`, `BACKUP_SCP`; vykdo `scripts/backup.sh`.
- **Health check**, **Download all logs** (iki 500 MB), **Make token** (`scripts/pki/new-token.sh`; provisioner slaptažodį įrašo jo turėtojas, panaudojamas kartą, nesaugomas).

## Edge routers (Operate)

Skirtukai: **Routers**, **Commands**, **Rollout**, **Setup**. Senas adresas `/fleet` atidaro šį puslapį.

### Routers

Kas 5 minutes klausia kiekvieno edge'o `status`. Deklaruokite release tag'ą (`PUT /api/fleet/declared`). Verdiktai: `ok`, `behind`, `updating`, `update-failed`, `silent` (15 min), `no-report` ir laikrodžio įspėjimai. `clock-behind` reiškia, kad router'is pasileido su laikrodžiu, atsiliekančiu nuo paskutinio matyto laiko: nustatykite laikrodį. Skirtumas virš 120 s yra `clock-skew`.

### Commands

**One router** (superadmin) siunčia pasirašytą komandą edge router'iui. Veiksmai: `status`, `config` (`KEY=VALUE` eilutės, iki 10; edge'as keičia tik leidžiamus raktus ir pasilieka kopiją), `restart` (viena paslauga), `restart_pod`, `reboot`, `logs` (iki 500 eilučių), `exec` (1–900 s, išvestis iki 16 kB), `update` (tag'as arba `rollback`), `self_destruct` (vienas router'is, įrašykite `WIPE <hostname>`; niekada kaip fleet darbas). Komandos pasirašomos, turi skaitiklį, galioja 5 minutes ir audituojamos. `update` atsako `started`; `status` rodo `last_update` ir `version`. API: `POST /api/edge-control/send` (`{"target","action","args"}`).

Po išvalymo pašalinkite router'į iš Edge routers ir jo NetBird peer'į. Gateway'o nuotoliu išvalyti negalima.

**Many routers**: darbas siunčia vieną veiksmą daugeliui edge router'ių partijomis (`batch_size` 5). Sustoja, kai daugiau nei `max_fail_pct` (20) atsakiusių router'ių nepavyksta. Tylintis router'is yra `offline`, ne nepavykęs. `status`, `logs`, `config` kartojami; `restart`, `exec`, `update`, `reboot` ne. Keičiančiam veiksmui `confirm` turi būti lygus taikinių skaičiui. Po `update`, `restart`, `reboot` kiekvienas router'is turi patvirtinti per `status` (15 min, 90 s, 5 min). `PUT /api/fleet/sites` priskiria router'ius vietoms: tada router'į išjungiantis darbas siunčia po vieną į vietą. API: `/api/fleet/jobs`.

### Rollout: fleet intent (pull)

Vienas pasirašytas, versijuotas dokumentas: nustatymai visiems ir pasirinktinai release tag'as su canary router'iais. Router'iai jį pasiima (maždaug kas 5 minutes) ir pritaiko patys. Release pirma gauna canary, tada bangos (**Wave size**, numatyta 10 %). Kita banga atsidaro, kai priimti atsakantys router'iai sveiki su release ir bent **Confirmed before next wave** (50 %) visų priimtų patvirtino. Tylinčių nelaukiama. Nepavykęs update sustabdo rollout'ą, ir tik tam router'iui liepiama grįžti; išsaugokite naują intent ir pradėkite iš naujo.

**Release signers** yra Setup skirtuke. Paties gateway'o mygtukai yra Gateways puslapyje.

### Setup: register, patvirtinimai, credential'ai

| Kortelė | Ką darote |
|---|---|
| Router register | gyvavimo ciklas `issued`, `in_transit`, `delivered`, `enrolled`, `suspected_lost`, `revoked`. Neprisiregistravęs per 14 dienų atšaukiamas. Atšaukimas galutinis; router'is negauna nei intent, nei credential |
| Edge routers needing a decision | galiojantis neįrašytas router'is: **Approve** prideda `<prefix>/<name>` į Edge routers (įprastas apply ir rollback); **Reject** paslepia. Router'iai, tylintys `stale_edge_days` (14), siūlomi pašalinti |
| Deploy credentials | Git host'as, user'is ir TIK SKAITYMO token'as router'iams. Saugomas mode 0600, daugiau nerodomas; duodamas tik įrašytam `-edge` router'iui su jo sertifikatu. Router'iams reikia `GATEWAY_WEBUI_URL` |

**Sąrašas iš git.** Host'o programa gali įrašyti edge router'ių sertifikatų vardus į `${POD_STATE_DIR}/zenoh/edges-from-git.json` (JSON sąrašas:
`["a1b2c3-edge"]`, grupė 10001, mode 0640). Gateway'as tikrina kas minutę, prideda `<prefix>/<name>` kiekvienam naujam vardui ir išima vardą, dingusį iš failo:

- Visiems pakeitimams vienas apply, todėl router'is persileidžia kartą. Toks pats sąrašas nieko neperleidžia.
- Įrašas, kurio faile niekada nebuvo, lieka. Failo vardas priklauso failui, net jei router'is anksčiau buvo patvirtintas ranka.
- Vardas, kuris nėra visas sertifikato vardas (`<name>-edge`), atmeta visą failą, ir sąrašas nesikeičia.
- Router'is, kurį žmogus čia iškirto (Cut) ar atšaukė, negrįžta, kol failas jį dar mini. Jį parodo Dashboard ir ntfy. Išimkite jį ir iš git: iš naujo
  įdiegtas ar atkurtas gateway'as apie iškirtimą nežino, vėl įrašo router'į, ir Gateway Sync perduoda įrašą visiems gateway'ams.
- Nepavykęs apply kartojamas po 10 minučių, vėliau rečiau. Šalia esantis `edges-from-git.taken.json` rodo, kas padaryta.

Router'is, kuris dingsta iš sąrašo (ranka, per Cut, atšaukus ar kai jo nebemini git), sustabdomas:

- Gateway'o router'is iškart atmeta jo sensorių duomenis.
- Per kiekvieną inventory ratą (kas 5 min., pirmą kartą iškart) jam liepiama nebesiųsti, ir už T2. Išjungtas router'is komandą gauna vėl įsijungęs.
- Pašalintas ranka, jis vėl siunčia, kai patvirtinamas iš naujo. Po Cut ar atšaukimo vardas nebegrąžinamas. Edge release'ai iki v0.1.0 šios komandos nežino.
- ntfy praneša apie girdimą, bet sustojimo nepatvirtinusį router'į ir apie tokį, kuriam siųsti dar leidžia kitas gateway'as.

Atšauktą, bet vis dar įrašytą ar NetBird'e esantį router'į, neįrašytą `*-edge` peer'į ir seną CRL praneša ntfy.

## Router settings

Išsaugojant config sugeneruojamas iš `examples/zenoh-router.json5.tmpl`, patikrinamas su fiksuotos versijos `zenohd`, įrašomas, router'is paleidžiamas iš naujo, o jei jis nesveikas, grąžinamas ankstesnis config. Paslaugoms tai nieko nekeičia, kol jų nepaleidžiate iš naujo, išskyrus namespace ir vietinį port'ą, kurie įrašomi ir į `compose/.env`.

| Laukas | Poveikis |
|---|---|
| Local mTLS port / Local TCP port | 7447 / 7448 (nešifruotas, tik vietinis) |
| Enable QUIC listener, QUIC port | 7449/udp |
| Enable MQTT listener, MQTT bind | žr. žemiau |
| Fabric endpoints | router'iai, prie kurių jungiasi pod'as (`tls/<host>:<port>`); tempkite eiliškumui, pirmas pagrindinis |
| Org namespace prefix, Partner namespace | duomenų root `<prefix>/<namespace>`; kitos pusės prieigos taisyklės turi jį leisti. Du gateway'ai niekada negali dalytis root |
| Inbound namespace | kur fabric publikuoja šiam pod'ui |
| Verify name on connect | tikrinti router'io sertifikato vardą |
| Link lease (ms), Keep-alives per lease | 0 palieka Zenoh numatytas vertes; išsaugojus visi ryšiai jungiami iš naujo |
| Edge routers | po vieną root eilutėje, paskutinis segmentas `<name>-edge`; tik siunčia |
| Trusted peers (strict mode) | sertifikatų vardai su pilna prieiga. Jei yra Edge routers, laukas privalomas |
| Gateway peers | `name[: endpoint]`; veidrodina vienas kitą |
| Partners (read-only) | `name` arba `name: air/**, land/**` |
| Upstream limits | `name: out=raw/**, ctl/**; in=_meta/**` |
| Swarm routers (new EFDI root) | `tls/<address>:7447`, jungiamasi su swarm sertifikatu iš `zenoh/tls/swarm/` |
| Shared keys (to a partner) | raktai, kuriuos partneris gali gauti |
| Storage plugin loading | išjungus `get()` nebegrąžina paskutinės vertės |

Čia nekeičiami (tik ranka `zenoh/config.json5`): `access_control.enabled`, `default_permission`, `enable_mtls`.

### Prieigos taisyklės

Prieigos sąrašas generuojamas iš šių laukų. Deny nugali allow.

- **Edge routers** publikuoja tik po savo root, atsako į užklausas ir klauso `<root>/ctl/cmd`. Pod'o duomenų negauna. Kai jų du ar daugiau, edge mesh taisyklės leidžia vienam nešti kito duomenis: įrašykite tik vienodai patikimus. Joks edge sertifikatas negali rašyti į komandų raktą.
- **Edge routers už T2** įrašomi visu root'u: `<prefix>/<T2>/<name>-edge`, kur `<T2>` yra `<padalinys>-inter` (pavyzdžiui, `u1-inter`) arba `inter<N>`. Jie niekada nesijungia prie šio gateway'o (žemėlapyje jie rodomi su `through <T2>`): neturi sertifikato subject'o, nedalyvauja mesh ir release rollout. Jų duomenys ateina per swarm; gateway'as ten siunčia `<root>/ctl/cmd` ir atmeta iš apačios įrašytą komandą. Neįrašytas router'is pagal savo presence laukia Edge routers puslapyje (`behind: <T2>`); patvirtinkite jį su visu root'u. Registre ir revoke naudokite visą root'ą. Pašalinimas čia nepašalina jo T2. Su Gateway Sync naujas įrašomas tik tada, kai kiekvienas narys sync metu pranešė versiją, kuri pažįsta šiuos vardus.
- **Trusted peers** (strict mode): įrašyti vardai turi pilną prieigą, kiti sertifikatai negauna nieko. Įrašytas upstream router'is gali atnešti ir partnerių raktus, bet negali rašyti į šio pod'o root. Vardai su `-edge` neleidžiami. Trūkstamas upstream vardas nutraukia uplink'ą.
- **Partners** skaito duomenų root (ar savo scope) ir rašo tik `<inbound>/<name>/**`. Router'is sertifikatą atpažįsta tik pagal vardą: antras patikimas CA gali išduoti partnerio vardą. Puslapis įspėja. Kiekvienam partnerio CA skirkite atskirą router'į.
- **Upstream limits** draudžia `put`, `delete`, `reply` ir liveliness nurodytiems prefiksams (`raw`, `ctl`, `_meta`, `_history`, `_backfill`; kas apimtų track'ų vaizdus, reikia `; confirm-tracks`). Išsaugant parodoma, kuriuos paskutinių 24 h raktus kiekviena riba sustabdytų: perskaitykite prieš išsaugodami.
- **Gateway peers** abiem kryptimis perduoda viską, ką gali atnešti swarm'as: Zenoh duomenis siunčia tik vienu keliu, ir tas kelias gali būti ši jungtis. Todėl ja eina edge router'ių raw duomenys ir būsena, partnerių duomenys, Shared keys ir pasirašytos komandos. Niekada nerašoma į savą root, neperduodami paties gateway'o `raw` ir `ctl`, taip pat `_history` ir `_backfill`. Edge router'ių raw duomenys tada naudoja ir liniją tarp site'ų.
- **Lease'ai**: `<prefix>/_lease/**` tik liveliness; per jį gateway'ai susitaria, kas maitina. Swarm router'iui reikia tos pačios taisyklės.
- Sertifikato vardas tikrinamas tiksliai, ne pagal šabloną. Vardų taisyklė: `gateway<N>` ir `<name>-edge`; prieš keisdami gateway'o vardą, atnaujinkite edge router'ius.

Partnerio susitarimo digest ir CA fingerprint'ai rodomi po Partners (`GET /api/config/partners/agreement`). Perskaitykite partneriui ir palyginkite.

| Įrankis | Ką daro |
|---|---|
| Widening or narrowing | Validate ir Apply išvardija, ką pakeitimas praplečia (raudona) ar susiaurina (žalia) |
| Why is this key allowed or blocked | vardas, raktas, ryšio tipas: sprendimas ir taisyklė (`POST /api/config/why`) |
| Priežastis ir pabaigos data | kiekvienam partneriui, ribai ar release rule; tik įspėjimai |
| Cut now | iškart pašalina vieną partnerį ar edge router'į: priežastis ir `CUT <name>`; edge'ų registro įrašas atšaukiamas. Sertifikatą atšaukite CA; jei router'is už T2, ten paleiskite `remove-edge.sh` |

Ribos: 128 fabric endpoint'ai, 128 Trusted peers.

Puslapyje dar yra **Radars shown on C2**, **JSON sensors** ir **Onward release (C2)** ([08 dok.](08-integracijos.md)). Sertifikato pritaikymas išlaiko endpoint'us, port'us, edge router'ius ir trusted peers, bet numeta ranka į `config.json5` įrašytas eilutes.

### MQTT listener'is

Numatyta išjungtas. MQTT eilės tampa `<data root>/raw/mqtt/<topic>`.

1. `scripts/install-mqtt-plugin.sh` (fiksuota versija ir checksum, į `${POD_STATE_DIR}/zenoh/plugins`).
2. Config: **Enable MQTT listener**; bind numatytai `127.0.0.1:1883`.
3. Apply.

Įspėjimas: pod'o ACL netikrina MQTT klientų, o listener'is neturi nei login, nei TLS. Duomenys iš `raw/mqtt/` gali pasiekti TAK ir SitaWare. Laikykite jį loopback'e arba už firewall'o ar NetBird politikos.

## Runtime Control

Paleiskite, stabdykite, perkraukite kiekvieną bridge, translator ir išvestį, skaitykite log'us; pasirinkite, kas pasileidžia po reboot. Veiksmai per `admin-control` (`127.0.0.1:18896`, `EFDI_CONTROL_TOKEN`) kviečia `start.sh`/`stop.sh`.

Skirtukas **Integrations** keičia `.env` raktus pagal integraciją, SitaWare ir TAK serverių eilutes. Slaptažodžiai tik įrašomi. Po išsaugojimo perkraukite paslaugą. Namespace ir vietinis endpoint'as keičiami tik Router settings. `./scripts/dev.sh up` dev agent'ą perkelia į port'ą 18896, jei 8896 užimtas.

## Administration (superadmin)

| Puslapis | Ką darote |
|---|---|
| Admin Users | paskyros ir rolės |
| Certificates | skirtukai Status, Replace certificates, Enrollment (invitation'ai) |
| Changes | config revizijų istorija: pritaikyta, atmesta, grąžinta |
| Logs | gyvi paslaugų log'ai |
| Shell | audituojamas shell router'io konteineryje |
| Audit Logs | privilegijuoti veiksmai; valomi po `AUDIT_RETENTION_DAYS` (365, 0 saugo viską) |

Vienam user'iui daugiausia 8 log'ų peržiūros ir 2 shell'ai.

### Certificates

Laukelis **Installed now** rodo išdavėją, subject, galiojimą, SAN, fingerprint ir ar raktas atitinka (paties rakto nerodo).

**Prašyti CA tiesiogiai.** step-ca provisioner slaptažodžio turėtojas paleidžia:

```bash
scripts/pki/new-token.sh <ca-url> <root-fingerprint> <name>     # papildomiems vardams EFDI_STEP_EXTRA_SANS
```

Tada Certificates, skirtukas **Replace certificates**, „Or ask the certificate authority directly“: CA URL, root fingerprint, token'as. Pod'as pasidaro raktą, patikrina CA root, pritaiko sertifikatą ir nustato `EFDI_STEP_CA_URL`, kad jį atnaujintų `cert-renewer`. Pirma pasidarykite kopiją (`scripts/backup.sh`). Edge router'iams po vieną token'ą su `scripts/pki/request-cert.sh` arba installer'iu.

`cert-renewer` atnaujina sertifikatą, kai lieka trečdalis jo galiojimo (30 dienų sertifikatą nuo 20 dienos; kitą laiką nustato `EFDI_STEP_RENEW_BEFORE_SECONDS`), ir perkrauna router'į ir admin. `EFDI_STEP_CA_URLS` išvardija daugiau node CA; tylintis CA praleidžiamas, atsisakymas galutinis. Atšaukite visuose CA. Router'is tikrina CRL tik su `revocation_list` ([03 dok.](03-diegimas-ir-paruosimas.md)); kiekvieno CA `crl.idpURL` turi sutapti su vienu iš sertifikato CRL Distribution Points URI.

**Policy signer'is ir router CA** (reikalingi managed trust, pasirašytai topologijai ir router'ių invitation'ams; be jų `/api/pki/status` rodo, kad neparuošta):

```bash
scripts/pki/init-router-ca.sh <router-namespace> <root-cert> <root-key> "${POD_STATE_DIR}/pki"    # offline; root raktą laikykite offline
scripts/pki/init-policy-signer.sh <prefix>/<namespace> "${POD_STATE_DIR}/pki/router-ca-cert.pem" \
  "${POD_STATE_DIR}/pki/router-ca-key.pem" "${POD_STATE_DIR}/pki"
```

Nustatykite `EFDI_ROUTER_CA_CERT_PATH`, `EFDI_ROUTER_CA_KEY_PATH`, `EFDI_ROUTER_CA_CHAIN_PATH`, `EFDI_POLICY_SIGNER_CERT_PATH`, `EFDI_POLICY_SIGNER_KEY_PATH`, `EFDI_STEP_CA_STATE_PATH`, tada `./scripts/stop.sh admin-control && ./scripts/start.sh --service admin-control`.

Signer'is galioja **30 dienų** ir pats neatsinaujina (`health.sh` įspėja likus mažiau nei 10). Senus failus patraukite, skriptą paleiskite į naują katalogą, nukopijuokite cert (mode 644) ir raktą (640), savininkas `root:10001`, ir perkraukite admin konteinerį: jis montuoja kiekvieną failą atskirai. Signer'į, kurį išdavė node CA su path length (SAN tik `spiffe://<trust domain>/router/<data root>`, vardas `<gateway>-policy1`), atnaujina `swarm-cert-renewer`.

Jei jūsų išdavėjo CA turi `pathlen:0`, router CA darykite iš CA, leidžiančio vieną lygį žemiau. Toks router CA toliau CA deleguoti negali.

**Invitation'ai.** Sukurkite vienkartinį invitation router'io namespace (depth 0 edge router'iui), tada router'yje:

```bash
scripts/pki/enroll-router.sh https://<gateway>:1414 <router-namespace> "${BUNDLE_DIR}/identity" "${POD_STATE_DIR}/pki"
```

Raktai niekada nepalieka router'io.

**Swarm sertifikatas.** `scripts/pki/request-cert.sh` su vienkartiniu token'u įrašo jį į `zenoh/tls/swarm/` (`connect-cert.pem`, `connect-key.pem`, `efdi-ca-root.pem`). `swarm-cert-renewer` atnaujina likus 10 dienų (`EFDI_SWARM_CA_URL`, `EFDI_SWARM_CA_URLS`). `health.sh` įspėja likus mažiau nei 6 h. Router'ių vardus įrašykite į Trusted peers ir pridėkite ribą, pvz. `<router>: out=raw/**, ctl/**, _meta/**, _history/**, _backfill/**`.

## Kitos patikros

- `scripts/start.sh` paleidžia `config_check.py` failui `compose/.env`; `EFDI_CONFIG_STRICT=1` sustabdo paleidimą.
- TAK siuntimo eilė: `TAK_QUEUE_MAX_BYTES` (64 MiB); pirmiausia numetami seniausi įvykiai.
- Prieš diegdami prieigos taisyklių pakeitimus paleiskite `tests/smoke/loopback.sh`.
