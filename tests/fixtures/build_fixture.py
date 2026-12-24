"""Build tests/fixtures/time-machine-excerpt.epub from the Project Gutenberg text.

Usage: python3 build_fixture.py pg35.txt [out.epub]

pg35.txt is https://www.gutenberg.org/cache/epub/35/pg35.txt. The cover is
drawn here, so no third-party image is involved. The output is committed;
rerun this only to change the fixture.
"""
import re
import struct
import sys
import zipfile
import zlib
from html import escape

CHAPTERS = [('I', 'Introduction'), ('II', 'The Machine'), ('III', 'The Time Traveller Returns')]


def cover_png(width=600, height=900):
    """A 24-bit PNG with a dark ground, a light frame and diagonal bands."""
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            edge = min(x, y, width - 1 - x, height - 1 - y)
            if 30 <= edge < 38:
                px = (235, 225, 190)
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
        zf.writestr(zipfile.ZipInfo('cover.png', (2026, 1, 1, 0, 0, 0)), cover_png(), zipfile.ZIP_DEFLATED)


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else 'time-machine-excerpt.epub')
