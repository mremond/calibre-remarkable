#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Sending books to the reMarkable desktop app, and exporting them as PDFs.

The UI calls these functions one book at a time from a BookRunner thread, so
they block that thread and never the GUI thread. An EPUB is converted in a
separate process by calibre's fork_job (see convert.py).
"""

import os
import shutil

from calibre_plugins.remarkable_sync import desktop
from calibre_plugins.remarkable_sync.util import remove_dir


def process_single_book(book, folder_uuid, settings, update_existing=False, existing_uuid=None):
    """
    Process a single book: convert if needed and send to reMarkable.

    Called from a BookRunner thread, once per book. An EPUB is converted in a
    separate process by fork_job (see convert.py).

    Args:
        book: Dict with 'book_id', 'title', 'author', 'format', 'path'
        folder_uuid: reMarkable folder UUID
        settings: the conversion settings from config.conversion_settings()
        update_existing: If True, update existing document instead of creating new
        existing_uuid: UUID of existing document to update

    Returns:
        tuple: (success, message, doc_uuid) - doc_uuid is None on failure or when updating
    """
    from calibre.utils.ipc.simple_worker import fork_job

    title = book['title']
    author = book['author']
    fmt = book['format']
    path = book['path']

    pdf_path = None
    temp_dir = None

    try:
        if fmt == 'PDF':
            pdf_path = path
        elif fmt == 'EPUB':
            if not settings['auto_convert']:
                return (False, f'{title}: EPUB auto-conversion disabled', None)

            # Run conversion in separate process via fork_job
            result = fork_job(
                'calibre_plugins.remarkable_sync.convert',
                'convert_epub_to_pdf',
                args=(path, title, settings),
                timeout=600
            )

            if result.get('result'):
                data = result['result']
                if data['success']:
                    pdf_path = data['pdf_path']
                    temp_dir = os.path.dirname(pdf_path)
                else:
                    return (False, f'{title}: Conversion failed - {data.get("error", "Unknown error")}', None)
            else:
                return (False, f'{title}: Conversion worker failed', None)

        # Send to reMarkable (update or create new)
        if update_existing and existing_uuid:
            success, message = desktop.update_existing_document(pdf_path, existing_uuid)
            if success:
                return (True, f"Updated '{title}'", existing_uuid)
            else:
                return (False, f'{title}: {message}', None)
        else:
            success, doc_uuid, message = desktop.send_to_remarkable(
                pdf_path, title, folder_uuid, author
            )
            if success:
                return (True, message, doc_uuid)
            else:
                return (False, f'{title}: {message}', None)

    except Exception as e:
        return (False, f'{title}: {str(e)}', None)

    finally:
        # Clean up temp conversion files
        remove_dir(temp_dir)


def build_display_title(title, author, series, series_index):
    """Return the reMarkable document name: 'Series-Number Title - Author'."""
    display_title = title
    if series:
        idx = int(series_index) if series_index == int(series_index) else series_index
        display_title = f"{series}-{idx} {title}"
    if author:
        display_title = f"{display_title} - {author}"
    return display_title


def choose_document_name(template, mi, title, author, series, series_index, formatter=None):
    """Return the document name for a book.

    An empty *template* keeps build_display_title. Otherwise the calibre
    template is evaluated with unsafe_format, because safe_format swallows
    every error and returns the error text, which would become the name.
    Any exception or empty result falls back to build_display_title.
    """
    fallback = build_display_title(title, author, series, series_index)
    if not template or not template.strip():
        return fallback
    try:
        if formatter is None:
            from calibre.ebooks.metadata.book.formatter import SafeFormat
            formatter = SafeFormat()
        name = formatter.unsafe_format(template, mi, mi)
    except Exception:
        return fallback
    name = (name or '').strip()
    return name or fallback


_FILENAME_FORBIDDEN = '<>:"/\\|?*'


def _sanitize_filename(name):
    cleaned = ''.join(c for c in name if c not in _FILENAME_FORBIDDEN).strip()
    return cleaned or 'book'


def _unique_pdf_path(directory, base):
    """Return a path under *directory* for *base*.pdf that does not yet exist.

    Avoids silently clobbering duplicate-titled exports or pre-existing files.
    """
    candidate = os.path.join(directory, f"{base}.pdf")
    if not os.path.exists(candidate):
        return candidate
    i = 2
    while True:
        candidate = os.path.join(directory, f"{base} ({i}).pdf")
        if not os.path.exists(candidate):
            return candidate
        i += 1


def export_single_book(book, output_dir, settings):
    """
    Export a single book as a reMarkable-tuned PDF into output_dir.

    PDF sources are copied as-is; EPUB sources are converted using the same
    pipeline as send_to_remarkable. Does not touch the reMarkable desktop
    app's storage.

    Returns:
        tuple: (success, message, output_path)
    """
    from calibre.utils.ipc.simple_worker import fork_job

    title = book['title']
    fmt = book['format']
    path = book['path']

    output_path = _unique_pdf_path(output_dir, _sanitize_filename(title))
    temp_dir = None

    try:
        if fmt == 'PDF':
            shutil.copy2(path, output_path)
            return (True, f"Exported '{title}'", output_path)

        if fmt == 'EPUB':
            if not settings['auto_convert']:
                return (False, f'{title}: EPUB auto-conversion disabled', None)

            result = fork_job(
                'calibre_plugins.remarkable_sync.convert',
                'convert_epub_to_pdf',
                args=(path, title, settings),
                timeout=600
            )

            data = result.get('result') if result else None
            if not data:
                return (False, f'{title}: Conversion worker failed', None)
            if not data['success']:
                return (False, f'{title}: Conversion failed - {data.get("error", "Unknown error")}', None)

            pdf_path = data['pdf_path']
            temp_dir = os.path.dirname(pdf_path)
            shutil.copy2(pdf_path, output_path)
            return (True, f"Exported '{title}'", output_path)

        return (False, f'{title}: Unsupported format {fmt}', None)

    except Exception as e:
        return (False, f'{title}: {str(e)}', None)

    finally:
        remove_dir(temp_dir)


_NOT_RESTARTED = ("The reMarkable app was closed to add your books and could "
                  "not be restarted. Start it to sync to your device.")


def build_send_summary(success_count, skip_count, error_count, messages,
                       app_was_running, app_restarted, uuid_save_failures):
    """Text for the result dialog of a send.

    Returns (is_error, title, text), or None when there is nothing to show.
    *app_restarted* is whether start_remarkable_app reported success; the app
    is only called restarted then. When the plugin closed the app and could
    not start it again, every outcome says so, even a cancelled run.
    """
    not_restarted = app_was_running and not app_restarted

    if success_count > 0:
        msg = f"Successfully sent {success_count} book(s) to reMarkable."

        if app_was_running and app_restarted:
            msg += "\n\nThe reMarkable app has been restarted to sync your books."
        elif not_restarted:
            msg += "\n\n" + _NOT_RESTARTED
        else:
            msg += "\n\nStart the reMarkable desktop app to sync to your device."

        if uuid_save_failures > 0:
            msg += (f"\n\nCould not save the reMarkable ID in the UUID column for "
                    f"{uuid_save_failures} book(s). Those books will never sync their "
                    "reading position.")

        if skip_count > 0:
            msg += f"\n\nSkipped {skip_count} existing book(s)."

        if error_count > 0:
            msg += f"\n\nFailed to send {error_count} book(s):\n"
            msg += "\n".join(messages[:5])

        return (False, 'Success', msg)

    if skip_count > 0 and error_count == 0:
        result = (False, 'Skipped',
                  f"Skipped {skip_count} existing book(s). No new books sent.")
    elif error_count > 0:
        result = (True, 'Error', "Failed to send book(s):\n" + "\n".join(messages[:5]))
    elif not_restarted:
        return (True, 'reMarkable App Closed', _NOT_RESTARTED)
    else:
        return None

    if not_restarted:
        is_error, title, text = result
        result = (is_error, title, text + "\n\n" + _NOT_RESTARTED)
    return result
