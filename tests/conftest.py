"""Fixtures for testing the plugin without calibre.

Calibre imports the plugin folder as calibre_plugins.remarkable_sync. The tests
make that name point at the folder, so the plugin's modules import one another
under the names they have in calibre, and a monkeypatch of one module is seen
by every module that uses it.

Calibre is not installed where these tests run. Modules import calibre and Qt
only inside functions, except ui.py, config.py and cloud_ui.py: those load by
file path, with stand-ins registered first (see test_ui.py, test_config.py and
test_cloud_ui.py).
"""
import importlib
import importlib.util
import json
import re
import sys
import types
from pathlib import Path

import pytest

if 'calibre' not in sys.modules:
    _customize = types.ModuleType('calibre.customize')
    _customize.InterfaceActionBase = object
    _calibre = types.ModuleType('calibre')
    _calibre.customize = _customize
    sys.modules['calibre'] = _calibre
    sys.modules['calibre.customize'] = _customize

PLUGIN_DIR = Path(__file__).resolve().parent.parent
PACKAGE = 'calibre_plugins.remarkable_sync'

# The ten conversion settings for a Paper Pro Move with the plugin's defaults.
# Typed here, not read from config.py, so the worker tests need no calibre.
CONVERSION_SETTINGS = {
    'device_type': 'rmpp_move',
    'font_family': '',
    'font_size': 24.0,
    'line_height': 125,
    'margin_left': 15,
    'margin_right': 15,
    'margin_top': 45,
    'margin_bottom': 35,
    'footer_template': '',
    'auto_convert': True,
}


def _alias_plugin_package():
    """Make calibre's import name for the plugin folder resolve to the folder."""
    if PACKAGE in sys.modules:
        return
    parent = types.ModuleType('calibre_plugins')
    parent.__path__ = []
    package = types.ModuleType(PACKAGE)
    package.__path__ = [str(PLUGIN_DIR)]
    parent.remarkable_sync = package
    sys.modules['calibre_plugins'] = parent
    sys.modules[PACKAGE] = package


_alias_plugin_package()


def load_plugin_module(name):
    """Load a plugin module by file path as a new module object.

    Used for ui.py and config.py, which need calibre or Qt stand-ins that a
    test registers before loading them. Their sibling imports still resolve
    through the package alias.
    """
    spec = importlib.util.spec_from_file_location(
        f'remarkable_sync_under_test_{name}', PLUGIN_DIR / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def plugin_module(name):
    """A plugin module under its calibre name, shared by every test."""
    return importlib.import_module(f'{PACKAGE}.{name}')


def make_pdf(path, pages, unused_page_objects=0):
    """Write a valid PDF with *pages* blank pages and a correct xref table.

    *unused_page_objects* adds page objects the page tree does not list, as in
    examples/the-time-machine.pdf, where a byte search finds one page more
    than the document has.
    """
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [%s] /Count %d >>' % (
            b' '.join(b'%d 0 R' % (3 + i) for i in range(pages)), pages),
    ]
    objects += [b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>'] * (pages + unused_page_objects)
    out = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b'%d 0 obj\n%s\nendobj\n' % (number, body)
    xref = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1)
    for offset in offsets:
        out += b'%010d 00000 n \n' % offset
    out += b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (
        len(objects) + 1, xref)
    Path(path).write_bytes(bytes(out))
    return Path(path)


class FakePDFDoc:
    """Stand-in for calibre's podofo PDFDoc: opens a file and reports the /Count
    of its page tree, which is what podofo's page_count() answers."""

    def __init__(self):
        self._count = None

    def open(self, path):
        data = Path(path).read_bytes()
        match = re.search(rb'/Type\s*/Pages\b[^>]*?/Count\s+(\d+)', data)
        if not match:
            raise ValueError('not a PDF with a page tree: %s' % path)
        self._count = int(match.group(1))

    def page_count(self):
        return self._count


class FakePodofo:
    PDFDoc = FakePDFDoc


@pytest.fixture(scope='session')
def desktop_module():
    return plugin_module('desktop')


@pytest.fixture(scope='session')
def app_module():
    return plugin_module('app')


@pytest.fixture(scope='session')
def worker_module():
    return plugin_module('worker')


@pytest.fixture(scope='session')
def convert_module():
    return plugin_module('convert')


@pytest.fixture(scope='session')
def cloud_module():
    return plugin_module('cloud')


@pytest.fixture(scope='session')
def util_module():
    return plugin_module('util')


@pytest.fixture(autouse=True)
def podofo(monkeypatch, desktop_module):
    """Calibre is not installed where these tests run; stand in for podofo."""
    monkeypatch.setattr(desktop_module, '_get_podofo', lambda: FakePodofo)


@pytest.fixture
def logged(capsys):
    """Lines the plugin wrote to calibre's debug log.

    Without calibre the log goes to stderr, so this returns the text written
    since the last call.
    """
    return lambda: capsys.readouterr().err


@pytest.fixture
def desktop(tmp_path, monkeypatch, desktop_module):
    """A scratch reMarkable desktop folder that the module reads and writes."""
    folder = tmp_path / 'desktop'
    folder.mkdir()
    monkeypatch.setattr(desktop_module, 'get_remarkable_path', lambda: folder)
    return folder


@pytest.fixture
def add_metadata(desktop):
    def add(uuid, **fields):
        (desktop / f'{uuid}.metadata').write_text(json.dumps(fields))
    return add


@pytest.fixture
def pdf_factory(tmp_path):
    def factory(pages, name='book.pdf', unused_page_objects=0):
        return make_pdf(tmp_path / name, pages, unused_page_objects)
    return factory
