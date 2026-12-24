#!/usr/bin/env python
# -*- coding: utf-8 -*-

__license__ = 'GPL v3'
__copyright__ = '2025, Mickaël Rémond'
__docformat__ = 'restructuredtext en'

from calibre.customize import InterfaceActionBase

class ReMarkableSync(InterfaceActionBase):
    '''
    Plugin to sync books with reMarkable tablet via desktop app
    '''
    
    name = 'reMarkable Sync'
    description = 'Send books to reMarkable Paper Pro Move via desktop app and sync reading positions'
    supported_platforms = ['osx', 'windows', 'linux']
    author = 'Mickaël Rémond'
    version = (1, 1, 1)
    minimum_calibre_version = (6, 19, 0)
    
    actual_plugin = 'calibre_plugins.remarkable_sync.ui:ReMarkableSyncAction'
    
    def is_customizable(self):
        return True
    
    def config_widget(self):
        from calibre_plugins.remarkable_sync.config import ConfigWidget
        cw = ConfigWidget()
        # Try to get database access for custom columns
        try:
            from calibre.gui2.ui import get_gui
            gui = get_gui()
            if gui and hasattr(gui, 'current_db'):
                cw.populate_custom_columns(gui.current_db)
        except Exception:
            # Config works without db access, so only log it.
            import traceback
            from calibre import prints
            prints('reMarkable Sync: no database access for the settings dialog:\n'
                   + traceback.format_exc())
        return cw
    
    def save_settings(self, config_widget):
        config_widget.save_settings()
