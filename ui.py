#!/usr/bin/env python
# -*- coding: utf-8 -*-

import os
import traceback
from datetime import timezone

from qt.core import (QMenu, QProgressDialog, Qt,
                       QMessageBox, QThread, QFileDialog, pyqtSignal)

from calibre.gui2.actions import InterfaceAction
from calibre.gui2 import error_dialog, info_dialog

from calibre_plugins.remarkable_sync.config import prefs, conversion_settings
from calibre_plugins.remarkable_sync.util import debug_log


class BookRunner(QThread):
    """Runs a job on each book in a worker thread and reports each result.

    job(runner, index, book) returns (success, message, result) for that book,
    or None to end the run. A job reports progress through progress_update and
    asks the main thread about an existing document with ask_existing_reply().
    """

    progress_update = pyqtSignal(int, str)  # (index, label_text)
    book_finished = pyqtSignal(bool, str, object, int)  # (success, message, result, book_id)
    ask_existing = pyqtSignal(int, str, dict)  # (index, title, existing_doc)
    all_done = pyqtSignal()

    def __init__(self, books, job, what):
        QThread.__init__(self)
        self.books = books
        self._job = job
        self._what = what  # 'send' or 'export', for the debug log
        self._cancelled = False
        self._existing_reply = None  # Set by main thread via slot
        self._waiting_for_reply = False

    def cancel(self):
        self._cancelled = True

    def set_existing_reply(self, reply):
        """Called from main thread to answer the existing-document question."""
        self._existing_reply = reply
        self._waiting_for_reply = False

    def ask_existing_reply(self, index, title, existing_doc):
        """Ask the main thread what to do about an existing document, and wait.

        Called from the worker thread. Returns 'update', 'skip' or 'cancel'.
        """
        self._waiting_for_reply = True
        self._existing_reply = None
        self.ask_existing.emit(index, title, existing_doc)
        while self._waiting_for_reply and not self._cancelled:
            self.msleep(50)
        if self._cancelled:
            return 'cancel'
        return self._existing_reply

    def run(self):
        try:
            for i, book in enumerate(self.books):
                if self._cancelled:
                    break
                outcome = self._job(self, i, book)
                if outcome is None:
                    break
                success, message, result = outcome
                self.book_finished.emit(success, message, result, book['book_id'])
                if self._cancelled:
                    break
        except Exception:
            debug_log('the %s worker stopped on an error' % self._what, True)
            self.book_finished.emit(False, 'Unexpected error: ' + traceback.format_exc().strip().splitlines()[-1],
                                    None, -1)
        finally:
            # The main thread restarts the desktop app and closes the progress
            # dialog from all_done, so it must fire whatever happened above.
            self.all_done.emit()


def _send_book(runner, index, book, folder_uuid, settings):
    """Send one book. When it is already on the reMarkable, the main thread decides.

    Returns (success, message, doc_uuid), or None when the run is cancelled.
    """
    from calibre_plugins.remarkable_sync.desktop import find_existing_document
    from calibre_plugins.remarkable_sync.worker import process_single_book

    title = book['title']
    total = len(runner.books)
    runner.progress_update.emit(index, f"Checking ({index+1}/{total}): {title}")
    existing_doc = find_existing_document(title, folder_uuid)

    update_existing = False
    existing_uuid = None
    if existing_doc:
        reply = runner.ask_existing_reply(index, title, existing_doc)
        if reply == 'cancel':
            return None
        if reply == 'skip':
            return (False, 'skipped', None)
        update_existing = True
        existing_uuid = existing_doc['uuid']

    runner.progress_update.emit(index, f"Processing ({index+1}/{total}): {title}")
    return process_single_book(book, folder_uuid, settings,
                               update_existing=update_existing, existing_uuid=existing_uuid)


def _send_book_cloud(runner, index, book, folder_path, settings, client):
    """Send one book to the reMarkable cloud. When it is already there, the main thread decides.

    Returns (success, message, doc_uuid), or None when the run is cancelled.
    """
    from calibre_plugins.remarkable_sync.cloud import CloudError
    from calibre_plugins.remarkable_sync.worker import process_single_book_cloud

    title = book['title']
    total = len(runner.books)
    runner.progress_update.emit(index, f"Checking ({index+1}/{total}): {title}")
    try:
        existing_doc = client.find_document(title, folder_path)
    except CloudError as e:
        return (False, f'{title}: {e}', None)

    update_existing = False
    if existing_doc:
        reply = runner.ask_existing_reply(index, title, existing_doc)
        if reply == 'cancel':
            return None
        if reply == 'skip':
            return (False, 'skipped', None)
        update_existing = True

    runner.progress_update.emit(index, f"Processing ({index+1}/{total}): {title}")
    return process_single_book_cloud(book, folder_path, settings, client,
                                     update_existing=update_existing)


def _export_book(runner, index, book, output_dir, settings):
    """Export one book as a PDF into output_dir. Returns (success, message, path)."""
    from calibre_plugins.remarkable_sync.worker import export_single_book

    runner.progress_update.emit(index, f"Processing ({index+1}/{len(runner.books)}): {book['title']}")
    return export_single_book(book, output_dir, settings)


def _book_file(db, book_id):
    """The file to send for a book: its EPUB, else its PDF.

    An EPUB is preferred so the plugin can make a reMarkable-tuned PDF from it.
    Returns (format_name, file_path), or (None, None) when there is neither.
    """
    for fmt_name in ('EPUB', 'PDF'):
        if db.has_format(book_id, fmt_name):
            path = db.format_abspath(book_id, fmt_name)
            if path and os.path.exists(path):
                return (fmt_name, path)
    return (None, None)


class ReMarkableSyncAction(InterfaceAction):
    name = 'reMarkable Sync'
    action_spec = ('reMarkable Sync', None, 'Send books to reMarkable tablet', None)
    action_type = 'current'

    # Where the run in progress sends to; set by each send, read by _on_all_done.
    _destination = 'desktop'

    def genesis(self):
        # Load plugin icon
        icon = get_icons('images/icon.png', 'reMarkable Sync')
        self.qaction.setIcon(icon)

        # Default action: Send to reMarkable
        self.qaction.triggered.connect(self.send_to_remarkable)

        # Create dropdown menu for additional actions
        self.menu = QMenu(self.gui)
        self.qaction.setMenu(self.menu)

        self.create_menu_actions()

    def create_menu_actions(self):
        """Create menu actions"""
        send_action = self.create_action(
            spec=('Send to reMarkable', None, 'Send selected books to reMarkable', None),
            attr='send_action'
        )
        send_action.triggered.connect(self.send_to_remarkable)
        self.menu.addAction(send_action)

        export_action = self.create_action(
            spec=('Export as PDF...', None,
                  'Export selected books as reMarkable-tuned PDFs', None),
            attr='export_action'
        )
        export_action.triggered.connect(self.export_as_pdf)
        self.menu.addAction(export_action)

        self.menu.addSeparator()

        sync_action = self.create_action(
            spec=('Sync Reading Positions', None, 'Sync reading positions from reMarkable', None),
            attr='sync_action'
        )
        sync_action.triggered.connect(self.sync_positions)
        self.menu.addAction(sync_action)

        self.menu.addSeparator()

        settings_action = self.create_action(
            spec=('Settings...', None, 'Configure reMarkable Sync plugin', None),
            attr='settings_action'
        )
        settings_action.triggered.connect(self.show_settings)
        self.menu.addAction(settings_action)

    def send_to_remarkable(self):
        """Send selected books to reMarkable"""
        if prefs['destination'] == 'cloud':
            return self._send_to_cloud()

        from calibre_plugins.remarkable_sync.app import (
            check_remarkable_app_installed, is_remarkable_app_running,
            stop_remarkable_app
        )

        # Check if reMarkable app is installed
        is_installed, message = check_remarkable_app_installed()
        if not is_installed:
            return error_dialog(self.gui, 'reMarkable App Not Found', message, show=True)

        books = self._selected_books()
        if not books:
            return

        # Stop the desktop app only after validation has passed; _on_all_done
        # restarts it unconditionally so cancels and errors don't leave it closed.
        self._destination = 'desktop'
        self._app_was_running = is_remarkable_app_running()
        if self._app_was_running and not stop_remarkable_app():
            self._app_was_running = False
            return error_dialog(
                self.gui, 'reMarkable App Still Running',
                'The reMarkable desktop app did not quit within 15 seconds, so '
                'nothing was sent. Quit the reMarkable app and try again.',
                show=True)

        folder_uuid = prefs['default_folder_uuid']
        settings = conversion_settings()
        self._start_run(
            books, lambda runner, i, book: _send_book(runner, i, book, folder_uuid, settings),
            'send', 'Sending books to reMarkable...',
            self._on_send_book_finished, self._on_all_done)

    def _send_to_cloud(self):
        """Send selected books to the reMarkable cloud with rmapi."""
        from calibre_plugins.remarkable_sync import cloud

        try:
            client = cloud.make_client(prefs['rmapi_path'])
        except cloud.CloudError as e:
            return error_dialog(self.gui, 'reMarkable Cloud', str(e), show=True)

        books = self._selected_books()
        if not books:
            return

        self._destination = 'cloud'
        self._app_was_running = False
        folder_path = prefs['cloud_folder']
        settings = conversion_settings()
        self._start_run(
            books, lambda runner, i, book: _send_book_cloud(
                runner, i, book, folder_path, settings, client),
            'send', 'Sending books to the reMarkable cloud...',
            self._on_send_book_finished, self._on_all_done)

    def _selected_books(self):
        """The books to send for the selection, or None after telling the user why not."""
        ids = self.gui.library_view.get_selected_ids()
        if not ids:
            error_dialog(self.gui, 'No selection', 'No books selected', show=True)
            return None

        self._db = self.gui.current_db.new_api
        books = self._collect_books(ids)
        if not books:
            error_dialog(self.gui, 'No valid books',
                         'No books with PDF or EPUB format found', show=True)
            return None
        return books

    def _start_run(self, books, job, what, label, on_book_finished, on_done):
        """Open the progress dialog and start a BookRunner over *books*."""
        self._success_count = 0
        self._error_count = 0
        self._skip_count = 0
        self._uuid_save_failures = 0
        self._messages = []

        self._progress = QProgressDialog(label, 'Cancel', 0, len(books), self.gui)
        self._progress.setWindowTitle('reMarkable Sync')
        self._progress.setWindowModality(Qt.WindowModality.WindowModal)
        self._progress.setMinimumDuration(0)
        self._progress.setAutoClose(False)
        self._progress.setAutoReset(False)
        self._progress.show()

        self._worker = BookRunner(books, job, what)
        self._worker.progress_update.connect(self._on_progress_update)
        self._worker.book_finished.connect(on_book_finished)
        self._worker.ask_existing.connect(self._on_ask_existing)
        self._worker.all_done.connect(on_done)
        self._progress.canceled.connect(self._worker.cancel)
        self._worker.start()

    def _on_progress_update(self, index, label_text):
        self._progress.setValue(index)
        self._progress.setLabelText(label_text)

    def _tally(self, success, message):
        if message == 'skipped':
            self._skip_count += 1
        elif success:
            self._success_count += 1
        else:
            self._error_count += 1
            self._messages.append(message)

    def _on_send_book_finished(self, success, message, doc_uuid, book_id):
        self._tally(success, message)
        if success and isinstance(doc_uuid, dict):
            # A cloud send: keep the page count for the progress of Sync Reading Positions.
            pages = doc_uuid['pages']
            doc_uuid = doc_uuid['uuid']
            if pages:
                counts = dict(prefs['cloud_page_counts'])
                counts[doc_uuid] = pages
                prefs['cloud_page_counts'] = counts
        if success:
            col_rm_uuid = prefs['col_rm_uuid']
            if col_rm_uuid and doc_uuid:
                try:
                    self._db.set_field(col_rm_uuid, {book_id: doc_uuid})
                except Exception:
                    self._uuid_save_failures += 1
                    debug_log('could not save the reMarkable id of book %s in column %s'
                              % (book_id, col_rm_uuid), True)

    def _on_ask_existing(self, index, title, existing_doc):
        """Handle existing document question on main thread."""
        self._progress.hide()
        reply = QMessageBox.question(
            self.gui,
            'Document Exists',
            f"'{title}' already exists on reMarkable.\n\n"
            "Do you want to update it? (Only the PDF will be replaced, "
            "annotations and reading position will be preserved.)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes
        )
        self._progress.show()

        if reply == QMessageBox.StandardButton.Cancel:
            self._worker.set_existing_reply('cancel')
        elif reply == QMessageBox.StandardButton.No:
            self._worker.set_existing_reply('skip')
        else:
            self._worker.set_existing_reply('update')

    def _close_progress(self):
        self._progress.setValue(self._progress.maximum())
        self._progress.close()

    def _on_all_done(self):
        """Handle completion of all book processing."""
        from calibre_plugins.remarkable_sync.app import start_remarkable_app
        from calibre_plugins.remarkable_sync.worker import build_send_summary

        self._close_progress()

        success_count = self._success_count
        error_count = self._error_count
        skip_count = self._skip_count
        messages = self._messages
        app_was_running = self._app_was_running

        # Always restart the desktop app if we stopped it, so cancels and
        # error-only runs don't leave the user without their app.
        app_restarted = app_was_running and start_remarkable_app()

        summary = build_send_summary(
            success_count, skip_count, error_count, messages,
            app_was_running, app_restarted, self._uuid_save_failures,
            destination=self._destination)
        if summary is None:
            return
        is_error, title, text = summary
        if is_error:
            error_dialog(self.gui, title, text, show=True)
        else:
            info_dialog(self.gui, title, text, show=True)

    def sync_positions(self):
        """Sync reading positions from reMarkable to Calibre custom columns"""
        from calibre_plugins.remarkable_sync.desktop import get_all_documents_with_progress

        # UUID column is required for sync
        col_rm_uuid = prefs['col_rm_uuid']
        if not col_rm_uuid:
            return error_dialog(
                self.gui, 'UUID Column Required',
                'Please configure the reMarkable UUID column in Settings first.\n\n'
                'This column stores the document ID and is required to safely sync positions.',
                show=True
            )

        col_progress = prefs['col_progress']
        col_page = prefs['col_page']
        col_last_read = prefs['col_last_read']

        if not any([col_progress, col_page, col_last_read]):
            return error_dialog(
                self.gui, 'No Columns Configured',
                'Please configure at least one column for Progress, Current Page, or Last Read.',
                show=True
            )

        # Get documents from the configured reMarkable folder only
        if prefs['destination'] == 'cloud':
            rm_documents = self._cloud_documents()
            if rm_documents is None:
                return
        else:
            rm_documents = get_all_documents_with_progress(prefs['default_folder_uuid'])
        if not rm_documents:
            return info_dialog(
                self.gui, 'No Documents',
                'No documents found in the configured reMarkable folder.',
                show=True
            )

        # Build a lookup of reMarkable documents by UUID
        rm_by_uuid = {doc['uuid']: doc for doc in rm_documents}

        # Get the database
        db = self.gui.current_db.new_api

        # Find all books that have a reMarkable UUID set
        book_ids = db.search(f'{col_rm_uuid}:~.+', '')  # Books with non-empty UUID

        synced_count = 0
        not_on_rm = 0
        error_count = 0
        error_messages = []

        for book_id in book_ids:
            try:
                book_uuid = db.field_for(col_rm_uuid, book_id)
                if not book_uuid:
                    continue

                # Find matching document on reMarkable
                doc = rm_by_uuid.get(book_uuid)
                if not doc:
                    not_on_rm += 1
                    continue

                # Check if existing data is more recent - skip if so.
                # doc['last_read'] is tz-aware UTC; Calibre custom-column datetimes
                # are often naive, so normalize both to UTC-aware before comparing.
                if col_last_read and doc['last_read']:
                    existing_date = db.field_for(col_last_read, book_id)
                    if existing_date is not None:
                        if existing_date.tzinfo is None:
                            existing_date = existing_date.replace(tzinfo=timezone.utc)
                        if existing_date > doc['last_read']:
                            continue  # Skip - existing data is more recent

                if col_progress and doc['progress'] is not None:
                    db.set_field(col_progress, {book_id: doc['progress']})
                if col_page:
                    db.set_field(col_page, {book_id: doc['page']})
                if col_last_read and doc['last_read']:
                    db.set_field(col_last_read, {book_id: doc['last_read']})
                synced_count += 1
            except Exception as e:
                error_count += 1
                if len(error_messages) < 5:
                    error_messages.append(f"book {book_id}: {e}")

        # Refresh the GUI to show updated values
        self.gui.library_view.model().refresh()

        # Show results
        msg = f"Synced reading positions for {synced_count} book(s)."
        if not_on_rm > 0:
            msg += f"\n\n{not_on_rm} book(s) not found on reMarkable (may have been deleted)."
        if error_count > 0:
            msg += f"\n\nFailed to sync {error_count} book(s):\n" + "\n".join(error_messages)

        if error_count > 0 and synced_count == 0:
            error_dialog(self.gui, 'Sync Failed', msg, show=True)
        else:
            info_dialog(self.gui, 'Sync Complete', msg, show=True)

    def _cloud_documents(self):
        """The documents of the cloud folder with page and progress, or None after telling why not.

        Blocks the GUI thread for one rmapi call (at most its 60 s timeout).
        """
        from calibre_plugins.remarkable_sync import cloud
        from calibre_plugins.remarkable_sync.desktop import get_remarkable_path

        try:
            client = cloud.make_client(prefs['rmapi_path'])
            documents = client.list_documents(prefs['cloud_folder'])
        except cloud.CloudError as e:
            error_dialog(self.gui, 'reMarkable Cloud', str(e), show=True)
            return None
        return cloud.add_progress(documents, prefs['cloud_page_counts'], str(get_remarkable_path()))

    def show_settings(self):
        """Open the plugin settings dialog"""
        self.interface_action_base_plugin.do_user_config(self.gui)

    def _collect_books(self, ids):
        """Build the list of book dicts consumed by the worker threads."""
        from calibre_plugins.remarkable_sync.worker import choose_document_name
        template = prefs['filename_template']
        books = []
        for book_id in ids:
            mi = self._db.get_metadata(book_id)
            fmt, path = _book_file(self._db, book_id)
            if not (fmt and path):
                continue

            author = mi.authors[0] if mi.authors else None
            display_title = choose_document_name(
                template, mi, mi.title, author, mi.series, mi.series_index)

            books.append({
                'book_id': book_id,
                'title': display_title,
                'author': author,
                'format': fmt,
                'path': path,
            })
        return books

    def export_as_pdf(self):
        """Export selected books as reMarkable-tuned PDFs to a chosen folder."""
        ids = self.gui.library_view.get_selected_ids()
        if not ids:
            return error_dialog(self.gui, 'No selection',
                                'No books selected', show=True)

        self._db = self.gui.current_db.new_api
        books = self._collect_books(ids)
        if not books:
            return error_dialog(self.gui, 'No valid books',
                                'No books with PDF or EPUB format found', show=True)

        output_dir = QFileDialog.getExistingDirectory(
            self.gui, 'Choose folder to save PDFs', ''
        )
        if not output_dir:
            return

        self._output_dir = output_dir
        settings = conversion_settings()
        self._start_run(
            books, lambda runner, i, book: _export_book(runner, i, book, output_dir, settings),
            'export', 'Exporting books as PDF...',
            self._on_export_book_finished, self._on_export_done)

    def _on_export_book_finished(self, success, message, output_path, book_id):
        self._tally(success, message)

    def _on_export_done(self):
        self._close_progress()

        if self._success_count > 0:
            msg = (f"Exported {self._success_count} PDF(s) to\n"
                   f"{self._output_dir}")
            if self._error_count > 0:
                msg += (f"\n\nFailed to export {self._error_count} book(s):\n"
                        + "\n".join(self._messages[:5]))
            info_dialog(self.gui, 'Export Complete', msg, show=True)
        elif self._error_count > 0:
            error_dialog(
                self.gui, 'Export Failed',
                "No books were exported.\n\n" + "\n".join(self._messages[:5]),
                show=True
            )
