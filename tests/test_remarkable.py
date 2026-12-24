import json
import time
from datetime import datetime, timezone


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
