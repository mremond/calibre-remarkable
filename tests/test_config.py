"""Tests for the conversion settings in config.py.

config.py imports Qt and calibre at top level, so it loads with stand-ins for
both. Its prefs stand-in returns a saved value, else the value in .defaults,
which is how the plugin reads settings from calibre's JSONConfig.
"""
import sys
import types

import pytest

from conftest import load_plugin_module


class FakePrefs(dict):
    """Saved values; a key nothing saved returns its entry in .defaults."""

    def __init__(self):
        super().__init__()
        self.defaults = {}

    def __missing__(self, key):
        return self.defaults[key]


@pytest.fixture
def config_module(monkeypatch):
    qt = types.ModuleType('qt.core')
    for name in ('QWidget', 'QVBoxLayout', 'QHBoxLayout', 'QLabel', 'QComboBox', 'QCheckBox',
                 'QSpinBox', 'QGroupBox', 'QPushButton', 'QFontDatabase', 'QLineEdit', 'QScrollArea'):
        setattr(qt, name, type(name, (), {}))
    calibre_config = types.ModuleType('calibre.utils.config')
    calibre_config.JSONConfig = lambda name: FakePrefs()
    monkeypatch.setitem(sys.modules, 'qt.core', qt)
    monkeypatch.setitem(sys.modules, 'calibre.utils.config', calibre_config)
    return load_plugin_module('config')


# Each conversion setting and the pref it is read from.
SETTING_PREFS = {
    'device_type': 'device_type',
    'font_family': 'pdf_font_family',
    'font_size': 'pdf_font_size',
    'line_height': 'pdf_line_height',
    'margin_left': 'pdf_margin_left',
    'margin_right': 'pdf_margin_right',
    'margin_top': 'pdf_margin_top',
    'margin_bottom': 'pdf_margin_bottom',
    'footer_template': 'pdf_footer_template',
    'auto_convert': 'auto_convert_epub',
}


class TestConversionSettings:
    """Intent: the ten conversion settings come from prefs in one dict, and defaults come only from prefs.defaults."""

    def test_unsaved_settings_take_the_prefs_defaults(self, config_module):
        settings = config_module.conversion_settings()

        assert set(settings) == set(SETTING_PREFS)
        for setting, pref in SETTING_PREFS.items():
            assert settings[setting] == config_module.prefs.defaults[pref], setting

    def test_saved_values_replace_the_defaults(self, config_module):
        config_module.prefs['pdf_font_size'] = 17.0
        config_module.prefs['pdf_margin_left'] = 20

        settings = config_module.conversion_settings()

        assert settings['font_size'] == 17.0
        assert settings['margin_left'] == 20
        assert settings['margin_right'] == config_module.prefs.defaults['pdf_margin_right']


class TestDestinationDefaults:
    """Intent: the desktop app stays the default destination; the cloud settings start empty."""

    def test_unsaved_settings_send_to_the_desktop_app(self, config_module):
        assert config_module.prefs['destination'] == 'desktop'
        assert config_module.prefs['rmapi_path'] == ''
        assert config_module.prefs['cloud_folder'] == '/'
