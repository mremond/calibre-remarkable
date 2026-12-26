#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
The cloud part of the settings dialog: install rmapi, pair, dissociate and pick a folder.

Each step runs rmapi or a download, so it runs in a thread and never blocks the
GUI. What a step does is in cloud.py and rmapi_install.py.
"""

from qt.core import (QComboBox, QDesktopServices, QGroupBox, QHBoxLayout, QLabel,
                     QLineEdit, QMessageBox, QPushButton, QThread, QUrl, QVBoxLayout,
                     pyqtSignal)

from calibre.gui2 import error_dialog, info_dialog

from calibre_plugins.remarkable_sync import cloud, rmapi_install
from calibre_plugins.remarkable_sync.config import prefs

RELEASES_URL = 'https://github.com/ddvk/rmapi/releases'

_SOURCES = {
    'setting': 'rmapi from the path below',
    'installed': 'rmapi %s, installed by this plugin' % rmapi_install.RMAPI_VERSION,
}


class _Job(QThread):
    """Runs *func* off the GUI thread and reports (result, error)."""

    done = pyqtSignal(object, object)

    def __init__(self, func):
        QThread.__init__(self)
        self._func = func

    def run(self):
        try:
            self.done.emit(self._func(), None)
        except Exception as e:
            self.done.emit(None, e)


class CloudSettings(QGroupBox):

    def __init__(self, parent=None):
        QGroupBox.__init__(self, 'reMarkable Cloud (experimental)', parent)
        self._job = None
        layout = QVBoxLayout()
        self.setLayout(layout)

        warning = QLabel(
            'Sends books through the reMarkable cloud with rmapi, an unofficial '
            'program. reMarkable does not publish this protocol and may change it; '
            'the desktop app destination keeps working meanwhile.')
        warning.setWordWrap(True)
        layout.addWidget(warning)

        self.engine_label = QLabel()
        self.engine_label.setWordWrap(True)
        layout.addWidget(self.engine_label)

        engine_buttons = QHBoxLayout()
        self.install_button = QPushButton('Install rmapi %s' % rmapi_install.RMAPI_VERSION)
        self.install_button.clicked.connect(self.install_rmapi)
        engine_buttons.addWidget(self.install_button)
        releases = QLabel('<a href="%s">rmapi releases</a>' % RELEASES_URL)
        releases.setOpenExternalLinks(True)
        engine_buttons.addWidget(releases)
        engine_buttons.addStretch()
        layout.addLayout(engine_buttons)

        path_label = QLabel('Path of an rmapi you installed (optional, replaces the download):')
        path_label.setWordWrap(True)
        layout.addWidget(path_label)
        self.rmapi_path = QLineEdit()
        self.rmapi_path.setText(prefs['rmapi_path'])
        self.rmapi_path.editingFinished.connect(self.refresh_status)
        layout.addWidget(self.rmapi_path)

        self.pairing_label = QLabel()
        self.pairing_label.setWordWrap(True)
        layout.addWidget(self.pairing_label)

        pair_row = QHBoxLayout()
        connect_button = QPushButton('Open the connect page')
        connect_button.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(cloud.CONNECT_URL)))
        pair_row.addWidget(connect_button)
        self.code = QLineEdit()
        self.code.setPlaceholderText('8-character code')
        self.code.setMaxLength(8)
        self.code.setEchoMode(QLineEdit.EchoMode.Password)
        pair_row.addWidget(self.code)
        self.pair_button = QPushButton('Pair')
        self.pair_button.clicked.connect(self.pair)
        pair_row.addWidget(self.pair_button)
        self.dissociate_button = QPushButton('Dissociate')
        self.dissociate_button.clicked.connect(self.dissociate)
        pair_row.addWidget(self.dissociate_button)
        layout.addLayout(pair_row)

        layout.addWidget(QLabel('Folder for new books in the cloud:'))
        folder_row = QHBoxLayout()
        self.folder_combo = QComboBox()
        self.folder_combo.addItem('/ (top level)', '/')
        folder_row.addWidget(self.folder_combo, 1)
        self.folder_button = QPushButton('Refresh Folders')
        self.folder_button.clicked.connect(self.refresh_folders)
        folder_row.addWidget(self.folder_button)
        layout.addLayout(folder_row)
        self._select_folder(prefs['cloud_folder'])

        self.refresh_status()

    def _buttons(self):
        return (self.install_button, self.pair_button, self.dissociate_button,
                self.folder_button)

    def _run(self, func, on_done):
        """Run *func* in a thread with the buttons off; call on_done(result, error) on the GUI thread."""
        for button in self._buttons():
            button.setEnabled(False)
        self._job = _Job(func)

        def finished(result, error):
            for button in self._buttons():
                button.setEnabled(True)
            self.refresh_status()
            on_done(result, error)

        self._job.done.connect(finished)
        self._job.start()

    def _program_setting(self):
        return self.rmapi_path.text().strip()

    def refresh_status(self):
        state = cloud.status(self._program_setting())
        if state['problem']:
            self.engine_label.setText(state['problem'])
        else:
            self.engine_label.setText('Using ' + _SOURCES[state['source']] + '.')
        self.pairing_label.setText(
            'Paired with your reMarkable account.' if state['paired'] else
            'Not paired. Open the connect page, then enter the code it shows.')
        self.pair_button.setEnabled(not state['paired'])
        self.dissociate_button.setEnabled(state['paired'])

    def _show_error(self, error):
        error_dialog(self, 'reMarkable Cloud', str(error), show=True)

    def install_rmapi(self):
        self._run(lambda: rmapi_install.install(cloud.install_dir()), self._installed)

    def _installed(self, path, error):
        if error:
            if isinstance(error, rmapi_install.InstallError):
                self._show_error(error)
            else:
                self._show_error('rmapi could not be installed: %s' % type(error).__name__)
        else:
            info_dialog(self, 'reMarkable Cloud',
                        'rmapi %s was downloaded and its SHA-256 matched.'
                        % rmapi_install.RMAPI_VERSION, show=True)

    def pair(self):
        code = self.code.text()
        self.code.clear()
        try:
            client = cloud.make_client(self._program_setting(), require_paired=False)
        except cloud.CloudError as e:
            return self._show_error(e)
        self._run(lambda: client.pair(code), self._paired)

    def _paired(self, result, error):
        if error:
            self._show_error(error)
        else:
            info_dialog(self, 'reMarkable Cloud', 'Paired with your reMarkable account.',
                        show=True)
            self.refresh_folders()

    def dissociate(self):
        answer = QMessageBox.question(
            self, 'Dissociate',
            'Delete the connection this plugin keeps for your reMarkable account?\n\n'
            'To remove the device from your account too, open my.remarkable.com and '
            'delete it from your connected devices.')
        if answer == QMessageBox.StandardButton.Yes:
            cloud.unpair(cloud.config_file_path())
            self.refresh_status()

    def refresh_folders(self):
        try:
            client = cloud.make_client(self._program_setting())
        except cloud.CloudError as e:
            return self._show_error(e)
        self._run(client.list_folders, self._folders_listed)

    def _folders_listed(self, folders, error):
        if error:
            return self._show_error(error)
        current = self.folder_combo.currentData()
        self.folder_combo.clear()
        self.folder_combo.addItem('/ (top level)', '/')
        for folder in folders:
            self.folder_combo.addItem(folder['path'], folder['path'])
        self._select_folder(current)

    def _select_folder(self, path):
        index = self.folder_combo.findData(path)
        if index < 0 and path and path != '/':
            self.folder_combo.addItem(path, path)
            index = self.folder_combo.count() - 1
        self.folder_combo.setCurrentIndex(max(index, 0))

    def save_settings(self):
        prefs['rmapi_path'] = self._program_setting()
        prefs['cloud_folder'] = self.folder_combo.currentData() or '/'
