#!/usr/bin/env bash
# 在暫存副本裡逐項破壞程式碼，確認 verify.sh 抓得到。不會動到工作目錄。
set -u
cd "$(dirname "$0")/.."

MUTATIONS="scripts/mutations.txt"

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "FAIL: not a git repository"
  exit 1
fi

# 副本不含被忽略的 .venv、node_modules，verify.sh 可以用這個路徑找到主專案的環境
VERIFY_SOURCE_ROOT="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"
export VERIFY_SOURCE_ROOT

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

fresh_copy() {
  rm -rf "$WORK/p"
  mkdir -p "$WORK/p"
  git ls-files -co --exclude-standard -z | while IFS= read -r -d '' file; do
    [ -f "$file" ] || continue
    mkdir -p "$WORK/p/$(dirname "$file")"
    cp -p "$file" "$WORK/p/$file"
  done
}

fresh_copy
if ! (cd "$WORK/p" && bash scripts/verify.sh) >"$WORK/baseline.log" 2>&1; then
  tail -n 20 "$WORK/baseline.log"
  echo "FAIL: verify.sh does not pass on an unmodified copy"
  echo "A check may depend on ignored files such as installed packages."
  exit 1
fi
echo "baseline: passes"

total=0
missed=0
while IFS='|' read -r name file expr <&3; do
  case "$name" in ''|\#*) continue ;; esac
  total=$((total + 1))
  fresh_copy
  target="$WORK/p/$file"
  if [ ! -f "$target" ]; then
    echo "NOT APPLIED: $name ($file not found)"
    missed=$((missed + 1))
    continue
  fi
  sed "$expr" "$target" >"$target.new" && mv "$target.new" "$target"
  if cmp -s "$file" "$target"; then
    echo "NOT APPLIED: $name (sed changed nothing)"
    missed=$((missed + 1))
    continue
  fi
  if (cd "$WORK/p" && bash scripts/verify.sh) >"$WORK/run.log" 2>&1; then
    echo "MISSED: $name"
    missed=$((missed + 1))
  else
    echo "caught: $name :: $(grep -E '^FAIL' "$WORK/run.log" | tail -n 1)"
  fi
done 3<"$MUTATIONS"

if [ "$total" -eq 0 ]; then
  echo "FAIL: no mutations listed in $MUTATIONS"
  exit 1
fi
if [ "$missed" -gt 0 ]; then
  echo "FAIL: $missed of $total mutation(s) not caught"
  exit 1
fi
echo "PASS: all $total mutation(s) caught"
