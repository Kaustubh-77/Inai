# Inai branding artwork: status

**Status: AI-generated source artwork (owner-confirmed); usage terms and ownership not verified.** This note records where the app's branding assets come from and how they were derived. It makes no claim about copyright ownership of the artwork, and it claims no third-party licence for it.

## Source
- Source file: `asset/inai_logo.png` (1376 × 768 px PNG). It is not committed to the repository and is never modified.
- Origin: **generated with an AI image-generation tool**, as confirmed by the project owner. It is not a third-party stock or licensed asset.
- Usage terms and ownership: **not verified.** The terms of use of the generation tool for its output have not been reviewed or recorded here. Whether AI-generated output can be owned or protected by copyright depends on the jurisdiction, and this note does not decide that question.

## Derived assets (Android)
Derived from the source's mark only. The backdrop, vignette, drop shadow and everything outside the mark are excluded. The mark is not redrawn, stretched or recoloured; the monochrome (themed icon) and notification layers use the mark's shape in white, as Android requires.

| Assets | Location (`app/android/app/src/main/res/`) |
|---|---|
| Adaptive launcher icon: foreground and monochrome layers | `mipmap-{mdpi,hdpi,xhdpi,xxhdpi,xxxhdpi}/ic_launcher_foreground.png`, `ic_launcher_monochrome.png` |
| Legacy launcher icons (API 24–25) | `mipmap-{…}/ic_launcher.png`, `ic_launcher_round.png` |
| Start-up logo (API 24–30) | `drawable-{…}/splash_logo.png` |
| Notification icon | `drawable-{…}/ic_stat_inai.png` |

## Before distribution
- Review the AI image-generation tool's terms of use for generated output, and record any conditions (such as attribution or use restrictions) here and in the app's notices.
- Confirm the right to use the artwork in the app, its store listing and promotional material.
- If a vector or transparent master becomes available, regenerate the assets from it.

## Licensing scope

The GPL-3.0 license in the repository root covers the source code only. The Inai name, the Inai logo and every file listed below are excluded from that grant. The logo is AI-generated, its usage terms and ownership are not verified (see above), and this repository grants no license to it.

Files excluded from the GPL-3.0 grant, all under `app/android/app/src/main/res/`, for each of the densities `mdpi`, `hdpi`, `xhdpi`, `xxhdpi` and `xxxhdpi`:

- `mipmap-<density>/ic_launcher.png`
- `mipmap-<density>/ic_launcher_round.png`
- `mipmap-<density>/ic_launcher_foreground.png`
- `mipmap-<density>/ic_launcher_monochrome.png`
- `drawable-<density>/splash_logo.png`
- `drawable-<density>/ic_stat_inai.png`

That is 30 image files. The XML files that reference them contain no artwork and remain under the repository license. Anyone redistributing a build should replace these files with artwork they have the right to use.