# 14. Tęstinė integracija

## Patikra savo kompiuteryje

```bash
tools/check.sh
```

Ji paleidžia Python testus, shellcheck, konsolės type-check, lint ir build, tarpų patikrą ir gitleaks. Reikia `shellcheck`, `pnpm`, `gitleaks` ir Python su mūsų paketais `compose/zenoh-admin/.venv` aplanke (`PYTHON=<path>` parenka kitą). Jei paketų nėra, skriptas parodo diegimo komandą. Trūkstamas įrankis yra klaida.

Veikiantį gateway'ų tikrinkite su `scripts/health.sh`.

## Workflow'ai

Failai yra `.github/workflows/`. Jie paleidžiami po push ir pull request į `main`.

| Workflow'as | Ką tikrina |
|---|---|
| `shellcheck.yml` | visus `.sh` failus (`-S warning`) |
| `compose-validate.yml` | ar `compose/docker-compose.yml` sugeneruojamas be klaidų |
| `zenoh-admin-frontend.yml` | `pnpm build`, `type-check`, `lint` kataloge `compose/zenoh-admin/ui` |
| `docker-build.yml` | ar susibuild'ina console image; router'io image build ir Zenoh tapatybės bei ACL loopback testas su tuo image |
| `python-tests.yml` | testus su PostgreSQL, kompiliavimą, launcher'io kelius, informacinį mypy |
| `security.yml` | gitleaks per visą istoriją (kiekvienoje šakoje); trivy, pip-audit, pnpm audit (pull request'uose, kas savaitę, rankiniu paleidimu) |

Jei git serveris neturi runner'ių, workflow'ą paleiskite savo kompiuteryje su [act](https://nektosact.com) ir Docker, švariame klone:

```bash
act push -W .github/workflows/python-tests.yml -P ubuntu-latest=catthehacker/ubuntu:act-24.04
```

`docker-build.yml` dar reikia `--container-options "-v /tmp:/tmp"`: iš ten failus skaito jo paleisti konteineriai. Šiame image'e nėra `shellcheck`, kurio reikia `shellcheck.yml`.

CI nepaleidžia bridge'ų su tikrais šaltiniais.
