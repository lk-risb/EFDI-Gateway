#!/usr/bin/env bash
# Every check of the code itself, as CI runs it: tests, linters, console build, secret scan. For a developer's machine, not for a gateway
# (a running gateway is checked by scripts/health.sh). Needs shellcheck, pnpm, gitleaks and a Python with our packages: compose/zenoh-admin/.venv,
# or another one with PYTHON=<path>. A tool that is missing is a failure, not a skipped check.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
venv=compose/zenoh-admin/.venv
PYTHON="${PYTHON:-$venv/bin/python}"
if ! "$PYTHON" -c 'import fastapi, lxml, pytest, zenoh' 2>/dev/null; then
    echo "$PYTHON does not have our packages. Install them once:" >&2
    echo "  python3 -m venv $venv && $venv/bin/pip install --require-hashes -r compose/requirements.lock && $venv/bin/pip install pytest lxml" >&2
    exit 1
fi
failed=()
check() {   # check <name> <command...>
    local name="$1"; shift
    echo "== $name"
    "$@" || failed+=("$name")
}
in_ui() { (cd compose/zenoh-admin/ui && "$@"); }
export PYTHONPATH="transformer:transformer/control:compose/generated:compose/generated/protocols:compose:compose/control"

mapfile -d '' -t shell_files < <(git ls-files -co --exclude-standard -z -- '*.sh')
check "Python tests" "$PYTHON" -m pytest -q tests transformer/tests
check "shellcheck" shellcheck "${shell_files[@]}"
check "console packages" in_ui pnpm install --frozen-lockfile
check "console build" in_ui pnpm build           # first: it writes routeTree.gen.ts, which the type-check reads
check "console type-check" in_ui pnpm type-check
check "console lint" in_ui pnpm lint
check "whitespace" git --no-pager diff --check
check "secret scan" gitleaks git . --config .gitleaks.toml --no-banner --redact=100 --log-level warn
[ "${#failed[@]}" -eq 0 ] || { printf 'FAILED: %s\n' "${failed[@]}"; exit 1; }
echo "all checks passed"
