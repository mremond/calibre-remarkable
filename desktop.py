#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
The reMarkable desktop app's document format.

The app keeps each document as files named by its UUID in one folder: .metadata
(name, parent folder, type), .content (pages), .pagedata, .local, the PDF and a
thumbnails folder. This module is the only code that reads or writes those files.
Finding, quitting and starting the app is in app.py.
"""

import json
import os
import shutil
import time
import uuid as uuid_module
from pathlib import Path

from calibre_plugins.remarkable_sync.util import debug_log


def get_remarkable_path():
    """Get platform-specific reMarkable desktop app path"""
    if os.name == 'nt':  # Windows
        app_data = os.getenv('APPDATA')
        return Path(app_data) / 'remarkable' / 'desktop'
    elif os.uname().sysname == 'Darwin':  # macOS
        return Path.home() / 'Library/Containers/com.remarkable.desktop/Data/Library/Application Support/remarkable/desktop'
    else:  # Linux
        return Path.home() / '.local/share/remarkable/desktop'


def get_all_folders():
    """Get all (non-trashed) folders from reMarkable, with full paths.

    Each entry has ``uuid``, ``name`` (leaf), ``path`` (slash-joined
    visibleName chain from the top, e.g. "Books / Fiction"), and
    ``pinned``. Trashed folders are excluded. Orphaned folders (parent
    UUID points to something that's gone) appear at the top level.
    """
    rm_path = get_remarkable_path()

    if not rm_path.exists():
        return []

    by_uuid = {}
    for metadata_file in rm_path.glob('*.metadata'):
        try:
            with open(metadata_file) as f:
                metadata = json.load(f)
        except Exception:
            debug_log('skipping unreadable metadata file %s' % metadata_file, True)
            continue
        if metadata.get('type') != 'CollectionType':
            continue
        if metadata.get('parent', '') == 'trash':
            continue
        uuid = metadata_file.stem
        by_uuid[uuid] = {
            'uuid': uuid,
            'name': metadata.get('visibleName', 'Unknown'),
            'parent': metadata.get('parent', ''),
            'pinned': metadata.get('pinned', False),
        }

    def build_path(uuid):
        parts = []
        seen = set()
        current = uuid
        while current and current in by_uuid and current not in seen:
            seen.add(current)
            node = by_uuid[current]
            parts.append(node['name'])
            current = node['parent']
        return list(reversed(parts))

    folders = []
    for uuid, node in by_uuid.items():
        path_parts = build_path(uuid)
        folders.append({
            'uuid': uuid,
            'name': node['name'],
            'path': ' / '.join(path_parts),
            'pinned': node['pinned'],
        })

    folders.sort(key=lambda x: x['path'].lower())
    return folders


class PageCountError(Exception):
    """The page count of a PDF could not be read."""


def _get_podofo():
    from calibre.utils.podofo import get_podofo
    return get_podofo()


def get_pdf_page_count(pdf_path):
    """Number of pages in the PDF, read with calibre's podofo.

    Raises PageCountError when the file cannot be opened or reports no pages.
    """
    try:
        doc = _get_podofo().PDFDoc()
        doc.open(str(pdf_path))
        count = doc.page_count()
    except Exception as e:
        debug_log('could not read the page count of %s' % pdf_path, True)
        raise PageCountError(
            "Could not read the number of pages of the PDF (%s)" % e) from e
    if not isinstance(count, int) or count < 1:
        raise PageCountError("The PDF reports %r pages" % (count,))
    return count


def find_existing_document(title, folder_uuid=''):
    """
    Find an existing document by title in the reMarkable directory.

    Args:
        title: Document title to search for
        folder_uuid: Optional folder to search in (empty string for root)

    Returns:
        dict with 'uuid', 'title', 'parent' or None if not found
    """
    rm_path = get_remarkable_path()

    if not rm_path.exists():
        return None

    for metadata_file in rm_path.glob('*.metadata'):
        try:
            with open(metadata_file) as f:
                metadata = json.load(f)

            if (metadata.get('type') == 'DocumentType' and
                metadata.get('visibleName') == title and
                metadata.get('parent', '') == folder_uuid):

                return {
                    'uuid': metadata_file.stem,
                    'title': metadata.get('visibleName'),
                    'parent': metadata.get('parent', '')
                }
        except Exception:
            debug_log('skipping unreadable metadata file %s' % metadata_file, True)
            continue

    return None


def _write_json(path, data):
    with open(path, 'w') as f:
        json.dump(data, f, indent=4)


def _stage(staged, rm_path, doc_uuid, suffix):
    """Register a temporary path for ``<doc_uuid><suffix>`` and return it."""
    final = rm_path / f"{doc_uuid}{suffix}"
    temp = rm_path / f"{doc_uuid}{suffix}.part"
    staged.append((temp, final))
    return temp


def _publish(staged):
    """Rename staged (temporary_path, final_path) pairs into place, in order.

    The desktop app only lists a document through its .metadata file, so
    callers stage it last. Cleanup after a failure is the caller's.
    """
    for temp, final in staged:
        os.replace(temp, final)


def _discard(paths):
    for path in paths:
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            elif os.path.lexists(path):
                os.remove(path)
        except OSError:
            debug_log('could not remove %s' % path, True)


def update_existing_document(pdf_path, doc_uuid):
    """
    Update an existing document's PDF file only.
    Preserves metadata, annotations, and reading position.

    Args:
        pdf_path: Path to new PDF file
        doc_uuid: UUID of existing document

    Returns:
        tuple: (success, message)
    """
    rm_path = get_remarkable_path()

    if not rm_path.exists():
        return (False, "reMarkable directory not found")

    staged = []
    try:
        # Get new page count
        new_page_count = get_pdf_page_count(pdf_path)
        new_file_size = os.path.getsize(pdf_path)

        def stage(suffix):
            return _stage(staged, rm_path, doc_uuid, suffix)

        shutil.copy(pdf_path, stage('.pdf'))

        # Update .content with new page count and size
        content_path = rm_path / f"{doc_uuid}.content"
        if content_path.exists():
            with open(content_path) as f:
                content = json.load(f)

            old_page_count = content.get('pageCount', 0)

            # If page count changed, generate new page UUIDs for additional pages
            if new_page_count > old_page_count:
                existing_pages = content.get('pages', [])
                for _ in range(new_page_count - old_page_count):
                    existing_pages.append(str(uuid_module.uuid4()))
                content['pages'] = existing_pages
            elif new_page_count < old_page_count:
                content['pages'] = content.get('pages', [])[:new_page_count]

            content['pageCount'] = new_page_count
            content['originalPageCount'] = new_page_count
            content['sizeInBytes'] = str(new_file_size)

            _write_json(stage('.content'), content)

        # Update .pagedata if page count changed
        pagedata_path = rm_path / f"{doc_uuid}.pagedata"
        if pagedata_path.exists():
            with open(stage('.pagedata'), 'w') as f:
                f.write('\n' * (new_page_count + 1))

        # Update .metadata lastModified timestamp
        metadata_path = rm_path / f"{doc_uuid}.metadata"
        if metadata_path.exists():
            with open(metadata_path) as f:
                metadata = json.load(f)

            metadata['lastModified'] = str(int(time.time() * 1000))

            _write_json(stage('.metadata'), metadata)

        # The old files stay valid until their rename; only temporary files are removed.
        _publish(staged)
        return (True, "Document updated successfully")

    except Exception as e:
        _discard([t for t, _ in staged])
        debug_log('updating %s failed' % doc_uuid, True)
        return (False, f"Error updating document: {str(e)}")


def send_to_remarkable(pdf_path, title, folder_uuid='', author=None):
    """
    Send PDF to reMarkable desktop app

    Every file is first written under a temporary name and renamed at the end,
    .metadata last, so the desktop app never sees a half-written document and
    a failed step leaves nothing behind.

    Returns:
        tuple: (success, uuid, message)
    """
    rm_path = get_remarkable_path()

    if not rm_path.exists():
        return (False, None, f"reMarkable desktop app directory not found at {rm_path}")

    try:
        page_count = get_pdf_page_count(pdf_path)
    except PageCountError as e:
        return (False, None, str(e))

    doc_uuid = str(uuid_module.uuid4())
    page_uuids = [str(uuid_module.uuid4()) for _ in range(page_count)]
    staged = []

    def stage(suffix):
        return _stage(staged, rm_path, doc_uuid, suffix)

    try:
        file_size = os.path.getsize(pdf_path)

        shutil.copy(pdf_path, stage('.pdf'))

        timestamp_ms = str(int(time.time() * 1000))
        metadata = {
            "createdTime": timestamp_ms,
            "lastModified": timestamp_ms,
            "lastOpened": timestamp_ms,
            "lastOpenedPage": 0,
            "new": True,
            "parent": folder_uuid,
            "pinned": False,
            "source": "",
            "type": "DocumentType",
            "visibleName": title
        }

        content = {
            "coverPageNumber": 0,
            "customZoomCenterX": 0,
            "customZoomCenterY": 936,
            "customZoomOrientation": "portrait",
            "customZoomPageHeight": 1872,
            "customZoomPageWidth": 1404,
            "customZoomScale": 1,
            "documentMetadata": {
                "authors": [author] if author else [],
                "title": title
            },
            "extraMetadata": {},
            "fileType": "pdf",
            "fontName": "",
            "formatVersion": 1,
            "lineHeight": -1,
            "margins": 125,
            "orientation": "portrait",
            "originalPageCount": page_count,
            "pageCount": page_count,
            "pageTags": [],
            "pages": page_uuids,
            "sizeInBytes": str(file_size),
            "tags": [],
            "textAlignment": "justify",
            "textScale": 1,
            "zoomMode": "bestFit"
        }

        _write_json(stage('.content'), content)
        _write_json(stage('.local'), {"contentFormatVersion": 1})

        with open(stage('.pagedata'), 'w') as f:
            f.write('\n' * (page_count + 1))

        # Annotation and thumbnail folders
        for suffix in ('', '.thumbnails'):
            stage(suffix).mkdir()

        _write_json(stage('.metadata'), metadata)

        _publish(staged)
        return (True, doc_uuid, f"Successfully sent '{title}' to reMarkable")

    except Exception as e:
        _discard([t for t, _ in staged] + [f for _, f in staged])
        debug_log('sending %r failed' % title, True)
        return (False, None, f"Error: {str(e)}")


def get_all_documents_with_progress(folder_uuid=None):
    """
    Get documents from reMarkable with their reading progress.

    Args:
        folder_uuid: If provided, only return documents in this folder.
                     Empty string means root folder.

    Returns:
        list of dicts with 'uuid', 'title', 'page', 'total_pages', 'progress', 'last_read'
    """
    rm_path = get_remarkable_path()

    if not rm_path.exists():
        return []

    documents = []

    for metadata_file in rm_path.glob('*.metadata'):
        try:
            with open(metadata_file) as f:
                metadata = json.load(f)

            # Only process documents (not folders)
            if metadata.get('type') != 'DocumentType':
                continue

            # Filter by folder if specified
            if folder_uuid is not None:
                doc_parent = metadata.get('parent', '')
                if doc_parent != folder_uuid:
                    continue

            doc_uuid = metadata_file.stem
            title = metadata.get('visibleName', '')
            current_page = metadata.get('lastOpenedPage', 0) + 1  # Convert from 0-indexed to 1-indexed
            last_opened_ms = metadata.get('lastOpened', '0')

            # Get total pages from .content file
            content_path = rm_path / f"{doc_uuid}.content"
            total_pages = 0
            if content_path.exists():
                try:
                    with open(content_path) as f:
                        content = json.load(f)
                    total_pages = content.get('pageCount', 0)
                except Exception:
                    debug_log('could not read %s' % content_path, True)

            # Calculate progress as 0-100 percentage (compatible with Reading Goal)
            progress = 0.0
            if total_pages > 0:
                progress = round((current_page / total_pages) * 100, 1)

            # Convert timestamp (milliseconds since epoch, reMarkable uses UTC)
            last_read = None
            if last_opened_ms and last_opened_ms != '0':
                try:
                    from datetime import datetime, timezone
                    last_read = datetime.fromtimestamp(int(last_opened_ms) / 1000, tz=timezone.utc)
                except Exception:
                    debug_log('invalid lastOpened value %r in %s' % (last_opened_ms, metadata_file), True)

            documents.append({
                'uuid': doc_uuid,
                'title': title,
                'page': current_page,
                'total_pages': total_pages,
                'progress': progress,
                'last_read': last_read,
            })

        except Exception:
            debug_log('skipping unreadable metadata file %s' % metadata_file, True)
            continue

    return documents
