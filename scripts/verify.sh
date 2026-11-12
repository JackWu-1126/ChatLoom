#!/usr/bin/env bash
# ChatLoom 的驗證入口。只有最後印出 PASS 才算通過。
# 通過不代表 LINE、Meta、Claude API 的真實串接正常：測試裡都是 mock 或假替身。
set -u
cd "$(dirname "$0")/.."

# worktree 和 check-verify.sh 的副本都沒有 .venv，要取用主專案的環境；程式碼仍是目前目錄的版本。
if [ -n "${VERIFY_SOURCE_ROOT:-}" ]; then
  SOURCE_ROOT="$VERIFY_SOURCE_ROOT"
  IN_MUTATION_COPY=1
else
  SOURCE_ROOT="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"
  IN_MUTATION_COPY=0
fi

# 只給 check-verify.sh 用：副本裡只跑前端步驟，並且絕不印出 PASS。
# 需要副本裡有 .mutation-copy（只有 check-verify.sh 會建立，git 不追蹤），所以一般的 verify.sh（含 pre-push）不可能用它跳過檢查。
PARTIAL=""
# VERIFY_ONLY=backend-file 同樣只給 check-verify.sh：只跑後端測試的一個檔案（VERIFY_FOCUS_FILE，例如 tests/test_x.py），用和完整步驟相同的 $PY 與指令。
FOCUS_FILE=""
case "${VERIFY_ONLY:-}" in
  frontend|backend-file)
    if [ "$IN_MUTATION_COPY" = 1 ] && [ -f .mutation-copy ]; then
      PARTIAL="$VERIFY_ONLY"
      if [ "$PARTIAL" = backend-file ]; then
        FOCUS_FILE="${VERIFY_FOCUS_FILE:-}"
        case "$FOCUS_FILE" in
          tests/*.py) ;;
          *) echo "FAIL: VERIFY_ONLY=backend-file needs VERIFY_FOCUS_FILE=tests/<file>.py"; exit 1 ;;
        esac
      fi
    else
      echo "FAIL: VERIFY_ONLY is only allowed inside a check-verify.sh mutation copy"
      exit 1
    fi
    ;;
esac

PY="$SOURCE_ROOT/backend/.venv/Scripts/python.exe"
if [ ! -x "$PY" ]; then
  echo "FAIL: backend virtual environment not found at $PY"
  exit 1
fi

# 遷移檢查用暫存資料庫，不碰開發用的 backend/chatloom.db；平行驗證也不會互相覆蓋。
SCRATCH="$(mktemp -d)"
trap 'rm -rf "$SCRATCH"' EXIT
MIGRATION_DB="sqlite:///$(cygpath -m "$SCRATCH")/migration-check.db"

export PY MIGRATION_DB IN_MUTATION_COPY FOCUS_FILE

backend_tests() {
  cd backend && "$PY" -m pytest -q -x ${FOCUS_FILE:+"$FOCUS_FILE"}
}

migrations_match_models() {
  cd backend &&
    CHATLOOM_DATABASE_URL="$MIGRATION_DB" "$PY" -m alembic upgrade head &&
    CHATLOOM_DATABASE_URL="$MIGRATION_DB" "$PY" -m alembic check
}

frontend_build() {
  cd frontend || return 1
  if [ ! -d node_modules ]; then
    if [ "$IN_MUTATION_COPY" = 1 ]; then
      # check-verify.sh 只在 baseline 和前端破壞項目才會放進 node_modules，其餘項目略過前端以省時間。
      echo "SKIPPED: no node_modules in the mutation copy"
      return 0
    fi
    npm ci || return 1
  fi
  # 建置完成後，用真實瀏覽器對暫存資料庫的後端跑冒煙測試；瀏覽器沒裝會失敗，不會跳過。
  # vite 失敗時印一行固定標記和結束碼（check-verify.sh 靠它分辨 node 異常結束與一般建置錯誤）；失敗照樣回傳失敗。
  npx tsc -b || return 1
  local vite_status=0
  npx vite build || vite_status=$?
  if [ "$vite_status" -ne 0 ]; then
    echo "vite build exited with status $vite_status"
    return 1
  fi
  bash e2e/run.sh
}

export -f backend_tests migrations_match_models frontend_build

# 每項一行，格式：名稱|指令。
CHECKS=(
  "backend tests|backend_tests"
  "migrations match models|migrations_match_models"
  "frontend build|frontend_build"
)

for check in "${CHECKS[@]}"; do
  name="${check%%|*}"
  command="${check#*|}"
  if [ "$PARTIAL" = frontend ] && [ "$name" != "frontend build" ]; then
    continue
  fi
  if [ "$PARTIAL" = backend-file ] && [ "$name" != "backend tests" ]; then
    continue
  fi
  echo "== $name"
  if ! bash -c "$command"; then
    echo "FAIL: $name"
    exit 1
  fi
done

if [ -n "$PARTIAL" ]; then
  echo "PARTIAL: $PARTIAL steps only, this is NOT a full verification"
  exit 0
fi
echo "PASS"
