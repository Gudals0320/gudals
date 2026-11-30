#!/usr/bin/env bash
# 하위 폴더의 이력을 원래 저장소로 밀어 올린다: parser/ -> parse-cli, doi-get/ -> doi-get (각 main).
# 사용: scripts/sync-mirrors.sh [parser|doi-get]   (빼면 둘 다)
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
declare -A REMOTE=([parser]=parse-cli [doi-get]=doi-get)
targets=("${@:-parser doi-get}")
for dir in ${targets[@]}; do
  remote=${REMOTE[$dir]:?"모르는 폴더: $dir"}
  echo "== $dir/ -> $remote main"
  git subtree push --prefix="$dir" "$remote" main
done
