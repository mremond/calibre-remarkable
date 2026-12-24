"""Tests for ui.py with stand-ins for Qt (qt.core) and calibre.

ui.py is loaded under stubbed modules; the stand-in QThread runs run() inline
and signals record their emissions.
"""
import sys
import types
from datetime import datetime, timezone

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
def ui(monkeypatch, desktop_module, app_module, worker_module, cloud_module, util_module):
    qt = types.ModuleType('qt.core')
    for name in ('QMenu', 'QProgressDialog', 'QMessageBox', 'QFileDialog'):
        setattr(qt, name, type(name, (), {}))
    qt.Qt = types.SimpleNamespace()
    qt.QThread = type('QThread', (), {'__init__': lambda self: None, 'msleep': lambda self, ms: None})
    qt.pyqtSignal = lambda *types_: SignalDescriptor()

    config = types.SimpleNamespace(prefs={'col_rm_uuid': '#rm_uuid', 'destination': 'desktop', 'rmapi_path': '',
                                         'cloud_folder': '/Livres'},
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
        'calibre_plugins.remarkable_sync.cloud': cloud_module,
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


class FakeRunner:
    """Stands in for BookRunner inside a job: records progress and answers the existing-document question."""

    def __init__(self, reply=None):
        self.books = [BOOK]
        self.reply = reply
        self.asked = []
        self.progress_update = Signal()

    def ask_existing_reply(self, index, title, existing_doc):
        self.asked.append((title, existing_doc))
        return self.reply


class StubCloudClient:
    def __init__(self, existing=None, error=None):
        self.existing = existing
        self.error = error
        self.looked_up = []

    def find_document(self, name, folder_path):
        self.looked_up.append((name, folder_path))
        if self.error:
            raise self.error
        return self.existing


class TestSendBookToCloud:
    """Intent: a book already in the cloud is replaced only when the person says so,
    and a cloud failure is that book's message."""

    @pytest.fixture
    def sent(self, worker_module, monkeypatch):
        calls = []
        monkeypatch.setattr(worker_module, 'process_single_book_cloud',
                            lambda *a, **k: calls.append((a, k)) or (True, 'sent', 'uuid-1'))
        return calls

    def test_a_new_book_is_sent_without_asking(self, ui, sent):
        runner, client = FakeRunner(), StubCloudClient()

        result = ui._send_book_cloud(runner, 0, BOOK, '/Livres', CONVERSION_SETTINGS, client)

        assert result == (True, 'sent', 'uuid-1')
        assert client.looked_up == [('Dune', '/Livres')]
        assert runner.asked == []
        (args, kwargs), = sent
        assert args == (BOOK, '/Livres', CONVERSION_SETTINGS, client)
        assert kwargs == {'update_existing': False}

    def test_an_existing_book_is_replaced_when_the_person_says_update(self, ui, sent):
        runner, client = FakeRunner('update'), StubCloudClient(existing={'uuid': 'old'})

        ui._send_book_cloud(runner, 0, BOOK, '/Livres', CONVERSION_SETTINGS, client)

        assert runner.asked == [('Dune', {'uuid': 'old'})]
        assert sent[0][1] == {'update_existing': True}

    def test_skip_sends_nothing(self, ui, sent):
        runner, client = FakeRunner('skip'), StubCloudClient(existing={'uuid': 'old'})

        assert ui._send_book_cloud(runner, 0, BOOK, '/', CONVERSION_SETTINGS, client) == (False, 'skipped', None)
        assert sent == []

    def test_cancel_ends_the_run(self, ui, sent):
        runner, client = FakeRunner('cancel'), StubCloudClient(existing={'uuid': 'old'})

        assert ui._send_book_cloud(runner, 0, BOOK, '/', CONVERSION_SETTINGS, client) is None
        assert sent == []

    def test_a_failed_lookup_is_the_books_message(self, ui, sent, cloud_module):
        client = StubCloudClient(error=cloud_module.CloudError('unpaired', 'The pairing has expired.'))

        result = ui._send_book_cloud(FakeRunner(), 0, BOOK, '/', CONVERSION_SETTINGS, client)

        assert result == (False, 'Dune: The pairing has expired.', None)
        assert sent == []


class TestSendToCloudDestination:
    """Intent: with the cloud destination a send never touches the desktop app, and a plugin
    that cannot send says why before anything starts."""

    def action(self, ui, monkeypatch, app_module):
        monkeypatch.setitem(ui.prefs, 'destination', 'cloud')
        desktop_calls = []
        for name in ('check_remarkable_app_installed', 'is_remarkable_app_running', 'stop_remarkable_app'):
            monkeypatch.setattr(app_module, name, lambda *a, _n=name: desktop_calls.append(_n))
        action = make_action(ui, FakeDb(False))
        action.gui = types.SimpleNamespace(
            library_view=types.SimpleNamespace(get_selected_ids=lambda: [7]),
            current_db=types.SimpleNamespace(new_api=object()))
        action._collect_books = lambda ids: [BOOK]
        return action, desktop_calls

    def test_not_paired_shows_the_message_and_starts_nothing(self, ui, app_module, cloud_module, monkeypatch):
        shown = []
        monkeypatch.setattr(ui, 'error_dialog', lambda gui, title, text, show: shown.append((title, text)))
        started = []
        action, desktop_calls = self.action(ui, monkeypatch, app_module)
        monkeypatch.setattr(ui, 'BookRunner', lambda *a, **k: started.append(a))

        def not_paired(rmapi_path):
            raise cloud_module.CloudError('unpaired', 'Pair first.')
        monkeypatch.setattr(cloud_module, 'make_client', not_paired)

        action.send_to_remarkable()

        assert shown == [('reMarkable Cloud', 'Pair first.')]
        assert started == []
        assert desktop_calls == []

    def test_a_paired_plugin_starts_a_cloud_run_without_the_desktop_app(
            self, ui, app_module, cloud_module, monkeypatch):
        action, desktop_calls = self.action(ui, monkeypatch, app_module)
        client = object()
        monkeypatch.setattr(cloud_module, 'make_client', lambda rmapi_path: client)
        runs = []
        monkeypatch.setattr(action, '_start_run', lambda *a: runs.append(a))

        action.send_to_remarkable()

        (books, job, what, label, on_book, on_done), = runs
        assert books == [BOOK]
        assert (what, label) == ('send', 'Sending books to the reMarkable cloud...')
        assert action._destination == 'cloud'
        assert action._app_was_running is False
        assert desktop_calls == []

    def test_the_summary_after_a_cloud_run_does_not_talk_about_the_desktop_app(
            self, ui, monkeypatch):
        shown = []
        monkeypatch.setattr(ui, 'info_dialog', lambda gui, title, text, show: shown.append(text))
        action = make_action(ui, FakeDb(False))
        action.gui = None
        action._progress = FakeProgress()
        action._success_count = 1
        action._app_was_running = False
        action._destination = 'cloud'

        action._on_all_done()

        assert 'reMarkable cloud' in shown[0]
        assert 'desktop app' not in shown[0]

    def test_a_cloud_send_keeps_the_page_count_of_the_pdf_by_document_id(self, ui, monkeypatch):
        monkeypatch.setitem(ui.prefs, 'cloud_page_counts', {'old': 10})
        action = make_action(ui, FakeDb(False))

        action._on_send_book_finished(True, 'sent', {'uuid': 'uuid-1', 'pages': 168}, 7)

        assert action._db.written == [('#rm_uuid', {7: 'uuid-1'})]
        assert ui.prefs['cloud_page_counts'] == {'old': 10, 'uuid-1': 168}

    def test_a_cloud_send_whose_pages_are_unknown_keeps_no_count(self, ui, monkeypatch):
        monkeypatch.setitem(ui.prefs, 'cloud_page_counts', {})
        action = make_action(ui, FakeDb(False))

        action._on_send_book_finished(True, 'sent', {'uuid': 'uuid-1', 'pages': None}, 7)

        assert ui.prefs['cloud_page_counts'] == {}


WELLS = '27bbe29f-59c7-4122-94bd-605ddde9e639'
VERNE = '5d1f0a52-3c0e-4b0e-8d6a-1f6c4c3b7a10'


class SyncDb:
    """A library with two books that have a reMarkable id, and their columns."""

    def __init__(self, last_read=None):
        self.fields = {('#rm_uuid', 1): WELLS, ('#rm_uuid', 2): VERNE, ('#rm_uuid', 3): 'not-in-the-cloud',
                       ('#last', 1): last_read}
        self.written = []

    def search(self, query, restriction):
        return [1, 2, 3]

    def field_for(self, column, book_id):
        return self.fields.get((column, book_id))

    def set_field(self, column, values):
        self.written.append((column, values))


class TestSyncReadingPositionsFromTheCloud:
    """Intent: in cloud mode, Sync Reading Positions fills the page, the progress and the
    last read of each book that Calibre knows from the cloud folder, with the same rule
    that a newer Calibre date is never overwritten."""

    @pytest.fixture
    def sync(self, ui, cloud_module, monkeypatch, tmp_path):
        from fake_rmapi import fixture
        monkeypatch.setattr(ui, 'prefs', {
            'destination': 'cloud', 'rmapi_path': '', 'cloud_folder': '/Livres/Science-fiction',
            'col_rm_uuid': '#rm_uuid', 'col_progress': '#progress', 'col_page': '#page',
            'col_last_read': '#last', 'cloud_page_counts': {WELLS: 168}})
        monkeypatch.setattr(ui, 'info_dialog', lambda gui, title, text, show: shown.append((title, text)))
        monkeypatch.setattr(ui, 'error_dialog', lambda gui, title, text, show: shown.append((title, text)))
        shown = []

        class Client:
            def list_documents(self, folder):
                return cloud_module.parse_documents(fixture('find_with_positions.json'), folder)
        monkeypatch.setattr(cloud_module, 'make_client', lambda path: Client())
        monkeypatch.setattr(ui, 'get_remarkable_path', lambda: tmp_path, raising=False)

        def run(db):
            action = make_action(ui, db)
            action.gui = types.SimpleNamespace(
                current_db=types.SimpleNamespace(new_api=db),
                library_view=types.SimpleNamespace(model=lambda: types.SimpleNamespace(refresh=lambda: None)))
            action.sync_positions()
            return shown
        return run

    def test_page_progress_and_date_are_written_and_a_book_without_page_count_gets_no_percentage(self, ui, sync):
        db = SyncDb()

        shown = sync(db)

        assert db.written == [
            ('#progress', {1: 25.0}), ('#page', {1: 42}),
            ('#last', {1: datetime(2026, 12, 25, 9, 30, 12, tzinfo=timezone.utc)}),
            ('#page', {2: 120}),
            ('#last', {2: datetime(2026, 12, 24, 20, 14, 40, tzinfo=timezone.utc)}),
        ]
        (title, text), = shown
        assert title == 'Sync Complete'
        assert 'Synced reading positions for 2 book(s)' in text
        assert '1 book(s) not found' in text

    def test_a_newer_calibre_date_is_not_overwritten(self, ui, sync):
        db = SyncDb(last_read=datetime(2027, 1, 1, tzinfo=timezone.utc))

        sync(db)

        assert [w for w in db.written if w[1].get(1) is not None] == []
        assert ('#page', {2: 120}) in db.written

    def test_a_cloud_failure_is_shown_and_nothing_is_written(self, ui, sync, cloud_module, monkeypatch):
        def refuse(path):
            raise cloud_module.CloudError('unpaired', 'The reMarkable pairing has expired.')
        monkeypatch.setattr(cloud_module, 'make_client', refuse)
        db = SyncDb()

        shown = sync(db)

        assert shown == [('reMarkable Cloud', 'The reMarkable pairing has expired.')]
        assert db.written == []
