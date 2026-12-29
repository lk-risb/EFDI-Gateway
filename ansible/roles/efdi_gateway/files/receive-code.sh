#!/bin/bash
# The code from two git bundles (the repository and its transformer submodule): no repository or credential is reached from this machine.
# usage: receive-code.sh <checkout> <repository URL to keep as origin> <code bundle> <transformer bundle>
set -e
cd "$1"
[ -d .git ] || git init -q -b main
git fetch -q --no-recurse-submodules "$3" +HEAD:refs/remotes/origin/main '+refs/tags/*:refs/tags/*'
if git rev-parse -q --verify HEAD >/dev/null; then git merge -q --ff-only refs/remotes/origin/main; else git checkout -q -B main refs/remotes/origin/main; fi
if git remote get-url origin >/dev/null 2>&1; then git remote set-url origin "$2"; else git remote add origin "$2"; fi
git config branch.main.remote origin
git config branch.main.merge refs/heads/main
git submodule -q init      # writes the address of .gitmodules down; without it `sync` below does nothing
# Into a ref: git fetches a commit that no ref names again, from the real address.
[ ! -e transformer/.git ] || git -C transformer fetch -q "$4" +HEAD:refs/remotes/origin/main
git -c protocol.file.allow=always -c submodule.transformer.url="$4" submodule update -q --init
git submodule -q sync      # transformer/ came from the bundle, which goes away: back to that address, for later updates
