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

CID=""
CHILD=""
cleanup() {
  # 清理期間忽略 INT/TERM：Ctrl-C 會送給整個行程群組，docker 子程序若被它中斷，bash 會跟著結束而漏掉清理。
  trap '' INT TERM
  trap - EXIT
  # 容器要先清掉（最重要），再停子程序；kill -f 才殺得掉 Windows 原生的 python.exe。
  [ -n "$CID" ] && docker rm -f -v "$CID" >/dev/null 2>&1
  [ -n "$CHILD" ] && kill -f "$CHILD" >/dev/null 2>&1
  return 0
}
trap 'cleanup' EXIT
trap 'cleanup; echo "FAIL: interrupted"; exit 130' INT
trap 'cleanup; echo "FAIL: terminated"; exit 143' TERM

fail() { echo "FAIL: $1"; exit 1; }

PGPASS="pw$RANDOM$RANDOM"
NAME="chatloom-verify-pg-$$-$RANDOM"
RUN_OUT="$(docker run -d --rm --name "$NAME" \
  --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_PASSWORD="$PGPASS" -e POSTGRES_USER=verify \
  -p 127.0.0.1::5432 "$IMAGE" 2>&1)"
RUN_RC=$?
# 失敗時輸出是錯誤訊息而非 ID；只有 64 位十六進位才算自己的容器。
if [ "$RUN_RC" -ne 0 ] || ! [[ "$RUN_OUT" =~ ^[0-9a-f]{64}$ ]]; then
  echo "$RUN_OUT"
  fail "start postgres container"
fi
CID="$RUN_OUT"

# 埠開了不代表可用：init 階段會先開只聽 unix socket 的暫時伺服器再重啟，
# 所以要在容器內用 TCP 實際連線一次，確認的是最終的伺服器。
ready=0
deadline=$((SECONDS + READY_TIMEOUT))
while [ "$SECONDS" -lt "$deadline" ]; do
  if timeout 10 docker exec "$CID" psql -h 127.0.0.1 -U verify -d postgres -tAc "select 1" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
[ "$ready" = 1 ] || fail "postgres not ready within ${READY_TIMEOUT}s"

PORT="$(docker port "$CID" 5432/tcp | head -n1 | sed 's/.*://')"
[ -n "$PORT" ] || fail "find mapped postgres port"

# pytest 與遷移檢查各用一個資料庫：conftest 會 drop/create 全部資料表，不能污染遷移檢查的空庫。
for d in verify_tests verify_migration; do
  docker exec "$CID" createdb -U verify "$d" || fail "create database $d"
done
BASE="postgresql+psycopg://verify:$PGPASS@127.0.0.1:$PORT"

export PYTHONDONTWRITEBYTECODE=1

# 放到背景再 wait，收到訊號時 trap 才會立刻執行，不會等前景子程序結束。
echo "== backend tests (postgres)"
(cd backend && CHATLOOM_TEST_DATABASE_URL="$BASE/verify_tests" exec "$PY" -m pytest -q -x -rs -p no:cacheprovider) &
CHILD=$!
wait "$CHILD" || { CHILD=""; fail "backend tests (postgres)"; }
CHILD=""

echo "== migrations match models (postgres)"
(cd backend && export CHATLOOM_DATABASE_URL="$BASE/verify_migration" &&
  "$PY" -m alembic upgrade head && "$PY" -m alembic check) &
CHILD=$!
wait "$CHILD" || { CHILD=""; fail "migrations match models (postgres)"; }
CHILD=""

echo "PASS"
