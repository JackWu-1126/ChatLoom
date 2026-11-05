#!/usr/bin/env bash
# 在一次性的 PostgreSQL 16 容器上跑後端 pytest 與遷移檢查（verify.sh 只跑 SQLite）。
# 最後一行：PASS / FAIL: <哪一步> / SKIPPED: <原因>
# exit code：0 = PASS，1 = FAIL，2 = SKIPPED（docker 指令不存在或 daemon 連不上；不代表通過）
# 可調環境變數：VERIFY_PG_READY_TIMEOUT（等待就緒的秒數上限，預設 60）、VERIFY_SOURCE_ROOT（同 verify.sh）。
# 只建立並清掉自己的容器（名稱含隨機字尾、埠由 Docker 配置、tmpfs 資料目錄，不留卷），不碰其他容器、映像、卷。
# 通過不代表 LINE、Meta、Claude API 的真實串接正常。
set -u
cd "$(dirname "$0")/.."

# Git Bash 會把 /var/lib/... 這種參數改寫成 Windows 路徑，docker 會因此拒絕。
export MSYS_NO_PATHCONV=1

IMAGE="postgres:16-alpine"
READY_TIMEOUT="${VERIFY_PG_READY_TIMEOUT:-60}"

skip() { echo "SKIPPED: $1"; exit 2; }

command -v docker >/dev/null 2>&1 || skip "docker command not found"
timeout 30 docker info >/dev/null 2>&1 || skip "cannot connect to the Docker daemon"

if [ -n "${VERIFY_SOURCE_ROOT:-}" ]; then
  SOURCE_ROOT="$VERIFY_SOURCE_ROOT"
else
  SOURCE_ROOT="$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")"
fi
PY="$SOURCE_ROOT/backend/.venv/Scripts/python.exe"
if [ ! -x "$PY" ]; then
  echo "FAIL: backend virtual environment not found at $PY"
  exit 1
fi

# NAME 在 trap 之前決定，cleanup 一律用它清：就算 docker run 執行到一半被中斷、容器 ID 還沒回來，也清得到。
# NAME 帶本行程的 pid 與隨機數，是自己專屬的，不會清到別人的容器；容器還沒建立時 rm 失敗無害。
NAME="chatloom-verify-pg-$$-$RANDOM"
PGPASS="pw$RANDOM$RANDOM"
CHILD=""
ERRF="$(mktemp)"
cleanup() {
  # 清理期間忽略 INT/TERM：Ctrl-C 會送給整個行程群組，docker 子程序若被它中斷，bash 會跟著結束而漏掉清理。
  trap '' INT TERM
  trap - EXIT
  # 先停子程序（Windows 原生 python.exe 要用 /usr/bin/kill -f，bash 內建 kill 沒有 -f），再清容器。
  if [ -n "$CHILD" ]; then
    /usr/bin/kill -f "$CHILD" >/dev/null 2>&1
    wait "$CHILD" >/dev/null 2>&1
  fi
  docker rm -f -v "$NAME" >/dev/null 2>&1
  rm -f "$ERRF"
  return 0
}
trap 'cleanup' EXIT
trap 'cleanup; printf "\nFAIL: interrupted\n"; exit 130' INT
trap 'cleanup; printf "\nFAIL: terminated\n"; exit 143' TERM

fail() { echo "FAIL: $1"; exit 1; }

# stdout 與 stderr 分開收：映像拉取進度、daemon 警告都走 stderr，不能當成失敗；成不成功只看 exit code。
docker run -d --rm --name "$NAME" \
  --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_PASSWORD="$PGPASS" -e POSTGRES_USER=verify \
  -p 127.0.0.1::5432 "$IMAGE" >/dev/null 2>"$ERRF"
RUN_RC=$?
if [ "$RUN_RC" -ne 0 ]; then
  cat "$ERRF"
  fail "start postgres container"
fi

# 埠開了不代表可用：init 階段會先開只聽 unix socket 的暫時伺服器再重啟，
# 所以要在容器內用 TCP 實際連線一次，確認的是最終的伺服器。
ready=0
deadline=$((SECONDS + READY_TIMEOUT))
while [ "$SECONDS" -lt "$deadline" ]; do
  if timeout 10 docker exec "$NAME" psql -h 127.0.0.1 -U verify -d postgres -tAc "select 1" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
[ "$ready" = 1 ] || fail "postgres not ready within ${READY_TIMEOUT}s"

PORT="$(docker port "$NAME" 5432/tcp | head -n1 | sed 's/.*://')"
[ -n "$PORT" ] || fail "find mapped postgres port"

# pytest 與遷移檢查各用一個資料庫：conftest 會 drop/create 全部資料表，不能污染遷移檢查的空庫。
for d in verify_tests verify_migration; do
  docker exec "$NAME" createdb -U verify "$d" || fail "create database $d"
done
BASE="postgresql+psycopg://verify:$PGPASS@127.0.0.1:$PORT"

export PYTHONDONTWRITEBYTECODE=1

# 每步放到背景再 wait，收到訊號時 trap 才會立刻執行；子 shell 用 exec，$! 就是實際的 python 行程。
step() {
  local label="$1"; shift
  echo "== $label"
  (cd backend && exec "$@") &
  CHILD=$!
  wait "$CHILD" || { CHILD=""; fail "$label"; }
  CHILD=""
}

export CHATLOOM_TEST_DATABASE_URL="$BASE/verify_tests"
step "backend tests (postgres)" "$PY" -m pytest -q -x -rs -p no:cacheprovider
unset CHATLOOM_TEST_DATABASE_URL

export CHATLOOM_DATABASE_URL="$BASE/verify_migration"
step "alembic upgrade head (postgres)" "$PY" -m alembic upgrade head
step "migrations match models (postgres)" "$PY" -m alembic check

echo "PASS"
