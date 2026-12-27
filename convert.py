#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
EPUB to PDF conversion and the full-bleed cover page.

worker.py runs convert_epub_to_pdf with calibre's fork_job, so the conversion
runs in its own process and not in the GUI's Qt event loop. Calibre and Qt are
imported inside the functions, so this module also loads in the unit tests.
"""

import json
import os
import re
import tempfile
import traceback
from collections import Counter

from calibre_plugins.remarkable_sync.util import remove_dir


def convert_epub_to_pdf(epub_path, title, settings):
    """
    Convert EPUB to PDF using Calibre's Plumber.

    This function runs in a separate worker process via fork_job(),
    so it doesn't conflict with the GUI's Qt event loop.

    Args:
        epub_path: Path to the EPUB file
        title: Book title (used for output filename)
        settings: the conversion settings from config.conversion_settings().
            Only device_type, font_family, font_size, line_height, the four
            margins and footer_template are read; auto_convert is not.

    Returns:
        dict with 'success', 'pdf_path', and 'error' keys
    """
    from calibre.customize.conversion import OptionRecommendation
    from calibre.ebooks.conversion.plumber import Plumber
    from calibre.utils.logging import Log
    from calibre_plugins.remarkable_sync.config import get_device_page_size

    device_type = settings['device_type']
    font_family = settings['font_family']
    font_size = settings['font_size']
    line_height = settings['line_height']
    margin_left = settings['margin_left']
    margin_right = settings['margin_right']
    margin_top = settings['margin_top']
    margin_bottom = settings['margin_bottom']
    footer_template = settings['footer_template']

    # Create temp directory for output
    output_dir = tempfile.mkdtemp(prefix='remarkable_sync_')
    safe_title = "".join(c for c in title if c.isalnum() or c in (' ', '-', '_')).rstrip()
    pdf_path = os.path.join(output_dir, f"{safe_title}.pdf")

    # Get device-specific page size in pixels
    page_width, page_height = get_device_page_size(device_type)
    custom_size = f'{page_width}x{page_height}'

    try:
        log = Log()
        plumber = Plumber(epub_path, pdf_path, log)

        HIGH = OptionRecommendation.HIGH

        # Elements the body text rule below does not select, such as headings,
        # sup, sub, small and drop-cap spans, keep the publisher's size, and
        # their family unless it is the book's body text font (see
        # transform_css_rules below). Never set them to `revert`: calibre 9.20
        # and later read it as the parent's size, which shrinks headings and
        # drop caps to body text.
        extra_css = f'''
html, body {{
  margin: 0;
  orphans: 2;
  widows: 2;
  line-height: {line_height}%;
}}
html body p, html body div, html body li, html body td, html body th, html body blockquote,
p[class], div[class], li[class] {{
  font-size: 1em !important;
  font-family: inherit !important;
}}
blockquote, .quote, .epigraph, .pullquote {{
  margin-left: 1.5em;
  margin-right: 1.5em;
  font-style: italic;
}}
'''

        recommendations = [
            ('pdf_page_numbers', False, HIGH),
            ('custom_size', custom_size, HIGH),
            ('unit', 'devicepixel', HIGH),
            ('output_profile', 'generic_eink_hd', HIGH),  # E-Ink generic HD profile
            ('smarten_punctuation', True, HIGH),
            ('extra_css', extra_css, HIGH),
            ('pdf_no_cover', True, HIGH),  # We add full-bleed cover separately
            ('pdf_hyphenate', True, HIGH),
            # Zero lets calibre derive the base size, so pdf_default_font_size sets the
            # rendered text size. Since calibre 9.20 a non-zero value is the absolute
            # size of body text in pt instead, which ignores the configured font size.
            ('base_font_size', 0.0, HIGH),
            ('pdf_default_font_size', int(font_size), HIGH),
            ('pdf_mono_font_size', int(font_size * 0.77), HIGH),
            ('pdf_page_margin_left', margin_left, HIGH),
            ('pdf_page_margin_right', margin_right, HIGH),
            ('pdf_page_margin_top', margin_top, HIGH),
            ('pdf_page_margin_bottom', margin_bottom, HIGH),
            ('margin_left', margin_left, HIGH),
            ('margin_right', margin_right, HIGH),
            ('margin_top', margin_top, HIGH),
            ('margin_bottom', margin_bottom, HIGH),
        ]

        if font_family and font_family != '(System default)':
            recommendations.append(('embed_font_family', font_family, HIGH))
            recommendations.append(('pdf_serif_family', font_family, HIGH))
            recommendations.append(('embed_all_fonts', True, HIGH))
            # Exports such as Google Docs set the body font again on every
            # span, which the body text rule does not select, so those spans
            # kept the book's font beside paragraphs in the configured one.
            # Matching the font by name, not every span, keeps the fonts a
            # book sets apart, such as monospace for code or a symbol font.
            book_family = body_text_font_family(epub_path, log)
            if book_family:
                log('reMarkable Sync: using %s wherever the book sets its body '
                    'text font, %s' % (font_family, book_family))
                recommendations.append(('transform_css_rules', json.dumps(
                    [font_family_rule(book_family, font_family)]), HIGH))
        else:
            recommendations.append(('embed_all_fonts', False, HIGH))
            recommendations.append(('subset_embedded_fonts', False, HIGH))

        if footer_template:
            recommendations.append(('pdf_footer_template', footer_template, HIGH))

        if has_dark_page_background(epub_path, log):
            log('reMarkable Sync: the book sets a dark page background; '
                'removing its colors so the PDF has black text on white pages')
            # Without the book's colors, calibre's defaults give black text on a
            # white page. `background` is listed because calibre before 9.21
            # keeps the color of the background shorthand when only
            # background-color is filtered.
            recommendations.append(('filter_css', 'color,background-color,background', HIGH))

        plumber.merge_ui_recommendations(recommendations)
        plumber.run()

        if os.path.exists(pdf_path):
            # Post-process: add full-bleed cover
            make_cover_fullbleed(epub_path, pdf_path, (page_width, page_height), log)
            return {'success': True, 'pdf_path': pdf_path, 'error': ''}
        remove_dir(output_dir)
        return {'success': False, 'pdf_path': None,
                'error': 'Conversion completed but output file not created'}

    except Exception:
        error = traceback.format_exc()
        remove_dir(output_dir)
        return {'success': False, 'pdf_path': None, 'error': error}


# Below this relative luminance, white text has more contrast than black text
# (the two WCAG contrast ratios are equal at about 0.179), so the color is dark.
_DARK_LUMINANCE = 0.179


def _parse_css_color(text):
    """Return (red, green, blue, alpha) for a CSS color, with red, green and blue
    from 0 to 255 and alpha from 0 to 1, or None if *text* is not a color."""
    text = text.strip().lower()
    if text.startswith('#'):
        digits = text[1:]
        if len(digits) in (3, 4):
            digits = ''.join(c * 2 for c in digits)
        if len(digits) not in (6, 8):
            return None
        try:
            values = [int(digits[i:i + 2], 16) for i in range(0, len(digits), 2)]
        except ValueError:
            return None
        alpha = values[3] / 255 if len(values) == 4 else 1.0
        return values[0], values[1], values[2], alpha
    match = re.fullmatch(r'rgba?\((.*)\)', text)
    if match:
        parts = [p for p in re.split(r'[\s,/]+', match.group(1)) if p]
        if len(parts) not in (3, 4):
            return None
        try:
            rgb = [float(p[:-1]) * 2.55 if p.endswith('%') else float(p) for p in parts[:3]]
            alpha = 1.0
            if len(parts) == 4:
                alpha = float(parts[3][:-1]) / 100 if parts[3].endswith('%') else float(parts[3])
        except ValueError:
            return None
        return rgb[0], rgb[1], rgb[2], alpha
    if not re.fullmatch(r'[a-z]+', text):
        return None
    from qt.core import QColor
    color = QColor(text)
    if not color.isValid():
        return None
    return color.red(), color.green(), color.blue(), color.alpha() / 255


def _is_dark(red, green, blue, alpha):
    """Whether the color, painted over a white page, is dark."""
    def linear(channel):
        value = (channel * alpha + 255 * (1 - alpha)) / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
    luminance = 0.2126 * linear(red) + 0.7152 * linear(green) + 0.0722 * linear(blue)
    return luminance < _DARK_LUMINANCE


def _value_texts(value):
    """The CSS text of each part of a value from calibre's resolve_styles()."""
    if value is None:
        return []
    # calibre 9.20 renamed cssText to css_text. Both give a string for a
    # one-part value and a tuple of strings otherwise.
    text = getattr(value, 'css_text', None)
    if text is None:
        text = getattr(value, 'cssText', None)
    if isinstance(text, str):
        return [text]
    return [t for t in (text or ()) if isinstance(t, str)]


def has_dark_page_background(epub_path, log):
    """
    Whether the EPUB's styles give the <html> or <body> element of any of its
    documents a dark background color, as books styled for reading in dark
    mode do.

    Checks the `background` shorthand too: calibre does not split it into
    background-color. On any failure the book is treated as having light pages,
    so its conversion stays as it was.
    """
    try:
        from calibre.ebooks.oeb.base import XHTML
        from calibre.ebooks.oeb.polish.cascade import resolve_styles
        from calibre.ebooks.oeb.polish.container import get_container

        container = get_container(epub_path)
        for name, _ in container.spine_names:
            root = container.parsed(name)
            resolve_property = resolve_styles(container, name)[0]
            for elem in (root, root.find(XHTML('body'))):
                if elem is None:
                    continue
                for prop in ('background-color', 'background'):
                    for text in _value_texts(resolve_property(elem, prop)):
                        color = _parse_css_color(text)
                        if color is not None and _is_dark(*color):
                            return True
        return False
    except Exception:
        log('reMarkable Sync: could not check the page background color:\n%s'
            % traceback.format_exc())
        return False


# Text inside these elements is not counted as body text, so a book with more
# code than prose does not get monospace as its body text font.
_CODE_TAGS = frozenset(('pre', 'code', 'kbd', 'samp', 'tt'))


def _first_family(value):
    """The first family name of a font-family value from calibre's
    resolve_styles(), lowercased and without quotes, or None."""
    texts = _value_texts(value)
    if not texts:
        return None
    return texts[0].split(',')[0].strip().strip('"\'').strip().lower() or None


def body_text_font_family(epub_path, log):
    """
    The font family that the EPUB's own styles give most of its text: the
    first name of the font-family value, lowercased and without quotes, such
    as 'arial' for a Google Docs export. None when that family is monospace or
    when the check fails, so the book's fonts stay as they are.
    """
    try:
        from calibre.ebooks.oeb.base import XHTML, barename
        from calibre.ebooks.oeb.polish.cascade import resolve_styles
        from calibre.ebooks.oeb.polish.container import get_container

        container = get_container(epub_path)
        characters = Counter()
        for name, _ in container.spine_names:
            body = container.parsed(name).find(XHTML('body'))
            if body is None:
                continue
            resolve_property = resolve_styles(container, name)[0]
            elements = [body]
            while elements:
                elem = elements.pop()
                if barename(elem.tag) in _CODE_TAGS:
                    continue
                # The tail of a child is text of this element.
                text = (elem.text or '') + ''.join(child.tail or '' for child in elem)
                count = len(''.join(text.split()))
                if count:
                    characters[_first_family(resolve_property(elem, 'font-family'))] += count
                elements.extend(child for child in elem if isinstance(child.tag, str))
        if not characters:
            return None
        family = characters.most_common(1)[0][0]
        return None if family == 'monospace' else family
    except Exception:
        log('reMarkable Sync: could not find the body text font:\n%s'
            % traceback.format_exc())
        return None


def font_family_rule(book_family, font_family):
    """
    A rule for calibre's transform_css_rules option that sets *font_family*
    in every style whose font-family value starts with *book_family*, quoted
    or not, in any case. A value that has it only as a fallback, or names a
    longer family such as Arial Black, is left alone.
    """
    return {
        'property': 'font-family',
        'match_type': 'matches',
        # Calibre matches from the start of the value, ignoring case, then
        # replaces only the matched text, so the pattern spans the whole value.
        'query': r'^\s*(["\']?)%s\1\s*(,.*)?$' % re.escape(book_family),
        'action': 'change',
        'action_data': '"%s"' % font_family,
    }


def _rasterize_svg_cover(svg_data, target_width):
    """Rasterize SVG bytes to PNG bytes at *target_width* px wide.

    Returns PNG bytes on success, or None if the SVG cannot be parsed.
    """
    from calibre.gui2 import ensure_app
    from qt.core import (QSvgRenderer, QImage, QPainter, QByteArray, QBuffer,
                         QIODevice)

    ensure_app()

    renderer = QSvgRenderer(QByteArray(svg_data))
    if not renderer.isValid():
        return None

    default_size = renderer.defaultSize()
    if default_size.width() <= 0 or default_size.height() <= 0:
        return None

    aspect = default_size.height() / default_size.width()
    width = max(1, int(target_width))
    height = max(1, int(width * aspect))

    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(0xFFFFFFFF)
    painter = QPainter(image)
    try:
        renderer.render(painter)
    finally:
        painter.end()

    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, 'PNG')
    return bytes(buf.data())


def _looks_like_svg(name, data):
    if name and name.lower().endswith('.svg'):
        return True
    head = data[:512].lstrip()
    if head.startswith(b'<svg'):
        return True
    return head.startswith(b'<?xml') and b'<svg' in data[:2048]


def cover_layout(cover_size, page_size):
    """
    Where the cover goes on a page of *page_size* pixels, as (left, top,
    width, height), so that the whole cover shows.

    A cover whose width-to-height ratio is at least the page's spans the
    page width and sits at the top. A narrower one, such as a 2:3 cover on
    a 3:4 page, spans the page height and is centered.
    """
    cover_width, cover_height = cover_size
    page_width, page_height = page_size
    if cover_width * page_height >= cover_height * page_width:
        height = max(1, min(page_height, int(cover_height * page_width / cover_width)))
        return 0, 0, page_width, height
    width = max(1, min(page_width, int(cover_width * page_height / cover_height)))
    return (page_width - width) // 2, 0, width, page_height


def _edge_color(img, edge):
    """The average of about 20 pixels evenly spaced along the 'bottom',
    'left' or 'right' edge of the RGB image *img*."""
    width, height = img.size
    if edge == 'bottom':
        points = [(x, height - 1) for x in range(0, width, max(1, width // 20))]
    else:
        x = 0 if edge == 'left' else width - 1
        points = [(x, y) for y in range(0, height, max(1, height // 20))]
    pixels = [img.getpixel(p) for p in points]
    return tuple(sum(p[i] for p in pixels) // len(pixels) for i in range(3))


def make_cover_fullbleed(epub_path, pdf_path, screen_size, log=None):
    """
    Add a full-bleed cover image as the first page of the PDF.

    Extracts the cover from the EPUB, scales it so the whole cover fits the
    page (see cover_layout), fills the rest of the page with the color of
    the cover edge beside it, and inserts it as the first page of the PDF.

    The cover page image is *screen_size* pixels, the device screen as
    (width, height), drawn over the whole page. The page size is in points,
    and with calibre's devicepixel unit the screen has about 2.3 pixels per
    point, so an image of one pixel per point is enlarged and soft on the
    device.
    """
    if log is None:
        from calibre.utils.logging import default_log as log

    try:
        from calibre.ebooks.oeb.polish.container import get_container
        from calibre.ebooks.oeb.polish.cover import find_cover_image
        from calibre.utils.podofo import get_podofo
        from PIL import Image
        from io import BytesIO

        # Extract cover from EPUB
        container = get_container(epub_path)
        cover_name = find_cover_image(container)
        if not cover_name:
            log('reMarkable Sync: no cover image found in EPUB; skipping cover page')
            return

        # decode=False: an SVG cover comes back as str otherwise, which Qt's QByteArray rejects.
        cover_data = container.raw_data(cover_name, decode=False)
        if not cover_data:
            log('reMarkable Sync: cover image %s is empty; skipping cover page' % cover_name)
            return

        # Load PDF to get page dimensions
        podofo = get_podofo()
        doc = podofo.PDFDoc()
        doc.open(pdf_path)

        if doc.page_count() < 1:
            return

        # Get first page dimensions (podofo uses 1-indexed page numbers)
        _, _, page_width, page_height = doc.get_page_box('MediaBox', 1)

        # PIL can't open SVG; rasterize via Qt at the screen width for crisp output
        if _looks_like_svg(cover_name, cover_data):
            rasterized = _rasterize_svg_cover(cover_data, screen_size[0])
            if rasterized is None:
                log('reMarkable Sync: failed to rasterize SVG cover %s; skipping cover page' % cover_name)
                return
            cover_data = rasterized

        img = Image.open(BytesIO(cover_data))
        canvas_size = tuple(screen_size)
        left, top, width, height = cover_layout(img.size, canvas_size)
        img_rgb = img.resize((width, height), Image.LANCZOS).convert('RGB')

        if width < canvas_size[0]:
            canvas = Image.new('RGB', canvas_size, _edge_color(img_rgb, 'left'))
            canvas.paste(_edge_color(img_rgb, 'right'), (left + width, 0) + canvas_size)
        else:
            canvas = Image.new('RGB', canvas_size, _edge_color(img_rgb, 'bottom'))
        canvas.paste(img_rgb, (left, top))

        # Save as JPEG
        output = BytesIO()
        canvas.save(output, format='JPEG', quality=95)
        processed_cover_data = output.getvalue()

        # Add cover page at beginning
        doc.add_image_page(
            processed_cover_data,
            0.0, 0.0, page_width, page_height,
            0.0, 0.0, page_width, page_height,
            1, False
        )

        # Save to temp file then replace (podofo can't overwrite open file)
        temp_pdf = pdf_path + '.tmp'
        doc.save(temp_pdf)
        os.replace(temp_pdf, pdf_path)

    except Exception:
        # Keep the original PDF (without cover) but surface the cause
        log('reMarkable Sync: cover insertion failed:\n%s' % traceback.format_exc())
