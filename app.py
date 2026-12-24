#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Control of the reMarkable desktop app: find it, quit it and start it again.

The plugin quits the app before it writes documents and starts it again
afterwards. Nothing here reads a document; desktop.py owns the files.
"""

import ntpath
import os
import subprocess
import time

from calibre_plugins.remarkable_sync import desktop
from calibre_plugins.remarkable_sync.util import debug_log


# How long to wait for the desktop app to exit after asking it to quit.
QUIT_TIMEOUT_SECONDS = 15.0


QUIT_POLL_SECONDS = 0.25


# Process names of the desktop app, matched exactly (never as a command-line
# substring, which also matches calibre running from a reMarkable folder).
_PROCESS_NAMES = ('reMarkable', 'remarkable')


def _platform():
    if os.name == 'nt':
        return 'windows'
    if os.uname().sysname == 'Darwin':
        return 'mac'
    return 'linux'


def check_remarkable_app_installed():
    """
    Check if the reMarkable desktop app is installed and accessible.

    Returns:
        tuple: (is_installed, path_or_message)
    """
    rm_path = desktop.get_remarkable_path()
    if rm_path.exists():
        return (True, str(rm_path))
    else:
        return (False, f"reMarkable desktop app not found at:\n{rm_path}\n\n"
                       "Please install the reMarkable desktop app and log in to your account.")


def is_remarkable_app_running():
    """Check if the reMarkable desktop app is currently running."""
    try:
        platform = _platform()
        if platform == 'windows':
            result = subprocess.run(
                ['tasklist', '/FI', 'IMAGENAME eq reMarkable.exe'],
                capture_output=True, text=True, timeout=5
            )
            return 'reMarkable.exe' in result.stdout
        for name in _PROCESS_NAMES:
            result = subprocess.run(
                ['pgrep', '-x', name],
                capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0:
                return True
        return False
    except Exception:
        debug_log('could not check whether the reMarkable app is running', True)
        return False


def stop_remarkable_app(timeout=QUIT_TIMEOUT_SECONDS, poll=QUIT_POLL_SECONDS,
                        sleep=time.sleep, clock=time.monotonic):
    """
    Ask the reMarkable desktop app to quit and wait until it has exited.

    Returns:
        bool: True if the app is no longer running, False if it is still
        running after *timeout* seconds or could not be asked to quit.
    """
    try:
        platform = _platform()
        if platform == 'windows':
            subprocess.run(['taskkill', '/F', '/IM', 'reMarkable.exe'],
                           capture_output=True, timeout=10)
        elif platform == 'mac':
            result = subprocess.run(['osascript', '-e', 'quit app "reMarkable"'],
                                    capture_output=True, text=True, timeout=10)
            if result.returncode != 0:
                debug_log('osascript could not quit the reMarkable app (exit %s): %s'
                          % (result.returncode, (result.stderr or '').strip()))
        else:
            for name in _PROCESS_NAMES:
                subprocess.run(['pkill', '-x', name], capture_output=True, timeout=10)
    except Exception:
        debug_log('could not ask the reMarkable app to quit', True)
        return False

    deadline = clock() + timeout
    while True:
        if not is_remarkable_app_running():
            return True
        if clock() >= deadline:
            debug_log('the reMarkable app was still running %s seconds after '
                      'it was asked to quit' % timeout)
            return False
        sleep(poll)


def windows_executable_candidates(env=None, registry_path=None):
    """Places reMarkable.exe may be installed on Windows, best first.

    %APPDATA%\\remarkable is the app's data folder and holds no executable, so
    it is not a candidate.
    """
    env = os.environ if env is None else env
    candidates = []
    for variable in ('ProgramFiles', 'ProgramFiles(x86)', 'ProgramW6432'):
        base = env.get(variable)
        if base:
            candidates.append(ntpath.join(base, 'reMarkable', 'reMarkable.exe'))
    if registry_path:
        candidates.append(registry_path)
    seen = set()
    return [c for c in candidates if not (c.lower() in seen or seen.add(c.lower()))]


def _registered_windows_executable():
    """The path Windows has registered for reMarkable.exe, or ''."""
    try:
        import winreg
        key_path = r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\reMarkable.exe'
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, key_path) as key:
                    return winreg.QueryValueEx(key, '')[0]
            except OSError:
                continue
    except Exception:
        debug_log('could not read the reMarkable registry entry', True)
    return ''


def start_remarkable_app():
    """
    Start the reMarkable desktop app.

    Returns:
        bool: True only if the app was launched
    """
    try:
        platform = _platform()
        if platform == 'windows':
            candidates = windows_executable_candidates(
                registry_path=_registered_windows_executable())
            for exe in candidates:
                if os.path.exists(exe):
                    subprocess.Popen([exe], start_new_session=True)
                    return True
            debug_log('reMarkable.exe not found; looked in: ' + ', '.join(candidates))
            return False
        elif platform == 'mac':
            result = subprocess.run(
                ['open', '-a', 'reMarkable'],
                capture_output=True, text=True, timeout=10
            )
            if result.returncode != 0:
                debug_log('open -a reMarkable failed (exit %s): %s'
                          % (result.returncode, (result.stderr or '').strip()))
            return result.returncode == 0
        else:  # Linux
            subprocess.Popen(
                ['remarkable'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True
            )
            return True
    except Exception:
        debug_log('could not start the reMarkable app', True)
    return False
