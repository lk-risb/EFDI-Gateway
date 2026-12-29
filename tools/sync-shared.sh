#!/usr/bin/env bash
# Copies the files in tools/shared-files.txt from this repo to the sibling repos that already have them (EFDI-Edge: same paths; EFDI-Allies:
# the C2 code under c2/, see the header of shared-files.txt). Dry run by default: prints what would change. --apply copies.
# Review each sibling's git diff afterwards; commit there yourself. A NEW shared file is copied by hand once (this copies only existing ones).
set -u
here="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=tools/_shared-map.sh
. "$here/tools/_shared-map.sh"
apply=0; [[ "${1:-}" == "--apply" ]] && apply=1
for repo in EFDI-Edge EFDI-Allies; do
    sib="$here/../$repo"
    [[ -d "$sib" ]] || { echo "skip $repo (not checked out next to this repo)"; continue; }
    while read -r f; do
        [[ -z "$f" || "$f" == \#* ]] && continue
        there="$(shared_path "$repo" "$f")" || continue
        [[ -f "$sib/$there" ]] || continue
        cmp -s "$here/$f" "$sib/$there" && continue
        if (( apply )); then cp "$here/$f" "$sib/$there" && echo "copied  $repo: $there"; else echo "differs $repo: $there"; fi
    done < "$here/tools/shared-files.txt"
done
(( apply )) || echo "(dry run; --apply to copy)"
