#!/usr/bin/env python3
"""Set the plugin version to x.y.z and cut the CHANGELOG's Unreleased section.

Rewrites the literal `version = (x, y, z)` tuple in __init__.py, turns the
Unreleased notes into a dated [x.y.z] section with its link, and leaves an
empty Unreleased section behind. Nothing is committed or tagged.

Usage: bump_version.py x.y.z
"""

import datetime
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from plugin_version import INIT, ROOT, read_version, read_version_tuple  # noqa: E402

CHANGELOG = os.path.join(ROOT, 'CHANGELOG.md')
REPO_URL = 'https://github.com/mremond/calibre-remarkable'
SEMVER = re.compile(r'^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$')
VERSION_LINE = re.compile(r'^(\s*version\s*=\s*)\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*\)', re.MULTILINE)
UNRELEASED = re.compile(r'^## \[Unreleased\][ \t]*\n', re.MULTILINE)


def parse(version):
    match = SEMVER.match(version)
    if not match:
        raise ValueError('version must look like x.y.z, got %r' % version)
    return tuple(int(p) for p in match.groups())


def new_init_text(version):
    with open(INIT, encoding='utf-8') as f:
        text = f.read()
    parts = parse(version)
    new_text, count = VERSION_LINE.subn(
        lambda m: '%s(%d, %d, %d)' % (m.group(1), *parts), text, count=1)
    if count != 1:
        raise ValueError('no literal version = (x, y, z) line in __init__.py')
    return new_text


def new_changelog_text(version, previous, today):
    with open(CHANGELOG, encoding='utf-8') as f:
        text = f.read()
    match = UNRELEASED.search(text)
    if not match:
        raise ValueError('CHANGELOG.md has no ## [Unreleased] section')
    body_start = match.end()
    next_heading = re.search(r'^## \[', text[body_start:], re.MULTILINE)
    body_end = body_start + next_heading.start() if next_heading else len(text)
    notes = text[body_start:body_end].strip()
    if not notes:
        raise ValueError('the Unreleased section is empty; nothing to release')
    if '[%s]' % version in text:
        raise ValueError('CHANGELOG.md already has a [%s] section' % version)

    new_section = '## [Unreleased]\n\n## [%s] - %s\n\n%s\n\n' % (version, today, notes)
    text = text[:match.start()] + new_section + text[body_end:]

    links = re.compile(r'^\[Unreleased\]: .*$', re.MULTILINE)
    new_links = ('[Unreleased]: %s/compare/v%s...HEAD\n'
                 '[%s]: %s/compare/v%s...v%s\n') % (
        REPO_URL, version, version, REPO_URL, previous, version)
    if links.search(text):
        text = links.sub(new_links.rstrip('\n'), text, count=1)
    else:
        text = text.rstrip('\n') + '\n\n' + new_links
    return text


if __name__ == '__main__':
    if len(sys.argv) != 2:
        print('usage: bump_version.py x.y.z', file=sys.stderr)
        sys.exit(2)
    target = sys.argv[1]
    try:
        parse(target)
        previous = read_version()
        if parse(target) <= read_version_tuple():
            raise ValueError('%s is not newer than the current version %s' % (target, previous))
        # Both files are computed before either is written, so a refused
        # bump leaves the tree untouched.
        init_text = new_init_text(target)
        changelog_text = new_changelog_text(target, previous, datetime.date.today().isoformat())
        with open(INIT, 'w', encoding='utf-8') as f:
            f.write(init_text)
        with open(CHANGELOG, 'w', encoding='utf-8') as f:
            f.write(changelog_text)
    except (OSError, ValueError) as exc:
        print('error: %s' % exc, file=sys.stderr)
        sys.exit(1)
    print('Bumped %s -> %s' % (previous, target))
