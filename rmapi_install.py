#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Installing rmapi, the program that talks to the reMarkable cloud.

The plugin downloads one pinned release of rmapi (ddvk fork, AGPL-3.0, run as a
separate program) from its GitHub release page. Two digests are pinned per
platform: the archive's, checked before anything is unpacked, and the program's,
checked again by cloud.Rmapi before every launch. A file with another digest is never run.
"""

import hashlib
import hmac
import io
import os
import platform
import sys
import tarfile
import urllib.request
import zipfile

from calibre_plugins.remarkable_sync.util import debug_log

RMAPI_VERSION = 'v0.0.35'
RELEASE_URL = 'https://github.com/ddvk/rmapi/releases/download/' + RMAPI_VERSION

# Largest archive accepted; the real ones are about 10 MB.
MAX_ARCHIVE_BYTES = 40 * 1024 * 1024
DOWNLOAD_TIMEOUT_SECONDS = 60

# platform key -> (archive name, archive SHA-256, member name, program SHA-256).
# The archive digests are the ones GitHub publishes for the v0.0.35 release.
PINS = {
    'linux-amd64': (
        'rmapi-linux-amd64.tar.gz',
        '117616151d11937446ead6972b0934f97155443087f8406141db38fd1ac8fb25',
        'rmapi',
        '330411631afdbc2a8ab9427f89e19725cd7421e20980612b41398b563fb0103f'),
    'linux-arm64': (
        'rmapi-linux-arm64.tar.gz',
        '645c170d8119b4dcb652cf79612e362fcb032dc0e5869ff520eec1324da39637',
        'rmapi',
        '544da553a210051e5d0ade2bd24d16c30fa6fa7236215b460c6b7f6d62ec3029'),
    'macos-arm64': (
        'rmapi-macos-arm64.zip',
        'fb55b6c782b83dc0ccbb236359d738727c4c600378feae920fcab505862f624a',
        'rmapi',
        '20087d76e744d69b18e6994ca7c70fb55d2a4c2ebc9c37248cbd842535478edf'),
    'macos-intel': (
        'rmapi-macos-intel.zip',
        '1afc2c4d73ddde60e22e0ff8d2bc737450dfcaeaa723eb6a3b863ac96cb2102c',
        'rmapi',
        '41cc54d4f32eb53b2cc7638a86a15255d8e2587fbbda8f6b084bb72661743a29'),
    'win-arm64': (
        'rmapi-win-arm64.zip',
        'a8c540f72a17228b2a5027d8c26332db9718de3d049742788c0cdd9e30d20268',
        'rmapi.exe',
        '2e34ef4cbfbcf5416bb4738eea9f8cc2c6acfdb78aa6dce9e099593be14e0919'),
    'win64': (
        'rmapi-win64.zip',
        'f8132c68044f054b2cca14c30d4525ea0fd78b2af175998d2aad5b3c8afcb05b',
        'rmapi.exe',
        'b7beef79e9f40a239e72bd306f4e9b4b111a6a382f29beb95608ea826094082b'),
}


class InstallError(Exception):
    """An install failed. *kind* is 'platform', 'download', 'digest' or 'archive'."""

    def __init__(self, kind, message):
        Exception.__init__(self, message)
        self.kind = kind


def platform_key(system=None, machine=None):
    """The PINS key for this computer, or None when no release matches."""
    system = (system or sys.platform).lower()
    machine = (machine or platform.machine()).lower()
    arm = machine in ('arm64', 'aarch64')
    x64 = machine in ('x86_64', 'amd64')
    if system.startswith('darwin'):
        return 'macos-arm64' if arm else 'macos-intel' if x64 else None
    if system.startswith('linux'):
        return 'linux-arm64' if arm else 'linux-amd64' if x64 else None
    if system.startswith('win'):
        return 'win-arm64' if arm else 'win64' if x64 else None
    return None


def program_name(key):
    return PINS[key][2]


def install_path(install_dir, key):
    """Where the pinned program for *key* lives under *install_dir*."""
    return os.path.join(install_dir, RMAPI_VERSION, program_name(key))


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _same_digest(actual, expected):
    return hmac.compare_digest(actual.lower(), expected.lower())


def installed_program(install_dir, key):
    """The installed program's path when it is there and has the pinned digest.

    Returns (path, state) where state is 'ok', 'missing' or 'changed'; path is
    only set for 'ok', so a caller cannot run a file whose digest differs.
    """
    path = install_path(install_dir, key)
    if not os.path.isfile(path):
        return (None, 'missing')
    if not _same_digest(file_sha256(path), PINS[key][3]):
        return (None, 'changed')
    return (path, 'ok')


def _download(url, opener, timeout):
    """The bytes at *url*, at most MAX_ARCHIVE_BYTES of them."""
    try:
        with opener(url, timeout=timeout) as response:
            data = response.read(MAX_ARCHIVE_BYTES + 1)
    except Exception as e:
        debug_log('rmapi download failed: %s' % type(e).__name__)
        raise InstallError('download', 'Could not download rmapi from GitHub. '
                           'Check your internet connection and try again.')
    if len(data) > MAX_ARCHIVE_BYTES:
        raise InstallError('download', 'The rmapi download is larger than expected '
                           'and was discarded.')
    return data


def _member_bytes(data, archive_name, member):
    """The bytes of *member* in the archive; it is read by name and never extracted
    to a path taken from the archive."""
    try:
        if archive_name.endswith('.zip'):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                return z.read(member)
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as t:
            f = t.extractfile(member)
            if f is None:
                raise KeyError(member)
            return f.read()
    except (KeyError, OSError, tarfile.TarError, zipfile.BadZipFile):
        raise InstallError('archive', 'The rmapi archive does not hold the expected '
                           'program and was discarded.')


def install(install_dir, key=None, base_url=RELEASE_URL, opener=None):
    """Download, check and install the pinned rmapi; return the program's path.

    The archive is checked against its pinned SHA-256 before it is opened, and
    the program inside it against its own before it is written. The program is
    written under a temporary name and renamed, so a failed install leaves no
    runnable partial file. *base_url* and *opener* exist for tests, which serve
    archives from a local server.
    """
    key = key or platform_key()
    if key is None or key not in PINS:
        raise InstallError('platform', 'No rmapi release exists for this computer. '
                           'Install rmapi yourself and set its path in the settings.')
    archive_name, archive_digest, member, program_digest = PINS[key]
    opener = opener or urllib.request.urlopen

    data = _download(base_url.rstrip('/') + '/' + archive_name, opener, DOWNLOAD_TIMEOUT_SECONDS)
    if not _same_digest(hashlib.sha256(data).hexdigest(), archive_digest):
        raise InstallError('digest', 'The downloaded rmapi does not match the SHA-256 '
                           'this plugin expects. It was discarded and not run.')
    program = _member_bytes(data, archive_name, member)
    if not _same_digest(hashlib.sha256(program).hexdigest(), program_digest):
        raise InstallError('digest', 'The rmapi program inside the download does not '
                           'match the SHA-256 this plugin expects. It was discarded and not run.')

    final = install_path(install_dir, key)
    os.makedirs(os.path.dirname(final), exist_ok=True)
    temporary = final + '.part'
    try:
        with open(temporary, 'wb') as f:
            f.write(program)
        os.chmod(temporary, 0o755)
        os.replace(temporary, final)
    except OSError as e:
        debug_log('could not write rmapi: %s' % type(e).__name__)
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise InstallError('download', 'Could not save rmapi in the Calibre configuration folder.')
    return final
