#!/usr/bin/env bash
# check-verify.sh 本身的自測：用一個假的小專案（假的 verify.sh）驗證它的行為規則，不碰真正的專案、測試或瀏覽器。
# 約 1–2 分鐘。最後一行是 PASS 才算通過。改了 check-verify.sh 之後跑這個。
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
REAL="$HERE/check-verify.sh"
ROOT="$(mktemp -d)"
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
    cat >scripts/verify.sh <<'EOF'
#!/usr/bin/env bash
cd "$(dirname "$0")/.."
s="$(mktemp -d)"; echo x >"$s/leak.txt"
[ -n "${STUB_STRAY:-}" ] && echo junk >stray.txt
if [ -n "${STUB_DIRTY:-}" ] && grep -q BAD a.txt; then echo junk >>d.txt; fi
if grep -q ENVX b.txt && [ -n "${STUB_ENV:-}" ]; then echo "bash: fork: retry: Resource temporarily unavailable"; echo "FAIL: backend tests"; exit 1; fi
if grep -q ENVX b.txt && [ -n "${STUB_KILL:-}" ]; then kill -9 $$; fi
if grep -q ENVX b.txt && [ -n "${STUB_NOFAIL:-}" ]; then exit 1; fi
if grep -q ENVX b.txt && [ -n "${STUB_MSG:-}" ]; then echo "$STUB_MSG"; echo "FAIL: backend tests"; exit 1; fi
if grep -q SLOW c.txt; then sleep "${STUB_SLEEP:-2}"; fi
if grep -Eq "BAD|ENVX" a.txt b.txt c.txt; then echo "FAIL: backend tests"; exit 1; fi
if [ -n "${STUB_BASEKILL:-}" ]; then echo "FAIL: backend tests"; kill -9 $$; fi
echo "smoke results ok: 6 of 6"
[ -n "${STUB_BASESLEEP:-}" ] && sleep "$STUB_BASESLEEP"
echo PASS
EOF
    {
      echo "#spot: m1 bad a"
      echo "m1 bad a|a.txt|s/ok/BAD/"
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
for msg in "OSError: [WinError 1455] The paging file is too small for this operation to complete" \
           "MemoryError" \
           "FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory" \
           "Error: spawn ENOMEM" \
           "RuntimeError: CUDA out of memory" \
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
S="$ROOT/s7e"; make_stub "$S"
echo '{}' >"$S/frontend/package.json"; echo '{}' >"$S/frontend/tsconfig.json"
(cd "$S" && git add -A && git commit -qm cfg) >/dev/null 2>&1
echo ' ' >>"$S/frontend/package.json"
run "$S" "$ROOT/7i.log" --quick --list; check "package.json change is refused" "$([ $? = 1 ] && grep -q 'frontend/package.json' "$ROOT/7i.log"; echo $?)"
(cd "$S" && git checkout -q -- frontend/package.json) >/dev/null 2>&1
echo ' ' >>"$S/frontend/tsconfig.json"
run "$S" "$ROOT/7j.log" --quick --list; check "tsconfig change is refused" "$([ $? = 1 ] && grep -q 'frontend/tsconfig.json' "$ROOT/7j.log"; echo $?)"

echo "7d. a renamed file: the old path counts as changed"
S="$ROOT/s7f"; make_stub "$S"
(cd "$S" && git mv b.txt b2.txt) >/dev/null 2>&1
run "$S" "$ROOT/7k.log" --quick --list
check "the item targeting the old path is selected" "$(grep -q 'm2 env b.*targets changed file b.txt' "$ROOT/7k.log"; echo $?)"

if [ "$fails" -gt 0 ]; then
  echo "FAIL: $fails check(s) failed"
  exit 1
fi
echo PASS
