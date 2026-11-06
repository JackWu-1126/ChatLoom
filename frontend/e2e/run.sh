#!/usr/bin/env bash
# Browser smoke tests: a real backend (throwaway SQLite, random port) serving frontend/dist, driven by Playwright.
# Needs $PY (the backend venv's python, resolved by scripts/verify.sh) and a finished `vite build`.
# Reports, screenshots and traces go to a temp directory outside the repo: removed on success, kept and printed on failure.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
FRONTEND="$(dirname "$HERE")"
BACKEND="$FRONTEND/../backend"

if [ -z "${PY:-}" ] || [ ! -x "$PY" ]; then
  echo "FAIL: smoke tests need PY (backend venv python); run them through scripts/verify.sh"
  exit 1
fi
if [ ! -f "$FRONTEND/dist/index.html" ]; then
  echo "FAIL: frontend/dist is missing; run vite build first"
  exit 1
fi

cd "$FRONTEND" || exit 1
if ! node e2e/check-browser.mjs; then
  exit 1
fi

OUT="$(mktemp -d)"
PID=""
cleanup() {
  if [ -n "$PID" ]; then
    # The venv's python.exe may start the real interpreter as a child, so stop the whole tree.
    WINPID="$(cat "/proc/$PID/winpid" 2>/dev/null || true)"
    [ -n "$WINPID" ] && taskkill //F //T //PID "$WINPID" >/dev/null 2>&1
    /usr/bin/kill -f "$PID" >/dev/null 2>&1 || true
    PID=""
  fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# Set before any Python process starts: app.config would otherwise fall back to backend/chatloom.db.
export CHATLOOM_DATABASE_URL="sqlite:///$(cygpath -m "$OUT")/smoke.db"
export CHATLOOM_ADMIN_TOKEN="smoke-admin-token"
export CHATLOOM_SCHEDULER_INTERVAL=0 # scheduled broadcasts in the seed must never be sent
export CHATLOOM_AUTO_MIGRATE=1
# Even by mistake nothing may reach real services: no keys, and API bases point at a closed local port.
unset ANTHROPIC_API_KEY
export CHATLOOM_LINE_API_BASE="http://127.0.0.1:9" CHATLOOM_META_GRAPH_BASE="http://127.0.0.1:9"
case "$CHATLOOM_DATABASE_URL" in *smoke.db) ;; *) echo "FAIL: database url not set"; exit 1 ;; esac

PORT="$("$PY" -I -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')" || exit 1

fail() {
  echo "FAIL: smoke tests: $1"
  echo "Kept for inspection (screenshots, traces, backend.log, smoke.db): $(cygpath -m "$OUT")"
  exit 1
}

(cd "$BACKEND" && PYTHONPATH="$(cygpath -m "$BACKEND")" "$PY" "$HERE/seed.py") >"$OUT/seed.log" 2>&1 || { cat "$OUT/seed.log"; fail "seeding failed"; }

(cd "$BACKEND" && exec "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" --log-level warning) >"$OUT/backend.log" 2>&1 &
PID=$!

for _ in $(seq 1 60); do
  curl -fs "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1 && break
  kill -0 "$PID" 2>/dev/null || { cat "$OUT/backend.log"; fail "backend exited early"; }
  sleep 0.5
done
curl -fs "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1 || { cat "$OUT/backend.log"; fail "backend did not start"; }

export E2E_OUT="$(cygpath -m "$OUT")" E2E_BASE_URL="http://127.0.0.1:$PORT" E2E_ADMIN_TOKEN="$CHATLOOM_ADMIN_TOKEN"
START=$SECONDS
# The reporters and --forbid-only are on the command line, not only in the config, so editing the config cannot drop them.
# The JSON report is then checked against e2e/expected.json: wrong count, skipped or missing tests all fail.
REPORT="$E2E_OUT/report.json"
if ! PLAYWRIGHT_JSON_OUTPUT_NAME="$REPORT" timeout 240 npx playwright test --forbid-only --reporter=list,json; then
  echo "(smoke tests took $((SECONDS - START))s)"
  fail "see failures above"
fi
node e2e/check-results.mjs "$REPORT" || fail "the run did not match e2e/expected.json"
echo "smoke tests passed in $((SECONDS - START))s"

cleanup
rm -rf "$OUT"
