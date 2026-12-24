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
