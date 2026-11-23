#!/usr/bin/env bash
# 在暫存副本裡逐項破壞程式碼，確認 verify.sh 抓得到。不會動到工作目錄。
#
# 用法：
#   bash scripts/check-verify.sh                  完整模式（預設）：跑 mutations.txt 的每一項，全部抓到才印 PASS。
#   bash scripts/check-verify.sh --quick          快速模式：只跑「破壞目標在改動檔案裡」的項目，加上 #spot 抽查項目。
#         --base REF                              快速模式的比較基底（預設 master 與 HEAD 的 merge-base）。
#         --allow-unmapped                        快速模式遇到對不到任何項目的測試／e2e／scripts 改動時，不要拒絕，改成列為「未覆蓋」。
#         --list                                  只列出會跑哪些項目和原因，不執行（只用於快速模式）。
#   --no-focus                                    不要先跑目標測試檔，每個後端項目都直接跑整套（最嚴格；預設會先跑，見下面「先跑目標檔」）。
#   bash scripts/check-verify.sh --resume         接著上次被中斷（或 ENV ERROR）的那一次跑；commit、mutations.txt、工作目錄、參數都必須和上次相同。
#
# 最後一行：
#   PASS      完整模式，全部項目都被抓到。
#   PARTIAL   快速模式（只跑了部分項目），絕不印 PASS；內容會列出挑了哪些、為什麼。
#   FAIL      有項目沒被抓到（MISSED／NOT APPLIED／WRONG REASON），或 baseline 不過。
#   ENV ERROR 環境問題（fork 失敗、0xC000012D、磁碟不足、行程被砍、node/libuv 在建置後當掉…）：不算 caught 也不算 MISSED，已完成的結果存著，用 --resume 接續。
#             node 當掉只認兩種：libuv assertion（Assertion failed 加 src/win|unix/*.c 路徑），或 "✓ built" 加 verify.sh 印的 "vite build exited with status N"（N>=128 或負值）。
#             冒煙測試失敗、tsc 錯誤、vite 一般錯誤（N=1）一律不算環境問題。
#   INTERRUPTED 被 Ctrl+C／終止訊號中斷，同樣可以 --resume。
#
# 暫存：這次的所有暫存（副本、node_modules、verify.sh／e2e 的 mktemp）都在同一個 $WORK 底下（TMPDIR 指到 $WORK/tmp），
#   結束（成功、失敗、Ctrl+C）時整個刪掉。只刪這次自己建立的路徑，不用萬用字元。
# 先跑目標檔（focused）：後端項目的 expect 若剛好只指向一個 tests/<檔>.py（以 "FAILED tests/" 開頭、沒有 | 交替），
#   先在副本裡用 VERIFY_ONLY=backend-file 只跑那個檔（verify.sh 用同一個 $PY 與 pytest -q -x）。該檔失敗且 log 符合 expect 就算 caught (focused)；
#   通過、或失敗但不符合 expect，一律再跑完整 verify.sh 才判定（MISSED／WRONG REASON／caught）；環境問題照舊印 ENV ERROR 停下。
#   focused 只會把「整套的第一個失敗符合 expect」放寬為「目標檔的第一個失敗符合 expect」；--no-focus 可關掉。
# 開跑前會檢查 mutations.txt 和 scripts/*.txt 有沒有 \r（CRLF）：有就印 ENV ERROR 停下，不建立副本。
# 前端：副本裡有一份「真的複製」的 node_modules（只複製一次，不用 junction／symlink，所以任何 rm -rf 都碰不到主專案）。
#   它平常放在 $WORK/nm；只有 baseline 和前端破壞項目（檔案在 frontend/ 底下）才用 mv 換進 $WORK/p/frontend/node_modules，
#   跑完（或中斷）馬上換回來，所以 rm -rf "$WORK/p" 時裡面永遠沒有 node_modules。
#   前端破壞項目以 VERIFY_ONLY=frontend 只跑前端步驟（verify.sh 在這個模式絕不印 PASS）。
# 快照：開始時把專案複製到 $WORK/src，之後還原、重建副本、判斷 NOT APPLIED 都只讀快照（範本 v5）。
#   跑的途中改檔案或切換分支，不會混進這一輪的結果；結束時專案檔案和快照不同就印 NOTE。
# 項目之間：副本只建一次。每項跑完把被改的那個檔案從快照還原，刪掉不在追蹤清單裡的產物（__pycache__、dist、資料庫…），
#   再用清單和 sha1 比對整個副本；對不上就整份重建（"reset fallback"）。所以前一項的任何殘留都不會影響下一項。
set -u
cd "$(dirname "$0")/.."

# 外部環境的值不能影響任何一次執行；只有前端破壞項目由下面的迴圈自己設定。
unset VERIFY_ONLY VERIFY_FOCUS_FILE

MUTATIONS="scripts/mutations.txt"

QUICK=0
RESUME=0
LIST=0
FOCUS=1
ALLOW_UNMAPPED=0
BASE_REF=""
while [ $# -gt 0 ]; do
  case "$1" in
    --quick) QUICK=1 ;;
    --resume) RESUME=1 ;;
    --list) LIST=1 ;;
    --no-focus) FOCUS=0 ;;
    --allow-unmapped) ALLOW_UNMAPPED=1 ;;
    --base) shift; BASE_REF="${1:-}"; [ -n "$BASE_REF" ] || { echo "FAIL: --base needs a ref"; exit 1; } ;;
    -h|--help) sed -n 2,35p "$0"; exit 0 ;;
    *) echo "FAIL: unknown argument: $1 (see --help)"; exit 1 ;;
  esac
  shift
done
if [ "$QUICK" = 0 ] && { [ "$LIST" = 1 ] || [ "$ALLOW_UNMAPPED" = 1 ] || [ -n "$BASE_REF" ]; }; then
  echo "FAIL: --list, --allow-unmapped and --base only apply to --quick"
  exit 1
fi

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "FAIL: not a git repository"
  exit 1
fi

# 清單檔含 \r 時 sed 和 expect 都會對不上（曾經 274 項全部誤判）：在做任何事之前就停下。
for listfile in "$MUTATIONS" scripts/*.txt; do
  [ -f "$listfile" ] || continue
  # 先用 tr 把 \r 換成 \001：Git Bash 的 grep $'\r' 會變成空樣式而全部命中，awk 直接讀檔又會吃掉 \r。
  crline="$(tr '\r' '\001' <"$listfile" | awk '/\001/ { print NR; exit }')"
  if [ -n "$crline" ]; then
    echo "ENV ERROR: $listfile line $crline contains a carriage return (CRLF); fix the line endings (LF only) and run again. Nothing was started."
    echo "ENV ERROR"
    exit 2
  fi
done

# 副本不含被忽略的 .venv、node_modules，verify.sh 可以用這個路徑找到主專案的環境
VERIFY_SOURCE_ROOT="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"
export VERIFY_SOURCE_ROOT

# ---------------------------------------------------------------- 讀 mutations.txt
NAMES=(); FILES=(); EXPRS=(); EXPECTS=(); SPOTS=()
while IFS='|' read -r name file expr <&3; do
  case "$name" in
    "#spot: "*) SPOTS+=("${name#\#spot: }"); continue ;;
    ''|\#*) continue ;;
  esac
  # Optional trailing "  ## expect: <regex>": the mutation counts as caught only if the log matches the regex,
  # so a frontend mutation cannot be "caught" by an unrelated error such as a compile error.
  expect=""
  case "$expr" in
    *"  ## expect: "*) expect="${expr##*  ## expect: }"; expr="${expr%%  ## expect: *}" ;;
  esac
  NAMES+=("$name"); FILES+=("$file"); EXPRS+=("$expr"); EXPECTS+=("$expect")
done 3<"$MUTATIONS"
TOTAL=${#NAMES[@]}
# 名稱是接續進度的鍵，也是回報的名字：重複就拒絕（否則第二項可能被當成「已完成」而沒執行）。
DUPES="$(printf '%s\n' "${NAMES[@]+"${NAMES[@]}"}" | LC_ALL=C sort | uniq -d)"
if [ -n "$DUPES" ]; then
  echo "FAIL: duplicate mutation name(s) in $MUTATIONS:"
  printf '  %s\n' "$DUPES"
  exit 1
fi
if [ "$TOTAL" -eq 0 ]; then
  echo "FAIL: no mutations listed in $MUTATIONS"
  exit 1
fi

# ---------------------------------------------------------------- 快速模式的挑選
SELECTED=()   # 要跑的項目索引
REASONS=()    # 和 SELECTED 對應的原因
select_item() { # index reason
  local i="$1" j
  for j in "${!SELECTED[@]}"; do
    if [ "${SELECTED[$j]}" = "$i" ]; then
      case "${REASONS[$j]}" in *"$2"*) ;; *) REASONS[$j]="${REASONS[$j]}; $2" ;; esac
      return
    fi
  done
  SELECTED+=("$i"); REASONS+=("$2")
}

# 完整檔案清單：追蹤的加上沒被忽略的新檔，只留實際存在的一般檔案（和副本一致）。
tree_files() { # NUL-separated
  git ls-files -co --exclude-standard -z | while IFS= read -r -d '' file; do
    [ -f "$file" ] && printf '%s\0' "$file"
  done
}

# 會影響偵測的檔案：測試、冒煙測試、驗證腳本、測試／建置設定。快速模式沒有項目能檢查這些改動本身。
is_risky() {
  case "$1" in
    backend/tests/*|frontend/e2e/*|scripts/*|backend/conftest.py|backend/pytest.ini|backend/pyproject.toml|backend/setup.cfg|backend/tox.ini|backend/requirements*.txt|.githooks/*) return 0 ;;
    pytest.ini|tox.ini|setup.cfg|pyproject.toml|conftest.py) return 0 ;;
    frontend/tsconfig*|frontend/package.json|frontend/package-lock.json|frontend/vite.config*|frontend/playwright.config*) return 0 ;;
  esac
  return 1
}

UNCOVERED=(); IGNORED=(); RISKY=()
if [ "$QUICK" = 1 ]; then
  if [ -z "$BASE_REF" ]; then
    git rev-parse --verify -q master >/dev/null || { echo "FAIL: no master branch to compare with; pass --base REF"; exit 1; }
    BASE_REF="$(git merge-base HEAD master)" || { echo "FAIL: cannot find a merge-base with master; pass --base REF"; exit 1; }
  fi
  BASE_SHA="$(git rev-parse --verify -q "$BASE_REF^{commit}")" || { echo "FAIL: unknown base: $BASE_REF"; exit 1; }
  CHANGED=()
  # -z：檔名不經過 quotepath 轉成八進位（中文檔名才對得到目標和 is_risky）
  while IFS= read -r -d '' f; do [ -n "$f" ] && CHANGED+=("$f"); done < <( { git diff --no-renames --name-only -z "$BASE_SHA" --; git ls-files -o --exclude-standard -z; } | LC_ALL=C sort -z -u )
  echo "quick mode: base ${BASE_SHA:0:12}, ${#CHANGED[@]} changed file(s)"

  for f in "${CHANGED[@]}"; do
    hit=0
    # 1. 破壞目標就是這個檔案
    for i in "${!FILES[@]}"; do
      if [ "${FILES[$i]}" = "$f" ]; then select_item "$i" "targets changed file $f"; hit=1; fi
    done
    # 2. 項目的 expect／sed／名稱提到這個檔案（測試檔用檔名比對）
    key="$f"
    case "$f" in backend/tests/*|frontend/e2e/*|scripts/*) key="$(basename "$f")" ;; esac
    for i in "${!NAMES[@]}"; do
      [ "${FILES[$i]}" = "$f" ] && continue
      case "${NAMES[$i]}|${EXPRS[$i]}|${EXPECTS[$i]}" in
        *"$key"*) select_item "$i" "mentions changed file $f"; hit=1 ;;
      esac
    done
    # 會影響偵測的檔案：不論有沒有項目提到它，都不能讓快速模式默默放行。
    if is_risky "$f"; then RISKY+=("$f"); UNCOVERED+=("$f"); continue; fi
    [ "$hit" = 1 ] && continue
    case "$f" in
      *.md|docs/*|.gitignore)
        IGNORED+=("$f") ;;
      *)
        # 沒有任何破壞項目的檔案（例如沒有項目的程式碼）：只能照實列出。
        UNCOVERED+=("$f") ;;
    esac
  done

  if [ "${#RISKY[@]}" -gt 0 ] && [ "$ALLOW_UNMAPPED" = 0 ]; then
    echo "QUICK MODE REFUSED: these changed files can weaken detection (tests, smoke tests, scripts, test or build config); no quick selection can check them:"
    printf '  %s\n' "${RISKY[@]}"
    echo "Run the full mode (no arguments), or pass --allow-unmapped to accept that they stay unchecked (mutations that mention them are still selected)."
    echo "FAIL: quick mode refused"
    exit 1
  fi

  # 固定抽查
  for s in "${SPOTS[@]+"${SPOTS[@]}"}"; do
    found=0
    for i in "${!NAMES[@]}"; do
      if [ "${NAMES[$i]}" = "$s" ]; then select_item "$i" "fixed spot check"; found=1; fi
    done
    if [ "$found" = 0 ]; then echo "FAIL: #spot item not found in $MUTATIONS: $s"; exit 1; fi
  done
  if [ "${#SELECTED[@]}" -eq 0 ]; then
    echo "FAIL: quick mode selected no mutation (add #spot lines to $MUTATIONS)"
    exit 1
  fi
  # 依 mutations.txt 的順序跑
  ORDER=()
  for i in "${!NAMES[@]}"; do
    for j in "${!SELECTED[@]}"; do [ "${SELECTED[$j]}" = "$i" ] && ORDER+=("$i"); done
  done
else
  ORDER=("${!NAMES[@]}")
fi

print_selection() {
  if [ "$QUICK" = 1 ]; then
    echo "selected ${#ORDER[@]} of $TOTAL mutation(s):"
    for i in "${ORDER[@]}"; do
      for j in "${!SELECTED[@]}"; do
        [ "${SELECTED[$j]}" = "$i" ] && echo "  - ${NAMES[$i]}  [${REASONS[$j]}]"
      done
    done
    [ "${#UNCOVERED[@]}" -gt 0 ] && { echo "changed files NOT covered by any mutation:"; printf '  %s\n' "${UNCOVERED[@]}"; }
    [ "${#IGNORED[@]}" -gt 0 ] && { echo "changed files ignored (docs only):"; printf '  %s\n' "${IGNORED[@]}"; }
  fi
}
if [ "$LIST" = 1 ]; then
  print_selection
  echo "PARTIAL: --list only, nothing was run"
  exit 0
fi

# ---------------------------------------------------------------- 狀態檔（接著跑）
STATE_DIR="$(git rev-parse --absolute-git-dir)/check-verify"
mkdir -p "$STATE_DIR"
RESULTS="$STATE_DIR/results"
fingerprint() {
  {
    echo "head $(git rev-parse HEAD)"
    echo "mutations $(sha1sum <"$MUTATIONS" | cut -d' ' -f1)"
    echo "mode quick=$QUICK base=${BASE_SHA:-} allow=$ALLOW_UNMAPPED focus=$FOCUS"
    echo "tree"
    tree_files | xargs -0 sha1sum | LC_ALL=C sort -k2
  } | sha1sum | cut -d' ' -f1
}
FP="$(fingerprint)"
if [ "$RESUME" = 1 ]; then
  if [ ! -f "$STATE_DIR/fingerprint" ] || [ ! -f "$RESULTS" ]; then
    echo "FAIL: nothing to resume (no saved run in $STATE_DIR)"
    exit 1
  fi
  if [ "$(cat "$STATE_DIR/fingerprint")" != "$FP" ]; then
    echo "FAIL: refusing to resume: the commit, $MUTATIONS, the working tree or the mode changed since the saved run."
    echo "Start again without --resume (this discards the saved results)."
    exit 1
  fi
  echo "resuming: $(wc -l <"$RESULTS" | tr -d ' ') item(s) already done"
fi
done_status() { # name -> status or empty
  awk -F'\t' -v n="$1" '$1 == n { s = $2 } END { print s }' "$RESULTS"
}

# ---------------------------------------------------------------- 暫存
env_error() { # message
  echo "ENV ERROR: $1"
  echo "This is an environment problem, not a verdict on any mutation. Completed results are saved; fix the machine and run: bash scripts/check-verify.sh --resume"
  echo "ENV ERROR"
  exit 2
}
# 判斷不出是 caught 還是環境問題（verify.sh 失敗卻沒印 FAIL）：照實說，不假裝是環境問題。
# 把失敗的 log 留一份在狀態目錄（固定一個檔，每次覆蓋）；$WORK 還是整個刪掉。
save_failure_log() { # logfile; prints the path
  mkdir -p "$STATE_DIR" 2>/dev/null
  cp -f "$1" "$STATE_DIR/last-failure.log" 2>/dev/null && echo "$STATE_DIR/last-failure.log"
}
env_error_nofail() { # item name, logfile
  local kept; kept="$(save_failure_log "$2")"
  echo "ENV ERROR: while running \"$1\": verify.sh 失敗但沒有 FAIL 行：可能是這項其實被抓到（某個檢查失敗時沒印 FAIL），也可能是環境問題。請查看 log 再決定。"
  [ -n "$kept" ] && echo "log: $kept"
  echo "Completed results are saved; to retry this item run: bash scripts/check-verify.sh --resume"
  echo "ENV ERROR"
  exit 2
}

# mktemp 失敗時 WORK 會是空字串，之後的 rm -rf 會變成刪到別處；所以在設任何 trap 和刪除之前先確認。
WORK="$(mktemp -d)" || env_error "mktemp -d failed; nothing was created or deleted"
if [ -z "$WORK" ] || [ ! -d "$WORK" ]; then
  env_error "mktemp -d did not give a directory (\"$WORK\"); nothing was created or deleted"
fi
: >"$WORK/.check-verify-work" || env_error "cannot write in $WORK; nothing else was touched"
NM="$WORK/nm"
TMPROOT="$WORK/tmp"
mkdir -p "$TMPROOT"
export TMPDIR="$TMPROOT" # verify.sh 的 SCRATCH 和 e2e/run.sh 的 OUT 都建在這裡，會跟著 $WORK 一起刪掉
INTERRUPT=0

# 只刪「這次自己建立」的路徑：WORK 必須非空、是目錄、帶有我們寫的標記檔；要刪的路徑必須在 $WORK 底下。
work_ok() { [ -n "$WORK" ] && [ -d "$WORK" ] && [ -f "$WORK/.check-verify-work" ]; }
rm_in_work() { # path (must be below $WORK)
  work_ok || { echo "FAIL: refusing to delete: \"$WORK\" is not a directory made by this run"; return 1; }
  case "$1" in
    "$WORK"/?*) rm -rf -- "$1" ;;
    *) echo "FAIL: refusing to delete \"$1\": not below $WORK"; return 1 ;;
  esac
}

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
  rm_in_work "$WORK/p" || exit 1
}
cleanup() {
  work_ok || return 0
  if [ -e "$WORK/p/frontend/node_modules" ]; then
    if ! mv "$WORK/p/frontend/node_modules" "$NM" 2>/dev/null; then
      echo "WARNING: could not move node_modules out of the copy, so $WORK was NOT deleted (deleting it could reach the node_modules inside). Check it and delete it by hand: $WORK"
      return 0
    fi
  fi
  rm -rf -- "$WORK"
  if [ -e "$WORK" ]; then
    echo "WARNING: $WORK could not be fully removed (a file may be in use); delete it by hand: $WORK"
  fi
  if [ "$INTERRUPT" = 1 ]; then
    echo "INTERRUPTED: stopped before finishing; completed results are saved, continue with: bash scripts/check-verify.sh --resume"
  fi
}
trap cleanup EXIT
trap 'INTERRUPT=1; exit 130' INT TERM

# 判斷這次失敗是不是環境造成的。有就印原因。
ENV_PATTERN='WinError 1455|paging file|分頁檔|MemoryError|JavaScript heap out of memory|ENOMEM|out of memory|STATUS_COMMITMENT_LIMIT|3221225773|-1073741523|fork: (retry|Resource|Cannot|Invalid)|Resource temporarily unavailable|Cannot allocate memory|No space left on device|0xC000012D|0xc0000142|STATUS_DLL_INIT_FAILED|ENOSPC|EMFILE|Too many open files|couldn.t create (signal|pipe|child)|child_info_fork|Win32 error (8|1455)'
env_reason() { # status logfile
  local status="$1" log="$2" hit
  if [ "$status" -ge 128 ]; then echo "verify.sh was killed (exit status $status)"; return 0; fi
  hit="$(grep -Eaoi -m1 -- "$ENV_PATTERN" "$log" 2>/dev/null | head -n 1)"
  if [ -n "$hit" ]; then echo "log contains \"$hit\""; return 0; fi
  # node/libuv 在 Windows 上建置完成後當掉：A) libuv 內部 assertion（要有 src/win|unix/*.c 路徑，只印 "Assertion failed" 不算）；
  # B) 有 "✓ built"，且 verify.sh 印出的 "vite build exited with status N" 是異常結束（N >= 128 或負值）。
  # 冒煙測試、tsc 失敗，或 vite 一般錯誤（N = 1）都不算，照舊比對 expect。
  hit="$(grep -Eao -m1 -- 'Assertion failed: .*src[\/](win|unix)[\/][A-Za-z0-9_]+\.c' "$log" 2>/dev/null | head -n 1)"
  if [ -n "$hit" ]; then echo "node/libuv crashed (\"$hit\")"; return 0; fi
  if grep -aq '✓ built' "$log" 2>/dev/null; then
    hit="$(grep -Eao '^vite build exited with status -?[0-9]+[[:space:]]*$' "$log" 2>/dev/null | tail -n 1 | grep -Eo -- '-?[0-9]+')"
    if [ -n "$hit" ] && { [ "$hit" -ge 128 ] || [ "$hit" -lt 0 ]; }; then
      echo "node crashed after \"built\" (vite build exit status $hit)"; return 0
    fi
  fi
  if ! grep -aq '^FAIL' "$log"; then echo NOFAIL; return 0; fi
  return 1
}

# 一次 verify.sh 失敗後的環境判斷（focused 和完整共用）；是環境問題就印出並停下。
stop_if_env() { # status logfile item-name
  local reason
  if [ "$1" -ne 0 ] && reason="$(env_reason "$1" "$2")"; then
    tail -n 8 "$2" | sed 's/^/    /'
    if [ "$reason" = NOFAIL ]; then env_error_nofail "$3" "$2"; fi
    env_error "while running \"$3\": $reason"
  fi
}

# expect 剛好指向一個後端測試檔時印出 tests/<檔>.py，否則回傳 1（交替、多檔、零檔、非 pytest 的 FAILED 行都不算）。
focus_target() { # expect
  local e="$1" t
  case "$e" in *"|"*) return 1 ;; esac
  case "$e" in "FAILED tests/"*) ;; *) return 1 ;; esac
  [ "$(printf '%s' "$e" | grep -o 'tests/' | wc -l | tr -d ' ')" = 1 ] || return 1
  t="$(printf '%s' "$e" | grep -Eo '^FAILED tests/[A-Za-z0-9_]+\.py' | sed 's/^FAILED //')"
  [ -n "$t" ] || return 1
  printf '%s' "$t"
}

# ---------------------------------------------------------------- 副本
EXPECTED="$WORK/expected.txt"
MANIFEST_BASE="$WORK/manifest.base"
manifest() { (cd "$WORK/p" && find . -type f -not -path './frontend/node_modules/*' -print0 | LC_ALL=C sort -z | xargs -0 sha1sum); }

snapshot() {
  rm_in_work "$WORK/src" || return 1
  mkdir -p "$WORK/src" || return 1
  tree_files | while IFS= read -r -d '' file; do
    mkdir -p "$WORK/src/$(dirname "$file")" && cp -p "$file" "$WORK/src/$file" || exit 1
  done || return 1
  tree_files | tr '\0' '\n' | sed 's|^|./|' >"$WORK/src.list"
  src_manifest >"$WORK/src.sha"
}
src_manifest() { tree_files | xargs -0 -r sha1sum; }

fresh_copy() {
  safe_rm_copy
  mkdir -p "$WORK/p" || return 1
  cp -pR "$WORK/src/." "$WORK/p/" || return 1
  : >"$WORK/p/.mutation-copy" # tells verify.sh it runs inside a mutation copy
  cp "$WORK/src.list" "$EXPECTED"
  echo "./.mutation-copy" >>"$EXPECTED"
  LC_ALL=C sort -o "$EXPECTED" "$EXPECTED"
  manifest >"$MANIFEST_BASE" || return 1
}

# 只還原被改的檔案，再證明整個副本回到乾淨狀態；證明不了就整份重建。
RESET_FALLBACKS=0
reset_copy() { # relative path of the file the previous item changed
  local changed="$1" extra
  release_nm
  [ -n "$changed" ] && cp -p "$WORK/src/$changed" "$WORK/p/$changed"
  # 刪掉所有不在追蹤清單裡的檔案（__pycache__、dist、資料庫、測試輸出…）
  (cd "$WORK/p" && find . -type f -not -path './frontend/node_modules/*' | LC_ALL=C sort | comm -13 "$EXPECTED" - | tr '\n' '\0' | xargs -0 -r rm -f)
  if manifest 2>/dev/null | cmp -s - "$MANIFEST_BASE"; then
    return 0
  fi
  RESET_FALLBACKS=$((RESET_FALLBACKS + 1))
  echo "reset fallback: the copy did not match its clean state, rebuilding it"
  fresh_copy || env_error "cannot rebuild the copy"
}

with_nm() {
  mv "$NM" "$WORK/p/frontend/node_modules" || env_error "cannot move node_modules into the copy"
}

clear_tmp() { rm_in_work "$TMPROOT" || exit 1; mkdir -p "$TMPROOT"; }

# ---------------------------------------------------------------- 起跑前檢查
SRC_NM="$VERIFY_SOURCE_ROOT/frontend/node_modules"
if [ ! -d "$SRC_NM" ]; then
  echo "FAIL: $SRC_NM not found; run npm ci in frontend first (the frontend mutations need it)"
  exit 1
fi
if [ -n "$(find "$SRC_NM" -type l -print -quit)" ]; then
  echo "FAIL: $SRC_NM contains links; refusing to copy it"
  exit 1
fi
free_kb="$(df -Pk "$WORK" | awk 'NR == 2 { print $4 }')"
if [ -n "$free_kb" ] && [ "$free_kb" -lt 2097152 ]; then
  env_error "less than 2 GB free on the disk holding $WORK ($((free_kb / 1024)) MB)"
fi

# 起跑前檢查都過了才動狀態檔（不帶 --resume 會覆蓋上一次的進度）。
if [ "$RESUME" = 0 ]; then
  if [ -s "$RESULTS" ] || [ -f "$STATE_DIR/fingerprint" ]; then
    echo "note: discarding the unfinished saved run ($(wc -l <"$RESULTS" 2>/dev/null | tr -d ' ') item(s)); use --resume next time to continue it"
  fi
  : >"$RESULTS"
  echo "$FP" >"$STATE_DIR/fingerprint"
fi

print_selection
START=$SECONDS
cp -r "$SRC_NM" "$NM" || env_error "cannot copy node_modules (disk full or out of resources?)"
echo "node_modules copied in $((SECONDS - START))s"

START=$SECONDS
snapshot || env_error "cannot snapshot the project"
fresh_copy || env_error "cannot build the copy"
echo "copy built in $((SECONDS - START))s"
with_nm
START=$SECONDS
(cd "$WORK/p" && bash scripts/verify.sh) >"$WORK/baseline.log" 2>&1
bstatus=$?
if [ "$bstatus" -ne 0 ]; then
  tail -n 20 "$WORK/baseline.log"; echo "full log: $(save_failure_log "$WORK/baseline.log")"
  # 沒改過的副本都過不了：先看是不是環境問題（保留 verify.sh 的真實結束碼）。
  if reason="$(env_reason "$bstatus" "$WORK/baseline.log")" && [ "$reason" != NOFAIL ]; then
    env_error "baseline failed: $reason"
  fi
  echo "FAIL: verify.sh does not pass on an unmodified copy"
  echo "A check may depend on ignored files such as installed packages."
  exit 1
fi
# The baseline must really have run the browser smoke tests, not skipped them.
if ! grep -q '^smoke results ok: ' "$WORK/baseline.log"; then
  tail -n 20 "$WORK/baseline.log"; echo "full log: $(save_failure_log "$WORK/baseline.log")"
  echo "FAIL: baseline passed but the smoke tests did not run"
  exit 1
fi
# A full run must end with PASS (a partial run ends with PARTIAL and also exits 0).
if [ "$(tail -n 1 "$WORK/baseline.log")" != "PASS" ]; then
  tail -n 20 "$WORK/baseline.log"; echo "full log: $(save_failure_log "$WORK/baseline.log")"
  echo "FAIL: verify.sh does not pass on an unmodified copy (last line is not PASS)"
  exit 1
fi
release_nm
echo "baseline: passes ($(grep '^smoke results ok: ' "$WORK/baseline.log")) in $((SECONDS - START))s"
clear_tmp

# ---------------------------------------------------------------- 逐項
ran=0
missed=0
caught=0
skipped=0
n_focused=0
n_full=0
n_refull=0
LAST_FILE=""
RUN_START=$SECONDS
for i in "${ORDER[@]}"; do
  name="${NAMES[$i]}"; file="${FILES[$i]}"; expr="${EXPRS[$i]}"; expect="${EXPECTS[$i]}"

  prev=""
  [ "$RESUME" = 1 ] && prev="$(done_status "$name")" # 沒帶 --resume 不沿用任何舊結果
  if [ -n "$prev" ]; then
    skipped=$((skipped + 1))
    case "$prev" in caught) caught=$((caught + 1)) ;; *) missed=$((missed + 1)) ;; esac
    echo "already done ($prev): $name"
    continue
  fi
  ran=$((ran + 1))
  frontend=0
  case "$file" in frontend/*) frontend=1 ;; esac
  T0=$SECONDS
  reset_copy "$LAST_FILE"
  LAST_FILE=""
  T_RESET=$((SECONDS - T0))
  target="$WORK/p/$file"
  if [ ! -f "$target" ]; then
    echo "NOT APPLIED: $name ($file not found)"
    missed=$((missed + 1)); printf '%s\t%s\n' "$name" "not-applied" >>"$RESULTS"
    continue
  fi
  LAST_FILE="$file"
  sed "$expr" "$target" >"$target.new" && mv "$target.new" "$target"
  # 比較時忽略行尾（工作目錄是 CRLF，sed 轉成 LF 後 cmp 會誤以為有改）
  if cmp -s <(tr -d '\r' <"$WORK/src/$file") <(tr -d '\r' <"$target"); then
    echo "NOT APPLIED: $name (sed changed nothing)"
    missed=$((missed + 1)); printf '%s\t%s\n' "$name" "not-applied" >>"$RESULTS"
    continue
  fi
  # 先跑目標檔（只限後端項目、expect 剛好指向一個測試檔）。只有「失敗且符合 expect」才能直接算 caught，其餘一律再跑整套。
  mode=full; refocus=0
  if [ "$FOCUS" = 1 ] && [ "$frontend" = 0 ] && [ -n "$expect" ] && ftarget="$(focus_target "$expect")" && [ -f "$WORK/p/backend/$ftarget" ]; then
    START=$SECONDS
    (cd "$WORK/p" && VERIFY_ONLY=backend-file VERIFY_FOCUS_FILE="$ftarget" bash scripts/verify.sh) >"$WORK/focus.log" 2>&1
    fstatus=$?
    fsecs=$((SECONDS - START))
    stop_if_env "$fstatus" "$WORK/focus.log" "$name"
    if [ "$fstatus" -ne 0 ] && grep -Eq -- "$expect" "$WORK/focus.log"; then
      mode=focused; status=$fstatus; secs=$fsecs
      cp -f "$WORK/focus.log" "$WORK/run.log"
    else
      refocus=1 # 目標檔通過，或失敗但原因不符：不能憑它下結論，回頭跑整套
    fi
  fi
  if [ "$mode" = full ]; then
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
    stop_if_env "$status" "$WORK/run.log" "$name"
  fi
  label="$mode"
  if [ "$mode" = focused ]; then
    n_focused=$((n_focused + 1))
  else
    n_full=$((n_full + 1))
    [ "$refocus" = 1 ] && { n_refull=$((n_refull + 1)); label="full, after a focused run could not decide"; }
  fi
  if [ "$status" -eq 0 ]; then
    echo "MISSED: $name [$label]"
    missed=$((missed + 1)); printf '%s\t%s\n' "$name" "missed" >>"$RESULTS"
  elif [ -n "$expect" ] && ! grep -Eq -- "$expect" "$WORK/run.log"; then
    echo "WRONG REASON: $name [$label] (failed, but the log does not match: $expect) ::"
    tail -n 8 "$WORK/run.log" | sed 's/^/    /'
    missed=$((missed + 1)); printf '%s\t%s\n' "$name" "wrong-reason" >>"$RESULTS"
  else
    echo "caught ($label, ${secs}s, reset ${T_RESET}s): $name :: $(grep -E '^FAIL' "$WORK/run.log" | tail -n 1)${expect:+ [matched: $expect]}"
    caught=$((caught + 1)); printf '%s\t%s\n' "$name" "caught" >>"$RESULTS"
  fi
  clear_tmp
done
if ! src_manifest | cmp -s - "$WORK/src.sha"; then
  echo "NOTE: project files changed during the run; these results are for the snapshot taken at the start, not the current files"
fi
echo "mutation loop: ${ran} run, ${skipped} already done, in $((SECONDS - RUN_START))s; reset fallbacks: $RESET_FALLBACKS; judged by focused run: ${n_focused}, by full run: ${n_full} (of which ${n_refull} after an undecided focused run)"

rm -f "$STATE_DIR/fingerprint" "$RESULTS"
if [ "$missed" -gt 0 ]; then
  echo "FAIL: $missed of ${#ORDER[@]} mutation(s) not caught"
  exit 1
fi
if [ "$QUICK" = 1 ]; then
  echo "PARTIAL: quick mode, $caught of $TOTAL mutation(s) run and caught; this is NOT a full verification. Run without arguments for the full check."
  exit 0
fi
echo "PASS: all ${#ORDER[@]} mutation(s) caught"
