"""Build the DafLingo logo SVGs.

    python packaging/brand/make_logo.py <out dir> <Poppins-SemiBold.ttf>

The wordmark's letters are written as paths, so the SVGs need no font. The
outputs are committed in preserved_translations/web/ (PNG and .ico sizes were
rendered from daflingo-icon.svg, and daflingo-icon-small.svg for 16-48 px).
Colours: navy #061E47, teal #139A9B ("Lingo"), aqua #59E5C6, mint #B4FCD3.
"""
import sys
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
NAVY, TEAL, TEAL2, AQUA, MINT, WHITE = "#061E47", "#139A9B", "#2FBEB9", "#59E5C6", "#B4FCD3", "#FFFFFF"

# 文: dot, bar, and the two crossing strokes (centred on 0,0, about 40 units)
WEN = ("M0 -19 V-13 M-17 -12 H17 "
       "M-10 -12 C-6 2 4 12 18 17 "
       "M10 -12 C6 2 -4 12 -18 17")


def mark(variant: str, arrows_on: bool = True) -> str:
    """The open book with the translation arrows, in a 240x200 box."""
    if variant == "light":      # on white or paper
        left_fill, left_line, bars, page, glyph, arrows = "none", NAVY, TEAL, MINT, NAVY, TEAL
    else:                       # on the navy app tile
        left_fill, left_line, bars, page, glyph, arrows = NAVY, WHITE, TEAL2, MINT, NAVY, AQUA
    return f'''
  <g stroke-linecap="round" stroke-linejoin="round">
    <path d="M28 48 H78 C99 48 110 61 110 80 V160 C94 147 66 143 28 151 Z"
          fill="{left_fill}" stroke="{left_line}" stroke-width="11"/>
    <path d="M45 85 H90 M45 104 H90 M45 123 H90" stroke="{bars}" stroke-width="9" fill="none"/>
    <path d="M124 80 C126 62 142 51 174 49 H212 V151 C178 143 146 147 124 160 Z" fill="{page}"/>
    <path d="M124 160 C146 147 178 143 212 151" stroke="{NAVY if variant == 'light' else AQUA}" stroke-width="7" fill="none" opacity="{1 if variant == 'light' else .55}"/>
    <g transform="translate(168 98)" stroke="{glyph}" stroke-width="6.5" fill="none">
      <path d="{WEN}"/>
    </g>
    {"" if not arrows_on else ""}<path d="M58 34 C84 10 130 6 162 22" stroke="{arrows}" stroke-width="10" fill="none"/>
    <path d="M148 8 L166 24 L144 32" stroke="{arrows}" stroke-width="10" fill="none"/>
    <path d="M188 172 C162 194 116 198 84 182" stroke="{arrows}" stroke-width="10" fill="none"/>
    <path d="M98 196 L80 180 L102 172" stroke="{arrows}" stroke-width="10" fill="none"/>
  </g>'''


def no_arrows(svg_mark: str) -> str:
    return "\n".join(l for l in svg_mark.split("\n") if "M58 34" not in l and "M148 8" not in l
                     and "M188 172" not in l and "M98 196" not in l)


def text_paths(text_colors, font, size, x0, baseline):
    """Each run of text as filled paths (no font needed to show the logo)."""
    upm = font["head"].unitsPerEm
    s = size / upm
    gs = font.getGlyphSet()
    cmap = font.getBestCmap()
    hmtx = font["hmtx"]
    x = x0
    out = []
    for text, color in text_colors:
        d = []
        for ch in text:
            g = cmap[ord(ch)]
            pen = SVGPathPen(gs)
            gs[g].draw(TransformPen(pen, (s, 0, 0, -s, x, baseline)))
            d.append(pen.getCommands())
            x += hmtx[g][0] * s
        out.append(f'<path fill="{color}" d="{" ".join(d)}"/>')
    return "\n  ".join(out), x


font = TTFont(sys.argv[2])
# app icon / favicon: navy rounded tile
tile = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">
  <rect width="256" height="256" rx="56" fill="{NAVY}"/>
  <g transform="translate(20 34) scale(0.9)">{mark("icon")}
  </g>
</svg>
'''
(OUT / "daflingo-icon.svg").write_text(tile)
# for 16-48 px (favicon, small Windows icons): the book alone, larger
(OUT / "daflingo-icon-small.svg").write_text(f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">
  <rect width="256" height="256" rx="56" fill="{NAVY}"/>
  <g transform="translate(-10 7) scale(1.15)">{no_arrows(mark("icon"))}
  </g>
</svg>
''')
# the mark alone, for light backgrounds
(OUT / "daflingo-mark.svg").write_text(
    f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 206">{mark("light")}\n</svg>\n')
# horizontal logo: mark + wordmark, Daf navy, Lingo teal
for name, daf in (("daflingo-logo.svg", NAVY), ("daflingo-logo-dark.svg", WHITE)):
    paths, end = text_paths([("Daf", daf), ("Lingo", TEAL if daf == NAVY else AQUA)], font, 128, 262, 150)
    w = int(end + 8)
    (OUT / name).write_text(f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} 206">
  <title>DafLingo</title>{mark("light" if daf == NAVY else "icon")}
  {paths}
</svg>
''')
print("ok", w)
