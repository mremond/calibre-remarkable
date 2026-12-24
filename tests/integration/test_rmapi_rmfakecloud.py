"""The cloud destination against a real rmapi and a real rmfakecloud.

rmapi is installed by the plugin's own installer, which checks the pinned
SHA-256. rmfakecloud runs on 127.0.0.1 with HASH_SCHEMA_VERSION=4, and
RMAPI_HOST sends every rmapi request there: nothing reaches reMarkable's
servers. The tests are skipped unless RMFAKECLOUD_BIN names the rmfakecloud
program; CI sets it (see .github/workflows/ci.yml).

Intent: the approved plan for the cloud destination (pairing, nested folders,
id for the UUID column, replace keeping the id, folder list).
"""
import json
import os
import socket
import subprocess
import time
import urllib.request
import zipfile
from pathlib import Path

import pytest

from conftest import make_pdf, plugin_module

RMFAKECLOUD_BIN = os.environ.get('RMFAKECLOUD_BIN')
# Where the release archives are served from; unset means GitHub, which CI uses.
RELEASE_BASE_URL = os.environ.get('RMAPI_BASE_URL')

pytestmark = pytest.mark.skipif(not RMFAKECLOUD_BIN, reason='RMFAKECLOUD_BIN is not set')

NAME = 'Wells-1 La Machine à explorer le temps - H. G. Wells'


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def http(method, url, body=None, token=None):
    request = urllib.request.Request(url, method=method)
    if body is not None:
        request.data = json.dumps(body).encode()
        request.add_header('Content-Type', 'application/json')
    if token:
        request.add_header('Authorization', 'Bearer ' + token)
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.read().decode()


class FakeCloud:
    def __init__(self, tmp_path):
        self.port = free_port()
        self.url = 'http://127.0.0.1:%d' % self.port
        data = tmp_path / 'cloud-data'
        data.mkdir()
        env = dict(os.environ, DATADIR=str(data), PORT=str(self.port), STORAGE_URL=self.url,
                   JWT_SECRET_KEY='integration-test-secret', HASH_SCHEMA_VERSION='4',
                   LOGLEVEL='warn')
        subprocess.run([RMFAKECLOUD_BIN, 'setuser', '-u', 'tester', '-p', 'test-password', '-a'],
                       env=env, check=True, capture_output=True, timeout=30)
        self.process = subprocess.Popen([RMFAKECLOUD_BIN], env=env, cwd=str(tmp_path),
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                with socket.create_connection(('127.0.0.1', self.port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError('rmfakecloud did not start')
        self.token = http('POST', self.url + '/ui/api/login',
                          {'email': 'tester', 'password': 'test-password'})

    def new_code(self):
        return json.loads(http('GET', self.url + '/ui/api/newcode', token=self.token))

    def stop(self):
        self.process.terminate()
        self.process.wait(timeout=10)


@pytest.fixture(scope='session')
def rmapi_program(tmp_path_factory):
    """The pinned rmapi, installed by the plugin's installer."""
    install = plugin_module('rmapi_install')
    directory = str(tmp_path_factory.mktemp('rmapi-install'))
    kwargs = {'base_url': RELEASE_BASE_URL} if RELEASE_BASE_URL else {}
    path = install.install(directory, **kwargs)
    return path


@pytest.fixture
def fakecloud(tmp_path):
    cloud = FakeCloud(tmp_path)
    yield cloud
    cloud.stop()


@pytest.fixture
def client(fakecloud, rmapi_program, tmp_path):
    cloud = plugin_module('cloud')
    return cloud.Rmapi(rmapi_program, str(tmp_path / 'config' / 'rmapi.conf'),
                       extra_env={'RMAPI_HOST': fakecloud.url, 'HASH_SCHEMA_VERSION': '4'})


@pytest.fixture
def paired(client, fakecloud):
    client.pair(fakecloud.new_code())
    return client


def download(client, remote, directory):
    """The PDF of a document, read back from the cloud with rmapi get."""
    env = dict(os.environ, RMAPI_CONFIG=client.config_file, **client.extra_env)
    subprocess.run([client.program, '-ni', 'get', remote], cwd=str(directory), env=env,
                   check=True, capture_output=True, timeout=60)
    archive = next(Path(directory).iterdir())
    with zipfile.ZipFile(archive) as z:
        pdf = next(n for n in z.namelist() if n.endswith('.pdf'))
        return z.read(pdf)


def test_installed_rmapi_is_the_pinned_version(rmapi_program):
    install = plugin_module('rmapi_install')

    out = subprocess.run([rmapi_program, 'version'], capture_output=True, text=True, timeout=30).stdout

    assert out.strip() == install.RMAPI_VERSION


def test_pairing_writes_a_private_file_and_dissociating_removes_it(client, fakecloud):
    cloud = plugin_module('cloud')

    client.pair(fakecloud.new_code())

    assert cloud.is_paired(client.config_file)
    if os.name != 'nt':
        assert os.stat(client.config_file).st_mode & 0o777 == 0o600
    assert client.list_folders() == []
    cloud.unpair(client.config_file)
    assert not os.path.exists(client.config_file)
    with pytest.raises(cloud.CloudError) as raised:
        client.list_folders()
    assert raised.value.kind == 'unpaired'


def test_a_code_the_cloud_does_not_know_leaves_no_connection(client):
    cloud = plugin_module('cloud')

    with pytest.raises(cloud.CloudError) as raised:
        client.pair('abcdefgh')

    assert raised.value.kind == 'bad_code'
    assert not os.path.exists(client.config_file)


def test_send_creates_the_missing_folders_and_returns_the_document_id(paired, tmp_path):
    pdf = make_pdf(tmp_path / 'book.pdf', 3)

    uuid = paired.send_document(str(pdf), NAME, '/Livres/Science-fiction')

    paths = [f['path'] for f in paired.list_folders()]
    assert paths == ['/Livres', '/Livres/Science-fiction']
    assert paired.find_document(NAME, '/Livres/Science-fiction')['uuid'] == uuid
    (tmp_path / 'got').mkdir()
    assert download(paired, '/Livres/Science-fiction/' + NAME, tmp_path / 'got') == pdf.read_bytes()


def test_a_second_send_is_refused_and_replacing_keeps_the_document_id(paired, tmp_path):
    cloud = plugin_module('cloud')
    first = make_pdf(tmp_path / 'first.pdf', 3)
    second = make_pdf(tmp_path / 'second.pdf', 2)
    uuid = paired.send_document(str(first), NAME, '/Livres')

    with pytest.raises(cloud.CloudError) as raised:
        paired.send_document(str(second), NAME, '/Livres')
    assert raised.value.kind == 'exists'
    replaced = paired.send_document(str(second), NAME, '/Livres', replace=True)

    assert replaced == uuid
    (tmp_path / 'got').mkdir()
    assert download(paired, '/Livres/' + NAME, tmp_path / 'got') == second.read_bytes()


def test_folder_list_leaves_out_the_trash_and_what_is_in_it(paired):
    program, env = paired.program, dict(os.environ, RMAPI_CONFIG=paired.config_file, **paired.extra_env)

    def rmapi(*args):
        subprocess.run([program, '-ni'] + list(args), env=env, check=True,
                       capture_output=True, timeout=60)

    paired.ensure_folder('/Mes Livres')
    rmapi('mkdir', '/Vieux')
    rmapi('mkdir', '/Vieux/Archive')
    rmapi('mv', '/Vieux', '/trash')

    assert [f['path'] for f in paired.list_folders()] == ['/Mes Livres']
