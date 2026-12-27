# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Cloud reMarkable (experimental)** destination: books can be sent through
  the reMarkable cloud with rmapi v0.0.35 instead of the desktop app. The
  plugin downloads rmapi from its GitHub release and checks a pinned SHA-256
  (or uses the rmapi you point it to), pairs with the 8-character code from
  the connect page, keeps its connection in a private file of its own, and has
  a Dissociate button. Books go to the chosen cloud folder, missing folders are
  created, the document id is saved in the UUID column, and an existing
  document is replaced with `put --content-only` so annotations stay. Nothing
  is ever deleted. Failures have their own messages. The desktop app stays the
  default destination and does not change. See the README for risks and the
  AGPL-3.0 license of rmapi.
- A CI job runs the cloud destination with a real rmapi against rmfakecloud
  v0.0.34 on 127.0.0.1; it never contacts reMarkable's servers.

- **Reading positions from the cloud**: with the cloud destination, Sync Reading
  Positions reads the current page of each book from rmapi (`currentPage`),
  computes progress from the page count the plugin kept when it sent the PDF
  (or the desktop app's `.content` for older sends, else no percentage), and
  takes Last read from `modifiedClient`.

### Fixed

- **Page count** of a sent PDF is read with calibre's own PDF library, so
  it matches the document's pages (a 189-page PDF was recorded as 190). A
  PDF whose pages cannot be counted now fails the send with a message
  instead of guessing. The README no longer asks for `pdfinfo`, PyPDF2,
  pikepdf or qpdf.
- **Saving the reMarkable ID** in the UUID column is checked: the result
  says how many books could not be saved, since they will never sync their
  reading position.
- **Restart message** says the reMarkable app was restarted only when it
  was; otherwise it asks you to start it.
- **Windows**: reMarkable.exe is started from its install folder (Program
  Files, Program Files (x86) or the folder Windows has registered for it)
  instead of the data folder.
- **Quitting the app** matches the process by exact name, asks the app to
  quit on macOS, waits up to 15 seconds for it to exit and stops the send
  with a message if it does not.
- **Half documents**: files are written under temporary names and renamed
  at the end, and removed when a step fails.
- Both worker threads always finish the send (the progress dialog closes
  and the app restarts), and a failed conversion removes its temporary
  folder.
- Errors that were swallowed silently now appear in calibre's debug log.
- **One font for body text**: books that set their font again on every span,
  such as Google Docs exports, no longer switch between the book's font and
  the configured one within a page or paragraph. The configured font now
  replaces the book's body text font wherever its styles name it; other
  fonts, such as monospace for code, stay.
- **Settings fit the dialog**: a long folder path or font name in a list no
  longer makes the settings wider than the dialog, and long labels wrap, so
  nothing is cut off on the right and there is no horizontal scroll bar.
- **Whole cover on the cover page**: a cover narrower than the page, such as
  a usual 2:3 cover on the 3:4 page of the Paper Pro or the reMarkable 2, is
  now scaled to the page height and centered, with side bands in the colors
  of its left and right edges. Its bottom, often the author's name, was cut
  off. A 2:3 cover on the Paper Pro Move page looks as before.
- **Sharper cover page**: the cover page image now has as many pixels as the
  device screen (1620 x 2160 on the Paper Pro, 954 x 1696 on the Paper Pro
  Move, 1404 x 1872 on the reMarkable 2). It had one pixel per PDF point,
  691 x 923 on the Paper Pro, so the device enlarged it about 2.3 times and
  the cover looked soft.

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
