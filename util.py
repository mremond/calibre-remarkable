#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Helpers shared by the plugin's modules: the debug log and temporary folders.
"""

import os
import shutil
import sys
import traceback


def debug_log(message, with_traceback=False):
    """Write *message* to calibre's debug log (stdout, shown by calibre-debug -g).

    Without calibre, as in the unit tests, the message goes to stderr.
    """
    text = 'reMarkable Sync: ' + message
    if with_traceback:
        text += '\n' + traceback.format_exc()
    try:
        from calibre import prints
        prints(text)
    except Exception:
        print(text, file=sys.stderr)


def remove_dir(path):
    """Remove a temporary folder; report, never raise, when that fails."""
    try:
        if path and os.path.exists(path):
            shutil.rmtree(path)
    except Exception:
        debug_log('could not remove temporary folder %s:\n%s' % (path, traceback.format_exc()))
