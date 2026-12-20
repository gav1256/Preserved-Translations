"""Step 3: erase the source text of every translated segment and typeset the
translation right-to-left in the same place. Photos, diagrams, segments of
kind keep/skip and coloured handwriting are left untouched."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import sizes

FONT_DIRS = [Path("/usr/share/fonts/truetype/culmus"), Path("/usr/share/fonts/truetype/noto"),
             Path("/usr/share/fonts/truetype/liberation"), Path("/usr/share/fonts/truetype/dejavu"),
             Path(__file__).parent / "fonts",
             # last resort for Latin type: the system's Times New Roman (Windows, Mac)
             Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
             Path("/System/Library/Fonts/Supplemental"), Path("/Library/Fonts")]
FONTS = {
    "regular": ["FrankRuehlCLM-Medium.ttf", "NotoSerifHebrew-Regular.ttf"],
    "bold": ["FrankRuehlCLM-Bold.ttf", "NotoSerifHebrew-Bold.ttf"],
    # Latin type for translations into a left-to-right language (Hebrew -> English)
    "lregular": ["LiberationSerif-Regular.ttf", "EBGaramond-Regular.ttf", "NotoSerif-Regular.ttf", "DejaVuSerif.ttf",
                 "times.ttf", "Times New Roman.ttf"],
    "lbold": ["LiberationSerif-Bold.ttf", "EBGaramond-Bold.ttf", "NotoSerif-Bold.ttf", "DejaVuSerif-Bold.ttf",
              "timesbd.ttf", "Times New Roman Bold.ttf"],
}
_font_cache: dict = {}


def font(style: str, size: int) -> ImageFont.FreeTypeFont:
    style = style.split("_")[0]
    key = (style, size)
    if key not in _font_cache:
        for name in FONTS[style]:
            for d in FONT_DIRS:
                if (d / name).exists():
                    _font_cache[key] = ImageFont.truetype(str(d / name), size,
                                                          layout_engine=ImageFont.Layout.RAQM)
                    break
            if key in _font_cache:
                break
        else:
            raise FileNotFoundError(f"no {style} font found; install culmus/noto (Hebrew) "
                                    f"or liberation/dejavu (Latin) fonts")
    return _font_cache[key]


HEB_LETTER = re.compile(r"[\u0590-\u05FF]")


def rtl_text(texts) -> bool:
    """Is this text mostly right-to-left (Hebrew letters outnumber Latin)?"""
    t = " ".join(x for x in texts if x)
    return len(HEB_LETTER.findall(t)) > len(re.findall(r"[A-Za-z]", t))


# ---------------------------------------------------------------- handwriting
def ink_mask(rgb: np.ndarray) -> np.ndarray:
    """Coloured pen/highlighter marks (blue, red, green...) on the page."""
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    # saturation is meaningless on near-black pixels, so require some brightness
    m = ((hsv[..., 1] > 80) & (hsv[..., 2] > 70)).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    # drop specks (colour fringes from the phone camera); pen strokes are long
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m)
    big = np.zeros(n, bool)
    big[1:] = stats[1:, cv2.CC_STAT_AREA] >= 60
    return big[lab]


# ---------------------------------------------------------------- erase
def erase(rgb: np.ndarray, segs: list[dict], keep: np.ndarray) -> np.ndarray:
    mask = np.zeros(rgb.shape[:2], np.uint8)
    out = rgb.copy()
    for s in segs:
        if s.get("fill") is not None:
            # a label inside a flat coloured box (diagram key, map): paint the box's
            # own colour over the old words; inpainting would smear the border in
            x0, y0, x1, y1 = s["bbox"]
            col = s["fill"]
            if col == "ink":
                # labels printed over coloured regions (maps): remove only the letters
                # and let inpainting rebuild the region colours and borders around them
                m = 30
                X0, Y0 = max(0, x0 - m), max(0, y0 - m)
                X1, Y1 = min(rgb.shape[1], x1 + m), min(rgb.shape[0], y1 + m)
                crop = out[Y0:Y1, X0:X1].copy()
                g = cv2.cvtColor(rgb[Y0:Y1, X0:X1], cv2.COLOR_RGB2GRAY).astype(int)
                bg = cv2.medianBlur(cv2.cvtColor(rgb[Y0:Y1, X0:X1], cv2.COLOR_RGB2GRAY), 31).astype(int)
                hsv = cv2.cvtColor(rgb[Y0:Y1, X0:X1], cv2.COLOR_RGB2HSV)
                bgs = cv2.medianBlur(hsv[..., 1], 31).astype(int)
                ink = (g < bg - 28) | (np.abs(hsv[..., 1].astype(int) - bgs) > 70)
                box = np.zeros_like(ink)
                box[y0 - Y0:y1 - Y0, x0 - X0:x1 - X0] = True
                mk = cv2.dilate((ink & box).astype(np.uint8) * 255, np.ones((s.get("grow", 9),) * 2, np.uint8)) > 0
                # the region's own colour at each point (median ignores the thin
                # letters, and follows region borders), with the paper's grain
                # normalised convolution: average of the nearby pixels that are not ink
                valid = (~mk).astype(np.float32)
                src = rgb[Y0:Y1, X0:X1].astype(np.float32) * valid[..., None]
                sig = max(8, 1.5 * s.get("grow", 9))  # wide enough to reach past the hole
                num = cv2.GaussianBlur(src, (0, 0), sig)
                den = cv2.GaussianBlur(valid, (0, 0), sig)[..., None]
                bgc = num / np.maximum(den, 1e-3)
                grain = np.random.default_rng(1).normal(0, 2.5, bgc.shape)
                fill = np.clip(bgc + grain, 0, 255).astype(np.uint8)
                soft = cv2.GaussianBlur(mk.astype(np.float32), (0, 0), 1.5)[..., None]
                out[Y0:Y1, X0:X1] = (soft * fill + (1 - soft) * crop).astype(np.uint8)
                continue
            if col == "flat":  # a box with dark borders close by: one median colour
                ring = np.concatenate([rgb[y0:y1, max(0, x0 - 6):x0].reshape(-1, 3),
                                       rgb[y0:y1, x1:x1 + 6].reshape(-1, 3)])
                col = np.median(ring, 0)
            if col is True:
                # a Coons patch from the colours just outside its four sides (each
                # side's profile smoothed), plus the paper's grain, so the patch
                # follows shading and doesn't show as a flat rectangle
                f = rgb.astype(float)
                d = 8
                L = np.median(f[y0:y1, max(0, x0 - d):x0], axis=1)
                R = np.median(f[y0:y1, x1:x1 + d], axis=1)
                T = np.median(f[max(0, y0 - d):y0, x0:x1], axis=0)
                B = np.median(f[y1:y1 + d, x0:x1], axis=0)
                def clean(v):  # ink just outside the box (descenders, rules) is not background
                    lum = v.mean(1)
                    v = v.copy()
                    v[lum < np.median(lum) - 25] = np.median(v, 0)
                    return v
                L, R, T, B = clean(L), clean(R), clean(T), clean(B)
                sm = lambda v: cv2.GaussianBlur(v[None].astype(np.float32), (0, 0), 15)[0]
                L, R, T, B = sm(L), sm(R), sm(T), sm(B)
                t = np.linspace(0, 1, x1 - x0)[None, :, None]
                u = np.linspace(0, 1, y1 - y0)[:, None, None]
                c00, c01, c10, c11 = T[0], T[-1], B[0], B[-1]
                patch = ((1 - t) * L[:, None] + t * R[:, None]
                         + (1 - u) * T[None] + u * B[None]
                         - ((1 - u) * ((1 - t) * c00 + t * c01) + u * ((1 - t) * c10 + t * c11)))
                grain = np.clip(np.concatenate([f[y0:y1, max(0, x0 - d):x0].reshape(-1, 3),
                                                f[y0:y1, x1:x1 + d].reshape(-1, 3)]).std(0), 0, 6)
                patch += np.random.default_rng(0).normal(0, 1, patch.shape) * grain
                # feather into the original near the edges, where there is no text
                h, w = y1 - y0, x1 - x0
                dy = np.minimum(np.arange(h), np.arange(h)[::-1])[:, None]
                dx = np.minimum(np.arange(w), np.arange(w)[::-1])[None, :]
                wgt = np.clip(np.minimum(dx, dy) / 10.0, 0, 1)[..., None]
                patch = wgt * patch + (1 - wgt) * f[y0:y1, x0:x1]
                out[y0:y1, x0:x1] = np.clip(patch, 0, 255).astype(np.uint8)
            else:
                out[y0:y1, x0:x1] = np.uint8(col)
            continue
        for ln in s["lines"]:
            x0, y0, x1, y1 = ln["bbox"]
            pad = max(3, int(ln["height"] * 0.35))
            mask[max(0, y0 - pad):y1 + pad, max(0, x0 - pad):x1 + pad] = 255
    mask[keep] = 0
    for s in segs:  # a filled box is final: don't inpaint over it again
        if s.get("fill") is not None:
            x0, y0, x1, y1 = s["bbox"]
            mask[y0:y1, x0:x1] = 0
    # inpaint each connected region on a crop (much faster than the full page)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask)
    for i in range(1, n):
        x, y, w, h, _a = stats[i]
        m = 12
        X0, Y0 = max(0, x - m), max(0, y - m)
        X1, Y1 = min(rgb.shape[1], x + w + m), min(rgb.shape[0], y + h + m)
        crop = out[Y0:Y1, X0:X1]
        cm = (lab[Y0:Y1, X0:X1] == i).astype(np.uint8) * 255
        # print left beside the hole (a page number over the text block, a
        # signature letter under it) is not background: inpainting would drag
        # it into the hole as a grey streak down the page. The inpainting
        # sees paper there instead (only in its copy: the print stays).
        src = crop
        near = (cv2.dilate(cm, np.ones((2 * m + 1, 2 * m + 1), np.uint8)) > 0) & (cm == 0)
        if near.any():
            lum_all = crop.mean(2)
            pl = float(np.percentile(lum_all[near], 75))
            dark = near & (lum_all < 0.72 * pl)
            if pl > 150 and dark.any():
                src = crop.copy()
                src[dark] = np.median(crop[near & ~dark], 0).astype(np.uint8) if (near & ~dark).any() else np.uint8(pl)
        filled = cv2.inpaint(src, cm, 5, cv2.INPAINT_TELEA)
        if src is not crop:
            filled[cm == 0] = crop[cm == 0]
        # text on paper that touches a picture: inpainting drags the picture's
        # colours into the paper, so fill such regions with the paper colour
        ring = cv2.dilate(cm, np.ones((9, 9), np.uint8)) > 0
        ring &= cm == 0
        if ring.any():
            px = crop[ring].astype(int)
            lum = px.mean(1)
            sat = px.max(1) - px.min(1)
            paper = px[lum >= np.percentile(lum, 60)]
            pl = paper.mean() if len(paper) else 0
            foreign = ((sat > 60) | (lum < 0.6 * pl)).mean()
            if pl > 150 and foreign > 0.08:
                col = np.median(paper, 0)
                noise = filled[cm > 0].astype(int) - filled[cm > 0].astype(int).mean(0)
                fill = np.clip(col + 0.3 * noise, 0, 255).astype(np.uint8)
                filled[cm > 0] = fill
        out[Y0:Y1, X0:X1] = filled
    return out


# ---------------------------------------------------------------- typesetting
def parse_runs(text: str) -> list[tuple[str, str]]:
    """'**bold:** __underlined words__ rest' -> [(word, style), ...]
    style is 'regular' or 'bold', with '_u' appended when underlined
    (used to carry the reader's handwritten underlines over to the translation).
    A word takes the style in force at its first letter."""
    words, bold, ul = [], False, False
    for raw in text.split():
        parts = re.split(r"(\*\*|__)", raw)
        word, style = "", None
        for part in parts:
            if part == "**":
                bold = not bold
            elif part == "__":
                ul = not ul
            elif part:
                if style is None:
                    style = ("bold" if bold else "regular") + ("_u" if ul else "")
                word += part
        if word:
            words.append((word, style))
    return words


def _is_ltr(word: str) -> bool:
    # a token carrying a footnote marker is drawn on its own (see draw_word_rtl)
    return bool(re.search(r"[A-Za-z0-9]", word)) and not re.search(r"[֐-׿⁰¹²³⁴-⁹]", word)


MIRROR = str.maketrans("()[]{}<>", ")(][}{><")
PUNCT = "()[]{}<>.,;:!?\"'״׳-–"


def visual(word: str) -> tuple[str, str]:
    """Return (text, direction) to draw a token inside a right-to-left line.
    Tokens without Hebrew letters (numbers, Latin names) are drawn LTR, with their
    leading/trailing punctuation moved to the side it shows on in Hebrew."""
    if re.search(r"[\u0590-\u05FF]", word):
        return word, "rtl"
    core = word.strip(PUNCT)
    if not core:
        return word[::-1].translate(MIRROR), "ltr"
    i = word.index(core)
    pre, post = word[:i], word[i + len(core):]
    return post[::-1].translate(MIRROR) + core + pre[::-1].translate(MIRROR), "ltr"


SUP = "⁰¹²³⁴⁵⁶⁷⁸⁹"
SUP_MAP = str.maketrans(SUP, "0123456789")


def split_sup(word: str) -> tuple[str, str, str]:
    """Footnote markers written as superscript digits at a word's start or end."""
    m = re.fullmatch(f"([{SUP}]*)(.*?)([{SUP}]*)", word)
    return m.group(1).translate(SUP_MAP), m.group(2), m.group(3).translate(SUP_MAP)


def word_width(w: str, st: str, size: int) -> float:
    pre, core, post = split_sup(w)
    vt, d = visual(core) if core else ("", "ltr")
    sf = font(st, max(6, int(size * 0.6)))
    return (font(st, size).getlength(vt, direction=d) if vt else 0) + \
        (sf.getlength(pre) if pre else 0) + (sf.getlength(post) if post else 0)


def draw_word_rtl(draw, w, st, x_right, y, size, color):
    """Draw one token whose right edge is x_right; returns its width."""
    pre, core, post = split_sup(w)
    sf = font(st, max(6, int(size * 0.6)))
    x = x_right
    if pre:  # logical start of a right-to-left word = its right side
        x -= sf.getlength(pre)
        draw.text((x, y - size * 0.35), pre, font=sf, fill=color, anchor="ls")
    if core:
        vt, d = visual(core)
        x -= font(st, size).getlength(vt, direction=d)
        draw.text((x, y), vt, font=font(st, size), fill=color, direction=d, anchor="ls")
    if post:
        x -= sf.getlength(post)
        draw.text((x, y - size * 0.35), post, font=sf, fill=color, anchor="ls")
    return x_right - x


def wrap(words, size, width):
    sp = font("regular", size).getlength(" ")
    lines, cur, cur_w = [], [], 0.0
    for w, st in words:
        ww = word_width(w, st, size)
        if cur and cur_w + sp + ww > width:
            lines.append(cur)
            cur, cur_w = [], 0.0
        cur.append((w, st, ww))
        cur_w += (sp if len(cur) > 1 else 0) + ww
    if cur:
        lines.append(cur)
    return lines, sp


# The lines set on a page are noted here while a recorder is on (see
# record_lines): the PDFs carry them as an invisible text layer, so the
# translation can be searched and copied.
_REC: list | None = None
_REC_SEG: str | None = None


def _note_line(line, x0, x1, y, size):
    if _REC is not None and line:
        _REC.append({"seg": _REC_SEG, "box": [round(x0), round(y - 0.75 * size), round(x1), round(y + 0.25 * size)],
                     "text": " ".join(w for w, *_ in line)})


def record_lines(on: bool = True) -> list:
    """Start (or stop) noting every line drawn by draw_line / draw_line_ltr;
    returns the list they are added to (the lines noted so far when stopping)."""
    global _REC, _REC_SEG
    got = _REC or []
    _REC, _REC_SEG = ([] if on else None), None
    return _REC if on else got


def draw_line(draw, line, x_right, width, y, size, color, justify, sp):
    _note_line(line, x_right - (width if justify else sum(ww for _, _, ww in line) + sp * (len(line) - 1)),
               x_right, y, size)
    # group consecutive LTR tokens (English names, numbers) so they keep their order
    groups = []
    for w, st, ww in line:
        if groups and _is_ltr(w) and groups[-1][0] == "ltr":
            groups[-1][1].append((w, st, ww))
        else:
            groups.append(("ltr" if _is_ltr(w) else "rtl", [(w, st, ww)]))
    natural = sum(ww for _, _, ww in line) + sp * (len(line) - 1)
    gaps = len(line) - 1
    extra = (width - natural) / gaps if justify and gaps and natural > 0.8 * width else 0
    gap = sp + extra
    x = x_right
    placed = []  # (x_left, x_right, style) of every word, for underlines
    for kind, items in groups:
        if kind == "rtl":
            for w, st, ww in items:
                draw_word_rtl(draw, w, st, x, y, size, color)
                placed.append((x - ww, x, st))
                x -= ww + gap
        else:
            total = sum(ww for _, _, ww in items) + gap * (len(items) - 1)
            xl = x - total
            # a run of Latin words reads left to right; only punctuation at the
            # run's two edges belongs to the surrounding Hebrew and is mirrored
            words = [w for w, _, _ in items]
            first, last = words[0], words[-1]
            pre = first[:len(first) - len(first.lstrip(PUNCT))]
            post = last[len(last.rstrip(PUNCT)):]
            words[0] = first[len(pre):]
            if post:
                words[-1] = words[-1][:-len(post)]
            words[0] = post[::-1].translate(MIRROR) + words[0]
            words[-1] = words[-1] + pre[::-1].translate(MIRROR)
            widths = [font(st, size).getlength(vt, direction="ltr") for (_, st, _), vt in zip(items, words)]
            xl = x - (sum(widths) + gap * (len(items) - 1))
            for (w, st, ww), vt, vw in zip(items, words, widths):
                draw.text((xl, y), vt, font=font(st, size), fill=color, direction="ltr", anchor="ls")
                placed.append((xl, xl + vw, st))
                xl += vw + gap
            x -= total + gap
    underline(draw, placed, y, size, gap)


K_LTR = 1.5  # English em-size relative to the height of a Hebrew word
INK = (28, 32, 60)  # dark blue-black, like a ballpoint pen


def underline(draw, placed, y, size, gap):
    """Pen-style underline under words whose style ends in '_u'."""
    spans = sorted((a, b) for a, b, st in placed if st.endswith("_u"))
    merged = []
    for a, b in spans:
        if merged and a - merged[-1][1] <= gap * 1.5:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    th = max(2, int(size * 0.07))
    yy = y + int(size * 0.2)
    for a, b in merged:
        n = max(2, int((b - a) / (size * 0.6)))
        pts = [(a + (b - a) * i / n, yy + (size * 0.04) * np.sin(i * 1.7 + a)) for i in range(n + 1)]
        draw.line(pts, fill=INK, width=th, joint="curve")


# ------------------------------------------------- left-to-right translations
def lfont(st: str, size: int, word: str = "") -> ImageFont.FreeTypeFont:
    """Latin type for a left-to-right translation; Hebrew words in it (quoted
    verses, terms) keep the Hebrew face."""
    st = st.split("_")[0]
    return font(st if HEB_LETTER.search(word) else "l" + st, size)


def _strip_punct(word: str) -> tuple[str, str, str]:
    core = word.strip(PUNCT)
    if not core:
        return word, "", ""
    i = word.index(core)
    return word[:i], core, word[i + len(core):]


def word_width_ltr(w: str, st: str, size: int) -> float:
    pre, core, post = split_sup(w)
    sf = lfont(st, max(6, int(size * 0.6)))
    d = "rtl" if HEB_LETTER.search(core) else "ltr"
    return (lfont(st, size, core).getlength(core, direction=d) if core else 0) + \
        (sf.getlength(pre) if pre else 0) + (sf.getlength(post) if post else 0)


def _draw_core_ltr(draw, core, st, x, y, size, color):
    f = lfont(st, size, core)
    d = "rtl" if HEB_LETTER.search(core) else "ltr"
    draw.text((x, y), core, font=f, fill=color, direction=d, anchor="ls")
    return f.getlength(core, direction=d)


def draw_word_ltr(draw, w, st, x_left, y, size, color):
    """Draw one token whose left edge is x_left; returns its width."""
    pre, core, post = split_sup(w)
    sf = lfont(st, max(6, int(size * 0.6)))
    x = x_left
    if pre:
        draw.text((x, y - size * 0.35), pre, font=sf, fill=color, anchor="ls")
        x += sf.getlength(pre)
    if core:
        x += _draw_core_ltr(draw, core, st, x, y, size, color)
    if post:
        draw.text((x, y - size * 0.35), post, font=sf, fill=color, anchor="ls")
        x += sf.getlength(post)
    return x - x_left


def draw_line_ltr(draw, line, x_left, width, y, size, color, justify, sp):
    """The mirror of draw_line, for English (or any left-to-right) text that may
    quote Hebrew: a run of Hebrew words reads right to left inside the line, and
    only the punctuation at the run's two edges belongs to the English."""
    _note_line(line, x_left, x_left + (width if justify else sum(ww for _, _, ww in line) + sp * (len(line) - 1)),
               y, size)
    groups = []
    for w, st, ww in line:
        heb = bool(HEB_LETTER.search(w))
        if groups and heb and groups[-1][0] == "rtl":
            groups[-1][1].append((w, st, ww))
        else:
            groups.append(("rtl" if heb else "ltr", [(w, st, ww)]))
    natural = sum(ww for _, _, ww in line) + sp * (len(line) - 1)
    gaps = len(line) - 1
    extra = (width - natural) / gaps if justify and gaps and natural > 0.8 * width else 0
    gap = sp + extra
    x = x_left
    placed = []
    for kind, items in groups:
        if kind == "ltr":
            for w, st, ww in items:
                draw_word_ltr(draw, w, st, x, y, size, color)
                placed.append((x, x + ww, st))
                x += ww + gap
            continue
        words = [w for w, _, _ in items]
        pre, _, _ = _strip_punct(words[0])
        _, _, post = _strip_punct(words[-1])
        words[0] = words[0][len(pre):]
        if post:
            words[-1] = words[-1][:-len(post)]
        st0 = items[0][1]
        if pre:
            f = lfont(st0, size)
            draw.text((x, y), pre, font=f, fill=color, anchor="ls")
            x += f.getlength(pre)
        widths = [lfont(st, size, vt).getlength(vt, direction="rtl") for (_, st, _), vt in zip(items, words)]
        xr = x + sum(widths) + gap * (len(items) - 1)
        for (w, st, _), vt, vw in zip(items, words, widths):  # first word at the run's right
            draw.text((xr - vw, y), vt, font=lfont(st, size, vt), fill=color, direction="rtl", anchor="ls")
            placed.append((xr - vw, xr, st))
            xr -= vw + gap
        x += sum(widths) + gap * (len(items) - 1)
        if post:
            f = lfont(items[-1][1], size)
            draw.text((x, y), post, font=f, fill=color, anchor="ls")
            x += f.getlength(post)
        x += gap
    underline(draw, placed, y, size, gap)


def typeset(img: Image.Image, seg: dict, color, limit_y: int | None = None,
            x_right: int | None = None, align: str = "right", obstacles: np.ndarray | None = None,
            ltr: bool = False, x_left: int | None = None, span: tuple | None = None,
            avoid: np.ndarray | None = None, target: int | None = None, floor: int | None = None,
            lead: float | None = None, tight: float | None = None, widen_to: int | None = None,
            center_x: float | None = None, solid: np.ndarray | None = None, draw: bool = True):
    """Set seg["he"] (the translation, whatever its language) in the segment's
    box. ltr=True sets a left-to-right translation (e.g. Hebrew -> English):
    lines start at x_left and align "left" is ragged right. avoid: other
    text on the page (tested only where the letters of a line go, so
    paragraphs set one under the other do not crowd each other); returns
    the boxes of the lines drawn.

    By default the type starts at the source's size and shrinks until the
    text fits. The rest is for a page set with one size per role (sizes.py):
    target: start at this size instead; floor: below this size, shrink
    only if the text would otherwise run over other text or off the page
    (free paper below may be used); lead: line pitch per unit of type size
    (default: the source's own pitch, scaled); tight: close the lines up to
    this pitch before making the type smaller; widen_to: a one-line segment
    may run on to this x (the edge of its column) before it has to shrink;
    center_x: a centred line is centred on this x wherever its row is free
    there (default: in the middle of the free part of its row); solid: the
    part of avoid that stays on the page whatever happens (text already
    set, text that is kept), unlike source lines still to be replaced, whose
    translation will steer round this one.
    draw=False only measures: seg["_size"] and the boxes come back, nothing
    is drawn."""
    text = (seg.get("he") or "").strip()
    if not text:
        return []
    lines = seg["lines"]
    x0, y0, x1, y1 = seg["bbox"]
    if x_right:
        x1 = x_right
    if x_left is not None:
        x0 = x_left
    wwidth = word_width_ltr if ltr else word_width
    spfont = (lambda sz: lfont("regular", sz)) if ltr else (lambda sz: font("regular", sz))
    n_src = len(lines)
    box_w = x1 - x0
    if widen_to and n_src == 1 and align != "center":
        x1 = max(x1, int(widen_to))
    width = x1 - x0
    diffs = sorted(b["bbox"][3] - a["bbox"][3] for a, b in zip(lines, lines[1:]))
    pitch = diffs[len(diffs) // 2] if diffs else lines[0]["height"] * 1.45
    if n_src == 2:
        # with two lines the bottoms disagree when only one has descenders; the
        # tops (capitals/ascenders) are steadier
        pitch = max(pitch, lines[1]["bbox"][1] - lines[0]["bbox"][1])
    # cap height of the source ~ height of most words; Hebrew letters sit about there
    base = int(seg.get("base") or np.median([l["height"] for l in lines]))
    rows = 0  # source lines side by side (merged pieces) count as one row
    for i, l in enumerate(lines):
        if not any(min(l["bbox"][3], o["bbox"][3]) - max(l["bbox"][1], o["bbox"][1])
                   > 0.5 * (l["bbox"][3] - l["bbox"][1]) for o in lines[:i]):
            rows += 1
    # em-size relative to the source's word height: Hebrew set over English
    # (word boxes with ascenders), or English set over Hebrew (letters about
    # cap height, few ascenders)
    k = K_LTR if ltr else 1.75
    size = max(8, int(target or base * k * seg.get("scale", 1.0)))
    # a tab sends what follows to the far left (e.g. page numbers in a contents list)
    tail = None
    if "\t" in text and "\n" not in text:
        text, tail = [t.strip() for t in text.split("\t", 1)]
    paragraphs = [parse_runs(p) for p in text.split("\n") if p.strip()]
    # baseline of the first line: line bottoms include descenders, so take the
    # second line's bottom minus one pitch when we can (robust to OCR noise on top)
    second = [l for l in lines[1:] if l["bbox"][1] > lines[0]["bbox"][3] - 0.5 * lines[0]["height"]]
    bottom0 = second[0]["bbox"][3] - pitch if second else lines[0]["bbox"][3]
    first_base = bottom0 - 0.22 * base
    bottom_limit = y1 + pitch * 0.1
    if limit_y:  # free paper below the segment may be used when Hebrew runs longer
        bottom_limit = max(bottom_limit, limit_y - 0.45 * pitch)
    if align == "center" and n_src == 1:
        # a centred one-line heading may grow sideways around its centre, but
        # not off the page or into the text beside it (span: the free row)
        grow = (x1 - x0) * 0.6
        lo, hi = span if span else (x0 - grow, x1 + grow)
        grow = max(0.0, min(grow, x0 - lo, hi - x1))
        x0, x1 = int(x0 - grow), int(x1 + grow)
        width = x1 - x0
    def extent(y, with_text=True):
        """Free horizontal span for a line with baseline y (photos, and other
        text when with_text, are avoided)."""
        blocked = np.zeros(max(0, x1 - x0), bool)

        def block(mask, top, bottom):
            # the line may reach past the page edge (a heading grown sideways)
            c0, c1 = max(0, x0), min(mask.shape[1], x1)
            band = mask[top:bottom, c0:c1]
            if band.size:
                blocked[c0 - x0:c1 - x0] |= band.mean(0) > 0.08
        if obstacles is not None:
            block(obstacles, max(0, int(y - size)), int(y + 0.35 * size))
        if with_text and avoid is not None:
            block(avoid, max(0, int(y - 0.7 * size)), max(0, int(y + 0.2 * size)))
        if not blocked.any():
            return x0, x1
        best, run_start, best_len = (0, 0), None, 0
        for i, b in enumerate(list(blocked) + [True]):
            if not b and run_start is None:
                run_start = i
            elif b and run_start is not None:
                if i - run_start > best_len:
                    best_len, best = i - run_start, (run_start, i)
                run_start = None
        return x0 + best[0], x0 + best[1]

    def free_row(y, line_pitch):
        """Extent at baseline y, moving down past rows where other text
        leaves less than a third of the width free (overlapping boxes). If
        no row near is free, the row at y as if the other text were not
        there (a duplicate OCR box: better drawn over than not at all)."""
        for i in range(4):
            if y + i * line_pitch > bottom_limit:
                break
            xl, xr = extent(y + i * line_pitch)
            if xr - xl >= 0.34 * box_w:
                return xl, xr, y + i * line_pitch
        xl, xr = extent(y, with_text=False)
        forced.append(y)
        return xl, xr, y

    forced = []  # baselines of lines that found no free row

    def layout(size, lead=None):
        forced.clear()
        line_pitch = max(pitch * size / (base * k * seg.get("scale", 1.0)), size * 0.95) if n_src > 1 else size * 1.25
        if lead:
            line_pitch = size * lead
        sp = spfont(size).getlength(" ")
        out, y = [], first_base
        for pi, words in enumerate(paragraphs):
            if pi:
                y += line_pitch * seg.get("para_gap", 0.4)
            cur, cur_w = [], 0.0
            xl, xr, y = free_row(y, line_pitch)
            for w, st in words:
                ww = wwidth(w, st, size)
                if cur and cur_w + sp + ww > xr - xl:
                    out.append((cur, False, xl, xr, y))
                    y += line_pitch
                    xl, xr, y = free_row(y, line_pitch)
                    cur, cur_w = [], 0.0
                cur.append((w, st, ww))
                cur_w += (sp if len(cur) > 1 else 0) + ww
            if cur:
                out.append((cur, True, xl, xr, y))
                y += line_pitch
        return out, sp, line_pitch

    own_bottom = y1 + pitch * 0.1

    def crowded(laid):
        """Is a line set over other text, or one below the box's own bottom
        pushed aside by the text there? Paper below the box is for use
        only where it is free."""
        return over_text(laid) or any(y > own_bottom and extent(y) != extent(y, with_text=False)
                                      for _, _, _, _, y in laid)

    def over_text(laid):
        """Is a line that found no free row set over text that stays?"""
        for l, _, xl, xr, y in laid:
            if y not in forced or solid is None:
                continue
            natural = sum(ww for _, _, ww in l) + sp * (len(l) - 1)
            if align == "center":
                a = xl + (xr - xl - natural) / 2
                if center_x is not None and natural < xr - xl:  # as it is drawn
                    a = min(max(center_x - natural / 2, xl), xr - natural)
            else:
                a = xl if ltr == (align != "right") else xr - natural
            if solid[max(0, int(y - 0.7 * size)):max(0, int(y + 0.2 * size)),
                     max(0, int(a)):max(0, int(a + natural))].any():
                return True
        return False

    def runs_free(laid):
        """Do the lines that run out below the box stay on the page and off
        other text and pictures?"""
        if over_text(laid):
            return False
        for l, _, xl, xr, y in laid:
            if y <= bottom_limit:
                continue
            if y + 0.25 * size > 0.98 * img.height:
                return False
            a, b = max(0, int(y - 0.7 * size)), max(0, int(y + 0.25 * size))
            if any(m is not None and m[a:b, int(xl):int(xr)].any() for m in (avoid, obstacles)):
                return False
        return True

    while True:
        laid, sp, line_pitch = layout(size, lead)
        # no more lines than the source had rows: the descenders of the last line
        # may hang where the source's did
        slack = 0.18 * base if len(laid) <= rows else 0.25 * size
        # a word wider than its line (a long word in a narrow box) overflows
        # sideways onto the text beside it: smaller type instead
        too_wide = any(sum(ww for _, _, ww in l) + sp * (len(l) - 1) > 1.04 * (xr - xl)
                       for l, _, xl, xr, _ in laid)
        fits = laid[-1][4] + slack <= bottom_limit and not too_wide if laid else True
        if fits and lead and crowded(laid):
            fits = False  # (only with a role's leading: the plain fit is as it always was)
        if fits or size <= 8:
            break
        if lead and tight and lead > tight:
            lead = tight  # closer lines first: the size is the role's
            continue
        if floor and size <= floor and not too_wide and runs_free(laid):
            break
        size -= 1
    seg["_size"] = size  # what it came to, for the facing edition's choice of pages
    seg["_nominal"] = max(8, int(base * k * seg.get("scale", 1.0)))
    pen = ImageDraw.Draw(img) if draw else None
    if draw and _REC is not None:
        global _REC_SEG
        _REC_SEG = seg["id"]
    drawn = []
    for l, last, xl, xr, y in laid:
        width = xr - xl
        justify = not last and n_src > 1 and align != "center"
        natural = sum(ww for _, _, ww in l) + sp * (len(l) - 1)
        if align == "center" and center_x is not None and natural < width:
            # keep the line on its own centre: narrow the row to the part
            # of it that lies evenly about that centre
            a = min(max(center_x - natural / 2, xl), xr - natural)
            xl, xr = a, a + natural
            width = natural
        # where the ink goes: the whole width when justified, else the words
        if justify:
            a, b = xl, xr
        elif align == "center":
            a, b = xl + (width - natural) / 2, xr - (width - natural) / 2
        elif ltr == (align != "right"):
            a, b = xl, xl + natural
        else:
            a, b = xr - natural, xr
        drawn.append((int(a), int(y - 0.75 * size), int(b) + 1, int(y + 0.25 * size)))
        if not draw:
            continue
        if ltr:
            if align == "center":
                xl = xl + (width - natural) / 2
            elif align == "right":
                xl = xr - natural
            draw_line_ltr(pen, l, xl, width, y, size, color, justify, sp)
            continue
        if align == "center":
            xr = xr - (width - natural) / 2
        draw_line(pen, l, xr, width, y, size, color, justify=justify, sp=sp)
    if not draw:
        return drawn
    if tail and laid and ltr:  # page numbers of a contents line go to the far right
        words = parse_runs(tail)
        natural = sum(word_width_ltr(w, st, size) for w, st in words) + sp * (len(words) - 1)
        draw_line_ltr(pen, [(w, st, word_width_ltr(w, st, size)) for w, st in words],
                      x1 - natural, natural, first_base, size, color, False, sp)
    elif tail and laid:
        tl, _ = wrap(parse_runs(tail), size, x1 - x0)
        if tl:
            natural = sum(ww for _, _, ww in tl[0]) + sp * (len(tl[0]) - 1)
            draw_line(pen, tl[0], x0 + natural, x1 - x0, first_base, size, color, False, sp)
    return drawn


def text_color(rgb: np.ndarray, seg: dict):
    x0, y0, x1, y1 = seg["bbox"]
    crop = rgb[y0:y1, x0:x1].reshape(-1, 3)
    if crop.size == 0:
        return (30, 30, 30)
    if seg.get("color"):
        return tuple(seg["color"])
    lum = crop.mean(1)
    if np.median(lum) < 110:
        # light print on a dark picture (captions inside photos, diagram labels)
        light = crop[lum >= np.percentile(lum, 98.5)]
        return tuple(int(v) for v in np.median(light, 0))
    dark = crop[lum <= np.percentile(lum, 1.5)]
    if not len(dark):
        return (30, 30, 30)
    c = np.median(dark, 0)
    if c.mean() > 70:  # thin or faint source text: don't let the translation go grey
        c = c * 70 / c.mean()
    return tuple(int(v) for v in c)


def row_span(seg, segs, page_w):
    """(left, right) free span on a segment's rows: up to the nearest text
    beside it on either side, or the page margin."""
    x0, y0, x1, y1 = seg["bbox"]
    gap = 0.012 * page_w
    lo, hi = 0.03 * page_w, 0.97 * page_w
    for o in segs:
        if o is seg:
            continue
        ox0, oy0, ox1, oy1 = o["bbox"]
        if min(y1, oy1) - max(y0, oy0) <= 0.3 * (y1 - y0):
            continue
        if ox1 <= x0 + gap:
            lo = max(lo, ox1 + gap)
        elif ox0 >= x1 - gap:
            hi = min(hi, ox0 - gap)
    return min(lo, x0), max(hi, x1)


def room_below(seg, segs, page_h):
    """y of the next text segment below this one in the same column."""
    x0, y0, x1, y1 = seg["bbox"]
    ys = [o["bbox"][1] for o in segs if o is not seg and o["bbox"][1] >= y1 - 5
          and min(x1, o["bbox"][2]) - max(x0, o["bbox"][0]) > 0.2 * (x1 - x0)]
    return min(ys) if ys else None


def mirror_alignment(seg, segs, page_w):
    """English is set ragged-right; Hebrew is ragged-left. Returns (x_right, align)
    so that a short left-aligned line ends up right-aligned in its column, and
    centred headings stay centred."""
    x0, y0, x1, y1 = seg["bbox"]
    tol = 0.02 * page_w
    h = y1 - y0
    same_left = [o for o in segs if abs(o["bbox"][0] - x0) < tol and
                 (o is seg or min(abs(o["bbox"][1] - y1), abs(y0 - o["bbox"][3])) < max(h, 150))]
    col_right = max(o["bbox"][2] for o in same_left)
    if len(seg["lines"]) == 1 and abs((x0 + x1) / 2 - page_w / 2) < 0.03 * page_w and x1 - x0 < 0.7 * page_w:
        return x1, "center"
    if len(seg["lines"]) == 1:
        # nearest segment above/below that spans this one horizontally
        around = [o for o in segs if o is not seg and o["bbox"][0] < x0 - tol and o["bbox"][2] > x1 + tol]
        if around:
            near = min(around, key=lambda o: min(abs(o["bbox"][1] - y1), abs(y0 - o["bbox"][3])))
            c_near = (near["bbox"][0] + near["bbox"][2]) / 2
            if abs((x0 + x1) / 2 - c_near) < tol:
                return x1, "center"
    return col_right, "right"


def mirror_alignment_ltr(seg, segs, page_w):
    """Hebrew is set ragged-left; English ragged-right. Returns (x_left, align):
    a short right-aligned Hebrew line becomes a left-aligned English one at its
    column's left edge, and centred headings stay centred."""
    x_right, align = mirror_alignment(seg, segs, page_w)
    x0, y0, x1, y1 = seg["bbox"]
    if align == "center":
        return x0, "center"
    tol = 0.02 * page_w
    h = y1 - y0
    same_right = [o for o in segs if abs(o["bbox"][2] - x1) < tol and
                  (o is seg or min(abs(o["bbox"][1] - y1), abs(y0 - o["bbox"][3])) < max(h, 150))]
    return min(o["bbox"][0] for o in same_right), "left"


def obstacle_mask(rgb: np.ndarray, segments: list[dict]) -> np.ndarray:
    """Photos, diagrams and rules: anything that is not plain paper and not text."""
    g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    sat = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)[..., 1]
    paper = cv2.GaussianBlur(g, (0, 0), 25)
    m = ((g < paper.astype(int) - 45) | (sat > 60)).astype(np.uint8)
    for s in segments:
        for ln in s["lines"]:
            a, b, c, d = ln["bbox"]
            pad = int(ln["height"] * 0.5)
            m[max(0, b - pad):d + pad, max(0, a - pad):c + pad] = 0
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    m = cv2.dilate(m, np.ones((25, 25), np.uint8))
    return m.astype(bool)


def typeset_rotated(img: Image.Image, seg: dict, color, ltr: bool = False):
    """A label set along a slant or upright (map/painting labels): the words are
    laid out on one line, turned by seg["rotate"] degrees (counter-clockwise)
    and centred on the segment's box."""
    size = int(seg.get("base", 30) * (K_LTR if ltr else 1.75) * seg.get("scale", 1.0))
    ww_fn = word_width_ltr if ltr else word_width
    words = [(w, "regular", ww_fn(w, "regular", size)) for w in seg["he"].split()]
    sp = (lfont if ltr else font)("regular", size).getlength(" ")
    natural = sum(ww for _, _, ww in words) + sp * (len(words) - 1)
    pad = size // 2
    layer = Image.new("RGBA", (int(natural) + 2 * pad, int(size * 1.6)), (0, 0, 0, 0))
    global _REC
    rec, _REC = _REC, None  # the turned layer has its own coordinates: note the label in its box
    if rec is not None and words:
        rec.append({"seg": seg["id"], "box": list(seg["bbox"]), "text": " ".join(w for w, *_ in words)})
    if ltr:
        draw_line_ltr(ImageDraw.Draw(layer), words, pad, natural, int(size * 1.15), size,
                      tuple(color), False, sp)
    else:
        draw_line(ImageDraw.Draw(layer), words, natural + pad, natural, int(size * 1.15), size,
                  tuple(color), False, sp)
    _REC = rec
    layer = layer.rotate(seg["rotate"], resample=Image.BICUBIC, expand=True)
    x0, y0, x1, y1 = seg["bbox"]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    img.paste(layer, (int(cx - layer.width / 2), int(cy - layer.height / 2)), layer)


def _prepare(layout: dict, rgb: np.ndarray, ltr: bool | None):
    """The segments to set on a page and the page-wide options applied to
    them. Returns (segs, allsegs, opts, ltr, manual): segs are replaced by
    their translation, allsegs is all text on the page, manual the ids whose
    size was given by hand in the translation file."""
    # any segment that received a translation is replaced, whatever its kind;
    # an empty translation just erases the segment (OCR noise, merged pieces)
    segs = [s for s in layout["segments"] if s.get("he") is not None]
    if ltr is None:
        ltr = bool(segs) and not rtl_text(s["he"] for s in segs)
    manual = {s["id"] for s in segs if "scale" in s or "base" in s}
    allsegs = [s for s in layout["segments"] if s["kind"] != "skip"]
    opts = layout.get("options", {})
    if "para_gap" in opts:
        for s in segs:
            s.setdefault("para_gap", float(opts["para_gap"]))
    if opts.get("uniform"):
        # notes pages: one type size for every note (OCR heights of short lines vary);
        # "left"/"right" limits it to that half of a two-page spread
        half = opts["uniform"]
        W = rgb.shape[1]
        group = [s for s in segs if half is True or
                 ((s["bbox"][0] + s["bbox"][2]) / 2 > W / 2) == (half == "right")]
        body = [s for s in group if s.get("he") and len(s["lines"]) > 1] or group
        b = int(np.median([l["height"] for s in body for l in s["lines"]]))
        for s in group:
            s.setdefault("base", b)
            s.setdefault("para_gap", 0.0)
        manual |= {s["id"] for s in group}  # the page option's one size, not the roles'
    return segs, allsegs, opts, ltr, manual


def _column_right(seg, allsegs, span):
    """x up to which a one-line segment may run on: the right edge of its
    column (the nearest paragraph of its stream above or below it), and
    not past the text beside it."""
    x0, y0, x1, y1 = seg["bbox"]
    col = [o for o in allsegs if o is not seg and o.get("stream") == seg.get("stream") and len(o["lines"]) > 1
           and o.get("role") not in ("head", "foot")
           and min(x1, o["bbox"][2]) - max(x0, o["bbox"][0]) > 0.5 * (x1 - x0)]
    if not col:
        return None
    near = min(col, key=lambda o: max(0, o["bbox"][1] - y1, y0 - o["bbox"][3]))
    return int(min(span[1], near["bbox"][2]))


def _set_segments(img, segs, allsegs, opts, obstacles, colors, ltr, plan=None, sized=(), draw=True):
    """Set every translation of a page on img, in order. plan: {id: (size,
    floor)} for the segments that take their role's size (sizes.py); sized:
    the ids measured the way they will be set under a plan (while there is
    no plan yet). draw=False only measures (seg["_size"])."""
    W, H = img.size
    plan = plan or {}
    # text still on the page while a segment is set: the source lines of the
    # segments not set yet (and of kept ones), and the translations already
    # set. A translation steers round them, so where OCR boxes overlap
    # (busy pages) two translations are never drawn over each other.
    pending = np.zeros((H, W), np.uint8)

    def line_boxes(sg):
        for ln in sg["lines"]:
            a, b, c, d = ln["bbox"]
            yield max(0, b), min(H, d), max(0, a), min(W, c)

    # a segment that is only erased (an empty translation: OCR noise, or a
    # piece merged into another segment, whose lines that one now carries)
    # leaves no text behind, so it holds no room
    holders = [sg for sg in allsegs if sg.get("he") != "" and not sg.get("lines_merged_into")]
    for sg in holders:
        for b, d, a, c in line_boxes(sg):
            pending[b:d, a:c] += 1
    drawn_mask = np.zeros((H, W), bool)
    counted = {id(sg) for sg in holders}

    def blocked_for(sg):
        own = np.zeros((H, W), np.uint8)
        if id(sg) in counted:
            for b, d, a, c in line_boxes(sg):
                own[b:d, a:c] += 1
        return (pending > own) | drawn_mask

    # text that stays whatever is set later: kept source text (and, as the
    # page fills, the translations set so far)
    kept = np.zeros((H, W), bool)
    replaced = {id(sg) for sg in segs}
    for sg in holders:
        if id(sg) not in replaced:
            for b, d, a, c in line_boxes(sg):
                kept[b:d, a:c] = True

    def done(sg, rects):
        if id(sg) in counted:
            for b, d, a, c in line_boxes(sg):
                pending[b:d, a:c] -= 1
        for a, b, c, d in rects or []:
            drawn_mask[max(0, b):max(0, d), max(0, a):max(0, c)] = True

    for s in segs:
        if s.get("rotate") is not None:
            if s["he"] and draw:
                typeset_rotated(img, s, colors[s["id"]], ltr)
            done(s, [])
            continue
        free = s.get("free", s["he"].startswith("**איור"))
        span = row_span(s, allsegs, W)
        if ltr:
            xl, align = mirror_alignment_ltr(s, allsegs, W)
            xl = max(xl, int(span[0]))  # not over text beside it on the same row
            if s.get("align") == "center":
                xl, align = s["bbox"][0], "center"
            if opts.get("align") in ("right", "left"):
                # one column of notes: every note starts at the column's left edge
                tol = 0.02 * W
                xl = min(o["bbox"][0] for o in allsegs if abs(o["bbox"][2] - s["bbox"][2]) < tol)
                align = "left"
            below = room_below(s, allsegs, H)
            kw = {}
            if s["id"] in plan or s["id"] in sized:
                kw["center_x"] = (s["bbox"][0] + s["bbox"][2]) / 2
                if s.get("role") == "head" and not s.get("column_title"):
                    below = None  # a running head stays on its one line
                if s.get("role") not in ("head", "foot"):
                    # body text and headings: the role's leading, and a short
                    # line may use the width of its column
                    kw.update(lead=sizes.LEAD, widen_to=None if s.get("x1") else _column_right(s, allsegs, span))
                    if s["id"] in plan:
                        kw["tight"] = sizes.TIGHT_LEAD
                if s["id"] in plan:
                    kw["target"], floor = plan[s["id"]]
                    if "lead" in kw:
                        kw["floor"] = floor
            done(s, typeset(img, s, colors[s["id"]], below, s.get("x1"),
                            align, None if free else obstacles, ltr=True, x_left=xl, span=span,
                            avoid=blocked_for(s), solid=kept | drawn_mask, draw=draw, **kw))
            continue
        xr, align = mirror_alignment(s, allsegs, W)
        xr = min(xr, int(span[1]))  # not over text beside it on the same row
        if s.get("x1"):
            xr = s["x1"]
        if s.get("align") == "center":
            xr, align = s["bbox"][2], "center"
        if opts.get("align") == "right":
            # one column of notes: every note is set to the column's right edge
            tol = 0.02 * W
            xr = max(o["bbox"][2] for o in allsegs if abs(o["bbox"][0] - s["bbox"][0]) < tol)
            align = "right"
        # Hebrew keeps the plain obstacle mask: steering round pending text
        # moved Hebrew lines down onto the verses below on the sample pages
        done(s, typeset(img, s, colors[s["id"]], room_below(s, allsegs, H), xr, align,
                        None if free else obstacles, span=span, draw=draw))


def _natural_sizes(img, layout, segs, allsegs, opts, obstacles, ltr, manual) -> tuple[dict, list]:
    """The size every segment fits at on its own, measured without drawing:
    ({id: size}, the page's head rows). Running heads are joined into one
    line first (so call it after the source text is erased)."""
    heads = sizes.merge_heads(layout, segs)
    sized = {s["id"] for s in segs if s["id"] not in manual and s.get("rotate") is None
             and (s.get("stream") is not None or s.get("role") in ("head", "foot"))}
    if not sized:
        return {}, heads
    colors = {s["id"]: (0, 0, 0) for s in segs}
    _set_segments(img, segs, allsegs, opts, obstacles, colors, ltr, sized=sized, draw=False)
    return {s["id"]: s["_size"] for s in segs if s.get("_size") and s["id"] in sized}, heads


def measure_page(image: Path, layout: dict, ltr: bool | None = None) -> tuple[dict, dict]:
    """For a book-wide type size: (the size every segment of a page fits at on
    its own, {stream: (body size, source letter height)}). Nothing is drawn
    and the layout is not changed. Empty for a right-to-left translation,
    which is set segment by segment."""
    import copy

    if ltr is None:  # as _prepare decides it, before the image is opened
        done = [s["he"] for s in layout["segments"] if s.get("he") is not None]
        ltr = bool(done) and not rtl_text(done)
    if not ltr:
        return {}, {}
    layout = copy.deepcopy(layout)
    im = Image.open(image).convert("RGB")
    rgb = np.array(im)
    segs, allsegs, opts, ltr, manual = _prepare(layout, rgb, ltr)
    natural, _ = _natural_sizes(im, layout, segs, allsegs, opts, obstacle_mask(rgb, layout["segments"]),
                                ltr, manual)
    return natural, sizes.body_sizes(layout, segs, natural)


def render_page(image: Path, layout: dict, out: Path, ltr: bool | None = None,
                natural: dict | None = None, book: dict | None = None):
    """ltr: set the translation left to right (None: decide from its script).
    A left-to-right translation is set with one type size per role (see
    sizes.py). natural: the sizes measure_page() found, to save measuring
    again; book: sizes.book_ratios() of the whole book, so its pages agree."""
    rgb = np.array(Image.open(image).convert("RGB"))
    segs, allsegs, opts, ltr, manual = _prepare(layout, rgb, ltr)
    colors = {s["id"]: text_color(rgb, s) for s in segs}
    keep = ink_mask(rgb)
    # coloured *print* (e.g. orange titles on a cover) is not handwriting: inside a
    # segment where most of the text pixels are coloured, don't protect them
    for sg in segs:
        x0, y0, x1, y1 = sg["bbox"]
        c = np.uint8([[colors[sg["id"]]]])
        if cv2.cvtColor(c, cv2.COLOR_RGB2HSV)[0, 0, 1] > 60:
            keep[max(0, y0 - 20):y1 + 20, max(0, x0 - 20):x1 + 20] = False
    for sg in segs:  # a filled box is repainted whole: nothing inside it is kept
        if sg.get("fill") is not None:
            x0, y0, x1, y1 = sg["bbox"]
            keep[y0:y1, x0:x1] = False
    clean = erase(rgb, segs, keep)
    img = Image.fromarray(clean)
    obstacles = obstacle_mask(rgb, layout["segments"])
    plan = {}
    if ltr:
        # one size per role: fit every segment on its own, then set each at
        # the size of its role (a right-to-left translation stays as it was)
        if natural is None:
            natural, heads = _natural_sizes(img, layout, segs, allsegs, opts, obstacles, ltr, manual)
        else:
            heads = sizes.merge_heads(layout, segs)
        plan = sizes.role_targets(layout, segs, natural, heads, manual, book)
        for s in segs:
            s.pop("_size", None)
    record_lines()
    try:
        _set_segments(img, segs, allsegs, opts, obstacles, colors, ltr, plan)
    finally:
        noted = record_lines(False)
    res = np.array(img)
    res[keep] = rgb[keep]  # handwriting/colour marks back on top
    Image.fromarray(res).save(out, quality=92)
    # how far each translation had to shrink to fit its place: the facing
    # edition moves a page that is too tight onto pages of running text
    fit = {s["id"]: {"size": s["_size"], "nominal": s["_nominal"], "chars": len(s["he"]),
                     "body": float(np.median([l.get("body") or 0.6 * l["height"] for l in s["lines"]])),
                     "bbox": s["bbox"]} for s in segs if s.get("_size")}
    for sid, f in fit.items():
        if sid in plan:  # the size it fitted at alone, and its role's size
            f["alone"], f["role_size"] = (natural or {}).get(sid), plan[sid][0]
    out.with_suffix(".fit.json").write_text(json.dumps(fit), encoding="utf-8")
    write_page_text(out, img.size, page_text_lines(layout, noted, {s["id"] for s in segs}))


def apply_translations(layout: dict, tr: dict):
    """tr maps segment id -> Hebrew text, or -> {"he": text, "merge": [ids]} to
    typeset one translation over several OCR segments (their boxes are joined
    and the merged segments are erased)."""
    from .notes import show
    by_id = {s["id"]: s for s in layout["segments"]}
    for sid, val in tr.items():
        # note markers are kept as [^x] in the file; on the page they are raised digits
        if isinstance(val, str) and "[^" in val:
            val = show(val)
        elif isinstance(val, dict) and "[^" in str(val.get("he") or ""):
            val = dict(val, he=show(val["he"]))
        if sid == "_options":  # page-wide settings, e.g. {"uniform": true, "align": "right"}
            layout["options"] = val
            continue
        if sid.startswith("+") and isinstance(val, dict) and "bbox" in val:
            # text OCR missed (e.g. on a coloured banner): {"bbox": [x0,y0,x1,y1],
            # "lines": n, "he": ...}; the box is erased and the translation set in it
            x0, y0, x1, y1 = val["bbox"]
            n = max(1, int(val.get("lines", 1)))
            h = (y1 - y0) / n
            lh = int(h * 0.62)
            if layout.get("body_size"):
                # layouts from this version know the page's body type size:
                # set added text at that size (not smaller), unless the box is tight
                bs = layout["body_size"]
                body = [l["height"] for sg in layout["segments"] if sg["kind"] == "text"
                        for l in sg["lines"] if l.get("body") and abs(l["body"] - bs) < 0.15 * bs]
                if body:
                    lh = int(min(np.median(body), h * 0.8))
            if "base" in val:  # explicit size (height of an English word with ascenders)
                lh = int(val["base"])
            lines = [{"bbox": [x0, int(y0 + i * h), x1, int(y0 + (i + 1) * h)], "text": "",
                      "conf": 100, "height": lh} for i in range(n)]
            seg = {"id": sid, "kind": "text", "bbox": [x0, y0, x1, y1], "lines": lines,
                   "text": "", "he": val.get("he", ""), "scale": float(val.get("scale", 1.0)),
                   "x1": x1}
            for key in ("color", "free", "fill", "align", "grow", "rotate"):  # free: ignore nearby pictures
                if key in val:
                    seg[key] = val[key]
            if "base" in val:  # a page-wide uniform size must not override it
                seg["base"] = lh
            layout["segments"].append(seg)
            continue
        if sid not in by_id:
            continue
        s = by_id[sid]
        if isinstance(val, dict):
            for mid in val.get("merge", []):
                m = by_id.get(mid)
                if m and m is not s:
                    s["lines"] = sorted(s["lines"] + m["lines"], key=lambda l: l["bbox"][1])
                    m["he"] = ""
                    m["lines_merged_into"] = sid
            b = [l["bbox"] for l in s["lines"]]
            s["bbox"] = [min(x[0] for x in b), min(x[1] for x in b), max(x[2] for x in b), max(x[3] for x in b)]
            s["he"] = val.get("he", "")
            if "scale" in val:  # manual size correction, e.g. 0.85
                s["scale"] = float(val["scale"])
            if "base" in val:
                s["base"] = int(val["base"])
            if "x1" in val:  # true right edge when OCR boxes run into the gutter
                s["x1"] = int(val["x1"])
            for key in ("color", "free", "fill", "align", "grow", "rotate"):  # colour [r,g,b] when the pick is wrong
                if key in val:
                    s[key] = val[key]
        else:
            s["he"] = val


def render(work: Path, out_dir: Path | None = None, direction: str = "auto") -> list[Path]:
    """direction: "rtl" / "ltr" for the translation's script, or "auto" to
    decide on each page from the translated text."""
    out_dir = out_dir or work / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    ltr = None if direction == "auto" else direction == "ltr"

    def load(lp):
        layout = json.loads(lp.read_text(encoding="utf-8"))
        tp = work / "translations" / lp.name
        if tp.exists():
            apply_translations(layout, json.loads(tp.read_text(encoding="utf-8")))
        return layout

    # first every page is measured, so the body text of a book has one size
    # for its letter height on all pages (only a left-to-right translation
    # has role sizes; measuring a right-to-left page costs next to nothing)
    paths = sorted((work / "layout").glob("*.json"))
    measured = {}
    for lp in paths:
        layout = load(lp)
        measured[lp] = (layout,) + measure_page(work / "pages" / layout["image"], layout, ltr)
    book = sizes.book_ratios([(lay, body) for lay, _, body in measured.values() if body])
    done = []
    for lp in paths:
        layout, natural, body = measured[lp]
        o = out_dir / (lp.stem + ".jpg")
        render_page(work / "pages" / layout["image"], layout, o, ltr,
                    natural=natural if body else None, book=book)
        done.append(o)
        print("rendered", o.name, flush=True)
    return done


# ---------------------------------------------------------------- text layer
# The overlay and facing PDFs are page pictures. Each picture has a side file
# (<name>.text.json: its lines of text with their boxes, in reading order),
# and the PDF gets those lines as invisible text (text render mode 3), so it
# can be searched and copied from and a screen reader has something to read.
#
# The text is set in a "glyphless" font: every character maps to one empty
# glyph, so no real font has to be embedded (about 1 KB for the whole book).
# The font file is Tesseract's pdf.ttf (Apache License 2.0), which exists for
# exactly this.
_GLYPHLESS_TTF = (
    "AAEAAAAKAIAAAwAgT1MvMlbeyJQAAAEoAAAAYGNtYXAACgA0AAABkAAAAB5nbHlmFSJBJAAAAbgAAAAYaGVhZAt48WUAAACsAAAA"
    "NmhoZWEMAgQCAAAA5AAAACRobXR4BAAAAAAAAYgAAAAIbG9jYQAMAAAAAAGwAAAABm1heHAABAAFAAABCAAAACBuYW1l8usW2gAA"
    "AdAAAABLcG9zdAABAAEAAAIcAAAAIAABAAAAAQAAsJRxEF8PPPUEBwgAAAAAAM+a/G4AAAAA1MOn8gAAAAAEAAgAAAAAEAACAAAA"
    "AAAAAAEAAAgA//8AAAQAAAAAAAQAAAEAAAAAAAAAAAAAAAAAAAACAAEAAAACAAQAAQAAAAAAAQAAAAAAAAAAAAAAAAAAAAAAAwAA"
    "AZAABQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAUAAQABAAAAAAAAAAAAAAAAAAAAAAAAAAAAR09PRwBAAAAAAAAB//8AAAABAAGA"
    "AAAAAAAAAAAAAAAAAAABAAAAAAAABAAAAAAAAAIAAQAAAAAAFAADAAAAAAAUAAYACgAAAAAAAAAAAAAAAAAMAAAAAQAAAAAEAAgA"
    "AAMAADEhESEEAPwACAAAAAADACoAAAADAAAABQAWAAAAAQAAAAAABQALABYAAwABBAkABQAWAAAAVgBlAHIAcwBpAG8AbgAgADEA"
    "LgAwVmVyc2lvbiAxLjAAAAEAAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAA="
)
_TOUNICODE = b"""/CIDInit /ProcSet findresource begin
12 dict begin
begincmap
/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def
/CMapName /Adobe-Identify-UCS def
/CMapType 2 def
1 begincodespacerange
<0000> <FFFF>
endcodespacerange
1 beginbfrange
<0000> <FFFF> <0000>
endbfrange
endcmap
CMapName currentdict /CMap defineresource pop
end
end
"""
_HEB_ANY = re.compile("[\u0590-\u05ff\ufb1d-\ufb4f]")
# left out of the layer: vowel points and cantillation (not the maqaf), so a word is found by its
# letters alone, and the direction marks OCR leaves in a line
_POINTS = re.compile("[\u0591-\u05bd\u05bf-\u05c7\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def page_text_lines(layout: dict, noted: list, typeset_ids: set) -> list[dict]:
    """A rendered page's lines for its text layer, in reading order: the
    translation lines as they were set (noted while drawing), and the OCR
    lines of whatever stayed as it was in the picture."""
    from .learn import reading_segments
    by_seg: dict = {}
    for ln in noted:
        by_seg.setdefault(ln.get("seg"), []).append({"box": ln["box"], "text": ln["text"]})
    out, seen = [], set()
    for sg in reading_segments(layout):
        seen.add(sg["id"])
        if sg["id"] in by_seg:
            out += by_seg[sg["id"]]
        elif sg["id"] not in typeset_ids and not sg.get("lines_merged_into"):
            out += [{"box": list(l["bbox"]), "text": l["text"]} for l in sg.get("lines", []) if l.get("text")]
    for sid, lines in by_seg.items():
        if sid not in seen:
            out += lines
    return out


def write_page_text(image: Path, size, lines: list[dict]) -> None:
    """The side file of a page picture: its text lines (pixel boxes)."""
    Path(image).with_suffix(".text.json").write_text(
        json.dumps({"size": list(size), "lines": lines}, ensure_ascii=False), encoding="utf-8")


def read_page_text(image: Path) -> dict | None:
    p = Path(image).with_suffix(".text.json")
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except (ValueError, OSError):
        return None


def _visual_words(text: str) -> list[tuple[str, bool]]:
    """A line's words from left to right as they stand on the page, Hebrew
    words with their letters in that order too: (word, is Hebrew). PDF
    viewers expect text the way it lies on the page and turn right-to-left
    runs back into reading order when they search or copy (checked with
    MuPDF, PDFium and Poppler); text stored in reading order comes out
    reversed in them."""
    words = _POINTS.sub("", text).split()
    groups: list[tuple[bool, list[str]]] = []
    for w in words:
        h = bool(_HEB_ANY.search(w))
        if groups and groups[-1][0] == h:
            groups[-1][1].append(w)
        else:
            groups.append((h, [w]))
    if rtl_text([text]):
        groups.reverse()
    out = []
    for h, ws in groups:
        out += [(w[::-1].translate(MIRROR), True) for w in reversed(ws)] if h else [(w, False) for w in ws]
    return out


def _text_ops(lines: list[dict], scale: float, page_h: float) -> bytes:
    """PDF operators for the invisible text of one page."""
    ops = ["q BT 3 Tr"]
    for ln in lines:
        words = _visual_words(ln.get("text") or "")
        if not words:
            continue
        x0, y0, x1, y1 = (v * scale for v in ln["box"])
        if x1 - x0 < 1 or y1 - y0 < 1:
            continue
        # the space between two words goes with the word it follows in reading
        # order: after a Latin word, before (to the left of) a Hebrew one
        toks = [w for w, _ in words]
        for k in range(len(words) - 1):
            if not words[k][1]:
                toks[k] += " "
            else:
                toks[k + 1] = " " + toks[k + 1]
        fs = max(1.0, (y1 - y0) * 0.8)
        base = page_h - (y1 - 0.25 * (y1 - y0))
        per = (x1 - x0) / max(1, sum(len(t) for t in toks))  # every glyph is half an em wide
        pos = 0
        for t in toks:
            code = "".join("%04X" % ord(c) for c in t if ord(c) < 0x10000)
            ops.append(f"{per / (0.5 * fs):.4f} 0 0 1 {x0 + pos * per:.2f} {base:.2f} Tm /PTgl {fs:.2f} Tf <{code}> Tj")
            pos += len(t)
    ops.append("ET Q")
    return "\n".join(ops).encode("ascii")


def _glyphless_font(doc) -> int:
    """Add the glyphless font to the PDF once; its xref."""
    import base64
    t0, cid, desc, ff, c2g, tu = (doc.get_new_xref() for _ in range(6))
    ttf = base64.b64decode(_GLYPHLESS_TTF)
    for xref, data in ((ff, ttf), (c2g, b"\x00\x01" * 65536), (tu, _TOUNICODE)):
        doc.update_object(xref, "<<>>")
        doc.update_stream(xref, data)
    doc.xref_set_key(ff, "Length1", str(len(ttf)))
    doc.update_object(desc, "<</Type/FontDescriptor/FontName/GlyphLessFont/Flags 5/FontBBox[0 0 500 1000]"
                            f"/ItalicAngle 0/Ascent 1000/Descent -1/CapHeight 1000/StemV 80/FontFile2 {ff} 0 R>>")
    doc.update_object(cid, "<</Type/Font/Subtype/CIDFontType2/BaseFont/GlyphLessFont"
                           "/CIDSystemInfo<</Registry(Adobe)/Ordering(Identity)/Supplement 0>>"
                           f"/FontDescriptor {desc} 0 R/CIDToGIDMap {c2g} 0 R/DW 500>>")
    doc.update_object(t0, "<</Type/Font/Subtype/Type0/BaseFont/GlyphLessFont/Encoding/Identity-H"
                          f"/DescendantFonts[{cid} 0 R]/ToUnicode {tu} 0 R>>")
    return t0


def add_text_layer(doc, page, lines: list[dict], scale: float, font_xref: int | None = None) -> int | None:
    """Put lines ({"box": pixels, "text"}) on a PDF page as invisible text.
    scale: PDF points per pixel. Returns the font's xref, to pass in for the
    next page (one font for the whole file)."""
    lines = [ln for ln in lines or [] if (ln.get("text") or "").strip()]
    if not lines:
        return font_xref
    if font_xref is None:
        font_xref = _glyphless_font(doc)
    page.clean_contents()  # one balanced content stream to add to
    kind, val = doc.xref_get_key(page.xref, "Resources")
    if kind == "xref":
        doc.xref_set_key(int(val.split()[0]), "Font/PTgl", f"{font_xref} 0 R")
    else:
        doc.xref_set_key(page.xref, "Resources/Font/PTgl", f"{font_xref} 0 R")
    old = page.read_contents()
    xref = page.get_contents()[0]
    doc.update_stream(xref, old + b"\n" + _text_ops(lines, scale, page.rect.height))
    return font_xref


def to_pdf(images: list[Path], pdf: Path, dpi: int = 150):
    """The pages as one PDF. Each page has its text as an invisible layer
    (when the page has a .text.json beside it), so the PDF can be searched.
    The pictures go in small (pdfimg: grey, plain print as a few grey
    levels, at most pdfimg.MAX_PX); the pages keep their size."""
    import pymupdf

    from .pdfimg import insert_page_picture
    doc = pymupdf.open()
    font = None
    for p in images:
        with Image.open(p) as im:
            w, h = im.size
            page = doc.new_page(width=w * 72 / dpi, height=h * 72 / dpi)
            insert_page_picture(page, page.rect, im)
        t = read_page_text(p)
        if t and t.get("lines"):
            # the side file's own size, in case the picture was resized since
            font = add_text_layer(doc, page, t["lines"], page.rect.width / (t.get("size") or (w, h))[0], font)
    doc.save(pdf, garbage=3, deflate=True)
    doc.close()
