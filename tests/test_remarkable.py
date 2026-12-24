import json
import time
from datetime import datetime, timezone

import pytest


def read_json(path):
    return json.loads(path.read_text())


def folder(add_metadata, uuid, name, parent='', **extra):
    add_metadata(uuid, type='CollectionType', visibleName=name, parent=parent, **extra)


class TestGetAllFolders:
    def test_nested_paths_are_slash_joined_and_sorted(self, remarkable_module, add_metadata):
        folder(add_metadata, 'books', 'Books')
        folder(add_metadata, 'fiction', 'Fiction', parent='books')
        folder(add_metadata, 'scifi', 'Sci-Fi', parent='fiction')
        folder(add_metadata, 'archive', 'archive')

        result = remarkable_module.get_all_folders()

        assert [f['path'] for f in result] == [
            'archive', 'Books', 'Books / Fiction', 'Books / Fiction / Sci-Fi']
        scifi = result[-1]
        assert scifi['uuid'] == 'scifi'
        assert scifi['name'] == 'Sci-Fi'

    def test_trashed_folder_is_excluded(self, remarkable_module, add_metadata):
        folder(add_metadata, 'keep', 'Keep')
        folder(add_metadata, 'gone', 'Gone', parent='trash')

        assert [f['uuid'] for f in remarkable_module.get_all_folders()] == ['keep']

    def test_orphaned_folder_appears_at_top_level(self, remarkable_module, add_metadata):
        folder(add_metadata, 'lost', 'Lost', parent='deleted-parent-uuid')

        result = remarkable_module.get_all_folders()

        assert [(f['uuid'], f['path']) for f in result] == [('lost', 'Lost')]

    def test_pinned_flag_is_reported(self, remarkable_module, add_metadata):
        folder(add_metadata, 'a', 'A', pinned=True)
        folder(add_metadata, 'b', 'B')

        pinned = {f['uuid']: f['pinned'] for f in remarkable_module.get_all_folders()}

        assert pinned == {'a': True, 'b': False}

    def test_documents_and_broken_metadata_are_ignored(self, remarkable_module, desktop, add_metadata):
        add_metadata('doc', type='DocumentType', visibleName='Doc', parent='')
        (desktop / 'broken.metadata').write_text('{not json')

        assert remarkable_module.get_all_folders() == []

    def test_parent_cycle_terminates(self, remarkable_module, add_metadata):
        folder(add_metadata, 'x', 'X', parent='y')
        folder(add_metadata, 'y', 'Y', parent='x')

        assert len(remarkable_module.get_all_folders()) == 2

    def test_missing_desktop_folder_gives_empty_list(self, remarkable_module, monkeypatch, tmp_path):
        monkeypatch.setattr(remarkable_module, 'get_remarkable_path', lambda: tmp_path / 'absent')

        assert remarkable_module.get_all_folders() == []


class TestFindExistingDocument:
    def test_finds_document_by_title_in_the_given_folder(self, remarkable_module, add_metadata):
        add_metadata('root-doc', type='DocumentType', visibleName='Dune', parent='')
        add_metadata('shelf-doc', type='DocumentType', visibleName='Dune', parent='shelf')

        assert remarkable_module.find_existing_document('Dune', '') == {
            'uuid': 'root-doc', 'title': 'Dune', 'parent': ''}
        assert remarkable_module.find_existing_document('Dune', 'shelf')['uuid'] == 'shelf-doc'

    def test_other_titles_and_folders_are_not_matches(self, remarkable_module, add_metadata):
        add_metadata('d', type='DocumentType', visibleName='Dune', parent='')
        folder(add_metadata, 'f', 'Dune')

        assert remarkable_module.find_existing_document('Emma', '') is None
        assert remarkable_module.find_existing_document('Dune', 'elsewhere') is None

    def test_a_folder_with_the_same_name_is_not_a_document(self, remarkable_module, add_metadata):
        folder(add_metadata, 'f', 'Dune')

        assert remarkable_module.find_existing_document('Dune', '') is None


class TestSendToRemarkable:
    def test_writes_every_companion_file_with_matching_page_counts(
            self, remarkable_module, desktop, pdf_factory):
        pdf = pdf_factory(5)

        ok, doc_uuid, message = remarkable_module.send_to_remarkable(
            str(pdf), 'Dune - Frank Herbert', folder_uuid='shelf', author='Frank Herbert')

        assert ok, message
        assert sorted(p.name for p in desktop.iterdir()) == sorted([
            f'{doc_uuid}.pdf', f'{doc_uuid}.metadata', f'{doc_uuid}.content',
            f'{doc_uuid}.local', f'{doc_uuid}.pagedata', doc_uuid,
            f'{doc_uuid}.thumbnails'])
        assert (desktop / f'{doc_uuid}.pdf').read_bytes() == pdf.read_bytes()
        assert (desktop / doc_uuid).is_dir()
        assert (desktop / f'{doc_uuid}.thumbnails').is_dir()

        content = read_json(desktop / f'{doc_uuid}.content')
        assert content['pageCount'] == 5
        assert content['originalPageCount'] == 5
        assert len(content['pages']) == 5
        assert len(set(content['pages'])) == 5
        assert content['fileType'] == 'pdf'
        assert content['sizeInBytes'] == str(pdf.stat().st_size)
        assert content['documentMetadata'] == {
            'authors': ['Frank Herbert'], 'title': 'Dune - Frank Herbert'}
        assert (desktop / f'{doc_uuid}.pagedata').read_text() == '\n' * 6

        metadata = read_json(desktop / f'{doc_uuid}.metadata')
        assert metadata['type'] == 'DocumentType'
        assert metadata['visibleName'] == 'Dune - Frank Herbert'
        assert metadata['parent'] == 'shelf'
        assert metadata['lastOpenedPage'] == 0
        assert read_json(desktop / f'{doc_uuid}.local') == {'contentFormatVersion': 1}

    def test_no_author_gives_empty_author_list(self, remarkable_module, desktop, pdf_factory):
        ok, doc_uuid, _ = remarkable_module.send_to_remarkable(str(pdf_factory(1)), 'T')

        assert ok
        assert read_json(desktop / f'{doc_uuid}.content')['documentMetadata']['authors'] == []

    def test_missing_desktop_folder_is_a_failure(self, remarkable_module, monkeypatch, tmp_path, pdf_factory):
        monkeypatch.setattr(remarkable_module, 'get_remarkable_path', lambda: tmp_path / 'absent')

        ok, doc_uuid, message = remarkable_module.send_to_remarkable(str(pdf_factory(1)), 'T')

        assert (ok, doc_uuid) == (False, None)
        assert 'not found' in message

    def test_sent_document_is_found_again_by_title(self, remarkable_module, desktop, pdf_factory):
        ok, doc_uuid, _ = remarkable_module.send_to_remarkable(str(pdf_factory(2)), 'Emma', 'shelf')

        assert ok
        assert remarkable_module.find_existing_document('Emma', 'shelf')['uuid'] == doc_uuid


class TestUpdateExistingDocument:
    def send(self, remarkable_module, pdf):
        ok, doc_uuid, message = remarkable_module.send_to_remarkable(str(pdf), 'Book')
        assert ok, message
        return doc_uuid

    def stale_modified_time(self, desktop, doc_uuid):
        path = desktop / f'{doc_uuid}.metadata'
        metadata = read_json(path)
        metadata['lastModified'] = '1000'
        path.write_text(json.dumps(metadata))

    def test_growing_adds_page_ids_and_keeps_the_existing_ones(
            self, remarkable_module, desktop, pdf_factory):
        doc_uuid = self.send(remarkable_module, pdf_factory(3, 'old.pdf'))
        old_pages = read_json(desktop / f'{doc_uuid}.content')['pages']
        new_pdf = pdf_factory(5, 'new.pdf')

        ok, _ = remarkable_module.update_existing_document(str(new_pdf), doc_uuid)

        assert ok
        content = read_json(desktop / f'{doc_uuid}.content')
        assert content['pageCount'] == content['originalPageCount'] == 5
        assert len(content['pages']) == 5
        assert content['pages'][:3] == old_pages
        assert content['sizeInBytes'] == str(new_pdf.stat().st_size)
        assert (desktop / f'{doc_uuid}.pdf').read_bytes() == new_pdf.read_bytes()
        assert (desktop / f'{doc_uuid}.pagedata').read_text() == '\n' * 6

    def test_shrinking_drops_trailing_page_ids(self, remarkable_module, desktop, pdf_factory):
        doc_uuid = self.send(remarkable_module, pdf_factory(5, 'old.pdf'))
        old_pages = read_json(desktop / f'{doc_uuid}.content')['pages']

        ok, _ = remarkable_module.update_existing_document(str(pdf_factory(2, 'new.pdf')), doc_uuid)

        assert ok
        content = read_json(desktop / f'{doc_uuid}.content')
        assert content['pageCount'] == content['originalPageCount'] == 2
        assert content['pages'] == old_pages[:2]
        assert (desktop / f'{doc_uuid}.pagedata').read_text() == '\n' * 3

    def test_last_modified_changes_and_reading_position_is_kept(
            self, remarkable_module, desktop, pdf_factory):
        doc_uuid = self.send(remarkable_module, pdf_factory(3, 'old.pdf'))
        self.stale_modified_time(desktop, doc_uuid)
        path = desktop / f'{doc_uuid}.metadata'
        metadata = read_json(path)
        metadata['lastOpenedPage'] = 2
        path.write_text(json.dumps(metadata))
        before = int(time.time() * 1000)

        ok, _ = remarkable_module.update_existing_document(str(pdf_factory(4, 'new.pdf')), doc_uuid)

        assert ok
        metadata = read_json(path)
        assert int(metadata['lastModified']) >= before
        assert metadata['lastOpenedPage'] == 2

    def test_missing_desktop_folder_is_a_failure(self, remarkable_module, monkeypatch, tmp_path, pdf_factory):
        monkeypatch.setattr(remarkable_module, 'get_remarkable_path', lambda: tmp_path / 'absent')

        ok, message = remarkable_module.update_existing_document(str(pdf_factory(1)), 'x')

        assert ok is False
        assert 'not found' in message


class TestGetAllDocumentsWithProgress:
    def document(self, desktop, add_metadata, uuid, title, page, pages, parent='', opened='0'):
        add_metadata(uuid, type='DocumentType', visibleName=title, parent=parent,
                     lastOpenedPage=page, lastOpened=opened)
        (desktop / f'{uuid}.content').write_text(json.dumps({'pageCount': pages}))

    def test_progress_is_on_a_0_to_100_scale_with_a_1_based_page(
            self, remarkable_module, desktop, add_metadata):
        self.document(desktop, add_metadata, 'a', 'A', page=0, pages=4)
        self.document(desktop, add_metadata, 'b', 'B', page=2, pages=8)
        self.document(desktop, add_metadata, 'c', 'C', page=9, pages=10)

        docs = {d['uuid']: d for d in remarkable_module.get_all_documents_with_progress()}

        assert (docs['a']['page'], docs['a']['total_pages'], docs['a']['progress']) == (1, 4, 25.0)
        assert (docs['b']['page'], docs['b']['progress']) == (3, 37.5)
        assert (docs['c']['page'], docs['c']['progress']) == (10, 100.0)

    def test_last_read_is_a_utc_datetime(self, remarkable_module, desktop, add_metadata):
        self.document(desktop, add_metadata, 'a', 'A', 0, 2, opened='1700000000000')
        self.document(desktop, add_metadata, 'b', 'B', 0, 2)

        docs = {d['uuid']: d for d in remarkable_module.get_all_documents_with_progress()}

        assert docs['a']['last_read'] == datetime(2023, 11, 14, 22, 13, 20, tzinfo=timezone.utc)
        assert docs['b']['last_read'] is None

    def test_folder_filter(self, remarkable_module, desktop, add_metadata):
        self.document(desktop, add_metadata, 'root', 'Root', 0, 2, parent='')
        self.document(desktop, add_metadata, 'shelf', 'Shelf', 0, 2, parent='f1')
        folder(add_metadata, 'f1', 'F1')

        def uuids(**kwargs):
            return sorted(d['uuid'] for d in remarkable_module.get_all_documents_with_progress(**kwargs))

        assert uuids() == ['root', 'shelf']
        assert uuids(folder_uuid='') == ['root']
        assert uuids(folder_uuid='f1') == ['shelf']

    def test_document_without_content_file_has_zero_progress(
            self, remarkable_module, add_metadata):
        add_metadata('a', type='DocumentType', visibleName='A', parent='', lastOpenedPage=3)

        (doc,) = remarkable_module.get_all_documents_with_progress()

        assert (doc['total_pages'], doc['progress'], doc['page']) == (0, 0.0, 4)


class TestPdfPageCount:
    def test_counts_generated_pdfs(self, remarkable_module, pdf_factory):
        for pages in (1, 2, 7):
            assert remarkable_module.get_pdf_page_count(str(pdf_factory(pages))) == pages


class TestPageCountFromPodofo:
    """Intent: the page count is the page tree's, read with calibre's podofo."""

    def test_unused_page_object_is_not_counted(self, remarkable_module, pdf_factory):
        pdf = pdf_factory(189, unused_page_objects=1)

        assert remarkable_module.get_pdf_page_count(str(pdf)) == 189

    def test_send_writes_the_tree_count_and_one_id_per_page(self, remarkable_module, desktop, pdf_factory):
        ok, doc_uuid, message = remarkable_module.send_to_remarkable(
            str(pdf_factory(189, unused_page_objects=1)), 'The Time Machine')

        assert ok, message
        content = read_json(desktop / f'{doc_uuid}.content')
        assert (content['pageCount'], content['originalPageCount'], len(content['pages'])) == (189, 189, 189)
        assert (desktop / f'{doc_uuid}.pagedata').read_text() == '\n' * 190

    def test_unreadable_pdf_fails_the_send_and_writes_nothing(self, remarkable_module, desktop, tmp_path, logged):
        broken = tmp_path / 'broken.pdf'
        broken.write_bytes(b'not a pdf')

        ok, doc_uuid, message = remarkable_module.send_to_remarkable(str(broken), 'Broken')

        assert (ok, doc_uuid) == (False, None)
        assert 'Could not read the number of pages' in message
        assert list(desktop.iterdir()) == []
        assert any('could not read the page count' in m for m in logged)

    def test_zero_pages_is_an_error_not_a_default(self, remarkable_module, monkeypatch, pdf_factory):
        class Empty:
            def open(self, path):
                pass

            def page_count(self):
                return 0

        monkeypatch.setattr(remarkable_module, '_get_podofo',
                            lambda: type('P', (), {'PDFDoc': Empty}))

        with pytest.raises(remarkable_module.PageCountError):
            remarkable_module.get_pdf_page_count(str(pdf_factory(1)))

    def test_update_with_unreadable_pdf_keeps_the_existing_document(
            self, remarkable_module, desktop, pdf_factory, tmp_path, logged):
        ok, doc_uuid, _ = remarkable_module.send_to_remarkable(str(pdf_factory(3)), 'Dune')
        before = {p.name: p.read_bytes() for p in desktop.iterdir() if p.is_file()}
        broken = tmp_path / 'broken.pdf'
        broken.write_bytes(b'nope')

        ok, message = remarkable_module.update_existing_document(str(broken), doc_uuid)

        assert not ok
        assert {p.name: p.read_bytes() for p in desktop.iterdir() if p.is_file()} == before


class TestNoHalfDocuments:
    """Intent: a failed step leaves no files of the new document behind."""

    def test_success_leaves_only_final_names(self, remarkable_module, desktop, pdf_factory):
        ok, doc_uuid, _ = remarkable_module.send_to_remarkable(str(pdf_factory(2)), 'T')

        assert ok
        assert not [p for p in desktop.iterdir() if p.name.endswith('.part')]

    def test_metadata_is_the_last_file_to_appear(self, remarkable_module, desktop, pdf_factory, monkeypatch):
        order = []
        real_replace = remarkable_module.os.replace

        def spy(src, dst):
            order.append(str(dst).rsplit('/', 1)[-1])
            real_replace(src, dst)

        monkeypatch.setattr(remarkable_module.os, 'replace', spy)

        ok, doc_uuid, _ = remarkable_module.send_to_remarkable(str(pdf_factory(2)), 'T')

        assert ok
        assert order[-1] == f'{doc_uuid}.metadata'

    @pytest.mark.parametrize('failing_step', ['content', 'rename'])
    def test_failure_removes_everything_written(
            self, remarkable_module, desktop, pdf_factory, monkeypatch, logged, failing_step):
        if failing_step == 'content':
            def broken_dump(*args, **kwargs):
                raise OSError('disk full')
            monkeypatch.setattr(remarkable_module.json, 'dump', broken_dump)
        else:
            real_replace = remarkable_module.os.replace
            calls = []

            def flaky(src, dst):
                calls.append(dst)
                if len(calls) == 4:
                    raise OSError('locked')
                real_replace(src, dst)
            monkeypatch.setattr(remarkable_module.os, 'replace', flaky)

        ok, doc_uuid, message = remarkable_module.send_to_remarkable(str(pdf_factory(2)), 'T')

        assert (ok, doc_uuid) == (False, None)
        assert message.startswith('Error:')
        assert list(desktop.iterdir()) == []
        assert any('sending' in m for m in logged)

    def test_failed_update_removes_temporary_files_and_keeps_old_ones(
            self, remarkable_module, desktop, pdf_factory, monkeypatch):
        ok, doc_uuid, _ = remarkable_module.send_to_remarkable(str(pdf_factory(2)), 'T')
        before = {p.name: p.read_bytes() for p in desktop.iterdir() if p.is_file()}

        def broken_dump(*args, **kwargs):
            raise OSError('disk full')
        monkeypatch.setattr(remarkable_module.json, 'dump', broken_dump)

        ok, message = remarkable_module.update_existing_document(str(pdf_factory(4, name='new.pdf')), doc_uuid)

        assert not ok
        assert {p.name: p.read_bytes() for p in desktop.iterdir() if p.is_file()} == before


class Completed:
    def __init__(self, returncode=0, stdout=''):
        self.returncode, self.stdout = returncode, stdout


class FakeProcesses:
    """Records subprocess.run calls; the app counts as running for *running_polls* checks."""

    def __init__(self, running_polls):
        self.running_polls = running_polls
        self.commands = []

    def run(self, command, **kwargs):
        self.commands.append(command)
        if command[0] == 'pgrep':
            if self.running_polls > 0 and command[-1] == 'reMarkable':
                self.running_polls -= 1
                return Completed(0)
            return Completed(1)
        return Completed(0)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class TestStoppingTheApp:
    """Intent: exact-name matching, a polite quit on macOS, polling up to ~15 s."""

    def use(self, remarkable_module, monkeypatch, platform, running_polls):
        processes = FakeProcesses(running_polls)
        monkeypatch.setattr(remarkable_module, '_platform', lambda: platform)
        monkeypatch.setattr(remarkable_module.subprocess, 'run', processes.run)
        return processes

    def test_running_check_matches_exact_names_only(self, remarkable_module, monkeypatch):
        processes = self.use(remarkable_module, monkeypatch, 'mac', 0)

        assert remarkable_module.is_remarkable_app_running() is False
        assert processes.commands == [['pgrep', '-x', 'reMarkable'], ['pgrep', '-x', 'remarkable']]

    def test_mac_asks_the_app_to_quit_and_waits_until_it_exits(self, remarkable_module, monkeypatch):
        processes = self.use(remarkable_module, monkeypatch, 'mac', 3)
        clock = FakeClock()

        stopped = remarkable_module.stop_remarkable_app(sleep=clock.sleep, clock=clock)

        assert stopped is True
        assert processes.commands[0] == ['osascript', '-e', 'quit app "reMarkable"']
        assert not any(c[0] == 'pkill' for c in processes.commands)
        assert 0 < clock.now < 15

    def test_an_app_that_never_exits_is_reported_after_about_15_seconds(self, remarkable_module, monkeypatch, logged):
        self.use(remarkable_module, monkeypatch, 'mac', 10 ** 6)
        clock = FakeClock()

        stopped = remarkable_module.stop_remarkable_app(sleep=clock.sleep, clock=clock)

        assert stopped is False
        assert 15 <= clock.now < 16
        assert any('still running' in m for m in logged)

    def test_linux_kills_by_exact_process_name(self, remarkable_module, monkeypatch):
        processes = self.use(remarkable_module, monkeypatch, 'linux', 0)

        assert remarkable_module.stop_remarkable_app(sleep=lambda s: None) is True
        assert ['pkill', '-x', 'reMarkable'] in processes.commands
        assert not any('-f' in c for c in processes.commands)

    def test_windows_closes_reMarkable_exe_by_image_name(self, remarkable_module, monkeypatch):
        commands = []

        def run(command, **kwargs):
            commands.append(command)
            return Completed(0, stdout='' if command[0] == 'tasklist' else 'x')

        monkeypatch.setattr(remarkable_module, '_platform', lambda: 'windows')
        monkeypatch.setattr(remarkable_module.subprocess, 'run', run)

        assert remarkable_module.stop_remarkable_app(sleep=lambda s: None) is True
        assert commands[0] == ['taskkill', '/F', '/IM', 'reMarkable.exe']

    def test_failure_to_run_the_quit_command_is_a_failed_stop(self, remarkable_module, monkeypatch, logged):
        monkeypatch.setattr(remarkable_module, '_platform', lambda: 'mac')

        def run(command, **kwargs):
            raise FileNotFoundError('osascript')
        monkeypatch.setattr(remarkable_module.subprocess, 'run', run)

        assert remarkable_module.stop_remarkable_app(sleep=lambda s: None) is False
        assert logged


class TestWindowsExecutable:
    """Intent: start reMarkable.exe from its install folder, never from %APPDATA%."""

    ENV = {'ProgramFiles': r'C:\Program Files', 'ProgramFiles(x86)': r'C:\Program Files (x86)',
           'APPDATA': r'C:\Users\me\AppData\Roaming'}

    def test_install_folders_come_first_then_registry_then_configured(self, remarkable_module):
        candidates = remarkable_module.windows_executable_candidates(
            self.ENV, registry_path=r'D:\Apps\reMarkable\reMarkable.exe',
            configured_path=r'E:\mine\reMarkable.exe')

        assert candidates == [
            r'C:\Program Files\reMarkable\reMarkable.exe',
            r'C:\Program Files (x86)\reMarkable\reMarkable.exe',
            r'D:\Apps\reMarkable\reMarkable.exe',
            r'E:\mine\reMarkable.exe']

    def test_the_data_folder_is_never_a_candidate(self, remarkable_module):
        candidates = remarkable_module.windows_executable_candidates(self.ENV)

        assert candidates == [
            r'C:\Program Files\reMarkable\reMarkable.exe',
            r'C:\Program Files (x86)\reMarkable\reMarkable.exe']

    def start(self, remarkable_module, monkeypatch, existing):
        launched = []
        monkeypatch.setattr(remarkable_module, '_platform', lambda: 'windows')
        monkeypatch.setattr(remarkable_module, 'windows_executable_candidates',
                            lambda **kw: [
                                r'C:\Program Files\reMarkable\reMarkable.exe',
                                r'C:\Program Files (x86)\reMarkable\reMarkable.exe'])
        monkeypatch.setattr(remarkable_module.os.path, 'exists', lambda p: p in existing)
        monkeypatch.setattr(remarkable_module.subprocess, 'Popen',
                            lambda command, **kw: launched.append(command))
        return launched

    def test_the_first_existing_candidate_is_launched(self, remarkable_module, monkeypatch):
        launched = self.start(remarkable_module, monkeypatch,
                              {r'C:\Program Files (x86)\reMarkable\reMarkable.exe'})

        assert remarkable_module.start_remarkable_app() is True
        assert launched == [[r'C:\Program Files (x86)\reMarkable\reMarkable.exe']]

    def test_nothing_installed_returns_false_and_logs_where_it_looked(self, remarkable_module, monkeypatch, logged):
        launched = self.start(remarkable_module, monkeypatch, set())

        assert remarkable_module.start_remarkable_app() is False
        assert launched == []
        assert 'Program Files' in logged[-1]


class TestStartingTheAppOnMac:
    def test_returns_false_when_open_fails(self, remarkable_module, monkeypatch):
        monkeypatch.setattr(remarkable_module, '_platform', lambda: 'mac')
        monkeypatch.setattr(remarkable_module.subprocess, 'run',
                            lambda command, **kw: Completed(1))

        assert remarkable_module.start_remarkable_app() is False


class TestSilentFailuresAreLogged:
    """Intent: no bare except or except-pass; calibre's debug log gets a message."""

    def test_unreadable_metadata_is_skipped_and_logged(self, remarkable_module, desktop, add_metadata, logged):
        add_metadata('ok', type='CollectionType', visibleName='Ok', parent='')
        (desktop / 'broken.metadata').write_text('{not json')

        assert [f['uuid'] for f in remarkable_module.get_all_folders()] == ['ok']
        assert any('broken.metadata' in m for m in logged)

    def test_document_search_logs_unreadable_metadata(self, remarkable_module, desktop, logged):
        (desktop / 'broken.metadata').write_text('{not json')

        assert remarkable_module.find_existing_document('Dune') is None
        assert any('broken.metadata' in m for m in logged)

    def test_progress_logs_an_invalid_last_opened_value(self, remarkable_module, desktop, add_metadata, logged):
        add_metadata('d', type='DocumentType', visibleName='D', parent='', lastOpened='soon', lastOpenedPage=0)

        (doc,) = remarkable_module.get_all_documents_with_progress()

        assert doc['last_read'] is None
        assert any('soon' in m for m in logged)


class TestMacCommandErrorsAreLogged:
    """Intent: a refused quit or a failed relaunch on macOS leaves a debug-log message."""

    def test_osascript_failure_is_logged_with_its_error(self, remarkable_module, monkeypatch, logged):
        class Result:
            returncode = 1
            stdout = ''
            stderr = 'Not authorized to send Apple events (-1743)'

        monkeypatch.setattr(remarkable_module, '_platform', lambda: 'mac')
        monkeypatch.setattr(remarkable_module.subprocess, 'run', lambda command, **kw: (
            Result() if command[0] == 'osascript' else Completed(1)))

        remarkable_module.stop_remarkable_app(timeout=0, sleep=lambda s: None)

        assert any('osascript' in m and '-1743' in m for m in logged)

    def test_open_failure_is_logged_with_its_error(self, remarkable_module, monkeypatch, logged):
        class Result:
            returncode = 1
            stderr = 'Unable to find application named reMarkable'

        monkeypatch.setattr(remarkable_module, '_platform', lambda: 'mac')
        monkeypatch.setattr(remarkable_module.subprocess, 'run', lambda command, **kw: Result())

        assert remarkable_module.start_remarkable_app() is False
        assert any('open -a' in m and 'Unable to find' in m for m in logged)

    def test_update_stages_pagedata_before_metadata(self, remarkable_module, desktop, pdf_factory, monkeypatch):
        ok, doc_uuid, _ = remarkable_module.send_to_remarkable(str(pdf_factory(2)), 'T')
        order = []
        real_replace = remarkable_module.os.replace
        monkeypatch.setattr(remarkable_module.os, 'replace',
                            lambda src, dst: (order.append(str(dst).rsplit('/', 1)[-1]), real_replace(src, dst)))

        ok, _ = remarkable_module.update_existing_document(str(pdf_factory(3, name='new.pdf')), doc_uuid)

        assert ok
        assert order[-1] == f'{doc_uuid}.metadata'
