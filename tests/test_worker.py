import tempfile

import pytest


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


class TestLooksLikeSvg:
    @pytest.mark.parametrize('name, data, expected', [
        ('cover.svg', b'anything', True),
        ('COVER.SVG', b'anything', True),
        ('cover.jpg', b'  \n<svg xmlns="http://www.w3.org/2000/svg"/>', True),
        ('cover', b'<?xml version="1.0"?>\n<svg width="1"/>', True),
        ('cover.jpg', b'\xff\xd8\xff\xe0 JFIF', False),
        ('cover.png', b'\x89PNG\r\n\x1a\n', False),
        ('cover', b'<?xml version="1.0"?><html/>', False),
        (None, b'<svg/>', True),
    ])
    def test_detection(self, worker_module, name, data, expected):
        assert worker_module._looks_like_svg(name, data) is expected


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



class TestConversionFailureCleanup:
    """Intent: convert_epub_to_pdf removes its temporary folder when conversion fails."""

    @pytest.fixture
    def stubbed_calibre(self, monkeypatch, tmp_path):
        """Stand-ins for the calibre modules convert_epub_to_pdf imports."""
        import sys
        import types

        scratch = tmp_path / 'tmp'
        scratch.mkdir()
        monkeypatch.setattr(tempfile, 'tempdir', str(scratch))

        class Plumber:
            behaviour = 'raise'

            def __init__(self, epub, pdf, log):
                self.pdf = pdf

            def merge_ui_recommendations(self, recommendations):
                pass

            def run(self):
                if Plumber.behaviour == 'raise':
                    raise RuntimeError('boom')

        modules = {
            'calibre.customize.conversion': types.SimpleNamespace(
                OptionRecommendation=types.SimpleNamespace(HIGH=1)),
            'calibre.ebooks.conversion.plumber': types.SimpleNamespace(Plumber=Plumber),
            'calibre.utils.logging': types.SimpleNamespace(Log=lambda: (lambda *a: None)),
            'calibre_plugins': types.ModuleType('calibre_plugins'),
            'calibre_plugins.remarkable_sync': types.ModuleType('calibre_plugins.remarkable_sync'),
            'calibre_plugins.remarkable_sync.config': types.SimpleNamespace(
                get_device_page_size=lambda device: (1404, 1872)),
        }
        for name, module in modules.items():
            monkeypatch.setitem(sys.modules, name, module)
        return scratch, Plumber

    def test_exception_removes_the_folder_and_reports_the_error(self, worker_module, stubbed_calibre):
        scratch, _ = stubbed_calibre

        result = worker_module.convert_epub_to_pdf('book.epub', 'Dune')

        assert result['success'] is False
        assert 'RuntimeError: boom' in result['error']
        assert list(scratch.iterdir()) == []

    def test_missing_output_removes_the_folder(self, worker_module, stubbed_calibre, monkeypatch):
        scratch, Plumber = stubbed_calibre
        Plumber.behaviour = 'nothing'
        monkeypatch.setattr(worker_module, 'has_dark_page_background', lambda epub, log: False)

        result = worker_module.convert_epub_to_pdf('book.epub', 'Dune')

        assert result == {'success': False, 'pdf_path': None,
                          'error': 'Conversion completed but output file not created'}
        assert list(scratch.iterdir()) == []


class TestRemoveDir:
    """Intent: a temporary folder that cannot be removed is reported in the debug log."""

    def test_failure_is_logged_not_raised(self, worker_module, tmp_path, monkeypatch, capsys):
        folder = tmp_path / 'work'
        folder.mkdir()

        def broken(path):
            raise PermissionError('in use')
        monkeypatch.setattr(worker_module.shutil, 'rmtree', broken)

        worker_module._remove_dir(str(folder))

        assert 'could not remove temporary folder' in capsys.readouterr().err

    def test_none_and_missing_folders_are_ignored(self, worker_module, tmp_path, capsys):
        worker_module._remove_dir(None)
        worker_module._remove_dir(str(tmp_path / 'absent'))

        assert capsys.readouterr().err == ''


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
