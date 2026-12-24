#!/usr/bin/env python3
"""Build remarkable_sync-x.y.z.zip with only the files calibre loads.

Entries are sorted and carry a fixed timestamp, so the same source always
produces the same bytes.
"""

import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from plugin_version import ROOT, read_version  # noqa: E402

PLUGIN_NAME = 'remarkable_sync'
RUNTIME_FILES = [
    '__init__.py',
    'ui.py',
    'worker.py',
    'convert.py',
    'desktop.py',
    'app.py',
    'cloud.py',
    'cloud_ui.py',
    'rmapi_install.py',
    'util.py',
    'config.py',
    'plugin-import-name-remarkable_sync.txt',
    'images/icon.png',
]
# zip cannot store dates before 1980.
FIXED_DATE_TIME = (1980, 1, 1, 0, 0, 0)
FILE_MODE = 0o644


def build(output_dir=ROOT, version=None):
    version = version or read_version()
    out_path = os.path.join(output_dir, '%s-%s.zip' % (PLUGIN_NAME, version))
    if os.path.exists(out_path):
        os.remove(out_path)
    with zipfile.ZipFile(out_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname in sorted(RUNTIME_FILES):
            with open(os.path.join(ROOT, arcname), 'rb') as f:
                data = f.read()
            info = zipfile.ZipInfo(arcname, date_time=FIXED_DATE_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = FILE_MODE << 16
            zf.writestr(info, data)
    return out_path


if __name__ == '__main__':
    path = build()
    print('Created %s' % os.path.relpath(path, ROOT))
