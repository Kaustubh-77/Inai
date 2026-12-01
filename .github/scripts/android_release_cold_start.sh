#!/usr/bin/env bash
# Signed staging release cold-start stress test on an emulator (T10.0, closes I19 together with
# the other shards). Called by android-emulator-runner in the android-release-cold-start job.
#
# Each iteration force-stops the app and cold-starts it, then applies the process-scoped launch
# check in release_launch.sh (same process alive after the wait, no exit-info record for that
# process, no crash of it in the crash buffer, main window shown). All iterations run even after
# a failure, so the failure rate is measured; any failure fails the shard. Evidence for every
# failed or crashing iteration is kept for the job artifact.
#
# Environment: RELEASE_APK (signed staging APK), COLD_STARTS (iterations), WAIT_S (seconds after
# the first frame), SHARD (label). Emulator evidence only: not a physical-device result.
set -uo pipefail

RPKG=com.inai.staging
COLD_STARTS=${COLD_STARTS:-20}
WAIT_S=${WAIT_S:-10}
SHARD=${SHARD:-1}
LOG=cold-start-results.txt
EVIDENCE=cold-start-evidence
: > "$LOG"
mkdir -p "$EVIDENCE"
FAILED=0

note() { echo "$*" | tee -a "$LOG"; }
fail() { FAILED=1; note "FAIL|$*"; echo "::error title=release cold start::$*"; }
pass() { note "PASS|$*"; }

# shellcheck source=release_launch.sh
. "$(dirname "$0")/release_launch.sh"

note "INFO|shard=$SHARD cold_starts=$COLD_STARTS wait_s=$WAIT_S device=$(adb shell getprop ro.product.model | tr -d '\r') api=$(adb shell getprop ro.build.version.sdk | tr -d '\r')"
adb install -r "$RELEASE_APK" > /dev/null || { fail "could not install the staging APK"; exit 1; }
adb shell svc power stayon true
adb shell input keyevent KEYCODE_WAKEUP
adb shell wm dismiss-keyguard 2>/dev/null || true

ok=0
for i in $(seq 1 "$COLD_STARTS"); do
  label="shard${SHARD}-start$(printf '%02d' "$i")"
  release_cold_start "$label" "$WAIT_S" "$EVIDENCE"
  line="status=${RL_STATUS:-none} total_ms=${RL_TOTAL_MS:-?} pid=${RL_PID_START:-none}->${RL_PID_END:-none} window=$RL_WINDOW exit_reason=${RL_EXIT_REASON:-none}"
  if [ "$RL_OK" -eq 1 ]; then
    ok=$((ok + 1))
    note "START|$label|PASS|$line"
  else
    note "START|$label|FAIL|$line|$RL_DETAIL"
    fail "$label: $RL_DETAIL"
    grep -a -E "FATAL|Exception|Error|Process:|Caused by" "$EVIDENCE/$label-crash-buffer.txt" 2>/dev/null \
      | head -n 12 | sed -E 's/^[0-9-]+ [0-9:.]+ +[0-9]+ +[0-9]+ [A-Z] [^:]*: ?//; s/^/INFO|crash: /' | tee -a "$LOG"
  fi
  if [ "$RL_INAI_DEBUG_CRASH" = yes ]; then fail "$label: the debug build crashed"; fi
  if [ -n "$RL_OTHER_CRASHES" ]; then note "INFO|$label: other processes crashed: $RL_OTHER_CRASHES"; fi
done

note "SUMMARY|shard=$SHARD|passed=$ok/$COLD_STARTS"

# Regression check for I19 (activity recreation with saved state): one more cold start, then a
# system font size change and back; the same process must survive.
release_cold_start "shard${SHARD}-recreate-launch" "$WAIT_S" "$EVIDENCE"
if [ "$RL_OK" -eq 1 ]; then
  release_recreate_check "shard${SHARD}-recreate" "$EVIDENCE"
  if [ "$RR_OK" -eq 1 ]; then
    note "RECREATE|shard=$SHARD|PASS|font size 1.3 then 1.0, same process"
  else
    note "RECREATE|shard=$SHARD|FAIL|$RR_DETAIL"
    fail "shard $SHARD: activity recreation failed ($RR_DETAIL)"
    grep -a -E "FATAL|Exception|Error|Process:|Caused by" "$EVIDENCE/shard${SHARD}-recreate-crash-buffer.txt" 2>/dev/null \
      | head -n 12 | sed -E 's/^[0-9-]+ [0-9:.]+ +[0-9]+ +[0-9]+ [A-Z] [^:]*: ?//; s/^/INFO|recreate crash: /' | tee -a "$LOG"
  fi
else
  note "RECREATE|shard=$SHARD|FAIL|launch before the check failed: $RL_DETAIL"
  fail "shard $SHARD: launch before the recreation check failed ($RL_DETAIL)"
fi
if [ "$FAILED" -ne 0 ]; then echo "RELEASE COLD-START STRESS FAILED"; exit 1; fi
echo "RELEASE COLD-START STRESS PASSED"
