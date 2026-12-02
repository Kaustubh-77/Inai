# Inai demo runbook (2026-12-04)

This runbook covers the local demo on the development machine: a physical Android phone, Docker Desktop, the Sherpa (Zipformer) English test model, the fake provider and Metro. **It contains no credentials.** The containers are already configured, so `docker start` needs no secrets.

## Rules
- Use `docker start` and `docker stop` only. **Never** use `docker run`, `docker rm`, `docker volume rm`, any `prune`, or `compose down -v` for these containers.
- Use only the demo database container described below. Never start PostgreSQL on any other data volume, and never touch local backups.
- Do not change `app/src/config.ts`. Its local demo settings must stay uncommitted.
- Do not print container configuration or environment values (`docker inspect` without `-f`, or `.Config.Env`). Use only the health-check commands below.
- Zipformer is the demo model. Nemotron is not part of the demo.

## Components
| Component | Name | Where |
|---|---|---|
| PostgreSQL 16 (demo test data) | `inai-demo-pg` | Internal Docker network only; no host port |
| Test backend, fake provider | `inai-demo-backend` | `127.0.0.1:8000` |
| Test backend, local Sherpa / Zipformer English model | `inai-sherpa-backend` | `127.0.0.1:8001` |
| Metro (React Native development server) | started by hand | `127.0.0.1:8081` |
| Phone | Android 13, debug build `com.inai`, USB debugging | `adb reverse`: 8000 → 8001 (Sherpa), 8001 → 8001, 8081 → 8081 |

All three containers have restart policy `no`. After a reboot, or after Docker Desktop restarts, start them again in the order below.

## Startup (PowerShell)
```powershell
# Set these to the docker.exe of Docker Desktop and the adb.exe of the Android SDK platform-tools.
$docker = '<path to docker.exe>'
$adb    = '<path to adb.exe>'

# 1. Docker Desktop must be running.
& $docker --context desktop-linux version --format 'engine {{.Server.Version}}'

# 2. PostgreSQL first; wait until healthy.
& $docker --context desktop-linux start inai-demo-pg
do { Start-Sleep 3; $h = & $docker --context desktop-linux inspect -f '{{.State.Health.Status}}' inai-demo-pg; "pg: $h" } until ($h -eq 'healthy')

# 3. Backends after PostgreSQL. Each prints READY when it has connected to the database.
& $docker --context desktop-linux start inai-demo-backend
& $docker --context desktop-linux start inai-sherpa-backend
Start-Sleep 15
& $docker --context desktop-linux logs --since 2m inai-demo-backend     # expect: READY 8000
& $docker --context desktop-linux logs --since 2m inai-sherpa-backend   # expect: READY 8001 (model load takes ~5 s)
curl.exe -s -o NUL -w "8000 -> %{http_code}`n" http://127.0.0.1:8000/openapi.json   # expect 200
curl.exe -s -o NUL -w "8001 -> %{http_code}`n" http://127.0.0.1:8001/openapi.json   # expect 200

# 4. Phone: connect over USB, accept the debugging prompt if shown, then map the ports.
& $adb devices                                  # the phone must show as 'device'
& $adb reverse tcp:8000 tcp:8001                 # app -> Sherpa test model (use tcp:8000 tcp:8000 for the fake provider)
& $adb reverse tcp:8001 tcp:8001
& $adb reverse tcp:8081 tcp:8081
& $adb reverse --list
```

5. **Metro**, in a separate PowerShell window from the repository's `app` folder, left running:
   ```powershell
   cd app
   npm start -- --host 127.0.0.1
   ```
   Check it with `curl.exe -s http://127.0.0.1:8081/status`, which should return `packager-status:running`.
6. **App:** open Inai on the phone and pull to refresh History, or reopen the app. The recording language shows "English (open-source test model)" when the phone is routed to Sherpa.

## Health check (read-only; never prints environment values)
```powershell
& $docker --context desktop-linux ps --filter name=inai- --format '{{.Names}} | {{.Status}} | {{.Ports}}'
& $docker --context desktop-linux inspect -f '{{.Name}} restarts={{.RestartCount}} status={{.State.Status}}' inai-demo-pg inai-demo-backend inai-sherpa-backend
& $docker --context desktop-linux inspect -f '{{json .Args}}' inai-sherpa-backend    # must include "--provider","sherpa"
& $adb reverse --list
curl.exe -s http://127.0.0.1:8081/status
```

## Switching provider during the demo
- **Sherpa test model:** `& $adb reverse tcp:8000 tcp:8001`
- **Fake provider:** `& $adb reverse tcp:8000 tcp:8000`

Stop any recording before switching. Both backends share one database, so History is the same either way.

## Shutdown (optional)
```powershell
& $docker --context desktop-linux stop inai-sherpa-backend inai-demo-backend
& $docker --context desktop-linux stop inai-demo-pg
```
The containers and data are kept. Stop Metro with Ctrl+C in its window.

## Troubleshooting
| Symptom | Action |
|---|---|
| App shows a connection error | Check `adb reverse --list`. If the phone was unplugged, the mappings are lost: apply step 4 again. Then pull to refresh |
| Recording refused: another recording is already active | Stop the recording on the phone. Only one stream per user is allowed |
| A backend shows no `READY` | Check `docker logs --tail 30 <name>` for errors (it logs warnings only). Check that `inai-demo-pg` is healthy |
| Port 8000, 8001 or 8081 already in use | Close the other process. Do not change ports, because the app and the mappings expect these |
| Captions are wrong | Expected limitations of the test model: see below. Do not change models during the demo |

## Demo narration (about 2 minutes)
1. **The problem:** "Inai is an accessibility-first live-caption app for deaf and hard-of-hearing people. Every conversation deserves to be understood."
2. **Recording you control:** "Recording starts only when I tap Start. The state is always visible, and Pause and Stop are large and easy to reach. Interruptions are shown visually and with vibration, never only with sound."
3. **Live captions:** speak "Hello. Today." "Text marked 'Live' is provisional. Confirmed text then appears with its time. This is an experimental open-source English model running on this laptop. No audio leaves the machine, and audio is never stored."
4. **Honesty about gaps and errors:** "If capture is interrupted, the transcript shows a gap. Nothing is invented. Mistakes can be corrected, and the original text is always kept."
5. **History and editing:** open History, edit a message, revert it. "Conversations are grouped by day, stored encrypted on the phone, and readable and editable offline."
6. **Close:** read the limitations statement.

## Limitations statement (say it or show it)
> This is a development prototype, not a production app. Speech recognition today is an experimental, English-only open-source model running locally on the test server. It is not validated for Indian English, and it misrecognises our product name "Inai" and sometimes everyday words. Tamil, Telugu, Kannada, Malayalam and Hindi are our goal, but none is supported yet: no language is verified with a production speech provider. Sign-in uses a development-only test mode. The MVP is Android only, and iOS is deferred. Split, merge and export have server support but no app screens yet. Nothing is deployed, and formal device testing and testing with deaf and hard-of-hearing users are still to come.

## Rehearsal checklist
- [ ] Laptop on mains power; Docker Desktop running; other memory-heavy apps closed.
- [ ] Startup steps 1–6 complete. Health check shows all three containers running with 0 restarts, `READY` on both backends, HTTP 200 on 8000 and 8001, three `adb reverse` mappings, and Metro running.
- [ ] Phone charged, USB connected, screen timeout extended, Do Not Disturb set so notifications don't interrupt but vibration still works.
- [ ] The app opens and History loads after refresh. The language shows "English (open-source test model)".
- [ ] Record "Hello.", pause 2 s, "Today.", pause 2 s, "Hello Inai, how are you today?", then Stop. Check that captions appear, finals are saved, and "View saved transcript" opens.
- [ ] Pause and resume once. Edit one message and revert it.
- [ ] Switch to the fake provider (`adb reverse tcp:8000 tcp:8000`), check one recording, then switch back to Sherpa.
- [ ] Practise the narration and the limitations statement out loud, timed.
- [ ] Quiet room; only consenting participants speak during the demo.
- [ ] Afterwards: every recording stopped (no active stream), and nothing committed or changed.
- [ ] Note the rehearsal date and result in `docs/progress.md`.
