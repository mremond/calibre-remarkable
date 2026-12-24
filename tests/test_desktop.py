import json
import time
from datetime import datetime, timezone

import pytest


def read_json(path):
    return json.loads(path.read_text())


def folder(add_metadata, uuid, name, parent='', **extra):
    add_metadata(uuid, type='CollectionType', visibleName=name, parent=parent, **extra)


class TestGetAllFolders:
    def test_nested_paths_are_slash_joined_and_sorted(self, desktop_module, add_metadata):
        folder(add_metadata, 'books', 'Books')
        folder(add_metadata, 'fiction', 'Fiction', parent='books')
        folder(add_metadata, 'scifi', 'Sci-Fi', parent='fiction')
        folder(add_metadata, 'archive', 'archive')

        result = desktop_module.get_all_folders()

        assert [f['path'] for f in result] == [
            'archive', 'Books', 'Books / Fiction', 'Books / Fiction / Sci-Fi']
        scifi = result[-1]
        assert scifi['uuid'] == 'scifi'
        assert scifi['name'] == 'Sci-Fi'

    def test_trashed_folder_is_excluded(self, desktop_module, add_metadata):
        folder(add_metadata, 'keep', 'Keep')
        folder(add_metadata, 'gone', 'Gone', parent='trash')

        assert [f['uuid'] for f in desktop_module.get_all_folders()] == ['keep']

    def test_orphaned_folder_appears_at_top_level(self, desktop_module, add_metadata):
        folder(add_metadata, 'lost', 'Lost', parent='deleted-parent-uuid')

        result = desktop_module.get_all_folders()

        assert [(f['uuid'], f['path']) for f in result] == [('lost', 'Lost')]

    def test_pinned_flag_is_reported(self, desktop_module, add_metadata):
        folder(add_metadata, 'a', 'A', pinned=True)
        folder(add_metadata, 'b', 'B')

        pinned = {f['uuid']: f['pinned'] for f in desktop_module.get_all_folders()}

        assert pinned == {'a': True, 'b': False}

    def test_documents_and_broken_metadata_are_ignored(self, desktop_module, desktop, add_metadata):
        add_metadata('doc', type='DocumentType', visibleName='Doc', parent='')
        (desktop / 'broken.metadata').write_text('{not json')

        assert desktop_module.get_all_folders() == []

    def test_parent_cycle_terminates(self, desktop_module, add_metadata):
        folder(add_metadata, 'x', 'X', parent='y')
        folder(add_metadata, 'y', 'Y', parent='x')

        assert len(desktop_module.get_all_folders()) == 2

    def test_missing_desktop_folder_gives_empty_list(self, desktop_module, monkeypatch, tmp_path):
        monkeypatch.setattr(desktop_module, 'get_remarkable_path', lambda: tmp_path / 'absent')

        assert desktop_module.get_all_folders() == []


class TestFindExistingDocument:
    def test_finds_document_by_title_in_the_given_folder(self, desktop_module, add_metadata):
        add_metadata('root-doc', type='DocumentType', visibleName='Dune', parent='')
        add_metadata('shelf-doc', type='DocumentType', visibleName='Dune', parent='shelf')

        assert desktop_module.find_existing_document('Dune', '') == {
            'uuid': 'root-doc', 'title': 'Dune', 'parent': ''}
        assert desktop_module.find_existing_document('Dune', 'shelf')['uuid'] == 'shelf-doc'

    def test_other_titles_and_folders_are_not_matches(self, desktop_module, add_metadata):
        add_metadata('d', type='DocumentType', visibleName='Dune', parent='')
        folder(add_metadata, 'f', 'Dune')

        assert desktop_module.find_existing_document('Emma', '') is None
        assert desktop_module.find_existing_document('Dune', 'elsewhere') is None

    def test_a_folder_with_the_same_name_is_not_a_document(self, desktop_module, add_metadata):
        folder(add_metadata, 'f', 'Dune')

        assert desktop_module.find_existing_document('Dune', '') is None


class TestSendToRemarkable:
    def test_writes_every_companion_file_with_matching_page_counts(
            self, desktop_module, desktop, pdf_factory):
        pdf = pdf_factory(5)

        ok, doc_uuid, message = desktop_module.send_to_remarkable(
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

    def test_no_author_gives_empty_author_list(self, desktop_module, desktop, pdf_factory):
        ok, doc_uuid, _ = desktop_module.send_to_remarkable(str(pdf_factory(1)), 'T')

        assert ok
        assert read_json(desktop / f'{doc_uuid}.content')['documentMetadata']['authors'] == []

    def test_missing_desktop_folder_is_a_failure(self, desktop_module, monkeypatch, tmp_path, pdf_factory):
        monkeypatch.setattr(desktop_module, 'get_remarkable_path', lambda: tmp_path / 'absent')

        ok, doc_uuid, message = desktop_module.send_to_remarkable(str(pdf_factory(1)), 'T')

        assert (ok, doc_uuid) == (False, None)
        assert 'not found' in message

    def test_sent_document_is_found_again_by_title(self, desktop_module, desktop, pdf_factory):
        ok, doc_uuid, _ = desktop_module.send_to_remarkable(str(pdf_factory(2)), 'Emma', 'shelf')

        assert ok
        assert desktop_module.find_existing_document('Emma', 'shelf')['uuid'] == doc_uuid


class TestUpdateExistingDocument:
    def send(self, desktop_module, pdf):
        ok, doc_uuid, message = desktop_module.send_to_remarkable(str(pdf), 'Book')
        assert ok, message
        return doc_uuid

    def stale_modified_time(self, desktop, doc_uuid):
        path = desktop / f'{doc_uuid}.metadata'
        metadata = read_json(path)
        metadata['lastModified'] = '1000'
        path.write_text(json.dumps(metadata))

    def test_growing_adds_page_ids_and_keeps_the_existing_ones(
            self, desktop_module, desktop, pdf_factory):
        doc_uuid = self.send(desktop_module, pdf_factory(3, 'old.pdf'))
        old_pages = read_json(desktop / f'{doc_uuid}.content')['pages']
        new_pdf = pdf_factory(5, 'new.pdf')

        ok, _ = desktop_module.update_existing_document(str(new_pdf), doc_uuid)

        assert ok
        content = read_json(desktop / f'{doc_uuid}.content')
        assert content['pageCount'] == content['originalPageCount'] == 5
        assert len(content['pages']) == 5
        assert content['pages'][:3] == old_pages
        assert content['sizeInBytes'] == str(new_pdf.stat().st_size)
        assert (desktop / f'{doc_uuid}.pdf').read_bytes() == new_pdf.read_bytes()
        assert (desktop / f'{doc_uuid}.pagedata').read_text() == '\n' * 6

    def test_shrinking_drops_trailing_page_ids(self, desktop_module, desktop, pdf_factory):
        doc_uuid = self.send(desktop_module, pdf_factory(5, 'old.pdf'))
        old_pages = read_json(desktop / f'{doc_uuid}.content')['pages']

        ok, _ = desktop_module.update_existing_document(str(pdf_factory(2, 'new.pdf')), doc_uuid)

        assert ok
        content = read_json(desktop / f'{doc_uuid}.content')
        assert content['pageCount'] == content['originalPageCount'] == 2
        assert content['pages'] == old_pages[:2]
        assert (desktop / f'{doc_uuid}.pagedata').read_text() == '\n' * 3

    def test_last_modified_changes_and_reading_position_is_kept(
            self, desktop_module, desktop, pdf_factory):
        doc_uuid = self.send(desktop_module, pdf_factory(3, 'old.pdf'))
        self.stale_modified_time(desktop, doc_uuid)
        path = desktop / f'{doc_uuid}.metadata'
        metadata = read_json(path)
        metadata['lastOpenedPage'] = 2
        path.write_text(json.dumps(metadata))
        before = int(time.time() * 1000)

        ok, _ = desktop_module.update_existing_document(str(pdf_factory(4, 'new.pdf')), doc_uuid)

        assert ok
        metadata = read_json(path)
        assert int(metadata['lastModified']) >= before
        assert metadata['lastOpenedPage'] == 2

    def test_missing_desktop_folder_is_a_failure(self, desktop_module, monkeypatch, tmp_path, pdf_factory):
        monkeypatch.setattr(desktop_module, 'get_remarkable_path', lambda: tmp_path / 'absent')

        ok, message = desktop_module.update_existing_document(str(pdf_factory(1)), 'x')

        assert ok is False
        assert 'not found' in message


class TestGetAllDocumentsWithProgress:
    def document(self, desktop, add_metadata, uuid, title, page, pages, parent='', opened='0'):
        add_metadata(uuid, type='DocumentType', visibleName=title, parent=parent,
                     lastOpenedPage=page, lastOpened=opened)
        (desktop / f'{uuid}.content').write_text(json.dumps({'pageCount': pages}))

    def test_progress_is_on_a_0_to_100_scale_with_a_1_based_page(
            self, desktop_module, desktop, add_metadata):
        self.document(desktop, add_metadata, 'a', 'A', page=0, pages=4)
        self.document(desktop, add_metadata, 'b', 'B', page=2, pages=8)
        self.document(desktop, add_metadata, 'c', 'C', page=9, pages=10)

        docs = {d['uuid']: d for d in desktop_module.get_all_documents_with_progress()}

        assert (docs['a']['page'], docs['a']['total_pages'], docs['a']['progress']) == (1, 4, 25.0)
        assert (docs['b']['page'], docs['b']['progress']) == (3, 37.5)
        assert (docs['c']['page'], docs['c']['progress']) == (10, 100.0)

    def test_last_read_is_a_utc_datetime(self, desktop_module, desktop, add_metadata):
        self.document(desktop, add_metadata, 'a', 'A', 0, 2, opened='1700000000000')
        self.document(desktop, add_metadata, 'b', 'B', 0, 2)

        docs = {d['uuid']: d for d in desktop_module.get_all_documents_with_progress()}

        assert docs['a']['last_read'] == datetime(2023, 11, 14, 22, 13, 20, tzinfo=timezone.utc)
        assert docs['b']['last_read'] is None

    def test_folder_filter(self, desktop_module, desktop, add_metadata):
        self.document(desktop, add_metadata, 'root', 'Root', 0, 2, parent='')
        self.document(desktop, add_metadata, 'shelf', 'Shelf', 0, 2, parent='f1')
        folder(add_metadata, 'f1', 'F1')

        def uuids(**kwargs):
            return sorted(d['uuid'] for d in desktop_module.get_all_documents_with_progress(**kwargs))

        assert uuids() == ['root', 'shelf']
        assert uuids(folder_uuid='') == ['root']
        assert uuids(folder_uuid='f1') == ['shelf']

    def test_document_without_content_file_has_zero_progress(
            self, desktop_module, add_metadata):
        add_metadata('a', type='DocumentType', visibleName='A', parent='', lastOpenedPage=3)

        (doc,) = desktop_module.get_all_documents_with_progress()

        assert (doc['total_pages'], doc['progress'], doc['page']) == (0, 0.0, 4)


class TestPdfPageCount:
    def test_counts_generated_pdfs(self, desktop_module, pdf_factory):
        for pages in (1, 2, 7):
            assert desktop_module.get_pdf_page_count(str(pdf_factory(pages))) == pages


class TestPageCountFromPodofo:
    """Intent: the page count is the page tree's, read with calibre's podofo."""

    def test_unused_page_object_is_not_counted(self, desktop_module, pdf_factory):
        pdf = pdf_factory(189, unused_page_objects=1)

        assert desktop_module.get_pdf_page_count(str(pdf)) == 189

    def test_send_writes_the_tree_count_and_one_id_per_page(self, desktop_module, desktop, pdf_factory):
        ok, doc_uuid, message = desktop_module.send_to_remarkable(
            str(pdf_factory(189, unused_page_objects=1)), 'The Time Machine')

        assert ok, message
        content = read_json(desktop / f'{doc_uuid}.content')
        assert (content['pageCount'], content['originalPageCount'], len(content['pages'])) == (189, 189, 189)
        assert (desktop / f'{doc_uuid}.pagedata').read_text() == '\n' * 190

    def test_unreadable_pdf_fails_the_send_and_writes_nothing(self, desktop_module, desktop, tmp_path, logged):
        broken = tmp_path / 'broken.pdf'
        broken.write_bytes(b'not a pdf')

        ok, doc_uuid, message = desktop_module.send_to_remarkable(str(broken), 'Broken')

        assert (ok, doc_uuid) == (False, None)
        assert 'Could not read the number of pages' in message
        assert list(desktop.iterdir()) == []
        assert 'could not read the page count' in logged()

    def test_zero_pages_is_an_error_not_a_default(self, desktop_module, monkeypatch, pdf_factory):
        class Empty:
            def open(self, path):
                pass

            def page_count(self):
                return 0

        monkeypatch.setattr(desktop_module, '_get_podofo',
                            lambda: type('P', (), {'PDFDoc': Empty}))

        with pytest.raises(desktop_module.PageCountError):
            desktop_module.get_pdf_page_count(str(pdf_factory(1)))

    def test_update_with_unreadable_pdf_keeps_the_existing_document(
            self, desktop_module, desktop, pdf_factory, tmp_path, logged):
        ok, doc_uuid, _ = desktop_module.send_to_remarkable(str(pdf_factory(3)), 'Dune')
        before = {p.name: p.read_bytes() for p in desktop.iterdir() if p.is_file()}
        broken = tmp_path / 'broken.pdf'
        broken.write_bytes(b'nope')

        ok, message = desktop_module.update_existing_document(str(broken), doc_uuid)

        assert not ok
        assert {p.name: p.read_bytes() for p in desktop.iterdir() if p.is_file()} == before


class TestNoHalfDocuments:
    """Intent: a failed step leaves no files of the new document behind."""

    def test_success_leaves_only_final_names(self, desktop_module, desktop, pdf_factory):
        ok, doc_uuid, _ = desktop_module.send_to_remarkable(str(pdf_factory(2)), 'T')

        assert ok
        assert not [p for p in desktop.iterdir() if p.name.endswith('.part')]

    def test_metadata_is_the_last_file_to_appear(self, desktop_module, desktop, pdf_factory, monkeypatch):
        order = []
        real_replace = desktop_module.os.replace

        def spy(src, dst):
            order.append(str(dst).rsplit('/', 1)[-1])
            real_replace(src, dst)

        monkeypatch.setattr(desktop_module.os, 'replace', spy)

        ok, doc_uuid, _ = desktop_module.send_to_remarkable(str(pdf_factory(2)), 'T')

        assert ok
        assert order[-1] == f'{doc_uuid}.metadata'

    @pytest.mark.parametrize('failing_step', ['content', 'rename'])
    def test_failure_removes_everything_written(
            self, desktop_module, desktop, pdf_factory, monkeypatch, logged, failing_step):
        if failing_step == 'content':
            def broken_dump(*args, **kwargs):
                raise OSError('disk full')
            monkeypatch.setattr(desktop_module.json, 'dump', broken_dump)
        else:
            real_replace = desktop_module.os.replace
            calls = []

            def flaky(src, dst):
                calls.append(dst)
                if len(calls) == 4:
                    raise OSError('locked')
                real_replace(src, dst)
            monkeypatch.setattr(desktop_module.os, 'replace', flaky)

        ok, doc_uuid, message = desktop_module.send_to_remarkable(str(pdf_factory(2)), 'T')

        assert (ok, doc_uuid) == (False, None)
        assert message.startswith('Error:')
        assert list(desktop.iterdir()) == []
        assert 'sending' in logged()

    def test_failed_update_removes_temporary_files_and_keeps_old_ones(
            self, desktop_module, desktop, pdf_factory, monkeypatch):
        ok, doc_uuid, _ = desktop_module.send_to_remarkable(str(pdf_factory(2)), 'T')
        before = {p.name: p.read_bytes() for p in desktop.iterdir() if p.is_file()}

        def broken_dump(*args, **kwargs):
            raise OSError('disk full')
        monkeypatch.setattr(desktop_module.json, 'dump', broken_dump)

        ok, message = desktop_module.update_existing_document(str(pdf_factory(4, name='new.pdf')), doc_uuid)

        assert not ok
        assert {p.name: p.read_bytes() for p in desktop.iterdir() if p.is_file()} == before


class TestSilentFailuresAreLogged:
    """Intent: no bare except or except-pass; calibre's debug log gets a message."""

    def test_unreadable_metadata_is_skipped_and_logged(self, desktop_module, desktop, add_metadata, logged):
        add_metadata('ok', type='CollectionType', visibleName='Ok', parent='')
        (desktop / 'broken.metadata').write_text('{not json')

        assert [f['uuid'] for f in desktop_module.get_all_folders()] == ['ok']
        assert 'broken.metadata' in logged()

    def test_document_search_logs_unreadable_metadata(self, desktop_module, desktop, logged):
        (desktop / 'broken.metadata').write_text('{not json')

        assert desktop_module.find_existing_document('Dune') is None
        assert 'broken.metadata' in logged()

    def test_progress_logs_an_invalid_last_opened_value(self, desktop_module, desktop, add_metadata, logged):
        add_metadata('d', type='DocumentType', visibleName='D', parent='', lastOpened='soon', lastOpenedPage=0)

        (doc,) = desktop_module.get_all_documents_with_progress()

        assert doc['last_read'] is None
        assert 'soon' in logged()


class TestStagingOrder:
    """Intent: the desktop app lists a document only through its .metadata file,
    so an update renames .metadata last (see desktop._publish)."""

    def test_update_stages_pagedata_before_metadata(self, desktop_module, desktop, pdf_factory, monkeypatch):
        ok, doc_uuid, _ = desktop_module.send_to_remarkable(str(pdf_factory(2)), 'T')
        order = []
        real_replace = desktop_module.os.replace
        monkeypatch.setattr(desktop_module.os, 'replace',
                            lambda src, dst: (order.append(str(dst).rsplit('/', 1)[-1]), real_replace(src, dst)))

        ok, _ = desktop_module.update_existing_document(str(pdf_factory(3, name='new.pdf')), doc_uuid)

        assert ok
        assert order[-1] == f'{doc_uuid}.metadata'
