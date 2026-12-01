#!/usr/bin/env bash
# Runs on the emulator (called by android-emulator-runner). Drives the debuggable app through the
# encrypted-store self-test phases and inspects the database files on disk from outside the app.
# Synthetic data only. The wrapped key file is never printed.
set -uo pipefail

PKG=com.inai
APK=app/android/app/build/outputs/apk/debug/app-debug.apk
ENC_DB=databases/inai-local-store.db
PLAIN_DB=databases/inai-selftest-plain-control.db
KEY_FILE=no_backup/inai_local_store.key
MARKER=INAI_SELFTEST_MARKER_7f3a9c51
LOG=selftest-results.txt
: > "$LOG"
FAILED=0

note() { echo "$*" | tee -a "$LOG"; }
fail() { FAILED=1; note "FAIL|$*"; echo "::error title=store-selftest::$*"; }
pass() { note "PASS|$*"; }

on_device() { adb exec-out "run-as $PKG sh -c '$1'"; }

run_phase() {
  local phase=$1
  adb logcat -c
  adb shell am force-stop "$PKG"
  adb shell am start -n "$PKG/.MainActivity" --es inai.selftest "$phase" > /dev/null
  local done=0
  for _ in $(seq 1 120); do
    if adb logcat -d | grep -q "INAI_SELFTEST_DONE|$phase|"; then done=1; break; fi
    sleep 2
  done
  adb logcat -d | grep -a "INAI_SELFTEST" | sed 's/^.*INAI_SELFTEST/INAI_SELFTEST/' | tee -a "$LOG"
  if adb logcat -d | grep -a -q "FATAL EXCEPTION"; then
    fail "$phase: the app crashed"
    adb logcat -d -s AndroidRuntime:E | head -n 40 | sed 's/^/    /'
  fi
  if [ "$done" -ne 1 ]; then
    fail "$phase: no result within 240 s"
    adb logcat -d -s ReactNativeJS:V ReactNative:V AndroidRuntime:E | tail -n 40 | sed "s/^/    /"
    return
  fi
  if adb logcat -d | grep -a -q "INAI_SELFTEST|$phase|.*|FAIL|"; then fail "$phase: a check failed"; fi
  if ! adb logcat -d | grep -a -q "INAI_SELFTEST_DONE|$phase|failures=0"; then fail "$phase: failures reported"; else pass "$phase: all in-app checks passed"; fi
}

adb install -r "$APK" > /dev/null || { fail "could not install the APK"; exit 1; }

# 1. Create the encrypted store, write a marker, reopen.
run_phase store-write
if [ "$FAILED" -ne 0 ]; then echo "STORE SELF-TEST FAILED"; exit 1; fi

# 2. Inspect the files on disk from outside the app. Every check first requires the file to
#    exist, so a missing file can never count as "no plaintext found".
adb shell "run-as $PKG ls -l databases no_backup" | sed 's/^/    /'
exists() { on_device "test -s $1 && echo yes" | grep -q yes; }
if ! exists "$ENC_DB"; then
  fail "the encrypted database file does not exist; skipping the on-disk checks"
  echo "STORE SELF-TEST FAILED"; exit 1
fi
if ! exists "$PLAIN_DB"; then
  fail "the plaintext control database does not exist; the plaintext check cannot be trusted"
  echo "STORE SELF-TEST FAILED"; exit 1
fi
if ! exists "$KEY_FILE"; then
  fail "the wrapped key file does not exist"
  echo "STORE SELF-TEST FAILED"; exit 1
fi
HEADER=$(on_device "head -c 16 $ENC_DB" | xxd -p | tr -d '\n')
if [ "$HEADER" = "53514c69746520666f726d6174203300" ]; then
  fail "the database file starts with the plaintext SQLite header"
else
  pass "the database file has no plaintext SQLite header"
fi
SIZE=$(on_device "wc -c < $ENC_DB" | tr -d '[:space:]')
if [ "${SIZE:-0}" -ge 4096 ]; then pass "the encrypted database exists (${SIZE} bytes)"; else fail "the encrypted database is missing or empty (${SIZE:-none})"; fi
# Control first: the same marker in an unkeyed database must be findable, or the grep proves nothing.
CONTROL_HITS=$(on_device "cat ${PLAIN_DB}*" | grep -a -c "$MARKER" || true)
if [ "${CONTROL_HITS:-0}" -ge 1 ]; then pass "control: the marker is visible in a plaintext database (the check can detect plaintext)"; else fail "control: the marker was not found in the plaintext control database"; fi
ENC_HITS=$(on_device "cat ${ENC_DB}*" | grep -a -c "$MARKER" || true)
if [ "${ENC_HITS:-0}" -eq 0 ]; then pass "the marker does not appear anywhere in the encrypted database or its journal files"; else fail "the marker is readable in the encrypted database files"; fi
TABLE_HITS=$(on_device "cat ${ENC_DB}*" | grep -a -c "CREATE TABLE" || true)
if [ "${TABLE_HITS:-0}" -eq 0 ]; then pass "no schema text is readable in the encrypted database files"; else fail "schema text is readable in the encrypted database files"; fi
KEY_HEAD=$(on_device "head -c 2 $KEY_FILE" | xxd -p | tr -d '\n')
if [ "${KEY_HEAD:0:2}" = "01" ]; then pass "the wrapped key file exists with format version 1 (a Keystore-wrapped key, not the raw key)"; else fail "the wrapped key file is missing or has an unexpected format"; fi
if ! on_device "ls databases" | grep -q "inai-local-store.db"; then fail "the database is not in the app-private databases directory"; fi

# 3. New process: persistence, wrong key, no key, key loss, wipe.
run_phase store-verify

# 4. Damage the wrapped key (flip the last byte of the GCM tag) and expect a fail-closed store.
adb shell "run-as $PKG sh -c \"printf '\\377' | dd of=$KEY_FILE bs=1 seek=61 count=1 conv=notrunc 2>/dev/null\""
run_phase store-corrupt

# Final check that no plaintext database appeared after the failure paths (the wipe-and-recover
# step leaves a fresh encrypted store, so the file must exist).
if ! exists "$ENC_DB"; then fail "no database after recovery"; fi
HEADER=$(on_device "head -c 16 $ENC_DB" | xxd -p | tr -d '\n')
if [ "$HEADER" = "53514c69746520666f726d6174203300" ]; then fail "a plaintext database exists after the failure paths"; else pass "no plaintext database after the failure paths"; fi

# 5. Privacy screen (FLAG_SECURE) and device settings, checked from outside the app.
SETTINGS=shared_prefs/inai_device_settings.xml
inai_window_flags() {
  # Flags of the Inai activity window, for example "fl=LAYOUT_IN_SCREEN SECURE ...".
  adb shell dumpsys window windows | grep -A 40 'com.inai/com.inai.MainActivity' | grep -m1 -o 'fl=[A-Z_ |0-9x]*'
}
expect_secure() {
  local want=$1 label=$2 flags
  sleep 3
  flags=$(inai_window_flags)
  if [ -z "$flags" ]; then fail "$label: the Inai window was not found in dumpsys"; return; fi
  if echo "$flags" | grep -q SECURE; then
    if [ "$want" = yes ]; then pass "$label: FLAG_SECURE is set"; else fail "$label: FLAG_SECURE is still set"; fi
  else
    if [ "$want" = no ]; then pass "$label: FLAG_SECURE is clear"; else fail "$label: FLAG_SECURE is not set ($flags)"; fi
  fi
}

run_phase privacy-on
expect_secure yes "after enabling"
# Cold start without the self-test: MainActivity must apply the stored setting before drawing,
# and the normal app (AppContext re-applies the stored preference) must keep it enabled.
adb shell am force-stop "$PKG"
adb shell am start -n "$PKG/.MainActivity" > /dev/null
expect_secure yes "after a cold start"
if on_device "cat $SETTINGS" | grep -q 'hideInAppSwitcher&quot;:true'; then
  pass "the hide-in-app-switcher preference is still enabled after a cold start"
else
  fail "the hide-in-app-switcher preference is not enabled in $SETTINGS after a cold start"
fi
if on_device "cat $SETTINGS" | grep -q 'name="native.secure_screen" value="true"'; then
  pass "the privacy setting is stored natively"
else
  fail "the privacy setting is not in $SETTINGS"
fi
if on_device "cat $SETTINGS" | grep -q 'INAI_SETTINGS_MARKER_51c9'; then
  pass "device settings persist in the app-private settings file"
else
  fail "the settings marker is missing from $SETTINGS"
fi
run_phase privacy-off
expect_secure no "after disabling"

# 6. Backups: allowBackup=false and the extraction rules must leave nothing to back up.
adb shell bmgr enable true > /dev/null 2>&1 || true
BACKUP=$(adb shell bmgr backupnow "$PKG" 2>&1 | tr -d '\r')
echo "$BACKUP" | sed 's/^/    /'
if echo "$BACKUP" | grep -qi "not allowed\|BackupNotAllowed\|backup is not allowed"; then
  pass "backup of $PKG is refused"
else
  fail "backup of $PKG was not refused"
fi

# 7. No audio or token-like content in app storage (this run records no audio; the check
#    guards against files written by the store and settings code).
AUDIO_FILES=$(adb shell "run-as $PKG find . -type f \( -name '*.pcm' -o -name '*.wav' -o -name '*.raw' -o -name '*.m4a' -o -name '*.aac' -o -name '*.opus' -o -name '*.amr' \)" | tr -d '\r')
if [ -z "$AUDIO_FILES" ]; then pass "no audio files in app storage"; else fail "audio files found: $AUDIO_FILES"; fi
if on_device "cat shared_prefs/*.xml" | grep -q 'eyJ'; then
  fail "token-like (JWT) content in shared preferences"
else
  pass "no token-like content in shared preferences"
fi

# 8. Release build smoke test (staging, signed with this run's throwaway key). It must install
#    next to the debug build, start and stay up without a crash, and must not be debuggable.
#    This is an emulator check only; it is not evidence of behaviour on physical devices.
if [ -n "${RELEASE_APK:-}" ]; then
  RPKG=com.inai.staging
  # Process-scoped launch check shared with the cold-start stress test (T10.0).
  # shellcheck source=release_launch.sh
  . "$(dirname "$0")/release_launch.sh"
  if adb install -r "$RELEASE_APK" > /dev/null; then
    pass "release: the staging APK installs"
    release_cold_start "smoke" 15 "release-evidence"
    note "INFO|release launch: status=${RL_STATUS:-none} total_ms=${RL_TOTAL_MS:-?} pid=${RL_PID_START:-none}->${RL_PID_END:-none} exit_reason=${RL_EXIT_REASON:-none}"
    if [ "$RL_OWN_CRASH" = yes ] || [ -n "$RL_EXIT_REASON" ]; then
      fail "release: the app crashed after launch (${RL_DETAIL})"
      # Exception class, message and process of the release app's own crash, into the results.
      grep -a -E "FATAL|Exception|Error|Process:|Caused by" "release-evidence/smoke-crash-buffer.txt" 2>/dev/null \
        | head -n 12 | sed -E 's/^[0-9-]+ [0-9:.]+ +[0-9]+ +[0-9]+ [A-Z] [^:]*: ?//; s/^/INFO|release crash: /' | tee -a "$LOG"
    else
      pass "release: no crash within 15 s of launch (process ${RL_PID_START} still running, no exit record)"
    fi
    if [ "$RL_INAI_DEBUG_CRASH" = yes ]; then
      # Not the release, but still our app: never ignored.
      fail "release check: the debug build (com.inai) crashed during the release launch"
    fi
    if [ -n "$RL_OTHER_CRASHES" ]; then
      note "INFO|release check: other processes crashed meanwhile: $RL_OTHER_CRASHES"
    fi
    if [ -n "$RL_PID_END" ] && [ "$RL_PID_END" = "$RL_PID_START" ]; then
      pass "release: the app process is running"
    else
      fail "release: the app process is not running (${RL_PID_START:-none} -> ${RL_PID_END:-none})"
    fi
    if [ "$RL_WINDOW" = yes ]; then
      pass "release: the main window is shown"
    else
      fail "release: the main window was not found"
    fi
    # Regression check for I19: an activity recreation with saved state (system font size
    # change) must not crash the app.
    if [ "$RL_OK" -eq 1 ]; then
      release_recreate_check "smoke-recreate" "release-evidence"
      if [ "$RR_OK" -eq 1 ]; then
        pass "release: survives activity recreation (font size 1.3 then 1.0, same process)"
      else
        fail "release: activity recreation failed ($RR_DETAIL)"
        grep -a -E "FATAL|Exception|Error|Process:|Caused by" "release-evidence/smoke-recreate-crash-buffer.txt" 2>/dev/null \
          | head -n 12 | sed -E 's/^[0-9-]+ [0-9:.]+ +[0-9]+ +[0-9]+ [A-Z] [^:]*: ?//; s/^/INFO|recreate crash: /' | tee -a "$LOG"
      fi
    else
      fail "release: activity recreation not checked (the launch failed)"
    fi
    # The package's own flags are authoritative. run-as output is logged for information only:
    # in CI run 46591302261 the earlier run-as assertion failed for an uncaptured reason, while in
    # run 46593937090 run-as refused the package as expected (with ro.debuggable=1).
    PKG_FLAGS=$(adb shell dumpsys package "$RPKG" | tr -d '\r' | grep -m1 -E '^\s*(pkgFlags|flags)=\[')
    if [ -z "$PKG_FLAGS" ]; then
      fail "release: package flags not found in dumpsys"
    elif echo "$PKG_FLAGS" | grep -q DEBUGGABLE; then
      fail "release: the installed package is debuggable ($PKG_FLAGS)"
    else
      pass "release: the installed package is not debuggable ($(echo "$PKG_FLAGS" | xargs))"
    fi
    note "INFO|ro.debuggable=$(adb shell getprop ro.debuggable | tr -d '\r'); run-as: $(adb shell "run-as $RPKG true" 2>&1 | tr -d '\r' | head -c 120)"
    RBACKUP=$(adb shell bmgr backupnow "$RPKG" 2>&1 | tr -d '\r')
    if echo "$RBACKUP" | grep -qi "not allowed\|BackupNotAllowed\|backup is not allowed"; then
      pass "release: backup of $RPKG is refused"
    else
      fail "release: backup of $RPKG was not refused"
    fi
  else
    fail "release: could not install the staging APK"
  fi
fi

if [ "$FAILED" -ne 0 ]; then echo "STORE SELF-TEST FAILED"; exit 1; fi
echo "STORE SELF-TEST PASSED"