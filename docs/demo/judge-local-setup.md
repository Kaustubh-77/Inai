# Inai judge setup guide (local backend, Android phone over USB)

This guide lets you run the complete Inai app on **your own computer and Android phone**, with real speech recognition (sherpa-onnx with the streaming Zipformer English model). You will need nothing from the Inai team except this public repository and the APK published as the pre-release [v1.0.0-demo](https://github.com/Kaustubh-77/Inai/releases/tag/v1.0.0-demo).

**Before you start:**
- Setup takes about 30 to 90 minutes for someone familiar with Docker, Python and `adb` (estimate).
- No accounts or credentials are needed.
- The steps have **not yet been verified on a fresh machine**. If one fails, please open an issue in the repository with the step number and the error message. Don't include passwords or personal data.

**Why a local backend?** No Inai backend is hosted. The app talks to a backend on your computer through a USB connection (`adb reverse`). Audio goes only to that backend, is not stored, and never leaves your computer. Transcript text is stored in your own PostgreSQL database.

## How to read the labels

- **[Verified]**: done on the maintainers' demo setup (an x86_64 computer with Docker, one Android 13 phone over USB).
- **[Not yet verified]**: written from the repository's code and documentation, but **not yet run end to end on a fresh machine**. Please report any step that does not work as written.
- **[Upstream]**: installation of a third-party tool. Follow that tool's official instructions.

The maintainers' demo ran the backend inside a Docker Linux container. Running it directly with `uv`, as in step 6 below, uses the same code and commands but has **not yet been verified on a fresh machine**.

---

## 1. Prerequisites

**Computer**
- Windows, macOS or Linux on x86_64 or arm64, with about 4 GB of free RAM. The idle backend and database used about 0.4 GB on the demo setup [Verified]. Arm64 computers are [Not yet verified].
- Internet access for the downloads. Speech recognition itself runs offline on your computer.
- About 1.5 GB of free disk space for the Python environment, the model and the database [Estimate].

**Phone**
- Android 7.0 or later on a 64-bit ARM (arm64-v8a) phone. The supplied APK contains arm64-v8a code only. Tested on Android 13 [Verified].
- USB debugging enabled (Settings → About phone → tap *Build number* seven times, then Settings → System → Developer options → *USB debugging*). Menu names vary by manufacturer.
- A USB **data** cable.

**People**
- A quiet room. Only people who have agreed to be recorded should speak. Captions can be wrong, and the model is English only.

## 2. Clone the repository

```bash
git clone https://github.com/Kaustubh-77/Inai.git
cd Inai
```

## 3. Install the tools [Upstream]

| Tool | Version | Where to get it |
|---|---|---|
| Git | any recent | <https://git-scm.com/downloads> |
| Docker | Docker Desktop or Docker Engine | <https://docs.docker.com/get-docker/> |
| uv (Python package manager) | recent | <https://docs.astral.sh/uv/getting-started/installation/> |
| Python | **3.11** (the backend requires `>=3.11,<3.12`) | `uv python install 3.11` |
| Android platform-tools (`adb`) | recent | <https://developer.android.com/tools/releases/platform-tools> |

Check them:

```bash
git --version
docker --version
uv --version
uv python find 3.11
adb version
```

## 4. Start PostgreSQL

Use a named volume so your data survives container restarts, choose your own password, and publish the port on your computer's loopback address only:

```bash
docker run -d --name inai-pg \
  -e POSTGRES_PASSWORD=<choose-a-password> \
  -v inai-pg-data:/var/lib/postgresql/data \
  -p 127.0.0.1:5432:5432 \
  postgres:16
```

Wait until it accepts connections:

```bash
docker exec inai-pg pg_isready -U postgres
```

[Not yet verified as written. The demo used PostgreSQL 16 in Docker with no published port.] On Windows PowerShell, put the command on one line or replace `\` with a backtick (`` ` ``).

## 5. Download the pinned Sherpa model

Inai uses `sherpa-onnx-streaming-zipformer-en-2023-06-26` at Hugging Face revision `672fbf1b30579d6585301139bb363f42a0ad4a24`. The file names, sizes and checksums below are the ones pinned in `backend/src/inai_backend/asr/sherpa.py` [Verified]. **The backend refuses to start if any file does not match**, so a bad download cannot be used by mistake.

| File | Size (bytes) | Checksum |
|---|---|---|
| `encoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx` | 71,083,163 | SHA-256 `563fde436d16cf7607cf408cd6b30909819d03162652ef389c2450ced3f45ac1` |
| `decoder-epoch-99-avg-1-chunk-16-left-128.onnx` | 2,092,621 | SHA-256 `7bf787f90b194b307e5a4ad6a34fadb4e748304c35f78a8d66358a05b13ee6ef` |
| `joiner-epoch-99-avg-1-chunk-16-left-128.int8.onnx` | 259,335 | SHA-256 `d944208d660d67c8d72cd2acaeac971fa5ceb8c80e76c1968148846fedd6e297` |
| `tokens.txt` | 5,048 | Git blob SHA-1 `b4d1bf82e68de1354f2a3f5fd51094d61d65c77c` |

Download, from the repository root [Not yet verified: the URL form is Hugging Face's standard file-download path]:

**macOS or Linux**
```bash
REV=672fbf1b30579d6585301139bb363f42a0ad4a24
BASE=https://huggingface.co/csukuangfj/sherpa-onnx-streaming-zipformer-en-2023-06-26/resolve/$REV
mkdir -p models/zipformer && cd models/zipformer
for f in encoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx \
         decoder-epoch-99-avg-1-chunk-16-left-128.onnx \
         joiner-epoch-99-avg-1-chunk-16-left-128.int8.onnx \
         tokens.txt; do
  curl -fL -o "$f" "$BASE/$f"
done
sha256sum *.onnx        # macOS: shasum -a 256 *.onnx
git hash-object tokens.txt
cd ../..
```

**Windows PowerShell**
```powershell
$rev  = '672fbf1b30579d6585301139bb363f42a0ad4a24'
$base = "https://huggingface.co/csukuangfj/sherpa-onnx-streaming-zipformer-en-2023-06-26/resolve/$rev"
New-Item -ItemType Directory -Force models\zipformer | Out-Null
Push-Location models\zipformer
foreach ($f in 'encoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx',
               'decoder-epoch-99-avg-1-chunk-16-left-128.onnx',
               'joiner-epoch-99-avg-1-chunk-16-left-128.int8.onnx',
               'tokens.txt') {
  curl.exe -fL -o $f "$base/$f"
}
Get-FileHash *.onnx -Algorithm SHA256
git hash-object tokens.txt
Pop-Location
```

Compare the printed values with the table. The `models/` folder is outside the tracked source. Do not commit it.

## 6. Configure and start the Sherpa backend

The demo backend is the repository's **test server**, `backend/tests/e2e/fake_stream_server.py`. With `--provider sherpa` it runs the real FastAPI app with real Zipformer recognition. It is a test setup:
- it accepts development test tokens only;
- it listens on `127.0.0.1` only;
- **never expose it to a network**, and never use `--host 0.0.0.0` outside a container that is published on loopback.

Install the backend's locked dependencies, including the optional Sherpa extra [Not yet verified on a fresh machine; the demo container used the same lockfile]:

```bash
cd backend
uv sync --locked --extra sherpa
```

Start it (use the password you chose in step 4):

**macOS or Linux**
```bash
export INAI_TEST_DATABASE_URL='postgresql+psycopg://postgres:<choose-a-password>@127.0.0.1:5432/postgres'
export INAI_SHERPA_MODEL_DIR=../models/zipformer
uv run python -m tests.e2e.fake_stream_server --provider sherpa --port 8000 --grace 30
```

**Windows PowerShell**
```powershell
$env:INAI_TEST_DATABASE_URL = 'postgresql+psycopg://postgres:<choose-a-password>@127.0.0.1:5432/postgres'
$env:INAI_SHERPA_MODEL_DIR  = '..\models\zipformer'
uv run python -m tests.e2e.fake_stream_server --provider sherpa --port 8000 --grace 30
```

When it is ready it prints two lines [Verified on the demo setup]:

```
SCHEMA e2e_<32 hex characters>
READY 8000
```

**Write down the `SCHEMA` name.** You need it to keep your data (section 11). Leave this terminal open while you test.

Check it from another terminal. It should print `200`:

```bash
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/openapi.json
```

On Windows PowerShell use `curl.exe` and `-o NUL` instead of `-o /dev/null`.

Option meanings:
- `--grace` is the reconnect grace window in seconds. 30 is a reasonable test value. The demo used its own setting.
- `--port 8000` matches the port the app calls on the phone.

## 7. Install the APK

Download `inai-1.0-demo-arm64-debug.apk` from the Inai pre-release [v1.0.0-demo](https://github.com/Kaustubh-77/Inai/releases/tag/v1.0.0-demo).

| Property | Value |
|---|---|
| File | `inai-1.0-demo-arm64-debug.apk` |
| Package | `com.inai` |
| Version | 1.0 (version code 1) |
| Architecture | arm64-v8a only (64-bit ARM phones) |
| Minimum Android | 7.0 (API 24). Tested on Android 13. |
| Size | 74,726,453 bytes (about 71.3 MB) |
| SHA-256 | `BACB323EFC396FE2E6F30D581A196B431DE286753A029D884F44D510E35D3EB8` |

**What kind of build this is:**
- It is a **debug build**, signed with the standard Android debug key.
- The app's JavaScript is embedded in development mode, so Metro is not needed. Development warnings may appear on screen.
- It calls `localhost:8000` on the phone, which `adb reverse` forwards to your backend (step 8).
- The published APK was built from this repository's source at tag `v1.0.0-demo` **plus two local development overrides in `app/src/config.ts` that are not committed**:
  - `DEV_TARGET = 'device'`, so it uses `localhost` through `adb reverse`;
  - `devTestBackendAuth: true`, the development test sign-in, which works only with the test server.

  Neither setting is a secret. The committed defaults at the tag are `DEV_TARGET = 'emulator'` and `devTestBackendAuth: false`. **Building directly from the tag, without these two overrides, does not reproduce the published demo's configuration:** that build will not sign in to the test server. This project does not claim an exact, reproducible source-to-binary build. The two overrides are described in [`local-demo-build-overrides.md`](local-demo-build-overrides.md).

Check the file, then install it with the phone connected:

```bash
sha256sum inai-1.0-demo-arm64-debug.apk      # Windows: Get-FileHash inai-1.0-demo-arm64-debug.apk
adb devices                                   # the phone must show as "device"
adb install -r inai-1.0-demo-arm64-debug.apk
```

The first time, accept the "Allow USB debugging?" prompt on the phone. Android or Play Protect may warn that the app comes from an unknown source. The app installs as "Inai". If another app with the package name `com.inai` is already installed with a different signature, uninstall it first.

[Reported by the developer, one Android 13 phone: installation and start-up without Metro. This is not recorded in `docs/testing/`. The recorded informal phone observations are listed in the table at the end of this guide. The formal device test plan has not been run.]

**Optional: build the APK yourself.** You need Node.js, a JDK 17 and the Android SDK (`docs/setup/toolchain-and-local-setup.md`). Change only the two settings above in your local copy of `app/src/config.ts`, then from `app/`:

```bash
npm ci
mkdir -p android/app/src/debug/assets      # Windows: New-Item -ItemType Directory -Force android\app\src\debug\assets
npx react-native bundle --platform android --dev true --minify false --entry-file index.js \
  --bundle-output android/app/src/debug/assets/index.android.bundle --assets-dest android/app/src/debug/res
cd android && ./gradlew :app:assembleDebug -PreactNativeArchitectures=arm64-v8a    # Windows: gradlew.bat
```

The APK is written to `app/android/app/build/outputs/apk/debug/app-debug.apk`. A self-built APK is signed with your own debug key, so its checksum will differ. [Build commands verified on the maintainers' machine. Not yet verified on a fresh machine.]

## 8. Connect the phone with `adb reverse`

The app always calls port 8000 on the phone. Forward that to your backend:

```bash
adb reverse tcp:8000 tcp:8000
adb reverse --list        # expect: tcp:8000 tcp:8000
```

`adb reverse` works only over USB and only while the cable is connected. If you unplug the phone, run it again.

## 9. Test the app

1. **Start-up:** open Inai. Read the onboarding, then accept the notices on *Before you start* (**I understand**). The development test sign-in happens automatically, and the home screen shows **Start conversation**, **Start my day**, **History** and **Settings**.
2. **Language:** the recording language should read **"English (open-source test model)"**. This confirms the app is connected to your Sherpa backend.
3. **Live recognition:** tap **Start conversation**, allow microphone access (and notifications, if asked), and speak a few short sentences, for example "Hello." pause "Today." pause "How are you today?".
   - Text marked **Live** is provisional.
   - Confirmed text then appears with its time.
   - The recording state is always visible, and a recording notification is shown.
4. **Pause and resume:** tap **Pause** (state *Paused*), wait, then tap **Resume** and speak again.
5. **Stop:** tap **Stop**, then **View saved transcript**.
6. **History:** go back to **History**. Conversations are grouped by day, with their message counts.
7. **Editing:** open a conversation and choose **Edit text** on a message. Change it and **Save**.
   - The message shows **Edited** and its original text.
   - **Revert to original** restores it. The original text is never overwritten.
8. **Bookmarks:** choose **Bookmark** on a message, and **Remove bookmark** to undo it.
9. **Search:** in History, use **Search transcripts** and search for a word you spoke.
10. **Settings:** change **Caption size** and switch on **High contrast**. Captions and screens update.
11. **Offline reading (optional):** disconnect the app from the backend **without stopping the server**, by running `adb reverse --remove tcp:8000`. Then open History.
    - The app says it is offline and shows the transcripts saved on the phone.
    - Edit a message. It shows **Saved on this device, not yet synced**.
    - Run `adb reverse tcp:8000 tcp:8000` again and tap **Refresh**. The edit syncs.
    - Don't stop the server for this test. Stopping it without `--reuse-schema` deletes the session's data (section 11).

Known limitations:
- The model is experimental and English only.
- It was trained on read US English and is not validated for Indian English.
- It misrecognises the name "Inai" and sometimes everyday words.

## 10. Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| `INAI_TEST_DATABASE_URL is required` | Set the variable in the same terminal before starting the server (step 6). |
| No `READY` line; database connection error | PostgreSQL isn't running or the password or port is wrong. Check `docker ps` and `docker exec inai-pg pg_isready -U postgres`, and that `INAI_TEST_DATABASE_URL` uses your password and `127.0.0.1:5432`. |
| Error mentioning the model directory or a checksum | `INAI_SHERPA_MODEL_DIR` doesn't point at the folder with all four files, or a file is incomplete. Download it again and compare the checksums (step 5). |
| `uv sync` fails or picks another Python | Run `uv python install 3.11`. The backend needs Python 3.11 exactly. |
| `Address already in use` on port 8000 or 5432 | Another program uses the port. Stop it, or change the port consistently in **both** the server command and `adb reverse tcp:8000 tcp:<port>`. |
| `adb devices` shows `unauthorized` | Unlock the phone and accept the USB debugging prompt. Try another cable or USB port if nothing appears. |
| App shows "You are offline" or a connection error | Run `adb reverse --list` (re-run step 8 after any unplug), confirm the backend printed `READY 8000`, then tap **Refresh** or reopen the app. |
| Language list is empty, or shows plain "English" | The phone isn't reaching the Sherpa backend. Check step 8, and that the server was started with `--provider sherpa`. |
| "A recording is active on another device or session." | Only one recording per account is allowed. Stop the active recording, or use **End that recording**. |
| Recording starts but no captions appear | Speak clearly near the phone and wait for a pause. Check the server terminal for errors, and that microphone permission was granted. |
| App opens to a red or yellow development message | The APK is a development build. Close the message, or reopen the app. Shaking the phone opens the developer menu, which you can ignore. |
| App install fails with a signature conflict | An Inai app signed with a different key is already installed. Uninstall it first (this deletes its local data). |

## 11. Keep your database and transcripts between restarts

- **Without `--reuse-schema`, the server deletes its schema when it stops,** and with it every transcript recorded in that session.
- To keep your data, restart the server with the schema name it printed the first time:

```bash
uv run python -m tests.e2e.fake_stream_server --provider sherpa --port 8000 --grace 30 \
  --reuse-schema e2e_<the 32 hex characters you wrote down>
```

- A reused schema is checked but never migrated and never dropped.
- Stop and start the database with `docker stop inai-pg` and `docker start inai-pg`. Removing the container or the `inai-pg-data` volume deletes the data.
- The app also keeps an encrypted copy of synced transcripts on the phone. Uninstalling the app, or clearing its data, deletes that copy.

When you have finished, stop the server (Ctrl+C) and the database. Delete your test data with `docker rm -f inai-pg` and `docker volume rm inai-pg-data` if you no longer need it.

## What has and has not been verified

| Item | Status |
|---|---|
| APK identity, size, architecture, embedded JavaScript and SHA-256 | **Verified** by inspecting the APK file |
| The APK installs over USB and starts without Metro | **Reported** by the developer on one Android 13 phone. Not recorded in `docs/testing/`. |
| Section 9 steps 1 to 5 (start-up, consent, live recognition, pause and resume, stop) and History (step 6) | **Physical-device testing reported** (informal runs, one Android 13 phone, local Sherpa backend and PostgreSQL), recorded in `docs/testing/android-device-test-plan.md` for the debug build with Metro-served JavaScript. Not recorded for the published embedded-JavaScript APK. |
| Editing (section 9 step 7) | Editing: **physical-device testing reported** (same record). Revert: **automated-test verified only**. |
| Bookmarks, search, caption size, high contrast and offline reading and editing (steps 8 to 11) | **Automated-test verified only** (Jest and CI). No physical-device observation is recorded. Please report any problem. |
| Full-Day mode, capture gaps and interruptions, TalkBack, 200% font scaling, Tamil, Telugu, Kannada and Malayalam rendering, and testing with deaf or hard-of-hearing users | **Not verified on a device.** Full-Day and gaps are automated-test verified only. |
| Formal physical-device test plan | **Not run.** No case has been passed. |
| Model checksums and file sizes | **Verified** against the values pinned in the source |
| Running the backend with `uv` directly on a judge's computer (steps 6 and 11) | **Not yet verified** on a fresh machine |
| The PostgreSQL command (step 4) and model download commands (step 5) as written | **Not yet verified** |
| Arm64 computers, and phones other than the tested Android 13 phone | **Not yet verified** |
