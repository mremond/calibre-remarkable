#!/usr/bin/env python3
"""Print the plugin version from __init__.py as x.y.z.

calibre's plugin index reads `version = (x, y, z)` with ast without running
the code, so the tuple must stay a literal. This reader does the same.
"""

import ast
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INIT = os.path.join(ROOT, '__init__.py')


def read_version_tuple(path=INIT):
    with open(path, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=path)
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        for stmt in node.body:
            if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1):
                continue
            target = stmt.targets[0]
            if isinstance(target, ast.Name) and target.id == 'version':
                value = ast.literal_eval(stmt.value)
                if (isinstance(value, tuple) and len(value) == 3
                        and all(isinstance(p, int) for p in value)):
                    return value
                raise ValueError('version must be a literal tuple of three integers')
    raise ValueError('no version = (x, y, z) found in %s' % path)


def read_version(path=INIT):
    return '.'.join(str(p) for p in read_version_tuple(path))


if __name__ == '__main__':
    try:
        print(read_version())
    except (OSError, ValueError) as exc:
        print('error: %s' % exc, file=sys.stderr)
        sys.exit(1)
