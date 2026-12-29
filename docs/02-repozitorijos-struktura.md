# 02 — Repozitorijos struktūra

| Kelias | Turinys |
|---|---|
| `scripts/` | Diegimo, paleidimo, stabdymo, atnaujinimo, health, atsarginių kopijų ir sertifikatų script'ai (`scripts/pki/`) |
| `compose/` | Gateway'as: konteineriai, bridge'ai, valdymo procesai, console |
| `transformer/` | Vertimo programa, git submodule'is ([transformer](https://github.com/lk-risb/transformer)) ([01](01-architektura.md)) |
| `ansible/` | Ansible rolės ir playbook'ai ([16](16-ansible-diegimas.md)) |
| `examples/` | Router'io config'o šablonas, kurį render'ina console |
| `tools/` | Programuotojo įrankiai: patikros, release'ai, bendri failai, ASTERIX probe |
| `tests/` | Gateway'o testai. Transformer testai yra `transformer/tests/` |
| `docs/` | Šie dokumentai |

## `compose/`

| Kelias | Turinys |
|---|---|
| `docker-compose.yml` | Router'is, console, duomenų bazė ir proxy |
| `.env.example` | Nustatymų šablonas. `.env` saugo jūsų reikšmes ir nėra git'e |
| `zenoh-router/` | Router'io image ir patch'ai |
| `zenoh-admin/` | Console: `api/` (backend), `ui/` (frontend) |
| `bridges/vendors/` | Po aplanką kiekvienam šaltiniui ar C2 sistemai |
| `layers/vendors/` | NFFI, FFI ir TAK alert layer'iai |
| `protocols/vendors/` | Tik gateway'o moduliai: fusion servisas, perdavimo taisyklės, feed lease, sienų duomenys |
| `control/` | `supervisor`, `admin_control`, `presence`, pranešimai, atsarginės kopijos, atnaujinimai |
| `certs/`, `state/`, `venv/`, `generated/` | Sukuriami host'e, git'e jų nėra |

## `transformer/`

| Kelias | Turinys |
|---|---|
| `engine.py`, `main.py` | Vykdo route'us: `transformer/main.py <route>` |
| `direct.py` | Vykdo decoder'į tiesiai į C2 be Zenoh |
| `protocols/vendors/` | ASTERIX, SAPIENT, STANAG, NFFI, FFI, CoT, NVG, AARTOS ir bendri formatai, jų route'ai ir `.proto` failai |
| `layers/vendors/` | Kaip atrodo TAK ir SitaWare objektai |
| `fusion/` | Taisyklės, kada du track'ai yra vienas objektas |
| `control/` | Namespace ir Zenoh autentifikacijos pagalbiniai moduliai |
