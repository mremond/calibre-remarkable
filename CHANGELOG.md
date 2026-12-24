# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.1.1] - 2026-12-24

### Added

- An optional document name template setting (for example `{authors} - {title}`)
  to name documents on the reMarkable. Empty keeps the current naming. Based on
  the idea in pull request #5 by @ozspeed.

### Changed

- The plugin imports Qt from Calibre's `qt.core` module and uses scoped Qt
  enum names instead of Calibre's PyQt5 compatibility alias.

### Fixed

- An SVG cover is again added as the first page of the PDF. Calibre's
  `raw_data()` returned it as text, so the cover page was skipped.

## [1.1.0] - 2026-12-24

### Added

- **SVG covers** on the full-bleed cover page. EPUBs with SVG cover
  images, such as Standard Ebooks releases, keep their cover instead of
  losing it during PDF output.
- **Nested folders** in the default-folder picker. Folders below the top
  level, such as `Books / Fiction`, can now be chosen.

### Fixed

- **Publisher-styled EPUBs** render at the configured font size and
  family instead of smaller text in an overridden serif font.
- **Source fonts are no longer embedded** when no font family is set, so
  books that ship their own `@font-face` fonts keep consistent metrics.
- **"(System default)" font** no longer makes EPUB to PDF conversion
  fail ([#6](https://github.com/mremond/calibre-remarkable/issues/6)).
- **Custom font names** in Settings are kept when the dialog reopens,
  instead of being reset to "(System default)".
- **Windows desktop folder** is read from `%APPDATA%`, as the reMarkable
  desktop app uses it ([#4](https://github.com/mremond/calibre-remarkable/issues/4)).
- **calibre 9.20 and later** keep the configured font size instead of
  rendering every book at 12 pt.
- **Dark-mode books** convert to black text on white pages instead of
  light text on a black background.

## [1.0.0] - 2026-04-25

First stable release.

A Calibre plugin that sends books from your library to your reMarkable
tablet via the desktop app, converts EPUBs to reMarkable-tuned PDFs,
and syncs reading positions back to Calibre.

### Added

- **Send to reMarkable** — selected books land in the desktop app's
  local store and sync to your tablet on next app launch.
- **Export as PDF…** — save the same reMarkable-tuned PDF anywhere on
  disk, no device required (useful for previewing or as a fallback
  upload path).
- **EPUB → PDF conversion** tuned per device (reMarkable 2, Paper Pro,
  Paper Pro Move): configurable font family, size, line height, and
  per-edge margins, plus a configurable page footer.
- **Full-bleed cover** inserted as the first page (top-aligned, padded
  with the cover's dominant edge color).
- **Reading position sync** — pull progress, current page, and
  last-read timestamp back into Calibre custom columns.
- **Smart document naming**: `Series-Number Title - Author`.

### Requirements

- Calibre 5.0+ (tested on Calibre 9.7).
- The [reMarkable desktop app](https://remarkable.com/desktop)
  installed and signed in. **A free reMarkable Connect account is
  enough — no paid subscription required.**
- After sending books, **quit and restart the desktop app** so it picks
  up the new documents and uploads them to your tablet.

### Notes

- Developed and tested on **macOS**. Windows and Linux code paths exist
  but are currently untested — feedback welcome.
- See the [README](README.md) for the full feature list, settings
  reference, and reading-position sync setup.

[1.0.0]: https://github.com/mremond/calibre-remarkable/releases/tag/v1.0.0

[Unreleased]: https://github.com/mremond/calibre-remarkable/compare/v1.1.1...HEAD
[1.1.1]: https://github.com/mremond/calibre-remarkable/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/mremond/calibre-remarkable/compare/v1.0.0...v1.1.0
