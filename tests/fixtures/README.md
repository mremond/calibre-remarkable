# Test fixtures

## time-machine-excerpt.epub

Input for `tests/calibre/check_conversion.py`, which the Calibre watch workflow
runs. It holds a cover image and the first three chapters of *The Time Machine*
(about 5,000 words), each chapter with a heading and a drop cap, so a conversion
shows heading, drop cap and body text sizes and fills enough pages for the
page-count check.

- **Text:** H. G. Wells, *The Time Machine* (1895), from Project Gutenberg
  eBook #35, <https://www.gutenberg.org/ebooks/35>. The work is in the public
  domain in the United States and in the countries where copyright lasts the
  author's life plus 70 years or less (Wells died in 1946). The excerpt carries
  none of Project Gutenberg's license text or trademark.
- **Cover:** a plain pattern drawn by `build_fixture.py`, dedicated to the
  public domain (CC0 1.0). No third-party image is used.

`build_fixture.py` rebuilds the EPUB from the Gutenberg plain-text file:

    curl -o pg35.txt https://www.gutenberg.org/cache/epub/35/pg35.txt
    python3 tests/fixtures/build_fixture.py pg35.txt tests/fixtures/time-machine-excerpt.epub

## google-docs-excerpt.epub

Input for the font check of `tests/calibre/check_conversion.py`. It holds the
first chapter of *The Time Machine* (same text and license as above, with
`_italic_` words in italics) marked up and styled as a Google Docs EPUB export:
every run of text is a span, and the spans of most paragraphs and of the
heading set the body font again. Arial and Courier New, the fonts of such an
export, are replaced by Liberation Sans and Liberation Mono, which calibre
bundles, so the check renders the same on every computer. A last paragraph has
one link in Liberation Mono, as a writer who formats it as code gets.

`build_fixture.py` rebuilds it from the same Gutenberg plain-text file:

    python3 tests/fixtures/build_fixture.py --google-docs pg35.txt tests/fixtures/google-docs-excerpt.epub

## rmapi/

Texts printed by rmapi v0.0.35 (ddvk) in a real run against a local
rmfakecloud v0.0.34 built with `HASH_SCHEMA_VERSION=4`, on 127.0.0.1 with a
throwaway account: `-json find /` (with a folder moved to the trash), `-json
stat`, a refused duplicate `put`, a `put --content-only`, an existing `mkdir`,
a wrong pairing code, a missing token, a missing folder and an unreachable
server. The ids are those of that throwaway run. `tests/test_cloud.py` replays
them through a stand-in rmapi (`tests/fake_rmapi.py`).
