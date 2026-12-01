# Inai MVP — Design

Items marked **[Approved Ax]** are amendment decisions approved by the owner on 2026-11-25 (A1–A14). Items marked **[Unverified]** depend on the validation gate (T0.2). Numeric values marked "config" are placeholders to be set by measurement, not commitments.

## 1. Architecture
React Native + TypeScript shared app (UI, presentation, local store, sync). Kotlin (Android) and Swift (iOS) native audio engines own capture, VAD, chunking, replay buffer and the WebSocket transport. FastAPI backend with Firebase ID token verification, a provider-neutral ASR adapter, and PostgreSQL persistence. SQLite on device for offline use. No ASR provider is selected; Sarvam AI is the first candidate to evaluate.

```
Mic → Native engine [capture → VAD → chunker → replay buffer → WS client]
                                   │ state/transcript events only
                                   ▼
                          React Native (UI, SQLite, sync) ──REST──► FastAPI ──► PostgreSQL
Native WS client ───────────── TLS WebSocket ─────────────────────► FastAPI ──► ASR adapter ──► provider
```

## 2. Mobile components
- Home: Start My Day, Start Conversation, today's sessions.
- Sign-in and consent screens.
- Recording: large captions, language, elapsed time, recording state, pause/resume/stop, connectivity and gap indicators.
- Day history: group by stored local date/timezone (days and standalone conversations).
- Conversation detail: timestamped chat-like transcript with gap markers, edit/revert, bookmark, conflict resolution.
- Settings: verified languages, caption size, contrast, segmentation preferences, UI locale, account deletion.
- RecordingController: UI projection of native engine state plus UI-only states.
- NativeEngineBridge: typed interface to the platform engine (no audio).
- LocalStore and SyncEngine: SQLite access, pending queue, pull/push.
- API client: authenticated REST with idempotency keys.

## 3. Native engine
### Common responsibilities
Capture, VAD, chunking, bounded in-memory replay buffer, WebSocket transport with reconnect, capture-gap detection, authoritative capture and stream state. Audio is never written to disk and never sent to JS. The engine keeps running if JS is suspended; JS re-attaches with `getEngineStatus()`.

### Android
Kotlin engine and user-initiated foreground service with the microphone type, `RECORD_AUDIO`, `FOREGROUND_SERVICE_MICROPHONE` and `POST_NOTIFICATIONS` as required by the target SDK. The microphone is a while-in-use permission, so capture can only start from a visible user-initiated state; it cannot be (re)started from the background after an interruption. Handle permission revocation, microphone privacy toggle, persistent notification, audio focus, route changes, process/lifecycle recovery, OEM battery limits and service failure. Android 15/16 specifics and Play declarations are **[Unverified]**.

### iOS
Swift engine using AVAudioSession and AVAudioEngine or justified equivalent. Handle permission, session activation, interruptions, route changes, reactivation and permitted background behaviour. Background mode, App Review justification and suspension behaviour are **[Unverified]**. Do not imply unrestricted background recording.

### Shared interface
- `requestPermission()`, `getPermissionState()`, `getPlatformCapabilities()`
- `configureEngine(config)` (endpoints, VAD config, replay window; no secrets), `getEngineStatus()`
- `startCapture({mode, daySessionId?, conversationId?, language, clientStreamId})`, `pauseCapture()`, `resumeCapture()`, `stopCapture()`, `requestNewConversation()`
- `updateAuthToken(token)` fallback path
- `subscribeToStateChanges()` and `subscribeToStreamEvents()`

Capabilities include whether automatic resume after interruption is possible. `language` is an app code; the server resolves the provider locale.

### Token access from native **[Approved A1; Unverified]**
Preferred: the native engine obtains ID tokens from the platform Firebase SDK session shared with the JS Firebase package, so background refresh does not need JS. Verification task: T0.2. Fallback: JS calls `updateAuthToken` while foregrounded; a stream that outlives its token ends with an `auth_expired` gap and the user is alerted.

## 4. State machine
Native engine is authoritative for capture and stream state. The JS RecordingController mirrors it and adds UI-only states.

Capture states: `idle`, `ready`, `recording_specific`, `recording_day`, `paused`, `stopping`, `stopped`, `interrupted`, `error`. UI-only states: `requesting_permission`, `saved`.

Stream status is orthogonal: `connecting`, `authenticated`, `streaming`, `reconnecting`, `offline`, `expired`, `closed`.

Rules:
- `paused` is user-initiated only. An OS interruption must never be represented as a user pause; it yields `interrupted` and opens a capture gap.
- `interrupted` carries cause and `canResumeAutomatically`. When false, the user must act (for example on Android background restrictions).
- Network loss does not change the capture state; stream status goes to `reconnecting`/`offline`, and a gap opens once the replay window is exceeded.
- Preserve the last confirmed transcript sequence.
- Valid transitions are unit-tested in both native and JS layers (T3.3, T4.x).

## 5. Language catalog and provider locale mapping **[Approved A9]**
A versioned server-side configuration (schema-validated, changed through reviewed commits) lists languages:

| Field | Meaning |
|---|---|
| `app_code` | `ta`, `te`, `kn`, `ml`, `hi`, `en` |
| `display_name_native` / `display_name_en` | Selector labels |
| `provider_id` | Adapter identifier |
| `provider_locale` | Provider-specific locale, empty until verified |
| `status` | `unverified`, `verified_streaming`, `verified_limited`, `unsupported` |
| `evidence_ref` | Link or ID into `docs/architecture/platform-provider-validation.md` |
| `verified_at`, `region` | When and where verified |
| `limitations` | Known caveats shown to users when `verified_limited` |

- `GET /v1/languages` returns only `verified_streaming` and `verified_limited` entries for the active provider and region.
- A language is never hard-coded in the apps. `user_settings.preferred_language` is nullable and unset by default. If the stored preference becomes unverified, the user is asked to choose again.
- Messages store the app code in `original_language` and the provider-returned locale in `provider_locale`.
- Mapping `en` to a specific provider English locale is decided only from verified evidence.

## 6. Local store (SQLite)
Purpose: offline reading, search and editing of previously synchronised data, plus pending operations. Server remains the source of truth.

Tables (local names mirror server entities):
- `day_sessions`, `conversations`, `transcript_messages` (with `original_text`, `edited_text`, `search_text`, `sync_status`), `transcript_bookmarks`, `capture_gaps`: mirrors of server rows including `sync_rev`.
- `pending_ops`: `op_id` (UUID, also the `Idempotency-Key`), `entity_type`, `entity_id`, `op_type`, `payload`, `expected_value`, `created_at`, `attempts`, `status` (`queued`, `in_flight`, `failed`, `conflict`).
- `conflicts`: `entity_type`, `entity_id`, `field`, `local_value`, `server_value`, `detected_at`.
- `sync_state`: `cursor`, `last_full_sync_at`, `schema_version`.
- `meta`: store version, user subject.

Rules:
- Versioned forward-only migrations with automated tests. A store that fails to open or migrate is rebuilt from the server after warning about unsynchronised edits.
- Encrypted at rest with a key in Keychain/Keystore **[Approved A2]**; excluded from backups; wiped on sign-out and account deletion **[Approved A12]**.
- Never stores audio, partial captions or tokens.
- Library selection (encryption, FTS tokenizer, React Native New Architecture support) is **[Unverified]** and decided in T3.4.
- Local search uses the same normalised `search_text` as the server. Whether SQLite FTS5 tokenizers handle Indic combining marks correctly is **[Unverified]**; a trigram tokenizer or `LIKE` over `search_text` are candidates, selected by the search spike.

## 7. Synchronisation and conflict handling
### Revisions
Each user has a monotonically increasing `sync_counter`. Every write to a synced row increments it within the same transaction (the user row is locked for the update) and stores the value in the row's `sync_rev`. Because the counter is assigned under a per-user lock, commit order equals revision order and a pull cursor cannot skip a later-committed lower revision. Per-user write contention is acceptable at this scale.

### Pull
`GET /v1/sync/changes?cursor=N&limit=` returns changed rows (days, conversations, messages, bookmarks, gaps), tombstones, `next_cursor` and `has_more`. Cursor `0` is a full download. Tombstones are retained for a configured window (config); an older cursor returns `cursor_expired` and the client performs a full resync.

### Deletes and merges
Deleting removes row content immediately (privacy) and writes a content-free row in `sync_tombstones(entity_type, entity_id, sync_rev, merged_into_id)`. A merged conversation produces a tombstone with `merged_into_id`.

### Push
Queued operations are sent in order per entity with `Idempotency-Key = op_id`. The server records `processed_operations(user_id, op_id)` for a retention window (config) and returns the original result for repeats.

### Offline-capable operations **[Approved A3]**
| Operation | Endpoint | Concurrency rule |
|---|---|---|
| Edit message text | `PATCH /v1/transcript-messages/{id}` with `edited_text`, `expected_edited_text` | Compare-and-set |
| Revert edit | same, with `edited_text: null` | Compare-and-set |
| Rename conversation | `PATCH /v1/conversations/{id}` with `title`, `expected_title` | Compare-and-set |
| Add/remove bookmark | `PUT/DELETE .../bookmark` | Idempotent set semantics; note is last-write-wins by server order |

Split, merge, delete and export are online-only.

### Conflict policy **[Approved A4]**
- CAS success: apply, increment `sync_rev`, return the new row.
- CAS mismatch: respond `409` with the current server value. The client:
  - drops the pending operation as already applied if the server value equals the intended value;
  - otherwise stores a `conflicts` row and shows both versions. The user chooses keep mine, keep server, or edit manually. The choice becomes a new operation against the current server value.
- Repeated edits of the same field while offline are coalesced, keeping the first `expected` value.
- Target deleted (`404`/tombstone) or merged: the operation is marked `failed` with a visible reason. For merged conversations the client follows `merged_into_id` for messages, which keep their IDs.
- `401`: pause the queue until re-authentication; never discard operations.
- Permanent validation errors (`4xx` other than 401/404/409): mark `failed` and surface.
- Network errors: exponential backoff.
- Unsynchronised operations are listed to the user before sign-out.

## 8. Audio pipeline, streaming and rotation
Native capture → bounded PCM frames → VAD → chunker → (replay buffer) → authenticated WebSocket → backend ASR adapter → partial/final events → final persistence. Audio is discarded after processing. Do not hard-code the audio format until provider requirements are verified.

### VAD and transmission **[Approved A7]**
- Specific Conversation: stream continuously.
- Full-Day: transmit speech plus pre-roll and post-roll (config). VAD algorithm and thresholds are chosen in T4.1 and evaluated with target users because a false negative drops speech.
- Chunks carry VAD flags so the server can reason about speech activity.

### Replay and acknowledgement **[Approved A8]**
- `audio.ack` is cumulative and means "accepted into the server pipeline", not "recognised".
- Native keeps unacknowledged chunks in a bounded memory-only replay buffer (size by measurement, config). After reconnect the server returns `last_accepted_sequence`, and native replays only chunks after it that are still buffered.
- Chunks that fell out of the window are lost and recorded as a capture gap.
- If a provider session fails while acknowledged audio has no final result, the server records a server-detected gap for that span.

### Provider sessions and rotation
Provider sessions are owned by the server and decoupled from the device socket.
- The adapter exposes capabilities: `max_session_duration_s`, `idle_timeout_s`, `supports_segment_offsets`, `supports_partials`, `audio_formats`. Values are **[Unverified]** and null until validated; none are assumed.
- A provider session opens on the first speech chunk and closes after an idle period (config) or at a planned rotation.
- Planned rotation: when a session approaches its verified limit (minus a safety margin, config) the server waits for a silence boundary within a deadline (config) and opens a new session there. If the deadline is reached, it performs a forced rotation with a short overlap (config).
- Overlap handling: the old session's finals are accepted up to the cutover capture offset, the new session's finals starting before it are dropped, and duplicate text across the cutover is detected by offset and normalised text comparison. If correctness cannot be established, emit `stream.warning` and record a minimal gap rather than guessing.
- Each rotation is logged as a `session_events` row with safe metadata.
- Throttling and provider errors trigger backoff with degraded-state warnings.

### Resume, pause and expiry **[Approved A11 clarification]**
Checkpoint statuses: `active`, `paused`, `reconnect_pending`, `expired`, `ended`. The first three hold the user's active-stream slot; `expired` and `ended` release it.

**Resume and ownership**
- Every reconnect opens a new socket and must send `stream.auth` first (Firebase ID token). `stream.start` with `resume = true` and the existing `client_stream_id` is accepted only if the checkpoint belongs to the authenticated user. Lookups are always by `(authenticated user_id, client_stream_id)`.
- A resume for an unknown or not-owned `client_stream_id` is rejected with `stream_not_found`. The response is identical in both cases so existence is not disclosed. The failed attempt is logged as a safe metadata counter only.
- `client_stream_id` is an identifier, never a credential. Knowing it grants nothing without a valid token for the owning user.
- A valid resume continues the checkpoint: the server returns `last_accepted_sequence`, ignores chunks at or below it (idempotent duplicate handling) and continues numbering above it. Duplicate or non-contiguous sequence numbers are rejected and never renumbered.
- If the old socket is still half-open, the server closes it with `transport_replaced`. This is a transport change for the same stream, not a second stream.
- The existing provider session is reused if it is still alive. A new provider session is created only if the previous one has already ended (idle close, rotation or provider failure), and never two concurrent sessions for one stream. Text spanning a provider session boundary can be split across two messages. This is expected and documented.
- Duplicate transcript messages are prevented by the user-scoped unique key `(user_id, source_stream_id, source_event_key)` (§10). Audio older than the replay window (A8) stays a capture gap even when the resume succeeds.

**Intentional pause**
- An explicit user pause (`stream.pause`, or a day-session pause) sets the checkpoint to `paused`. No unexpected-disconnection timer runs for a `paused` stream, whether or not its socket stays open.
- A paused stream remains resumable: a reconnect with `resume = true` and `stream.resume`, authenticated as above, continues it.
- A paused stream holds the active-stream slot **indefinitely** unless explicitly ended. No pause timeout is defined.
- The user can explicitly stop a paused stream from the same device: after an authenticated resume connection the client sends `stream.end`, or the day-session `end` endpoint ends the day and its stream. The checkpoint becomes `ended` and the slot is released.
- **Remote end from another session or device** (see Paused-stream recovery below).

**Unexpected disconnection and grace window**
- If a socket drops, or heartbeats are missed (interval config), while the checkpoint is `active`, the server sets `reconnect_pending` and `grace_expires_at = now + reconnect_grace` (config).
- `reconnect_grace` is finite and configurable. Its **initial value is an implementation/configuration decision that requires reconnect testing** (mobile network switches, Wi-Fi to cellular, tunnels, Doze). No numeric default is fixed here.
- The grace window and the replay window (A8) are independent. Resuming inside the grace window with audio beyond the replay window succeeds, and the unreplayed span stays a capture gap.
- A resume inside the window restores `active`, clears `grace_expires_at` and continues the stream.
- A paused stream is never moved to `reconnect_pending`. If the socket drops while the checkpoint is `paused` it stays `paused`.

**Expiry**
- When `grace_expires_at` passes, the server (a background expiry task plus a lazy check whenever a user starts or resumes a stream) atomically:
  1. sets the checkpoint to `expired`, releasing the active-stream slot;
  2. closes and cleans up the stream's provider session;
  3. marks the associated conversation and day session `interrupted`;
  4. creates or updates the server-detected capture gap for the stream through the reconciliation rule below (`server_gap_key = 'expiry:<checkpoint id>'`, reason `network_loss`, start bound = end of the last accepted audio), and writes a `session_events` row `stream_expired` with safe metadata only.
- All previously persisted transcript messages, bookmarks and edits are untouched.
- The user is told. The native engine shows `interrupted` with cause `stream_expired`, with a visual banner, haptics, and a local notification where the OS permits (see FR-11). The interrupted status and gap reach other screens through sync.
- A late `stream.start` with `resume = true` for an expired stream is rejected with `stream_expired` and a user-readable message (English default, localised by code), for example "This recording was interrupted and has ended." It is never resumed.
- After `stream_expired` a new stream is required. The rules for state, identity and restart are in "Session state after expiry" and "Automatic restart" below. Audio buffered for the expired stream is discarded, not replayed.

**Paused-stream recovery (remote end)**
- `GET /v1/streams/active` returns the authenticated user's slot-holding stream, if any: `client_stream_id`, `status`, the conversation/day-session it belongs to, and `paused_at`. A `stream_already_active` rejection returns the same fields to the owner (never to anyone else), so another device can offer the recovery.
- `POST /v1/streams/{client_stream_id}/end` (authenticated, `Idempotency-Key` supported):
  - The checkpoint is resolved only by `(authenticated user_id, client_stream_id)`. An unknown or not-owned id returns `404` with an identical body, so existence is not disclosed. Another user cannot end the stream.
  - Only `paused` is endable. For `active` or `reconnect_pending` the response is `409 stream_not_paused` and nothing changes. A live stream is never terminated remotely and never superseded.
  - Atomically: `paused` to `ended` (compare-and-set), `ended_reason = 'remote_user_end'`, the slot is released, any provider session is closed, the associated conversation and day session move to `completed` with `ended_at` set (the same outcome as the user stopping it), and a `session_events` row `stream_ended_remotely` is written with safe metadata. Persisted transcripts, bookmarks, edits and gaps are untouched.
  - Repeating the call on an already ended stream returns `200` with outcome `already_ended`. An `expired` stream returns `200` with outcome `already_expired`.
- If the original device is connected, it receives `stream.closed` with close code `stream_ended`; if it is offline, its next resume attempt receives `stream_ended`. In both cases the engine goes to `stopped`, discards any buffered audio, and shows that the recording was ended from another device. It never restarts capture.
- **User-visible flow:** the other device shows a confirmation such as "A recording is paused on your account. Ending it keeps everything already transcribed, and it cannot be resumed. End recording?" with explicit End and Cancel actions. After success it shows "Recording ended. Your transcript has been kept." with a link to the conversation, and the user can start a new recording. If the stream is no longer paused it shows "That recording is no longer paused" with its current state. Errors are shown and no state changes.

**Atomic transitions and the resume/expiry race**
- All checkpoint status changes are compare-and-set operations executed by the database, not by in-process locks, so multiple backend instances cannot disagree. Each is a single transaction that takes a row lock on the checkpoint (or an equivalent `UPDATE ... WHERE status = expected RETURNING`) and evaluates its predicate against one time read from the injectable server clock.
  | Transition | Predicate | Result |
  |---|---|---|
  | resume | `status = 'reconnect_pending' AND grace_expires_at > now` | `active`, `grace_expires_at` cleared |
  | expiry | `status = 'reconnect_pending' AND grace_expires_at <= now` | `expired` |
  | resume of a paused stream | `status = 'paused'` | `active` |
  | remote or user end | `status = 'paused'` (or `active` for the owning connection's own `stream.end`) | `ended` |
- Exactly one of resume and expiry can satisfy its predicate. At exactly `grace_expires_at` expiry wins. A transaction that waited on the lock re-evaluates its predicate after acquiring it, so the loser makes no change.
- A resume that wins sets `active` and clears `grace_expires_at`; a later or stale expiry sees `status = 'active'` and does nothing. An expiry that wins sets `expired`; the late resume receives `stream_expired` and the existing "never silently resume" rule applies.
- Side effects run only for the winner. Expiry's database effects (gap row, `stream_expired` event, interrupted statuses) are in the same transaction. Provider-session cleanup runs after commit and is idempotent, keyed on the committed `expired` status. A resume reuses the provider session only after its transaction has committed `active`. A background expiry task never acts on a stale read; it issues the conditional update itself.

**Session state after expiry**
- The expired checkpoint stays `expired` as history. It is never reopened. The interruption is preserved by the `stream_expired` session event, the capture-gap row and the conversation/day-session history.
- When a new stream starts after expiry, the new stream has a new `client_stream_id`, a new checkpoint (`last_accepted_sequence = 0`), a new provider session, a new anchor and clock-skew estimate, and its own sequence numbering. Messages it creates use the new stream id in `source_stream_id`, so de-duplication keys never collide with the expired stream.
- State transitions:
  | Entity | At expiry | New stream starts under the original recording action (automatic restart) | New stream started by explicit user action |
  |---|---|---|---|
  | Day session | `interrupted` | `interrupted` to `active`; the new stream attaches to the same day session | `interrupted` to `active` through an explicit "Resume day" action. "End Day" is also allowed and sets `completed` |
  | Conversation (routing target at expiry) | `interrupted` | `interrupted` to `active`; the new checkpoint routes to the same conversation, so the gap appears inline between the old and new messages | A specific conversation stays `interrupted` and a new explicit recording creates a new conversation. Inside a resumed day, routing follows the normal segmentation rules |
- The capture gap and `stream_expired` event remain. The gap is closed when the new stream's first audio is accepted, with `end_estimated = true`, following "Capture-gap reconciliation" below. A gap reported by the client for the same interval and the server-detected gap become one canonical record under that rule; `client_gap_id` alone is not relied on for this.
- Missing audio is never presented as recovered. The expired stream's buffered audio is discarded, no text is back-filled, and the UI keeps the gap marker. The new stream's timestamps derive from its own anchor.

**Automatic restart**
- A new stream may start automatically after `stream_expired` only while native capture is still running under the user's original explicit recording action (the microphone is still on and visibly indicated).
- It must be visible: the interruption banner, haptics and a local notification where the OS permits (as for any interruption), and a visible "recording continued in a new stream" state, with the gap marker in the transcript. Silent restart is not permitted.
- Never restart capture, and never open a new stream, after the user explicitly stopped it, after the recording was ended from another device, when capture is not running (for example an OS interruption of the microphone), or when the user has not started a recording. These cases need explicit user action.
- The engine records the user's stop intent in memory; a stop or remote end cancels any pending restart.
- A rejected restart (`stream_already_active`, authentication failure, offline) is not retried automatically beyond a bounded backoff (config); the user is then prompted.

### Capture-gap reconciliation **[Approved A8/A11 clarification]**
A gap can be observed by the client (engine) and by the server. Both observations must end up as **one canonical `capture_gaps` row**. `client_gap_id` is an idempotency key for repeated client reports only. It cannot link a server-created gap to a client report, because the client does not know the server's row, so reconciliation uses the correlation and matching rules below.

**Identity and correlation**
- Every gap belongs to its **originating stream**: `source_stream_id` is the `client_stream_id` of the stream during which the gap began. A gap that spans an expiry stays attached to the expired stream even if it ends in the new stream.
- `client_gap_id`: UUID generated by the engine for each gap it observes. It is reused unchanged in every report and update of that gap. Unique per user.
- `server_gap_key`: a deterministic text key built by the server from the trigger, for example `expiry:<checkpoint id>`, `provider_failure:<provider session ordinal>` or `rotation:<rotation ordinal>`. Unique per `(user_id, source_stream_id)`. Server retries and concurrent server paths therefore produce one row.
- All times are compared on the **stream's server-corrected UTC timeline** (anchor plus capture offset, corrected by the stored `clock_skew_ms`), never on raw client wall-clock time.

**Boundary inputs (stored separately so the result is order-independent)**
| Column | Meaning |
|---|---|
| `client_start`, `client_end` | Boundaries measured by the engine on its capture clock. `client_end` is null while the client reports the gap as open |
| `server_start_bound` | End of the last audio the server accepted before the gap. The true gap cannot start before it |
| `server_end_bound` | Start of the first audio the server accepted after the gap. The true gap cannot end after it. Set by gap closure (below) |

**Canonical boundaries (a pure function of the stored inputs)**
- Start: if only the server bound exists, `started_at = server_start_bound` and `start_estimated = true`. If only the client value exists, `started_at = client_start` and `start_estimated = false`. If both exist, `started_at = GREATEST(client_start, server_start_bound)` (the client's measurement refines the estimate but is clamped so it never claims coverage the server proved it accepted), and `start_estimated = (client_start < server_start_bound)`.
- End: if both are null the gap is open (`ended_at = null`, `end_estimated = false`). If only `server_end_bound` exists, `ended_at = server_end_bound` and `end_estimated = true`. If only `client_end` exists, `ended_at = client_end` and `end_estimated = false`. If both exist, `ended_at = LEAST(client_end, server_end_bound)` and `end_estimated = (client_end > server_end_bound)`.
- If the computed `ended_at <= started_at` the server falls back to the server bounds, marks both boundaries estimated and records a `reconciliation_conflict` safe metric.
- `end_estimated` therefore keeps its approved meaning: true when the end boundary was inferred by the server (for example closure on the first accepted audio) and not measured by the client.

**Matching strategy (deterministic)**
A report or detection is matched to an existing canonical gap only if **all** of these hold:
1. same `user_id`;
2. same `source_stream_id`;
3. **strict interval overlap** on the corrected UTC timeline, treating a null end as open-ended: `a.start < b.end AND b.start < a.end`. Intervals that only touch (`a.end = b.start`) do not overlap and are never merged;
4. **compatible reasons**: identical reasons, or one side is a server-inferred generic reason (`network_loss` or `unknown` set by expiry inference) and the other side supplies a more specific reason (for example `os_interruption`, `permission_revoked`, `route_change`, `process_terminated`, `auth_expired`). The canonical reason becomes the more specific one. Different server-observed or client-measured causes (for example `provider_error` and `os_interruption`) are not merged even if they overlap.

Procedure: look up by `client_gap_id` (client reports) or `server_gap_key` (server detections) first. If found, update that row's own inputs only. Otherwise find candidates by rules 1–4. Exactly one candidate: attach to it (set `client_gap_id` or `server_gap_key`, fill the matching inputs, `reported_by = both`). No candidate: create a new row. **More than one candidate: do not merge**; create a separate row and record a `reconciliation_ambiguous` safe metric. Unrelated gaps (other user, other stream, no overlap, incompatible reason) are never merged.

**Transactionality and idempotency**
- Reconciliation runs in one transaction that first locks the originating stream's checkpoint row (`SELECT ... FOR UPDATE` on `(user_id, client_stream_id)`, which exists for every stream including expired ones), then reads candidates, then writes, then bumps `sync_rev` (lock order: checkpoint row, then the user's sync counter). Concurrent reports and detections for one stream therefore serialise, and the later one sees the earlier one's row.
- The unique constraints on `(user_id, client_gap_id)` and `(user_id, source_stream_id, server_gap_key)` are a backstop; a violation is handled as "found" and re-reconciled.
- Updating inputs is idempotent: re-applying the same inputs leaves the row and `sync_rev` unchanged. Because the canonical boundaries are a pure function of the stored inputs, the final row is identical whatever the arrival order of the client report, server detection, closure and retries.
- A repeated client report with the same `client_gap_id` updates only that gap's `client_start`/`client_end` (an open gap may later be closed; an already closed `client_end` is not changed by a repeat).

**Gap closure on first accepted audio**
- When the server accepts the first audio of a continuing stream (a successful resume, or a new stream after expiry) it sets `server_end_bound` of the open gap(s) of the originating stream to the corrected UTC start of that audio, through the same transaction. `end_estimated` is then `true` unless a client-measured `client_end` earlier than that bound refines it.
- A new stream after expiry may identify the stream it continues with `continues_stream_id` in `stream.start` (the expired `client_stream_id`). When it is supplied, the server must validate it before creating any checkpoint: the checkpoint must exist for the **authenticated user** (lookup by `(authenticated user_id, continues_stream_id)`) and have status `expired`. Any supplied value that fails this check (unknown, owned by another user, or not `expired`) is **rejected, not ignored**: the new stream is refused with the generic `stream_not_found` response, which is identical for every failure reason so existence and state are not disclosed. A rejected start creates no checkpoint, provider session or transcript data. When `continues_stream_id` is omitted, open gaps are not closed implicitly and remain open until the session ends.
- Closure is idempotent: setting `server_end_bound` again with the same value is a no-op, and a later value never replaces an earlier one.

**Client behaviour**
- The engine assigns a `client_gap_id` when it first observes a gap, sends `capture.gap` (open) and later a closing update with the same id and its measured end. Retries after reconnect reuse the id.
- A client gap report whose `source_stream_id` is not a stream of the authenticated user is rejected with the generic `stream_not_found` response (the composite foreign key to `stream_checkpoints (user_id, client_stream_id)` enforces this at the database level).
- Checkpoints are retained after `expired` and `ended` for as long as gaps reference them; retention clean-up jobs must not delete a checkpoint referenced by `capture_gaps`.
- The local store keys gaps by `client_gap_id` until the server's canonical row arrives through sync, then replaces the local row with the canonical one, so a merged gap is never shown twice.
- The user-visible text never claims the audio was recovered. A gap with `start_estimated` or `end_estimated` is shown as approximate.

## 9. Timestamp mapping **[Approved A13]**
1. **Anchor:** `stream.start` carries `anchor_utc_ms` (device wall clock) and a monotonic reading. Every `audio.chunk` has `capture_offset_ms` (monotonic since anchor, including paused periods) and `duration_ms`.
2. **Skew:** the server compares `anchor_utc_ms` with its receive time and stores `clock_skew_ms` in the checkpoint. If skew exceeds a configured threshold, the server-corrected anchor is used and `timestamp_source` reflects that.
3. **Provider mapping:** for each provider session the server keeps a chunk index mapping provider audio time to `capture_offset_ms`, so VAD gating produces correct piecewise mapping.
4. **Message times:** `started_at = anchor_utc + mapped_offset`; `ended_at` likewise. `timestamp_source` is one of `provider_offsets`, `chunk_bracketed` (bracketed by the first and last chunk contributing to the final), or `server_received` (last resort).
5. Whether the provider returns offsets is **[Unverified]**; the design never assumes it.
6. Timestamps are stored as UTC. `local_date` and `timezone` are fixed at session creation and do not change when the device timezone changes.
7. Ordering within a conversation: `(started_at, source_stream_id, sequence_number, id)`.

## 10. Day-session modes, segmentation and split/merge
### Modes
- `full_day_hybrid`: started by Start My Day; VAD suggestions plus manual controls. The only mode in the MVP.
- Removed: `full_day` as a separate value and `mixed`. Reason: `mixed` was undefined and no requirement referenced it. Further modes require a migration and approval.
- `user_settings.auto_segmentation_enabled` controls whether boundaries are applied or only recorded.

### Containment **[Approved A6]**
- A conversation with `source = 'specific'` has no day session. It stores its own `local_date` and `timezone`.
- Conversations with `source` `auto_segment` or `manual_segment` belong to a day session and share its `local_date`.
- Day history lists, for each local date, day sessions with their conversations plus standalone conversations.

### Segmentation
- Native VAD speech start opens a candidate segment.
- Sustained silence (initial test range 1.5–2.5 s, config; default 2 s) proposes a boundary after a grace window.
- Manual New Conversation sends `segment.new`; the next conversation is created on the next accepted speech content.
- The server creates the conversation lazily, so empty segments never exist, and informs the device with `segment.opened`.
- A maximum segment duration is configurable (T6.2).

### Split **[Approved A5]**
- Input: conversation ID and `at_message_id` (the first message of the new conversation).
- Messages with order key greater than or equal to `at_message_id`'s move to a new conversation in the same container. The new conversation's `source` is `specific` for standalone parents and `manual_segment` otherwise.
- Message IDs, `source_stream_id`, `source_event_key`, timestamps and bookmarks do not change.
- Gaps and session events starting at or after the split time move with them; a gap spanning the split time stays with the earlier conversation.
- An active stream pointing at the source is re-pointed to the new conversation if the split point is in the live portion.
- `segment_order` for later conversations in the day is shifted in one transaction.

### Merge **[Approved A5]**
- Allowed within one day session, or between standalone conversations on the same `local_date`.
- The earlier conversation keeps its ID; the later one is deleted with a tombstone carrying `merged_into_id`.
- Messages move, keeping their IDs and keys. Order is by the ordering key in §9.
- Active stream checkpoints pointing at the merged-away conversation are re-pointed to the survivor.
- Titles: survivor's title is kept, and the other title is returned in the response so the client can offer to combine.

### Event-key handling (no remapping required)
Message identity for de-duplication is `(user_id, source_stream_id, source_event_key)`, immutable and independent of the conversation. This replaces the previous `UNIQUE(conversation_id, event_key)`, which could collide on merge. A retried or duplicated final that arrives after a split or merge hits the unique constraint and is ignored. New finals are routed through the stream checkpoint's *current* conversation, which split and merge update. `source_event_key` is generated deterministically by the server (provider session ordinal plus result ordinal).

## 11. REST API
Conventions: cursor pagination, a problem-details error model with stable error codes, `Idempotency-Key` on mutating requests, client-supplied UUIDs allowed for creates (repeat with the same owner returns the existing resource; conflicts with another owner return a generic error). Derive user identity from the verified Firebase principal; never trust a body `user_id`.

| Method/path | Purpose |
|---|---|
| `GET /v1/me` | Profile and provisioning |
| `PUT /v1/me/settings` | Settings |
| `DELETE /v1/me` | Account deletion (server data and Firebase user) |
| `POST /v1/consents` | Record consent acknowledgement |
| `GET /v1/languages` | Verified languages |
| `POST /v1/day-sessions` | Create day |
| `GET /v1/day-sessions?from=&to=` | List days |
| `GET /v1/day-sessions/{id}` | Get day and conversations |
| `POST /v1/day-sessions/{id}/pause` | Pause |
| `POST /v1/day-sessions/{id}/resume` | Resume |
| `POST /v1/day-sessions/{id}/end` | End |
| `POST /v1/conversations` | Create conversation/segment |
| `GET /v1/conversations/{id}` | Fetch transcript including gaps |
| `PATCH /v1/conversations/{id}` | Rename/update (CAS on title) |
| `POST /v1/conversations/{id}/split` | Split |
| `POST /v1/conversations/{id}/merge` | Merge |
| `PATCH /v1/transcript-messages/{id}` | Edit or revert (CAS on `edited_text`) |
| `PUT/DELETE /v1/transcript-messages/{id}/bookmark` | Bookmark |
| `GET /v1/search?q=&from=&to=` | Search |
| `GET /v1/conversations/{id}/export` | Export (displayed text; optional original) |
| `DELETE /v1/conversations/{id}` | Delete conversation |
| `DELETE /v1/day-sessions/{id}` | Delete day |
| `GET /v1/sync/changes?cursor=` | Sync pull |
| `GET /v1/streams/active` | The user's slot-holding stream, if any |
| `POST /v1/streams/{client_stream_id}/end` | Owner ends a paused stream from any authenticated session |

## 12. WebSocket protocol
Endpoint example: `/v1/stream`. Every message carries `schema_version`, `event_id`, `type`, `stream_id` and `sent_at`; audio chunks add `seq`, `capture_offset_ms`, `duration_ms` and VAD flags. Audio framing (binary frames with a JSON header versus encoded payloads) is decided in T2.1 from the evidence recorded in T0.2 and is not assumed here.

| Direction | Events |
|---|---|
| Client to server | `stream.auth`, `stream.reauth`, `stream.start`, `audio.chunk`, `segment.suggested`, `segment.new`, `stream.pause`, `stream.resume`, `capture.gap`, `stream.end` |
| Server to client | `stream.auth.ok`, `audio.ack`, `transcript.partial`, `transcript.final`, `segment.opened`, `stream.warning`, `stream.closed` |

### Authentication **[Approved A1]**
- The socket opens without credentials. The first message must be `stream.auth` with a Firebase ID token, within a short timeout (config); otherwise the server closes the connection.
- The server verifies the token, derives the user, and replies `stream.auth.ok` with the token expiry.
- Before expiry the client sends `stream.reauth` with a fresh token. If none arrives, the server closes with `auth_expired`.
- Tokens never appear in URLs, query strings or logs.
- Application close codes include `auth_failed`, `auth_expired`, `stream_already_active`, `stream_expired`, `stream_not_found`, `stream_ended`, `transport_replaced`, `schema_unsupported`, `consent_required` (4017, added in Prompt 14) and `rate_limited` (4029; enforced by the WebSocket limits added in Prompt 15).
- Replaced the earlier ticket-based proposal. Reason: a first-message token avoids URL leakage without adding a ticket service.

### Behaviour
- Bounded queues and backpressure; slow consumers receive `stream.warning`.
- `transcript.final` includes the persisted message ID; the client de-duplicates by ID.
- `transcript.partial` is never persisted and is held in memory only by the UI.
- Persistence of finals is by the server; JS does not need to be alive. JS catches up on foreground using sync pull.
- One active stream per user **[Approved A11]**:
  - After authentication, `stream.start` with a new `client_stream_id` is checked against the user's active stream: a checkpoint whose status is `active`, `paused` or `reconnect_pending` (unexpired grace window, config). `expired` and `ended` checkpoints do not hold the slot.
  - If another stream is active, the server rejects the new stream: it closes that connection with `stream_already_active` and a problem-details style payload containing a stable error code and a user-readable message (English default; the client localises by code), for example "Another recording is already active on your account."
  - The existing stream is never closed, superseded or modified. It keeps its provider session, checkpoint, sequence numbers and conversation routing, and no gap or session event is written for it.
  - A rejected stream creates no checkpoint, no provider session and no transcript data, and receives no audio processing.
  - `stream.start` with `resume = true` and the user's existing `client_stream_id` is a resume (see Resume, pause and expiry), not a second stream.
  - The native engine surfaces the rejection as an `error` state with cause `stream_already_active`, discards any buffered audio from the rejected attempt, and the UI shows the message and points the user to the active recording. It does not retry automatically.
  - The check and the checkpoint creation happen atomically, enforced by a partial unique index on `stream_checkpoints(user_id)` for the slot-holding statuses, so two simultaneous starts cannot both succeed.

## 13. Database entities and rules
Entities: `users`, `user_settings`, `day_sessions`, `conversations`, `transcript_messages`, `transcript_bookmarks`, `capture_gaps`, `session_events`, `stream_checkpoints`, `sync_tombstones`, `processed_operations`, `consent_records`.
- UUID primary keys; clients may supply IDs.
- UTC `TIMESTAMPTZ`; `local_date` and `timezone` on day sessions and conversations.
- `original_text` is immutable (enforced by a trigger); `edited_text` is nullable; translation is separate.
- Composite ownership constraints so a child cannot reference another user's parent.
- Unique de-duplication key `(user_id, source_stream_id, source_event_key)`.
- Stream checkpoints contain metadata only, never audio.
- Ownership enforced in every repository operation. Row-level security is under consideration, not decided.
- Versioned migrations with rollback tests.

## 14. Initial PostgreSQL schema
Illustrative DDL for review; Alembic or equivalent migrations are authored in M1. **The migrations in `backend/migrations/versions/` (0001 to 0004) are authoritative and have moved on from this sketch:** `users.sync_floor_rev` and `deleted_accounts` (0002), Full-Day routing columns on `stream_checkpoints` (0003) and `processed_operations.operation` (0004). `pg_trgm` and any search-specific indexes are intentionally omitted until the search spike (T1.1) decides. The column-list form `ON DELETE SET NULL (column)` requires PostgreSQL 15 or later; the minimum PostgreSQL version is **[Unverified]** and is fixed in T0.1 against the managed-database offering.

```sql
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE users (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 auth_subject TEXT NOT NULL UNIQUE,            -- Firebase uid
 email TEXT,
 display_name TEXT,
 timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata', -- profile fallback only; sessions store their own
 sync_counter BIGINT NOT NULL DEFAULT 0,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE user_settings (
 user_id UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
 preferred_language TEXT,                       -- NULL until chosen from verified catalog
 ui_locale TEXT,
 font_scale NUMERIC(3,2) NOT NULL DEFAULT 1.00,
 high_contrast BOOLEAN NOT NULL DEFAULT false,
 auto_segmentation_enabled BOOLEAN NOT NULL DEFAULT true,
 silence_threshold_ms INTEGER NOT NULL DEFAULT 2000,
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE consent_records (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 consent_type TEXT NOT NULL,
 notice_version TEXT NOT NULL,
 locale TEXT,
 accepted_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE day_sessions (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 local_date DATE NOT NULL,
 timezone TEXT NOT NULL,
 mode TEXT NOT NULL DEFAULT 'full_day_hybrid' CHECK (mode IN ('full_day_hybrid')),
 status TEXT NOT NULL CHECK (status IN ('active','paused','completed','interrupted')),
 started_at TIMESTAMPTZ NOT NULL,
 ended_at TIMESTAMPTZ,
 sync_rev BIGINT NOT NULL,
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE (id, user_id)
);
CREATE INDEX idx_day_user_date ON day_sessions(user_id, local_date DESC);
CREATE INDEX idx_day_sync ON day_sessions(user_id, sync_rev);

CREATE TABLE conversations (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 day_session_id UUID,
 local_date DATE NOT NULL,
 timezone TEXT NOT NULL,
 title TEXT,
 source TEXT NOT NULL CHECK (source IN ('specific','auto_segment','manual_segment')),
 status TEXT NOT NULL CHECK (status IN ('active','paused','completed','interrupted')),
 language_hint TEXT,
 started_at TIMESTAMPTZ NOT NULL,
 ended_at TIMESTAMPTZ,
 segment_order INTEGER,
 sync_rev BIGINT NOT NULL,
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE (id, user_id),
 FOREIGN KEY (day_session_id, user_id) REFERENCES day_sessions(id, user_id) ON DELETE CASCADE,
 CHECK ((source = 'specific' AND day_session_id IS NULL)
     OR (source <> 'specific' AND day_session_id IS NOT NULL)),
 UNIQUE (day_session_id, segment_order) DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX idx_conv_user_date ON conversations(user_id, local_date DESC);
CREATE INDEX idx_conv_sync ON conversations(user_id, sync_rev);

CREATE TABLE transcript_messages (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 conversation_id UUID NOT NULL,
 source_stream_id UUID NOT NULL,
 source_event_key TEXT NOT NULL,
 speaker_label TEXT,
 original_text TEXT NOT NULL,                  -- immutable (trigger)
 edited_text TEXT,                             -- NULL = not edited; non-empty when set
 edited_at TIMESTAMPTZ,
 display_text TEXT GENERATED ALWAYS AS (COALESCE(edited_text, original_text)) STORED,
 search_text TEXT NOT NULL,                    -- normalised display text, maintained by service layer
 search_norm_version SMALLINT NOT NULL,
 original_language TEXT,                       -- app code
 provider_locale TEXT,                         -- provider-returned
 translated_text TEXT,
 started_at TIMESTAMPTZ,
 ended_at TIMESTAMPTZ,
 timestamp_source TEXT NOT NULL CHECK (timestamp_source IN ('provider_offsets','chunk_bracketed','server_received')),
 confidence NUMERIC(5,4),
 sequence_number BIGINT,
 sync_rev BIGINT NOT NULL,
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE (id, user_id),
 UNIQUE (user_id, source_stream_id, source_event_key),
 FOREIGN KEY (conversation_id, user_id) REFERENCES conversations(id, user_id) ON DELETE CASCADE,
 CHECK (edited_text IS NULL OR length(edited_text) > 0)
);
CREATE INDEX idx_msg_conv_time ON transcript_messages(conversation_id, started_at, source_stream_id, sequence_number);
CREATE INDEX idx_msg_sync ON transcript_messages(user_id, sync_rev);
-- Trigger (authored in migrations): reject UPDATE of original_text, source_stream_id, source_event_key.

CREATE TABLE transcript_bookmarks (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 transcript_message_id UUID NOT NULL,
 note TEXT,
 sync_rev BIGINT NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE (user_id, transcript_message_id),
 FOREIGN KEY (transcript_message_id, user_id) REFERENCES transcript_messages(id, user_id) ON DELETE CASCADE
);

CREATE TABLE capture_gaps (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 source_stream_id UUID NOT NULL,              -- originating stream (client_stream_id)
 day_session_id UUID,
 conversation_id UUID,
 client_gap_id UUID,                           -- idempotency key for repeated client reports only
 server_gap_key TEXT,                          -- deterministic server trigger key
 reason TEXT NOT NULL CHECK (reason IN (
   'os_interruption','network_loss','provider_error','provider_throttle',
   'permission_revoked','route_change','process_terminated','auth_expired',
   'rotation_uncertain','unknown')),
 reported_by TEXT NOT NULL CHECK (reported_by IN ('client','server','both')),
 -- boundary inputs (stored separately; canonical boundaries are a pure function of them)
 client_start TIMESTAMPTZ,
 client_end TIMESTAMPTZ,
 server_start_bound TIMESTAMPTZ,
 server_end_bound TIMESTAMPTZ,
 -- canonical boundaries, recomputed in the reconciliation transaction
 started_at TIMESTAMPTZ NOT NULL,
 start_estimated BOOLEAN NOT NULL DEFAULT false,
 ended_at TIMESTAMPTZ,                         -- NULL while open
 end_estimated BOOLEAN NOT NULL DEFAULT false, -- true when the end was inferred by the server
 sync_rev BIGINT NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 CHECK (client_start IS NOT NULL OR server_start_bound IS NOT NULL),
 CHECK (ended_at IS NULL OR ended_at > started_at),
 UNIQUE (user_id, client_gap_id),
 UNIQUE (user_id, source_stream_id, server_gap_key),
 FOREIGN KEY (day_session_id, user_id) REFERENCES day_sessions(id, user_id) ON DELETE CASCADE,
 FOREIGN KEY (conversation_id, user_id) REFERENCES conversations(id, user_id) ON DELETE CASCADE
);
CREATE INDEX idx_gap_day ON capture_gaps(user_id, started_at);
CREATE INDEX idx_gap_stream ON capture_gaps(user_id, source_stream_id, started_at);

CREATE TABLE session_events (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 day_session_id UUID,
 conversation_id UUID,
 client_event_id UUID,
 event_type TEXT NOT NULL,
 occurred_at TIMESTAMPTZ NOT NULL,
 metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
 UNIQUE (user_id, client_event_id),
 FOREIGN KEY (day_session_id, user_id) REFERENCES day_sessions(id, user_id) ON DELETE CASCADE,
 FOREIGN KEY (conversation_id, user_id) REFERENCES conversations(id, user_id) ON DELETE CASCADE
);

CREATE TABLE stream_checkpoints (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 conversation_id UUID,                        -- current routing target
 client_stream_id UUID NOT NULL,
 last_accepted_sequence BIGINT NOT NULL DEFAULT 0,
 anchor_utc TIMESTAMPTZ,
 clock_skew_ms INTEGER,
 provider_id TEXT,
 provider_locale TEXT,
 provider_session_count INTEGER NOT NULL DEFAULT 0,
 status TEXT NOT NULL CHECK (status IN ('active','paused','reconnect_pending','expired','ended')),
 grace_expires_at TIMESTAMPTZ,                 -- set only while status = 'reconnect_pending'
 paused_at TIMESTAMPTZ,                        -- set while status = 'paused'
 ended_reason TEXT CHECK (ended_reason IN ('user_stop','remote_user_end','day_session_end')),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE (user_id, client_stream_id),
 FOREIGN KEY (conversation_id, user_id) REFERENCES conversations(id, user_id) ON DELETE SET NULL (conversation_id)
);

-- Enforces one active stream per user (A11): only one slot-holding checkpoint per user.
CREATE UNIQUE INDEX one_active_stream_per_user ON stream_checkpoints (user_id)
 WHERE status IN ('active','paused','reconnect_pending');

-- Gap history is tied to its originating stream. Defined after stream_checkpoints because of table order.
-- NO ACTION (not CASCADE): a checkpoint that has gaps cannot be deleted on its own, so gap history is preserved;
-- account deletion still works because users(id) cascades to both tables in the same statement.
ALTER TABLE capture_gaps
 ADD CONSTRAINT fk_gap_source_stream
 FOREIGN KEY (user_id, source_stream_id)
 REFERENCES stream_checkpoints (user_id, client_stream_id)
 ON DELETE NO ACTION;

CREATE TABLE sync_tombstones (
 user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 entity_type TEXT NOT NULL,
 entity_id UUID NOT NULL,
 merged_into_id UUID,
 sync_rev BIGINT NOT NULL,
 deleted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 PRIMARY KEY (user_id, entity_type, entity_id)
);
CREATE INDEX idx_tomb_sync ON sync_tombstones(user_id, sync_rev);

CREATE TABLE processed_operations (
 user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 op_id UUID NOT NULL,
 response_status SMALLINT NOT NULL,
 processed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 PRIMARY KEY (user_id, op_id)
);
```

Schema changes from the previous version and why:
- `transcript_messages.text` replaced by `original_text` and `edited_text`; `is_final` removed (only finals are stored); `event_key` replaced by `source_stream_id` plus `source_event_key` with a user-scoped unique key.
- `user_settings.enabled_languages` removed and `preferred_language` default `'ta'` removed (catalog-driven).
- `day_sessions.mode` values reduced to `full_day_hybrid`.
- `conversations` gained `local_date`, `timezone`, containment CHECK and a deferrable unique `segment_order`.
- Added `capture_gaps`, `sync_tombstones`, `processed_operations`, `consent_records`, sync columns and composite ownership keys.
- The `stream_checkpoints.conversation_id` is the current routing target and is updated by split, merge and New Conversation.

## 15. Search **[Approved A10]**
- `search_text` = Unicode NFC of displayed text, with ZWJ/ZWNJ handling, case folding, punctuation removal and whitespace collapse. Query text uses the same function. `search_norm_version` allows re-indexing.
- Normalisation is implemented once in the backend and again on the device; shared test vectors (all six scripts, including conjuncts, Malayalam chillus and joiner cases) must pass in both.
- Candidate strategies, chosen by the spike (T1.1): trigram index on `search_text`; Postgres full-text with the `simple` configuration; application-side tokenisation; or per-user bounded substring scan. Locale and collation affect how Postgres parsers treat Indic combining marks **[Unverified]**; the spike tests this explicitly with a real corpus.
- Results are scoped by `user_id`, optional date range and cursor pagination.
- Field-level encryption of transcripts is an open decision because it prevents server-side substring search.

## 16. Recovery and error handling
- Permission denied: explain and offer settings route.
- OS interruption: stop/pause safely, persist confirmed text, open a capture gap and alert visually and by haptics. If the platform cannot resume automatically, ask the user to resume.
- Network loss: bounded retry with exponential backoff; replay within the window; gap if exceeded.
- Duplicate delivery: event IDs plus the user-scoped unique key.
- ASR failure: show warning, create a server-detected gap for unrecognised audio; never fabricate missing text.
- Process death: the server keeps confirmed transcripts. The engine recovers metadata only. A gap open at termination is closed on the next signal with `end_estimated = true`, using the same reconciliation rule.
- Provider throttling: back off and show a degraded state.
- Sync failures follow §7.

## 17. Security and observability
- TLS everywhere. Firebase ID token verification server-side with the Firebase Admin credentials held in a secrets manager.
- No tokens in URLs or logs. Never log audio, tokens or full transcript text.
- Least-privilege IAM, encryption at rest, user-scoped queries plus composite foreign keys.
- Rate limits per user on REST and WebSocket.
- Local store protections per §6.
- Monitor safe metadata: stream success, reconnects, rotations, gap counts by reason, latency, provider error codes, interruption counts, sync failures.
- Provider audio retention and training policy are verified before real audio is sent (T0.2).
