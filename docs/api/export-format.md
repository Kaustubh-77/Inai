# Transcript export format, version 1

`GET /v1/conversations/{id}/export[?include_original=true]` returns `text/plain; charset=utf-8` as an attachment (`inai-<local_date>-<id prefix>.txt`). Export is online-only (FR-13). The response is not cached (`Cache-Control: no-store`).

```
Inai transcript export (format 1)
Title: <title, or "Conversation">
Date: <local_date> (<IANA timezone>)
Times are local to <timezone>. "~" marks approximate times.
Automatic transcription can contain mistakes.

[HH:MM:SS] <displayed text>
[~HH:MM:SS] <displayed text> (edited)
    Original: <original text>          (only with include_original=true, only for edited lines)
[HH:MM:SS - HH:MM:SS] -- Not captured: <reason> --
```

Rules:
- Text is the displayed text: `edited_text` when present, otherwise `original_text` (FR-06).
- Times are converted to the conversation's stored timezone. `~` marks a time that is not from provider offsets (`timestamp_source` other than `provider_offsets`), or an estimated gap boundary.
- Capture gaps appear in time order. They are never filled with text. An open gap ends with `ongoing`.
- Lines are ordered by the transcript ordering key (design.md section 9). A gap that starts at the same instant as a message is listed first.
- The format version is in the first line. Any change to this layout increments it.
