# Inai branding artwork: status

**Status: provenance and usage rights pending confirmation.** This note records how the app's branding assets were derived. It makes no claim about who owns the artwork or under which terms it may be used.

## Source
- Source file: `asset/inai_logo.png` (1376 × 768 px PNG). It is not committed to the repository and is never modified.
- Origin, author and usage rights: **not yet confirmed.** Confirm them before any public distribution of an APK that contains the derived assets, including internal testing tracks and competition submissions.

## Derived assets (Android)
Derived from the source's mark only. The backdrop, vignette, drop shadow and everything outside the mark are excluded. The mark is not redrawn, stretched or recoloured; the monochrome (themed icon) and notification layers use the mark's shape in white, as Android requires.

| Assets | Location (`app/android/app/src/main/res/`) |
|---|---|
| Adaptive launcher icon: foreground and monochrome layers | `mipmap-{mdpi,hdpi,xhdpi,xxhdpi,xxxhdpi}/ic_launcher_foreground.png`, `ic_launcher_monochrome.png` |
| Legacy launcher icons (API 24–25) | `mipmap-{…}/ic_launcher.png`, `ic_launcher_round.png` |
| Start-up logo (API 24–30) | `drawable-{…}/splash_logo.png` |
| Notification icon | `drawable-{…}/ic_stat_inai.png` |

## Before distribution
- Confirm the artwork's origin and the right to use it in the app, its store listing and promotional material.
- If the confirmed terms require attribution or notices, add them here and to the app's notices.
- If a vector or transparent master becomes available, regenerate the assets from it.
