#!/usr/bin/env bash
# 在暫存副本裡逐項破壞程式碼，確認 verify.sh 抓得到。不會動到工作目錄。
#
# 前端：副本裡有一份「真的複製」的 node_modules（只複製一次，不用 junction／symlink，所以任何 rm -rf 都碰不到主專案）。
# 它平常放在 $WORK/nm；只有 baseline 和前端破壞項目（檔案在 frontend/ 底下）才用 mv 換進 $WORK/p/frontend/node_modules，
# 跑完（或中斷）馬上換回來，所以 rm -rf "$WORK/p" 時裡面永遠沒有 node_modules。
# 前端破壞項目以 VERIFY_ONLY=frontend 只跑前端步驟（verify.sh 在這個模式絕不印 PASS）。
set -u
cd "$(dirname "$0")/.."

# 外部環境的值不能影響任何一次執行；只有前端破壞項目由下面的迴圈自己設定。
unset VERIFY_ONLY

MUTATIONS="scripts/mutations.txt"

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "FAIL: not a git repository"
  exit 1
fi

# 副本不含被忽略的 .venv、node_modules，verify.sh 可以用這個路徑找到主專案的環境
VERIFY_SOURCE_ROOT="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"
export VERIFY_SOURCE_ROOT

WORK=$(mktemp -d)
NM="$WORK/nm"

# 把 node_modules 從副本換回 $WORK/nm。失敗就中止，絕不在它還在 p 裡面時刪除。
release_nm() {
  if [ -e "$WORK/p/frontend/node_modules" ]; then
    mv "$WORK/p/frontend/node_modules" "$NM" || { echo "FAIL: cannot move node_modules out of the copy; refusing to delete"; exit 1; }
  fi
}
safe_rm_copy() {
  release_nm
  if [ -e "$WORK/p/frontend/node_modules" ]; then
    echo "FAIL: node_modules is still inside the copy; refusing to delete"
    exit 1
  fi
  rm -rf "$WORK/p"
}
cleanup() {
  release_nm
  if [ -e "$WORK/p/frontend/node_modules" ]; then
    echo "WARNING: node_modules still inside $WORK/p; leaving $WORK in place"
    return
  fi
  rm -rf "$WORK"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

fresh_copy() {
  safe_rm_copy
  mkdir -p "$WORK/p"
  git ls-files -co --exclude-standard -z | while IFS= read -r -d '' file; do
    [ -f "$file" ] || continue
    mkdir -p "$WORK/p/$(dirname "$file")"
    cp -p "$file" "$WORK/p/$file"
  done
  : >"$WORK/p/.mutation-copy" # tells verify.sh it runs inside a mutation copy
}

with_nm() {
  mv "$NM" "$WORK/p/frontend/node_modules" || { echo "FAIL: cannot move node_modules into the copy"; exit 1; }
}

SRC_NM="$VERIFY_SOURCE_ROOT/frontend/node_modules"
if [ ! -d "$SRC_NM" ]; then
  echo "FAIL: $SRC_NM not found; run npm ci in frontend first (the frontend mutations need it)"
  exit 1
fi
if [ -n "$(find "$SRC_NM" -type l -print -quit)" ]; then
  echo "FAIL: $SRC_NM contains links; refusing to copy it"
  exit 1
fi
START=$SECONDS
cp -r "$SRC_NM" "$NM" || { echo "FAIL: cannot copy node_modules"; exit 1; }
echo "node_modules copied in $((SECONDS - START))s"

fresh_copy
with_nm
START=$SECONDS
if ! (cd "$WORK/p" && bash scripts/verify.sh) >"$WORK/baseline.log" 2>&1; then
  tail -n 20 "$WORK/baseline.log"
  echo "FAIL: verify.sh does not pass on an unmodified copy"
  echo "A check may depend on ignored files such as installed packages."
  exit 1
fi
# The baseline must really have run the browser smoke tests, not skipped them.
if ! grep -q '^smoke results ok: ' "$WORK/baseline.log"; then
  tail -n 20 "$WORK/baseline.log"
  echo "FAIL: baseline passed but the smoke tests did not run"
  exit 1
fi
# A full run must end with PASS (a partial run ends with PARTIAL and also exits 0).
if [ "$(tail -n 1 "$WORK/baseline.log")" != "PASS" ]; then
  tail -n 20 "$WORK/baseline.log"
  echo "FAIL: verify.sh does not pass on an unmodified copy (last line is not PASS)"
  exit 1
fi
release_nm
echo "baseline: passes ($(grep '^smoke results ok: ' "$WORK/baseline.log")) in $((SECONDS - START))s"

total=0
missed=0
while IFS='|' read -r name file expr <&3; do
  case "$name" in ''|\#*) continue ;; esac
  total=$((total + 1))
  # Optional trailing "  ## expect: <regex>": the mutation counts as caught only if the log matches the regex,
  # so a frontend mutation cannot be "caught" by an unrelated error such as a compile error.
  expect=""
  case "$expr" in
    *"  ## expect: "*) expect="${expr##*  ## expect: }"; expr="${expr%%  ## expect: *}" ;;
  esac
  frontend=0
  case "$file" in frontend/*) frontend=1 ;; esac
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
  if [ "$frontend" = 1 ]; then
    with_nm
    export VERIFY_ONLY=frontend
  else
    unset VERIFY_ONLY
  fi
  START=$SECONDS
  (cd "$WORK/p" && bash scripts/verify.sh) >"$WORK/run.log" 2>&1
  status=$?
  secs=$((SECONDS - START))
  unset VERIFY_ONLY
  release_nm
  if [ "$status" -eq 0 ]; then
    echo "MISSED: $name"
    missed=$((missed + 1))
  elif [ -n "$expect" ] && ! grep -Eq -- "$expect" "$WORK/run.log"; then
    echo "WRONG REASON: $name (failed, but the log does not match: $expect) ::"
    tail -n 8 "$WORK/run.log" | sed 's/^/    /'
    missed=$((missed + 1))
  else
    echo "caught (${secs}s): $name :: $(grep -E '^FAIL' "$WORK/run.log" | tail -n 1)${expect:+ [matched: $expect]}"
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
