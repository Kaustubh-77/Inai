#!/usr/bin/env bash
# Runs on the emulator (called by android-emulator-runner) in the android-e2e-record job
# (Prompt 16). Drives src/selftest/RecordSelfTest.tsx: real microphone capture on the emulator
# (virtual microphone fed by a synthetic host signal), the real backend on the CI host with the
# fake ASR provider and test-double tokens, and the real encrypted store.
# Synthetic audio and text only; nothing leaves the runner.
set -uo pipefail

PKG=com.inai
APK=app/android/app/build/outputs/apk/debug/app-debug.apk
PHASE=e2e-record
LOG=e2e-results.txt
: > "$LOG"
FAILED=0

note() { echo "$*" | tee -a "$LOG"; }
fail() { FAILED=1; note "FAIL|$*"; echo "::error title=e2e-record::$*"; }
pass() { note "PASS|$*"; }

adb install -r "$APK" > /dev/null || { fail "could not install the APK"; exit 1; }
# Permissions the user would grant through the system dialogs.
adb shell pm grant "$PKG" android.permission.RECORD_AUDIO
adb shell pm grant "$PKG" android.permission.POST_NOTIFICATIONS 2>/dev/null || true
# Capture may start only from a visible, resumed activity: keep the screen on and unlocked.
adb shell svc power stayon true
adb shell input keyevent KEYCODE_WAKEUP
adb shell wm dismiss-keyguard 2>/dev/null || true
# Route the host audio input (the synthetic signal) to the virtual microphone.
hostmic=$(adb emu avd hostmicon 2>&1 | tr '\r\n' '  ')
note "INFO|adb emu avd hostmicon: ${hostmic:-no output}"
# Which audio backends this emulator build has (diagnosis of the host audio path).
EMU_DIR="${ANDROID_HOME:-$ANDROID_SDK_ROOT}/emulator"
note "INFO|emulator audio help: $("$EMU_DIR/emulator" -help-all 2>&1 | grep -i -E 'audio|microphone|mic' | tr -s ' ' | tr '\n' ';' | head -c 600)"
note "INFO|emulator pulse libraries: $(ls "$EMU_DIR"/lib64 "$EMU_DIR"/lib64/* 2>/dev/null | grep -i -E 'pulse|asound|audio' | tr '\n' ' ' | head -c 300)"
note "INFO|qemu links: $(ldd "$EMU_DIR"/qemu/linux-x86_64/qemu-system-x86_64 2>/dev/null | grep -i -E 'pulse|asound' | tr -s ' ' | tr '\n' ';' | head -c 300)"
note "INFO|host libpulse: $(ldconfig -p 2>/dev/null | grep -m2 -o 'libpulse[^ ]*' | tr '\n' ' ')"

adb logcat -c
adb shell am force-stop "$PKG"
adb shell am start -n "$PKG/.MainActivity" --es inai.selftest "$PHASE" > /dev/null
done=0
probed=0
for i in $(seq 1 150); do
  if adb logcat -d | grep -a -q "INAI_SELFTEST_DONE|$PHASE|"; then done=1; break; fi
  # Once, while the recording is running: is the emulator reading the host audio input?
  if [ "$probed" -eq 0 ] && [ "$i" -ge 15 ]; then
    probed=1
    outputs=$(pactl list short source-outputs 2>&1 | tr '\t' ' ' | tr '\n' ';')
    note "INFO|host source-outputs (recording clients of PulseAudio): ${outputs:-none}"
    note "INFO|host default source: $(pactl get-default-source 2>&1)"
    clients=$(pactl list short clients 2>&1 | tr '\t' ' ' | tr '\n' ';')
    note "INFO|host PulseAudio clients: ${clients:-none}"
    note "INFO|pulse socket: $(ls -l "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pulse/native" 2>&1 | head -c 160)"
    emu=$(pgrep -f 'qemu-system' | head -n 1)
    if [ -n "$emu" ]; then
      note "INFO|emulator binary: $(readlink "/proc/$emu/exe" 2>&1 | sed 's#.*/emulator/#emulator/#')"
      # Audio-related variables only (no secrets exist in this job; this lists names and paths).
      envs=$(tr '\0' '\n' < "/proc/$emu/environ" 2>/dev/null | grep -E '^(PULSE_SERVER|XDG_RUNTIME_DIR|QEMU_AUDIO_DRV)=' | tr '\n' ' ')
      note "INFO|emulator process audio env: ${envs:-none}"
      note "INFO|emulator args: $(tr '\0' ' ' < "/proc/$emu/cmdline" 2>/dev/null | grep -o -E -- '-(allow-host-audio|noaudio|no-audio|audio [^ ]+)' | tr '\n' ' ')"
      note "INFO|emulator audio libraries: $(grep -o -E '[^ ]*(pulse|asound)[^ ]*\.so[^ ]*' "/proc/$emu/maps" 2>/dev/null | sort -u | tr '\n' ' ' | head -c 300)"
    else
      note "INFO|emulator process not found"
    fi
    note "INFO|guest audio input: $(adb shell dumpsys audio 2>/dev/null | grep -a -m3 -E 'AudioRecord|recording|Input' | tr -s ' ' | tr '\n' ';' | head -c 300)"
  fi
  sleep 2
done
adb logcat -d | grep -a "INAI_SELFTEST" | sed 's/^.*INAI_SELFTEST/INAI_SELFTEST/' | tee -a "$LOG"
# Device-side input level and VAD decisions (debuggable builds only; numbers, never audio).
adb logcat -d -s InaiAudioLevel:D | grep -a "max_dbfs" | tail -n 6 | sed 's/^.*max_dbfs/INFO|device input max_dbfs/' | tee -a "$LOG"
if adb logcat -d | grep -a -q "FATAL EXCEPTION"; then
  fail "the app crashed"
  adb logcat -d -s AndroidRuntime:E | head -n 40 | sed 's/^/    /'
  adb logcat -d -s AndroidRuntime:E | grep -a -E "FATAL|Exception|Error|Process:" | head -n 8 \
    | sed 's/^.*AndroidRuntime: */INFO|crash: /' | tee -a "$LOG"
fi
if [ "$done" -ne 1 ]; then
  fail "no result within 300 s"
  adb logcat -d -s ReactNativeJS:V InaiAudioEngine:V AndroidRuntime:E | tail -n 60 | sed 's/^/    /'
else
  if adb logcat -d | grep -a -q "INAI_SELFTEST|$PHASE|.*|FAIL|"; then fail "$PHASE: a check failed"; fi
  if adb logcat -d | grep -a -q "INAI_SELFTEST_DONE|$PHASE|failures=0"; then
    pass "$PHASE: all in-app checks passed"
  else
    fail "$PHASE: failures reported"
  fi
fi

# From outside the app: the store was wiped after account deletion, and no audio was written.
if adb shell "run-as $PKG ls databases" 2>/dev/null | grep -q "inai-local-store.db"; then
  fail "the encrypted database still exists after account deletion"
else
  pass "no local database remains after account deletion"
fi
if adb shell "run-as $PKG ls no_backup" 2>/dev/null | grep -q "inai_local_store.key"; then
  fail "the wrapped key still exists after account deletion"
else
  pass "no wrapped key remains after account deletion"
fi
AUDIO_FILES=$(adb shell "run-as $PKG find . -type f \( -name '*.pcm' -o -name '*.wav' -o -name '*.raw' -o -name '*.m4a' -o -name '*.aac' -o -name '*.opus' -o -name '*.amr' \)" | tr -d '\r')
if [ -z "$AUDIO_FILES" ]; then pass "no audio files in app storage after recording"; else fail "audio files found: $AUDIO_FILES"; fi

if [ "$FAILED" -ne 0 ]; then echo "E2E RECORD SELF-TEST FAILED"; exit 1; fi
echo "E2E RECORD SELF-TEST PASSED"
