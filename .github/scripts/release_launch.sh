#!/usr/bin/env bash
# Shared, process-scoped launch check for the signed staging release on an emulator (T10.0).
# Sourced by android_store_selftest.sh (section 8) and android_release_cold_start.sh.
#
# Earlier the smoke test failed on any "FATAL EXCEPTION" in the whole logcat, so a crash of
# another process (for example the debug build installed by earlier phases) could be blamed on
# the release, and a crash of the release had no process attribution. This check follows the
# release app's own process:
#   - launch with `am start -W` (waits for the first frame) and record its status and time;
#   - record the process ID right after launch and again after a wait: it must be the same
#     live process;
#   - read the crash buffer (`logcat -b crash`) and attribute each crash by process name;
#   - read Android's exit-info for the package (ApplicationExitInfo, Android 11+) and look for a
#     record of exactly that process ID: if present, the process died, with its reason;
#   - check that the main window is shown.
# Evidence (launch output, crash buffer, exit-info, the process's own log and recent errors) is
# written to the evidence directory whenever the launch fails or any process crashed.
# Synthetic data only: the release build points at reserved .invalid endpoints and holds no
# account, token or transcript.

RPKG=${RPKG:-com.inai.staging}
RACTIVITY="$RPKG/com.inai.MainActivity"

# Outputs of release_cold_start (globals, read by the caller).
RL_OK=0
RL_STATUS=""
RL_TOTAL_MS=""
RL_PID_START=""
RL_PID_END=""
RL_OWN_CRASH=no
RL_INAI_DEBUG_CRASH=no
RL_OTHER_CRASHES=""
RL_EXIT_REASON=""
RL_WINDOW=no
RL_DETAIL=""

# Reason of the exit-info record for one process ID, or empty if there is none.
_rl_exit_reason() {
  local pid=$1 info=$2
  printf '%s\n' "$info" | awk -v pid="$pid" '
    $0 ~ ("pid=" pid "([^0-9]|$)") { found = 1 }
    found && /reason=/ {
      match($0, /reason=[0-9]+ \([A-Z_]+\)/)
      if (RSTART > 0) { print substr($0, RSTART + 7, RLENGTH - 7) } else { print "unknown" }
      exit
    }'
}

# release_cold_start LABEL WAIT_SECONDS EVIDENCE_DIR
release_cold_start() {
  local label=$1 wait_s=$2 evidence=$3
  RL_OK=0 RL_STATUS="" RL_TOTAL_MS="" RL_PID_START="" RL_PID_END="" RL_OWN_CRASH=no
  RL_INAI_DEBUG_CRASH=no RL_OTHER_CRASHES="" RL_EXIT_REASON="" RL_WINDOW=no RL_DETAIL=""
  mkdir -p "$evidence"

  adb shell am force-stop "$RPKG"
  adb logcat -b all -c
  local start_out
  start_out=$(adb shell am start -W -n "$RACTIVITY" 2>&1 | tr -d '\r')
  RL_STATUS=$(printf '%s\n' "$start_out" | sed -n 's/^Status: //p' | head -n 1)
  RL_TOTAL_MS=$(printf '%s\n' "$start_out" | sed -n 's/^TotalTime: //p' | head -n 1)
  RL_PID_START=$(adb shell pidof "$RPKG" | tr -d '\r' | awk '{print $1}')
  sleep "$wait_s"
  RL_PID_END=$(adb shell pidof "$RPKG" | tr -d '\r' | awk '{print $1}')

  local crash exitinfo
  crash=$(adb logcat -d -b crash 2>/dev/null | tr -d '\r')
  exitinfo=$(adb shell dumpsys activity exit-info "$RPKG" 2>/dev/null | tr -d '\r')
  if printf '%s\n' "$crash" | grep -q "Process: $RPKG,"; then RL_OWN_CRASH=yes; fi
  # The debug build (com.inai) is ours too: its crash is reported separately, never ignored.
  if printf '%s\n' "$crash" | grep -q "Process: com\.inai,"; then RL_INAI_DEBUG_CRASH=yes; fi
  RL_OTHER_CRASHES=$(printf '%s\n' "$crash" | sed -n 's/.*Process: \([^,]*\),.*/\1/p' \
    | grep -v -x -e "$RPKG" -e "com.inai" | sort -u | tr '\n' ' ')
  if [ -n "$RL_PID_START" ]; then
    RL_EXIT_REASON=$(_rl_exit_reason "$RL_PID_START" "$exitinfo")
  fi
  if adb shell dumpsys window windows | grep -q "$RACTIVITY"; then RL_WINDOW=yes; fi

  local problems=()
  [ "$RL_STATUS" = "ok" ] || problems+=("launch status '${RL_STATUS:-none}'")
  [ -n "$RL_PID_START" ] || problems+=("no process after launch")
  if [ -n "$RL_PID_START" ] && [ "$RL_PID_END" != "$RL_PID_START" ]; then
    problems+=("process ${RL_PID_START} gone after ${wait_s} s (now '${RL_PID_END:-none}')")
  fi
  [ -n "$RL_EXIT_REASON" ] && problems+=("exit-info for pid ${RL_PID_START}: ${RL_EXIT_REASON}")
  [ "$RL_OWN_CRASH" = yes ] && problems+=("crash of $RPKG in the crash buffer")
  [ "$RL_WINDOW" = yes ] || problems+=("main window not shown")
  if [ ${#problems[@]} -eq 0 ]; then RL_OK=1; fi
  RL_DETAIL=$(printf '%s; ' "${problems[@]}")
  RL_DETAIL=${RL_DETAIL%; }

  if [ "$RL_OK" -ne 1 ] || [ -n "$crash" ]; then
    {
      echo "label=$label wait_s=$wait_s ok=$RL_OK"
      echo "status=$RL_STATUS total_ms=$RL_TOTAL_MS pid_start=$RL_PID_START pid_end=$RL_PID_END"
      echo "own_crash=$RL_OWN_CRASH debug_build_crash=$RL_INAI_DEBUG_CRASH other_crashes=$RL_OTHER_CRASHES"
      echo "exit_reason=$RL_EXIT_REASON window=$RL_WINDOW"
      echo "problems=$RL_DETAIL"
      echo "--- am start -W"
      printf '%s\n' "$start_out"
    } > "$evidence/$label-summary.txt"
    printf '%s\n' "$crash" > "$evidence/$label-crash-buffer.txt"
    printf '%s\n' "$exitinfo" > "$evidence/$label-exit-info.txt"
    if [ -n "$RL_PID_START" ]; then
      adb logcat -d --pid="$RL_PID_START" 2>/dev/null | tr -d '\r' | tail -n 400 > "$evidence/$label-process-log.txt"
    fi
    adb logcat -d '*:E' 2>/dev/null | tr -d '\r' | tail -n 300 > "$evidence/$label-errors.txt"
    adb shell dumpsys meminfo 2>/dev/null | tr -d '\r' | head -n 40 > "$evidence/$label-meminfo.txt"
  fi
}
