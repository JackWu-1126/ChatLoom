#!/usr/bin/env bash
# check-verify.sh 本身的自測：用一個假的小專案（假的 verify.sh）驗證它的行為規則，不碰真正的專案、測試或瀏覽器。
# 約 1–2 分鐘。最後一行是 PASS 才算通過。改了 check-verify.sh 之後跑這個。
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
REAL="$HERE/check-verify.sh"
ROOT="$(mktemp -d)"
ROOT="$(cd "$ROOT" && pwd)" # POSIX form even when TMPDIR is C:/... (PATH entries below must not contain a drive colon)
trap 'rm -rf "$ROOT"' EXIT
fails=0

ok()   { echo "  ok: $1"; }
bad()  { echo "  FAIL: $1"; fails=$((fails + 1)); }
check() { # description, condition result (0 = true)
  if [ "$2" = 0 ]; then ok "$1"; else bad "$1"; fi
}
last() { tail -n 1 "$1"; }
lastis() { case "$(last "$2")" in "$1"*) return 0 ;; *) return 1 ;; esac; }

# 建立假專案：$1 目錄，$2 = 是否多一個「不會被抓到」的項目
make_stub() {
  local d="$1" extra="${2:-0}"
  mkdir -p "$d/scripts" "$d/frontend/node_modules"
  (
    cd "$d" || exit 1
    git init -q -b master . && git config user.email t@t && git config user.name t
    cp "$REAL" scripts/check-verify.sh
    echo dep >frontend/node_modules/x.txt; echo k >frontend/keep.txt; echo node_modules/ >.gitignore
    echo ok >a.txt; echo ok >b.txt; echo ok >c.txt; echo ok >d.txt
    mkdir -p backend/tests backend/app frontend/e2e .githooks
    for t in a b c d e f g h i j; do echo ok >"backend/app/$t.txt"; echo x >"backend/tests/test_$t.py"; done
    for f in backend/tests/t.py "backend/tests/測試.py" frontend/e2e/s.ts scripts/other.sh backend/conftest.py backend/pytest.ini backend/pyproject.toml \
             backend/setup.cfg backend/tox.ini backend/requirements.txt .githooks/pre-push pytest.ini tox.ini setup.cfg pyproject.toml conftest.py; do
      echo x >"$f"
    done
    cat >scripts/verify.sh <<'EOF'
#!/usr/bin/env bash
cd "$(dirname "$0")/.."
s="$(mktemp -d)"; echo x >"$s/leak.txt"
# 假的後端測試：backend/tests/test_X.py 讀 backend/app/X.txt；含 BAD 就失敗，含 ORDER 只在整套（不是單檔）失敗。
mutated=""
for f in backend/app/*.txt; do [ -f "$f" ] && grep -Eq 'BAD|ORDER|NOPE' "$f" && mutated="$mutated$(basename "$f") "; done
[ -n "${STUB_LOG:-}" ] && echo "${VERIFY_ONLY:-full} ${VERIFY_FOCUS_FILE:-} $mutated" >>"$STUB_LOG"
fake_test() { # tests/test_X.py, full|focus
  local t="${1#tests/test_}"; t="${t%.py}"; local f="backend/app/$t.txt"
  if grep -q BAD "$f"; then echo "FAILED tests/test_$t.py::test_x - assert"; return 1; fi
  if [ "$2" = full ] && grep -q ORDER "$f"; then echo "FAILED tests/test_$t.py::test_x - order"; return 1; fi
  return 0
}
if [ "${VERIFY_ONLY:-}" = backend-file ]; then
  if [ -n "${STUB_FENV:-}" ] && grep -q BAD backend/app/b.txt; then echo "bash: fork: retry: Resource temporarily unavailable"; echo "FAIL: backend tests"; exit 1; fi
  fake_test "$VERIFY_FOCUS_FILE" focus || { echo "FAIL: backend tests"; exit 1; }
  echo "PARTIAL: backend-file steps only"; exit 0
fi
for tf in backend/tests/test_*.py; do fake_test "tests/$(basename "$tf")" full || { echo "FAIL: backend tests"; exit 1; }; done
[ -n "${STUB_STRAY:-}" ] && echo junk >stray.txt
if [ -n "${STUB_DIRTY:-}" ] && grep -q BAD a.txt; then echo junk >>d.txt; fi
if grep -q ENVX b.txt && [ -n "${STUB_ENV:-}" ]; then echo "bash: fork: retry: Resource temporarily unavailable"; echo "FAIL: backend tests"; exit 1; fi
if grep -q ENVX b.txt && [ -n "${STUB_KILL:-}" ]; then kill -9 $$; fi
if grep -q ENVX b.txt && [ -n "${STUB_NOFAIL:-}" ]; then exit 1; fi
if grep -q ENVX b.txt && [ -n "${STUB_MSG:-}" ]; then echo "$STUB_MSG"; echo "FAIL: backend tests"; exit 1; fi
if grep -q ENVX b.txt && [ -n "${STUB_FRONT:-}" ]; then printf '%b
' "$STUB_FRONT"; [ -n "${STUB_FRONT_NOFAIL:-}" ] || echo "FAIL: frontend build"; exit 1; fi
if [ -n "${STUB_BASEFRONT:-}" ]; then printf '%b
' "$STUB_BASEFRONT"; echo "FAIL: frontend build"; exit 1; fi
[ -n "${STUB_RMMARK:-}" ] && rm -f ../.check-verify-work
if grep -q SLOW c.txt; then sleep "${STUB_SLEEP:-2}"; fi
if grep -Eq "BAD|ENVX" a.txt b.txt c.txt; then echo "FAIL: backend tests"; exit 1; fi
if [ -n "${STUB_BASEFAIL:-}" ]; then echo "FAIL: backend tests (baseline)"; exit 1; fi
if [ -n "${STUB_BASEKILL:-}" ]; then echo "FAIL: backend tests"; kill -9 $$; fi
echo "smoke results ok: 6 of 6"
[ -n "${STUB_BASESLEEP:-}" ] && sleep "$STUB_BASESLEEP"
echo PASS
EOF
    {
      echo "#spot: m1 bad a"
      echo "m1 bad a|a.txt|s/ok/BAD/"
      [ "$extra" = 2 ] && echo "m4 not caught d|d.txt|s/ok/fine/"
      echo "m2 env b|b.txt|s/ok/ENVX/"
      echo "m3 slow c|c.txt|s/ok/SLOW BAD/"
      [ "$extra" = 1 ] && echo "m4 not caught d|d.txt|s/ok/fine/"
    } >scripts/mutations.txt
    git add -A && git commit -qm init
  ) >/dev/null 2>&1
}

# 假的 mktemp／mv：放在 PATH 最前面，模擬 mktemp 失敗、mv 失敗。
FAKE="$ROOT/fakebin"
mkdir -p "$FAKE/mk-fail" "$FAKE/mk-empty" "$FAKE/mk-nodir" "$FAKE/mv-fail"
printf '#!/bin/sh\nexit 1\n' >"$FAKE/mk-fail/mktemp"
printf '#!/bin/sh\nexit 0\n' >"$FAKE/mk-empty/mktemp"
printf '#!/bin/sh\necho "$0.does-not-exist"\nexit 0\n' >"$FAKE/mk-nodir/mktemp"
printf '#!/bin/sh\ncase "$1" in */p/frontend/node_modules) exit 1;; esac\nexec /usr/bin/mv "$@"\n' >"$FAKE/mv-fail/mv"
chmod +x "$FAKE"/*/*

run() { # dir, logfile, args...   (TMPDIR points at a private dir so leaks are visible)
  local d="$1" log="$2"; shift 2
  mkdir -p "$d/.t"
  (cd "$d" && TMPDIR="$d/.t" bash scripts/check-verify.sh "$@") >"$log" 2>&1
  return $?
}
tmp_entries() { ls -A "$1/.t" 2>/dev/null | wc -l | tr -d ' '; }
state_dir() { (cd "$1" && echo "$(git rev-parse --absolute-git-dir)/check-verify"); }

echo "1. full mode ends with PASS and leaves nothing in the temp root"
S="$ROOT/s1"; make_stub "$S"
run "$S" "$ROOT/1.log"; st=$?
check "exit 0" "$([ $st = 0 ]; echo $?)"
check "last line starts with PASS" "$(lastis PASS "$ROOT/1.log"; echo $?)"
check "temp root is empty afterwards" "$([ "$(tmp_entries "$S")" = 0 ]; echo $?)"
check "state files are removed after a finished run" "$([ ! -e "$(state_dir "$S")/results" ]; echo $?)"

echo "2. a missed mutation ends with FAIL, never PASS"
S="$ROOT/s2"; make_stub "$S" 1
run "$S" "$ROOT/2.log"; st=$?
check "MISSED is reported" "$(grep -q '^MISSED: m4' "$ROOT/2.log"; echo $?)"
check "exit 1 and last line is FAIL" "$([ $st = 1 ] && lastis FAIL "$ROOT/2.log"; echo $?)"

echo "3. an environment error is ENV ERROR, not caught, MISSED or PASS; results are kept"
S="$ROOT/s3"; make_stub "$S"
STUB_ENV=1 run "$S" "$ROOT/3.log"; st=$?
check "exit 2" "$([ $st = 2 ]; echo $?)"
check "last line is ENV ERROR" "$([ "$(last "$ROOT/3.log")" = "ENV ERROR" ]; echo $?)"
check "m2 is not reported as caught or MISSED" "$(! grep -Eq '^(caught.*m2|MISSED: m2|WRONG REASON: m2)' "$ROOT/3.log"; echo $?)"
check "m1 (done before the error) is saved" "$(grep -q '^m1 bad a.caught' "$(state_dir "$S")/results"; echo $?)"
check "m2 is not saved as a result" "$(! grep -q '^m2' "$(state_dir "$S")/results"; echo $?)"
check "temp root is empty afterwards" "$([ "$(tmp_entries "$S")" = 0 ]; echo $?)"
check "a real environment reason keeps the environment wording" "$(grep -q 'This is an environment problem' "$ROOT/3.log"; echo $?)"

echo "3b. a verify.sh killed by a signal is also ENV ERROR"
S="$ROOT/s3b"; make_stub "$S"
STUB_KILL=1 run "$S" "$ROOT/3b.log"; st=$?
check "exit 2 and ENV ERROR" "$([ $st = 2 ] && [ "$(last "$ROOT/3b.log")" = "ENV ERROR" ]; echo $?)"

echo "3c. a failure without any FAIL line (verify.sh itself broke) is ENV ERROR too"
S="$ROOT/s3c"; make_stub "$S"
STUB_NOFAIL=1 run "$S" "$ROOT/3c.log"; st=$?
check "exit 2 and ENV ERROR" "$([ $st = 2 ] && [ "$(last "$ROOT/3c.log")" = "ENV ERROR" ]; echo $?)"
check "names the item and says it may actually be caught" "$(grep -q 'm2 env b' "$ROOT/3c.log" && grep -q '沒有 FAIL 行' "$ROOT/3c.log" && grep -q '其實被抓到' "$ROOT/3c.log"; echo $?)"
check "does not claim it is an environment problem" "$(! grep -q 'This is an environment problem' "$ROOT/3c.log"; echo $?)"

echo "3d. resource exhaustion messages that are not fork errors are ENV ERROR too (each one alone)"
i=0
for msg in "OSError: [WinError 1455]" \
           "The paging file is too small for this operation to complete" \
           "MemoryError" \
           "FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory" \
           "Error: spawn ENOMEM" \
           "RuntimeError: out of memory" \
           "KILLED: OUT OF MEMORY (cgroup)" \
           "process exited with code 3221225773" \
           "process exited with code -1073741523" \
           "STATUS_COMMITMENT_LIMIT" \
           "系統分頁檔太小，無法完成操作"; do
  i=$((i + 1)); S="$ROOT/s3d$i"; make_stub "$S"
  STUB_MSG="$msg" run "$S" "$ROOT/3d$i.log"; st=$?
  check "ENV ERROR for: $msg" "$([ $st = 2 ] && [ "$(last "$ROOT/3d$i.log")" = "ENV ERROR" ]; echo $?)"
done
S="$ROOT/s3dn"; make_stub "$S"
STUB_MSG="assertion failed: memory limit setting was ignored; 3 items in 22 seconds" run "$S" "$ROOT/3dn.log"; st=$?
check "ordinary words about memory do not trigger it (item is caught, run passes)" "$([ $st = 0 ] && lastis PASS "$ROOT/3dn.log"; echo $?)"

echo "3g. node/libuv crash after the build is ENV ERROR; smoke, tsc and ordinary vite failures are not"
BUILT='(!) Some chunks are larger than 500 kB after minification.
✓ built in 931ms'
ASSERT='Assertion failed: !(handle->flags & UV_HANDLE_CLOSING), file src\\win\\async.c, line 94'
S="$ROOT/s3g"; make_stub "$S"
STUB_FRONT="$BUILT
$ASSERT" run "$S" "$ROOT/3g.log"; st=$?
check "real libuv assertion log: exit 2, last line ENV ERROR" "$([ $st = 2 ] && [ "$(last "$ROOT/3g.log")" = "ENV ERROR" ]; echo $?)"
check "the item is not reported as caught, MISSED or WRONG REASON" "$(! grep -Eq '^(caught.*m2|MISSED: m2|WRONG REASON: m2)' "$ROOT/3g.log"; echo $?)"
check "results already completed (m1) are kept" "$(grep -q '^m1' "$(state_dir "$S")/results"; echo $?)"
run "$S" "$ROOT/3g2.log" --resume; st=$?
check "--resume continues and finishes with PASS" "$([ $st = 0 ] && lastis PASS "$ROOT/3g2.log"; echo $?)"
S="$ROOT/s3g2"; make_stub "$S"
STUB_FRONT="$BUILT
Assertion failed: x, file src/unix/core.c, line 1" run "$S" "$ROOT/3g3.log"; st=$?
check "unix libuv path is also ENV ERROR" "$([ $st = 2 ] && [ "$(last "$ROOT/3g3.log")" = "ENV ERROR" ]; echo $?)"
i=0
for code in 134 255 -1 -1073740791; do
  i=$((i + 1)); S="$ROOT/s3h$i"; make_stub "$S"
  STUB_FRONT="$BUILT
vite build exited with status $code" run "$S" "$ROOT/3h$i.log"; st=$?
  check "built + vite exit status $code, no assertion text: ENV ERROR" "$([ $st = 2 ] && [ "$(last "$ROOT/3h$i.log")" = "ENV ERROR" ]; echo $?)"
done
i=0
for msg in "$BUILT
vite build exited with status 1"            "$BUILT
vite build exited with status 127"            "$BUILT
smoke test 3 failed: expected 1 got 2"            "$BUILT"            "src/App.tsx(3,1): error TS2304: Cannot find name 'x'."            "vite build exited with status 134"            "$BUILT
Assertion failed: expected 3 got 4, file tests/test_x.py, line 9"            "$BUILT
Assertion failed: x, file src/foo/bar.c, line 9"            "$BUILT
Assertion failed"; do
  i=$((i + 1)); S="$ROOT/s3i$i"; make_stub "$S"
  STUB_FRONT="$msg" run "$S" "$ROOT/3i$i.log"; st=$?
  check "not an environment error (item is caught, run passes): $(printf '%b' "$msg" | tail -n 1)" "$([ $st = 0 ] && lastis PASS "$ROOT/3i$i.log"; echo $?)"
done
S="$ROOT/s3j"; make_stub "$S"
STUB_FRONT="$BUILT" STUB_FRONT_NOFAIL=1 run "$S" "$ROOT/3j.log"; st=$?
check "built, then a silent exit 1 with no FAIL line is still decided as before (NOFAIL ENV ERROR), not by the build text" "$([ $st = 2 ]; echo $?)"
S="$ROOT/s3k"; make_stub "$S"
STUB_BASEFRONT="$BUILT
$ASSERT" run "$S" "$ROOT/3k.log"; st=$?
check "baseline crash with the libuv assertion: ENV ERROR" "$([ $st = 2 ] && [ "$(last "$ROOT/3k.log")" = "ENV ERROR" ]; echo $?)"
S="$ROOT/s3l"; make_stub "$S"
STUB_BASEFRONT="$BUILT
vite build exited with status 134" run "$S" "$ROOT/3l.log"; st=$?
check "baseline crash with the vite status marker: ENV ERROR" "$([ $st = 2 ] && [ "$(last "$ROOT/3l.log")" = "ENV ERROR" ]; echo $?)"
S="$ROOT/s3m"; make_stub "$S"
STUB_BASEFRONT="$BUILT
smoke test 3 failed" run "$S" "$ROOT/3m.log"; st=$?
check "baseline with a smoke failure after built: FAIL, not ENV ERROR" "$([ $st = 1 ] && grep -q "^FAIL: verify.sh does not pass" "$ROOT/3m.log" && [ "$(last "$ROOT/3m.log")" != "ENV ERROR" ]; echo $?)"

echo "3e. mktemp failing stops at ENV ERROR before anything is deleted"
for kind in mk-fail mk-empty mk-nodir; do
  S="$ROOT/s3e-$kind"; make_stub "$S"; mkdir -p "$S/.t"; echo keep >"$S/.t/keep.txt"
  PATH="$FAKE/$kind:$PATH" run "$S" "$ROOT/3e-$kind.log"; st=$?
  check "$kind: exit 2, last line ENV ERROR" "$([ $st = 2 ] && [ "$(last "$ROOT/3e-$kind.log")" = "ENV ERROR" ]; echo $?)"
  check "$kind: the files already in the temp root are untouched" "$([ "$(cat "$S/.t/keep.txt")" = keep ] && [ "$(ls -A "$S/.t" | wc -l | tr -d ' ')" = 1 ]; echo $?)"
  check "$kind: nothing was run" "$(! grep -q '^baseline' "$ROOT/3e-$kind.log"; echo $?)"
done

echo "3f. the baseline keeps the real exit status of verify.sh (killed = ENV ERROR)"
S="$ROOT/s3f"; make_stub "$S"
STUB_BASEKILL=1 run "$S" "$ROOT/3f.log"; st=$?
check "exit 2 and ENV ERROR" "$([ $st = 2 ] && [ "$(last "$ROOT/3f.log")" = "ENV ERROR" ]; echo $?)"

echo "4. resume: refused when the tree changed, continues when it did not"
S="$ROOT/s3"
echo changed >>"$S/a.txt"; run "$S" "$ROOT/4a.log" --resume; st=$?
check "refused (exit 1, says so)" "$([ $st = 1 ] && grep -q 'refusing to resume' "$ROOT/4a.log"; echo $?)"
echo ok >"$S/a.txt"
run "$S" "$ROOT/4b.log" --resume; st=$?
check "resumed run skips m1 and ends with PASS" "$([ $st = 0 ] && grep -q '^already done (caught): m1' "$ROOT/4b.log" && lastis PASS "$ROOT/4b.log"; echo $?)"
check "--resume with no saved run is refused" "$(run "$S" "$ROOT/4c.log" --resume; [ $? = 1 ]; echo $?)"
S="$ROOT/s4m"; make_stub "$S"; STUB_ENV=1 run "$S" "$ROOT/4d.log" >/dev/null
echo "# edited" >>"$S/scripts/mutations.txt"
run "$S" "$ROOT/4d.log" --resume; check "refused when mutations.txt changed" "$([ $? = 1 ] && grep -q 'refusing to resume' "$ROOT/4d.log"; echo $?)"

echo "4e. a fresh start keeps the old saved run until the start checks pass, and says when it discards it"
S="$ROOT/s4e"; make_stub "$S"; STUB_ENV=1 run "$S" "$ROOT/4e1.log" >/dev/null
PATH="$FAKE/mk-fail:$PATH" run "$S" "$ROOT/4e2.log"
check "failed start check: saved results are still there" "$(grep -q '^m1 bad a.caught' "$(state_dir "$S")/results"; echo $?)"
STUB_ENV=1 run "$S" "$ROOT/4e3.log"
check "fresh start prints a note about the discarded run" "$(grep -q '^note: discarding the unfinished saved run' "$ROOT/4e3.log"; echo $?)"

echo "5. Ctrl+C / SIGTERM: INTERRUPTED, nothing left in the temp root, can resume"
S="$ROOT/s5"; make_stub "$S"; mkdir -p "$S/.t"
(
  set -m
  ( cd "$S" && exec env STUB_SLEEP=30 TMPDIR="$S/.t" bash scripts/check-verify.sh >"$ROOT/5.log" 2>&1 ) &
  pid=$!
  for _ in $(seq 1 60); do grep -q '^caught.*m1' "$ROOT/5.log" 2>/dev/null && break; sleep 1; done
  sleep 3
  entries_during="$(ls -A "$S/.t" | wc -l | tr -d ' ')"
  echo "$entries_during" >"$ROOT/5.during"
  kill -TERM -$pid; wait $pid; echo $? >"$ROOT/5.status"
)
check "temp root had a directory while running" "$([ "$(cat "$ROOT/5.during")" -ge 1 ]; echo $?)"
check "stopped by the signal (130 or 143) and INTERRUPTED message" "$(case "$(cat "$ROOT/5.status")" in 130|143) true;; *) false;; esac && grep -q '^INTERRUPTED' "$ROOT/5.log"; echo $?)"
check "last line is not PASS" "$(! lastis PASS "$ROOT/5.log"; echo $?)"
check "temp root is empty afterwards" "$([ "$(tmp_entries "$S")" = 0 ]; echo $?)"
check "results of finished items are saved" "$(grep -q '^m1 bad a.caught' "$(state_dir "$S")/results"; echo $?)"

echo "5b. interrupted while node_modules is inside the copy and mv fails: say where \$WORK is and why it was kept"
S="$ROOT/s5b"; make_stub "$S"; mkdir -p "$S/.t"
(
  set -m
  ( cd "$S" && exec env PATH="$FAKE/mv-fail:$PATH" STUB_BASESLEEP=30 TMPDIR="$S/.t" bash scripts/check-verify.sh >"$ROOT/5b.log" 2>&1 ) &
  pid=$!
  for _ in $(seq 1 60); do grep -q '^copy built' "$ROOT/5b.log" 2>/dev/null && break; sleep 1; done
  sleep 3
  kill -TERM -$pid; wait $pid
)
kept="$(sed -n 's/^WARNING: could not move node_modules out of the copy, so \(.*\) was NOT deleted.*/\1/p' "$ROOT/5b.log" | head -n 1)"
check "the warning names a directory that still exists" "$([ -n "$kept" ] && [ -d "$kept" ]; echo $?)"
check "the warning says why" "$(grep -q 'NOT deleted (deleting it could reach' "$ROOT/5b.log"; echo $?)"
[ -n "$kept" ] && [ -f "$kept/.check-verify-work" ] && rm -rf "$kept"

echo "6. reuse of one copy: stray files are removed silently, a modified tracked file forces a rebuild"
S="$ROOT/s6"; make_stub "$S"
STUB_STRAY=1 run "$S" "$ROOT/6a.log"
check "stray file: no fallback, still PASS" "$(grep -q 'reset fallbacks: 0' "$ROOT/6a.log" && lastis PASS "$ROOT/6a.log"; echo $?)"
S="$ROOT/s6b"; make_stub "$S"
STUB_DIRTY=1 run "$S" "$ROOT/6b.log"
check "modified tracked file: reset fallback happens" "$(grep -q '^reset fallback' "$ROOT/6b.log"; echo $?)"
check "and the run still passes (next items see a clean copy)" "$(lastis PASS "$ROOT/6b.log"; echo $?)"

echo "7. quick mode"
S="$ROOT/s7"; make_stub "$S"
echo changed >>"$S/b.txt"
run "$S" "$ROOT/7a.log" --quick --list
check "--list picks the changed target and the spot check, runs nothing" "$(grep -q 'm2 env b.*targets changed file b.txt' "$ROOT/7a.log" && grep -q 'm1 bad a.*fixed spot check' "$ROOT/7a.log" && ! grep -q 'm3' "$ROOT/7a.log"; echo $?)"
check "--list last line is PARTIAL" "$(lastis PARTIAL "$ROOT/7a.log"; echo $?)"
run "$S" "$ROOT/7b.log" --quick; st=$?
check "quick run: last line is PARTIAL, never PASS" "$(lastis PARTIAL "$ROOT/7b.log"; echo $?)"
check "quick run: only the selected items ran" "$(grep -q 'caught.*m1' "$ROOT/7b.log" && grep -q 'caught.*m2' "$ROOT/7b.log" && ! grep -q 'm3' "$ROOT/7b.log"; echo $?)"
S="$ROOT/s7b"; make_stub "$S"
echo "# changed" >>"$S/scripts/verify.sh"
run "$S" "$ROOT/7c.log" --quick; st=$?
check "a changed script that no item names is refused (exit 1, says to run full mode)" "$([ $st = 1 ] && grep -q 'QUICK MODE REFUSED' "$ROOT/7c.log" && grep -q 'scripts/verify.sh' "$ROOT/7c.log"; echo $?)"
run "$S" "$ROOT/7d.log" --quick --allow-unmapped; st=$?
check "--allow-unmapped runs but lists the file as not covered, last line PARTIAL" "$(grep -q 'NOT covered' "$ROOT/7d.log" && lastis PARTIAL "$ROOT/7d.log"; echo $?)"
S="$ROOT/s7c"; make_stub "$S"
run "$S" "$ROOT/7e.log" --list; check "--list without --quick is refused" "$([ $? = 1 ]; echo $?)"
echo changed >>"$S/c.txt"; echo "m9 mentions c|c.txt|s/ok/X/  ## expect: d.txt" >>"$S/scripts/mutations.txt"
(cd "$S" && git add -A && git commit -qm more) >/dev/null 2>&1
echo changed >>"$S/d.txt"
run "$S" "$ROOT/7f.log" --quick --list
check "an item whose expect names the changed file is picked" "$(grep -q 'm9 mentions c.*mentions changed file d.txt' "$ROOT/7f.log"; echo $?)"

echo "7b. a changed test or script is refused even when some item mentions it; --allow-unmapped selects the item and lists the file"
S="$ROOT/s7d"; make_stub "$S"
echo 'm8 mentions verify|a.txt|s/ok/BAD/  ## expect: verify.sh' >>"$S/scripts/mutations.txt"
(cd "$S" && git add -A && git commit -qm more) >/dev/null 2>&1
echo "# changed" >>"$S/scripts/verify.sh"
run "$S" "$ROOT/7g.log" --quick --list; st=$?
check "refused although m8 mentions scripts/verify.sh" "$([ $st = 1 ] && grep -q 'QUICK MODE REFUSED' "$ROOT/7g.log"; echo $?)"
run "$S" "$ROOT/7h.log" --quick --allow-unmapped --list
check "with --allow-unmapped m8 is selected and the file is listed as NOT covered" "$(grep -q 'm8 mentions verify.*mentions changed file scripts/verify.sh' "$ROOT/7h.log" && sed -n '/NOT covered/,$p' "$ROOT/7h.log" | grep -q 'scripts/verify.sh'; echo $?)"

echo "7c. frontend test/build config files are refused too"
n=0
for cfg in package.json package-lock.json tsconfig.json tsconfig.app.json vite.config.ts playwright.config.ts; do
  n=$((n + 1)); S="$ROOT/s7e$n"; make_stub "$S"
  echo '{}' >"$S/frontend/$cfg"
  (cd "$S" && git add -A && git commit -qm cfg) >/dev/null 2>&1
  echo ' ' >>"$S/frontend/$cfg"
  run "$S" "$ROOT/7i$n.log" --quick --list; check "$cfg change is refused" "$([ $? = 1 ] && grep -q "frontend/$cfg" "$ROOT/7i$n.log"; echo $?)"
done

echo "7d. a renamed file: the old path counts as changed"
S="$ROOT/s7f"; make_stub "$S"
(cd "$S" && git mv b.txt b2.txt) >/dev/null 2>&1
run "$S" "$ROOT/7k.log" --quick --list
check "the item targeting the old path is selected" "$(grep -q 'm2 env b.*targets changed file b.txt' "$ROOT/7k.log"; echo $?)"

echo "8. duplicate names are refused; a fresh start never reuses old results"
S="$ROOT/s8"; make_stub "$S"
echo 'm1 bad a|b.txt|s/ok/fine/' >>"$S/scripts/mutations.txt"
run "$S" "$ROOT/8a.log"; st=$?
check "duplicate name: exit 1, FAIL, names the duplicate, nothing run" "$([ $st = 1 ] && grep -q 'duplicate mutation name' "$ROOT/8a.log" && grep -q 'm1 bad a' "$ROOT/8a.log" && ! grep -q '^baseline' "$ROOT/8a.log" && ! lastis PASS "$ROOT/8a.log"; echo $?)"
S="$ROOT/s8b"; make_stub "$S"; STUB_ENV=1 run "$S" "$ROOT/8b1.log" >/dev/null
run "$S" "$ROOT/8b2.log"; st=$?
check "fresh run after an ENV ERROR: nothing is 'already done', m1 runs again, PASS" "$([ $st = 0 ] && ! grep -q '^already done' "$ROOT/8b2.log" && grep -q '^caught.*m1 bad a' "$ROOT/8b2.log" && lastis PASS "$ROOT/8b2.log"; echo $?)"

echo "9. resume: the fingerprint covers the mode and HEAD; saved misses stay misses"
S="$ROOT/s9a"; make_stub "$S"; echo changed >>"$S/b.txt"
STUB_ENV=1 run "$S" "$ROOT/9a1.log" --quick >/dev/null
run "$S" "$ROOT/9a2.log" --resume; check "quick run cannot be resumed as a full run" "$([ $? = 1 ] && grep -q 'refusing to resume' "$ROOT/9a2.log"; echo $?)"
run "$S" "$ROOT/9a3.log" --quick --allow-unmapped --resume; check "quick run cannot be resumed with another --allow-unmapped" "$([ $? = 1 ] && grep -q 'refusing to resume' "$ROOT/9a3.log"; echo $?)"
run "$S" "$ROOT/9a4.log" --quick --resume; check "the same quick arguments do resume" "$([ $? = 0 ] && grep -q 'already done' "$ROOT/9a4.log"; echo $?)"
S="$ROOT/s9b"; make_stub "$S"; STUB_ENV=1 run "$S" "$ROOT/9b1.log" >/dev/null
(cd "$S" && git commit -q --allow-empty -m other) >/dev/null 2>&1
run "$S" "$ROOT/9b2.log" --resume; check "a new commit (same files) refuses to resume" "$([ $? = 1 ] && grep -q 'refusing to resume' "$ROOT/9b2.log"; echo $?)"
S="$ROOT/s9c"; make_stub "$S" 2; STUB_ENV=1 run "$S" "$ROOT/9c1.log" >/dev/null
check "the miss is saved before the ENV ERROR" "$(grep -q '^m4 not caught d.missed' "$(state_dir "$S")/results"; echo $?)"
run "$S" "$ROOT/9c2.log" --resume; st=$?
check "resumed run still fails on the saved miss (exit 1, FAIL, not PASS)" "$([ $st = 1 ] && grep -q 'already done (missed): m4' "$ROOT/9c2.log" && lastis FAIL "$ROOT/9c2.log"; echo $?)"

echo "10. quick mode refuses every kind of detection-relevant file (tracked, untracked, non-ASCII name)"
S="$ROOT/s10"; make_stub "$S"
for f in backend/tests/t.py "backend/tests/測試.py" frontend/e2e/s.ts scripts/other.sh backend/conftest.py backend/pytest.ini backend/pyproject.toml \
         backend/setup.cfg backend/tox.ini backend/requirements.txt .githooks/pre-push pytest.ini tox.ini setup.cfg pyproject.toml conftest.py; do
  cp -p "$S/$f" "$ROOT/10.bak"; echo changed >>"$S/$f"
  run "$S" "$ROOT/10.log" --quick --list; st=$?
  check "refused: $f" "$([ $st = 1 ] && grep -q 'QUICK MODE REFUSED' "$ROOT/10.log" && grep -qF "$f" "$ROOT/10.log"; echo $?)"
  cp -p "$ROOT/10.bak" "$S/$f"
done
echo x >"$S/backend/tests/new_untracked.py"
run "$S" "$ROOT/10u.log" --quick --list; st=$?
check "refused: a new untracked test file" "$([ $st = 1 ] && grep -qF 'backend/tests/new_untracked.py' "$ROOT/10u.log"; echo $?)"
rm -f "$S/backend/tests/new_untracked.py"
echo x >"$S/新檔案.txt"
run "$S" "$ROOT/10v.log" --quick --list; st=$?
check "an untracked non-test file with a non-ASCII name is listed by its real name, not octal" "$([ $st = 0 ] && grep -qF '新檔案.txt' "$ROOT/10v.log"; echo $?)"
rm -f "$S/新檔案.txt"

echo "11. deletion guard: a missing marker file stops the run before anything is deleted"
S="$ROOT/s11"; make_stub "$S"
STUB_RMMARK=1 run "$S" "$ROOT/11.log"; st=$?
check "exit 1 and says it refuses to delete" "$([ $st = 1 ] && grep -q 'refusing to delete' "$ROOT/11.log" && ! lastis PASS "$ROOT/11.log"; echo $?)"
check "the work directory was left alone (still there with its files)" "$([ "$(ls -A "$S/.t" | wc -l | tr -d ' ')" = 1 ] && [ -d "$S/.t/$(ls -A "$S/.t" | head -n 1)/p" ]; echo $?)"
rm -rf "$S/.t"

echo "12. the failing log is kept in the state directory when it is needed to decide"
S="$ROOT/s12"; make_stub "$S"
STUB_NOFAIL=1 run "$S" "$ROOT/12a.log"
kept="$(sed -n 's/^log: //p' "$ROOT/12a.log" | head -n 1)"
check "no-FAIL-line ENV ERROR prints the log path and the file exists" "$([ -n "$kept" ] && [ -f "$kept" ] && case "$kept" in */check-verify/last-failure.log) true;; *) false;; esac; echo $?)"
S="$ROOT/s12b"; make_stub "$S"
STUB_BASEFAIL=1 run "$S" "$ROOT/12b.log"; st=$?
kept="$(sed -n 's/^full log: //p' "$ROOT/12b.log" | head -n 1)"
check "baseline failure: exit 1, prints the path, file holds the baseline output" "$([ $st = 1 ] && [ -f "$kept" ] && grep -q 'FAIL: backend tests (baseline)' "$kept"; echo $?)"

echo "13. CRLF files: a sed that matches nothing is NOT APPLIED, one that matches runs normally"
S="$ROOT/s13"; make_stub "$S"
printf 'ok\r\n' >"$S/a.txt"
echo 'm5 crlf no match|a.txt|s/zzz/yyy/' >>"$S/scripts/mutations.txt"
run "$S" "$ROOT/13.log"; st=$?
check "the non-matching item is NOT APPLIED (not MISSED)" "$(grep -q '^NOT APPLIED: m5 crlf no match' "$ROOT/13.log" && ! grep -q 'MISSED: m5' "$ROOT/13.log"; echo $?)"
check "the matching item on the same CRLF file is caught" "$(grep -q '^caught.*m1 bad a' "$ROOT/13.log"; echo $?)"
check "exit 1 and last line FAIL" "$([ $st = 1 ] && lastis FAIL "$ROOT/13.log"; echo $?)"

echo "14. focused run: the target test file first, the full suite whenever the target file cannot decide"
make_focus_stub() { # dir; mutations on stdin
  make_stub "$1"
  cat >"$1/scripts/mutations.txt"
  (cd "$1" && git add -A && git commit -qm focus) >/dev/null 2>&1
}
stublog_has() { grep -Eq "$2" "$1"; } # logfile, regex
S="$ROOT/s14"
make_focus_stub "$S" <<'EOF'
f1 target fails|backend/app/b.txt|s/ok/BAD/  ## expect: FAILED tests/test_b.py::test_x
f2 wrong file|backend/app/a.txt|s/ok/BAD/  ## expect: FAILED tests/test_b.py::test_x
f3 both pass|backend/app/d.txt|s/ok/NOPE/  ## expect: FAILED tests/test_d.py
f4 only the full suite fails|backend/app/c.txt|s/ok/ORDER/  ## expect: FAILED tests/test_c.py
f5 target fails other reason|backend/app/e.txt|s/ok/BAD/  ## expect: FAILED tests/test_e.py::test_y
f6 alternation|backend/app/f.txt|s/ok/BAD/  ## expect: FAILED tests/test_f.py::test_x|FAILED nothing
f7 not a pytest line|backend/app/g.txt|s/ok/BAD/  ## expect: FAIL: backend tests
f9 two files|backend/app/i.txt|s/ok/BAD/  ## expect: FAILED tests/test_i.py::test_x( - assert)?(.*tests/)?
f10 no file|backend/app/j.txt|s/ok/BAD/  ## expect: FAILED .*test_x
f11 no expect|backend/app/h.txt|s/ok/BAD/
EOF
rm -f "$ROOT/14.stub"
STUB_LOG="$ROOT/14.stub" run "$S" "$ROOT/14.log"; st=$?
check "f1: caught as focused" "$(grep -q '^caught (focused,.*f1 target fails' "$ROOT/14.log"; echo $?)"
check "f1: only the target file was run (no full run with b.txt broken)" "$(stublog_has "$ROOT/14.stub" '^backend-file tests/test_b.py b.txt' && ! stublog_has "$ROOT/14.stub" '^full  b.txt'; echo $?)"
check "f2: target file passes, so the full suite ran and the item is WRONG REASON, not caught" "$(grep -q '^WRONG REASON: f2 wrong file \[full' "$ROOT/14.log" && ! grep -q 'caught.*f2' "$ROOT/14.log" && stublog_has "$ROOT/14.stub" '^backend-file tests/test_b.py a.txt' && stublog_has "$ROOT/14.stub" '^full  a.txt'; echo $?)"
check "f3: both pass: MISSED, and the full suite really ran" "$(grep -q '^MISSED: f3 both pass \[full' "$ROOT/14.log" && stublog_has "$ROOT/14.stub" '^backend-file tests/test_d.py d.txt' && stublog_has "$ROOT/14.stub" '^full  d.txt'; echo $?)"
check "f4: target passes, full suite fails with the expected reason: caught (full)" "$(grep -q '^caught (full, after a focused run could not decide.*f4 only the full' "$ROOT/14.log" && stublog_has "$ROOT/14.stub" '^full  c.txt'; echo $?)"
check "f5: target fails for another reason: the full suite runs, never judged from the focused run" "$(grep -q '^WRONG REASON: f5 target fails other reason \[full' "$ROOT/14.log" && stublog_has "$ROOT/14.stub" '^backend-file tests/test_e.py e.txt' && stublog_has "$ROOT/14.stub" '^full  e.txt'; echo $?)"
check "f6: alternation: full suite only, caught (full)" "$(grep -q '^caught (full, [0-9]*s.*f6 alternation' "$ROOT/14.log" && ! stublog_has "$ROOT/14.stub" '^backend-file .* f.txt' && stublog_has "$ROOT/14.stub" '^full  f.txt'; echo $?)"
check "f7: not a FAILED line: full suite only" "$(grep -q '^caught (full, [0-9]*s.*f7 not a pytest' "$ROOT/14.log" && ! stublog_has "$ROOT/14.stub" '^backend-file .* g.txt'; echo $?)"
check "f9: two test files in the expect: full suite only" "$(grep -q '^caught (full, [0-9]*s.*f9 two files' "$ROOT/14.log" && ! stublog_has "$ROOT/14.stub" '^backend-file .* i.txt'; echo $?)"
check "f10: no test file in the expect: full suite only, caught" "$(grep -q '^caught (full, [0-9]*s.*f10 no file' "$ROOT/14.log" && ! stublog_has "$ROOT/14.stub" '^backend-file .* j.txt'; echo $?)"
check "f11: no expect: full suite only" "$(grep -q '^caught (full, [0-9]*s.*f11 no expect' "$ROOT/14.log" && ! stublog_has "$ROOT/14.stub" '^backend-file .* h.txt'; echo $?)"
check "the end ends with FAIL (f2, f3 and f5 are not caught) and the summary counts focused and full" "$([ $st = 1 ] && lastis FAIL "$ROOT/14.log" && grep -q 'judged by focused run: 1, by full run: 9 (of which 4 after an undecided focused run)' "$ROOT/14.log"; echo $?)"

echo "14b. --no-focus runs the full suite only"
S="$ROOT/s14b"
make_focus_stub "$S" <<'EOF'
f1 target fails|backend/app/b.txt|s/ok/BAD/  ## expect: FAILED tests/test_b.py::test_x
EOF
rm -f "$ROOT/14b.stub"
STUB_LOG="$ROOT/14b.stub" run "$S" "$ROOT/14b.log" --no-focus; st=$?
check "caught (full), no backend-file run, PASS" "$([ $st = 0 ] && grep -q '^caught (full,' "$ROOT/14b.log" && ! grep -q '^backend-file' "$ROOT/14b.stub" && lastis PASS "$ROOT/14b.log"; echo $?)"

echo "14c. an environment problem in the focused run is ENV ERROR, not a verdict, and the full suite is not run instead"
S="$ROOT/s14c"
make_focus_stub "$S" <<'EOF'
f1 target fails|backend/app/b.txt|s/ok/BAD/  ## expect: FAILED tests/test_b.py::test_x
EOF
rm -f "$ROOT/14c.stub"
STUB_FENV=1 STUB_LOG="$ROOT/14c.stub" run "$S" "$ROOT/14c.log"; st=$?
check "exit 2, last line ENV ERROR, names the item" "$([ $st = 2 ] && [ "$(last "$ROOT/14c.log")" = "ENV ERROR" ] && grep -q 'f1 target fails' "$ROOT/14c.log"; echo $?)"
check "no full run happened with the mutation applied" "$(! stublog_has "$ROOT/14c.stub" '^full  b.txt'; echo $?)"
check "the item is not saved as a result" "$(! grep -q '^f1' "$(state_dir "$S")/results"; echo $?)"

echo "15. a list file with CRLF stops everything before the copy is built"
S="$ROOT/s15"; make_stub "$S"
printf 'm9 crlf|a.txt|s/ok/BAD/\r\n' >>"$S/scripts/mutations.txt"
(cd "$S" && git add -A && git commit -qm crlf) >/dev/null 2>&1
run "$S" "$ROOT/15.log"; st=$?
check "exit 2, last line ENV ERROR" "$([ $st = 2 ] && [ "$(last "$ROOT/15.log")" = "ENV ERROR" ]; echo $?)"
check "names the file and the line number" "$(grep -q 'scripts/mutations.txt line 5 ' "$ROOT/15.log"; echo $?)"
check "nothing was started (no copy, no baseline, nothing left in the temp root)" "$(! grep -Eq '^(baseline|copy built|node_modules copied)' "$ROOT/15.log" && [ "$(tmp_entries "$S")" = 0 ]; echo $?)"
run "$S" "$ROOT/15b.log" --resume; st=$?
check "--resume stops the same way" "$([ $st = 2 ] && [ "$(last "$ROOT/15b.log")" = "ENV ERROR" ]; echo $?)"
run "$S" "$ROOT/15c.log" --quick --list; st=$?
check "--quick --list stops the same way" "$([ $st = 2 ] && [ "$(last "$ROOT/15c.log")" = "ENV ERROR" ]; echo $?)"
S="$ROOT/s15b"; make_stub "$S"
printf 'x\r\n' >"$S/scripts/other.txt"
run "$S" "$ROOT/15d.log"; st=$?
check "another scripts/*.txt with CRLF stops too and is named" "$([ $st = 2 ] && grep -q 'scripts/other.txt line 1 ' "$ROOT/15d.log" && [ "$(last "$ROOT/15d.log")" = "ENV ERROR" ]; echo $?)"

if [ "$fails" -gt 0 ]; then
  echo "FAIL: $fails check(s) failed"
  exit 1
fi
echo PASS
