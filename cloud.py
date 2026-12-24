#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
The reMarkable cloud, through rmapi (the ddvk fork) run as a separate program.

This module is the only code that starts rmapi or reads its output. It uses a
connection file of its own (RMAPI_CONFIG), never the one rmapi keeps in the
user's home, and it never passes --force or removes anything: it adds folders
and documents, and replaces the PDF of a document it is asked to replace.
Installing rmapi is in rmapi_install.py.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile

from calibre_plugins.remarkable_sync import rmapi_install
from calibre_plugins.remarkable_sync.util import debug_log, remove_dir

DEFAULT_TIMEOUT_SECONDS = 60
UPLOAD_TIMEOUT_SECONDS = 300
PAIRING_TIMEOUT_SECONDS = 60

# The page rmapi v0.0.35 names in its own pairing prompt.
CONNECT_URL = 'https://my.remarkable.com/device/browser/connect'

# Arguments the plugin never passes to rmapi: nothing is overwritten or deleted.
_FORBIDDEN_ARGUMENTS = ('--force', '-f', 'rm', 'rmdir')

_CODE_PATTERN = re.compile(r'^[A-Za-z0-9]{8}$')

_WINDOWS_NO_CONSOLE = 0x08000000


class CloudError(Exception):
    """A cloud step failed; str() is the message shown to the user.

    *kind* is one of: absent, cannot_run, digest, unpaired, bad_code,
    rate_limited, refused, network, timeout, exists, missing, conflict, failed.
    """

    def __init__(self, kind, message):
        Exception.__init__(self, message)
        self.kind = kind


_USE_DESKTOP = 'The desktop app destination still works meanwhile.'

# (kind, pattern on rmapi's output, message). The patterns are rmapi v0.0.35's
# own error texts; the first match wins. rmapi wraps any failure of a pairing or
# token step in "failed to create a new device token" or "failed to create user
# token", so what caused it (network, HTTP 429, another status) is checked
# first and the wrapper texts last.
_FAILURES = [
    ('network', r'dial tcp|no such host|i/o timeout|connection refused|connection reset|TLS handshake',
     'Could not reach the reMarkable cloud. Check your internet connection.'),
    ('rate_limited', r'status 429',
     'reMarkable is limiting requests (HTTP 429). Wait a few minutes and try again.'),
    ('refused', r'request failed with status \d+',
     'The reMarkable cloud refused the request. Its protocol may have changed, '
     'which this version of the plugin does not know yet. ' + _USE_DESKTOP),
    ('bad_code', r'failed to create a new device token',
     'reMarkable did not accept the pairing code. Codes expire within minutes: '
     'get a new one at my.remarkable.com/device/browser/connect and pair again.'),
    ('unpaired', r'missing token|401 Unauthorized|failed to create user token',
     'The reMarkable pairing has expired or was removed. Open the plugin settings '
     'and pair again with a new code.'),
    ('exists', r'entry already exists',
     'A document with this name already exists in that folder.'),
    ('missing', r"file doesn't exist|directory doesn't exist",
     'That reMarkable folder or document does not exist.'),
]


def classify_failure(output, returncode):
    """The CloudError for a failed rmapi run. *output* is not kept or logged."""
    for kind, pattern, message in _FAILURES:
        if re.search(pattern, output):
            return CloudError(kind, message)
    return CloudError('failed', 'rmapi failed (exit code %s). Try again, or use the '
                      'desktop app destination.' % returncode)


def cloud_dir():
    """The plugin's own folder inside calibre's configuration folder."""
    from calibre.constants import config_dir
    return os.path.join(config_dir, 'plugins', 'remarkable_sync_cloud')


def config_file_path(directory=None):
    return os.path.join(directory or cloud_dir(), 'rmapi.conf')


def install_dir(directory=None):
    return os.path.join(directory or cloud_dir(), 'rmapi')


def resolve_program(rmapi_path, directory, key=None):
    """The rmapi program to run, as (path, source).

    The path in the settings wins and is never replaced by another program when
    it is wrong. Otherwise the downloaded copy is used if its digest is the
    pinned one. Raises CloudError when neither can run.
    """
    if rmapi_path:
        if os.path.isfile(rmapi_path):
            return (rmapi_path, 'setting')
        raise CloudError('absent', 'rmapi was not found at the path in the settings. '
                         'Fix the path, or clear it to use the downloaded copy.')
    key = key or rmapi_install.platform_key()
    if key:
        path, state = rmapi_install.installed_program(install_dir(directory), key)
        if state == 'ok':
            return (path, 'installed')
        if state == 'changed':
            raise CloudError('digest', 'The installed rmapi does not match the SHA-256 '
                             'this plugin expects, so it was not run. Use Install rmapi '
                             'in the settings to install it again.')
    raise CloudError('absent', 'rmapi is not installed. Open the plugin settings and use '
                     'Install rmapi, or set the path of an rmapi you installed.')


def make_client(rmapi_path, directory=None, require_paired=True):
    """An Rmapi for the plugin's settings; raises CloudError when it cannot run.

    With *require_paired*, a plugin that is not paired is refused here, so a send
    does not start rmapi only to have it ask for a code.
    """
    program, source = resolve_program(rmapi_path, directory)
    config_file = config_file_path(directory)
    if require_paired and not is_paired(config_file):
        raise CloudError('unpaired', 'This plugin is not paired with your reMarkable '
                         'account yet. Open the plugin settings and pair it with a code from '
                         'my.remarkable.com/device/browser/connect.')
    pinned = rmapi_install.PINS[rmapi_install.platform_key()][3] if source == 'installed' else None
    return Rmapi(program, config_file, program_sha256=pinned)


def status(rmapi_path, directory=None):
    """What the settings dialog shows: which rmapi would run and whether it is paired.

    Returns {'program': path or None, 'source': 'setting'/'installed'/None,
    'problem': message or None, 'paired': bool}.
    """
    paired = is_paired(config_file_path(directory))
    try:
        program, source = resolve_program(rmapi_path, directory)
    except CloudError as e:
        return {'program': None, 'source': None, 'problem': str(e), 'paired': paired}
    return {'program': program, 'source': source, 'problem': None, 'paired': paired}


def is_paired(config_file):
    """Whether the connection file holds a device token. The token is not read out."""
    try:
        with open(config_file, 'r', encoding='utf-8') as f:
            for line in f:
                name, _, value = line.partition(':')
                if name.strip() == 'devicetoken':
                    return bool(value.strip().strip('"\''))
    except OSError:
        pass
    return False


def unpair(config_file):
    """Delete the connection file. True when there was one."""
    try:
        os.remove(config_file)
        return True
    except FileNotFoundError:
        return False


_FILENAME_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def clean_document_name(name):
    """A document name that is safe as a file name on every platform and in an
    rmapi path: forbidden characters (including "/") become "-"."""
    cleaned = _FILENAME_FORBIDDEN.sub('-', name).strip().strip('.')
    return (cleaned[:150].strip() or 'book')


def normalize_folder(path):
    """'Livres//SF/' -> '/Livres/SF'; the root is '/'."""
    parts = [p for p in (path or '').replace('\\', '/').split('/') if p.strip()]
    return '/' + '/'.join(p.strip() for p in parts)


def parse_folders(output):
    """The folders in `rmapi -json find /` output, as dicts with uuid, name and path.

    Paths are rebuilt from each folder's parent. The trash and everything in it
    is left out: rmapi lists the folders of a trashed folder with a parent that
    is not in the list, so a folder whose chain does not reach the root is dropped.
    """
    try:
        entries = json.loads(output)
        by_id = {e['id']: e for e in entries if e.get('id')}
    except (ValueError, TypeError, KeyError, AttributeError):
        raise CloudError('failed', 'rmapi gave a folder list this plugin cannot read. '
                         'Try again, or use the desktop app destination.')
    folders = []
    for entry in entries:
        if entry.get('type') != 'CollectionType' or entry['id'] in ('', 'trash'):
            continue
        names = [entry['name']]
        parent = entry.get('parent', '')
        seen = {entry['id']}
        while parent:
            if parent == 'trash' or parent in seen or parent not in by_id:
                names = None
                break
            seen.add(parent)
            names.insert(0, by_id[parent]['name'])
            parent = by_id[parent].get('parent', '')
        if names:
            folders.append({'uuid': entry['id'], 'name': entry['name'],
                            'path': '/' + '/'.join(names)})
    return sorted(folders, key=lambda f: f['path'].casefold())


class Rmapi:
    """One rmapi program with one connection file.

    *extra_env* is added to the environment of every run; the tests use it to
    point rmapi at a local server. With *program_sha256*, the program is hashed
    before every launch and a file with another digest is never run.
    """

    def __init__(self, program, config_file, extra_env=None, timeout=DEFAULT_TIMEOUT_SECONDS,
                 program_sha256=None):
        self.program_sha256 = program_sha256
        self.program = program
        self.config_file = config_file
        self.extra_env = dict(extra_env or {})
        self.timeout = timeout

    def _run(self, arguments, stdin_text=None, timeout=None,
             json_output=False, interactive=False):
        """Run rmapi and return its standard output; raise CloudError on failure.

        Without *interactive*, rmapi is told never to ask for a pairing code: on
        a missing token it would otherwise wait on its input.
        """
        for argument in arguments:
            if argument in _FORBIDDEN_ARGUMENTS:
                raise ValueError('the plugin never runs rmapi with %s' % argument)
        if self.program_sha256:
            try:
                same = rmapi_install.file_sha256(self.program).lower() == self.program_sha256.lower()
            except OSError:
                same = False
            if not same:
                raise CloudError('digest', 'The installed rmapi does not match the SHA-256 '
                                 'this plugin expects, so it was not run. Use Install rmapi '
                                 'in the settings to install it again.')
        command = [self.program]
        if not interactive:
            command.append('-ni')
        if json_output:
            command.append('-json')
        command += arguments

        env = dict(os.environ)
        env.update(self.extra_env)
        env['RMAPI_CONFIG'] = self.config_file
        kwargs = {}
        if os.name == 'nt':
            kwargs['creationflags'] = _WINDOWS_NO_CONSOLE
        if stdin_text is None:
            kwargs['stdin'] = subprocess.DEVNULL
        else:
            kwargs['input'] = stdin_text.encode('utf-8')
        try:
            result = subprocess.run(command, env=env, capture_output=True,
                                    timeout=timeout or self.timeout, **kwargs)
        except subprocess.TimeoutExpired:
            debug_log('rmapi %s timed out' % arguments[0])
            raise CloudError('timeout', 'rmapi did not answer in time. Check your internet '
                             'connection and try again.')
        except FileNotFoundError:
            raise CloudError('absent', 'rmapi was not found. Install it from the plugin '
                             'settings or fix its path.')
        except OSError as e:
            debug_log('rmapi could not start: %s' % type(e).__name__)
            raise CloudError('cannot_run', 'rmapi could not be started (%s). On macOS, '
                             'check that the file is executable and not blocked by '
                             'Gatekeeper.' % type(e).__name__)
        text = (result.stdout + b'\n' + result.stderr).decode('utf-8', 'replace')
        if result.returncode != 0:
            error = classify_failure(text, result.returncode)
            debug_log('rmapi %s failed: %s' % (arguments[0], error.kind))
            raise error
        return result.stdout.decode('utf-8', 'replace')

    def pair(self, code):
        """Pair with the one-time code from the connect page.

        The code goes to rmapi on its standard input, never in its arguments or
        environment. rmapi asks again for a code of the wrong length and would
        never stop reading an empty input, so only an 8-character code is sent.
        """
        code = (code or '').strip()
        if not _CODE_PATTERN.match(code):
            raise CloudError('bad_code', 'The pairing code has 8 characters. Copy it from '
                             'my.remarkable.com/device/browser/connect.')
        if is_paired(self.config_file):
            raise CloudError('failed', 'This plugin is already paired. Dissociate first '
                             'to pair with another code.')
        directory = os.path.dirname(self.config_file)
        os.makedirs(directory, mode=0o700, exist_ok=True)
        # rmapi writes its tokens with the mode of an existing file, so the file
        # is created private first.
        fd = os.open(self.config_file, os.O_WRONLY | os.O_CREAT, 0o600)
        os.close(fd)
        try:
            try:
                self._run(['ls'], stdin_text=code + '\n', timeout=max(self.timeout, PAIRING_TIMEOUT_SECONDS),
                          interactive=True)
            except CloudError:
                # rmapi saves the device token before its follow-up listing. When
                # that listing fails the code is already spent and the device is
                # registered, so the file stays and only an unpaired one goes.
                if not is_paired(self.config_file):
                    unpair(self.config_file)
                raise
            if not is_paired(self.config_file):
                unpair(self.config_file)
                raise CloudError('failed', 'rmapi did not save a connection. Try again.')
        finally:
            try:
                os.chmod(self.config_file, 0o600)
            except OSError:
                pass

    def list_folders(self):
        return parse_folders(self._run(['find', '/'], json_output=True))

    def find_document(self, name, folder_path):
        """The document called *name* in the folder as {'uuid', 'name'}, or None."""
        path = _join(folder_path, name)
        try:
            output = self._run(['stat', path], json_output=True)
        except CloudError as e:
            if e.kind == 'missing':
                return None
            raise
        try:
            info = json.loads(output)
            uuid, kind = info['ID'], info['Type']
        except (ValueError, TypeError, KeyError):
            raise CloudError('failed', 'rmapi gave a document description this plugin '
                             'cannot read. Try again.')
        if kind != 'DocumentType':
            raise CloudError('conflict', 'A folder named "%s" already exists there.' % name)
        return {'uuid': uuid, 'name': info.get('Name', name)}

    def ensure_folder(self, folder_path):
        """Create each missing folder of the path; an existing one is left alone."""
        built = ''
        for part in normalize_folder(folder_path).split('/')[1:]:
            built += '/' + part
            self._run(['mkdir', built])

    def send_document(self, pdf_path, name, folder_path, replace=False):
        """Put the PDF in the folder as *name* and return the document's id.

        With *replace*, the PDF of the document already there is replaced and its
        annotations, reading position and id are kept. Otherwise rmapi refuses a
        name that exists, and nothing is overwritten.
        """
        name = clean_document_name(name)
        folder = normalize_folder(folder_path)
        temporary = tempfile.mkdtemp(prefix='remarkable_sync_cloud_')
        try:
            # rmapi names the document after the file, so the file has the name.
            staged = os.path.join(temporary, name + '.pdf')
            shutil.copyfile(pdf_path, staged)
            if replace:
                self._run(['put', '--content-only', staged, folder],
                          timeout=max(self.timeout, UPLOAD_TIMEOUT_SECONDS))
            else:
                self.ensure_folder(folder)
                self._run(['put', staged, folder], timeout=max(self.timeout, UPLOAD_TIMEOUT_SECONDS))
        finally:
            remove_dir(temporary)
        document = self.find_document(name, folder)
        if document is None:
            raise CloudError('failed', 'rmapi did not report an error but the document is '
                             'not in the cloud. Try again.')
        return document['uuid']


def _join(folder_path, name):
    folder = normalize_folder(folder_path)
    return (folder if folder != '/' else '') + '/' + clean_document_name(name)
