"""Build the EPUB fixtures in tests/fixtures from the Project Gutenberg text.

Usage: python3 build_fixture.py pg35.txt [out.epub]
       python3 build_fixture.py --google-docs pg35.txt [out.epub]

The first form builds time-machine-excerpt.epub, the second
google-docs-excerpt.epub. pg35.txt is
https://www.gutenberg.org/cache/epub/35/pg35.txt. The cover is drawn here, so
no third-party image is involved. The outputs are committed; rerun this only
to change a fixture.
"""
import re
import struct
import sys
import zipfile
import zlib
from html import escape

CHAPTERS = [('I', 'Introduction'), ('II', 'The Machine'), ('III', 'The Time Traveller Returns')]

COVER_SIZE = (600, 900)
# The cover's light frame lies from COVER_FRAME[0] up to, not including,
# COVER_FRAME[1] pixels in from each edge.
COVER_FRAME = (30, 38)
COVER_FRAME_COLOR = (235, 225, 190)


def cover_png(width=COVER_SIZE[0], height=COVER_SIZE[1]):
    """A 24-bit PNG with a dark ground, a light frame and diagonal bands."""
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            edge = min(x, y, width - 1 - x, height - 1 - y)
            if COVER_FRAME[0] <= edge < COVER_FRAME[1]:
                px = COVER_FRAME_COLOR
            elif (x + y) // 40 % 2:
                px = (24, 48, 96)
            else:
                px = (40, 78, 140)
            row += bytes(px)
        rows.append(bytes(row))

    def chunk(kind, data):
        body = kind + data
        return struct.pack('>I', len(data)) + body + struct.pack('>I', zlib.crc32(body))

    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(b''.join(rows), 9))
            + chunk(b'IEND', b''))


def split_chapters(text):
    body = text[text.index('\n I.\n'):]
    parts = {}
    for i, (num, _) in enumerate(CHAPTERS):
        start = body.index('\n %s.\n' % num) + len(' %s.\n' % num) + 1
        end = body.index('\n %s.\n' % (CHAPTERS[i + 1][0] if i + 1 < len(CHAPTERS) else 'IV'))
        paras = [re.sub(r'\s+', ' ', p).strip() for p in body[start:end].split('\n\n') if p.strip()]
        if len(paras[0]) < 40:  # the text repeats the chapter title above its first paragraph
            paras = paras[1:]
        parts[num] = paras
    return parts


def chapter_xhtml(num, title, paragraphs):
    out = ['<?xml version="1.0" encoding="utf-8"?>',
           '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>%s</title>' % escape(title),
           '<link rel="stylesheet" type="text/css" href="style.css"/></head><body>',
           '<h1>%s. %s</h1>' % (num, escape(title))]
    for i, p in enumerate(paragraphs):
        if i == 0:
            out.append('<p class="first"><span class="dropcap">%s</span>%s</p>' % (escape(p[0]), escape(p[1:])))
        else:
            out.append('<p>%s</p>' % escape(p))
    out.append('</body></html>')
    return '\n'.join(out)


STYLE = '''body { font-family: serif; }
h1 { font-size: 1.6em; text-align: center; margin: 1.5em 0 1em; }
p { text-indent: 1.2em; margin: 0; text-align: justify; }
p.first { text-indent: 0; }
.dropcap { float: left; font-size: 3em; line-height: 0.85; padding-right: 0.08em; }
'''


def main(src, out):
    parts = split_chapters(open(src, encoding='utf-8').read())
    manifest = ['<item id="css" href="style.css" media-type="text/css"/>',
                '<item id="cover-img" href="cover.png" media-type="image/png" properties="cover-image"/>',
                '<item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>',
                '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>']
    spine = ['<itemref idref="cover" linear="no"/>', '<itemref idref="nav" linear="no"/>']
    nav = []
    files = {}
    for num, title in CHAPTERS:
        name = 'ch%s.xhtml' % num
        files[name] = chapter_xhtml(num, title, parts[num])
        manifest.append('<item id="ch%s" href="%s" media-type="application/xhtml+xml"/>' % (num, name))
        spine.append('<itemref idref="ch%s"/>' % num)
        nav.append('<li><a href="%s">%s. %s</a></li>' % (name, num, escape(title)))
    opf = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           '<dc:identifier id="id">urn:uuid:5b1d3c3e-7c1e-4d8e-9f10-2f6a7a1c0001</dc:identifier>'
           '<dc:title>The Time Machine (excerpt)</dc:title><dc:creator>H. G. Wells</dc:creator>'
           '<dc:language>en</dc:language><meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>'
           '<meta name="cover" content="cover-img"/></metadata>'
           '<manifest>%s</manifest><spine>%s</spine></package>' % (''.join(manifest), ''.join(spine)))
    files['content.opf'] = opf
    files['style.css'] = STYLE
    files['cover.xhtml'] = ('<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml">'
                            '<head><title>Cover</title></head><body><img src="cover.png" alt="Cover"/></body></html>')
    files['nav.xhtml'] = ('<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml" '
                          'xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Contents</title></head><body>'
                          '<nav epub:type="toc"><ol>%s</ol></nav></body></html>' % ''.join(nav))
    files['cover.png'] = cover_png()
    write_epub(out, files)


def write_epub(out, files):
    """Write *files*, a dict of name to text or bytes with content.opf at the
    top, as an EPUB whose entries all carry the same date, so a rebuild gives
    the same bytes."""
    with zipfile.ZipFile(out, 'w') as zf:
        # The mimetype entry must come first and be stored uncompressed.
        zf.writestr(zipfile.ZipInfo('mimetype', (2026, 1, 1, 0, 0, 0)), 'application/epub+zip')
        container = ('<?xml version="1.0"?><container version="1.0" '
                     'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                     '<rootfile full-path="content.opf" media-type="application/oebps-package+xml"/>'
                     '</rootfiles></container>')
        zf.writestr(zipfile.ZipInfo('META-INF/container.xml', (2026, 1, 1, 0, 0, 0)), container, zipfile.ZIP_DEFLATED)
        for name, data in files.items():
            zf.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), data, zipfile.ZIP_DEFLATED)


# The styles of a Google Docs EPUB export of a document with light pages, as in
# a real export: every run of text is a span, and full run styles (c0, c3, c13)
# set the font family again. Arial and Courier New are replaced by their
# metric-compatible clones Liberation Sans and Liberation Mono, and Google's
# web font import is left out: calibre bundles the Liberation fonts, so the
# book renders the same on every computer.
GOOGLE_DOCS_STYLE = (
    'ol{margin:0;padding:0}table td,table th{padding:0}'
    '.c3{color:#000000;font-weight:700;text-decoration:none;vertical-align:baseline;'
    'font-size:23pt;font-family:"Liberation Sans";font-style:normal}'
    '.c0{color:#000000;font-weight:400;text-decoration:none;vertical-align:baseline;'
    'font-size:11pt;font-family:"Liberation Sans";font-style:normal}'
    '.c13{color:#000000;font-weight:400;text-decoration:none;vertical-align:baseline;'
    'font-size:11pt;font-family:"Liberation Mono";font-style:normal}'
    '.c2{padding-top:24pt;padding-bottom:6pt;line-height:1.15;orphans:2;widows:2;text-align:left}'
    '.c1{padding-top:12pt;padding-bottom:12pt;line-height:1.15;orphans:2;widows:2;text-align:left}'
    '.c4{color:#000000}.c6{font-style:italic}'
    'p{margin:0;color:#000000;font-size:11pt;font-family:"Liberation Sans"}'
    'h1{padding-top:24pt;color:#000000;font-weight:700;font-size:23pt;padding-bottom:6pt;'
    'font-family:"Inter";line-height:1.15;page-break-after:avoid;orphans:2;widows:2;text-align:left}'
)

# The one run in a code font, as a writer who formats a link that way gets.
GOOGLE_DOCS_CODE_RUN = 'https://en.wikipedia.org/wiki/The_Time_Machine'


def google_docs_paragraph(text):
    """A paragraph as Google Docs exports it: one c0 span, or, when the text
    has _italic_ words, c4 spans with c4 c6 for the italics, which set no font
    family of their own."""
    pieces = re.split(r'_([^_]+)_', text)
    if len(pieces) == 1:
        return '<p class="c1"><span class="c0">%s</span></p>' % escape(text)
    spans = ''.join('<span class="%s">%s</span>' % ('c4 c6' if i % 2 else 'c4', escape(piece))
                    for i, piece in enumerate(pieces) if piece)
    return '<p class="c1">%s</p>' % spans


def google_docs_main(src, out):
    num, title = CHAPTERS[0]
    paragraphs = split_chapters(open(src, encoding='utf-8').read())[num]
    body = ['<h1 class="c2" id="h.introduction"><span class="c3">%s. %s</span></h1>' % (num, escape(title))]
    body += [google_docs_paragraph(p) for p in paragraphs]
    body.append('<p class="c1"><span class="c0">Further reading: </span>'
                '<span class="c13">%s</span></p>' % GOOGLE_DOCS_CODE_RUN)
    doc = ('<?xml version="1.0" encoding="UTF-8"?><html xmlns="http://www.w3.org/1999/xhtml">'
           '<head><title>The Time Machine (excerpt)</title><meta charset="UTF-8"/>'
           '<style type="text/css">%s</style></head><body class="doc-content">%s</body></html>'
           % (GOOGLE_DOCS_STYLE, ''.join(body)))
    nav = ('<?xml version="1.0" encoding="UTF-8"?><html xmlns="http://www.w3.org/1999/xhtml" '
           'xmlns:epub="http://www.idpf.org/2007/ops"><head><meta charset="utf-8"/></head><body>'
           '<nav epub:type="toc" id="toc"><ol><li><a href="excerpt.xhtml#h.introduction">%s. %s</a></li>'
           '</ol></nav></body></html>' % (num, escape(title)))
    opf = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="uid" version="3.0">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           '<dc:identifier id="uid">urn:uuid:5b1d3c3e-7c1e-4d8e-9f10-2f6a7a1c0002</dc:identifier>'
           '<dc:language>en</dc:language><dc:title>The Time Machine (excerpt)</dc:title>'
           '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata>'
           '<manifest><item href="nav.xhtml" id="toc" media-type="application/xhtml+xml" properties="nav"/>'
           '<item href="excerpt.xhtml" id="main" media-type="application/xhtml+xml"/></manifest>'
           '<spine><itemref idref="main"/></spine></package>')
    write_epub(out, {'content.opf': opf, 'nav.xhtml': nav, 'excerpt.xhtml': doc})


if __name__ == '__main__':
    if sys.argv[1] == '--google-docs':
        google_docs_main(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else 'google-docs-excerpt.epub')
    else:
        main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else 'time-machine-excerpt.epub')
