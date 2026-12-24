"""Fixtures for testing the plugin without calibre.

The plugin folder is not an importable package (its import name only exists
inside calibre), so modules are loaded by file path. remarkable.py and
worker.py import only the standard library at top level and need no stub.

The plugin folder has an __init__.py, so pytest treats it as a package and
imports that file during collection. It imports calibre.customize at top
level, hence the one stub below. Any other module that imports calibre or Qt at
top level (ui.py, config.py) needs its stub registered the same way before it
is loaded.
"""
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


def load_plugin_module(name):
    spec = importlib.util.spec_from_file_location(
        f'remarkable_sync_under_test_{name}', PLUGIN_DIR / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


@pytest.fixture(autouse=True)
def podofo(monkeypatch, remarkable_module):
    """Calibre is not installed where these tests run; stand in for podofo."""
    monkeypatch.setattr(remarkable_module, '_get_podofo', lambda: FakePodofo)


@pytest.fixture
def logged(monkeypatch, remarkable_module):
    """Messages written to calibre's debug log by remarkable.py."""
    messages = []
    monkeypatch.setattr(remarkable_module, 'debug_log',
                        lambda message, with_traceback=False: messages.append(message))
    return messages


@pytest.fixture(scope='session')
def remarkable_module():
    return load_plugin_module('remarkable')


@pytest.fixture(scope='session')
def worker_module():
    return load_plugin_module('worker')


@pytest.fixture
def desktop(tmp_path, monkeypatch, remarkable_module):
    """A scratch reMarkable desktop folder that the module reads and writes."""
    folder = tmp_path / 'desktop'
    folder.mkdir()
    monkeypatch.setattr(remarkable_module, 'get_remarkable_path', lambda: folder)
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
