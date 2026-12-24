import pytest


class TestSanitizeFilename:
    @pytest.mark.parametrize('name, expected', [
        ('Dune - Frank Herbert', 'Dune - Frank Herbert'),
        ('What: A "Title"?', 'What A Title'),
        ('a/b\\c|d<e>f*g', 'abcdefg'),
        ('  padded  ', 'padded'),
        ('???', 'book'),
        ('', 'book'),
    ])
    def test_removes_forbidden_characters(self, worker_module, name, expected):
        assert worker_module._sanitize_filename(name) == expected


class TestUniquePdfPath:
    def test_free_name_is_used_as_is(self, worker_module, tmp_path):
        assert worker_module._unique_pdf_path(str(tmp_path), 'Dune') == str(tmp_path / 'Dune.pdf')

    def test_existing_names_get_the_next_number(self, worker_module, tmp_path):
        (tmp_path / 'Dune.pdf').write_bytes(b'x')
        assert worker_module._unique_pdf_path(str(tmp_path), 'Dune') == str(tmp_path / 'Dune (2).pdf')

        (tmp_path / 'Dune (2).pdf').write_bytes(b'x')
        assert worker_module._unique_pdf_path(str(tmp_path), 'Dune') == str(tmp_path / 'Dune (3).pdf')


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
    def test_detection(self, worker_module, name, data, expected):
        assert worker_module._looks_like_svg(name, data) is expected


class TestBuildDisplayTitle:
    """Document naming is 'Series-Number Title - Author'."""

    @pytest.mark.parametrize('args, expected', [
        (('Dune', 'Frank Herbert', None, 1.0), 'Dune - Frank Herbert'),
        (('Dune', None, None, 1.0), 'Dune'),
        (('Dune', 'Frank Herbert', 'Dune Chronicles', 1.0), 'Dune Chronicles-1 Dune - Frank Herbert'),
        (('Dune Messiah', None, 'Dune Chronicles', 2.5), 'Dune Chronicles-2.5 Dune Messiah'),
        (('Prequel', 'A', 'Saga', 0.0), 'Saga-0 Prequel - A'),
    ])
    def test_naming(self, worker_module, args, expected):
        assert worker_module.build_display_title(*args) == expected


class _Formatter:
    """Stands in for calibre's SafeFormat: replaces {authors} and {title}."""

    def unsafe_format(self, template, mi, book):
        return template.replace('{authors}', mi['authors']).replace('{title}', mi['title'])


class _RaisingFormatter:
    def unsafe_format(self, template, mi, book):
        raise ValueError('unknown function')


class TestChooseDocumentName:
    """An optional calibre template names documents; empty keeps the current naming."""

    @pytest.mark.parametrize('args, expected', [
        (('Dune', 'Frank Herbert', 'Dune Chronicles', 1.0), 'Dune Chronicles-1 Dune - Frank Herbert'),
        (('Dune', 'Frank Herbert', None, 1.0), 'Dune - Frank Herbert'),
        (('Dune', None, None, 1.0), 'Dune'),
    ])
    @pytest.mark.parametrize('template', ['', '   ', None])
    def test_empty_template_keeps_current_names(self, worker_module, template, args, expected):
        mi = {'title': args[0], 'authors': 'x'}
        assert worker_module.choose_document_name(
            template, mi, *args, formatter=_Formatter()) == expected

    def test_valid_template_names_the_document(self, worker_module):
        mi = {'title': 'Dune', 'authors': 'Frank Herbert'}
        assert worker_module.choose_document_name(
            '{authors} - {title}', mi, 'Dune', 'Frank Herbert', 'Dune Chronicles', 1.0,
            formatter=_Formatter()) == 'Frank Herbert - Dune'

    def test_raising_template_falls_back(self, worker_module):
        assert worker_module.choose_document_name(
            '{bad(}', {}, 'Dune', 'Frank Herbert', 'Dune Chronicles', 1.0,
            formatter=_RaisingFormatter()) == 'Dune Chronicles-1 Dune - Frank Herbert'

    def test_empty_result_falls_back(self, worker_module):
        mi = {'title': 'Dune', 'authors': 'Frank Herbert'}
        assert worker_module.choose_document_name(
            '  ', mi, 'Dune', 'Frank Herbert', None, 1.0,
            formatter=_Formatter()) == 'Dune - Frank Herbert'
        assert worker_module.choose_document_name(
            '{authors}', {'title': 'T', 'authors': ' '}, 'Dune', 'Frank Herbert', None, 1.0,
            formatter=_Formatter()) == 'Dune - Frank Herbert'
