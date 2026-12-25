import re
import tempfile

import pytest

from conftest import CONVERSION_SETTINGS


class TestLooksLikeSvg:
    @pytest.mark.parametrize('name, data, expected', [
        ('cover.svg', b'anything', True),
        ('COVER.SVG', b'anything', True),
        ('cover.jpg', b'  \n<svg xmlns="http://www.w3.org/2000/svg"/>', True),
        ('cover', b'<?xml version="1.0"?>\n<svg width="1"/>', True),
        ('cover.jpg', b'\xff\xd8\xff\xe0 JFIF', False),
        ('cover.png', b'\x89PNG\r\n\x1a\n', False),
        ('cover', b'<?xml version="1.0"?><html/>', False),
        (None, b'<svg/>', True),
    ])
    def test_detection(self, convert_module, name, data, expected):
        assert convert_module._looks_like_svg(name, data) is expected


class TestFontFamilyRule:
    """Intent: the configured font replaces the book's body text font only in
    styles that name that font first, so Google Docs spans that repeat it stop
    mixing fonts while other fonts stay (the fix for mixed fonts in spans).

    Calibre compiles the query with the regex module, ignoring case, keeps
    values that match from their start, and substitutes the action data for
    the matched text; re does the same for this pattern."""

    @pytest.mark.parametrize('value, changed', [
        ('"Arial"', True),
        ('Arial', True),
        ("'arial'", True),
        ('"Arial", sans-serif', True),
        ('Arial Black', False),
        ('"Arial Narrow", Arial', False),
        ('Helvetica, Arial', False),
        ('"Courier New"', False),
    ])
    def test_values_naming_the_book_font_first_become_the_configured_font(self, convert_module, value, changed):
        rule = convert_module.font_family_rule('arial', 'Literata TT Text')
        pattern = re.compile(rule['query'], re.IGNORECASE)

        result = pattern.sub(rule['action_data'], value) if pattern.match(value) else value

        assert rule['property'] == 'font-family'
        assert result == ('"Literata TT Text"' if changed else value)


class TestConversionFailureCleanup:
    """Intent: convert_epub_to_pdf removes its temporary folder when conversion fails."""

    @pytest.fixture
    def stubbed_calibre(self, monkeypatch, tmp_path):
        """Stand-ins for the calibre modules convert_epub_to_pdf imports."""
        import sys
        import types

        scratch = tmp_path / 'tmp'
        scratch.mkdir()
        monkeypatch.setattr(tempfile, 'tempdir', str(scratch))

        class Plumber:
            behaviour = 'raise'

            def __init__(self, epub, pdf, log):
                self.pdf = pdf

            def merge_ui_recommendations(self, recommendations):
                pass

            def run(self):
                if Plumber.behaviour == 'raise':
                    raise RuntimeError('boom')

        modules = {
            'calibre.customize.conversion': types.SimpleNamespace(
                OptionRecommendation=types.SimpleNamespace(HIGH=1)),
            'calibre.ebooks.conversion.plumber': types.SimpleNamespace(Plumber=Plumber),
            'calibre.utils.logging': types.SimpleNamespace(Log=lambda: (lambda *a: None)),
            'calibre_plugins': types.ModuleType('calibre_plugins'),
            'calibre_plugins.remarkable_sync': types.ModuleType('calibre_plugins.remarkable_sync'),
            'calibre_plugins.remarkable_sync.config': types.SimpleNamespace(
                get_device_page_size=lambda device: (1404, 1872)),
        }
        for name, module in modules.items():
            monkeypatch.setitem(sys.modules, name, module)
        return scratch, Plumber

    def test_exception_removes_the_folder_and_reports_the_error(self, convert_module, stubbed_calibre):
        scratch, _ = stubbed_calibre

        result = convert_module.convert_epub_to_pdf('book.epub', 'Dune', CONVERSION_SETTINGS)

        assert result['success'] is False
        assert 'RuntimeError: boom' in result['error']
        assert list(scratch.iterdir()) == []

    def test_missing_output_removes_the_folder(self, convert_module, stubbed_calibre, monkeypatch):
        scratch, Plumber = stubbed_calibre
        Plumber.behaviour = 'nothing'
        monkeypatch.setattr(convert_module, 'has_dark_page_background', lambda epub, log: False)

        result = convert_module.convert_epub_to_pdf('book.epub', 'Dune', CONVERSION_SETTINGS)

        assert result == {'success': False, 'pdf_path': None,
                          'error': 'Conversion completed but output file not created'}
        assert list(scratch.iterdir()) == []
