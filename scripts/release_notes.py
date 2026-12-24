#!/usr/bin/env python3
"""Print the CHANGELOG.md section for a version, for use as release notes.

Usage: release_notes.py x.y.z. Exits 1 when the section is missing or empty.
"""

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHANGELOG = os.path.join(ROOT, 'CHANGELOG.md')


def section_body(text, version):
    heading = re.compile(r'^## \[%s\]' % re.escape(version), re.MULTILINE)
    match = heading.search(text)
    if not match:
        return None
    start = text.index('\n', match.start()) + 1
    nxt = re.search(r'^## \[', text[start:], re.MULTILINE)
    end = start + nxt.start() if nxt else len(text)
    link_defs = re.search(r'^\[[^\]]+\]: ', text[start:end], re.MULTILINE)
    if link_defs:
        end = start + link_defs.start()
    return text[start:end].strip()


if __name__ == '__main__':
    if len(sys.argv) != 2:
        print('usage: release_notes.py x.y.z', file=sys.stderr)
        sys.exit(2)
    version = sys.argv[1]
    with open(CHANGELOG, encoding='utf-8') as f:
        body = section_body(f.read(), version)
    if body is None:
        print('error: CHANGELOG.md has no [%s] section' % version, file=sys.stderr)
        sys.exit(1)
    if not body:
        print('error: CHANGELOG.md section [%s] is empty' % version, file=sys.stderr)
        sys.exit(1)
    print(body)
