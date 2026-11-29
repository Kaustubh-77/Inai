# Android physical-device test plan (Prompt 6 / T4.2)

Status: **not yet run**. No physical device was connected when the engine was built. Record the device model, Android version, OEM skin, build and date for every run. Do not mark a case passed without running it.

## Setup
1. Enable developer options and USB debugging on the device and connect it. `adb devices -l` must list it.
2. `cd app && npm start` (Metro), then `npm run android` or `adb install android/app/build/outputs/apk/debug/app-debug.apk`.
3. Recording needs a verified language. Run the backend locally with the fake provider and a test-only catalog entry, as in `backend/tests/api/conftest.py`. Until the transport exists (Prompt 8), the engine captures and runs VAD but does not stream.

## Cases
| # | Case | Expected |
|---|---|---|
| A1 | First start: permission explanation, then Allow | Rationale shown before the system dialog. On Android 13+ the notification permission is requested too |
| A2 | Deny once, then deny again | State `denied`, then `blocked`. The Settings link opens app settings |
| A3 | Start capture | Persistent notification "Inai is listening" with a Stop action. Status shows Recording. The OS microphone indicator is on |
| A4 | Pause | Microphone indicator turns off, notification "Inai is paused", no gap, no vibration |
| A5 | Resume | Indicator on, Recording |
| A6 | Background the app for 10 minutes, screen locked | Capture continues (notification visible). Returning to the app re-attaches with the correct state |
| A7 | Incoming phone call during capture | Interrupted banner, vibration, gap opened. After the call ends, capture resumes automatically and the gap closes |
| A8 | Another app records (for example the voice recorder) | Same as A7 if Android silences Inai, otherwise documented behaviour |
| A9 | Plug or unplug a headset or Bluetooth microphone | Route-change warning. Capture continues |
| A10 | Revoke the microphone permission in Settings during capture | The process is killed by the OS. On next launch: status failed, `process_terminated`, user must start again |
| A11 | Force-stop the app from Settings during capture | As A10. A gap starts at the last-alive marker (at most about 5 s early) |
| A12 | Stop from the notification action | Capture stops, notification removed, state stopped |
| A13 | Start capture with the app in the background (adb broadcast or similar) | Refused: never starts silently |
| A14 | Notification permission denied (Android 13+) | Capture still works. Recording state stays visible in the app |
| A15 | Battery saver and OEM battery restrictions (Samsung, Xiaomi and others) | Document whether capture survives 1 hour in the background |
| A16 | Storage check after a session | `adb shell run-as com.inai ls -R` shows no audio files. Shared preferences hold only the stream id and timestamps |
| A17 | Backup | `adb shell bmgr backupnow com.inai` backs up nothing (rules exclude all data) |

## Device matrix (to fill in)
| Device | Android | Build | Date | Result |
|---|---|---|---|---|
| | | | | |
