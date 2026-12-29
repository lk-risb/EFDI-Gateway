#!/usr/bin/env bash
# Fails when a file listed in tools/shared-files.txt differs between this repo and a sibling checkout next to it.
# EFDI-Edge has the same paths; EFDI-Allies keeps the C2 code under c2/ (see the header of shared-files.txt). A file the sibling does not have is not checked.
set -u
here="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=tools/_shared-map.sh
. "$here/tools/_shared-map.sh"
bad=0
for repo in EFDI-Edge EFDI-Allies; do
    sib="$here/../$repo"
    [[ -d "$sib" ]] || { echo "skip $repo (not checked out next to this repo)"; continue; }
    while read -r f; do
        [[ -z "$f" || "$f" == \#* ]] && continue
        there="$(shared_path "$repo" "$f")" || continue
        [[ -f "$sib/$there" ]] || continue
        cmp -s "$here/$f" "$sib/$there" || { echo "DRIFT $repo: $there"; bad=1; }
    done < "$here/tools/shared-files.txt"
done
(( bad == 0 )) && echo "shared files identical"
exit "$bad"
