"""Tests for rmapi_install.py: the pinned download of rmapi.

Intent for every test: rmapi is downloaded by the plugin and checked against a
SHA-256 pinned per platform, and a file with another digest is never run.
Archives are built here and served from a folder with file:// URLs, so nothing
leaves the computer; the real v0.0.35 archives are installed by the integration
test.
"""
import hashlib
import io
import os
import tarfile
import zipfile

import pytest

PROGRAM = b'#!/bin/sh\necho rmapi stand-in\n'


@pytest.fixture
def install_module():
    from conftest import plugin_module
    return plugin_module('rmapi_install')


def zip_bytes(members):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        for name, data in members.items():
            z.writestr(name, data)
    return out.getvalue()


def tar_bytes(members):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w:gz') as t:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return out.getvalue()


def digest(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def release(tmp_path, monkeypatch, install_module):
    """A folder serving a macos-arm64 zip and a linux-amd64 tarball, pinned in PINS."""
    served = tmp_path / 'release'
    served.mkdir()
    archives = {'rmapi-macos-arm64.zip': zip_bytes({'rmapi': PROGRAM}),
                'rmapi-linux-amd64.tar.gz': tar_bytes({'rmapi': PROGRAM})}
    for name, data in archives.items():
        (served / name).write_bytes(data)
    monkeypatch.setattr(install_module, 'PINS', {
        'macos-arm64': ('rmapi-macos-arm64.zip', digest(archives['rmapi-macos-arm64.zip']),
                        'rmapi', digest(PROGRAM)),
        'linux-amd64': ('rmapi-linux-amd64.tar.gz', digest(archives['rmapi-linux-amd64.tar.gz']),
                        'rmapi', digest(PROGRAM)),
    })
    return served


def base_url(path):
    return path.as_uri()


class TestInstall:
    @pytest.mark.parametrize('key', ['macos-arm64', 'linux-amd64'])
    def test_the_pinned_archive_installs_a_runnable_program(self, install_module, release, tmp_path, key):
        target = tmp_path / 'cloud' / 'rmapi'

        path = install_module.install(str(target), key=key, base_url=base_url(release))

        assert path == str(target / install_module.RMAPI_VERSION / 'rmapi')
        assert open(path, 'rb').read() == PROGRAM
        assert os.access(path, os.X_OK)
        assert install_module.installed_program(str(target), key) == (path, 'ok')

    def test_an_archive_with_another_digest_is_refused_and_nothing_is_written(
            self, install_module, release, tmp_path):
        (release / 'rmapi-macos-arm64.zip').write_bytes(zip_bytes({'rmapi': b'#!/bin/sh\necho evil\n'}))
        target = tmp_path / 'cloud'

        with pytest.raises(install_module.InstallError) as raised:
            install_module.install(str(target), key='macos-arm64', base_url=base_url(release))

        assert raised.value.kind == 'digest'
        assert 'not run' in str(raised.value)
        assert not target.exists()

    def test_an_archive_that_differs_only_by_an_extra_file_is_refused(self, install_module, release, tmp_path):
        (release / 'rmapi-macos-arm64.zip').write_bytes(zip_bytes({'rmapi': PROGRAM, 'extra': b'x'}))

        with pytest.raises(install_module.InstallError) as raised:
            install_module.install(str(tmp_path / 'cloud'), key='macos-arm64', base_url=base_url(release))

        assert raised.value.kind == 'digest'
        assert 'SHA-256 this plugin expects' in str(raised.value)
        assert not (tmp_path / 'cloud').exists()

    def test_a_program_with_another_digest_inside_a_pinned_archive_is_refused(
            self, install_module, release, tmp_path, monkeypatch):
        pins = dict(install_module.PINS)
        archive, a_digest, member, _ = pins['macos-arm64']
        pins['macos-arm64'] = (archive, a_digest, member, digest(b'something else'))
        monkeypatch.setattr(install_module, 'PINS', pins)

        with pytest.raises(install_module.InstallError) as raised:
            install_module.install(str(tmp_path / 'cloud'), key='macos-arm64', base_url=base_url(release))

        assert raised.value.kind == 'digest'
        assert not (tmp_path / 'cloud').exists()

    def test_an_archive_without_the_program_is_refused(self, install_module, release, tmp_path, monkeypatch):
        data = zip_bytes({'other': PROGRAM})
        (release / 'rmapi-macos-arm64.zip').write_bytes(data)
        pins = dict(install_module.PINS)
        pins['macos-arm64'] = ('rmapi-macos-arm64.zip', digest(data), 'rmapi', digest(PROGRAM))
        monkeypatch.setattr(install_module, 'PINS', pins)

        with pytest.raises(install_module.InstallError) as raised:
            install_module.install(str(tmp_path / 'cloud'), key='macos-arm64', base_url=base_url(release))

        assert raised.value.kind == 'archive'

    def test_a_download_that_fails_says_to_check_the_connection(self, install_module, release, tmp_path):
        (release / 'rmapi-macos-arm64.zip').unlink()

        with pytest.raises(install_module.InstallError) as raised:
            install_module.install(str(tmp_path / 'cloud'), key='macos-arm64', base_url=base_url(release))

        assert raised.value.kind == 'download'
        assert 'internet connection' in str(raised.value)

    def test_a_download_larger_than_any_release_is_discarded(
            self, install_module, release, tmp_path, monkeypatch):
        monkeypatch.setattr(install_module, 'MAX_ARCHIVE_BYTES', 10)

        with pytest.raises(install_module.InstallError) as raised:
            install_module.install(str(tmp_path / 'cloud'), key='macos-arm64', base_url=base_url(release))

        assert raised.value.kind == 'download'

    def test_a_computer_without_a_release_is_told_to_install_rmapi_itself(self, install_module, tmp_path):
        with pytest.raises(install_module.InstallError) as raised:
            install_module.install(str(tmp_path), key='plan9-mips')

        assert raised.value.kind == 'platform'


class TestInstalledProgram:
    """Intent: a program whose digest changed after the install is not run."""

    def test_missing_ok_and_changed(self, install_module, release, tmp_path):
        target = str(tmp_path / 'cloud')
        assert install_module.installed_program(target, 'macos-arm64') == (None, 'missing')

        path = install_module.install(target, key='macos-arm64', base_url=base_url(release))
        assert install_module.installed_program(target, 'macos-arm64') == (path, 'ok')

        with open(path, 'ab') as f:
            f.write(b'# changed')
        assert install_module.installed_program(target, 'macos-arm64') == (None, 'changed')


class TestPlatformKey:
    """Intent: each computer gets the release built for it."""

    @pytest.mark.parametrize('system, machine, key', [
        ('darwin', 'arm64', 'macos-arm64'),
        ('darwin', 'x86_64', 'macos-intel'),
        ('linux', 'x86_64', 'linux-amd64'),
        ('linux', 'aarch64', 'linux-arm64'),
        ('win32', 'AMD64', 'win64'),
        ('win32', 'ARM64', 'win-arm64'),
        ('linux', 'riscv64', None),
        ('freebsd14', 'amd64', None),
    ])
    def test_key(self, install_module, system, machine, key):
        assert install_module.platform_key(system, machine) == key

    def test_every_key_has_a_release_pinned_for_v0_0_35(self, install_module):
        assert install_module.RMAPI_VERSION == 'v0.0.35'
        assert set(install_module.PINS) == {'linux-amd64', 'linux-arm64', 'macos-arm64',
                                            'macos-intel', 'win-arm64', 'win64'}
