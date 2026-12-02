# Android physical-device test plan (Prompt 6 / T4.2)

Status: **formal cases not yet run.** Informal demo evidence from one phone (2026-12-01/02) is recorded below and does not pass any case. Record the device model, Android version, OEM skin, build and date for every run. Do not mark a case passed without running it.

## Setup
1. Enable developer options and USB debugging on the device and connect it. `adb devices -l` must list it.
2. `cd app && npm start` (Metro), then `npm run android` or `adb install android/app/build/outputs/apk/debug/app-debug.apk`.
3. Recording needs a verified language. Run the backend locally with the fake provider and a test-only catalog entry, as in `backend/tests/api/conftest.py` or `backend/tests/e2e/fake_stream_server.py`. The automated emulator version of this path is the CI job `android-e2e-record` (Prompt 16).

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

## Informal demo evidence (not completed test cases)
These runs were demo rehearsals and diagnostics, not executions of the cases above. **No A, P or R case is passed by them.**

| Item | Value |
|---|---|
| Device | Motorola edge 20 fusion |
| Android | 13 |
| Build | Debug build `com.inai` (versionName 1.0, versionCode 1), installed 2026-12-01; the branded debug build (launcher icon, start-up screen, notification icon; commit `15c1d7d`) installed 2026-12-03. JavaScript came from Metro over `adb reverse`. Local-only settings `DEV_TARGET='device'` and `devTestBackendAuth: true`, not committed |
| Backend | Local test server in Docker Desktop (`docs/demo/2026-12-04-demo-runbook.md`). Fake provider, or the local Sherpa test model (streaming Zipformer English) |
| Dates | 2026-12-01 (evening), 2026-12-02 and 2026-12-03 |

Observed:
- **Recording flow:** onboarding and consent, Specific Conversation recording, pause and resume, Stop. History, the transcript detail screen and editing worked with the encrypted local store.
- **Live captions:** interim results then finals with times, from the fake provider and from the local test model.
- **Local test model, before the spelling corrections:** "Hello" became "Hallo", "Inai" became "Inay", "Today" became "To day", and "Hello Inai, how are you today" became "Hallow in e how are you to day".
- **After the corrections:**
  - "Hello" became "Hollow" in one utterance and "Hello" in another;
  - "Today" was first recognised as "Torea", then as "Today" on a second attempt;
  - the sentence became "Hello unite how are you today";
  - "Inai" is still misrecognised.
- **Pipeline:**
  - one final per phrase;
  - no duplicated finals;
  - 0 capture gaps;
  - no backend warnings or errors;
  - pause and resume opened new provider sessions;
  - every stream ended with `user_stop` once the recording was stopped.
- **Branded build with the local test model (2026-12-03):** live captions appeared while speaking and the conversation appeared in History (both observed by the tester); the finals were saved (one conversation, two finals, `user_stop`, 0 capture gaps, no backend errors). Accuracy was not re-measured; the English-only and Indian-English limitations above still apply.
- **Not observed or not checked:** TalkBack, font scaling, Indic scripts, battery and OEM behaviour, calls, permission revocation, storage and backup checks, and long sessions. These remain formal cases.

## Prompt 14 additions (Android-first): not yet run
These need a physical Android device. Emulator results do not count for them. Record the device, Android version, OEM skin, build and date.

| # | Case | Expected |
|---|---|---|
| P1 | Hardware-backed key | `KeyInfo.isInsideSecureHardware` (or the StrongBox security level) reported for the store's wrapping key. The CI emulator uses a software Keystore, so this is **unverified** until run on a device |
| P2 | Keystore after a device lock-screen change or a restore to a new device | The store fails closed (`unreadable` or `key_unavailable`), is wiped, and downloads again. It never opens unencrypted |
| P3 | OEM Keystore behaviour (Samsung, Xiaomi, others) | As P1 and P2; record any OEM-specific failures |
| P4 | Privacy screen on: recents (app switcher) thumbnail, screenshot, screen recording | Thumbnail blank; screenshot blocked. After a cold start it is hidden before the first frame |
| P5 | Consent: new account; notice version changed on the server | Notices shown before Home. After a version change they are shown again. A recording started before accepting is refused with the notice message. Needs a backend with notice versions configured; the loopback test backend (`tests.e2e.fake_stream_server`) requires none, so it skips this screen |
| P6 | Sign-out or Delete account while recording | Refused with "Stop the recording first". The notification and capture stay under the user's control |
| P7 | Delete account (online), then the same sign-in again (sign-in methods are not decided yet) | Server data and local store gone; the next sign-in starts empty and shows the notices |
| P8 | TalkBack: every screen | Logical focus order. Buttons announce their role, state (selected, disabled) and per-message context. Partial captions are never read; finals are read politely when the setting is on; banners are announced |
| P9 | System font size at maximum plus caption size 200% | Nothing clipped; Pause and Stop stay on screen with two banners showing |
| P10 | Tamil, Telugu, Kannada and Malayalam text in captions, titles and search | Shaping and combining marks correct; nothing clipped at 1.5 line height |
| P11 | Long Full-Day transcript (more than 2,000 messages) | Detail scrolls smoothly; memory stays bounded |
| P12 | Haptics with "Vibration" off or in Do Not Disturb | Record what the OS allows. The visual banner always appears |
| P13 | Start capture from a background activity (for example triggered while another app is in front) | Refused (`not_in_foreground`) |
| P14 | Network loss for longer than the replay window, then recovery | One gap shown inline and in the banner; no duplicated captions; no invented text |

Also outstanding: usability and caption-readability sessions with deaf and hard-of-hearing participants (consent and recruitment plan needed), and legal/privacy review before real-user streaming.

## Prompt 15 additions: release builds (not yet run)
Use a staging release signed with a non-debug key (`docs/release/android-release.md`). Emulator results (CI section 8) do not count for these.

| # | Case | Expected |
|---|---|---|
| R1 | Install the staging release next to a production or debug build | Both installed (`com.inai.staging` and `com.inai`), labelled "Inai Staging" and "Inai", with separate data. Clearing one does not touch the other |
| R2 | A user-installed CA certificate plus an intercepting proxy on the device | TLS to the backend fails; no request is readable in the proxy. Debug builds may differ |
| R3 | Release build pointed at an unreachable or misconfigured endpoint | Clear offline or error state; no crash; nothing is sent to any other host |
| R4 | Cold start, background, return, screen lock during recording (release build, not debuggable) | As the A cases, with the release build. No developer menu, no Metro connection attempts |
| R5 | `adb shell run-as <package>` and `adb backup`/`bmgr backupnow` on the release build | `run-as` refused (not debuggable); backup refused |
| R6 | Upgrade from the previous release (same signing key, higher `versionCode`) | Local store, settings and the privacy screen survive the upgrade; pending edits still sync |
| R7 | With the release build open on Home, History and a conversation: change the system font size, the display size and the system language (each, then back); also force a process-death restore (enable "Don't keep activities" or kill the backgrounded app, then return) | No crash (I19); the app stays responsive and is recreated. After a process-death restore it may reopen on its first screen (expected since T10.0); recording state and an open capture gap are still shown honestly. CI covers only the font-size change on an emulator |
