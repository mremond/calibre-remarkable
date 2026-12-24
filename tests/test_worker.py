import sys
import types

import pytest

from conftest import CONVERSION_SETTINGS


class TestSanitizeFilename:
    @pytest.mark.parametrize('name, expected', [
        ('Dune - Frank Herbert', 'Dune - Frank Herbert'),
        ('What: A "Title"?', 'What A Title'),
        ('a/b\\c|d<e>f*g', 'abcdefg'),
        ('  padded  ', 'padded'),
        ('???', 'book'),
        ('', 'book'),
    ])
    def test_removes_forbidden_characters(self, worker_module, name, expected):
        assert worker_module._sanitize_filename(name) == expected


class TestUniquePdfPath:
    def test_free_name_is_used_as_is(self, worker_module, tmp_path):
        assert worker_module._unique_pdf_path(str(tmp_path), 'Dune') == str(tmp_path / 'Dune.pdf')

    def test_existing_names_get_the_next_number(self, worker_module, tmp_path):
        (tmp_path / 'Dune.pdf').write_bytes(b'x')
        assert worker_module._unique_pdf_path(str(tmp_path), 'Dune') == str(tmp_path / 'Dune (2).pdf')

        (tmp_path / 'Dune (2).pdf').write_bytes(b'x')
        assert worker_module._unique_pdf_path(str(tmp_path), 'Dune') == str(tmp_path / 'Dune (3).pdf')


class TestBuildDisplayTitle:
    """Document naming is 'Series-Number Title - Author'."""

    @pytest.mark.parametrize('args, expected', [
        (('Dune', 'Frank Herbert', None, 1.0), 'Dune - Frank Herbert'),
        (('Dune', None, None, 1.0), 'Dune'),
        (('Dune', 'Frank Herbert', 'Dune Chronicles', 1.0), 'Dune Chronicles-1 Dune - Frank Herbert'),
        (('Dune Messiah', None, 'Dune Chronicles', 2.5), 'Dune Chronicles-2.5 Dune Messiah'),
        (('Prequel', 'A', 'Saga', 0.0), 'Saga-0 Prequel - A'),
    ])
    def test_naming(self, worker_module, args, expected):
        assert worker_module.build_display_title(*args) == expected


class _Formatter:
    """Stands in for calibre's SafeFormat: replaces {authors} and {title}."""

    def unsafe_format(self, template, mi, book):
        return template.replace('{authors}', mi['authors']).replace('{title}', mi['title'])


class _RaisingFormatter:
    def unsafe_format(self, template, mi, book):
        raise ValueError('unknown function')


class TestChooseDocumentName:
    """An optional calibre template names documents; empty keeps the current naming."""

    @pytest.mark.parametrize('args, expected', [
        (('Dune', 'Frank Herbert', 'Dune Chronicles', 1.0), 'Dune Chronicles-1 Dune - Frank Herbert'),
        (('Dune', 'Frank Herbert', None, 1.0), 'Dune - Frank Herbert'),
        (('Dune', None, None, 1.0), 'Dune'),
    ])
    @pytest.mark.parametrize('template', ['', '   ', None])
    def test_empty_template_keeps_current_names(self, worker_module, template, args, expected):
        mi = {'title': args[0], 'authors': 'x'}
        assert worker_module.choose_document_name(
            template, mi, *args, formatter=_Formatter()) == expected

    def test_valid_template_names_the_document(self, worker_module):
        mi = {'title': 'Dune', 'authors': 'Frank Herbert'}
        assert worker_module.choose_document_name(
            '{authors} - {title}', mi, 'Dune', 'Frank Herbert', 'Dune Chronicles', 1.0,
            formatter=_Formatter()) == 'Frank Herbert - Dune'

    def test_raising_template_falls_back(self, worker_module):
        assert worker_module.choose_document_name(
            '{bad(}', {}, 'Dune', 'Frank Herbert', 'Dune Chronicles', 1.0,
            formatter=_RaisingFormatter()) == 'Dune Chronicles-1 Dune - Frank Herbert'

    def test_empty_result_falls_back(self, worker_module):
        mi = {'title': 'Dune', 'authors': 'Frank Herbert'}
        assert worker_module.choose_document_name(
            '  ', mi, 'Dune', 'Frank Herbert', None, 1.0,
            formatter=_Formatter()) == 'Dune - Frank Herbert'
        assert worker_module.choose_document_name(
            '{authors}', {'title': 'T', 'authors': ' '}, 'Dune', 'Frank Herbert', None, 1.0,
            formatter=_Formatter()) == 'Dune - Frank Herbert'



class TestBuildSendSummary:
    """Intent: the result says what happened: restart, UUID column and skips."""

    def summary(self, worker_module, **overrides):
        args = dict(success_count=2, skip_count=0, error_count=0, messages=[],
                    app_was_running=True, app_restarted=True, uuid_save_failures=0)
        args.update(overrides)
        return worker_module.build_send_summary(**args)

    def test_restart_is_claimed_only_when_the_app_was_started(self, worker_module):
        _, _, text = self.summary(worker_module)
        assert 'has been restarted' in text

        _, _, text = self.summary(worker_module, app_restarted=False)
        assert 'restarted to sync' not in text
        assert 'could not be restarted. Start it' in text

    def test_app_that_was_not_running_is_not_called_restarted(self, worker_module):
        _, _, text = self.summary(worker_module, app_was_running=False, app_restarted=False)

        assert 'restarted' not in text
        assert 'Start the reMarkable desktop app' in text

    def test_uuid_column_failures_are_counted_and_explained(self, worker_module):
        _, _, text = self.summary(worker_module, uuid_save_failures=2)

        assert 'UUID column for 2 book(s)' in text
        assert 'never sync their reading position' in text

    def test_no_uuid_failures_adds_no_warning(self, worker_module):
        _, _, text = self.summary(worker_module)

        assert 'UUID' not in text

    def test_errors_only_is_an_error_dialog(self, worker_module):
        assert self.summary(worker_module, success_count=0, error_count=1, messages=['a: bad']) == (
            True, 'Error', 'Failed to send book(s):\na: bad')

    def test_skips_only(self, worker_module):
        assert self.summary(worker_module, success_count=0, skip_count=3) == (
            False, 'Skipped', 'Skipped 3 existing book(s). No new books sent.')

    def test_nothing_happened_shows_nothing(self, worker_module):
        assert self.summary(worker_module, success_count=0, app_was_running=False,
                            app_restarted=False) is None

    def test_failed_restart_is_reported_after_errors_only(self, worker_module):
        is_error, _, text = self.summary(worker_module, success_count=0, error_count=1,
                                         messages=['a: bad'], app_restarted=False)

        assert is_error
        assert 'a: bad' in text
        assert 'could not be restarted' in text

    def test_failed_restart_is_reported_after_skips_only(self, worker_module):
        _, title, text = self.summary(worker_module, success_count=0, skip_count=1,
                                      app_restarted=False)

        assert title == 'Skipped'
        assert 'could not be restarted' in text

    def test_failed_restart_is_reported_after_a_cancelled_run(self, worker_module):
        assert self.summary(worker_module, success_count=0, app_restarted=False) == (
            True, 'reMarkable App Closed', worker_module._NOT_RESTARTED)

    def test_restarted_app_adds_no_warning_after_errors(self, worker_module):
        _, _, text = self.summary(worker_module, success_count=0, error_count=1, messages=['x'])

        assert 'restarted' not in text


class TestBuildSendSummaryForTheCloud:
    """Intent: a send to the cloud never talks about the desktop app, and says when the books arrive."""

    def summary(self, worker_module, **overrides):
        args = dict(success_count=2, skip_count=0, error_count=0, messages=[],
                    app_was_running=False, app_restarted=False, uuid_save_failures=0,
                    destination='cloud')
        args.update(overrides)
        return worker_module.build_send_summary(**args)

    def test_success_names_the_cloud_and_the_tablet_sync(self, worker_module):
        is_error, title, text = self.summary(worker_module)

        assert (is_error, title) == (False, 'Success')
        assert text == ('Successfully sent 2 book(s) to the reMarkable cloud.\n\n'
                        'They appear on your tablet the next time it syncs.')

    def test_failures_and_skips_are_still_listed(self, worker_module):
        _, _, text = self.summary(worker_module, skip_count=1, error_count=1, messages=['a: bad'])

        assert 'Skipped 1 existing book(s).' in text
        assert 'Failed to send 1 book(s):\na: bad' in text
        assert 'desktop app' not in text

    def test_the_desktop_summary_is_unchanged_by_default(self, worker_module):
        _, _, text = worker_module.build_send_summary(2, 0, 0, [], False, False, 0)

        assert text == ('Successfully sent 2 book(s) to reMarkable.\n\n'
                        'Start the reMarkable desktop app to sync to your device.')


class RecordingClient:
    """Stands in for cloud.Rmapi: records the send, or raises what the test gives it."""

    def __init__(self, error=None):
        self.error = error
        self.sent = []

    def send_document(self, pdf_path, name, folder_path, replace=False):
        if self.error:
            raise self.error
        self.sent.append((pdf_path, name, folder_path, replace))
        return 'doc-uuid'


class TestProcessSingleBookCloud:
    """Intent: a book goes to the cloud as its PDF, an EPUB is converted first, and a
    failure becomes a message for that book."""

    PDF_BOOK = {'book_id': 7, 'title': 'Dune', 'author': 'Frank Herbert', 'format': 'PDF', 'path': 'dune.pdf'}

    @pytest.fixture(autouse=True)
    def dune_pdf(self, tmp_path, monkeypatch):
        """dune.pdf is a real 3-page PDF in the working folder."""
        from conftest import make_pdf
        monkeypatch.chdir(tmp_path)
        make_pdf(tmp_path / 'dune.pdf', 3)

    def test_a_pdf_whose_pages_cannot_be_counted_is_still_sent(self, worker_module, tmp_path):
        (tmp_path / 'dune.pdf').write_bytes(b'not a pdf')
        client = RecordingClient()

        result = worker_module.process_single_book_cloud(
            self.PDF_BOOK, '/Livres', CONVERSION_SETTINGS, client)

        assert result[0] is True
        assert result[2] == {'uuid': 'doc-uuid', 'pages': None}

    def test_a_pdf_is_sent_to_the_folder_and_its_id_returned(self, worker_module):
        client = RecordingClient()

        result = worker_module.process_single_book_cloud(
            self.PDF_BOOK, '/Livres', CONVERSION_SETTINGS, client)

        assert result == (True, "Successfully sent 'Dune' to the reMarkable cloud",
                          {'uuid': 'doc-uuid', 'pages': 3})
        assert client.sent == [('dune.pdf', 'Dune', '/Livres', False)]

    def test_an_update_replaces_the_pdf(self, worker_module):
        client = RecordingClient()

        result = worker_module.process_single_book_cloud(
            self.PDF_BOOK, '/Livres', CONVERSION_SETTINGS, client, update_existing=True)

        assert result == (True, "Updated 'Dune'", {'uuid': 'doc-uuid', 'pages': 3})
        assert client.sent[0][3] is True

    def test_a_cloud_failure_is_the_books_message(self, worker_module):
        from conftest import plugin_module
        cloud = plugin_module('cloud')
        client = RecordingClient(cloud.CloudError('rate_limited', 'reMarkable is limiting requests (HTTP 429).'))

        result = worker_module.process_single_book_cloud(
            self.PDF_BOOK, '/', CONVERSION_SETTINGS, client)

        assert result == (False, 'Dune: reMarkable is limiting requests (HTTP 429).', None)

    def test_an_epub_with_conversion_off_is_refused_without_sending(self, worker_module):
        client = RecordingClient()
        book = dict(self.PDF_BOOK, format='EPUB', path='dune.epub')

        result = worker_module.process_single_book_cloud(
            book, '/', dict(CONVERSION_SETTINGS, auto_convert=False), client)

        assert result == (False, 'Dune: EPUB auto-conversion disabled', None)
        assert client.sent == []

    def test_a_converted_epub_is_sent_and_its_temporary_folder_removed(
            self, worker_module, tmp_path, monkeypatch):
        converted = tmp_path / 'converted'
        converted.mkdir()
        (converted / 'Dune.pdf').write_bytes(b'%PDF')
        monkeypatch.setitem(sys.modules, 'calibre.utils.ipc.simple_worker', types.SimpleNamespace(
            fork_job=lambda *a, **k: {'result': {'success': True, 'pdf_path': str(converted / 'Dune.pdf')}}))
        client = RecordingClient()
        book = dict(self.PDF_BOOK, format='EPUB', path='dune.epub')

        result = worker_module.process_single_book_cloud(book, '/', CONVERSION_SETTINGS, client)

        assert result[0] is True
        assert client.sent[0][0] == str(converted / 'Dune.pdf')
        assert not converted.exists()

    def test_a_failed_conversion_is_reported_and_nothing_is_sent(self, worker_module, monkeypatch):
        monkeypatch.setitem(sys.modules, 'calibre.utils.ipc.simple_worker', types.SimpleNamespace(
            fork_job=lambda *a, **k: {'result': {'success': False, 'error': 'no cover'}}))
        client = RecordingClient()
        book = dict(self.PDF_BOOK, format='EPUB', path='dune.epub')

        result = worker_module.process_single_book_cloud(book, '/', CONVERSION_SETTINGS, client)

        assert result == (False, 'Dune: Conversion failed - no cover', None)
        assert client.sent == []


class TestDesktopSendKeepsItsBehavior:
    """Intent: the desktop app destination is unchanged by the cloud destination."""

    BOOK = {'book_id': 7, 'title': 'Dune', 'author': 'Frank Herbert', 'format': 'PDF', 'path': 'dune.pdf'}

    def test_a_new_pdf_goes_to_the_desktop_folder(self, worker_module, desktop_module, monkeypatch):
        calls = []
        monkeypatch.setattr(desktop_module, 'send_to_remarkable',
                            lambda *a: calls.append(a) or (True, 'new-uuid', 'Successfully sent'))

        result = worker_module.process_single_book(self.BOOK, 'folder-1', CONVERSION_SETTINGS)

        assert result == (True, 'Successfully sent', 'new-uuid')
        assert calls == [('dune.pdf', 'Dune', 'folder-1', 'Frank Herbert')]

    def test_an_update_replaces_the_desktop_document(self, worker_module, desktop_module, monkeypatch):
        calls = []
        monkeypatch.setattr(desktop_module, 'update_existing_document',
                            lambda *a: calls.append(a) or (True, 'ok'))

        result = worker_module.process_single_book(
            self.BOOK, '', CONVERSION_SETTINGS, update_existing=True, existing_uuid='old-uuid')

        assert result == (True, "Updated 'Dune'", 'old-uuid')
        assert calls == [('dune.pdf', 'old-uuid')]

    def test_an_epub_with_conversion_off_says_so(self, worker_module):
        book = dict(self.BOOK, format='EPUB')

        result = worker_module.process_single_book(
            book, '', dict(CONVERSION_SETTINGS, auto_convert=False))

        assert result == (False, 'Dune: EPUB auto-conversion disabled', None)
