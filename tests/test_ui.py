"""Tests for ui.py with stand-ins for Qt (qt.core) and calibre.

ui.py is loaded under stubbed modules; the stand-in QThread runs run() inline
and signals record their emissions.
"""
import sys
import types

import pytest

from conftest import CONVERSION_SETTINGS, load_plugin_module


class Signal:
    """Per-instance signal recording what was emitted."""

    def __init__(self):
        self.emitted = []
        self.slots = []

    def emit(self, *args):
        self.emitted.append(args)

    def connect(self, slot):
        self.slots.append(slot)


class SignalDescriptor:
    def __set_name__(self, owner, name):
        self.name = '_signal_' + name

    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        if self.name not in instance.__dict__:
            instance.__dict__[self.name] = Signal()
        return instance.__dict__[self.name]


@pytest.fixture
def ui(monkeypatch, desktop_module, app_module, worker_module, util_module):
    qt = types.ModuleType('qt.core')
    for name in ('QMenu', 'QProgressDialog', 'QMessageBox', 'QFileDialog'):
        setattr(qt, name, type(name, (), {}))
    qt.Qt = types.SimpleNamespace()
    qt.QThread = type('QThread', (), {'__init__': lambda self: None, 'msleep': lambda self, ms: None})
    qt.pyqtSignal = lambda *types_: SignalDescriptor()

    config = types.SimpleNamespace(prefs={'col_rm_uuid': '#rm_uuid'},
                                   conversion_settings=lambda: CONVERSION_SETTINGS)
    stubs = {
        'qt.core': qt,
        'calibre.gui2': types.SimpleNamespace(error_dialog=None, info_dialog=None),
        'calibre.gui2.actions': types.SimpleNamespace(InterfaceAction=object),
        'calibre_plugins': types.ModuleType('calibre_plugins'),
        'calibre_plugins.remarkable_sync': types.ModuleType('calibre_plugins.remarkable_sync'),
        'calibre_plugins.remarkable_sync.config': config,
        'calibre_plugins.remarkable_sync.util': util_module,
        'calibre_plugins.remarkable_sync.desktop': desktop_module,
        'calibre_plugins.remarkable_sync.app': app_module,
        'calibre_plugins.remarkable_sync.worker': worker_module,
    }
    for name, module in stubs.items():
        monkeypatch.setitem(sys.modules, name, module)
    return load_plugin_module('ui')


BOOK = {'book_id': 7, 'title': 'Dune', 'author': 'Frank Herbert', 'format': 'PDF', 'path': 'dune.pdf'}


def send_job(ui):
    """The job of a send run, for the default folder and the test's settings."""
    return lambda runner, index, book: ui._send_book(runner, index, book, '', CONVERSION_SETTINGS)


class TestWorkerRunsAlwaysEmitAllDone:
    """Intent: the worker thread emits all_done even when a step raises."""

    def test_send_run_emits_all_done_after_an_error(self, ui, desktop_module, logged, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError('disk gone')
        monkeypatch.setattr(desktop_module, 'find_existing_document', boom)
        thread = ui.BookRunner([BOOK], send_job(ui), 'send')

        thread.run()

        assert thread.all_done.emitted == [()]
        (success, message, doc_uuid, book_id), = thread.book_finished.emitted
        assert (success, doc_uuid) == (False, None)
        assert 'disk gone' in message
        assert 'the send worker stopped' in logged()

    def test_send_run_emits_all_done_after_a_normal_run(self, ui, desktop_module, worker_module, monkeypatch):
        monkeypatch.setattr(desktop_module, 'find_existing_document', lambda title, folder: None)
        monkeypatch.setattr(worker_module, 'process_single_book',
                            lambda *args, **kwargs: (True, 'sent', 'uuid-1'))
        thread = ui.BookRunner([BOOK], send_job(ui), 'send')

        thread.run()

        assert thread.book_finished.emitted == [(True, 'sent', 'uuid-1', 7)]
        assert thread.all_done.emitted == [()]

    def test_export_run_emits_all_done_after_an_error(self, ui, worker_module, logged, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError('no space')
        monkeypatch.setattr(worker_module, 'export_single_book', boom)
        thread = ui.BookRunner(
            [BOOK], lambda runner, i, book: ui._export_book(runner, i, book, '/out', CONVERSION_SETTINGS),
            'export')

        thread.run()

        assert thread.all_done.emitted == [()]
        assert thread.book_finished.emitted[0][0] is False
        assert 'the export worker stopped' in logged()


class FakeDb:
    def __init__(self, fail):
        self.fail = fail
        self.written = []

    def set_field(self, column, values):
        if self.fail:
            raise OSError('database is locked')
        self.written.append((column, values))


def make_action(ui, db):
    action = ui.ReMarkableSyncAction.__new__(ui.ReMarkableSyncAction)
    action._db = db
    action._success_count = action._error_count = action._skip_count = 0
    action._uuid_save_failures = 0
    action._messages = []
    return action


class TestUuidColumnFailure:
    """Intent: a failed UUID column write is counted and reported."""

    def test_failed_write_is_counted_and_logged(self, ui, logged):
        action = make_action(ui, FakeDb(fail=True))

        action._on_send_book_finished(True, "Successfully sent 'Dune'", 'uuid-1', 7)
        action._on_send_book_finished(True, "Successfully sent 'Emma'", 'uuid-2', 8)

        assert (action._success_count, action._uuid_save_failures) == (2, 2)
        assert 'book 7' in logged()

    def test_successful_write_counts_no_failure(self, ui):
        db = FakeDb(fail=False)
        action = make_action(ui, db)

        action._on_send_book_finished(True, 'sent', 'uuid-1', 7)

        assert db.written == [('#rm_uuid', {7: 'uuid-1'})]
        assert action._uuid_save_failures == 0


class FakeProgress:
    def maximum(self):
        return 1

    def setValue(self, value):
        pass

    def close(self):
        pass


class TestRestartMessage:
    """Intent: the dialog says the app was restarted only when it was."""

    def finish(self, ui, app_module, monkeypatch, started, was_running=True, uuid_failures=0):
        shown = []
        monkeypatch.setattr(ui, 'info_dialog', lambda gui, title, text, show: shown.append(text))
        monkeypatch.setattr(ui, 'error_dialog', lambda gui, title, text, show: shown.append(text))
        starts = []
        monkeypatch.setattr(app_module, 'start_remarkable_app',
                            lambda: starts.append(1) or started)
        action = make_action(ui, FakeDb(False))
        action.gui = None
        action._progress = FakeProgress()
        action._success_count = 1
        action._app_was_running = was_running
        action._uuid_save_failures = uuid_failures
        action._on_all_done()
        return shown[0], starts

    def test_restart_failure_asks_the_person_to_start_the_app(self, ui, app_module, monkeypatch):
        text, starts = self.finish(ui, app_module, monkeypatch, started=False)

        assert starts == [1]
        assert 'restarted to sync' not in text
        assert 'Start it' in text

    def test_restart_success_says_restarted(self, ui, app_module, monkeypatch):
        text, _ = self.finish(ui, app_module, monkeypatch, started=True)

        assert 'has been restarted' in text

    def test_app_not_running_is_not_started_by_the_plugin(self, ui, app_module, monkeypatch):
        text, starts = self.finish(ui, app_module, monkeypatch, started=True, was_running=False)

        assert starts == []
        assert 'restarted' not in text

    def test_uuid_failures_reach_the_dialog(self, ui, app_module, monkeypatch):
        text, _ = self.finish(ui, app_module, monkeypatch, started=True, uuid_failures=1)

        assert 'never sync their reading position' in text


class TestAppThatWillNotQuit:
    """Intent: when the app does not exit, the send stops with a message and starts nothing."""

    def test_error_dialog_and_no_worker(self, ui, app_module, monkeypatch):
        shown = []
        monkeypatch.setattr(ui, 'error_dialog', lambda gui, title, text, show: shown.append((title, text)))
        monkeypatch.setattr(app_module, 'check_remarkable_app_installed', lambda: (True, '/rm'))
        monkeypatch.setattr(app_module, 'is_remarkable_app_running', lambda: True)
        monkeypatch.setattr(app_module, 'stop_remarkable_app', lambda: False)
        started = []
        monkeypatch.setattr(ui, 'BookRunner', lambda *a, **k: started.append(a))
        action = make_action(ui, FakeDb(False))
        action.gui = types.SimpleNamespace(
            library_view=types.SimpleNamespace(get_selected_ids=lambda: [7]),
            current_db=types.SimpleNamespace(new_api=object()))
        action._collect_books = lambda ids: [BOOK]

        action.send_to_remarkable()

        assert started == []
        assert action._app_was_running is False
        (title, text), = shown
        assert 'did not quit' in text
