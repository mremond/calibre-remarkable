"""Convert the fixture EPUB with the installed calibre and check the PDFs.

Run it with calibre's interpreter, with the plugin installed:

    calibre-debug tests/calibre/check_conversion.py -- OUTPUT_DIR

It calls convert.convert_epub_to_pdf the way the plugin's worker process does,
with the plugin's conversion settings for the Paper Pro Move page size and the
default margins: the Time Machine fixture at 24 px and 17 px, and the Google
Docs fixture with a configured font. It also converts the Time Machine fixture
for the Paper Pro page, whose 3:4 shape is wider than the 2:3 cover. It writes
the PDFs to OUTPUT_DIR. Exit status 1 means a check failed.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, '..', 'fixtures')
EPUB = os.path.join(FIXTURES, 'time-machine-excerpt.epub')
GOOGLE_DOCS_EPUB = os.path.join(FIXTURES, 'google-docs-excerpt.epub')
sys.path.insert(0, FIXTURES)
from build_fixture import COVER_FRAME, COVER_FRAME_COLOR, COVER_SIZE, GOOGLE_DOCS_CODE_RUN

# Calibre bundles the Liberation fonts, so this font is found on every computer.
CONFIGURED_FONT = 'Liberation Serif'

BODY_PT_AT_24_PX = 18.0  # 24 px at 96 px per inch is 18 pt
# Calibre 6.19 renders 24 px as 17.4 pt, 3% under the 18.0 pt of 9.21; a margin of
# 1 pt keeps that floor green and still fails on the 12 pt of the calibre 9.20 bug.
TOLERANCE_PT = 1.0
HEADING_RATIO = 1.4  # headings measured 30 pt against 18 pt body on calibre 9.7
DROP_CAP_RATIO = 2.5  # drop caps measured 54 pt

COVER_RENDER_DPI = 144  # 2 pixels per point: the cover frame is at least 10 pixels wide
# The cover page is a JPEG; the frame differs from the cover's blue bands by
# more than 90 in every channel.
COVER_COLOR_TOLERANCE = 40

failures = []


def fail(message):
    failures.append(message)
    print('FAIL: ' + message)


def convert(epub, name, out_dir, **changes):
    """Convert *epub* to OUT_DIR/name.pdf with the plugin's settings for the
    Paper Pro Move and the given changes, and return the path, or None if the
    conversion failed."""
    from calibre_plugins.remarkable_sync.config import conversion_settings
    from calibre_plugins.remarkable_sync.convert import convert_epub_to_pdf
    # The footer is left out: the checks read only the body text and the cover.
    settings = dict(conversion_settings(), device_type='rmpp_move', footer_template='')
    settings.update(changes)
    result = convert_epub_to_pdf(os.path.abspath(epub), name, settings)
    if not result['success']:
        fail('conversion of %s failed:\n%s' % (name, result['error']))
        return None
    pdf = os.path.join(out_dir, name + '.pdf')
    shutil.copy(result['pdf_path'], pdf)
    return pdf


def page_count(pdf):
    from calibre.utils.podofo import get_podofo
    doc = get_podofo().PDFDoc()
    doc.open(pdf)
    return doc.page_count()


def pdftohtml_xml(pdf):
    """Run calibre's bundled pdftohtml -xml and return the parsed document,
    with the src of each image element made the absolute path of the image
    file pdftohtml wrote."""
    from calibre.ebooks.pdf.pdftohtml import pdftohtml
    work = tempfile.mkdtemp(prefix='pdftohtml_')
    pdftohtml(work, pdf, False, as_xml=True)
    xml_files = [f for f in os.listdir(work) if f.endswith('.xml')]
    if not xml_files:
        raise RuntimeError('pdftohtml wrote no XML file in %s' % work)
    root = ET.parse(os.path.join(work, xml_files[0])).getroot()
    for image in root.iter('image'):
        image.set('src', os.path.join(work, image.get('src')))
    return root


def check_cover_is_full_bleed(root, pdf):
    """Page 1 holds one image that covers the whole page and no body text."""
    pages = root.findall('page')
    first = pages[0]
    page_w, page_h = float(first.get('width')), float(first.get('height'))
    images = first.findall('image')
    if not images:
        fail('%s: page 1 has no image' % pdf)
        return
    biggest = max(images, key=lambda i: float(i.get('width')) * float(i.get('height')))
    coverage = (float(biggest.get('width')) * float(biggest.get('height'))) / (page_w * page_h)
    if coverage < 0.98:
        fail('%s: the cover image covers %.0f%% of page 1, not the full page' % (pdf, coverage * 100))
    if float(biggest.get('left')) > 1 or float(biggest.get('top')) > 1:
        fail('%s: the cover image does not start at the page corner' % pdf)
    text = ''.join(''.join(t.itertext()) for t in first.findall('text')).strip()
    if text:
        fail('%s: page 1 has text besides the cover: %r' % (pdf, text[:60]))


def check_cover_has_screen_pixels(root, pdf, device):
    """The image of page 1 has as many pixels as the screen of *device*, so
    the device shows the cover pixel for pixel (the intent of drawing the
    cover page at the device's screen resolution). pdftohtml writes a JPEG
    image as stored in the PDF, so its file has the stored size."""
    from calibre_plugins.remarkable_sync.config import REMARKABLE_DEVICES
    from PIL import Image
    images = root.find('page').findall('image')
    if not images:
        return  # check_cover_is_full_bleed reports the missing cover
    biggest = max(images, key=lambda i: float(i.get('width')) * float(i.get('height')))
    with Image.open(biggest.get('src')) as image:
        size = image.size
    screen = tuple(REMARKABLE_DEVICES[device][1:3])
    print('%s: page 1 image is %d x %d px' % (pdf, size[0], size[1]))
    if size != screen:
        fail('%s: the page 1 image is %d x %d px, not the %d x %d px of the %s screen'
             % ((pdf,) + size + screen + (REMARKABLE_DEVICES[device][0],)))


def check_whole_cover_shows(pdf):
    """Page 1 shows the whole fixture cover, its frame on all four sides,
    scaled to fit the page at the top and centered across it: the cover page
    keeps the whole cover whatever its aspect ratio and the page size (the
    intent of the fix for covers cut off at the bottom of the page)."""
    from calibre.ebooks.metadata.pdf import get_tools
    from calibre.utils.podofo import get_podofo
    from PIL import Image
    doc = get_podofo().PDFDoc()
    doc.open(pdf)
    left, bottom, right, top = doc.get_page_box('MediaBox', 1)
    page_w, page_h = right - left, top - bottom
    work = tempfile.mkdtemp(prefix='pdftoppm_')
    subprocess.check_call([get_tools()[1], '-png', '-r', str(COVER_RENDER_DPI), '-f', '1', '-l', '1',
                           '-singlefile', pdf, os.path.join(work, 'page1')])
    page = Image.open(os.path.join(work, 'page1.png')).convert('RGB')
    shutil.rmtree(work)
    px_per_pt = page.width / page_w
    cover_w, cover_h = COVER_SIZE
    scale = min(page_w / cover_w, page_h / cover_h)
    cover_left = (page_w - cover_w * scale) / 2
    frame = sum(COVER_FRAME) / 2  # the middle of the frame, in cover pixels
    for side, (x, y) in (('top', (cover_w / 2, frame)), ('bottom', (cover_w / 2, cover_h - frame)),
                         ('left', (frame, cover_h / 2)), ('right', (cover_w - frame, cover_h / 2))):
        at_x, at_y = int((cover_left + x * scale) * px_per_pt), int(y * scale * px_per_pt)
        box = page.crop((at_x - 1, at_y - 1, at_x + 2, at_y + 2))
        color = tuple(sum(box.getpixel((i, j))[c] for i in range(3) for j in range(3)) // 9 for c in range(3))
        if max(abs(a - b) for a, b in zip(color, COVER_FRAME_COLOR)) > COVER_COLOR_TOLERANCE:
            fail('%s: page 1 is %s at %d, %d px, where the cover\'s %s frame should be %s'
                 % (pdf, color, at_x, at_y, side, COVER_FRAME_COLOR))


def xml_scale(root, pdf):
    """How much pdftohtml enlarges the PDF's points in its XML (1.5 by default)."""
    from calibre.utils.podofo import get_podofo
    doc = get_podofo().PDFDoc()
    doc.open(pdf)
    left, bottom, right, top = doc.get_page_box('MediaBox', 1)
    return float(root.find('page').get('width')) / (right - left)


def font_sizes(root, scale):
    """Map each font size in points to the number of characters set in it."""
    sizes = {f.get('id'): float(f.get('size')) / scale for f in root.iter('fontspec')}
    chars = Counter()
    for text in root.iter('text'):
        chars[round(sizes[text.get('font')], 1)] += len(''.join(text.itertext()))
    return chars


def check_google_docs_fonts(out_dir):
    """Text that a Google Docs export sets in spans naming its body font comes
    out in the configured font, as paragraphs do, and its run in a code font
    keeps that font (the intent of the fix for mixed fonts in such books)."""
    pdf = convert(GOOGLE_DOCS_EPUB, 'google-docs', out_dir, font_family=CONFIGURED_FONT)
    if pdf is None:
        return
    root = pdftohtml_xml(pdf)
    # pdftohtml names a font by its PostScript name, after a subset tag such
    # as ABCDEF+, for example LiberationSerif-Italic.
    families = {f.get('id'): re.sub(r'^[A-Z]{6}\+', '', f.get('family')) for f in root.iter('fontspec')}
    chars = Counter()
    code = ''
    for text in root.iter('text'):
        family = families[text.get('font')]
        content = ''.join(text.itertext())
        chars[family] += len(content.strip())
        if family.startswith('LiberationMono'):
            code += content.strip()
    print('Google Docs fixture: characters per font: %s' % dict(sorted(chars.items())))
    configured = CONFIGURED_FONT.replace(' ', '')
    others = {f: n for f, n in chars.items() if n and not f.startswith((configured, 'LiberationMono'))}
    if others:
        fail('%s: text in fonts other than %s and the code font: %s' % (pdf, CONFIGURED_FONT, others))
    if code != GOOGLE_DOCS_CODE_RUN:
        fail('%s: the text in Liberation Mono is %r, not the code run %r' % (pdf, code, GOOGLE_DOCS_CODE_RUN))


def main():
    out_dir = os.path.abspath(sys.argv[-1])
    os.makedirs(out_dir, exist_ok=True)
    pdfs = {}
    for size in (24, 17):
        pdfs[size] = convert(EPUB, 'fixture-%dpx' % size, out_dir, font_size=float(size))
    for size, pdf in pdfs.items():
        if pdf is None:
            continue
        if not os.path.exists(pdf) or os.path.getsize(pdf) == 0:
            fail('%s does not exist or is empty' % pdf)
            pdfs[size] = None
    if pdfs[24]:
        root = pdftohtml_xml(pdfs[24])
        check_cover_is_full_bleed(root, pdfs[24])
        check_cover_has_screen_pixels(root, pdfs[24], 'rmpp_move')
        check_whole_cover_shows(pdfs[24])
        sizes = font_sizes(root, xml_scale(root, pdfs[24]))
        body = sizes.most_common(1)[0][0]
        print('24 px: body text is %.1f pt; characters per size: %s' % (body, dict(sorted(sizes.items()))))
        if abs(body - BODY_PT_AT_24_PX) > TOLERANCE_PT:
            fail('body text at 24 px is %.1f pt, expected %.0f pt' % (body, BODY_PT_AT_24_PX))
        # Calibre 9.20 and later shrank headings and drop caps to body size when
        # given `revert`; the fixture has both, so larger sizes must remain.
        if not any(HEADING_RATIO * body <= size < DROP_CAP_RATIO * body for size in sizes):
            fail('no text is %.1f to %.1f pt, so headings were shrunk to body size'
                 % (body * HEADING_RATIO, body * DROP_CAP_RATIO))
        if max(sizes) < body * DROP_CAP_RATIO:
            fail('no text is larger than %.1f pt, so drop caps were shrunk' % (body * DROP_CAP_RATIO))
    counts = {size: page_count(pdf) for size, pdf in pdfs.items() if pdf}
    print('pages: %s' % ', '.join('%d px: %d' % kv for kv in sorted(counts.items(), reverse=True)))
    if len(counts) == 2 and counts[24] <= counts[17]:
        fail('the 24 px PDF has %d pages, not more than the %d of the 17 px PDF' % (counts[24], counts[17]))
    paper_pro = convert(EPUB, 'fixture-paper-pro', out_dir, device_type='rmpp')
    if paper_pro:
        root = pdftohtml_xml(paper_pro)
        check_cover_is_full_bleed(root, paper_pro)
        check_cover_has_screen_pixels(root, paper_pro, 'rmpp')
        check_whole_cover_shows(paper_pro)
    check_google_docs_fonts(out_dir)
    if failures:
        print('%d check(s) failed' % len(failures))
        sys.exit(1)
    print('all checks passed')


if __name__ == '__main__':
    main()
