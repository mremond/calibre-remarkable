"""Tests for cloud_ui.py, the cloud part of the settings dialog, with stand-ins for Qt and calibre.

Intent for every test: pairing, dissociating and the folder picker work from the settings
dialog as the approved plan describes (the code is handed over once and cleared, Dissociate
asks first and deletes only the plugin's own file, the picker keeps the saved folder).
The stand-in QThread runs its job when started, so a step finishes inside the call.
"""
import sys
import types
from unittest.mock import MagicMock

import pytest

from conftest import load_plugin_module


class Anything:
    """A widget: unknown methods do nothing, and connect() on a signal calls nothing until fired."""

    def __init__(self, *args, **kwargs):
        pass

    def __getattr__(self, name):
        return MagicMock()


class Line(Anything):
    EchoMode = types.SimpleNamespace(Password=1)

    def __init__(self, *args, **kwargs):
        self._text = ''

    def text(self):
        return self._text

    def setText(self, text):
        self._text = text

    def clear(self):
        self._text = ''


class Button(Anything):
    def __init__(self, *args, **kwargs):
        self.enabled = True
        self.handler = None
        self.clicked = types.SimpleNamespace(connect=self._connect)

    def _connect(self, handler):
        self.handler = handler

    def setEnabled(self, value):
        self.enabled = value


class Label(Anything):
    def __init__(self, *args, **kwargs):
        self.shown = ''

    def setText(self, text):
        self.shown = text


class Combo(Anything):
    def __init__(self, *args, **kwargs):
        self.items = []
        self.index = 0

    def addItem(self, text, data=None):
        self.items.append((text, data))

    def clear(self):
        self.items = []

    def findData(self, data):
        return next((i for i, (_, d) in enumerate(self.items) if d == data), -1)

    def count(self):
        return len(self.items)

    def setCurrentIndex(self, index):
        self.index = index

    def currentData(self):
        return self.items[self.index][1] if self.items else None


class Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in self.slots:
            slot(*args)


class SignalDescriptor:
    def __set_name__(self, owner, name):
        self.name = '_sig_' + name

    def __get__(self, instance, owner=None):
        return instance.__dict__.setdefault(self.name, Signal())


class Thread:
    def __init__(self):
        pass

    def start(self):
        self.run()


@pytest.fixture
def cloud_ui(monkeypatch, cloud_module):
    qt = types.ModuleType('qt.core')
    for name in ('QGroupBox', 'QHBoxLayout', 'QVBoxLayout', 'QDesktopServices', 'QUrl'):
        setattr(qt, name, Anything)
    qt.QLabel, qt.QLineEdit, qt.QPushButton, qt.QComboBox = Label, Line, Button, Combo
    qt.QThread = Thread
    qt.pyqtSignal = lambda *types_: SignalDescriptor()
    qt.QMessageBox = types.SimpleNamespace(
        StandardButton=types.SimpleNamespace(Yes='yes', No='no'),
        question=lambda *a: qt.QMessageBox.answer)
    qt.QMessageBox.answer = 'yes'
    shown = []
    gui2 = types.SimpleNamespace(
        error_dialog=lambda parent, title, text, show: shown.append(('error', text)),
        info_dialog=lambda parent, title, text, show: shown.append(('info', text)))
    config = types.SimpleNamespace(prefs={'rmapi_path': '', 'cloud_folder': '/Livres'})
    for name, module in {'qt.core': qt, 'calibre.gui2': gui2,
                         'calibre_plugins.remarkable_sync.config': config}.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setitem(sys.modules, 'calibre_plugins.remarkable_sync.cloud', cloud_module)
    module = load_plugin_module('cloud_ui')
    module.shown = shown
    module.qt = qt
    return module


class RecordingClient:
    def __init__(self, error=None, folders=()):
        self.error = error
        self.folders = list(folders)
        self.paired_with = []

    def pair(self, code):
        if self.error:
            raise self.error
        self.paired_with.append(code)

    def list_folders(self):
        return self.folders


class TestPairing:
    def settings(self, cloud_ui, monkeypatch, cloud_module, client):
        monkeypatch.setattr(cloud_module, 'make_client', lambda path, require_paired=True: client)
        monkeypatch.setattr(cloud_module, 'status', lambda path: {
            'program': '/rmapi', 'source': 'installed', 'problem': None, 'paired': False})
        widget = cloud_ui.CloudSettings()
        widget.code.setText('cktmofvl')
        return widget

    def test_the_code_is_handed_over_once_and_cleared_from_the_field(self, cloud_ui, cloud_module, monkeypatch):
        client = RecordingClient()
        widget = self.settings(cloud_ui, monkeypatch, cloud_module, client)

        widget.pair()

        assert client.paired_with == ['cktmofvl']
        assert widget.code.text() == ''

    def test_a_refused_code_shows_the_message_and_clears_the_field(self, cloud_ui, cloud_module, monkeypatch):
        client = RecordingClient(error=cloud_module.CloudError('bad_code', 'Code refused.'))
        widget = self.settings(cloud_ui, monkeypatch, cloud_module, client)

        widget.pair()

        assert ('error', 'Code refused.') in cloud_ui.shown
        assert widget.code.text() == ''
        assert all(button.enabled for button in widget._buttons() if button is not widget.dissociate_button)

    def test_dissociate_deletes_only_after_the_person_agrees(self, cloud_ui, cloud_module, monkeypatch):
        deleted = []
        monkeypatch.setattr(cloud_module, 'unpair', lambda path: deleted.append(path))
        monkeypatch.setattr(cloud_module, 'config_file_path', lambda: '/cfg/rmapi.conf')
        widget = self.settings(cloud_ui, monkeypatch, cloud_module, RecordingClient())

        cloud_ui.qt.QMessageBox.answer = 'no'
        widget.dissociate()
        assert deleted == []

        cloud_ui.qt.QMessageBox.answer = 'yes'
        widget.dissociate()
        assert deleted == ['/cfg/rmapi.conf']


class TestFolderPicker:
    def widget(self, cloud_ui, cloud_module, monkeypatch, folders):
        client = RecordingClient(folders=folders)
        monkeypatch.setattr(cloud_module, 'make_client', lambda path, require_paired=True: client)
        monkeypatch.setattr(cloud_module, 'status', lambda path: {
            'program': '/rmapi', 'source': 'installed', 'problem': None, 'paired': True})
        return cloud_ui.CloudSettings()

    FOLDERS = [{'uuid': 'a', 'name': 'Livres', 'path': '/Livres'},
               {'uuid': 'b', 'name': 'SF', 'path': '/Livres/SF'}]

    def test_the_saved_folder_stays_selected_after_a_refresh(self, cloud_ui, cloud_module, monkeypatch):
        widget = self.widget(cloud_ui, cloud_module, monkeypatch, self.FOLDERS)

        widget.refresh_folders()

        assert [path for _, path in widget.folder_combo.items] == ['/', '/Livres', '/Livres/SF']
        assert widget.folder_combo.currentData() == '/Livres'

    def test_a_saved_folder_missing_from_the_cloud_is_kept_not_silently_changed(
            self, cloud_ui, cloud_module, monkeypatch):
        widget = self.widget(cloud_ui, cloud_module, monkeypatch, [])

        widget.refresh_folders()

        assert widget.folder_combo.currentData() == '/Livres'

    def test_save_writes_the_folder_and_the_rmapi_path(self, cloud_ui, cloud_module, monkeypatch):
        widget = self.widget(cloud_ui, cloud_module, monkeypatch, self.FOLDERS)
        widget.refresh_folders()
        widget.folder_combo.setCurrentIndex(2)
        widget.rmapi_path.setText('  /opt/rmapi  ')

        widget.save_settings()

        assert cloud_ui.prefs['cloud_folder'] == '/Livres/SF'
        assert cloud_ui.prefs['rmapi_path'] == '/opt/rmapi'
